"""ens 各个命令背后的动作。这里不打印、不解析参数，只读写状态目录和调用 hc。"""
from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import nullcontext
from datetime import datetime

from . import agents, roles, rules, workspace as worktrees  # stats 连带导入 sqlite3、uuid，只在验收、退回和交付时才导入
from .messages import agent_msg, environment_language, language, msg
from .hc import Hc, HcError, matches_member
from .store import CONDUCTOR, RESERVED_NAMES, Ensemble, EnsembleError, all_ensembles, leading_tag, parse_mentions, state_root

# 同时在场的成员上限：settings.OPTIONS 的 member_limit（默认 5）
TERMINAL_NAME_LIMIT = 32  # hc 接受的终端名最长 32 个字符（超过时 hc run 报 bad name）
TERMINAL_PREFIX = "ens-0000-"  # 终端名 = ens-<合奏编号末 4 位>-<成员名>
NAME_MAX = TERMINAL_NAME_LIMIT - len(TERMINAL_PREFIX)  # 成员名最长 23：加上前缀正好 32
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,%d}$" % (NAME_MAX - 1))


def shorter_name(name: str) -> str:
    """把过长的成员名截到上限，去掉末尾的 - 和 _（名字里本来就不合规的字符不管，只给长度的建议）。"""
    return name[:NAME_MAX].rstrip("-_") or name[:NAME_MAX]
UNFINISHED = ("claimed", "returned")


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


SPACE_LABEL = "herdr.space"


def space_of(info: dict) -> str | None:
    """The Herdr space a terminal is shown in, from the label the core keeps on terminals in a tab.

    None for a terminal without a pane (one started with hc run --bg) or when hc gave nothing."""
    space = ((info or {}).get("labels") or {}).get(SPACE_LABEL)
    return space if isinstance(space, str) and space else None


def next_shift(e: Ensemble, members: dict, meta: dict, why: str, detail: str | None = None) -> None:
    """A new conductor shift begins: count it in ensemble.json and post one line on the board.

    The shift number and its start are what the board's conductor row shows. Ensembles from before
    shifts were counted start at 1. The caller holds the lock and saves meta afterwards."""
    old = int(meta.get("conductor_shift") or 1)
    from . import tickets

    tickets.record(meta)
    meta["conductor_shift"] = old + 1
    meta["conductor_since"] = now()
    # detail: an automatic shift says why and when the note was written, in the same one post (autoshift.py)
    _append(e, members, msg("scribe"), msg("shift_note", old, old + 1, detail or msg(why)), kind="conductor_shift",
            notify=[], shift=old + 1, **({"auto": True} if detail else {}))


def conductor_program(info: dict) -> str | None:
    app = (info.get("status") or {}).get("app")
    if app:
        return app
    argv = (info.get("foreground") or {}).get("argv") or []
    program = os.path.basename(argv[0]) if argv else None
    return program if program in agents.PRESETS else None


# 开场和收场 -----------------------------------------------------------------


def create(title: str, terminal: str, cwd: str, check: str | None = None, *, scope: dict, trust_workspace: bool = True,
           left_out_user_said: list | None = None) -> Ensemble:
    import secrets

    try:
        info = Hc().get(terminal) or {}
    except HcError:
        info = {}
    program, space = conductor_program(info), space_of(info)
    root = state_root()
    root.mkdir(parents=True, exist_ok=True)
    while True:
        ens_id = time.strftime("%m%d-%H%M-") + secrets.token_hex(2)
        path = root / ens_id
        try:
            path.mkdir()
            break
        except FileExistsError:
            continue
    e = Ensemble(path)
    with e.lock():
        created = now()
        scope = {**scope, "updated_at": created, "updated_seq": 0}
        e.save_meta({"id": ens_id, "title": title, "scope": scope, "created": created, "cwd": cwd, "check": check,
                     "trust_workspace": trust_workspace, "lang": language.get() or environment_language(), "ended": False,
                     "conductor_shift": 1, "conductor_since": created, **({"space": space} if space else {})})
        from . import tickets

        meta = e.meta()
        if tickets.record(meta, cwd):
            e.save_meta(meta)
        conductor = _member_record(role="conductor", terminal=terminal, agent=None, model=None,
                                   workspace=cwd, task=None, seq=0, launched=False)
        conductor["conductor_program"] = program
        e.save_members({CONDUCTOR: conductor})
        e.save_tasks({"next": 1, "tasks": []})
        e.board_path.touch()
        from . import memory

        memory.note_request(e, scope["request"], CONDUCTOR)
        fields = _left_out_fields(e, {CONDUCTOR: conductor}, None, scope, left_out_user_said)
        if fields:
            meta = e.meta()
            meta["scope"] = {**scope, **fields}
            e.save_meta(meta)
    _write_shims(e)
    from . import settings
    settings.start(e)
    return e


def _project_root(cwd: str) -> str:
    import subprocess

    path = os.path.realpath(cwd)
    try:
        top = subprocess.check_output(["git", "-C", path, "rev-parse", "--show-toplevel"],
                                      stderr=subprocess.DEVNULL, text=True, timeout=3).rstrip("\n")
    except (OSError, subprocess.SubprocessError):
        return path
    return os.path.realpath(top)


def _in_directory(cwd: str, candidates: Iterable[tuple[Ensemble, dict]]) -> Iterator[tuple[Ensemble, dict]]:
    cwd = os.path.realpath(cwd)
    project = None
    for e, meta in candidates:
        directory = meta.get("cwd")
        if not directory:
            continue
        if os.path.realpath(directory) != cwd:
            if project is None:
                project = _project_root(cwd)
            if _project_root(directory) != project:
                continue
        yield e, meta


def active_in_directory(cwd: str) -> list[Ensemble]:
    candidates = []
    opened = ((e, meta) for e in all_ensembles() if not (meta := e.meta()).get("ended"))
    for e, _ in _in_directory(cwd, opened):
        try:
            modified = e.board_path.stat().st_mtime_ns
        except FileNotFoundError:
            modified = (e.path / "ensemble.json").stat().st_mtime_ns
        candidates.append((modified, e.id, e))
    return [e for _, _, e in sorted(candidates, reverse=True)]


def _reopen_window() -> float:
    try:
        window = float(os.environ.get("ENSEMBLE_REOPEN_WINDOW", "43200"))
    except ValueError:
        raise EnsembleError(msg("new_reopen_window_invalid")) from None
    if not 0 <= window < float("inf"):
        raise EnsembleError(msg("new_reopen_window_invalid"))
    return window


def _recent_ended(cwd: str) -> Iterator[Ensemble]:
    """这个目录里在重开时限内结束的合奏，最近结束的在前。"""
    window = _reopen_window()
    if not window:
        return
    current = time.time()
    recent = []
    for e in all_ensembles():
        meta = e.meta()
        if not meta.get("ended"):
            continue
        try:
            ended_at = time.mktime(time.strptime(meta.get("ended_at", ""), "%Y-%m-%d %H:%M:%S"))
        except (ValueError, TypeError, OverflowError):
            continue
        if 0 <= current - ended_at <= window:
            recent.append((ended_at, (e.path / "ensemble.json").stat().st_mtime_ns, e.id, e, meta))
    ordered = ((e, meta) for _, _, _, e, meta in sorted(recent, reverse=True))
    for e, _ in _in_directory(cwd, ordered):
        yield e


def recent_ended_in_directory(cwd: str) -> Ensemble | None:
    return next(_recent_ended(cwd), None)


def conducted_by(e: Ensemble, terminal: str | None) -> bool:
    return bool(terminal) and (e.members().get(CONDUCTOR) or {}).get("terminal") == terminal


def own_in_directory(cwd: str, terminal: str | None) -> Ensemble | None:
    """这个终端在本目录指挥的合奏：先找未结束的，再找重开时限内结束的。"""
    if not terminal:
        return None
    for e in active_in_directory(cwd):
        if conducted_by(e, terminal):
            return e
    return next((e for e in _recent_ended(cwd) if conducted_by(e, terminal)), None)


def conductor_loss(posts: list[dict], terminal: str | None) -> dict | None:
    for p in reversed(posts):
        if p.get("kind") in ("conductor_back", "reopen"):
            break
        if p.get("kind") == "conductor_lost" and p.get("terminal") == terminal:
            return p
    return None


def reuse_conductor(e: Ensemble, hc: Hc, terminal: str, *, scope: dict | None = None,
                    left_out_user_said: list | None = None) -> tuple[str, str | None] | None:
    """返回处理结果和原指挥终端。传入 scope 时重开已结束的合奏。"""
    reopening = scope is not None
    with e.lock():
        meta = e.meta()
        if bool(meta.get("ended")) != reopening:
            return None
        members = e.members()
        conductor = members.get(CONDUCTOR)
        if not conductor:
            return None
        old = conductor["terminal"]
        if old == terminal and not reopening:
            if not meta.get("space") and (space := space_of(hc.get(terminal))):
                meta["space"] = space
                e.save_meta(meta)
            return "reused", old
        info = hc.get(old) if old and old != terminal else None
        if not reopening and info is not None and info.get("state") != "finished":
            raise EnsembleError(msg("new_active_conductor", e.id, old))
        caller = hc.get(terminal)
        if not caller or caller.get("state") != "live":
            raise EnsembleError(msg("preflight_terminal_unknown", terminal))
        if any(name != CONDUCTOR and member["terminal"] == terminal and not member["dismissed"]
               for name, member in members.items()):
            raise EnsembleError(msg("new_takeover_member", e.id, terminal))
        conductor.update(terminal=terminal, conductor_program=conductor_program(caller),
                         last_nudged_seq=conductor["last_read_seq"])
        # The ensemble belongs to its space: a new conductor elsewhere does not move it.
        # An ensemble from before spaces were recorded takes the new conductor's space.
        if not meta.get("space") and (space := space_of(caller)):
            meta["space"] = space
            e.save_meta(meta)
        for key in ("last_push", "waiter"):
            conductor.pop(key, None)
        e.save_members(members)
        if reopening:
            _append(e, members, msg("scribe"), msg("reopen_note"), kind="reopen", notify=[])
            _append_scope(e, members, meta, scope, user_said=left_out_user_said)
            meta["ended"] = False
            meta.pop("ended_at", None)
            from . import tickets

            tickets.record(meta)
            e.save_meta(meta)
            return "reopened", old if info is not None else None
        loss = conductor_loss(e.posts(), old)
        _append(e, members, msg("scribe"),
                "A conductor is back. The previous stop notice no longer applies. "
                "Wait for the conductor's directions before starting new work.",
                kind="conductor_back", supersedes=loss["seq"] if loss else None,
                notify=[n for n in (loss or {}).get("mentions", ()) if n in members and not members[n]["dismissed"]])
        next_shift(e, members, meta, "shift_takeover")
        e.save_meta(meta)
        return "takeover", old if info is not None else None


