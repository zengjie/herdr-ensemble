"""记录指挥终端运行 ens 和在前台等待的时间。"""
from __future__ import annotations

import fcntl
import os
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from . import store

FILE = "conductor-activity"


def record(terminal: str | None) -> list[Path]:
    """每次调用都更新时间；记录失败不影响命令。"""
    paths = []
    if terminal:
        with suppress(OSError):
            for directory in store.state_root().iterdir():
                with suppress(OSError, ValueError, KeyError, AttributeError):
                    ens = store.Ensemble(directory)
                    conductor = ens.members().get(store.CONDUCTOR, {})
                    if conductor.get("terminal") != terminal or conductor.get("dismissed"):
                        continue
                    if ens.meta().get("ended", True):
                        continue
                    path = directory / FILE
                    path.touch()
                    paths.append(path)
    return paths


def _foreground(follow: bool) -> bool:
    try:
        with open("/dev/tty", "rb", buffering=0) as tty:
            return os.tcgetpgrp(tty.fileno()) == os.getpgrp()
    except OSError:
        # Agent 没有控制终端时，按 ens guide 约定把 --follow 当作后台监听。
        return not follow


@contextmanager
def hold_wait(paths: list[Path], *, follow: bool):
    """共享锁标记前台等待，进程退出时内核也会释放它。"""
    with ExitStack() as stack:
        if paths and _foreground(follow):
            for path in paths:
                with suppress(OSError):
                    file = stack.enter_context(path.open("rb"))
                    fcntl.flock(file, fcntl.LOCK_SH)
                    stack.callback(_touch, file.fileno())
        yield


def _touch(fd: int) -> None:
    with suppress(OSError):
        os.utime(fd)


def snapshot(ens: store.Ensemble) -> tuple[int, bool] | None:
    """返回上次调用时间（纪元纳秒）和是否有前台 wait。"""
    try:
        with (ens.path / FILE).open("rb") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return os.fstat(file.fileno()).st_mtime_ns, True
            return os.fstat(file.fileno()).st_mtime_ns, False
    except FileNotFoundError:
        return 0, False
    except OSError:
        return None
