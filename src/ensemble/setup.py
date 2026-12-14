"""ens setup：装好看板 mod，并把 ensemble 这条命令装进本机有的 agent。

Claude Code、Codex 和 agy 都把「用户自己写的命令」做成 skill：一个目录，里面一份 SKILL.md。
Claude Code 和 agy 里输入 /ensemble 调用；Codex 里输入 $ensemble 调用。
"""
from __future__ import annotations

import json
import os
import tempfile
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .messages import msg
from .store import EnsembleError

NAME = "ensemble"
# 文件里带这一行，说明是 ens setup 写的：升级时可以直接覆盖，--remove 只删带它的文件。
MARKER = "<!-- Installed by `ens setup`; `ens setup --remove` deletes this file. -->"
# 这句话会写进 YAML 头，里面不能有冒号加空格。
DESCRIPTION = "Start an Ensemble. You become the conductor and split the user's task across agent members."

# 给 agent 看的正文只有英文一份；agent 按用户说话的语言回话，并选合奏的语言。
BODY = """\
Run `ens guide` and follow it: you are the conductor of an Ensemble.

The task is {task}

Reply to the user in the language they write in. When you run `ens new`, pass that language as `--lang zh` or `--lang en`.
If the task is empty, ask the user what they want done before you start.
If the shell cannot find `ens`, use `~/.local/bin/ens` for every `ens` command. If that file is missing too, stop and tell the user to install it with `{install}`; the task waits until `ens guide` runs.
If `ens guide` ends with a list of problems, resolve them before `ens new`. A sandbox that blocks `ens` is resolved by asking the user to approve running `ens` outside it.
"""
INSTALL = "uv tool install git+https://github.com/zengjie/herdr-ensemble"


@dataclass(frozen=True)
class Target:
    agent: str
    detect: Callable[[], bool]
    path: Callable[[], Path]
    render: Callable[[], str]
    usage: str


def _home() -> Path:
    return Path(os.environ.get("HOME") or "~").expanduser()


def _claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or _home() / ".claude").expanduser()


def _codex_dir() -> Path:
    return Path(os.environ.get("CODEX_HOME") or _home() / ".codex").expanduser()


def _claude_skill() -> str:
    # disable-model-invocation：只有用户输入 /ensemble 才会开场，agent 不会自己决定开一场合奏。
    head = f"---\nname: {NAME}\ndescription: {DESCRIPTION}\nargument-hint: <what you want done>\ndisable-model-invocation: true\n---\n"
    return f"{head}{MARKER}\n\n{BODY.format(task='$ARGUMENTS', install=INSTALL)}"


def _shared_skill() -> str:
    # agy 和 Codex 都读 ~/.agents/skills，只装一份。
    head = f"---\nname: {NAME}\ndescription: {DESCRIPTION}\n---\n"
    task = "whatever the user wrote after `$ensemble` (Codex) or `/ensemble` (Antigravity CLI) in the same message."
    return f"{head}{MARKER}\n\n{BODY.format(task=task, install=INSTALL)}"


def targets() -> list[Target]:
    def shared_path() -> Path:
        return _home() / ".agents" / "skills" / NAME / "SKILL.md"

    return [
        Target("Claude Code", lambda: _claude_dir().is_dir() or shutil.which("claude") is not None,
               lambda: _claude_dir() / "skills" / NAME / "SKILL.md", _claude_skill, f"/{NAME} <task>"),
        Target("Codex", lambda: _codex_dir().is_dir() or shutil.which("codex") is not None,
               shared_path, _shared_skill, f"${NAME} <task>"),
        Target("Antigravity CLI", lambda: (_home() / ".gemini/antigravity-cli").is_dir() or shutil.which("agy") is not None,
               shared_path, _shared_skill, f"/{NAME} <task>"),
    ]


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def _install(force: bool) -> int:
    code = 0
    for t in targets():
        if not t.detect():
            print(msg("setup_skipped", t.agent))
            continue
        path, text = t.path(), t.render()
        old = _read(path)
        if old == text:
            print(msg("setup_same", t.agent, path))
        elif old is not None and MARKER not in old and not force:
            print(msg("setup_differs", path), file=sys.stderr)
            code = 1
            continue
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(msg("setup_wrote", t.agent, path))
        print(msg("setup_use", t.agent, t.usage))
    return code


def _remove() -> int:
    removed = False
    owners: dict[Path, list[str]] = {}
    for t in targets():
        owners.setdefault(t.path(), []).append(t.agent)
    for path, agents in owners.items():
        old = _read(path)
        if old is None:
            continue
        if MARKER not in old:
            print(msg("setup_not_ours", path))
            continue
        path.unlink()
        try:
            path.parent.rmdir()  # 目录是 ens setup 建的；里面还有别的文件就留着
        except OSError:
            pass
        print(msg("setup_removed", " / ".join(agents), path))
        removed = True
    if not removed:
        print(msg("setup_nothing"))
    return 0


def _guard_settings(remove, path, agent, matcher):
    path = path.resolve()
    entry = {"matcher": matcher, "hooks": [{"type": "command", "command": "ens guard"}]}
    try:
        original = _read(path)
        data = json.loads(original) if original is not None else {}
        hooks = data.setdefault("hooks", {})
        entries = hooks.setdefault("PreToolUse", [])
        if not isinstance(entries, list):
            raise ValueError("hooks.PreToolUse")
        if remove:
            if entry not in entries:
                return
            entries.remove(entry)
            if not entries:
                del hooks["PreToolUse"]
            if not hooks:
                del data["hooks"]
            if not data and agent == "Codex":
                if _read(path) != original:
                    raise ValueError(path)
                path.unlink()
                print(msg("setup_removed", agent, path))
                return
        elif entry in entries:
            return
        else:
            entries.append(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
            try:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.close()
                if _read(path) != original:
                    raise ValueError(path)
                os.replace(f.name, path)
            finally:
                Path(f.name).unlink(missing_ok=True)
        print(msg("setup_wrote", agent, path))
    except (ValueError, AttributeError, OSError) as err:
        raise EnsembleError(msg("guard_settings", path, err)) from err


def run(*, remove: bool, force: bool, claude_guard: bool = False, codex_guard: bool = False) -> int:
    if remove or claude_guard:
        _guard_settings(remove, _claude_dir() / "settings.json", "Claude Code", "^(Edit|Write)$")
    if remove or codex_guard:
        _guard_settings(remove, _codex_dir() / "hooks.json", "Codex", "^apply_patch$")
    if remove:
        return _remove()
    from . import modinstall

    code = 0
    try:
        code = modinstall.run(install=True, force=force)
    except (EnsembleError, OSError) as err:
        # 看板没装上也继续装 slash command，最后用退出码告诉调用者。
        print(err, file=sys.stderr)
        code = 1
    code = _install(force) or code
    if shutil.which("ens") is None:
        # 命令文件让 agent 运行 ens；PATH 上没有 ens，agent 就开不了场。
        print(msg("setup_no_ens", INSTALL), file=sys.stderr)
        code = 1
    print(msg("setup_other"))
    print(msg("setup_restart"))
    return code
