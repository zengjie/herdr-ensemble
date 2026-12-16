"""ens 的版本（build）：已装的包里各个源文件的哈希。

投递进程常驻，重装 ens 后它还在跑旧代码。这里提供三样东西：
- current()：现在磁盘上装的是哪个版本；
- 投递进程把自己启动时的版本写进 delivery.json，stale_line() 拿它和已装版本比，旧了就给一行提示；
- 指挥读过的 conductor.md 存一份（按终端），场记据此判断说明有没有改，ens guide --changes 据此只打印改过的段落。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from . import store
from .messages import msg

PACKAGE = Path(__file__).parent
STATE = "delivery.json"
NOTICE_FILE = "build-notice"
NOTICE_EVERY = 60 * 60


def current() -> str:
    """已装版本的短哈希。包目录不在了（换了安装位置）时返回 missing。

    ENSEMBLE_BUILD_FILE 只给测试用：它指向的文件内容就是版本号，测试改这个文件来模拟重装。
    """
    if override := os.environ.get("ENSEMBLE_BUILD_FILE"):
        try:
            return Path(override).read_text().strip() or "missing"
        except OSError:
            return "missing"
    h = hashlib.sha256()
    found = False
    try:
        for path in sorted(PACKAGE.rglob("*")):
            if "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo") or not path.is_file():
                continue
            h.update(str(path.relative_to(PACKAGE)).encode() + b"\0")
            h.update(path.read_bytes())
            found = True
    except OSError:
        return "missing"
    return h.hexdigest()[:12] if found else "missing"


def record(e: store.Ensemble, pid: int, build: str) -> dict | None:
    """投递进程启动时调用：写下自己的进程号和版本，返回上一次记的内容（没有时 None）。"""
    previous = running(e)
    e._write(STATE, {"pid": pid, "build": build, "started": time.time()})
    return previous


def running(e: store.Ensemble) -> dict | None:
    try:
        state = json.loads((e.path / STATE).read_text())
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def stale_line(e: store.Ensemble, pid: int | None = None) -> str | None:
    """投递进程比已装的 ens 旧时，返回一行说明和重启命令；不旧、没在运行或合奏已结束时返回 None。"""
    from . import ops

    if e.meta().get("ended"):
        return None
    pid = pid or ops.delivery_pid(e)
    if not pid:
        return None
    state = running(e) or {}
    if state.get("pid") != pid:
        return msg("build_stale_unknown", pid, e.id)
    installed = current()
    if state.get("build") == installed:
        return None
    return msg("build_stale", pid, state.get("build"), installed, e.id)


def maybe_notice(e: store.Ensemble, now: float | None = None) -> str | None:
    """指挥这边的命令结束时调用：投递进程旧了就返回提示行，同一场合奏每小时最多一次。"""
    now = time.time() if now is None else now
    marker = e.path / NOTICE_FILE
    try:
        if now - marker.stat().st_mtime < NOTICE_EVERY:
            return None
    except FileNotFoundError:
        pass
    line = stale_line(e)
    if line:
        marker.touch()
        os.utime(marker, (now, now))
    return line


# 指挥读过的说明 ----------------------------------------------------------------


def guide_text() -> str:
    from importlib.resources import files
    return (files("ensemble") / "prompts" / "conductor.md").read_text(encoding="utf-8")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _seen_path(terminal: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", terminal)
    return store.state_root() / "guide-seen" / f"{safe}.md"


def remember_guide(terminal: str | None, text: str) -> None:
    """记下 ens guide 给这个终端看过的指挥说明全文（全文才能算出哪几段改了）。"""
    if not terminal:
        return
    path = _seen_path(terminal)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass  # 记不下来只会让下次 --changes 打印全文


def seen_guide(terminal: str | None) -> str | None:
    if not terminal:
        return None
    try:
        return _seen_path(terminal).read_text(encoding="utf-8")
    except OSError:
        return None


def sections(text: str) -> list[tuple[str, str]]:
    """按 ## 和 ### 标题切段：[(标题, 这一段全文)]。第一个标题之前的部分标题为空。"""
    result: list[tuple[str, str]] = []
    heading, lines = "", []
    for line in text.splitlines(keepends=True):
        if line.startswith("## ") or line.startswith("### "):
            if heading or "".join(lines).strip():
                result.append((heading, "".join(lines)))
            heading, lines = line.strip(), [line]
        else:
            lines.append(line)
    if heading or "".join(lines).strip():
        result.append((heading, "".join(lines)))
    return result


def guide_changes(old: str | None, new: str) -> tuple[str, list[str]]:
    """返回（要打印的文字，删掉的标题）。old 为 None 时返回全文。"""
    if old is None:
        return new, []
    before = dict(sections(old))
    after = sections(new)
    changed = [body for heading, body in after if before.get(heading) != body]
    kept = {heading for heading, _ in after}
    removed = [heading or "(intro)" for heading in before if heading not in kept]
    return "".join(changed), removed