def _write_shims(e: Ensemble) -> None:
    """成员用的 ens 启动脚本。单独放一个目录，免得把整个虚拟环境的 bin（里面有 python）塞进成员的 PATH。"""
    import shlex

    bin_dir = e.path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("ens", "ensemble"):
        shim = bin_dir / name
        shim.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m ensemble "$@"\n')
        shim.chmod(0o755)


def _member_record(*, role, terminal, agent, model, workspace, task, seq, launched, effort=None) -> dict:
    return {"role": role, "terminal": terminal, "agent": agent, "model": model, "effort": effort, "workspace": workspace,
            "task": task, "last_read_seq": seq, "last_nudged_seq": seq, "launched": launched, "dismissed": False}


def end(e: Ensemble, *, user: bool = False) -> list[str]:
    """把合奏标为结束，返回还在场的成员名字。不替指挥让成员离场。"""
    with e.lock():
        meta = e.meta()
        members = e.members()
        if not meta.get("ended"):
            if user:
                _append(e, members, "user", msg("end_user_note"), kind="user_end", notify=[])
            meta["ended"] = True
            meta["ended_at"] = now()
            e.save_meta(meta)
        return [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]


def leave_conductorless(e: Ensemble) -> list[str]:
    """ens new --fresh --keep-old：合奏留着，指挥走了。

    在场成员收到一条和指挥终端结束时同样的通知（kind conductor_lost），指挥的终端记录清空：
    投递进程看到指挥换了，把这条通知送到后退出；以后任何 agent 终端都能用 ens new -e 接任。
    返回在场成员的名字。
    """
    with e.lock():
        members = e.members()
        present = [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]
        if present:
            text = " ".join([*(f"@{n}" for n in present),
                             "The conductor has moved to a new ensemble and left this one without a conductor. "
                             "Finish the step you are on, commit or save your work, post your state as a [checkpoint], "
                             "then stop and wait. Start no new work and do not poll."])
            _append(e, members, msg("scribe"), text, kind="conductor_lost", urgent=True, terminal="")
            members = e.members()
        members[CONDUCTOR]["terminal"] = ""
        e.save_members(members)
        return present


# 身份 ---------------------------------------------------------------------


def who_is(e: Ensemble, terminal: str | None) -> str | None:
    """当前终端在名册里的名字；不是在场成员时返回 None。"""
    if not terminal:
        return None
    for name, m in e.members().items():
        if m["terminal"] == terminal and not m["dismissed"]:
            return name
    return None


def require_member(e: Ensemble, terminal: str | None) -> str:
    who = who_is(e, terminal)
    if who is None:
        raise EnsembleError(msg("invalid_member", terminal or msg("outside_hc"), e.id))
    return who


def require_conductor(e: Ensemble, terminal: str | None, action: str) -> None:
    if require_member(e, terminal) != CONDUCTOR:
        raise EnsembleError(msg("only_conductor", action))


# 任务清单 -------------------------------------------------------------------


def _find_task(tasks: dict, task_id: str) -> dict:
    for t in tasks["tasks"]:
        if t["id"] == task_id:
            return t
    raise EnsembleError(msg("no_task", task_id))


def _open_task(tasks: dict, task_id: str) -> dict:
    task = _find_task(tasks, task_id)
    if task["state"] != "open":
        raise EnsembleError(msg("not_open", task_id, task["state"], task["owner"]))
    return task


def _new_task(tasks: dict, title: str, blocked_by: list[str], tickets: list[str] | None = None) -> dict:
    for b in blocked_by:
        _find_task(tasks, b)
    task = {"id": f"E-{tasks['next']}", "title": title, "owner": None, "state": "open",
            "brief_seq": None, "result_seq": None, "blocked_by": list(blocked_by)}
    if tickets:
        task["tickets"] = list(tickets)
    tasks["next"] += 1
    tasks["tasks"].append(task)
    return task


def add_task(e: Ensemble, title: str, blocked_by: list[str], tickets: list[str] | None = None) -> dict:
    with e.lock():
        tasks = e.tasks()
        task = _new_task(tasks, title, blocked_by, tickets)
        if task["id"] == "E-1":
            from . import guard
            guard.start(e)
        e.save_tasks(tasks)
        return task


def assign(e: Ensemble, who: str, name: str, brief: "str | Callable[[], str]", task_id: str | None = None,
           ticket_refs: list[str] | None = None, ticket_despite: dict[str, str] | None = None) -> dict:
    """把一个新任务（或一个 open 任务）交给在场的成员：发任务说明帖并点它的名，它的终端和对话都保留。

    ticket_refs：这个任务做的工单；不给时从任务说明里认（见 tickets.choose）。"""
    if who != CONDUCTOR:
        raise EnsembleError(msg("only_conductor", msg("assign_action")))
    if e.meta().get("ended"):  # 不需要任务说明的检查先做，免得白等标准输入
        raise EnsembleError(msg("ensemble_ended", e.id))
    early = e.members().get(name)
    if name == CONDUCTOR or early is None or early["dismissed"]:
        raise EnsembleError(msg("assign_not_present", name, _present(e.members())))
    early_task = next((t for t in e.tasks()["tasks"] if t["id"] == early.get("task")), None)
    if early_task and early_task["owner"] == name and early_task["state"] in UNFINISHED:
        raise EnsembleError(msg("assign_busy", name, early_task["id"], early_task["state"]))
    if task_id:
        _open_task(e.tasks(), task_id)
    brief = (brief() if callable(brief) else brief).strip()
    if not brief:
        raise EnsembleError(msg("empty_brief"))
    from . import tickets

    existing = next((t for t in e.tasks()["tasks"] if t["id"] == task_id), None) if task_id else None
    linked, ticket_notes, keeps = tickets.choose(e, ticket_refs, brief, existing, ticket_despite)
    with e.lock():
        if e.meta().get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        members, tasks = e.members(), e.tasks()
        member = members.get(name)
        if name == CONDUCTOR or member is None or member["dismissed"]:
            raise EnsembleError(msg("assign_not_present", name, _present(members)))
        current = next((t for t in tasks["tasks"] if t["id"] == member.get("task")), None)
        if current and current["owner"] == name and current["state"] in UNFINISHED:
            raise EnsembleError(msg("assign_busy", name, current["id"], current["state"]))
        task = _open_task(tasks, task_id) if task_id else _new_task(tasks, brief.splitlines()[0][:80], [])
        from . import memory

        # 成员的对话还在，但入场后记下的偏好和决定没有通知过它：随任务说明再带一次
        carried = memory.member_lines(e)
        if linked:
            task["tickets"] = [t["id"] for t in linked]
            tickets.store_keeps(e, task, keeps)
        carried = "\n\n".join(x for x in (carried, tickets.member_text(e, linked)) if x)
        text = f"@{name} {brief}"
        # 点名只看任务说明本身，带上的原话里有 @ 也不算
        p = _append(e, members, who, text + (f"\n\n{carried}" if carried else ""), task=task["id"], kind="brief",
                    notify=parse_mentions(text))
        task.update(owner=name, state="claimed", brief_seq=p["seq"])
        member["task"] = task["id"]
        if task["id"] == "E-1":
            from . import guard
            guard.start(e)
        e.save_tasks(tasks)
        e.save_members(members)
    lines = ticket_notes + tickets.start(e, linked, name, keeps, task["id"]) \
        + tickets.records_warning(e, brief, dict(member, name=name))
    return dict(task, seq=p["seq"], ticket_lines=lines)


MIN_OPENED = 12


def check_opened(task_id: str, opened: str) -> str:
    """--opened 的说明至少 12 个字符，且不能只是任务编号或 done 的重复。"""
    text = " ".join(opened.split())
    rest = re.sub(r"E-?\d+|done|accepted|ok", "", text, flags=re.I)
    if len(text) < MIN_OPENED or not re.sub(r"[\W_]+", "", rest):
        raise EnsembleError(msg("opened_too_short", MIN_OPENED))
    return text


def accept(e: Ensemble, task_id: str, opened: str | None = None, *, ticket_lines: list[str] | None = None,
           keeps: dict | None = None, unverified_lines: list[str] | None = None,
           left_open: list[dict] | None = None) -> dict:
    from . import stats, tickets
    from . import unverified as unv

    with e.lock():
        tasks, members = e.tasks(), e.members()
        task = _find_task(tasks, task_id)
        _require_reported(task)
        task["state"] = "accepted"
        tickets.store_keeps(e, task, keeps or {})
        stats.record(task, "accepted")
        kept = unv.add_open(e, left_open or [])
        merged = [msg("unverified_line_merged", item["item"], ref) for item, ref, again in kept if again]
        settled = unv.settle(e, accepted_now=task_id)
        reviewed = _watch_reviewed(e, task)
        text = f"[accepted] {task_id}" + (f"\nOpened: {opened}" if opened else "") + \
            "".join(f"\n{line}" for line in [*(unverified_lines or []), *merged, *settled, *(ticket_lines or []),
                                              *([reviewed] if reviewed else [])])
        _append(e, members, CONDUCTOR, text, task=task_id, kind="accept", **({"opened": opened} if opened else {}))
        e.save_tasks(tasks)
        return {**task, "watch_reviewed": reviewed} if reviewed else task


