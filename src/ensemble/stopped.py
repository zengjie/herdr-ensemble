"""场记的第二条巡查：成员结束了回合，却没有交付，也没有说明原因。

只看名册、任务、看板和 hc 报的状态，不用模型。每位成员在 members.json 里有一条 stopped 记录，
投递进程重启后接着用：
    {"task", "terminal", "turn", "since", "nudged_at"?, "reported"?}
since 是场记第一次看到这位成员停下来的时间；nudged_at 是提醒它的时间；reported 表示已经告诉过指挥。
"""
from __future__ import annotations

import os
import time

from .store import CONDUCTOR, Ensemble, leading_tag

AFTER = 180          # 停了多久才提醒成员（秒），环境变量 ENSEMBLE_STOPPED_AFTER
REPORT_AFTER = 300   # 提醒后还没恢复、没发帖，多久告诉指挥，环境变量 ENSEMBLE_STOPPED_REPORT_AFTER
CHECK = 30           # 巡查间隔，环境变量 ENSEMBLE_STOPPED_CHECK
IDLE = ("idle", "done")
DELIVERY_TAGS = ("done", "checkpoint", "blocked")


def settings() -> tuple[float, float, float]:
    return (float(os.environ.get("ENSEMBLE_STOPPED_AFTER", AFTER)),
            float(os.environ.get("ENSEMBLE_STOPPED_REPORT_AFTER", REPORT_AFTER)),
            float(os.environ.get("ENSEMBLE_STOPPED_CHECK", CHECK)))


def idle_state(info: dict | None) -> str | None:
    """终端里的 agent 空闲（idle 或 done）时返回状态；工作中、等人批准、没上报状态都返回 None。"""
    if not info or info.get("state") != "live":
        return None
    if any(rec.get("state") == "blocked" for rec in (info.get("records") or {}).values()):
        return None
    state = (info.get("status") or {}).get("state")
    return state if state in IDLE else None


def undelivered_task(e: Ensemble, name: str, m: dict, tasks: list[dict]) -> str | None:
    """成员名下处于 claimed 或 returned、自派活（或上次退回）以来没发 done、checkpoint、blocked 的任务号。"""
    unread = [p for p in e.posts(m["last_read_seq"]) if name in p["mentions"] and p["agent"] != name]
    if unread:
        return None  # 没读的点名归通知重发管
    returns = {}
    for p in e.posts(min((t["brief_seq"] or 0 for t in tasks if t["owner"] == name), default=0)):
        if p.get("kind") == "return":
            returns[p["task"]] = p["seq"]
    for t in tasks:
        if t["owner"] != name or t["state"] not in ("claimed", "returned"):
            continue
        start = max(t["brief_seq"] or 0, returns.get(t["id"], 0))
        delivered = any(p["agent"] == name and p.get("task", t["id"]) == t["id"]
                        and leading_tag(p["text"]) in DELIVERY_TAGS for p in e.posts(start))
        if not delivered:
            return t["id"]
    return None


def stopped_for(m: dict, info: dict | None, now: float, after: float) -> str | None:
    """名册里的记录显示这位成员停了够久，而且现在仍是空闲时，返回任务号（给 ens status 用）。"""
    rec = m.get("stopped")
    if (rec and not m["dismissed"] and rec["terminal"] == m["terminal"] and idle_state(info)
            and now - rec["since"] >= after):
        return rec["task"]
    return None


def conductor_alive(info: dict | None) -> bool:
    return bool(info) and info.get("state") == "live"


def observe(e: Ensemble, name: str, m: dict, info: dict | None, task: str | None, now: float) -> tuple[dict | None, str | None]:
    """根据这次看到的情况，算出这位成员的新记录和该做的事（"nudge"、"report" 或 None）。"""
    after, report_after, _ = settings()
    rec = m.get("stopped")
    idle = idle_state(info)
    if not task or not idle or m["dismissed"]:
        return None, None
    turn = (info or {}).get("turn") or 0
    if (not rec or rec["task"] != task or rec["terminal"] != m["terminal"]
            or turn > rec["turn"] + (1 if rec.get("nudged_at") else 0)):
        return {"task": task, "terminal": m["terminal"], "turn": turn, "since": now}, None
    if not rec.get("nudged_at"):
        return rec, "nudge" if now - rec["since"] >= after else None
    if not rec.get("reported") and now - rec["nudged_at"] >= report_after:
        return rec, "report"
    return rec, None
