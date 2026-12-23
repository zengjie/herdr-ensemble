"""指挥自动换班：指挥的对话到了硬线，场记自己安排换班，不等用户。

起因（12-18，survey-2026-12-18-095447.md 第 1 条）：agy 指挥 02:07 过了硬线，场记提醒一次，用户不在，到 09:53
对话已经 498k / 512k（97%），指挥还在派活。手动换班（refresh.py、relaunch.py）在 12-17 22:26 实测换成过一次。

数字的依据：指挥干活时对话每分钟约长 2k token（survey-2026-12-18-012429：00:45 的 313k 到 01:23 的 391k）。
agy 512k 窗口的硬线 85% 是 435k，10 分钟后约 455k（89%），离 agy 自己在 99% 到 101% 压缩还有 50k 以上；截止的
比例 92%（471k）留给一回合里长得特别快的情况。claude 1M 的硬线 70% 是 700k，10 分钟后约 720k，Claude Code 约在
735k 自己压缩，所以 claude 的截止比例只加 2 个百分点（720k）。等交接说明 5 分钟：12-17 那场四次 [context] 之后
指挥都在 2 分钟内登记了说明（#713、#790、#833、#983 之后）。

默认开：要解决的正是用户不在的时候（02:07 到 09:53）；默认关就得用户先想到去打开，那一次就不会有用。换班走的是
用户点「换班」同一条路（12-17 22:26 实测换成），没换成时原来的对话不动，看板再请用户手动换。

做法：
1. 场记量到指挥越过硬线（context.conductor_due 返回 2）时调用 arm()：自动换班开着、而且这个终端换得了，就给指挥
   发一条：现在更新并登记交接说明，把手上的事停在能停的地方，结束这一回合；ens 会在安全的时刻换班。
   记录写在 ensemble.json 的 auto_shift。
2. 投递进程每次查指挥（约 10 秒）调用 step()：
   - 等交接说明：指挥在越线后登记了新的（handoff_note.time 晚于越线时刻），或者等满 NOTE_WAIT 秒。
   - 等安全的时刻（safe()）：指挥终端这一回合结束了（hc 状态 idle 或 done，或者只剩后台 shell，见 refresh.turn_over），终端里没有在跑的 ens 命令
     （ens land 也是指挥的 ens 命令，所以合入进行中也算不安全），没有别的换班请求在进行。
   - 截止：越线后 DEADLINE 秒，或对话到了 deadline_tokens（硬线再加 7 个百分点，claude 加 2 个），到了就不再等
     ens 命令结束，直接排换班；refresh 仍等这一回合结束才打 /clear，因为往正在干活的程序里打字会混进它的回合。
   然后用 refresh.request 排上换班，和用户点「换班」是同一条路。
3. 换成了：一条换班帖（ops.next_shift 带 shift_detail()），写明第几班交给第几班、到线时的比例、交接说明是换班前
   几分钟写的。「等你处理的事」里什么都不出。没换成：等一分钟再试一次（RETRIES），仍不成就发一条给用户的帖子，
   看板在「等你处理的事」里出硬线那一行和手动的「换班」按钮。
4. 换不了（程序没有已知的原地命令，终端里也没有 ens conduct 能重启它）：看板上说一次，保留手动那一行。
5. 自动换班关着：和以前一样，看板出一行请用户换班；给指挥的提醒在越线后隔 15、30、60、120… 分钟重复
   （REPEAT_FIRST 起每次翻倍），因为 02:07 那一条之后再没有提醒。

6. 上一次自动换班后 30 分钟内（TOO_SOON）新对话又到了硬线：不再自动换（state held），说一次，看板出手动那一行。

auto_shift 记录：{"path": 这段对话的会话文件, "state": waiting|requested|done|failed|impossible|held|off,
"since": 越过硬线的时刻, "share": 那时的百分比, "deadline_tokens", "attempts", "requested", "retry_at",
"reason", "repeats", "next_at"}。对话换了（path 不同）或回到硬线以下时记录作废。
"""
from __future__ import annotations

import os
import subprocess
import time

from . import ops, settings
from .messages import agent_msg, msg, using_language
from .store import CONDUCTOR, Ensemble

