"""任务切得太细的代价：数字、提示和长跑提醒。

一场真实的合奏里，指挥 24.5 小时验收了 484 个任务，先后请了 319 位成员，几乎一个任务一位新成员；
任务从说明到验收中位 5 分钟。每位新成员都要付启动和重读代码的开销。这里只做三件事：

- numbers()：从看板和任务清单算出这场合奏的节奏（ens status 一行、ens survey 一节、ens add 的提示）。
- 空读：成员 ens read 没读到新东西，5 分钟内第三次时在输出里提醒它别轮询（说明没人找它、通知会自己送到、别把 ens read 写进命令封装）；
  ens status 同时标出正在轮询的成员。计数存在它的名册记录里。
- 长跑：同一位指挥连续指挥超过 12 小时或验收超过 300 个任务，场记提醒指挥更新交接说明并登记，再告诉用户该换班了。
  它和指挥的上下文提醒（context.conductor_due，kind conductor_context）叫指挥做的是同一件事，所以两者共用一个
  12 小时的间隔：任何一条发过，长跑提醒就等 12 小时；长跑提醒发过 2 小时内，上下文的第一道线不再发（硬线照发，
  它同时在看板上请用户换班）。量得到指挥的上下文时，长跑提醒里写上它占窗口多少。

阈值都有环境变量可改。
"""
from __future__ import annotations

import math
import os
import statistics
import time
from collections import Counter
from datetime import datetime

from .store import CONDUCTOR, Ensemble

WINDOW = 20  # 看最近这么多个验收的任务


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def small_median_minutes() -> float:
    return _env_float("ENSEMBLE_SMALL_TASK_MINUTES", 10)


def single_task_threshold() -> int:
    return int(_env_float("ENSEMBLE_SINGLE_TASK_MEMBERS", 15))


def empty_read_limit() -> int:
    return int(_env_float("ENSEMBLE_EMPTY_READ_LIMIT", 3))


def empty_read_window() -> float:
    return _env_float("ENSEMBLE_EMPTY_READ_WINDOW", 300)


def long_run_seconds() -> float:
    return _env_float("ENSEMBLE_LONG_RUN_HOURS", 12) * 3600


def long_run_tasks() -> int:
    return int(_env_float("ENSEMBLE_LONG_RUN_TASKS", 300))


def long_run_repeat() -> float:
    return _env_float("ENSEMBLE_LONG_RUN_REPEAT_HOURS", 12) * 3600


def _stamp(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _p75(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.75 * len(ordered)) - 1)]


def numbers(e: Ensemble, posts: list[dict] | None = None) -> dict:
    """这场合奏的节奏。minutes 是最近 WINDOW 个验收的任务从说明到验收的分钟数。"""
    posts = e.posts() if posts is None else posts
    tasks = e.tasks()["tasks"]
    members = e.members()
    times = {p["seq"]: _stamp(p.get("time")) for p in posts}
    accepted_at = {}
    for p in posts:
        if p.get("kind") == "accept" and p.get("task"):
            accepted_at[p["task"]] = times.get(p["seq"])
    owned = Counter(t["owner"] for t in tasks if t.get("owner") and t["state"] != "dropped")
    done = []
    for t in tasks:
        at = accepted_at.get(t["id"])
        start = times.get(t.get("brief_seq"))
        if t["state"] == "accepted" and at is not None and start is not None:
            done.append((at, (at - start) / 60, owned[t.get("owner")] == 1))
    done.sort()
    recent = done[-WINDOW:]
    minutes = [m for _, m, _ in recent]
    roles = Counter(m.get("member_role") or "-" for n, m in members.items() if n != CONDUCTOR)
    return {
        "accepted": sum(t["state"] == "accepted" for t in tasks),
        "members": sum(n != CONDUCTOR for n in members),
        "recent": len(recent),
        "median_minutes": statistics.median(minutes) if minutes else None,
        "p75_minutes": _p75(minutes) if minutes else None,
        "single_task": sum(single for _, _, single in recent),
        "roles": dict(roles.most_common()),
    }


def too_fine(n: dict) -> bool:
    """最近的任务中位不到 10 分钟，且至少 15 个由只做过这一个任务的成员完成。"""
    return (n["median_minutes"] is not None and n["median_minutes"] < small_median_minutes()
            and n["single_task"] >= single_task_threshold())


def minutes_text(value: float | None) -> str:
    return "-" if value is None else f"{value:.0f}"


def roles_text(roles: dict) -> str:
    from .messages import msg

    return msg("separator").join(f"{role} {count}" for role, count in roles.items()) or "-"


# 空读 ---------------------------------------------------------------------


