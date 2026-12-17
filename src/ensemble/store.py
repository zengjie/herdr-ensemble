"""一场合奏的状态目录：看板、任务清单、名册，以及保护它们的文件锁。

目录结构（默认在 ~/.local/state/herdr-ensemble/<id>/）：

    ensemble.json   标题、指挥所在的工作目录、是否已结束
    board.jsonl     看板，一行一条帖子，只追加
    tasks.json      任务清单
    members.json    名册
    lock            发帖和改任务清单、名册时用的文件锁
    bin/ens         给成员用的启动脚本
"""
from __future__ import annotations

import fcntl
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

from .messages import LocalizedMessage, msg

CONDUCTOR = "conductor"
RESERVED_NAMES = {CONDUCTOR, "all"}


class EnsembleError(Exception):
    """要原样告诉使用者的错误。"""

    def __init__(self, message: str, kind: LocalizedMessage | None = None):
        """KIND: for a text assembled from several lines, the message whose key names the error in the usage log
        (a text assembled from plain strings has no key of its own and would be logged as 'EnsembleError')."""
        super().__init__(message)
        named = message if isinstance(message, LocalizedMessage) else kind
        self.key = named.key if named is not None else None
        self.lang = named.lang if named is not None else None


def state_root() -> Path:
    custom = os.environ.get("ENSEMBLE_STATE_DIR")
    return Path(custom) if custom else Path.home() / ".local" / "state" / "herdr-ensemble"