def _watch_reviewed(e: Ensemble, task: dict) -> str | None:
    """验收的是 ens watch brief 给的审阅任务时，顺手记为审阅过（watch.accepted）。调用者拿着锁。"""
    from . import watch

    seq = task.get("brief_seq")
    if not seq:
        return None
    brief = next((p for p in e.posts(seq - 1) if p["seq"] == seq), None)
    return watch.accepted(e, brief["text"], task["id"], time.time()) if brief else None


# 多快的验收算「快速」：settings.OPTIONS 的 fast_accept_seconds（默认 120 秒）
HEREDOC_WORDS = r"(?P<q>['\"]?)(?:EOF|EOT|END)(?P=q)"
_RESIDUE = re.compile(rf"^{HEREDOC_WORDS}(?:\s*$|\s*[;&|)<>])")


# Traces the shell leaves when a brief on the command line had backticks inside double quotes: the shell ran
# each backticked word as a command and put its output (usually nothing) in its place. An error the shell
# printed counts only as the shell prints it, not quoted (a brief may quote "command not found: ens").
_CJK = r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]"
SHELL_TRACES = [
    ("empty", re.compile(r"(?<!`)``(?!`)")),
    ("gap", re.compile(rf"{_CJK}[ \t]{{2,}}{_CJK}|(?<=\S)[ \t]{{2,}}{_CJK}|{_CJK}[ \t]{{2,}}(?=[a-z])|(?<=[a-z,])[ \t]{{2,}}(?=[a-z])")),
    ("error", re.compile(r"\b(?:zsh|bash|sh):\s*(?:command not found|no such file or directory|permission denied|parse error)|"
                         r"(?<![\w“\"'`(])command not found:\s*\S|\w:\s*command not found\b(?![”\"'`])", re.I)),
]


def check_shell_traces(text: str) -> str:
    """Refuse a brief given on the command line that shows signs of shell command substitution."""
    for kind, rx in SHELL_TRACES:
        for line in text.splitlines():
            m = rx.search(line.strip())
            if m:
                at = line.strip()
                start = max(0, m.start() - 20)
                raise EnsembleError(msg("brief_shell_traces", msg(f"brief_trace_{kind}"), at[start:m.end() + 20]))
    return text


def check_heredoc_residue(text: str) -> str:
    """stdin 读来的文字若以没有独立成行的 heredoc 结束词收尾，就拒绝发布。"""
    lines = [line for line in text.splitlines() if line.strip()]
    if lines and _RESIDUE.match(lines[-1].strip()):
        raise EnsembleError(msg("heredoc_residue", lines[-1].strip()))
    return text


def stdin_wait_seconds() -> float:
    """How long a command waits for stdin data (seconds); ENSEMBLE_STDIN_WAIT overrides, for tests."""
    try:
        return float(os.environ.get("ENSEMBLE_STDIN_WAIT", "5"))
    except ValueError:
        return 5.0


def read_stdin(what: str = "text") -> str:
    """Read all of stdin, but never wait forever.

    A terminal is refused at once. A pipe or file must deliver its first data within stdin_wait_seconds(),
    and must not then go quiet for that long before it ends. what is "brief" or "text" and picks the usage line.
    """
    import select

    stdin = sys.stdin
    try:
        fd = stdin.fileno()
    except (AttributeError, ValueError, OSError):  # not backed by a descriptor (tests, embedded use)
        return stdin.read()
    if os.isatty(fd):
        raise EnsembleError(msg(f"stdin_tty_{what}"))
    wait = stdin_wait_seconds()
    chunks: list[bytes] = []
    while True:
        ready, _, _ = select.select([fd], [], [], wait)
        if not ready:
            raise EnsembleError(msg(f"stdin_none_{what}" if not chunks else "stdin_open", f"{wait:g}"))
        data = os.read(fd, 65536)
        if not data:
            break
        chunks.append(data)
    return b"".join(chunks).decode(getattr(stdin, "encoding", None) or "utf-8", errors="replace")


def read_piped(what: str = "text") -> str:
    return check_heredoc_residue(read_stdin(what))


def fast_accept_seconds(e: Ensemble, task_id: str) -> int | None:
    """交付帖不满 120 秒、之后没有审阅成员或只读成员在该任务下发过帖时，返回交付到现在的秒数。"""
    from . import settings

    if not settings.option(e, "fast_accept_statement"):
        return None  # 设置里关掉了「快速验收要写理由」
    limit = float(settings.option(e, "fast_accept_seconds"))
    task = _find_task(e.tasks(), task_id)
    seq = task.get("result_seq")
    if not seq or task.get("state") != "reported":
        return None
    done = next((p for p in e.posts(seq - 1) if p["seq"] == seq), None)
    if done is None:
        return None
    age = time.time() - time.mktime(time.strptime(done["time"], "%Y-%m-%d %H:%M:%S"))
    if age >= limit:
        return None
    members = e.members()
    for p in e.posts(seq):
        if p.get("task") == task_id and members.get(p["agent"], {}).get("member_role") in ("review", "look"):
            return None
    return max(0, round(age))


def recently_told(e: Ensemble, task_id: str, seconds: int = 60) -> int | None:
    """指挥在最近 seconds 秒内是否已就同一任务点过它的负责人；返回那条帖子的编号。"""
    task = _find_task(e.tasks(), task_id)
    owner = task.get("owner")
    if not owner:
        return None
    cutoff = time.time() - seconds
    for p in reversed(e.posts(max(0, e.last_seq() - 30))):
        if p["seq"] <= (task.get("result_seq") or 0):
            return None  # 成员交付之前的帖子（包括派活的简报）不算纠正
        if p["agent"] == CONDUCTOR and p.get("task") == task_id and owner in p.get("mentions", []):
            if time.mktime(time.strptime(p["time"], "%Y-%m-%d %H:%M:%S")) >= cutoff:
                return p["seq"]
            return None
    return None


def return_task(e: Ensemble, task_id: str, reason: str, attach: list[str] | None = None, *,
                ticket_lines: list[str] | None = None, keeps: dict | None = None) -> dict:
    """打回一个已报告完成的任务，并在看板上点负责人的名，让它知道原因。attach 是要附上的文件。"""
    from . import notes, stats, tickets

    sources = notes.check(e, CONDUCTOR, attach)
    with e.lock():
        tasks, members = e.tasks(), e.members()
        task = _find_task(tasks, task_id)
        _require_reported(task)
        owner = members.get(task["owner"] or "")
        mention = f"@{task['owner']} " if owner and not owner["dismissed"] else ""
        text = f"{mention}[returned] {task_id} {reason}" + "".join(f"\n{line}" for line in ticket_lines or [])
        tickets.store_keeps(e, task, keeps or {})
        stored = notes.store(e, sources, e.last_seq() + 1, task_id, CONDUCTOR)
        try:
            post = _append(e, members, CONDUCTOR, _with_attachments(text, stored), task=task_id, kind="return",
                           **({"attachments": stored} if stored else {}))
        except BaseException:
            notes.remove(stored)
            raise
        task["state"] = "returned"
        stats.record(task, "returned")
        e.save_tasks(tasks)
        return post


def _with_attachments(text: str, stored: list[dict]) -> str:
    from . import notes

    return text + "\n\n" + notes.lines(stored) if stored else text


def drop_task(e: Ensemble, task_id: str, reason: str, *, ticket_lines: list[str] | None = None,
              keeps: dict | None = None) -> dict:
    """作废一个任务（状态记为 dropped）。已验收的不能作废；有负责人时在看板上点它的名，让它停手。"""
    from . import tickets

    with e.lock():
        tasks, members = e.tasks(), e.members()
        task = _find_task(tasks, task_id)
        if task["state"] == "accepted":
            raise EnsembleError(msg("drop_accepted", task_id))
        if task["state"] == "dropped":
            raise EnsembleError(msg("drop_again", task_id))
        owner = members.get(task["owner"] or "")
        present = bool(owner) and not owner["dismissed"]
        text = (f"@{task['owner']} " if present else "") + f"[dropped] {task_id}" + (f" {reason}" if reason else "") + \
            "".join(f"\n{line}" for line in ticket_lines or [])
        tickets.store_keeps(e, task, keeps or {})
        task["state"] = "dropped"
        post = _append(e, members, CONDUCTOR, text, task=task_id, kind="drop")
        if present and owner["task"] == task_id:
            owner["task"] = None
            e.save_members(members)
        e.save_tasks(tasks)
        return post


def _require_reported(task: dict) -> None:
    if task["state"] != "reported":
        raise EnsembleError(msg("not_reported", task['id'], task['state']))


# 看板 ---------------------------------------------------------------------


def _append(e: Ensemble, members: dict, who: str, text: str, *, task: str | None = None, kind: str | None = None,
            notify: list[str] | None = None, **fields) -> dict:
    """校验点名、取下一个序号、追加一行。调用者必须持有锁。"""
    mentions: list[str] = []
    names = parse_mentions(text) if notify is None else notify
    for name in names:
        if name == "user":
            continue
        if name == "all":
            targets = [n for n, m in members.items() if not m["dismissed"]]
        elif name not in members:
            raise EnsembleError(msg("unknown_mention", name, _present(members)))
        elif members[name]["dismissed"]:
            raise EnsembleError(msg("left_mention", name, _present(members)))
        else:
            targets = [name]
        for t in targets:
            if t != who and t not in mentions:
                mentions.append(t)
    post = {"seq": e.last_seq() + 1, "agent": who, "text": text, "time": now(), "mentions": mentions, **fields}
    if kind:
        post["kind"] = kind
    if task:
        post["task"] = task
    e.append_post(post)
    return post


