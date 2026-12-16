"""场记的第二条巡查：成员结束了回合，却没有交付，也没有说明原因。

只看名册、任务、看板和 hc 报的状态，不用模型。每位成员在 members.json 里有一条 stopped 记录，
投递进程重启后接着用：
    {"task", "terminal", "turn", "since", "error"?, "nudged_at"?, "reported"?}
since 是场记第一次看到这位成员停下来的时间；error 表示看到时它停在 error（回合因报错结束，比如连接断了、
限流）；nudged_at 是提醒它的时间；reported 表示已经告诉过指挥。

停在 error 的成员等得短：ERROR_AFTER 秒后提醒，提醒后 ERROR_REPORT_AFTER 秒仍在 error 就告诉指挥，
帖子里引终端最后一行，让指挥看出是限流、断线还是拒绝。
"""
from __future__ import annotations

import os
import re
import time

from .store import CONDUCTOR, Ensemble, leading_tag

# 停了多久才提醒成员、提醒后多久告诉指挥：settings.OPTIONS 的 stopped_after（180 秒）和
# stopped_report_after（300 秒），环境变量 ENSEMBLE_STOPPED_AFTER、ENSEMBLE_STOPPED_REPORT_AFTER 仍然优先
CHECK = 30           # 巡查间隔，环境变量 ENSEMBLE_STOPPED_CHECK
ERROR_AFTER = 60     # 停在 error 多久提醒，环境变量 ENSEMBLE_STOPPED_ERROR_AFTER
ERROR_REPORT_AFTER = 120  # 提醒后仍在 error 多久告诉指挥，环境变量 ENSEMBLE_STOPPED_ERROR_REPORT_AFTER
LAST_LINE_CAP = 200  # 报告里引用终端最后一行的字数上限
IDLE = ("idle", "done", "error")
DELIVERY_TAGS = ("done", "checkpoint", "blocked")


def settings(e: Ensemble | None = None) -> tuple[float, float, float]:
    """(stopped after, report after, check interval). The first two come from the settings store
    (`ens settings`, environment variables still win); the check interval only from its variable."""
    from . import settings as store

    return (float(store.option(e, "stopped_after")), float(store.option(e, "stopped_report_after")),
            float(os.environ.get("ENSEMBLE_STOPPED_CHECK", CHECK)))


def error_settings() -> tuple[float, float]:
    return (float(os.environ.get("ENSEMBLE_STOPPED_ERROR_AFTER", ERROR_AFTER)),
            float(os.environ.get("ENSEMBLE_STOPPED_ERROR_REPORT_AFTER", ERROR_REPORT_AFTER)))


def idle_state(info: dict | None) -> str | None:
    """终端里的 agent 没在干活（idle、done，或回合报错结束的 error）时返回状态；
    工作中、等人批准、没上报状态都返回 None。"""
    if not info or info.get("state") != "live":
        return None
    if any(rec.get("state") == "blocked" for rec in (info.get("records") or {}).values()):
        return None
    state = (info.get("status") or {}).get("state")
    return state if state in IDLE else None


def undelivered_task(e: Ensemble, name: str, m: dict, tasks: list[dict], *, error: bool = False) -> str | None:
    """成员名下处于 claimed 或 returned、自派活（或上次退回）以来没发 done、checkpoint、blocked 的任务号。

    error 为真（回合报错结束）时只有 done 和 blocked 算交付：发过 checkpoint 后接着干、半路报错的也要叫醒。"""
    shown = set(m.get("read_mentions") or ())
    unread = [p for p in e.posts(m["last_read_seq"]) if name in p["mentions"] and p["agent"] != name
              and p["seq"] not in shown]
    if unread:
        return None  # 没读的点名归通知重发管
    returns = {}
    for p in e.posts(min((t["brief_seq"] or 0 for t in tasks if t["owner"] == name), default=0)):
        if p.get("kind") == "return":
            returns[p["task"]] = p["seq"]
    tags = ("done", "blocked") if error else DELIVERY_TAGS
    for t in tasks:
        if t["owner"] != name or t["state"] not in ("claimed", "returned"):
            continue
        start = max(t["brief_seq"] or 0, returns.get(t["id"], 0))
        delivered = any(p["agent"] == name and p.get("task", t["id"]) == t["id"]
                        and leading_tag(p["text"]) in tags for p in e.posts(start))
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
    after, report_after, _ = settings(e)
    error_after, error_report_after = error_settings()
    rec = m.get("stopped")
    idle = idle_state(info)
    if not task or not idle or m["dismissed"]:
        return None, None
    error = idle == "error"
    turn = (info or {}).get("turn") or 0
    if (not rec or rec["task"] != task or rec["terminal"] != m["terminal"]
            or turn > rec["turn"] + (1 if rec.get("nudged_at") else 0)
            or (not rec.get("nudged_at") and bool(rec.get("error")) != error)):
        return {"task": task, "terminal": m["terminal"], "turn": turn, "since": now,
                **({"error": True} if error else {})}, None
    if not rec.get("nudged_at"):
        return rec, "nudge" if now - rec["since"] >= (error_after if error else after) else None
    # 提醒的是报错，之后仍停在 error：短等后告诉指挥；变成 idle 后按普通的等法。
    wait = error_report_after if rec.get("error") and error else report_after
    if not rec.get("reported") and now - rec["nudged_at"] >= wait:
        return rec, "report"
    return rec, None


ERROR_WORDS = re.compile(r"error|limit|refus|denied|fail|overloaded|connection|timed? ?out", re.I)


def last_line(screen: str) -> str:
    """终端里 agent 最后说的一行，最多 LAST_LINE_CAP 个字符。

    Claude Code、Codex 的屏幕底部是输入框和状态栏（横线、❯、模型名），原样取最后一行只会引到状态栏。
    所以先切掉最后一条横线以下的部分（输入框有上下两条横线时切到上面那条），再在最后 15 行里找
    像报错的一行（error、limit、refused、connection 等），找不到就取最后一行非空的。
    """
    lines = [line.strip() for line in screen.splitlines()]
    rules = [i for i, line in enumerate(lines) if len(line) >= 10 and set(line) <= set("─━═-—_ ")]
    if rules:
        cut = rules[-1]
        if len(rules) >= 2 and cut - rules[-2] <= 3:
            cut = rules[-2]
        lines = lines[:cut]
    lines = [line for line in lines if line]
    tail = lines[-15:]
    hits = [line for line in tail if ERROR_WORDS.search(line)]
    text = hits[-1] if hits else (lines[-1] if lines else "")
    return text if len(text) <= LAST_LINE_CAP else text[:LAST_LINE_CAP - 1] + "…"


def error_since(info: dict | None) -> float | None:
    """hc 报 error 时，状态最后一次变化的时间（秒）。hc 没给时间时返回 None。"""
    if not info or (info.get("status") or {}).get("state") != "error" or not info.get("status_ms"):
        return None
    return info["status_ms"] / 1000
