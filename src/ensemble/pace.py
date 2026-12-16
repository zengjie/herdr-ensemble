"""任务切得太细的代价：数字、提示和长跑提醒。

一场真实的合奏里，指挥 24.5 小时验收了 484 个任务，先后请了 319 位成员，几乎一个任务一位新成员；
任务从说明到验收中位 5 分钟。每位新成员都要付启动和重读代码的开销。这里只做三件事：

- numbers()：从看板和任务清单算出这场合奏的节奏（ens status 一行、ens survey 一节、ens add 的提示）。
- 空读：成员 ens read 没读到新东西，5 分钟内第三次时在输出里提醒它别轮询。计数存在它的名册记录里。
- 长跑：同一位指挥连续指挥超过 12 小时或验收超过 300 个任务，场记提醒指挥写交接说明、换新会话接手。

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


# 长跑 ---------------------------------------------------------------------


def conductor_span(e: Ensemble, posts: list[dict]) -> tuple[float | None, int]:
    """(这位指挥从什么时候开始指挥, 期间验收了几个任务)。换指挥（接手、重开）时重新算。"""
    start = _stamp(e.meta().get("created"))
    accepted = set()
    for p in posts:
        if p.get("kind") in ("conductor_back", "reopen"):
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
        if p.get("kind") in ("conductor_back", "reopen"):
            break
        if p.get("kind") == "long_run":
            last = _stamp(p.get("reminded_at", p.get("time")))
            if last is not None and now - last < long_run_repeat():
                return None
            break
    return {"seconds": seconds, "accepted": accepted}


def hours_text(seconds: float) -> str:
    hours, minutes = divmod(int(seconds // 60), 60)
    return f"{hours}h {minutes}m"


def long_run_text(seconds: float, accepted: int) -> str:
    return (f"@{CONDUCTOR} [long-run] You have conducted this ensemble for {hours_text(seconds)} and accepted "
            f"{accepted} tasks in that time. Long conductor conversations get compacted and lose the user's goal "
            "and corrections. Write a handoff note now to a file in the workspace: the user's goal, each correction "
            "the user made, open decisions, and the state of the deliverable. Record it with "
            "`ens handoff-note <path>`, tell the user where it is, and suggest that a fresh conductor session take "
            "over: end this session, start a new one in this directory and run `ens new` there.")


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
            ops._append(e, e.members(), msg("scribe"), long_run_text(due["seconds"], due["accepted"]), kind="long_run",
                        reminded_at=now)
        return True


def record_note(e: Ensemble, path: str) -> dict:
    with e.lock():
        meta = e.meta()
        note = {"path": path, "time": time.time(), "seq": e.last_seq()}
        meta["handoff_note"] = note
        e.save_meta(meta)
        return note