def note_read(e: Ensemble, who: str, empty: bool, now: float | None = None) -> int:
    """记一次 ens read。返回 5 分钟内连续空读的次数；读到新东西时清零。"""
    now = time.time() if now is None else now
    with e.lock():
        members = e.members()
        m = members.get(who)
        if m is None:
            return 0
        before = m.get("empty_reads") or []
        if empty:
            window = empty_read_window()
            reads = [t for t in before if isinstance(t, (int, float)) and 0 <= now - t <= window] + [now]
        else:
            reads = []
        if reads != before:
            if reads:
                m["empty_reads"] = reads
            else:
                m.pop("empty_reads", None)
            e.save_members(members)
        return len(reads)


def polling_count(m: dict, now: float | None = None) -> int:
    """这位成员此刻在名册里记着的、窗口内的空读次数；不到上限返回 0。ens status 用它标出在轮询的成员。"""
    now = time.time() if now is None else now
    window = empty_read_window()
    reads = [t for t in m.get("empty_reads") or [] if isinstance(t, (int, float)) and 0 <= now - t <= window]
    return len(reads) if len(reads) >= empty_read_limit() else 0


# 长跑 ---------------------------------------------------------------------

SHIFT_KINDS = ("conductor_back", "reopen", "conductor_shift")  # 这些帖子之后是新的一位（或一班）指挥
RECENT_LONG_RUN = 2 * 3600


def long_run_recent(e: Ensemble, now: float) -> bool:
    """这一班指挥 2 小时内收到过长跑提醒：上下文的第一道线就不再发一遍同样的话。"""
    for p in reversed(e.posts()):
        if p.get("kind") in SHIFT_KINDS:
            return False
        if p.get("kind") == "long_run":
            last = _stamp(p.get("reminded_at", p.get("time")))
            return last is not None and now - last < RECENT_LONG_RUN
    return False


def conductor_span(e: Ensemble, posts: list[dict]) -> tuple[float | None, int]:
    """(这位指挥从什么时候开始指挥, 期间验收了几个任务)。换指挥（接手、重开）时重新算。"""
    start = _stamp(e.meta().get("created"))
    accepted = set()
    for p in posts:
        if p.get("kind") in SHIFT_KINDS:
            start = _stamp(p.get("time")) or start
            accepted = set()
        elif p.get("kind") == "accept":
            accepted.add(p.get("task"))
    return start, len(accepted)


def long_run(e: Ensemble, now: float) -> dict | None:
    """该提醒指挥换会话时返回 {seconds, accepted}；否则 None。每 12 小时最多一次。"""
    posts = e.posts()
    start, accepted = conductor_span(e, posts)
    if start is None:
        return None
    seconds = now - start
    if seconds <= long_run_seconds() and accepted <= long_run_tasks():
        return None
    for p in reversed(posts):
        if p.get("kind") in SHIFT_KINDS:
            break
        if p.get("kind") in ("long_run", "conductor_context"):
            last = _stamp(p.get("reminded_at", p.get("time")))
            if last is not None and now - last < long_run_repeat():
                return None
            break
    return {"seconds": seconds, "accepted": accepted}


def hours_text(seconds: float) -> str:
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours}h {minutes}m"


def long_run_text(seconds: float, accepted: int, share: int | None = None) -> str:
    size = f" Your own conversation is at {share}% of its window." if share is not None else ""
    return (f"@{CONDUCTOR} [long-run] You have conducted this ensemble for {hours_text(seconds)} and accepted "
            f"{accepted} tasks in that time.{size} Update your handoff note, or write one now as a file in the workspace: "
            "the user's goal, each correction the user made, open decisions, and the state of the deliverable. "
            "Record it with `ens handoff-note <path>`. Then tell the user that a conductor shift change is due; "
            "they start it from the Shift change control in the conductor block on the board, or with `ens refresh`.")


def check_long_run(e: Ensemble, now: float) -> bool:
    """场记的检查：到点就发一条提醒。发了返回 True。"""
    from . import ops
    from .messages import msg, using_language

    with e.lock():
        meta = e.meta()
        if meta.get("ended"):
            return False
        due = long_run(e, now)
        if due is None:
            return False
        with using_language(meta.get("lang", "zh")):
            ops._append(e, e.members(), msg("scribe"), long_run_text(due["seconds"], due["accepted"], _conductor_share(e, now)),
                        kind="long_run",
                        reminded_at=now)
        return True


def _conductor_share(e: Ensemble, now: float) -> int | None:
    """指挥对话占窗口的百分比（context.json，30 分钟内量的）；量不到是 None。"""
    from . import context

    entry = context.load(e).get("conductor") or {}
    tokens, window = entry.get("tokens"), entry.get("window")
    at = _stamp(str(entry.get("measured_at") or "").replace(" ", "T"))
    if not isinstance(tokens, int) or not window or at is None or now - at > 1800:
        return None
    return context.percent(tokens, window)


def record_note(e: Ensemble, path: str) -> dict:
    with e.lock():
        meta = e.meta()
        note = {"path": path, "time": time.time(), "seq": e.last_seq()}
        meta["handoff_note"] = note
        e.save_meta(meta)
        return note
