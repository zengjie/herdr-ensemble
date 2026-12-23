"""投递进程：每场合奏一个，常驻。

看板上出现点名时，通常等被点名的成员空闲，再用 hc send 给它送一行通知。
它不送帖子全文，成员自己用 ens read 读，游标才准。
"""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time

from . import agyswarm, autoshift, build, conductor_activity, conductor_reads, context, limits, memory, model_check, ops, pace, refresh, rules, settings, stall, stopped, survey, tickets, unread, unverified, wait, watch
from .messages import agent_msg, msg, using_language
from .hc import CONDUCTOR_LABEL, SEND_TIMEOUT, Hc, HcError, matches_member
from .store import CONDUCTOR, Ensemble, EnsembleError, creation_lock, leading_tag

# error：回合因报错结束（连接断了、限流）。打进去一行通知就会开始新回合，和 idle 一样送。
AVAILABLE = ("idle", "done", "error")
RETRY_AFTER_TIMEOUT = 15
RETRY_AFTER_PROGRESS = 60
# hc send 报 started=false（几秒内没变成 working）时，多久后重发；之后每次加倍，最多到上限。
RETRY_UNSTARTED = 30
RETRY_UNSTARTED_MAX = 240
# 送出几次都没开始干活（首次加三次重发）就告诉指挥这位成员收不到通知；终端没了或程序退出了立即告诉。
UNREACHABLE_AFTER_TRIES = 4
SCOPE_CONFIRM_COOLDOWN = 24 * 60 * 60
# 「该问问用户了」的时间、帖子数、任务数，和别的场记阈值一样在 settings.OPTIONS 里
# 多久看一次磁盘上装的 ens 换没换版本；换了就把投递交给新版本的进程。
BUILD_CHECK = 180
# 没有 delivery.json 的合奏（这个功能之前起的）：建了多久以上，才把这次启动当成换了版本。
UNKNOWN_BUILD_AGE = 10 * 60


def _floor(member: dict) -> int:
    pushed = member.get("last_push", {})
    pushed_seq = pushed["seq"] if pushed.get("terminal") == member["terminal"] else 0
    return max(member["last_read_seq"], pushed_seq)


