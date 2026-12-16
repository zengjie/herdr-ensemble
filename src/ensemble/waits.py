"""从最新的帖子往前找每个人上次发帖后收到的点名。"""
import json
import mmap
from datetime import datetime

from . import ops
from .messages import msg
from .store import Ensemble


def _backwards(e: Ensemble, missing: set[str]):
    try:
        file = e.board_path.open("rb")
    except FileNotFoundError:
        return
    with file:
        if not file.seek(0, 2):
            return
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as board:
            end = len(board)
            while end > 0:
                # 找齐最后发帖后，只有提问、回答和撤回还会影响 status。它们都有 q 字段。
                marker = end if missing else board.rfind(b'"q"', 0, end)
                if marker < 0:
                    break
                start = board.rfind(b'\n', 0, marker) + 1
                board.seek(start)
                line = board.readline()
                end = start - 1
                if line.strip():
                    yield json.loads(line.decode())


def summary(e: Ensemble, members: dict, show_all: bool):
    present = {name for name, m in members.items() if not m["dismissed"]}
    missing = set(members) if show_all else present.copy()
    last = {}
    briefs = {t["brief_seq"] for t in e.tasks()["tasks"]}
    pending = {}
    questions = []
    for post in _backwards(e, missing):
        if post.get("kind") in ("question", "answer", "withdraw"):
            questions.append(post)
        author = post["agent"]
        if author in missing:
            last[author] = post["seq"]
            missing.remove(author)
        if post.get("kind") or post["seq"] in briefs:
            continue
        for name in post.get("mentions", []):
            if name in missing and name in present:
                count = pending[name][0] if name in pending else 0
                pending[name] = count + 1, post

    now = int(datetime.now().timestamp())
    cells = {}
    warning = ""
    longest = 300
    for name, (count, post) in pending.items():
        seconds = max(0, now - int(datetime.fromisoformat(post["time"]).timestamp()))
        age = msg("wait_minutes", seconds // 60) if seconds >= 60 else msg("wait_seconds", seconds)
        cells[name] = msg("wait_count", count, age)
        if seconds > longest:
            longest = seconds
            warning = msg("wait_one" if count == 1 else "wait_many", name, count, post["seq"], post["agent"], age)
    return last, cells, warning, len(ops.questions(questions[::-1]))
