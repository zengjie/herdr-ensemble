"""开场前检查这台机器和这个 shell 能不能跑一场合奏。

ens guide、ens new、ens setup 都用它：问题在指挥开始拆任务之前就说出来，
而不是等到 ens add 或投递进程半路失败。
"""
from __future__ import annotations

import os
import shutil

from .hc import Hc, HcError
from .messages import msg
from .store import state_root


def _state_problem() -> str | None:
    root = state_root()
    probe = root / f".write-check-{os.getpid()}"
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe.write_text("")
        probe.unlink()
    except OSError as err:
        return msg("state_not_writable", err.filename or root, root)
    return None


def problems(terminal: str | None) -> list[tuple[bool, str]]:
    """返回 (是否挡住开场, 说明)。空列表表示可以开场。"""
    found: list[tuple[bool, str]] = []
    hc = Hc()
    if shutil.which(hc.binary) is None:
        found.append((True, msg("preflight_no_hc", hc.binary)))
    elif not terminal:
        found.append((True, msg("new_terminal")))
    else:
        try:
            if hc.get(terminal) is None:
                found.append((True, msg("preflight_terminal_unknown", terminal)))
        except HcError as err:
            found.append((True, msg("preflight_hc_failed", terminal, err)))
    state = _state_problem()
    if state:
        found.append((True, state))
    if shutil.which("ens") is None:
        found.append((False, msg("preflight_no_ens")))
    return found