def request_text(scope: dict) -> str:
    """给「用户原话」一栏的单行文字：目标在前，最近一句话不同时接在后面。"""
    goal, request = rules.scope_goal(scope), scope["request"]
    return goal if goal.strip() == request.strip() else msg("request_both", goal, request)


def scope_core(scope: dict, goal: str | None = None) -> dict:
    """范围里由指挥填写的四项。goal 缺省时沿用 scope 里已有的目标。"""
    return {"goal": goal or rules.scope_goal(scope), **{key: scope[key] for key in ("request", "done_when", "left_out")}}


def set_title(e: Ensemble, title: str) -> None:
    with e.lock():
        meta = e.meta()
        if meta.get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        meta["title"] = title
        e.save_meta(meta)


def scope_text(scope: dict | None) -> str:
    if not scope:
        return msg("scope_missing")
    left_out = scope["left_out"]
    state = scope.get("left_out_state")
    if state == "proposed":
        left_out += msg("left_out_pending_note", scope.get("left_out_q", ""))
    elif state == "agreed":
        left_out += msg("left_out_agreed_note", scope.get("left_out_q", ""))
    elif state == "user_said":
        left_out += msg("left_out_user_said_note")
        for x in scope.get("left_out_said") or []:
            who = msg("left_out_said_by_conductor") if x["by"] == CONDUCTOR else x["by"]
            ref = msg("left_out_said_request") if x["n"] == "request" else f"ens said #{x['n']}"
            left_out += "\n  " + msg("left_out_said_line", ref, x["quote"], who, x["at"][5:16], x["ago"] // 60)
    goal, request = rules.scope_goal(scope), scope["request"]
    if goal.strip() == request.strip():
        text = msg("scope_text", request, scope["done_when"], left_out)
    else:
        text = msg("scope_text_goal", goal, request, scope["done_when"], left_out)
    if updated_at := scope.get("updated_at"):
        text += "\n" + msg("scope_updated", updated_at)
    return text


def left_out_is_none(text: str) -> bool:
    return text.strip().casefold().rstrip(".。") in ("nothing", "none", "无")


def left_out_pending(scope: dict | None) -> bool:
    """范围里「不做的部分」是指挥提的、用户还没同意的。旧合奏没有这个字段，按已生效算。"""
    return bool(scope) and scope.get("left_out_state") == "proposed"


def update_scope(e: Ensemble, scope: dict | None, *, left_out_user_said: list | None = None) -> None:
    with e.lock():
        meta = e.meta()
        if meta.get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        if scope is None:
            current = meta.get("scope")
            if not current:
                raise EnsembleError(msg("scope_missing"))
            scope = scope_core(current)
        _append_scope(e, e.members(), meta, scope, user_said=left_out_user_said)
        e.save_meta(meta)


def _left_out_fields(e: Ensemble, members: dict, previous: dict | None, scope: dict, user_said: list | None) -> dict:
    """决定新范围里「不做的部分」的状态。新的或改过的一行要用户同意：开一个问题；没改过的沿用原来的状态。

    调用者必须持有锁。返回要并进范围的字段，同时撤回不再适用的旧问题。
    """
    line = scope["left_out"]
    same = bool(previous) and previous["left_out"] == line
    old_q = previous.get("left_out_q") if previous and previous.get("left_out_state") == "proposed" else None
    if left_out_is_none(line):
        fields = {}
    else:
        fields = None
        if user_said:  # 指挥说用户亲口说过：引的条目要对得上，对不上就当提议问用户
            from . import memory

            evidence, refused = memory.check_exclusion(e, line, user_said, scope.get("request"))
            if refused is None:
                fields = {"left_out_state": "user_said", "left_out_said": evidence}
        if fields is None and same:
            fields = {k: previous[k] for k in ("left_out_state", "left_out_q", "left_out_said") if k in previous}
        if fields is None and user_said and refused:
            scope["left_out_said_refused"] = refused
    if old_q and (fields is None or fields.get("left_out_q") != old_q):
        _append(e, members, msg("scribe"), msg("left_out_withdrawn", old_q), kind="withdraw", q=old_q, notify=[])
    if fields is None:
        question = _ask(e, members, msg("left_out_question", request_text(scope), line)
                        + (("\n" + msg("left_out_said_refused_note", scope["left_out_said_refused"]))
                           if scope.get("left_out_said_refused") else ""),
                        [msg("left_out_agree"), msg("left_out_decline")], None, left_out=line)
        fields = {"left_out_state": "proposed", "left_out_q": question["q"],
                  **({"left_out_said_refused": scope["left_out_said_refused"]} if scope.get("left_out_said_refused") else {})}
    return fields


def _append_scope(e: Ensemble, members: dict, meta: dict, scope: dict, *, user_said: list | None = None) -> None:
    previous = meta.get("scope")
    # 只改最近的要求时目标不动；--goal 才换目标；第一次记下范围时目标就是那句要求
    goal = scope.get("goal") or (rules.scope_goal(previous) if previous else scope["request"])
    scope = scope_core(scope, goal)
    scope.update(_left_out_fields(e, members, meta.get("scope"), scope, user_said))
    _record_scope(e, members, meta, scope, CONDUCTOR, [])
    from . import memory

    memory.note_request(e, scope["request"], CONDUCTOR)


def _record_scope(e: Ensemble, members: dict, meta: dict, scope: dict, who: str, notify: list[str],
                  lead: str = "") -> dict:
    scope = {**scope, "updated_at": now()}
    previous = meta.get("scope")
    if previous and scope["left_out"] == previous["left_out"]:
        scope["left_out_confirmed_at"] = time.time()
    text = lead + scope_text(scope)
    if previous:
        text += "\n\n" + msg("scope_previous") + "\n" + scope_text(previous)
    post = _append(e, members, who, text, kind="scope", notify=notify, scope=scope)
    meta["scope"] = {**scope, "updated_seq": post["seq"]}
    return post


def _present(members: dict) -> str:
    return msg("separator").join(n for n, m in members.items() if not m["dismissed"])


URGENT_AGENTS = ("claude", "codex")


def shown_mentions(member: dict) -> set[int]:
    """Mentions the member read out of order with `ens show N`: they count as read, but the member's
    read position for other posts does not move."""
    return set(member.get("read_mentions") or ())


def mark_shown(e: Ensemble, who: str, seqs: Iterable[int]) -> None:
    """`ens show N` of a post that mentions the caller counts that mention as read."""
    with e.lock():
        members = e.members()
        member = members.get(who)
        if not member:
            return
        new = sorted(shown_mentions(member) | {s for s in seqs if s > member["last_read_seq"]})
        if new != sorted(shown_mentions(member)):
            member["read_mentions"] = new
            e.save_members(members)


def unread_hint(e: Ensemble, who: str, member: dict) -> str:
    """收到通知不算已读，只看 ens read 记下的位置，以及用 ens show 单独看过的点名。"""
    shown = shown_mentions(member)
    ids = [f"#{p['seq']}" for p in e.posts(member["last_read_seq"]) if who in p.get("mentions", [])
           and p["seq"] not in shown]
    return msg("unread_hint", len(ids), " ".join(ids)) if ids else ""


def post(e: Ensemble, who: str, text: str, task_id: str | None = None, *,
         force: bool = False, urgent: bool = False, attach: list[str] | None = None,
         unverified: list[str] | None = None, all_verified: bool = False, defects: list[str] | None = None) -> dict:
    """发一条帖子。成员发 [done] 时顺手把它的任务设为 reported。attach 是要附上的文件，
    复制进状态目录的 notes/，帖子末尾每个附件一行。"""
    from . import notes

    if urgent and who != CONDUCTOR:
        raise EnsembleError(msg("urgent_conductor"))
    text = text.strip()
    if not text:
        raise EnsembleError(msg("empty_post"))
    if re.match(r"^(?:@[a-z0-9_-]+\s+)?(?:\[[a-z]+\]\s+)?--task(?:=|\s+)E-\d+\b", text):
        raise EnsembleError(msg("task_outside"))
    declared = None
    if unverified or all_verified:
        from . import unverified as unv

        if unverified and all_verified:
            raise EnsembleError(msg("unverified_both"))
        if who == CONDUCTOR or leading_tag(text) != "done":
            raise EnsembleError(msg("unverified_only_done"))
        declared = unv.clean(unverified)
    found = None
    if defects:
        from . import unverified as unv

        if who == CONDUCTOR:
            raise EnsembleError(msg("defect_member_only"))
        if not task_id and leading_tag(text) != "done":
            raise EnsembleError(msg("defect_needs_task"))
        found = unv.clean(defects)
        text = text + "\n\n" + unv.defect_marker(found)
    if declared is not None:
        text = text + "\n\n" + unv.marker_line(declared)
    sources = notes.check(e, who, attach)
    # 成员报告完成那一刻它的对话有多长，给 ens stats 用；读会话文件可能慢，不在锁里做
    delivered = None
    if who != CONDUCTOR and leading_tag(text) == "done":
        from . import stats

        delivered = stats.delivery(e, who)
    with e.lock():
        if e.meta().get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        members, tasks = e.members(), e.tasks()
        reporting = None
        if task_id:
            _find_task(tasks, task_id)
        if who != CONDUCTOR and leading_tag(text) == "done":
            if not force and (hint := unread_hint(e, who, members[who])):
                shown, _ = _read_locked(e, who, None, 2**31 - 1, members)
                details = "\n".join(f"#{p['seq']} {p['agent']}: {p['text']}" for p in shown
                                     if who in p.get("mentions", []))
                raise EnsembleError(msg("done_unread") + "\n" + details + "\n" + msg("done_unread_retry"))
            mine = [t for t in tasks["tasks"] if t["owner"] == who]
            if task_id:
                reporting = _find_task(tasks, task_id)
                if reporting["owner"] != who:
                    raise EnsembleError(msg("not_owner", task_id, reporting['owner'] or msg("nobody")))
            else:
                open_ones = [t for t in mine if t["state"] in UNFINISHED] or [t for t in mine if t["state"] == "reported"]
                if len(open_ones) > 1:
                    ids = msg("separator").join(t["id"] for t in open_ones)
                    raise EnsembleError(msg("many_tasks", ids))
                reporting = open_ones[0] if open_ones else None
            if reporting:
                task_id = reporting["id"]
        claimer = None
        if who == CONDUCTOR and task_id:
            # 指挥带 --task 发帖、任务还是 open、帖子恰好点了一位在场成员：这条帖子就是派活，任务交给它
            names = [name for name in parse_mentions(text) if name not in (who, "user")]
            task = _find_task(tasks, task_id)
            if (task["state"] == "open" and len(names) == 1 and names[0] in members
                    and not members[names[0]]["dismissed"]):
                claimer = names[0]
        stored = notes.store(e, sources, e.last_seq() + 1, task_id, who)
        try:
            p = _append(e, members, who, _with_attachments(text, stored), task=task_id,
                        **({"urgent": True} if urgent else {}), **({"attachments": stored} if stored else {}),
                        **({"unverified": declared} if declared is not None else {}),
                        **({"defects": found} if found is not None else {}))
        except BaseException:
            notes.remove(stored)
            raise
        if reporting:
            reporting["state"] = "reported"
            reporting["result_seq"] = p["seq"]
            reporting["delivered"] = delivered
            e.save_tasks(tasks)
        if claimer:
            task.update(owner=claimer, state="claimed", brief_seq=p["seq"])
            members[claimer]["task"] = task_id
            e.save_tasks(tasks)
            e.save_members(members)
        return p


def questions(posts: list[dict], *, include_answered: bool = False) -> dict[str, dict]:
    """按提问顺序列出问题。用户改过答案时只保留最后一次。撤回的问题不再等回答。"""
    result = {}
    for p in posts:
        if p.get("kind") == "question":
            result[p["q"]] = dict(p)
        elif p.get("kind") in ("answer", "withdraw") and p["q"] in result:
            if include_answered:
                result[p["q"]]["answer"] = p["text"]
                if p["kind"] == "withdraw":
                    result[p["q"]]["withdrawn"] = True
            else:
                del result[p["q"]]
    return result


def ask(e: Ensemble, text: str, options: list[str], task: str | None, **fields) -> dict:
    if not text.strip() or any(not option.strip() for option in options):
        raise EnsembleError(msg("empty_question"))
    with e.lock():
        if task:
            _find_task(e.tasks(), task)
        return _ask(e, e.members(), text, options, task, **fields)


def _ask(e: Ensemble, members: dict, text: str, options: list[str], task: str | None, **fields) -> dict:
    existing = questions(e.posts(), include_answered=True)
    number = max((int(q[2:]) for q in existing), default=0) + 1
    return _append(e, members, CONDUCTOR, text, kind="question", task=task, notify=[],
                   q=f"Q-{number}", **({"options": options} if options else {}), **fields)


AGREE_WORDS = ("同意", "agree", "yes", "y", "是", "好", "ok")
DECLINE_WORDS = ("不同意", "decline", "no", "n", "否", "不")


def _verdict(text: str, options: list[str]) -> str | None:
    word = text.strip().casefold().rstrip(".。!！")
    agree = {w.casefold() for w in (*AGREE_WORDS, *options[:1])}
    decline = {w.casefold() for w in (*DECLINE_WORDS, *options[1:2])}
    return "agree" if word in agree else "decline" if word in decline else None


def answer(e: Ensemble, q: str, text: str, via: str | None, *, previous: int | None = None,
           from_tickets: bool = False) -> dict:
    """from_tickets: the answer comes from the ticket system where the question was asked (tickets.check)."""
    if not text.strip():
        raise EnsembleError(msg("empty_answer"))
    with e.lock():
        posts = e.posts()
        question = questions(posts, include_answered=True).get(q)
        if not question:
            raise EnsembleError(msg("no_question", q))
        if question.get("withdrawn"):
            raise EnsembleError(msg("question_withdrawn", q))
        if "left_out" in question and via is not None:
            raise EnsembleError(msg("left_out_answer_refused", q))
        if question.get("ticket_question") and not from_tickets:
            where = question["ticket_question"].get("where") or {}
            raise EnsembleError(msg("tickets_answer_elsewhere", q, where.get(language.get() or environment_language()) or
                                    next(iter(where.values()), "")))
        latest = next((p for p in reversed(posts) if p.get("kind") == "answer" and p["q"] == q), None)
        if latest and latest["text"] == text:
            return latest
        seq = latest["seq"] if latest else 0
        if previous is not None and previous != seq:
            raise EnsembleError(msg("answer_changed", q, seq))
        asker = question["agent"]
        members = e.members()
        post = _append(e, members, "user", text, kind="answer", q=q,
                       notify=[] if via == asker else [asker], **({"via": via} if via else {}))
        if "left_out" in question:
            _decide_left_out(e, members, question, text)
        return post


def _decide_left_out(e: Ensemble, members: dict, question: dict, text: str) -> None:
    """用户回答了「不做的部分」的问题：同意就生效，不同意就从范围里去掉并通知所有人。调用者必须持有锁。"""
    meta = e.meta()
    scope = meta.get("scope")
    q = question["q"]
    if not scope or scope.get("left_out_q") != q or scope.get("left_out_state") not in ("proposed", "agreed"):
        return
    verdict = _verdict(text, question.get("options", []))
    if verdict == "agree" and scope["left_out_state"] == "proposed":
        new = scope_core(scope)
        _record_scope(e, members, meta, {**new, "left_out_state": "agreed", "left_out_q": q}, msg("scribe"), ["all"],
                      msg("left_out_agreed_lead", q) + "\n\n")
    elif verdict == "decline":
        new = scope_core(scope)
        new.update(left_out=msg("left_out_none"), left_out_declined=scope["left_out"])
        _record_scope(e, members, meta, new, msg("scribe"), ["all"],
                      msg("left_out_declined_lead", q, scope["left_out"]) + "\n\n")
    elif verdict is None and scope["left_out_state"] == "proposed":
        _append(e, members, msg("scribe"), msg("left_out_free_answer", q), kind="left_out_open", q=q, notify=[])
        return
    else:
        return
    e.save_meta(meta)


def read(e: Ensemble, who: str | None, since: int | None, budget: int) -> tuple[list[dict], int]:
    """返回 (这次要打印的帖子, 之后还剩几条)。

    who 是在场成员时推进它的游标，但只推进到这次实际处理的最后一条。
    读的人自己发的帖子不打印、不计入「还剩几条」，游标照常越过它们。
    """
    with e.lock():
        members = e.members()
        return _read_locked(e, who, since, budget, members)


def _read_locked(e: Ensemble, who: str | None, since: int | None, budget: int, members: dict):
    start = since if since is not None else (members[who]["last_read_seq"] if who else 0)
    posts = e.posts(start)
    shown, used, handled, i = [], 0, 0, 0
    while i < len(posts):
        p = posts[i]
        if who and p["agent"] == who:
            handled = p["seq"]
            i += 1
            continue
        if shown and used + len(p["text"]) > budget:
            break
        shown.append(p)
        used += len(p["text"])
        handled = p["seq"]
        i += 1
    if who and handled > members[who]["last_read_seq"]:
        members[who]["last_read_seq"] = handled
        if shown_mentions(members[who]):
            later = sorted(s for s in shown_mentions(members[who]) if s > handled)
            if later:
                members[who]["read_mentions"] = later
            else:
                members[who].pop("read_mentions", None)
        e.save_members(members)
    return shown, sum(1 for p in posts[i:] if not (who and p["agent"] == who))


# 入场和离场 -----------------------------------------------------------------


def shares_workspace_for_editing(member: dict, cwd: str) -> bool:
    return (not member["dismissed"] and member["role"] == "member" and member["workspace"] == cwd
            and member.get("member_role", member.get("model_role")) in roles.FILE_CHANGING_ROLES)


def shared_editors(members: dict, cwd: str) -> int:
    return sum(shares_workspace_for_editing(m, cwd) for m in members.values())


def free_name(name: str, members: dict) -> str:
    """用过的名字的第一个空闲变体：name2、name3……（名字本来以数字结尾时，先去掉那串数字）。"""
    base = name.rstrip("0123456789") or name
    n = 2
    while True:
        candidate = f"{base[:NAME_MAX - len(str(n))]}{n}"
        if candidate not in members and candidate not in RESERVED_NAMES and NAME_RE.match(candidate):
            return candidate
        n += 1


def add_member(e: Ensemble, who: str, hc: Hc, *, name: str, agent: str, brief: "str | Callable[[], str]", model: str | None = None,
               effort: str | None = None, workspace: str | None = None, task_id: str | None = None,
               role: str | None = None, exact_name: bool = False, differs: list[str] | None = None,
               ticket_refs: list[str] | None = None, ticket_despite: dict[str, str] | None = None) -> dict:
    """把任务说明写上看板，再用 hc run 请一位成员入场。返回它的名册记录。

    名字在这场合奏里用过时（在场或已离场），改用第一个空闲变体（name2、name3……），
    返回值的 renamed_from 记下原来要的名字；exact_name 为真时照旧拒绝。
    differs: 指挥为这位成员选了和设置里这一角色不同的程序、模型或努力程度时，列出是哪几项，看板据此标出。"""
    requested = name
    if workspace not in (None, "inherit", "worktree"):
        raise EnsembleError(msg("bad_workspace"))
    if name in RESERVED_NAMES or name == "user":
        raise EnsembleError(msg("reserved", name))
    if not NAME_RE.match(name):
        if len(name) > NAME_MAX and NAME_RE.match(shorter_name(name)):
            raise EnsembleError(msg("name_too_long", name, len(name), NAME_MAX, shorter_name(name)))
        raise EnsembleError(msg("invalid_name", name, NAME_MAX))
    if not e.meta().get("scope"):  # 不需要任务说明的检查先做，免得白等标准输入
        raise EnsembleError(msg("scope_missing"))
    brief = (brief() if callable(brief) else brief).strip()
    if not brief:
        raise EnsembleError(msg("empty_brief"))
    from . import tickets

    existing = next((t for t in e.tasks()["tasks"] if t["id"] == task_id), None) if task_id else None
    linked, ticket_notes, keeps = tickets.choose(e, ticket_refs, brief, existing, ticket_despite)
    defaults = {}
    from_role = False
    if role:
        explicit_model = model is not None
        model, effort, defaults = roles.select(agent, role, model, effort)
        from_role = not explicit_model and "model" in defaults
    with e.lock():
        meta = e.meta()
        if not meta.get("scope"):
            raise EnsembleError(msg("scope_missing"))
        members, tasks = e.members(), e.tasks()
        if name in members:
            if exact_name:
                raise EnsembleError(msg("name_taken", name, free_name(name, members)))
            name = free_name(name, members)
        present = [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]
        from . import settings

        limit = int(settings.option(e, "member_limit"))
        if len(present) >= limit:
            done = [f"{name} ({member.get('task') or '-'})" for name, member in members.items()
                    if name != CONDUCTOR and not member["dismissed"] and
                    (tasks.get("tasks") and any(task["id"] == member.get("task") and task["state"] == "accepted"
                                                   for task in tasks["tasks"]) or
                     any(leading_tag(p["text"]) == "done" and p.get("task") == member.get("task")
                         and p.get("agent") == name for p in e.posts()))]
            if done:
                guidance = ("；可以离场：" + "、".join(done) + "。运行 ens dismiss <name> 离场。" if language.get() == "zh"
                            else "; ready to leave: " + ", ".join(done) + ". Run ens dismiss <name> to dismiss one.")
            else:
                guidance = ("；所有在场成员仍在工作，指挥可以等待，或用 ens limits 查看上限。" if language.get() == "zh"
                            else "; every present member is still working. Wait, or run ens limits to view the limit.")
            raise EnsembleError(msg("member_limit", len(present), limit, guidance))
        if task_id:
            task = _open_task(tasks, task_id)
        else:
            task = _new_task(tasks, brief.splitlines()[0][:80], [])
        if linked:
            task["tickets"] = [t["id"] for t in linked]
            tickets.store_keeps(e, task, keeps)
        # 名册里先记下这位成员（终端还没有），任务说明才能点它的名
        members[name] = _member_record(role="member", terminal=None, agent=agent, model=model,
                                       workspace=meta["cwd"], task=task["id"], seq=0, launched=True, effort=effort)
        default_worktree = workspace is None and role in roles.FILE_CHANGING_ROLES
        isolated = workspace == "worktree" or (default_worktree and worktrees.has_head_commit(meta["cwd"]))
        member = members[name]
        if role:
            member["member_role"] = role
        if differs:
            member["differs_from_setting"] = list(differs)
        member["parent"] = members[who]["terminal"]
        if defaults and agent not in agents.PRESETS:
            member["role_options"] = True
        if from_role and agent == "codex":
            member["model_role"] = role
        if "session" in agents.PRESETS.get(agent, {}):
            import uuid
            member["session_id"] = str(uuid.uuid4())
        elif agent == "codex":
            member["started"] = time.time()
        if isolated:
            member.update(worktrees.create(meta["cwd"], e.id, name))
        shared_editor = shares_workspace_for_editing(member, meta["cwd"])
        shared_warning = workspace == "inherit" and shared_editor and shared_editors(members, meta["cwd"]) > 1
        try:
            command = _member_command(e, member)
            p = _append(e, members, who, f"@{name} {brief}", task=task["id"], kind="brief")
        except EnsembleError:
            if isolated:
                worktrees.remove(meta["cwd"], member)
            raise
        task.update(owner=name, state="claimed", brief_seq=p["seq"])
        # 任务说明随首条消息送到，不用再通知，也不算未读
        members[name]["last_read_seq"] = members[name]["last_nudged_seq"] = p["seq"]
        if not task_id and task["id"] == "E-1":
            from . import guard
            guard.start(e)
        e.save_tasks(tasks)
        e.save_members(members)

    from . import memory

    carried = "\n\n".join(x for x in (memory.member_lines(e), tickets.member_text(e, linked)) if x)
    message = rules.first_message(title=meta["title"], name=name, task=task["id"], seq=p["seq"], brief=brief,
                                  branch=member.get("branch"), scope=meta["scope"], shared_editor=shared_editor,
                                  carried=carried)
    if agent == "codex":
        message = _marker(e, name) + message
    try:
        terminal = _run_member(e, hc, name, member, command, message)
    except HcError as err:
        with e.lock():
            members, tasks = e.members(), e.tasks()
            del members[name]
            t = _find_task(tasks, task["id"])
            t.update(owner=None, state="open")
            e.save_members(members)
            e.save_tasks(tasks)
            _append(e, members, who, msg("add_error", name, task['id'], err.message), task=task["id"])
        if isolated:
            worktrees.remove(meta["cwd"], member)
        raise EnsembleError(msg("launch_failed", name, err.message))
    with e.lock():
        members = e.members()
        members[name]["terminal"] = terminal
        e.save_members(members)
        result = dict(members[name], name=name)
    # 成员起来了才改票的状态：起不来时票不该显示有人在做
    result["ticket_lines"] = ticket_notes + tickets.start(e, linked, name, keeps, task["id"]) \
        + tickets.records_warning(e, brief, dict(members[name], name=name))
    if name != requested:
        result["renamed_from"] = requested
    if role and not defaults and model is None:
        result["role_notice"] = msg("role_missing", agent, role)
    if shared_warning:
        result["workspace_notice"] = msg("workspace_parallel_editors")
    elif default_worktree and not isolated:
        result["workspace_notice"] = msg("workspace_shared_no_commit", name)
    if agent == "codex" and not isolated and (workspace == "inherit" or default_worktree) \
            and worktrees.is_repository(meta["cwd"]):
        # Codex's sandbox keeps `.git` of the shared directory read-only: every commit there asks the user.
        result["codex_commit_notice"] = msg("codex_shared_commit", name)
    return result


def _marker(e: Ensemble, name: str) -> str:
    return agent_msg("marker", e.id, name)


def _member_command(e: Ensemble, m: dict, resume: bool = False) -> str:
    dirs = worktrees.git_dirs(m["workspace"]) if m.get("branch") and m["agent"] == "codex" else None
    return agents.command_line(m["agent"], model=m["model"], effort=m.get("effort"), state_dir=str(e.path),
                               git_dirs=dirs, session_id=m.get("session_id"), resume=resume,
                               role_options=m.get("role_options", False))


def _run_member(e: Ensemble, hc: Hc, name: str, m: dict, command: str, message: str | None) -> str:
    argv = rules.launch_argv(command=command, bin_dir=str(e.path / "bin"), ens_id=e.id, message=message)
    return hc.run(name=f"ens-{e.id[-4:]}-{name}", labels={"ensemble": e.id, "ensemble.name": name},
                  parent=m["parent"], cwd=m["workspace"], argv=argv)


def switch_model(e: Ensemble, who: str, hc: Hc, name: str, model: str | None, effort: str | None, force: bool,
                 *, role: str | None = None) -> str:
    if name == CONDUCTOR:
        raise EnsembleError(msg("switch_conductor"))
    if who not in (CONDUCTOR, name):
        raise EnsembleError(msg("switch_self"))
    if not (model or effort or role):
        raise EnsembleError(msg("switch_required"))
    m = e.members().get(name)
    if not m or m["dismissed"]:
        raise EnsembleError(msg("already_left", name) if m else msg("not_found", name))
    if m["agent"] not in agents.PRESETS:
        raise EnsembleError(msg("switch_preset", msg("separator").join(agents.PRESETS)))
    terminal = m["terminal"]
    info = hc.get(terminal) if terminal else None
    if not terminal and m.get("launched"):
        raise EnsembleError(msg("not_running", name))
    if ((info or {}).get("status") or {}).get("state") == "working" and not force:
        raise EnsembleError(msg("working", name))
    sid = agents.find_session(m, info or {}, _marker(e, name))
    parent = m.get("parent") or (info or {}).get("parent")
    if not isinstance(parent, str) or not parent:
        raise EnsembleError(msg("no_parent", name))
    notice = ""
    if role:
        model, effort, defaults = roles.select(m["agent"], role, model, effort)
        if not defaults:
            notice = msg("role_missing", m["agent"], role) + "\n"
    else:
        model, effort = model or m["model"], effort or m.get("effort")
    new = dict(m, session_id=sid, parent=parent, model=model, effort=effort)
    command = _member_command(e, new, resume=True)
    # ens wait 收到退出信号后也要拿锁注销，结束旧终端时不能持锁。
    if terminal:
        _end_terminal(hc, terminal)
    with e.lock():
        members = e.members()
        current = members[name]
        if current["terminal"] != terminal or current["dismissed"]:
            raise EnsembleError(msg("terminal_changed", name))
        current.update(session_id=sid, parent=parent, terminal=None, launched=False,
                       last_nudged_seq=current["last_read_seq"])
        current.pop("waiter", None)
        current.pop("startup_prompt", None)
        current.pop("trust_attempt", None)
        current.pop("model_role", None)
        try:
            address = _run_member(e, hc, name, new, command, None)
        except HcError as err:
            e.save_members(members)
            raise EnsembleError(msg("restart_failed", err.message))
        current.update(terminal=address, model=new["model"], effort=new["effort"])
        e.save_members(members)
    note = msg("model_changed", name, m["model"] or msg("default"), m.get("effort") or msg("default"),
               new["model"] or msg("default"), new["effort"] or msg("default"))
    # 恢复失败的程序会在几秒内退出（以前 ens model 遇到这种情况照样报成功）。
    # 等一小会儿看新终端还在不在，不在就照实说，并给出接下来能做什么。
    exited = _await_start(hc, address, float(os.environ.get("ENSEMBLE_MODEL_WAIT", MODEL_START_WAIT)))
    with e.lock():
        members = e.members()
        if exited is None:
            _append(e, members, who, note, kind="model", notify=[])
            return notice + msg("new_terminal_address", note, address)
        code, last = exited
        failure = msg("model_restart_exited", name, address, code if code is not None else "-", last or "-")
        _append(e, members, who, note + "\n" + failure, kind="model", notify=[])
    raise EnsembleError(notice + failure)


MODEL_START_WAIT = 8.0


def _await_start(hc: Hc, address: str, seconds: float) -> tuple[int | None, str] | None:
    """新终端在 seconds 秒内结束时返回 (退出码, 屏幕最后一行)；一直在跑返回 None。"""
    deadline = time.monotonic() + seconds
    while True:
        try:
            info = hc.get(address)
        except HcError:
            info = None
        if not info or info.get("state") != "live":
            try:
                lines = [line.strip() for line in hc.screen(address).splitlines() if line.strip()]
            except HcError:
                lines = []
            return (info or {}).get("exit_code"), lines[-1] if lines else ""
        if time.monotonic() >= deadline:
            return None
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))


