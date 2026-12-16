"""ens wait：阻塞到看板上有人点了自己的名，打印一行通知后退出。

不花 token，不调 hc：每隔一小段时间看 board.jsonl 的大小有没有变，只读新增的部分。
等待期间在名册里自己那条记下本进程的进程号（waiter），投递进程看到它还活着，
就不再往这位成员的终端里 hc send；退出时（包括被信号杀掉）清掉。
"""
from __future__ import annotations

import os
import signal
import sys
import time
from contextlib import contextmanager

from . import rules
from .messages import msg
from .store import Ensemble, leading_tag

POLL = 0.5          # 看板文件大小的检查间隔（秒），环境变量 ENSEMBLE_WAIT_POLL 可调
EXIT_TIMEOUT = 2    # --timeout 到了还没有新点名
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
SIGNAL_EXITS = frozenset(128 + sig for sig in (*STOP_SIGNALS, signal.SIGINT))


def poll_interval() -> float:
    return float(os.environ.get("ENSEMBLE_WAIT_POLL", POLL))


def waiter_alive(member: dict) -> bool:
    """这位成员有没有一个还活着的 ens wait。进程不在了就当没有，投递进程照旧推。"""
    pid = member.get("waiter")
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # 进程在，只是不属于我们
        return True
    return True


def pending(e: Ensemble, who: str, floor: int = 0) -> list[dict]:
    """返回没处理的点名；指挥离场通知即使已推送，也要结束正在等待的命令。"""
    m = e.members().get(who)
    if not m:
        return []
    posts = e.posts(max(m["last_read_seq"], floor))
    superseded = {p.get("supersedes") for p in posts if p.get("kind") == "conductor_back"}
    shown = set(m.get("read_mentions") or ())
    return [p for p in posts if who in p.get("mentions", []) and p["agent"] != who
            and p["seq"] not in superseded and p["seq"] not in shown
            and (p["seq"] > m["last_nudged_seq"] or p.get("kind") == "conductor_lost")]


def _set_waiter(e: Ensemble, who: str, pid: int | None) -> None:
    with e.lock():
        members = e.members()
        m = members.get(who)
        if not m:
            return
        if pid is not None:
            m["waiter"] = pid
        elif m.get("waiter") == os.getpid():  # 只清自己登记的，不清别的等待进程的
            m.pop("waiter", None)
        else:
            return
        e.save_members(members)


def _bump_nudged(e: Ensemble, who: str, seq: int) -> None:
    with e.lock():
        members = e.members()
        if who in members:
            members[who]["last_nudged_seq"] = max(members[who]["last_nudged_seq"], seq)
            e.save_members(members)


@contextmanager
def _exit_on_signal():
    """被 SIGTERM、SIGHUP 杀掉时也走 finally，把名册里的 waiter 清掉。"""
    saved = {}

    def stop(signum, _frame):
        raise SystemExit(128 + signum)
    try:
        for s in STOP_SIGNALS:
            saved[s] = signal.signal(s, stop)
    except ValueError:  # 不在主线程
        saved = {}
    try:
        yield
    finally:
        for s, h in saved.items():
            signal.signal(s, h)


def _ended(e: Ensemble) -> bool:
    return bool(e.meta().get("ended"))


def _say(out, text: str) -> None:
    out.write(text + "\n")
    out.flush()


def _wake_on_size_change(e: Ensemble, seen: int, interval: float, deadline: float | None, clock) -> int | None:
    """睡到看板文件变大、合奏结束或到期。返回新的文件大小；到期或合奏结束时返回 None。"""
    while True:
        try:
            size = os.path.getsize(e.board_path)
        except FileNotFoundError:
            size = 0
        if size != seen:
            return size
        if _ended(e):
            return None
        if deadline is not None and clock() >= deadline:
            return None
        time.sleep(interval if deadline is None else max(0.0, min(interval, deadline - clock())))


def run(e: Ensemble, who: str | None, *, timeout: float | None = None, follow: bool = False,
        done: bool = False, interval: float | None = None, out=None, clock=time.monotonic) -> int:
    """who 是自己在名册里的名字；--done 给旁观者用，who 可以是 None。返回退出码。"""
    out = out or sys.stdout
    interval = poll_interval() if interval is None else interval
    deadline = None if timeout is None else clock() + timeout
    if done:
        return _wait_done(e, timeout, interval, out, clock)
    if who is None:
        raise ValueError(msg("wait_outside"))
    with _exit_on_signal():
        _set_waiter(e, who, os.getpid())
        try:
            return _wait_mentions(e, who, follow, deadline, interval, out, clock)
        finally:
            _set_waiter(e, who, None)


def _wait_mentions(e, who, follow, deadline, interval, out, clock) -> int:
    floor = 0
    seen = -1
    while True:
        posts = pending(e, who, floor)
        if posts:
            _say(out, rules.notice(posts))
            top = posts[-1]["seq"]
            floor = max(floor, top)
            _bump_nudged(e, who, top)
            if not follow or any(p.get("kind") == "conductor_lost" for p in posts):
                return 0
            continue  # 打印完立刻再看一眼，免得打印期间又来了新的
        if _ended(e):
            if not follow:
                _say(out, msg("no_more"))
            return 0
        if deadline is not None and clock() >= deadline:
            if follow:
                return 0
            _say(out, msg("no_new"))
            return EXIT_TIMEOUT
        try:
            seen = os.path.getsize(e.board_path)
        except FileNotFoundError:
            seen = 0
        # 先取大小再检查一遍帖子，所以取大小之后才写入的帖子不会漏：大小会和 seen 不同
        if pending(e, who, floor):
            continue
        _wake_on_size_change(e, seen, interval, deadline, clock)


def _closing_post(e: Ensemble) -> dict | None:
    """指挥发的收尾帖：不点任何人的名，以 [done] 开头。"""
    for p in reversed(e.posts(max(0, e.last_seq() - 50))):
        if p.get("kind") == "reopen":
            break
        if p["agent"] == "conductor" and not p.get("mentions") and leading_tag(p["text"]) == "done":
            return p
    return None


def _wait_done(e, timeout, interval, out, clock) -> int:
    deadline = None if timeout is None else clock() + timeout
    while True:
        p = _closing_post(e)
        if p:
            first = p["text"].strip().splitlines()[0]
            _say(out, msg("closing", p['seq'], first[:200]))
            return 0
        if _ended(e):
            _say(out, msg("wait_ended"))
            return 0
        if deadline is not None and clock() >= deadline:
            _say(out, msg("no_closing"))
            return EXIT_TIMEOUT
        try:
            seen = os.path.getsize(e.board_path)
        except FileNotFoundError:
            seen = 0
        if _closing_post(e):
            continue
        _wake_on_size_change(e, seen, interval, deadline, clock)