NOTE_WAIT = 300.0      # 越线后等指挥写交接说明的秒数；环境变量 ENSEMBLE_AUTOSHIFT_NOTE_WAIT
DEADLINE = 600.0       # 越线后最多等安全时刻的秒数；环境变量 ENSEMBLE_AUTOSHIFT_DEADLINE
DEADLINE_EXTRA = {"claude": 0.02}  # 截止的比例 = 硬线 + 这么多（claude 约在 735k / 1M 自己压缩）
DEADLINE_EXTRA_DEFAULT = 0.07
RETRY_AFTER = 60.0
RETRIES = 1
REPEAT_FIRST = 900.0   # 关着时硬线提醒的第一次重复；之后每次翻倍
TOO_SOON = 1800.0      # 上一次自动换班后这么久之内新对话又到了硬线：不再自动换，免得一直换下去
# 指挥的对话在协调 agy swarm 时最多等到窗口的这个比例。agy 自己在 99% 到 101% 压缩；95% 时离那里还有约 20k
# （512k 窗口），够这一回合结束、换班的第一条消息进去。claude 不会带 agy swarm，用不上。
SWARM_CAP = 0.95
ACTIVE = ("waiting", "requested")
RESET_ACTIVE = ("pending", "sent", "go", "stopping", "launched")


def _seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def note_wait() -> float:
    return _seconds("ENSEMBLE_AUTOSHIFT_NOTE_WAIT", NOTE_WAIT)


def deadline() -> float:
    return _seconds("ENSEMBLE_AUTOSHIFT_DEADLINE", DEADLINE)


def enabled(e: Ensemble) -> bool:
    try:
        return bool(settings.option(e, "auto_shift"))
    except Exception:
        return False


def record(e: Ensemble) -> dict | None:
    rec = e.meta().get("auto_shift")
    return rec if isinstance(rec, dict) else None


def _save(e: Ensemble, rec: dict | None) -> None:
    """调用者拿着锁。"""
    meta = e.meta()
    if rec is None:
        meta.pop("auto_shift", None)
    else:
        meta["auto_shift"] = rec
    e.save_meta(meta)


def blocker(e: Ensemble, terminal: str, info: dict | None) -> str | None:
    """这个指挥终端换不了班的原因（给人看的一句）；换得了返回 None。和 refresh.request 用同一套判断。"""
    from . import refresh, relaunch

    app = ((info or {}).get("status") or {}).get("app")
    if refresh.reset_command(app) or relaunch.alive(e, terminal):
        return None
    return msg("autoshift_impossible", terminal, app or "unknown")


def deadline_tokens(entry: dict) -> int | None:
    window, hard = entry.get("window"), entry.get("limit_hard")
    if not hard:
        return None
    if not window:
        return round(hard * 1.08)
    extra = DEADLINE_EXTRA.get(entry.get("agent") or "", DEADLINE_EXTRA_DEFAULT)
    return min(window, hard + round(window * extra))


def arm(e: Ensemble, members: dict, entry: dict, info: dict | None, now: float) -> bool:
    """场记量到指挥刚越过硬线（每段对话一次）。返回 True 表示自动换班接手了，给指挥的提醒已经发出；
    False 时调用者照旧发硬线那一条。调用者拿着锁。"""
    terminal = (members.get(CONDUCTOR) or {}).get("terminal")
    if not terminal:
        return False
    share = round(entry["tokens"] * 100 / entry["window"]) if entry.get("window") else None
    base = {"path": entry.get("path"), "since": now, "share": share}
    if not enabled(e):
        _save(e, {**base, "state": "off", "repeats": 0, "next_at": now + REPEAT_FIRST})
        return False
    why = blocker(e, terminal, info) if info is not None else None  # 这一刻问不到 hc：先排上，排的时候再判断
    if why:
        _save(e, {**base, "state": "impossible", "reason": why})
        ops._append(e, members, msg("scribe"), msg("autoshift_impossible_post", why, e.id),
                    kind="auto_shift_impossible", notify=[])
        return False
    before = record(e) or {}
    if before.get("state") == "done" and now - float(before.get("done_at") or 0) < TOO_SOON:
        # 新对话一开场就在硬线以上（线设得太低，或程序自己的开销就这么大）：再换也一样。12-18 真实终端里
        # 把线调到 6% 时就这样，换完的对话第一次量就过了线。
        _save(e, {**base, "state": "held", "reason": "too soon"})
        ops._append(e, members, msg("scribe"), msg("autoshift_too_soon", round((now - before["done_at"]) / 60), e.id),
                    kind="auto_shift_impossible", notify=[])
        return False
    _save(e, {**base, "state": "waiting", "deadline_tokens": deadline_tokens(entry), "attempts": 0})
    from . import context

    note = e.meta().get("handoff_note")
    if not note or not note.get("path"):
        state = agent_msg("conductor_ctx_no_note")
    else:
        state = agent_msg("conductor_ctx_note", note["path"], time.strftime("%H:%M", time.localtime(note.get("time") or 0)),
                          max(0, e.last_seq() - int(note.get("seq") or 0)))
    pct = f", {share}% of its {context.kilo(entry['window'])} window" if share is not None else ""
    text = agent_msg("conductor_ctx_auto", context.kilo(entry["tokens"]), pct, context.kilo(entry["limit_hard"]), state,
                     round(note_wait() / 60), round(deadline() / 60), context.kilo(deadline_tokens(entry) or 0))
    ops._append(e, members, msg("scribe"), text, kind="conductor_context", which=2, tokens=entry["tokens"],
                share=share, auto=True)
    return True