def _dialog_state(info: dict) -> str:
    status = info.get("status") or {}
    records = info.get("records") or {}
    blocked = [key for key in ("startup/update", "startup/trust") if (records.get(key) or {}).get("state") == "blocked"]
    return " / ".join(filter(None, [info.get("state"), status.get("state"), *blocked])) or msg("terminal_gone")


def role_model_error(hc: Hc, m: dict, info: dict) -> str | None:
    """Codex reports a rejected startup model as a turn error and stays open."""
    role, model = m.get("model_role"), m.get("model")
    status = info.get("status") or {}
    if not (role and model and status.get("app") == "codex" and status.get("state") == "error"):
        return None
    try:
        screen = " ".join(hc.screen(m["terminal"]).split())
    except HcError:
        return None
    if (f"model list doesn't include `{model}`" in screen
            or f"The '{model}' model is not supported" in screen):
        return msg("role_model_unavailable", m["name"], role, model)
    return None


def startup_dialog(ens_id: str, name: str, member: dict, info: dict) -> dict | None:
    """Describe a live dialog using structured hc evidence only."""
    if (name == CONDUCTOR or member["dismissed"] or info.get("state") != "live"
            or not matches_member(info, ens_id, name, member)):
        return None
    status = info.get("status") or {}
    records = {key: rec for key, rec in (info.get("records") or {}).items() if rec.get("state") == "blocked"}
    agent = agents.trust_prompt(info)
    cwd = None
    if agent and agent == member["agent"]:
        kind, evidence = "trust", records.get("startup/trust", status)
        cwd = _terminal_cwd(info)
        if cwd and os.path.isabs(cwd):
            cwd = os.path.realpath(cwd)
    elif "startup/update" in records:
        kind, evidence = "update", records["startup/update"]
    else:
        blocked = list(records.items())
        if status.get("state") == "blocked":
            blocked.insert(0, ("", status))
        if not blocked:
            return None
        kind, evidence = "unknown", blocked[0][1]
        for key, rec in blocked:
            category = {"startup/permission": "permission", "startup/question": "question"}.get(key, rec.get("kind"))
            if category in ("permission", "question"):
                kind = category
                evidence = rec
                break
    terminal = member["terminal"]
    previous = member.get("startup_prompt") or {}
    same_dialog = (previous.get("kind") == kind and previous.get("terminal", terminal) == terminal
                   and previous.get("cwd") == cwd)
    at = previous.get("at") if same_dialog and kind != "trust" else None
    if at is None:
        at = evidence.get("updated_at") or evidence.get("at")
        if at is None and evidence is status:
            at = info.get("status_ms")
    if isinstance(at, (int, float)) and 0 < at < float("inf"):
        at = at / 1000 if at >= 10**12 else at
    elif isinstance(at, str):
        try:
            at = datetime.fromisoformat(at).timestamp()
        except (ValueError, OverflowError, OSError):
            at = None
    else:
        at = None
    if at is None and same_dialog:
        at = previous.get("at")
    dialog = {"kind": kind, "terminal": terminal, "at": at if at is not None else time.time()}
    if cwd and os.path.isabs(cwd):
        dialog["cwd"] = cwd
    return dialog