@contextmanager
def creation_lock():
    """保护查重和开场，锁住状态根目录，不在里面添文件。"""
    fd = os.open(state_root(), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def table_lines(rows: list[tuple]) -> list[str]:
    """对齐的表格，每行一个字符串；中文字符算两格宽。"""
    def width(s: str) -> int:
        return sum(2 if ord(c) > 0x2E7F else 1 for c in s)
    cols = [max(width(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    return ["  ".join(str(c) + " " * (cols[i] - width(str(c))) for i, c in enumerate(r)).rstrip() for r in rows]


# 点名 ---------------------------------------------------------------------

_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
# @ 前面紧挨着英文字母、数字（如邮箱）或路径符号时不算点名；紧挨着中文算，中文行文里 @ 前常常没有空格
_MENTION = re.compile(r"(?<![A-Za-z0-9_@/.])@([A-Za-z0-9][A-Za-z0-9_-]*)")
_TAG = re.compile(r"^\s*(?:@[A-Za-z0-9_-]+[\s,，:：]*)*\[([a-z]+)\]")


def parse_mentions(text: str) -> list[str]:
    """帖子里点到的名字，按出现顺序、不重复。代码片段里的 @ 不算。"""
    names: list[str] = []
    for name in _MENTION.findall(_CODE.sub(" ", text)):
        if name not in names:
            names.append(name)
    return names


def leading_tag(text: str) -> str | None:
    """帖子开头（点名之后）的标记，例如 "@conductor [done] …" 返回 "done"。"""
    m = _TAG.match(text)
    return m.group(1) if m else None


# 状态目录 -------------------------------------------------------------------


# 这些帖子会改变曲调：说明和验收的时间定时值和休止，退回定邻音，范围变化和指挥接手定乐句的起点。
_TUNE_POSTS = frozenset({"brief", "accept", "return", "scope", "reopen", "conductor_back"})


class Ensemble:
    def __init__(self, path: Path):
        self.path = Path(path)

    @property
    def id(self) -> str:
        return self.path.name

    @contextmanager
    def lock(self):
        """独占锁。持锁进程死掉时锁自动释放，所以不会留下拿不到的锁。"""
        with open(self.path / "lock", "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def _read(self, name: str, default):
        try:
            return json.loads((self.path / name).read_text())
        except FileNotFoundError:
            return default

    def _write(self, name: str, data) -> None:
        tmp = self.path / f".{name}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, self.path / name)

    def meta(self) -> dict:
        return self._read("ensemble.json", {})

    def save_meta(self, meta: dict) -> None:
        self._write("ensemble.json", meta)

    def members(self) -> dict:
        """{名字: 记录}。"""
        return self._read("members.json", {"members": {}})["members"]

    def save_members(self, members: dict) -> None:
        self._write("members.json", {"members": members})

    def tasks(self) -> dict:
        """{"next": 下一个编号, "tasks": [任务, …]}。"""
        return self._read("tasks.json", {"next": 1, "tasks": []})

    def save_tasks(self, tasks: dict) -> None:
        self._write("tasks.json", tasks)
        self.refresh_score(tasks)

    def refresh_score(self, tasks: dict | None = None) -> None:
        """重写看板画谱用的 score.json（音高从 tune.py 来）。它只是能重算的副本，写不成不影响别的事。"""
        from . import tune

        try:
            tune.write(self, tasks)
        except (OSError, ValueError, KeyError, TypeError):
            pass

    # 看板 -------------------------------------------------------------------

    @property
    def board_path(self) -> Path:
        return self.path / "board.jsonl"

    def posts(self, since: int = 0) -> list[dict]:
        """序号大于 since 的帖子。

        从文件末尾往前读，读到 since 为止，所以读"未读的几条"不随看板总长度变慢。
        """
        try:
            f = open(self.board_path, "rb")
        except FileNotFoundError:
            return []
        with f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            tail = b""
            out: list[dict] = []
            while pos > 0:
                start = max(0, pos - 65536)
                f.seek(start)
                data = f.read(pos - start) + tail
                pos = start
                lines = data.split(b"\n")
                # 第一段可能是半行，留到下一轮和更前面的内容拼起来
                tail = lines[0] if pos > 0 else b""
                done = False
                for line in reversed(lines[1:] if pos > 0 else lines):
                    if not line.strip():
                        continue
                    p = json.loads(line)
                    if p["seq"] <= since:
                        done = True
                        break
                    out.append(p)
                if done:
                    break
        out.reverse()
        return out

    def last_seq(self) -> int:
        """看板上最后一条的序号。只读文件末尾，不随看板变长而变慢。"""
        try:
            with open(self.board_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                chunk = 4096
                while True:
                    start = max(0, size - chunk)
                    f.seek(start)
                    lines = f.read(size - start).strip().split(b"\n")
                    if len(lines) > 1 or start == 0:
                        break
                    chunk *= 4
        except FileNotFoundError:
            return 0
        last = lines[-1].strip()
        return json.loads(last)["seq"] if last else 0

    def append_post(self, post: dict) -> None:
        """追加一行。调用者必须已经持有锁。"""
        with open(self.board_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(post, ensure_ascii=False) + "\n")
        if post.get("kind") in _TUNE_POSTS:
            self.refresh_score()


def all_ensembles() -> list[Ensemble]:
    root = state_root()
    if not root.is_dir():
        return []
    found = [Ensemble(d) for d in root.iterdir() if (d / "ensemble.json").exists()]
    return sorted(found, key=lambda e: e.meta().get("created", ""), reverse=True)


def find(ens_id: str | None, terminal: str | None) -> Ensemble:
    """找到这次命令针对的那场合奏。

    指定了编号就用它；否则找当前终端是在场成员的、还没结束的合奏，取最新的一场。
    """
    if ens_id:
        e = Ensemble(state_root() / ens_id)
        if not (e.path / "ensemble.json").exists():
            raise EnsembleError(msg("ensemble_missing", ens_id, state_root()))
        return e
    if terminal:
        for e in all_ensembles():
            if e.meta().get("ended"):
                continue
            if any(m["terminal"] == terminal and not m["dismissed"] for m in e.members().values()):
                return e
        raise EnsembleError(msg("not_attached", terminal))
    raise EnsembleError(msg("need_id"))
