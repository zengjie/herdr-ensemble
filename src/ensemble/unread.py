"""场记的巡查：点名指挥的帖子很久没读，而指挥的终端也没动静。

只看看板、名册和指挥最近一次运行 ens 命令的时间，不用模型。分两步，状态记在 conductor-unread.json：
    {"since": 最早一条没读的点名的序号, "wake_at": 唤醒的时间, "user_at": 告诉用户的时间}
第一步（唤醒）：最早一条没读的点名超过 WAKE_AFTER 秒，而且有两条以上没读（或有一条成员的 [done]、[blocked]，
或用户的回答），指挥也有 WAKE_AFTER 秒没运行 ens 命令：发一条点名指挥的帖子，投递进程把它当唤醒送进终端，
指挥在工作中也送。第二步（告诉用户）：唤醒后又过了 USER_AFTER 秒，指挥仍没有运行过任何 ens 命令：
发一条不点名的帖子，看板在「等你处理的事」里显示一行，指挥读了看板它就自己消失。
指挥读过看板、没有未读点名时，状态清空，下一次重新算。
"""
from __future__ import annotations

import os
import time

from .store import CONDUCTOR, leading_tag

FILE = "conductor-unread.json"
WAKE_AFTER = 900.0   # 环境变量 ENSEMBLE_CONDUCTOR_UNREAD_AFTER
USER_AFTER = 600.0   # 环境变量 ENSEMBLE_CONDUCTOR_UNREAD_USER_AFTER
OWN_KINDS = ("conductor_unread", "conductor_unread_user")  # 这条巡查自己发的帖子不算未读
MAX_SEQS = 8


def settings() -> tuple[float, float]:
    return (float(os.environ.get("ENSEMBLE_CONDUCTOR_UNREAD_AFTER", WAKE_AFTER)),
            float(os.environ.get("ENSEMBLE_CONDUCTOR_UNREAD_USER_AFTER", USER_AFTER)))


def post_time(post: dict) -> float:
    return time.mktime(time.strptime(post["time"], "%Y-%m-%d %H:%M:%S"))


def unread_mentions(posts: list[dict], conductor: dict) -> list[dict]:
    """指挥还没读的点名：读过的位置之后、点了指挥的名、不是指挥自己发的，也不是这条巡查发的。"""
    shown = set(conductor.get("read_mentions") or ())
    return [p for p in posts if p["seq"] > conductor["last_read_seq"] and CONDUCTOR in p["mentions"]
            and p["agent"] != CONDUCTOR and p["seq"] not in shown and p.get("kind") not in OWN_KINDS]


def is_strong(post: dict) -> bool:
    """一条就够的：成员的 [done]、[blocked]，或用户的回答。场记的帖子没有 kind 为空的。"""
    return post.get("kind") in (None, "answer") and (post["agent"] == "user" or leading_tag(post["text"]) in ("done", "blocked"))


def step(posts: list[dict], conductor: dict, state: dict, now: float, activity: float) -> tuple[dict, str | None, list[dict]]:
    """返回（新状态，该做的事 "wake" 或 "user" 或 None，没读的点名）。activity 是指挥上次运行 ens 命令的时间（秒）。"""
    wake_after, user_after = settings()
    unread = unread_mentions(posts, conductor)
    if not unread:
        return {}, None, unread
    since = unread[0]["seq"]
    if state.get("since") != since:
        state = {"since": since}  # 最早的一条变了：指挥读过一部分，重新算
    if "wake_at" not in state:
        enough = len(unread) >= 2 or any(is_strong(p) for p in unread)
        if enough and now - post_time(unread[0]) >= wake_after and now - activity >= wake_after:
            return {**state, "wake_at": now}, "wake", unread
        return state, None, unread
    if "user_at" not in state and now - state["wake_at"] >= user_after and activity <= state["wake_at"]:
        return {**state, "user_at": now}, "user", unread
    return state, None, unread