def repeat_due(e: Ensemble, members: dict, entry: dict | None, info: dict | None, now: float) -> None:
    """自动换班关着时：硬线以上，隔 15、30、60… 分钟再提醒指挥一次。打开了就接上自动换班。调用者拿着锁。"""
    rec = record(e)
    if not entry:
        return
    hard = entry.get("limit_hard")
    if (not rec or rec.get("path") != entry.get("path")) and hard and entry.get("tokens") is not None \
            and entry["tokens"] >= hard and entry.get("reminded_hard"):
        # 越线时还没有这段对话的记录：这一版装上之前就过了硬线（例如 12-18 那位 97% 的 agy 指挥），
        # 或者上一次记录对的是别的对话。按现在的开关接上，不等它再越一次线。
        arm(e, members, entry, info, now)
        return
    if not rec or rec.get("path") != entry.get("path"):
        return
    if (not hard or entry.get("tokens") is None or entry["tokens"] < hard) and rec.get("state") != "requested":
        _save(e, None)  # 回到硬线以下（压缩了）：作废，下次越线重新算
        return
    if rec.get("state") == "off" and enabled(e):  # 越线后才打开：从现在起按自动换班走
        arm(e, members, entry, info, now)
        return
    if rec.get("state") != "off" or now < rec.get("next_at", now):
        return
    repeats = int(rec.get("repeats") or 0) + 1
    rec.update(repeats=repeats, next_at=now + REPEAT_FIRST * 2 ** repeats)
    _save(e, rec)
    from . import context

    share = f", {round(entry['tokens'] * 100 / entry['window'])}% of its {context.kilo(entry['window'])} window" \
        if entry.get("window") else ""
    minutes = round((now - rec.get("since", now)) / 60)
    ops._append(e, members, msg("scribe"), agent_msg("conductor_ctx_hard_again", context.kilo(entry["tokens"]), share,
                                                    minutes, round(REPEAT_FIRST * 2 ** repeats / 60)),
                kind="conductor_context", which=3, tokens=entry["tokens"])


def _ens_running(info: dict | None) -> bool:
    """指挥终端里有没有在跑的 ens 命令（ens land 合入也算）。哪些不算见 _is_ens_command。
    读不到进程表时当作有，交给截止时间。"""
    try:
        root = int(((info or {}).get("foreground") or {}).get("pid"))
    except (TypeError, ValueError):
        return False
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,command="], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    children: dict[int, list[tuple[int, str]]] = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            children.setdefault(int(parts[1]), []).append((int(parts[0]), parts[2]))
    queue = [root]
    while queue:
        for pid, command in children.get(queue.pop(0), []):
            if _is_ens_command(command):
                return True
            queue.append(pid)
    return False


def _is_ens_command(command: str) -> bool:
    """ps 的一行命令是不是指挥运行的 ens 命令。只看命令开头：程序本身是 ens，或解释器后面紧跟 ens 脚本、
    -m ensemble。后面的参数不看：指挥程序自己的命令行里带着第一条消息，里面写着 `ens guide`（12-18 真实终端里
    就这样误判过）。ens conduct（指挥程序的父进程）、ens deliver（场记，是 ens conduct 的子进程）和 ens wait 不算。"""
    words = command.split()
    if not words:
        return False
    if os.path.basename(words[0]) == "ens":
        rest = words[1:]
    elif len(words) > 1 and os.path.basename(words[1]) == "ens":
        rest = words[2:]
    elif words[1:3] == ["-m", "ensemble"]:
        rest = words[3:]
    else:
        return False
    sub = next((w for w in rest if not w.startswith("-")), None)
    return sub not in ("conduct", "deliver", "wait", None)