def remember_startup(e: Ensemble, name: str, observed_member: dict, dialog: dict | None) -> None:
    if dialog == observed_member.get("startup_prompt"):
        return
    with e.lock():
        members = e.members()
        member = members.get(name)
        if (not member or member["dismissed"] or e.meta().get("ended")
                or member["terminal"] != observed_member["terminal"]
                or member.get("startup_prompt") != observed_member.get("startup_prompt")):
            return
        if dialog:
            member["startup_prompt"] = dialog
        else:
            member.pop("startup_prompt", None)
        e.save_members(members)


def startup_notice(e: Ensemble, hc: Hc, m: dict, wait: float, *, allow_automatic: bool = True) -> str | None:
    """自动确认本场的工作目录，或记录启动信任提示供看板显示。"""
    name, terminal = m["name"], m["terminal"]
    deadline = time.monotonic() + wait
    accepted_notice = None
    while wait > 0:
        try:
            info = hc.get(terminal) or {}
        except HcError:
            return None
        if model_error := role_model_error(hc, m, info):
            raise EnsembleError(model_error)
        dialog = startup_dialog(e.id, name, m, info)
        if dialog and dialog["kind"] == "trust":
            notice = None
            if allow_automatic and _can_auto_trust(e, e.meta(), name, m, dialog.get("cwd")):
                try:
                    accepted_notice = trust(e, hc, name, automatic=m)
                    if m.get("model_role"):
                        continue
                    return accepted_notice
                except (EnsembleError, HcError) as err:
                    notice = str(err)
                    try:
                        dialog = startup_dialog(e.id, name, m, hc.get(terminal) or {})
                    except HcError:
                        return notice
            remember_startup(e, name, m, dialog)
            return notice
        remember_startup(e, name, m, dialog)
        if dialog:
            age = max(0, int(time.time() - dialog["at"]))
            return msg("terminal_dialog", name, msg(f"dialog_{dialog['kind']}"), msg("survey_secs", age), terminal)
        status = info.get("status") or {}
        if (time.monotonic() >= deadline
                or (m.get("model_role") and info.get("state") == "finished")
                or (status and (not m.get("model_role") or status.get("state") == "done"))):
            break
        time.sleep(0.3)
    return accepted_notice


