"""ens board：在终端里显示一场合奏的看板、名册和任务清单，只读。

分两层：
- render_frame 是纯函数：帖子、名册、任务、各成员状态、宽高进去，一组行出来，不碰文件和终端。
- run 负责读文件、查 hc、画到终端、处理按键。--once 只画一帧。
"""
from __future__ import annotations

import os
import sys
import time

from . import ops
from .messages import msg
from .hc import Hc, HcError
from .store import Ensemble

MAX_POST_LINES = 4  # 一条帖子最多显示几行正文
HC_INTERVAL = 2.0  # 查 hc 的最短间隔（秒）
POLL = 0.25  # 检查文件有没有变化的间隔（秒）

BLOCKED = "blocked"
_RED = "\x1b[1;97;41m"
_YELLOW = "\x1b[1;33m"
_DIM = "\x1b[2m"
_BOLD = "\x1b[1m"
_END = "\x1b[0m"


# 宽度 ---------------------------------------------------------------------


def char_width(c: str) -> int:
    return 2 if ord(c) > 0x2E7F else 1


def width(s: str) -> int:
    return sum(char_width(c) for c in s)


def fit(s: str, w: int) -> str:
    """截到显示宽度不超过 w；被截掉内容时末尾换成 …。"""
    if width(s) <= w:
        return s
    out, used = "", 0
    for c in s:
        cw = char_width(c)
        if used + cw > w - 1:
            break
        out += c
        used += cw
    return out + "…"


def pad(s: str, w: int) -> str:
    return s + " " * max(0, w - width(s))


def wrap(text: str, w: int) -> list[str]:
    """按显示宽度折行；保留原有换行，空行去掉首尾的重复。"""
    lines: list[str] = []
    for raw in text.rstrip().split("\n"):
        raw = raw.rstrip()
        if not raw:
            lines.append("")
            continue
        cur, used = "", 0
        for c in raw:
            cw = char_width(c)
            if used + cw > w:
                lines.append(cur)
                cur, used = "", 0
            cur += c
            used += cw
        lines.append(cur)
    return lines


def table(rows: list[tuple], w: int) -> list[str]:
    """按列对齐；最后一列吃剩下的宽度，放不下就截断。"""
    n = len(rows[0])
    cols = [max(width(str(r[i])) for r in rows) for i in range(n)]
    out = []
    for r in rows:
        cells = [pad(str(c), cols[i]) for i, c in enumerate(r[:-1])] + [str(r[-1])]
        out.append(fit("  ".join(cells).rstrip(), w))
    return out


# 一帧的文字 -----------------------------------------------------------------


def _program(m: dict) -> str:
    p = m.get("agent") or "-"
    if m.get("model") or m.get("effort"):
        p += f" {m.get('model') or '-'}/{m.get('effort') or '-'}"
    return p


def unread_mentions(posts: list[dict], name: str, last_read: int) -> list[dict]:
    return [p for p in posts if p["seq"] > last_read and name in p.get("mentions", [])]


def _post_lines(p: dict, members: dict, w: int, color: bool) -> list[str]:
    extra = "".join(f" [{p[k]}]" for k in ("task", "kind", "q") if p.get(k))
    waiting = [n for n in p.get("mentions", []) if n in members and members[n]["last_read_seq"] < p["seq"]]
    read = [n for n in p.get("mentions", []) if n not in waiting]
    head = f"#{p['seq']} {p['agent']} {p['time'][11:16]}{extra}"
    mention = ""
    if waiting:
        mention += "  -> " + msg("separator").join(waiting) + msg("unread")
    if read:
        mention += ("  " if waiting else "  -> ") + msg("separator").join(read) + msg("read")
    line = fit(head + mention, w)
    if color:
        line = (_YELLOW if waiting else _BOLD) + line + _END
    body = wrap(p["text"], max(1, w - 2))
    while body and not body[-1]:
        body.pop()
    if len(body) > MAX_POST_LINES:
        more = len(body) - MAX_POST_LINES + 1
        body = body[:MAX_POST_LINES - 1] + [msg("more_lines", more)]
    return [line] + ["  " + fit(b, w - 2) for b in body]


