"""各程序自己报的可用模型：运行程序自带的列表命令，存一份缓存，设置面板和开始页只读缓存。

agy 是 `agy models`，grok 是 `grok models`，pi 是 `pi --list-models`；claude 和 codex 没有列表命令，
它们的模型仍来自 roles.json（roles.py）。缓存在状态根目录的 model-lists.json，每个程序一项：
{"read_at": 读到的时间, "models": [{"id", "label", "default"}]}；读失败时旧的列表留着，另记
{"failed_at", "error"}，一小时内不再自动重试。
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from datetime import datetime, timedelta

from . import agents, store

COMMANDS = {"agy": "agy models", "grok": "grok models", "pi": "pi --list-models"}
MAX_AGE = timedelta(days=1)
RETRY_AFTER = timedelta(hours=1)
TIMEOUT = 20


def _path():
    return store.state_root() / "model-lists.json"


def _now() -> datetime:
    return datetime.now().astimezone()


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def parse(agent: str, text: str) -> list[dict]:
    """程序列表命令的输出，转成 [{"id", "label", "default"}]；认不出格式的行丢掉。"""
    found: list[dict] = []
    lines = text.splitlines()
    if agent == "agy":  # 「<id>\t<名字>」，第一行是 Fetching available models...
        for line in lines:
            if "\t" in line:
                ident, label = line.split("\t", 1)
                if re.fullmatch(r"[\w.\-]+", ident.strip()):
                    found.append({"id": ident.strip(), "label": label.strip(), "default": False})
    elif agent == "grok":  # 「  - <id>」，默认的一行是「  * <id> (default)」；Default model: 一行不是列表项
        for line in lines:
            m = re.match(r"\s*([-*])\s+([\w.\-/:]+)(\s+\(default\))?\s*$", line)
            if m:
                found.append({"id": m.group(2), "label": "", "default": m.group(1) == "*" or bool(m.group(3))})
    elif agent == "pi":  # 表格：provider model context ...；传给 --model 的是 provider/model
        for line in lines:
            cols = line.split()
            if len(cols) >= 2 and cols[0] != "provider" and re.fullmatch(r"[\w.\-]+", cols[0]):
                found.append({"id": f"{cols[0]}/{cols[1]}", "label": "", "default": False})
    seen: set[str] = set()
    found = [m for m in found if not (m["id"] in seen or seen.add(m["id"]))]
    return sorted(found, key=lambda m: not m["default"])  # 程序自己标了默认的排最前


def available(agent: str) -> bool:
    return agent in COMMANDS and shutil.which(shlex.split(COMMANDS[agent])[0]) is not None


def cached(agent: str) -> dict | None:
    """缓存里这个程序的一项，没有时 None。"""
    entry = _load().get(agent)
    return entry if isinstance(entry, dict) and entry.get("models") else None


def stale(agent: str) -> bool:
    """装了、有列表命令，而缓存没有、太旧，或上次读失败已过了重试间隔。"""
    if not available(agent):
        return False
    entry = _load().get(agent) or {}
    now = _now()
    try:
        if entry.get("failed_at") and now - datetime.fromisoformat(entry["failed_at"]) < RETRY_AFTER:
            return False
        return not entry.get("read_at") or now - datetime.fromisoformat(entry["read_at"]) > MAX_AGE
    except ValueError:
        return True


def refresh(agent: str) -> tuple[dict | None, str | None]:
    """运行列表命令并写缓存。返回（新的一项，错误）；失败时旧的缓存不动。"""
    if agent not in COMMANDS:
        return None, "no list command"
    try:
        run = subprocess.run(shlex.split(COMMANDS[agent]), capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        models = parse(agent, run.stdout) if run.returncode == 0 else []
        error = None if models else (run.stderr.strip().splitlines() or [f"exit {run.returncode}, no models in output"])[0]
    except (OSError, subprocess.TimeoutExpired) as err:
        models, error = [], str(err) or type(err).__name__
    data = _load()
    entry = data.get(agent) if isinstance(data.get(agent), dict) else {}
    if models:
        entry = {"read_at": _now().isoformat(timespec="seconds"), "models": models}
    else:
        entry = {**entry, "failed_at": _now().isoformat(timespec="seconds"), "error": error}
    data[agent] = entry
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    tmp.replace(path)
    return (entry if models else None), error


def effort_in_name(agent: str) -> str | None:
    """模型名里带思考强度的程序，名字尾巴的正则（agents.PRESETS 的 model_has_effort）。"""
    return (agents.PRESETS.get(agent) or {}).get("model_has_effort")


def has_effort(agent: str, model: str | None) -> bool:
    pattern = effort_in_name(agent)
    return bool(pattern and model and re.search(pattern, model))