def _terminal_cwd(info: dict) -> str | None:
    return (info.get("foreground") or {}).get("cwd") or info.get("cwd")


def _can_auto_trust(e: Ensemble, meta: dict, name: str, member: dict, actual: str | None) -> bool:
    cwd = member["workspace"]
    return (bool(meta.get("trust_workspace")) and bool(actual)
            and (cwd == meta["cwd"] or member.get("branch") == f"ens/{e.id}/{name}")
            and os.path.realpath(actual) == os.path.realpath(cwd))


def waiting_for_trust(ens_id: str, members: dict, get_info):
    for name, member in members.items():
        terminal = member["terminal"]
        if name == CONDUCTOR or member["dismissed"] or not terminal or member["agent"] not in agents.PRESETS:
            continue
        info = get_info(terminal) or {}
        if matches_member(info, ens_id, name, member) and agents.trust_prompt(info) == member["agent"]:
            cwd = _terminal_cwd(info) or member["workspace"]
            yield name, member, cwd


def trust(e: Ensemble, hc: Hc, name: str, *, decline: bool = False, automatic: dict | None = None,
          expected: dict | None = None, expected_cwd: str | None = None, card: list | None = None) -> str:
    """核对当前提示，只发送一次按键。自动确认只用于刚由 ens add 启动的终端。"""
    with e.lock():
        members, meta = e.members(), e.meta()
        m = members.get(name)
        if name == CONDUCTOR or not m or m["dismissed"] or not m["terminal"] or meta.get("ended"):
            raise EnsembleError(msg("trust_target", name))
        if expected and any(m[key] != expected[key] for key in ("terminal", "agent", "workspace")):
            raise EnsembleError(msg("terminal_changed", name))
        terminal, agent, cwd = m["terminal"], m["agent"], m["workspace"]
        if agent not in agents.PRESETS:
            raise EnsembleError(msg("trust_custom", name, terminal))
        if m.get("trust_attempt") == terminal:
            raise EnsembleError(msg("trust_pending", terminal))
        info = hc.get(terminal) or {}
        if not matches_member(info, e.id, name, m) or agents.trust_prompt(info) != agent:
            raise EnsembleError(msg("trust_wrong", name, _dialog_state(info)))
        actual = _terminal_cwd(info)
        if not actual or not os.path.isabs(actual):
            raise EnsembleError(msg("trust_card"))
        dialog = startup_dialog(e.id, name, m, info)
        if card is not None and (not dialog or dialog != m.get("startup_prompt")
                                 or card != [terminal, agent, cwd, os.path.realpath(actual), dialog["at"]]):
            raise EnsembleError(msg("trust_card"))
        if automatic is not None:
            if (terminal != automatic["terminal"] or cwd != automatic["workspace"]
                    or not _can_auto_trust(e, meta, name, m, actual)):
                raise EnsembleError(msg("trust_mismatch", name, cwd, actual or msg("unavailable")))
        else:
            recorded_cwd = (m.get("startup_prompt") or {}).get("cwd")
            expected_cwd = expected_cwd or recorded_cwd
            cwd = actual
            if expected_cwd and os.path.realpath(cwd) != os.path.realpath(expected_cwd):
                raise EnsembleError(msg("trust_mismatch", name, expected_cwd, cwd))
        prompt = agents.PRESETS[agent]["trust"]
        if decline and "no" not in prompt:
            raise EnsembleError(msg("trust_manual_decline", terminal))
        # A key may reach the terminal even if hc times out. Persist the claim
        # before the first key, and keep it on every unconfirmed exit.
        for step, key in enumerate(prompt["no" if decline else "yes"]):
            if step:
                time.sleep(0.1)
                fresh = hc.get(terminal) or {}
                if startup_dialog(e.id, name, {**m, "startup_prompt": dialog}, fresh) != dialog:
                    raise EnsembleError(msg("trust_card"))
            if "focus" in prompt and not agents.trust_selected(hc.screen(terminal), prompt["focus"][step]):
                raise EnsembleError(msg("trust_unverified", terminal))
            if not step:
                m["trust_attempt"] = terminal
                e.save_members(members)
            hc.keys(terminal, [key])
        deadline = time.monotonic() + 2
        while True:
            after = hc.get(terminal)
            if not after or after.get("state") == "finished":
                if not decline:
                    raise EnsembleError(msg("trust_gone", name))
                break
            if (not decline and after.get("state") == "live" and matches_member(after, e.id, name, m)
                    and not agents.trust_prompt(after) and not startup_dialog(e.id, name, m, after)):
                break
            if time.monotonic() >= deadline:
                if decline:
                    raise EnsembleError(msg("trust_exit", name, _dialog_state(after)))
                raise EnsembleError(msg("trust_unchanged", name, terminal))
            time.sleep(0.1)

        if not decline:
            auto = automatic is not None
            note = msg("trust_auto" if auto else "trust_yes", name, cwd)
            m.pop("startup_prompt", None)
            m.pop("trust_attempt", None)
            e.save_members(members)
            _append(e, members, CONDUCTOR if auto else "user", note, kind="trust", notify=[],
                    member=name, cwd=cwd, automatic=auto)
            return note

        # 只有确认程序已退出才把任务退回，绝不为拒绝信任而强杀一个仍在运行的进程。
        del members[name]
        tasks = e.tasks()
        reopened = []
        for task in tasks["tasks"]:
            if task["owner"] == name and task["state"] in UNFINISHED:
                task.update(owner=None, state="open")
                reopened.append(task["id"])
        e.save_tasks(tasks)
        e.save_members(members)
        note = msg("trust_no", name, cwd, msg("separator").join(reopened))
        _append(e, members, "user", note, kind="error", task=m["task"], notify=[])
    if after:
        hc.rm(terminal)
    if m.get("branch"):
        worktrees.remove(meta["cwd"], m)
    return note