def safe(e: Ensemble, info: dict | None) -> bool:
    """现在换班不会打断指挥手上的事。"""
    from . import refresh

    if not refresh.turn_over((info or {}).get("status")):
        return False
    return not _ens_running(info)


def _note_fresh(e: Ensemble, rec: dict) -> bool:
    """交接说明是越线后登记的，而且不早于用户最新的决定（见 carryover.note_time）。"""
    from . import carryover

    when = carryover.note_time(e)
    return when is not None and when >= float(rec.get("since") or 0) and not carryover.decisions_since_note(e)["items"]


def _stale_note(e: Ensemble) -> list[dict]:
    """登记了交接说明，但用户在它之后又做了决定：这些决定。没有说明时返回 []（越线那条已经请指挥写了）。"""
    from . import carryover

    got = carryover.decisions_since_note(e)
    return got["items"] if got["basis"] == "note" else []


def swarm_cap(entry: dict) -> int | None:
    """swarm 在跑时最多等到的 token 数：窗口的 SWARM_CAP；不知道窗口时用截止的 token 数。"""
    window = entry.get("window")
    return round(window * SWARM_CAP) if window else deadline_tokens(entry)


def _hold_for_swarm(e: Ensemble, rec: dict, entry: dict, now: float) -> bool:
    """指挥这段对话正在协调 agy swarm（用户开的）：换掉它 swarm 就没有协调者了（12-20 01:17 一场里六位 swarm 成员
    就这样一直等着）。对话没到 swarm_cap 就先不换，记 swarm_hold，看板的指挥一行写明在等 swarm。返回 True 表示这次不换。"""
    from . import agyswarm

    cap = swarm_cap(entry)
    found = agyswarm.scan(e, now)
    hold = bool(found) and not (cap and (entry.get("tokens") or 0) >= cap)
    if hold and not rec.get("swarm_hold"):
        with e.lock(), using_language(e.meta().get("lang", "zh")):
            _save(e, {**rec, "swarm_hold": now, "swarm_cap": cap})
            share = round(cap * 100 / entry["window"]) if cap and entry.get("window") else None
            ops._append(e, e.members(), msg("scribe"), msg("autoshift_swarm_hold", share or "?", e.id),
                        kind="auto_shift_swarm", notify=[])
    elif not hold and (rec.get("swarm_hold") or (found and not rec.get("swarm_forced"))):
        # swarm 停了：照常换；swarm 还在跑但对话到了 swarm_cap：不再等（step 按截止处理），第一条消息交代 swarm
        with e.lock():
            _save(e, {k: v for k, v in rec.items() if k not in ("swarm_hold", "swarm_cap")} |
                  ({"swarm_forced": now} if found else {}))
    return hold


def _auto_info(e: Ensemble, rec: dict, now: float) -> dict:
    note = e.meta().get("handoff_note") or {}
    if not note.get("path"):
        kind, minutes = "none", None
    else:
        kind = "fresh" if _note_fresh(e, rec) else "stale" if _stale_note(e) else "old"
        minutes = round((now - float(note.get("time") or now)) / 60)
    return {"share": rec.get("share"), "note": kind, "note_minutes": minutes, "since": rec.get("since")}


def shift_detail(reset: dict) -> str | None:
    """自动换班成功时换班帖括号里的那句；不是自动换班返回 None。"""
    auto = reset.get("auto")
    if not auto:
        return None
    share = auto.get("share")
    if auto.get("note") == "fresh":
        tail = msg("autoshift_note_fresh", auto.get("note_minutes") or 0)
    elif auto.get("note") == "stale":
        tail = msg("autoshift_note_stale", auto.get("note_minutes") or 0)
    elif auto.get("note") == "old":
        tail = msg("autoshift_note_old", auto.get("note_minutes") or 0)
    else:
        tail = msg("autoshift_note_none")
    return msg("autoshift_detail", share, tail) if share is not None else msg("autoshift_detail_noshare", tail)


