"""Ticket-system adapters.

Each module in this package that defines ``ADAPTER`` adds one ticket system. The core in
``ensemble.tickets`` speaks to an adapter only through the interface described there; nothing
outside an adapter knows a system's names, paths or file formats. With no adapter installed
ens behaves as before and reports no ticket system.
"""
from __future__ import annotations

import importlib
import pkgutil


def installed() -> list:
    found = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{info.name}")
        except Exception:  # 一个坏掉的适配器不该让 ens 的其他命令跟着出错
            continue
        adapter = getattr(module, "ADAPTER", None)
        if adapter is not None:
            found.append(adapter)
    return found