def latest_delivery_text(e: Ensemble, name: str) -> str:
    """成员最近一条 checkpoint 或 done 帖的正文；没有时返回空字符串。"""
    for p in reversed(e.posts()):
        if p.get("agent") == name and leading_tag(p.get("text", "")) in ("checkpoint", "done"):
            return p["text"]
    return ""


def land(e: Ensemble, name: str, check: str | None, at: str | None = None, *, twice: bool = False) -> str:
    meta = e.meta()
    with worktrees.land_lock(meta["cwd"]):
        member = e.members().get(name)
        if not member or member["dismissed"] or not member.get("branch"):
            raise EnsembleError(msg("no_worktree", name))
        named = None if at else worktrees.named_commit(member, latest_delivery_text(e, name))
        commit, temporary = worktrees.plan(member, at, named)

        def record(text, before, evidence):
            from . import guard
            with e.lock():
                if evidence["merged"]:
                    guard.landed(e, before, evidence["target_sha"])
                tag = "land" if evidence["merged"] else "landcheck"
                members = e.members()
                post = _append(e, members, CONDUCTOR, f"[{tag}] {text}", kind="land", notify=[],
                               member=name, task=member.get("task"), **evidence)
                current = members.get(name)
                if evidence["merged"] and evidence.get("continues") and current and not current["dismissed"]:
                    _append(e, members, CONDUCTOR,
                            agent_msg("land_partial_notice", name, evidence["at"], member["base_branch"],
                                      evidence["target_sha"], post["seq"]),
                            kind="land_notice", task=member.get("task"))
                    current["landed_at"] = {"at": evidence["at"], "sha": evidence["target_sha"], "seq": post["seq"]}
                    e.save_members(members)
                elif evidence["merged"] and current and current.pop("landed_at", None):
                    e.save_members(members)

        from . import tickets

        task = next((t for t in e.tasks()["tasks"] if t["id"] == member.get("task")), None)
        warn = tickets.branch_changes(e, task) if task else []
        summary = worktrees.land(meta["cwd"], member, check if check is not None else meta.get("check"), record,
                                 at=commit if temporary else None, temporary=temporary, twice=twice)
        extra = warn + (tickets.restore(e, task) if task else [])
        return summary + "".join(f"\n{line}" for line in extra)


def land_queue(e: Ensemble, names: list[str], check: str | None, *, twice: bool = False) -> tuple[str, bool]:
    """按顺序合入几位成员，每位都在前一位的结果之上。

    某位冲突或检查失败时照常记录、点它的名让它变基，然后接着合入下一位。合入后的检查失败时
    （基准分支已经前进），后面的不再合入。返回 (每位一行的总结, 是否全部合入)。
    """
    members = e.members()
    for name in names:
        m = members.get(name)
        if not m or m["dismissed"] or not m.get("branch"):
            raise EnsembleError(msg("no_worktree", name))
    if len(set(names)) != len(names):
        raise EnsembleError(msg("land_queue_repeat"))
    lines, stopped, landed = [], False, 0
    for name in names:
        if stopped:
            lines.append(msg("land_queue_not_tried", name))
            continue
        try:
            text = land(e, name, check, twice=twice)
        except EnsembleError as err:
            print(err, file=sys.stderr)
            if getattr(err, "merged", False):
                lines.append(msg("land_queue_after_failed", name, _last_land(e, name)))
                stopped = True
                continue
            reason = getattr(err, "reason", None) or str(err).splitlines()[0]
            lines.append(msg("land_queue_skipped", name, reason))
            with e.lock():
                current = e.members()
                m = current.get(name)
                if m and not m["dismissed"] and not e.meta().get("ended"):
                    _append(e, current, CONDUCTOR, agent_msg("land_skipped_notice", name, m["base_branch"], reason),
                            kind="land_notice", task=m.get("task"))
            continue
        print(text)
        landed += 1
        lines.append(msg("land_queue_landed", name, _last_land(e, name)))
    return msg("land_queue_summary", landed, len(names)) + "\n" + "\n".join(lines), landed == len(names)


def _last_land(e: Ensemble, name: str) -> str:
    for p in reversed(e.posts()):
        if p.get("kind") == "land" and p.get("member") == name and p.get("merged"):
            return p["target_sha"][:12]
    return "-"


def landed_line(name: str, m: dict) -> str | None:
    """ens status 用：上次只合入了成员分支的一部分，而成员分支还没变基到那次合入之后。"""
    flag = m.get("landed_at")
    if not flag or m["dismissed"] or not m.get("branch"):
        return None
    try:
        if worktrees._is_ancestor(m["workspace"], flag["sha"], worktrees.branch_head(m)):
            return None
    except EnsembleError:
        return None
    return msg("status_landed_at", name, flag["at"][:12], m["base_branch"], flag["seq"])


def dismiss(e: Ensemble, hc: Hc, name: str, force: bool = False) -> dict:
    """让一位成员离场：结束并删除它的终端，名册里标为已离场。它没做完的任务退回 open。"""
    members = e.members()
    if name == CONDUCTOR:
        raise EnsembleError(msg("no_dismiss_conductor"))
    if name not in members:
        raise EnsembleError(msg("unknown_member", name, _present(members)))
    m = members[name]
    if m["dismissed"]:
        raise EnsembleError(msg("already_left", name))
    isolated = bool(m.get("branch"))
    cwd = e.meta()["cwd"]
    with worktrees.land_lock(cwd) if isolated else nullcontext():
        if isolated:
            worktrees.protect(m, force)
        if m["terminal"]:
            _end_terminal(hc, m["terminal"])
        if isolated:
            worktrees.remove(cwd, m, force)
        elif m["workspace"] == cwd:
            # 成员可能在两轮检查之间入场、改完文件又离场。
            from . import guard
            guard.check(e)
    with e.lock():
        members, tasks = e.members(), e.tasks()
        members[name]["dismissed"] = True
        members[name].pop("startup_prompt", None)
        members[name].pop("trust_attempt", None)
        reopened = []
        for t in tasks["tasks"]:
            if t["owner"] == name and t["state"] in UNFINISHED:
                t.update(owner=None, state="open")
                reopened.append(t["id"])
        e.save_members(members)
        e.save_tasks(tasks)
        note = msg("member_left", name) + (msg("back_open", msg("separator").join(reopened)) if reopened else "")
        _append(e, members, CONDUCTOR, note, kind="dismiss")
    return {"name": name, "terminal": m["terminal"], "reopened": reopened}


def _end_terminal(hc: Hc, terminal: str) -> None:
    """只针对名册里记着的、由 ens add 起的终端。终端已经不在时不算错。"""
    try:
        hc.kill(terminal)
    except HcError as err:
        if err.kind not in ("not_found", "finished"):
            raise EnsembleError(msg("kill_error", terminal, err.message))
    for attempt in range(10):
        try:
            hc.rm(terminal)
            return
        except HcError as err:
            if err.kind == "not_found":
                return
            if attempt == 9:
                raise EnsembleError(msg("rm_error", terminal, err.message))
            time.sleep(0.3)  # 程序刚被结束，hc 可能还没把终端标成 finished


def delivery_pid(e: Ensemble) -> int | None:
    """投递进程的进程号；没在运行时返回 None。"""
    try:
        pid = int((e.path / "delivery.pid").read_text())
        os.kill(pid, 0)
        return pid
    except (FileNotFoundError, ValueError, ProcessLookupError):
        return None
    except PermissionError:
        return pid


def leading_tag_is_done(post: dict, who: str) -> bool:
    """这条帖子是不是一位成员报告任务完成的 [done]。"""
    return who != CONDUCTOR and bool(post.get("task")) and leading_tag(post["text"]) == "done"