def step(e: Ensemble, hc, terminal: str, info: dict | None, now: float | None = None) -> str | None:
    """投递进程每次查指挥时调用。返回做了什么（日志和测试用）。"""
    from . import context, refresh

    now = time.time() if now is None else now
    rec = record(e)
    if not rec or rec.get("state") not in ACTIVE:
        return None
    meta = e.meta()
    if meta.get("ended") or (e.members().get(CONDUCTOR) or {}).get("terminal") != terminal:
        return None
    reset = meta.get("conductor_reset") or {}
    if rec["state"] == "requested":
        if reset.get("requested") != rec.get("requested"):
            return _failed(e, rec, now, msg("autoshift_lost"))
        if reset.get("state") == "done":
            with e.lock():
                _save(e, {**rec, "state": "done", "done_at": now})
            return "done"
        if reset.get("state") in ("failed", "cancelled"):
            return _failed(e, rec, now, reset.get("reason") or reset.get("state"))
        return None
    # waiting
    if not enabled(e):  # 用户中途关掉了：回到「关着」的做法
        with e.lock():
            _save(e, {**rec, "state": "off", "repeats": 0, "next_at": now + REPEAT_FIRST})
        return "off"
    entry = context.load(e).get("conductor") or {}
    if entry.get("path") != rec.get("path"):
        with e.lock():
            _save(e, None)  # 对话已经换了（用户手动换了班，或 /clear）：这次不用换了
        return "moot"
    if reset.get("state") in RESET_ACTIVE or now < float(rec.get("retry_at") or 0):
        return None
    if _hold_for_swarm(e, rec, entry, now):
        return "swarm"
    rec = record(e) or rec
    swarm_over = bool(rec.get("swarm_forced"))  # swarm 还在跑，但对话到了 swarm_cap：不再等，按截止处理
    late = swarm_over or now - float(rec.get("since") or now) >= deadline() or (
        rec.get("deadline_tokens") and (entry.get("tokens") or 0) >= rec["deadline_tokens"])
    if not late:
        stale = _stale_note(e)
        if stale and not rec.get("note_asked"):
            # 交接说明写在用户最新的决定之前：请指挥更新一次，等它更新或等满 note_wait()，不超过原来的截止
            with e.lock(), using_language(e.meta().get("lang", "zh")):
                rec = {**rec, "note_asked": now}
                _save(e, rec)
                from . import carryover

                ops._append(e, e.members(), msg("scribe"), agent_msg(
                    "autoshift_note_stale", time.strftime("%H:%M", time.localtime(carryover.note_time(e) or now)),
                    "\n".join(f"- {x['when']} {x['source']}: “{' '.join(str(x['quote']).split())[:160]}”" for x in stale),
                    round(note_wait() / 60)), kind="conductor_context", which=4)
            return "asked"
        waited = now - float(rec.get("note_asked") or rec.get("since") or now)
        if not _note_fresh(e, rec) and waited < note_wait():
            return None
        if not safe(e, info):
            return None
    with using_language(meta.get("lang", "zh")):
        why = refresh.request(e, terminal, hc, shift=True, auto=_auto_info(e, rec, now))
    if why:
        return _failed(e, {**rec, "attempts": RETRIES + 1}, now, why)  # 排都排不上：重试也一样，直接告诉用户
    with e.lock():
        current = e.meta().get("conductor_reset") or {}
        _save(e, {**rec, "state": "requested", "requested": current.get("requested"), "late": bool(late),
                  "attempts": int(rec.get("attempts") or 0) + 1})
    return "requested"


def _failed(e: Ensemble, rec: dict, now: float, reason: str) -> str:
    """没换成：还能再试就一分钟后再试，否则告诉用户（看板「等你处理的事」出手动换班那一行）。
    attempts 是已经排过的次数；排第一次就失败的那次之后再试一次（RETRIES）。"""
    attempts = int(rec.get("attempts") or 0)
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        if 0 < attempts <= RETRIES:
            _save(e, {**rec, "state": "waiting", "retry_at": now + RETRY_AFTER, "reason": str(reason)})
            return "retry"
        _save(e, {**rec, "state": "failed", "reason": str(reason), "failed_at": now})
        ops._append(e, e.members(), msg("scribe"), msg("autoshift_failed", str(reason), e.id),
                    kind="auto_shift_failed", notify=[])
    return "failed"