def pending_send(member: dict) -> dict | None:
    attempt = member.get("pending_send")
    if (attempt and not member["dismissed"] and attempt["terminal"] == member["terminal"]
            and attempt["seq"] > _floor(member) and attempt["seq"] not in ops.shown_mentions(member)):
        return attempt
    return None


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def _agy_answered(member: dict, info: dict) -> bool:
    session = context.session_file(member, info, deep=True)
    if not session:
        return False
    transcript = session.parents[1] / "brain" / session.stem / ".system_generated/logs/transcript_full.jsonl"
    try:
        with transcript.open("rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - 65536))
            step = json.loads(f.read().splitlines()[-1])
    except (OSError, ValueError, IndexError):
        return False
    return (isinstance(step, dict) and step.get("type") == "PLANNER_RESPONSE"
            and step.get("status") == "DONE" and bool(step.get("content")) and not step.get("tool_calls"))


class Delivery:
    # 场记用的几个时间和数量：从设置里读（ens settings，环境变量仍然优先），每次用到时读，界面上改了不用重启投递进程
    @property
    def _stall_after(self) -> float:
        return float(settings.option(self.ens, "stall_after"))

    @property
    def _conductor_work_after(self) -> float:
        return float(settings.option(self.ens, "conductor_work_after"))

    @property
    def _conductor_research_reads(self) -> int:
        return int(settings.option(self.ens, "conductor_research_reads"))

    @property
    def _user_question_after(self) -> float:
        return float(settings.option(self.ens, "user_question_after"))

    @property
    def _user_question_tasks(self) -> int:
        return int(settings.option(self.ens, "user_question_tasks"))

    @property
    def _user_question_posts(self) -> int:
        return int(settings.option(self.ens, "user_question_posts"))

    def __init__(self, ens: Ensemble, hc: Hc, recheck: float = 3.0):
        self.ens, self.hc = ens, hc
        self.lang = ens.meta().get("lang", "zh")
        self.recheck = recheck          # 成员没空时，隔多久再问一次 hc（收到它的状态事件会提前问）
        self._offset = 0                # 看板已经读到的字节位置
        self._mentions: list[dict] = []  # 只留带点名的帖子的 seq、agent、mentions、urgent
        self._next_check: dict[str, float] = {}
        self._startup_checks: dict[str, tuple[str, float]] = {}
        self.wait_grace = float(os.environ.get("ENSEMBLE_WAIT_GRACE", "45"))

        self._next_stall = None
        self._history = stall.History()
        self._sleep_size = 0
        self._next_guard = 0
        self._next_stopped = 0.0
        self._next_context = None
        # 自上次量对话长度以来可能到了任务边界的成员：值里有 "report"（发过 [done] 或 [checkpoint]）、
        # "task"（看板上有给它的任务说明；入场时的第一份不算，check_context 按它名下的任务数分辨）
        self._boundary: dict[str, set[str]] = {}
        self._working_since: float | None = None
        self._conductor_turn: int | None = None
        self._reminded_activity: int | None = None
        self._research_reminded: int | None = None  # 为哪一次 ens 命令之后的读文件提醒过
        self._research_last = 0.0                     # 上次提醒的时间（纪元秒）
        self._next_research = 0.0
        self._next_followup = 0.0
        self._research_seen: tuple | None = None      # 上次数过的（调用时间, 对话文件大小）
        self._next_unread = 0.0
        self._next_model_check = 0.0
        self._scope_board_size = None
        self._scope_recheck_at: float | None = None
        self._user_question_board_size = None
        self._user_question_recheck_at: float | None = None
        self._label_conflicts: set[tuple[str, str, str]] = set()
        self._unconfirmed: dict[str, tuple[str, int]] = {}  # 成员 -> 送出但它没开始干活的（终端, seq）
        self._failed_build: str | None = None  # 试过起不来的新版本，只记一次日志
        # 已告诉指挥收不到通知的成员；投递进程重启后从名册里的 unreachable 记录恢复。
        self._unreachable: set[str] = {name for name, m in ens.members().items() if m.get("unreachable")}

    def check_guide(self, previous: dict | None, running: str) -> None:
        """换了版本后第一次启动时调用：指挥说明和指挥上次读的不一样，就给指挥发一条提醒，每个版本一条。"""
        if previous is None:
            try:
                created = time.mktime(time.strptime(self.ens.meta()["created"], "%Y-%m-%d %H:%M:%S"))
            except (KeyError, TypeError, ValueError):
                return
            if time.time() - created < UNKNOWN_BUILD_AGE:
                return  # 刚建的合奏：不是换了版本
        elif previous.get("build") == running:
            return
        with self.ens.lock(), using_language(self.lang):
            meta, members = self.ens.meta(), self.ens.members()
            if meta.get("ended") or CONDUCTOR not in members:
                return
            seen = build.seen_guide(members[CONDUCTOR]["terminal"])
            # what `ens guide` prints: the shared text plus this project's ticket-system section, if it has one
            from . import tickets
            section = tickets.guidance_for(self.ens)
            current = build.guide_text() + ("\n" + section if section else "")
            if seen is not None and build.text_hash(seen) == build.text_hash(current):
                return
            if any(p.get("kind") == "guide_changed" and p.get("build") == running for p in self.ens.posts()):
                return
            old = (previous or {}).get("build") or msg("build_unknown")
            text = msg("guide_changed", old, running)
            before = dict(build.sections(seen)) if seen is not None else {}
            if section and any(h.startswith("## Ticket system") and before.get(h) != body
                               for h, body in build.sections(current)):
                text += "\n" + msg("guide_changed_tickets")  # the rules that matter, not only a pointer
            ops._append(self.ens, members, msg("scribe"), text, kind="guide_changed", build=running)
            log(msg("guide_notice_log", running))

    def check_build(self, running: str) -> bool:
        """已装的 ens 换了版本就起新版本的投递进程，返回 True，调用者随即退出。

        只在主循环两轮之间调用，这时没有正在送的通知；待送的通知记在 members.json 里，新进程接着送。
        新版本连 --version 都跑不起来时，留着旧进程继续送，每个版本只记一次日志。
        """
        if os.environ.get("ENSEMBLE_NO_AUTO_RESTART"):
            return False
        installed = build.current()
        if installed == running:
            return False
        if self.ens.meta().get("ended", True):
            return False
        try:
            probe = subprocess.run([sys.executable, "-m", "ensemble", "--version"], capture_output=True,
                                   text=True, timeout=60, stdin=subprocess.DEVNULL)
            failure = None if probe.returncode == 0 else (probe.stderr or probe.stdout).strip().splitlines()[-1:]
        except (OSError, subprocess.TimeoutExpired) as err:
            failure = [type(err).__name__]
        if failure is not None:
            if self._failed_build != installed:
                self._failed_build = installed
                log(msg("build_probe_failed", running, installed, " ".join(failure) or "-"))
            return False
        from .cli import spawn_delivery
        pid = spawn_delivery(self.ens, handover_from=os.getpid())
        log(msg("build_handover", running, installed, pid))
        return True

    def check_labels(self, conductor: str, conductor_info: dict | None) -> None:
        if self.ens.meta().get("ended"):
            return
        conflicts = set()
        for name, member in self.ens.members().items():
            terminal = member["terminal"]
            if member["dismissed"] or not terminal:
                continue
            key = CONDUCTOR_LABEL if name == CONDUCTOR else "ensemble"
            try:
                info = conductor_info if terminal == conductor else self.hc.get(terminal)
                if not info or info.get("state") != "live":
                    continue
                value = (info.get("labels") or {}).get(key)
                if value == self.ens.id:
                    continue
                if not value:
                    value = self._restore_label(name, terminal, key)
                if value and value != self.ens.id:
                    conflict = (terminal, key, value)
                    conflicts.add(conflict)
                    if conflict not in self._label_conflicts:
                        log(msg("label_conflict", *conflict, self.ens.id))
            except HcError as err:
                log(msg("label_check_error", terminal, key, err.message))
        self._label_conflicts = conflicts

    def _restore_label(self, name: str, terminal: str, key: str) -> str | None:
        # 跟开场、接任和结束串行；拿锁前看到的标签或名册可能已经变了。
        with creation_lock(), self.ens.lock():
            member = self.ens.members().get(name)
            if (self.ens.meta().get("ended") or not member or member["dismissed"]
                    or member["terminal"] != terminal):
                return None
            info = self.hc.get(terminal)
            if not info or info.get("state") != "live":
                return None
            labels = info.get("labels") or {}
            if value := labels.get(key):
                return value
            if not matches_member(dict(info, labels={**labels, key: self.ens.id}), self.ens.id, name, member):
                return None
            self.hc.label(terminal, key, self.ens.id)
            return self.ens.id

    def check_scope(self) -> None:
        # 范围更新、验收以及作废任务都会写看板。
        size = self.ens.board_path.stat().st_size
        if size == self._scope_board_size and (
            self._scope_recheck_at is None or time.time() < self._scope_recheck_at
        ):
            return
        with self.ens.lock(), using_language(self.lang):
            self._scope_recheck_at = None
            self._remind_scope()
        self._scope_board_size = size

    def _remind_scope(self) -> None:
        meta = self.ens.meta()
        scope = meta.get("scope") or {}
        version = scope.get("updated_seq")
        if meta.get("ended") or version is None:
            return
        if ops.left_out_is_none(scope["left_out"]):
            return
        tasks = self.ens.tasks()["tasks"]
        if any(t["state"] in ("open", "claimed", "returned") for t in tasks):
            return
        posts = self.ens.posts(since=version)
        if not any(p.get("kind") == "accept" for p in posts):
            return
        if any(p.get("kind") == "scope_stale" and p.get("scope_seq") == version for p in posts):
            return
        confirmed_at = scope.get("left_out_confirmed_at")
        if confirmed_at is not None:
            recheck_at = confirmed_at + SCOPE_CONFIRM_COOLDOWN
            if time.time() < recheck_at:
                self._scope_recheck_at = recheck_at
                return
        text = (f"@{CONDUCTOR} The scope's Left out line may no longer be true. "
                "If the scope still holds, run ens scope --confirm. "
                "To change it, run ens scope with --request, --done-when and --left-out.")
        ops._append(self.ens, self.ens.members(), msg("scribe"), text, kind="scope_stale", scope_seq=version)

    def check_user_questions(self, conductor: str, info: dict | None) -> None:
        if not info or info.get("state") != "live":
            return
        size = self.ens.board_path.stat().st_size
        if self._user_question_recheck_at is not None:
            if time.time() < self._user_question_recheck_at:
                return
        elif size == self._user_question_board_size:
            return
        with self.ens.lock(), using_language(self.lang):
            meta, members = self.ens.meta(), self.ens.members()
            if meta.get("ended") or members[CONDUCTOR]["terminal"] != conductor:
                return
            self._user_question_board_size = size
            self._user_question_recheck_at = None
            started = survey._timestamp(meta.get("created"))
            if started is None:
                return
            now = time.time()
            if now < started + self._user_question_after:
                self._user_question_recheck_at = started + self._user_question_after
                return

            posts = self.ens.posts()
            if ops.questions(posts):
                return
            asked_at, asked_seq = started, 0
            reset_at, reset_seq = started, 0
            for post in posts:
                kind = post.get("kind")
                # The scribe sees contact with the user only through the board: an explicit ens ask, an answer from
                # the user, words of the user recorded with ens said, and a scope update by the conductor (request, goal, confirm), which is how this user's
                # chat answers get recorded. Scope proposals also open questions, but those are not explicit asks.
                contact = ((kind == "question" and post["agent"] == CONDUCTOR and "left_out" not in post)
                           or kind == "answer" or kind == "said" or (kind == "scope" and post["agent"] == CONDUCTOR))
                if contact or kind == "user_question_reminder":
                    stamp = survey._timestamp(post.get("reminded_at", post["time"]))
                    if stamp is not None:
                        if contact:
                            asked_at, asked_seq = stamp, post["seq"]
                        reset_at, reset_seq = max(reset_at, stamp), post["seq"]
            if now < reset_at + self._user_question_after:
                self._user_question_recheck_at = reset_at + self._user_question_after
                return
            recent = [p for p in posts if p["seq"] > reset_seq]
            task_events = [p for p in posts if p.get("kind") in ("accept", "return")]
            if (len(recent) < self._user_question_posts
                    and sum(p["seq"] > reset_seq for p in task_events) < self._user_question_tasks):
                return

            hours, minutes = divmod(int((now - asked_at) / 60), 60)
            count = sum(p["seq"] > asked_seq for p in task_events)
            since = ("your last recorded contact with the user" if asked_seq
                     else "the ensemble started, and you have yet to record any contact with the user")
            text = (f"@{CONDUCTOR} The board shows {count} task acceptances or returns in the "
                    f"{hours}h {minutes}m since {since}. "
                    "Check whether an open task, ticket or repeatedly returned task needs a threshold, a choice, an approval "
                    "or missing material that only the user can provide, and if so, run ens ask now so the user finds it on the board. "
                    "If nothing is waiting on the user, no action is needed.")
            ops._append(self.ens, members, msg("scribe"), text, kind="user_question_reminder", reminded_at=time.time())

    def check_conductor_work(self, now: float, info: dict | None) -> None:
        status = (info or {}).get("status") or {}
        # Claude Code 的后台任务会让根状态留在 working。只有回合已经结束时，
        # 根状态的 msg 才写 "1 monitor still running" 或类似的后台任务汇总。
        claude_waiting = status.get("app") == "claude-code" and refresh.background_only(status.get("msg"))
        if not info or info.get("state") != "live" or status.get("state") != "working" or claude_waiting:
            self._working_since = None
            return
        if agyswarm.running(self.ens):  # 指挥在带 agy swarm：它在协调，不是在亲自干活
            self._working_since = None
            return
        terminal = (self.ens.members().get(CONDUCTOR) or {}).get("terminal")
        if model_check.failing_now(self.ens, CONDUCTOR, terminal):
            # 终端显示 working 是在重试失败的模型请求，不是在干活；恢复后从头计时
            self._working_since = None
            return
        turn = info.get("turn")
        if self._working_since is None or turn != self._conductor_turn:
            self._working_since = now
            self._conductor_turn = turn
        snapshot = conductor_activity.snapshot(self.ens)
        if snapshot is None or snapshot[1]:
            self._working_since = None
            return
        activity, _ = snapshot
        elapsed = min(now - self._working_since, (time.time_ns() - activity) / 1e9)
        if elapsed <= self._conductor_work_after or activity == self._reminded_activity:
            return

        with self.ens.lock(), using_language(self.lang):
            if self.ens.meta().get("ended"):
                return
            # 帖子同时记录提醒对应的调用时间，投递进程重启后也只发一次。
            if self._reminded_activity is None and any(
                p.get("kind") == "conductor_work" and p.get("activity") == activity
                for p in self.ens.posts()
            ):
                self._reminded_activity = activity
                return
            if conductor_activity.snapshot(self.ens) != (activity, False):
                return
            minutes, seconds = divmod(int(elapsed), 60)
            duration = f"{minutes}m {seconds}s" if minutes else f"{seconds}s"
            text = (f"@{CONDUCTOR} You have been working for {duration} without running an ens command. "
                    "Put investigation, experiments and edits in a brief for a member.")
            ops._append(self.ens, self.ens.members(), msg("scribe"), text,
                        kind="conductor_work", activity=activity)
            self._reminded_activity = activity

    def check_conductor_research(self, now: float) -> None:
        """指挥在上一次 ens 命令之后读了很多项目文件时，提醒一次：这类问题交给成员（conductor_reads.py 说明依据）。"""
        if now < self._next_research:
            return
        self._next_research = now + 30
        snapshot = conductor_activity.snapshot(self.ens)
        if not snapshot or not snapshot[0] or snapshot[1] or snapshot[0] == self._research_reminded:
            return
        activity = snapshot[0]
        if agyswarm.running(self.ens):  # swarm 成员读文件时，指挥自己不读
            return
        conductor = self.ens.members().get(CONDUCTOR) or {}
        entry = context.load(self.ens).get("conductor") or {}
        if not entry.get("path") or entry.get("terminal") != conductor.get("terminal"):
            return
        try:
            size = os.path.getsize(entry["path"]) if entry.get("agent") != "agy" else time.time() // 30
        except OSError:
            return
        if self._research_seen == (activity, size):
            return
        self._research_seen = (activity, size)
        if self._research_last == 0.0:
            # 投递进程重启后从看板接上：上次提醒的时间和对应的调用
            for p in reversed(self.ens.posts()):
                if p.get("kind") == "conductor_research":
                    self._research_last = float(p.get("reminded_at") or 0) or 1.0
                    if p.get("activity") == activity:
                        self._research_reminded = activity
                        return
                    break
        if now - self._research_last < conductor_reads.COOLDOWN:
            return
        workspace = conductor.get("workspace") or self.ens.meta().get("cwd") or ""
        meta = self.ens.meta()
        skip = [str(self.ens.path.parent), (meta.get("tickets") or {}).get("root") or "",
                str((meta.get("handoff_note") or {}).get("path") or "")]
        reads = conductor_reads.reads_since(entry.get("agent"), entry["path"], activity / 1e9,
                                            conductor_reads.Scope(workspace, skip))
        if len(reads) < self._conductor_research_reads:
            return
        with self.ens.lock():
            if self.ens.meta().get("ended") or conductor_activity.snapshot(self.ens) != (activity, False):
                return
            ops._append(self.ens, self.ens.members(), msg("scribe"),
                        conductor_reads.notice(len(reads), reads, workspace),
                        kind="conductor_research", activity=activity, reads=len(reads), reminded_at=now)
        self._research_reminded, self._research_last = activity, now

    def check_followups(self, now: float) -> None:
        """Kept unverified items: close those whose follow-up or fix task is accepted and fold repeats of a kind
        (unverified.check_followups), looked at every 10 minutes."""
        if now < self._next_followup:
            return
        self._next_followup = now + 600
        with using_language(self.lang):
            unverified.check_followups(self.ens, now)

    def check_conductor_unread(self, now: float, info: dict | None) -> None:
        """点名指挥的帖子很久没读，指挥的终端也没动静：先唤醒一次，还不动再让用户在看板上看到。"""
        if not info or info.get("state") != "live" or any(
                rec.get("state") == "blocked" for rec in (info.get("records") or {}).values()):
            return
        if time.monotonic() < self._next_unread:
            return
        self._next_unread = time.monotonic() + 30
        snapshot = conductor_activity.snapshot(self.ens)
        if snapshot is None or snapshot[1]:
            return  # 没有记录，或指挥正在前台 ens wait：它在等，不算没动静
        activity = snapshot[0] / 1e9
        with self.ens.lock(), using_language(self.lang):
            members = self.ens.members()
            conductor = members.get(CONDUCTOR)
            if self.ens.meta().get("ended") or not conductor or conductor["dismissed"]:
                return
            state = self.ens._read(unread.FILE, {})
            if conductor["last_read_seq"] >= self.ens.last_seq() and not state:
                return
            state, action, pending = unread.step(self.ens.posts(conductor["last_read_seq"]), conductor, state, now, activity)
            seqs = [f"#{p['seq']}" for p in pending[:unread.MAX_SEQS]]
            seqs = msg("separator").join(seqs) + ("…" if len(pending) > unread.MAX_SEQS else "")
            since = time.strftime("%H:%M", time.localtime(unread.post_time(pending[0]))) if pending else ""
            if action == "wake":
                status = (info.get("status") or {}).get("state") or msg("silent")
                key = "unread_wake_swarm" if agyswarm.running(self.ens) else "unread_wake"
                ops._append(self.ens, members, msg("scribe"), msg(key, len(pending), seqs, since, status),
                            kind="conductor_unread", wake=True, since=since)
            elif action == "user":
                woke = time.strftime("%H:%M", time.localtime(state["wake_at"]))
                ops._append(self.ens, members, msg("scribe"), msg("unread_user", len(pending), since, seqs, woke),
                            kind="conductor_unread_user", notify=[], unread_count=len(pending), unread_first=pending[0]["seq"],
                            unread_last=pending[-1]["seq"], unread_since=pending[0]["time"], woke_at=woke)
            if state != self.ens._read(unread.FILE, {}):
                self.ens._write(unread.FILE, state)

    def check_model_requests(self, now: float, info: dict | None) -> None:
        """agent 的模型请求连续失败或卡住：在看板上说一次，不往它们的终端里打字。条件见 model_check.py。"""
        if now < self._next_model_check:
            return
        self._next_model_check = now + model_check.interval()
        snapshot = conductor_activity.snapshot(self.ens)
        model_check.check(self.ens, self.hc, now, info, waiting=bool(snapshot and snapshot[1]))

    def check_guard(self, now: float) -> None:
        if now >= self._next_guard:
            from . import guard
            self._next_guard = now + 60
            guard.check(self.ens)

    def check_stall(self, now: float) -> None:
        """每隔一个周期检查一轮；休眠后只有新帖能唤醒场记。"""
        if self._history.dormant:
            if self.ens.board_path.stat().st_size == self._sleep_size:
                return
        elif self._next_stall is None:
            self._next_stall = now + self._stall_after
            return
        elif now < self._next_stall:
            return
        self._next_stall = now + self._stall_after
        members = self.ens.members()
        present = {n: m for n, m in members.items() if not m["dismissed"]}
        states = {}
        for name, m in present.items():
            info = self.hc.get(m["terminal"]) if m["terminal"] else None
            if not info or info.get("state") != "live":
                states[name] = (info or {}).get("state", msg("missing_terminal"))
            else:
                states[name] = (info.get("status") or {}).get("state") or msg("silent")
        # 不在锁里等 hc。发帖前重新核对名册，避免点到已离场的人。
        with self.ens.lock(), using_language(self.lang):
            if members != self.ens.members() or self.ens.meta().get("ended"):
                return
            history, text = stall.check(self._history, self.ens.posts(), present,
                                        self.ens.tasks()["tasks"], states)
            if text:
                ops._append(self.ens, members, msg("scribe"), text)
            self._history = history
            if history.dormant:
                self._sleep_size = self.ens.board_path.stat().st_size

    def check_stopped(self, now: float, conductor_info: dict | None) -> None:
        """成员结束回合却没交付：先在它的终端里提醒一次，仍不恢复再告诉指挥。条件见 stopped.py。"""
        _, _, interval = stopped.settings(self.ens)
        if now < self._next_stopped:
            return
        self._next_stopped = now + interval
        if not stopped.conductor_alive(conductor_info) or self.ens.meta().get("ended"):
            return
        members, tasks = self.ens.members(), self.ens.tasks()["tasks"]
        for name, m in members.items():
            if name == CONDUCTOR or m["dismissed"] or not m["terminal"]:
                continue
            try:
                info = self.hc.get(m["terminal"])
            except HcError:
                continue
            task = None
            state = stopped.idle_state(info)
            if (info and matches_member(info, self.ens.id, name, m) and state
                    and not wait.waiter_alive(m) and not self._model_rejected(name, m, info)):
                task = stopped.undelivered_task(self.ens, name, m, tasks, error=state == "error")
            rec, action = stopped.observe(self.ens, name, m, info, task, now)
            if rec != m.get("stopped"):
                self._save_stopped(name, m, rec)
            if action:
                self._stopped_action(name, m, rec, action, now)

    def _model_rejected(self, name: str, m: dict, info: dict) -> bool:
        """Codex 拒了启动时指定的模型（也报 error）：留给 ens add、ens model 和 ens status 处理，不送通知。"""
        if (info.get("status") or {}).get("state") != "error":
            return False
        return ops.role_model_error(self.hc, dict(m, name=name), info) is not None

    def _save_stopped(self, name: str, seen: dict, rec: dict | None) -> bool:
        with self.ens.lock():
            members = self.ens.members()
            current = members.get(name)
            if not current or current["dismissed"] or current["terminal"] != seen["terminal"]:
                return False
            if rec:
                current["stopped"] = rec
            else:
                current.pop("stopped", None)
            self.ens.save_members(members)
            return True

    def _stopped_action(self, name: str, m: dict, rec: dict, action: str, now: float) -> None:
        task = rec["task"]
        error = bool(rec.get("error"))
        if action == "nudge":
            notice = agent_msg("notice_stopped_error" if error else "notice_stopped", task)
            try:
                self.hc.send(m["terminal"], agent_msg("notice_pushed") + notice)
            except HcError as err:
                log(msg("delivery_failed", name, m["terminal"], err.kind))
                return
            log(msg("stopped_error_nudged" if error else "stopped_nudged", name, m["terminal"], task))
            self._save_stopped(name, m, {**rec, "nudged_at": now})
            return
        line = None
        if error:
            try:
                line = stopped.last_line(self.hc.screen(m["terminal"])) or "-"
            except HcError:
                line = "-"
        with self.ens.lock(), using_language(self.lang):
            members = self.ens.members()
            current = members.get(name)
            if (self.ens.meta().get("ended") or not current or current["dismissed"]
                    or current.get("stopped") != rec or current["terminal"] != m["terminal"]):
                return
            hhmm = time.strftime("%H:%M", time.localtime(rec["nudged_at"]))
            text = (msg("stopped_error_report", name, task, hhmm, line) if error
                    else msg("stopped_report", name, task, hhmm))
            ops._append(self.ens, members, msg("scribe"), f"@{CONDUCTOR} [stall] " + text, kind="stopped", task=task)
            current["stopped"] = {**rec, "reported": True}
            self.ens.save_members(members)

    def check_context(self, now: float) -> None:
        """每个场记周期量一次每位成员的对话有多长，结果写进 context.json。

        两道线，各自每次越线只提醒一次，点指挥的名。第二道线越过就发；第一道线越过后等任务边界再发：
        这位成员发 [done] 或 [checkpoint]，或领到新任务。到了边界时马上量一次，不等周期。
        只领过一项任务、这项已经交了的成员不提醒（context.finished_single_task），领到第二项时再说。
        只提醒，不让任何人离场。
        """
        marks, self._boundary = self._boundary, {}
        if self._next_context is not None and now < self._next_context and not marks:
            return
        self._next_context = now + self._stall_after
        if self.ens.meta().get("ended"):
            return
        present = {n: m for n, m in self.ens.members().items() if n != CONDUCTOR and not m["dismissed"]}
        infos = {}
        for name, m in present.items():
            try:
                infos[name] = self.hc.get(m["terminal"]) if m["terminal"] else None
            except HcError:
                infos[name] = None
        conductor = self.ens.members().get(CONDUCTOR)
        if conductor and conductor["terminal"]:  # 指挥也量，放在 context.json 顶层的 conductor 下，不会被提醒
            present[CONDUCTOR] = conductor
            try:
                infos[CONDUCTOR] = self.hc.get(conductor["terminal"])
            except HcError:
                infos[CONDUCTOR] = None
        data = context.snapshot(self.ens, present, infos, deep=True)  # 读文件和 lsof 都不在锁里做
        present.pop(CONDUCTOR, None)
        with using_language(self.lang):
            changes = limits.track({
                f"{limits.program_of(present[n]['agent'])}:{e.get('model') or present[n].get('model') or '-'}":
                    {"specs": e["limit_specs"], "source": e["limit_source"]}
                for n, e in data["members"].items() if e.get("limit_specs")})
        with self.ens.lock(), using_language(self.lang):
            members = self.ens.members()
            for note in changes:  # 生效的线变了：让用户知道，ens 不悄悄改
                ops._append(self.ens, members, msg("scribe"), f"@{CONDUCTOR} [limits] {note}", kind="limits")
            tasks = self.ens.tasks()["tasks"]
            quiet = context.finished_single_task(tasks)
            new_task = {name for name, kinds in marks.items()
                        if "task" in kinds and sum(t.get("owner") == name for t in tasks) > 1}
            only_task = {t["owner"] for t in tasks if t.get("owner")
                         and sum(u.get("owner") == t["owner"] for u in tasks) == 1}
            boundary = {name for name, kinds in marks.items() if "report" in kinds} | new_task
            for name, entry, which in context.due_reminders(data, boundary, quiet, only_task):
                if name in members and not members[name]["dismissed"]:
                    text = f"@{CONDUCTOR} [context] " + context.reminder_text(
                        name, entry, members[name]["task"], which, new_task=name in new_task)
                    ops._append(self.ens, members, msg("scribe"), text)
            self._conductor_context(members, data.get("conductor"), time.time(), infos.get(CONDUCTOR))
            context.save(self.ens, data)

    def _conductor_context(self, members: dict, entry: dict | None, now: float, info: dict | None = None) -> None:
        """指挥自己越线：第一道线提醒它更新交接说明、告诉用户该换班；到了硬线，自动换班开着时交给 autoshift
        （请指挥登记交接说明，场记在安全的时刻自己换班），关着时再提醒一次，之后隔 15、30、60… 分钟重复，
        看板同时给用户一行。调用者拿着锁。"""
        which = context.conductor_due(entry)
        boss = members.get(CONDUCTOR)
        if not boss or boss["dismissed"]:
            return
        if not which:
            autoshift.repeat_due(self.ens, members, entry, info, now)
            return
        if which == 1 and pace.long_run_recent(self.ens, now):  # 长跑提醒刚说过同样的话，记作提醒过
            return
        if which == 2 and autoshift.arm(self.ens, members, entry, info, now):
            return
        text = context.conductor_text(entry, which, self.ens.meta().get("handoff_note"), self.ens.last_seq(),
                                      auto=autoshift.enabled(self.ens))
        share = context.percent(entry["tokens"], entry["window"]) if entry.get("window") else None
        ops._append(self.ens, members, msg("scribe"), text, kind="conductor_context", which=which,
                    tokens=entry["tokens"], share=share)

    def _read_new_posts(self) -> None:
        """只读看板新增的部分，所以每一轮的开销和看板总长度无关。"""
        try:
            size = os.path.getsize(self.ens.board_path)
        except FileNotFoundError:
            return
        if size <= self._offset:
            return
        with open(self.ens.board_path, "rb") as f:
            f.seek(self._offset)
            data = f.read(size - self._offset)
        end = data.rfind(b"\n") + 1  # 最后一行可能还没写完
        for line in data[:end].splitlines():
            if not line.strip():
                continue
            p = json.loads(line)
            # 换终端后，已通知但没读的点名可能已被清掉。只在增量里看到切换记录时重读一次。
            if self._offset and p.get("kind") in ("model", "rotate", "conductor_back"):
                self._offset = 0
                self._mentions.clear()
                self._next_check.clear()
                return self._read_new_posts()
            if p.get("agent") != CONDUCTOR and leading_tag(p.get("text", "")) in ("done", "checkpoint"):
                self._boundary.setdefault(p["agent"], set()).add("report")
            if p.get("kind") == "brief":  # 成员领到新任务，也是任务边界
                for name in p.get("mentions") or ():
                    self._boundary.setdefault(name, set()).add("task")
            if p.get("mentions"):
                urgent = p.get("urgent", False)
                if urgent:
                    for name in p["mentions"]:
                        self._next_check.pop(name, None)
                self._mentions.append({"seq": p["seq"], "agent": p["agent"], "mentions": p["mentions"],
                                       "urgent": urgent, "wake": bool(p.get("wake")), "since": p.get("since"), "seen_at": time.monotonic()})
            if p.get("kind") == "conductor_back" and p.get("supersedes"):
                self._mentions = [m for m in self._mentions if m["seq"] != p.get("supersedes")]
        self._offset += end

    def poke(self, terminal: str | None = None) -> None:
        """某个终端的状态变了：下一轮不必等 recheck，立刻重新问。"""
        self._next_check.clear()
        self._startup_checks.clear()

    def check_startup(self) -> None:
        """Recheck starting or blocked members even when hc sends no event for a record."""
        now = time.monotonic()
        for name, m in self.ens.members().items():
            terminal = m["terminal"]
            if name == CONDUCTOR or m["dismissed"] or not terminal:
                self._startup_checks.pop(name, None)
                continue
            last_terminal, due = self._startup_checks.get(name, (None, 0))
            if terminal == last_terminal and now < due:
                continue
            self._startup_checks[name] = (terminal, now + self.recheck)
            try:
                info = self.hc.get(terminal) or {}
            except HcError:
                continue
            dialog = ops.startup_dialog(self.ens.id, name, m, info)
            ops.remember_startup(self.ens, name, m, dialog)
            if not dialog and (info.get("state") != "live" or info.get("turn")):
                self._startup_checks[name] = (terminal, float("inf"))

    def stop_for_conductor_loss(self, conductor: str, info: dict | None) -> bool:
        with self.ens.lock():
            members = self.ens.members()
            if self.ens.meta().get("ended") or members[CONDUCTOR]["terminal"] != conductor:
                return False
            loss = ops.conductor_loss(self.ens.posts(), conductor)
            if loss is None:
                names = [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]
                text = " ".join([*(f"@{n}" for n in names),
                                 "The conductor's terminal has ended. Finish the step you are on, commit or save your work, "
                                 "post your state as a [checkpoint], then stop and wait. Start no new work and do not poll."])
                loss = ops._append(self.ens, members, msg("scribe"), text, kind="conductor_lost",
                                   urgent=True, terminal=conductor, finished_ms=(info or {}).get("finished_ms"))
        self.deliver_once(stop_notice=loss["seq"])
        return True

    def stop_for_conductor_move(self, conductor: str) -> bool:
        """指挥的终端记录换掉了（ens new --fresh --keep-old 清空它，或别的终端接任）：送完离开通知就退出。"""
        current = self.ens.members()[CONDUCTOR]["terminal"]
        if current == conductor:
            return False
        loss = None if current else ops.conductor_loss(self.ens.posts(), current)
        if loss is not None:
            self.deliver_once(stop_notice=loss["seq"])
        return True

    def deliver_once(self, *, stop_notice: int | None = None) -> int:
        """检查一轮，返回送出的通知条数。"""
        if stop_notice is None:
            self.check_scope()
        self._read_new_posts()
        self._log_confirmed()
        self._check_reachable()
        if not self._mentions:
            return 0
        members = self.ens.members()
        sent = 0
        floors = []
        for name, m in members.items():
            if m["dismissed"] or not m["terminal"]:
                continue
            floor = _floor(m)
            floors.append(floor)
            shown = ops.shown_mentions(m)
            pending = [p for p in self._mentions if p["seq"] > floor and name in p["mentions"] and p["agent"] != name
                       and p["seq"] not in shown]
            if not pending:
                continue
            stopping = stop_notice is not None and any(p["seq"] == stop_notice for p in pending)
            if stop_notice is not None and not stopping:
                continue
            # 等待中的成员和已打印通知的成员都需要时间读帖。后台输出可能没唤醒 agent，
            # 所以过了宽限期还没读，就按终端状态投递。新点名不会改变最早一条的计时。
            oldest = pending[0]
            give_time_to_read = wait.waiter_alive(m) or oldest["seq"] <= m["last_nudged_seq"]
            if not stopping and give_time_to_read and time.monotonic() - oldest["seen_at"] < self.wait_grace:
                continue
            if not stopping and time.monotonic() < self._next_check.get(name, 0):
                continue
            prior = pending_send(m)
            if not stopping and prior and time.time() < prior["retry_at"]:
                continue
            if self._notify(name, m, pending, stop_notice=stop_notice):
                sent += 1
            else:
                self._next_check[name] = time.monotonic() + self.recheck
        if floors:
            low = min(floors)
            self._mentions = [p for p in self._mentions if p["seq"] > low]
        return sent

    def _log_confirmed(self) -> None:
        """之前送出但没确认的通知，等成员读到那条帖子或开始新回合后，记一行已确认。"""
        if not self._unconfirmed:
            return
        members = self.ens.members()
        for name, (terminal, seq) in list(self._unconfirmed.items()):
            m = members.get(name)
            if not m or m["dismissed"] or m["terminal"] != terminal:
                self._unconfirmed.pop(name)
            elif not pending_send(m):
                self._unconfirmed.pop(name)
                if _floor(m) >= seq:
                    log(msg("notice_confirmed", name, terminal, seq))

    def _notify(self, name: str, m: dict, pending: list[dict], *, stop_notice: int | None = None) -> bool:
        terminal = m["terminal"]
        stopping = stop_notice is not None
        try:
            info = self.hc.get(terminal)
        except HcError as err:
            log(msg("delivery_lookup", name, terminal, err.kind))
            return False
        if not stopping and (info is None or (info.get("state") != "live"
                                              and matches_member(info, self.ens.id, name, m))):
            self._report_unreachable(name, m, pending, None, info)
            return False
        if not info or not matches_member(info, self.ens.id, name, m):
            return False
        wake = any(p.get("wake") for p in pending)
        if not self._available(m, info, urgent=any(p["urgent"] for p in pending), stopping=stopping, wake=wake):
            return False
        if self._model_rejected(name, m, info):
            return False
        state = _turn_state(info)
        turn = info.get("turn")
        with self.ens.lock():
            members = self.ens.members()
            current = members.get(name)
            if (self.ens.meta().get("ended") or not current or current["dismissed"]
                    or any(current[key] != m[key] for key in ("terminal", "agent", "launched"))):
                return False
            floor = _floor(current)
            pending = [p for p in pending if p["seq"] > floor and p["seq"] not in ops.shown_mentions(current)]
            if not pending:
                return False
            if stopping:
                loss = ops.conductor_loss(self.ens.posts(), members[CONDUCTOR]["terminal"])
                if not loss or loss["seq"] != stop_notice or not any(p["seq"] == stop_notice for p in pending):
                    return False
            elif state == "working" and not any(p["urgent"] or p.get("wake") for p in pending):
                return False
            oldest = pending[0]
            if (not stopping and time.monotonic() - oldest["seen_at"] < self.wait_grace
                    and (wait.waiter_alive(current) or oldest["seq"] <= current["last_nudged_seq"])):
                return False
            now = time.time()
            prior = pending_send(current)
            if prior and (not stopping or prior["seq"] >= stop_notice):
                if now < prior["retry_at"]:
                    return False
                # 回合数变了才算它动过；done 变 idle 不算（codex 送进侧栏时就是这样）。
                if turn != prior["turn"] and now < prior["retry_by"]:
                    prior["retry_at"] = prior["retry_by"]
                    self.ens.save_members(members)
                    return False
            top = pending[-1]["seq"]
            # Persist before send so a restart during hc's draft wait also reconciles the attempt.
            attempt = {"terminal": terminal, "seq": top, "turn": turn, "state": state,
                       "retry_at": now + SEND_TIMEOUT + RETRY_AFTER_TIMEOUT,
                       "retry_by": now + SEND_TIMEOUT + RETRY_AFTER_PROGRESS,
                       "tries": (prior or {}).get("tries", 0) + 1, "since": (prior or {}).get("since", now)}
            current["pending_send"] = attempt
            self.ens.save_members(members)
        text = agent_msg("notice_pushed")
        if wake:
            first = next(p for p in pending if p.get("wake"))
            text += agent_msg("notice_wake", first.get("since") or "an earlier post")
        text += rules.notice(pending)
        error, result = None, {}
        try:
            result = self.hc.send(terminal, text) or {}
        except HcError as err:
            error = err
        uncertain = error is not None and error.kind == "send_uncertain"
        # hc 打完字几秒内没看到它变成 working：字可能进了别处（比如 codex 的侧栏），按没送到处理。
        # started 为 null 表示这个程序不报状态，hc 判断不了，照旧当作送到。
        unstarted = error is None and result.get("started") is False
        delay = min(RETRY_UNSTARTED * 2 ** (attempt["tries"] - 1), RETRY_UNSTARTED_MAX)
        with self.ens.lock():
            members = self.ens.members()
            current = members.get(name)
            if (current and not current["dismissed"] and current["terminal"] == terminal
                    and current.get("pending_send") == attempt):
                if uncertain and pending_send(current):
                    now = time.time()
                    attempt.update(retry_at=now + RETRY_AFTER_TIMEOUT, retry_by=now + RETRY_AFTER_PROGRESS)
                    current["pending_send"] = attempt
                elif unstarted and pending_send(current):
                    now = time.time()
                    attempt.update(retry_at=now + delay, retry_by=now + delay + RETRY_AFTER_PROGRESS)
                    current["pending_send"] = attempt
                else:
                    current.pop("pending_send")
                if error is None and not unstarted:
                    current["last_nudged_seq"] = max(current["last_nudged_seq"], top)
                    current["last_push"] = {"terminal": terminal, "seq": top}
                self.ens.save_members(members)
        if error is not None:
            log(msg("send_unconfirmed", name, terminal, top) if uncertain
                else msg("delivery_failed", name, terminal, error.kind))
            return False
        seqs = msg("separator").join('#' + str(p['seq']) for p in pending)
        if unstarted:
            self._unconfirmed[name] = (terminal, top)
            log(msg("notice_unstarted", name, terminal, seqs, delay))
            if attempt["tries"] >= UNREACHABLE_AFTER_TRIES and name != CONDUCTOR:
                self._report_unreachable(name, m, pending, attempt, None)
            return True
        self._unconfirmed.pop(name, None)
        log(msg("notified", name, terminal, seqs))
        return True

    def _report_unreachable(self, name: str, m: dict, pending: list[dict], attempt: dict | None,
                            info: dict | None) -> None:
        """成员收不到通知时，点指挥的名发一帖；同一位成员、同一个终端，恢复之前只发一次。

        attempt 不为空：送出多次都没开始干活。否则：终端不在了（info 为 None）或程序已退出。
        """
        if name == CONDUCTOR or m.get("unreachable", {}).get("terminal") == m["terminal"]:
            return
        terminal = m["terminal"]
        with self.ens.lock(), using_language(self.lang):
            members = self.ens.members()
            current = members.get(name)
            if (self.ens.meta().get("ended") or not current or current["dismissed"]
                    or current["terminal"] != terminal
                    or (current.get("unreachable") or {}).get("terminal") == terminal):
                return
            waiting = [p for p in pending if p["seq"] > _floor(current) and p["seq"] not in ops.shown_mentions(current)]
            if not waiting:
                return
            if attempt is not None:
                since = attempt.get("since") or time.time()
                reason = msg("unreachable_silent", attempt["tries"])
            else:
                since = time.time()
                reason = (msg("terminal_gone") if info is None
                          else msg("unreachable_exited", info.get("exit_code") if info.get("exit_code") is not None else "-"))
            hhmm = time.strftime("%H:%M", time.localtime(since))
            text = f"@{CONDUCTOR} [stall] " + msg("unreachable_report", name, hhmm, reason, len(waiting))
            post = ops._append(self.ens, members, msg("scribe"), text, kind="unreachable", member=name)
            current["unreachable"] = {"terminal": terminal, "since": since, "seq": waiting[-1]["seq"],
                                      "reason": "silent" if attempt is not None else "gone", "post": post["seq"]}
            self.ens.save_members(members)
        self._unreachable.add(name)
        log(msg("unreachable_logged", name, terminal, post["seq"]))

    def _check_reachable(self) -> None:
        """收不到通知的成员读到了帖子或确认收到通知后，去掉记录；换了终端或离场时也去掉。"""
        if not self._unreachable:
            return
        with self.ens.lock():
            members = self.ens.members()
            changed = False
            for name in list(self._unreachable):
                m = members.get(name)
                flag = (m or {}).get("unreachable")
                if not flag:
                    self._unreachable.discard(name)
                    continue
                if m["dismissed"] or m["terminal"] != flag["terminal"]:
                    m.pop("unreachable")
                elif _floor(m) >= flag["seq"]:
                    m.pop("unreachable")
                    log(msg("reachable_again", name, flag["terminal"], _floor(m)))
                else:
                    continue
                self._unreachable.discard(name)
                changed = True
            if changed:
                self.ens.save_members(members)

    @staticmethod
    def _available(m: dict, info: dict | None, *, urgent: bool = False, stopping: bool = False, wake: bool = False) -> bool:
        """普通点名等 idle、done 或 error（回合报错结束，通知打进去就开始新回合）。
        支持紧急点名的程序从首回合 working 起就能收紧急通知。

        ens add 起的成员还要求至少结束过一个回合：codex 启动后、处理首条任务前会先报 idle。
        blocked（在等人批准）、没有上报状态的都不送。
        """
        if not info or info.get("state") != "live":
            return False
        if any(rec.get("state") == "blocked" for rec in (info.get("records") or {}).values()):
            return False
        state = _turn_state(info)
        if state == "working":
            return stopping or wake or (urgent and m["agent"] in ops.URGENT_AGENTS)
        if state not in AVAILABLE:
            return False
        if not m.get("launched") or (info.get("turn") or 0) >= 1:
            return True
        # agy 的信任框答得晚时，首轮答完仍可能是 idle、turn 0。启动时也会报 idle。
        return m.get("agent") == "agy" and _agy_answered(m, info)


def _turn_state(info: dict) -> str | None:
    """hc 报的状态；Claude Code 回合已结束、只剩后台 shell 或 Monitor 时算 idle。

    这时 hc 一直报 working，msg 是「1 shell still running」之类的汇总（见 refresh.background_only），
    输入框是空的，打进去的通知会开始新回合。12-23 一场合奏的指挥把 ens wait --follow 放在后台后结束回合，
    后台输出没唤醒它，投递进程又只等 idle，用户对 Q-1 的回答一直没送到。"""
    status = info.get("status") or {}
    state = status.get("state")
    if state == "working" and status.get("app") == "claude-code" and refresh.background_only(status.get("msg")):
        return "idle"
    return state


def _watch_events(hc: Hc, args: list[str], wake: queue.Queue, stop: threading.Event,
                  procs: set, lock: threading.Lock) -> None:
    """订阅 hc events，终端的状态或回合有变化时叫醒主循环。订阅断了就重连。"""
    while not stop.is_set():
        try:
            with lock:
                if stop.is_set():
                    return
                proc = hc.events(args)
                procs.add(proc)
        except OSError:
            stop.wait(5)
            continue
        try:
            with proc.stdout:
                for line in proc.stdout:
                    if any(key in line for key in ('"status"', '"turn"', '"records"')):
                        wake.put(1)
        finally:
            with lock:
                proc.stdin.close()
            proc.wait()
            with lock:
                procs.remove(proc)
        stop.wait(2)


def _process(pid: int) -> tuple[str, str] | None:
    """ps 看到的（状态, 命令行）；进程不存在时 None。"""
    out = subprocess.run(["ps", "-p", str(pid), "-o", "stat=,command="], capture_output=True, text=True).stdout.strip()
    if not out:
        return None
    stat, _, command = out.partition(" ")
    return stat, command.strip()


def _wait_exit(pid: int, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = _process(pid)
        if info is None or info[0].startswith("Z"):
            return
        time.sleep(0.05)


def _is_delivery(command: str, ensemble_id: str) -> bool:
    """这条命令行是不是 ens deliver：前几个词里有 ens 或 ensemble（直接运行，或 python -m ensemble），并且带 deliver。"""
    words = command.split()
    for flag in ("-e", "--ensemble"):
        if flag in words:
            target = words[words.index(flag) + 1:][:1]
            if target != [ensemble_id]:
                return False
    return "deliver" in words and any(w.endswith(("/ens", "/ensemble")) or w in ("ens", "ensemble") for w in words[:4])


def restart(ens: Ensemble, spawn, timeout: float = 10.0) -> tuple[int | None, int, str | None]:
    """结束这场合奏正在运行的投递进程，再起一个新的。返回（旧进程号，新进程号，说明）。

    只认 delivery.pid 里的进程号，并核对它的命令行确实是 ens deliver；不是（进程号被别的程序占了）
    就不动那个进程，只清掉过期的 pid 文件。
    """
    if ens.meta().get("ended"):
        raise EnsembleError(msg("restart_ended", ens.id))
    pid_file = ens.path / "delivery.pid"
    old, note = None, None
    try:
        recorded = int(pid_file.read_text())
    except (FileNotFoundError, ValueError):
        recorded = None
    info = _process(recorded) if recorded else None
    if info and not info[0].startswith("Z"):
        if not _is_delivery(info[1], ens.id):
            note = msg("restart_foreign", recorded, info[1])
            pid_file.unlink(missing_ok=True)
        else:
            old = recorded
            try:
                os.kill(old, signal.SIGTERM)
            except ProcessLookupError:
                pass  # 旧指挥已经退出时，投递进程可能正在自行退出。
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                info = _process(old)
                if info is None or info[0].startswith("Z"):
                    break
                time.sleep(0.05)
            else:
                try:
                    os.kill(old, signal.SIGKILL)
                    note = msg("restart_killed", old)
                except ProcessLookupError:
                    pass
            pid_file.unlink(missing_ok=True)
    elif recorded:
        pid_file.unlink(missing_ok=True)  # 记着的进程已经不在了
    return old, spawn(ens), note


def run(ens: Ensemble) -> int:
    hc = Hc()
    tick = float(os.environ.get("ENSEMBLE_TICK", "1.0"))
    conductor_check = float(os.environ.get("ENSEMBLE_CONDUCTOR_CHECK", "10"))
    build_check = float(os.environ.get("ENSEMBLE_BUILD_CHECK", BUILD_CHECK))
    pid_file = ens.path / "delivery.pid"
    handover = os.environ.pop("ENSEMBLE_HANDOVER_FROM", None)
    try:
        other = int(pid_file.read_text())
        if other != os.getpid() and handover == str(other):
            _wait_exit(other, 30)  # 旧版本的进程起了我们，正在退出
        if other != os.getpid():
            os.kill(other, 0)
            log(msg("already_running", ens.id, other))
            return 0
    except (FileNotFoundError, ValueError, ProcessLookupError):
        pass
    def on_term(*_):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, on_term)

    wake: queue.Queue = queue.Queue()
    stop = threading.Event()
    procs: set = set()
    lock = threading.Lock()
    watchers = []
    try:
        # 状态查询和重启会并发读这个文件，不能先让它们看到空文件。
        ens._write(pid_file.name, os.getpid())
        conductor = ens.members()[CONDUCTOR]["terminal"]
        # 成员的终端都带 ensemble=<id> 标签；指挥的终端不是 ens 起的，没有这个标签，单独订阅
        for args in (["--label", f"ensemble={ens.id}"], ["--terminal", conductor]):
            watcher = threading.Thread(target=_watch_events, args=(hc, args, wake, stop, procs, lock), daemon=True)
            watchers.append(watcher)
            watcher.start()
        d = Delivery(ens, hc)
        log(msg("delivery_started", ens.id, conductor))
        running = build.current()
        previous = build.record(ens, os.getpid(), running)
        log(msg("build_running", running, (previous or {}).get("build") or msg("build_unknown")))
        try:
            d.check_guide(previous, running)
        except Exception as err:
            log(msg("delivery_error", type(err).__name__, err))
        next_build_check = time.monotonic() + build_check
        next_conductor_check = 0
        while True:
            try:
                wake.get(timeout=tick)
                while not wake.empty():
                    wake.get_nowait()
                d.poke()
            except queue.Empty:
                pass
            if ens.meta().get("ended", True):
                log(msg("delivery_ended"))
                return 0
            check_conductor = time.monotonic() >= next_conductor_check
            if check_conductor:
                next_conductor_check = time.monotonic() + conductor_check
                info = None
                if d.stop_for_conductor_move(conductor):
                    log(msg("conductor_moved", conductor))
                    return 0
                try:
                    info = hc.get(conductor)
                    if info is None or info.get("state") != "live":
                        with using_language(d.lang):
                            if d.stop_for_conductor_loss(conductor, info):
                                log(msg("conductor_gone", conductor))
                        return 0
                except HcError as err:
                    log(msg("conductor_error", err.message))
            try:
                if check_conductor:
                    with using_language(d.lang):
                        d.check_labels(conductor, info)
                        if done := refresh.step(ens, hc, conductor, info):
                            log(msg("refresh_log", conductor, done))
                        if done := autoshift.step(ens, hc, conductor, info):
                            log(msg("autoshift_log", conductor, done))
                    agyswarm.refresh(ens)
                    d.check_conductor_work(time.monotonic(), info)
                    d.check_conductor_research(time.time())
                    d.check_followups(time.time())
                    d.check_conductor_unread(time.time(), info)
                    d.check_model_requests(time.time(), info)
                    d.check_user_questions(conductor, info)
                    d.check_stopped(time.time(), info)
                    pace.check_long_run(ens, time.time())
                    with using_language(d.lang):
                        tickets.check(ens, time.time())
                d.check_startup()
                d.deliver_once()
                d.check_stall(time.monotonic())
                d.check_context(time.monotonic())
                d.check_guard(time.monotonic())
                watch.check(ens, hc, time.time())
                with using_language(d.lang):
                    memory.flush_notice(ens)
                if time.monotonic() >= next_build_check:
                    next_build_check = time.monotonic() + build_check
                    if d.check_build(running):
                        return 0
            except Exception as err:  # 一轮出错不该让常驻进程死掉
                log(msg("delivery_error", type(err).__name__, err))
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        stop.set()
        with lock:
            for proc in procs:
                proc.stdin.close()
        for watcher in watchers:
            if watcher.ident is not None:
                watcher.join()
        try:
            if int(pid_file.read_text()) == os.getpid():
                pid_file.unlink()
        except (FileNotFoundError, ValueError):
            pass