def render_frame(*, meta: dict, ens_id: str, last_seq: int, delivery_pid: int | None, posts: list[dict],
                 members: dict, tasks: list[dict], states: dict[str, str], w: int, h: int,
                 color: bool = False, pending: int | None = None) -> list[str]:
    """算出一帧要显示的行，每行的显示宽度不超过 w，总行数不超过 h（h 为 0 时不限）。"""
    w = max(w, 20)
    out: list[str] = []

    title = msg("board_title", meta.get('title', ''), ens_id) + (msg("ended_suffix") if meta.get("ended") else "")
    pid = msg("delivery_pid", delivery_pid) if delivery_pid else msg("delivery_off")
    out.append(fit(msg("board_header", title, last_seq, pid), w))

    if pending is None:
        pending = len(ops.questions(posts))
    out.append(fit(msg("questions_pending", pending), w))

    # 名册
    present = {n: m for n, m in members.items() if not m["dismissed"]}
    out.append("")
    out.append(fit(msg("roster"), w))
    rows = [(msg("name"), msg("program"), msg("state"), msg("task"), msg("read_to"), msg("mentions"))]
    blocked_rows: list[int] = []
    for name, m in present.items():
        state = states.get(name, "-")
        if state == BLOCKED:
            state = msg("approval")
        unread = len(unread_mentions(posts, name, m["last_read_seq"]))
        rows.append((name, _program(m), state, m["task"] or "-", f"#{m['last_read_seq']}",
                     msg("count", unread) if unread else "-"))
    lines = table(rows, w)
    for i, name in enumerate(present, start=1):
        if color and states.get(name) != BLOCKED and len(unread_mentions(posts, name, present[name]["last_read_seq"])):
            lines[i] = _YELLOW + lines[i] + _END
    for i, name in enumerate(present, start=1):
        if color and states.get(name) == BLOCKED:
            lines[i] = _RED + pad(lines[i], w) + _END
    out += lines
    if not present:
        out.append(msg("empty_roster"))

    # 任务清单
    out.append("")
    out.append(fit(msg("tasks"), w))
    if tasks:
        rows = [(msg("id"), msg("state"), msg("owner"), msg("brief"), msg("result"), msg("dependencies"), msg("title"))]
        for t in tasks:
            rows.append((t["id"], t["state"], t["owner"] or "-", f"#{t['brief_seq']}" if t["brief_seq"] else "-",
                         f"#{t['result_seq']}" if t["result_seq"] else "-", ",".join(t["blocked_by"]) or "-",
                         t["title"]))
        out += table(rows, w)
    else:
        out.append(msg("empty_task_list"))

    # 帖子：新的在下，从最新往前装到放不下为止
    out.append("")
    out.append(fit(msg("recent"), w))
    room = (h - len(out)) if h else 10 ** 9
    chosen: list[list[str]] = []
    for p in reversed(posts):
        block = _post_lines(p, members, w, color)
        if len(block) > room:
            break
        room -= len(block)
        chosen.append(block)
    if not posts:
        out.append(msg("empty_board"))
    for block in reversed(chosen):
        out += block
    if h and len(out) > h:  # 名册和任务清单太长、帖子一条也放不下时
        out = out[:h]
    return out


# 读数据 -------------------------------------------------------------------


def member_state(hc: Hc, m: dict) -> str:
    try:
        info = hc.get(m["terminal"]) if m["terminal"] else None
    except HcError:
        return msg("unavailable")
    if info is None or info.get("state") != "live":
        return msg("terminal_gone")
    return (info.get("status") or {}).get("state") or msg("no_status")


def query_states(hc: Hc, members: dict) -> dict[str, str]:
    return {n: member_state(hc, m) for n, m in members.items() if not m["dismissed"]}


def gather(e: Ensemble, states: dict[str, str], w: int, h: int, color: bool = False,
           pending: int | None = None) -> list[str]:
    members = e.members()
    last = e.last_seq()
    reads = [m["last_read_seq"] for m in members.values() if not m["dismissed"]]
    since = max(0, min([last - 40] + reads))
    if pending is None:
        pending = len(ops.questions(e.posts()))
    return render_frame(meta=e.meta(), ens_id=e.id, last_seq=last, delivery_pid=ops.delivery_pid(e),
                        posts=e.posts(since), pending=pending, members=members, tasks=e.tasks()["tasks"], states=states,
                        w=w, h=h, color=color)


def fingerprint(e: Ensemble) -> tuple:
    """看板、名册、任务清单、元数据四个文件有没有变，用修改时间和大小判断。"""
    out = []
    for name in ("board.jsonl", "members.json", "tasks.json", "ensemble.json"):
        try:
            st = os.stat(e.path / name)
            out.append((st.st_mtime_ns, st.st_size))
        except FileNotFoundError:
            out.append(None)
    return tuple(out)


# 画到终端 -----------------------------------------------------------------


def once(e: Ensemble, hc: Hc, out=None) -> int:
    out = out or sys.stdout
    tty = out.isatty()
    size = os.get_terminal_size(out.fileno()) if tty else None
    w = size.columns if size else int(os.environ.get("COLUMNS", "100"))
    members = e.members()
    lines = gather(e, query_states(hc, members), w, 0, color=tty)
    out.write("\n".join(lines) + "\n")
    return 0


def run(e: Ensemble, hc: Hc, once_only: bool = False) -> int:
    if once_only or not (sys.stdout.isatty() and sys.stdin.isatty()):
        return once(e, hc)
    import select
    import termios
    import tty

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    out = sys.stdout
    try:
        tty.setcbreak(fd)
        out.write("\x1b[?1049h\x1b[?25l")
        out.flush()
        key = None  # (文件指纹, 成员状态, 窗口大小)，不变就不重画
        states: dict[str, str] = {}
        last_hc = -HC_INTERVAL
        pending = {}
        scanned = 0
        while True:
            now = time.monotonic()
            if now - last_hc >= HC_INTERVAL:
                states = query_states(hc, e.members())
                last_hc = time.monotonic()
            size = os.get_terminal_size(out.fileno())
            new_key = (fingerprint(e), tuple(sorted(states.items())), tuple(size), ops.delivery_pid(e))
            if new_key != key:
                key = new_key
                # 旧问题可能已滚出最近的帖子。只保留待答问题，用新增帖子更新。
                if e.last_seq() > scanned:
                    added = e.posts(scanned)
                    pending = ops.questions([*pending.values(), *added])
                    scanned = added[-1]["seq"]
                lines = gather(e, states, size.columns, size.lines - 1, color=True, pending=len(pending))
                out.write("\x1b[H" + "".join(f"{ln}\x1b[K\n" for ln in lines) + "\x1b[J")
                out.write(msg("quit", _DIM, _END))
                out.flush()
            ready, _, _ = select.select([sys.stdin], [], [], POLL)
            if ready and os.read(fd, 1) in (b"q", b"Q"):
                return 0
    except KeyboardInterrupt:
        return 0
    finally:
        out.write("\x1b[?25h\x1b[?1049l")
        out.flush()
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
