"""ens setup：装好看板 mod，并把 ensemble 这条命令装进本机有的 agent。

Claude Code、Codex 和 agy 都把「用户自己写的命令」做成 skill：一个目录，里面一份 SKILL.md。
Claude Code 和 agy 里输入 /ensemble 调用；Codex 里输入 $ensemble 调用。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import modinstall
from .messages import msg
from .store import EnsembleError

NAME = "ensemble"
# 保留旧版标记，安装记录另存文件哈希，用于判断正文是否改过。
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
If the user asks for a new ensemble while one is open, run `ens new --fresh` in your own terminal. Never start another terminal to run `ens` commands.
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


@dataclass
class FileChange:
    agent: str
    path: Path
    old: bytes | None
    new: bytes | None
    backup: Path | None = None


def _skill_changes(path: Path, agents: str, text: bytes, *, remove: bool, force: bool) -> list[FileChange]:
    old = modinstall._read(path)
    receipt = path.with_name(".ensemble-install.json")
    old_receipt, previous = modinstall._receipt(receipt)
    known = old is not None and (old == text or modinstall._hash(old) == previous.get(path.name))
    if remove:
        if old is not None and not known:
            print(msg("setup_not_ours", path))
            return []
        changes = [FileChange(agents, path, old, None)] if old is not None else []
        if old_receipt is not None:
            changes.append(FileChange(agents, receipt, old_receipt, None))
        return changes

    changes = []
    if old == text:
        print(msg("setup_same", agents, path))
    else:
        if old is not None and not known and not force:
            raise EnsembleError(msg("setup_differs", path))
        backup = modinstall._backup_path(path) if old is not None else None
        changes.append(FileChange(agents, path, old, text, backup))
    new_receipt = modinstall._receipt_bytes({path.name: modinstall._hash(text)})
    if old_receipt != new_receipt:
        changes.append(FileChange(agents, receipt, old_receipt, new_receipt))
    return changes


def _guard_change(remove: bool, path: Path, agent: str, matcher: str) -> FileChange | None:
    entry = {"matcher": matcher, "hooks": [{"type": "command", "command": "ens guard"}]}
    try:
        original = modinstall._read(path)
        data = json.loads(original) if original is not None else {}
        hooks = data.setdefault("hooks", {})
        entries = hooks.setdefault("PreToolUse", [])
        if not isinstance(entries, list):
            raise ValueError("hooks.PreToolUse")
        if remove:
            if entry not in entries:
                return None
            entries.remove(entry)
            if not entries:
                del hooks["PreToolUse"]
            if not hooks:
                del data["hooks"]
            if not data and agent == "Codex":
                return FileChange(agent, path, original, None)
        elif entry in entries:
            return None
        else:
            for existing in entries:
                commands = existing.get("hooks") if isinstance(existing, dict) else None
                if isinstance(commands, list) and any(
                    isinstance(hook, dict) and hook.get("command") == "ens guard" for hook in commands
                ):
                    raise EnsembleError(msg("setup_guard_conflict", path))
            entries.append(entry)
        new = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
        return FileChange(agent, path, original, new)
    except (ValueError, AttributeError, OSError) as err:
        raise EnsembleError(msg("guard_settings", path, err)) from err


def run(*, remove: bool, force: bool, claude_guard: bool = False, codex_guard: bool = False,
        dry_run: bool = False) -> int:
    errors = []
    changes = []
    board = None
    if not remove:
        try:
            board = modinstall.plan(install=True, force=force)
        except (EnsembleError, OSError) as err:
            errors.append(str(err))
        if shutil.which("ens") is None:
            errors.append(msg("setup_no_ens", INSTALL))

    skills: dict[Path, list[Target]] = {}
    for t in targets():
        if not remove and not t.detect():
            print(msg("setup_skipped", t.agent))
            continue
        path = modinstall._absolute(t.path())
        skills.setdefault(path, []).append(t)

    for path, owners in skills.items():
        try:
            texts = {t.render().encode() for t in owners}
            if len(texts) != 1:
                raise EnsembleError(msg("setup_destination_conflict", path))
            changes.extend(_skill_changes(path, " / ".join(t.agent for t in owners), texts.pop(),
                                          remove=remove, force=force))
            if not remove:
                for t in owners:
                    print(msg("setup_use", t.agent, t.usage))
        except (EnsembleError, OSError) as err:
            errors.append(str(err))

    for enabled, directory, filename, agent, matcher in (
        (claude_guard, _claude_dir, "settings.json", "Claude Code", "^(Edit|Write)$"),
        (codex_guard, _codex_dir, "hooks.json", "Codex", "^apply_patch$"),
    ):
        if remove or enabled:
            path = modinstall._absolute(directory() / filename)
            try:
                if change := _guard_change(remove, path, agent, matcher):
                    changes.append(change)
                elif not remove:
                    print(msg("setup_same", agent, path))
            except (EnsembleError, OSError) as err:
                errors.append(str(err))

    if board is not None:
        for path in skills.keys() | {change.path for change in changes}:
            if path.is_relative_to(board.target) or path.is_relative_to(board.receipt):
                errors.append(msg("setup_destination_conflict", path))

    if dry_run:
        if board is not None:
            modinstall.preview(board)
        for change in changes:
            if change.backup is not None:
                print(msg("install_preview_backup", change.path, change.backup))
            key = "install_preview_remove" if change.new is None else "install_preview_write"
            print(msg(key, change.path))
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    if dry_run:
        if remove and not changes:
            print(msg("setup_nothing"))
        return 0

    try:
        if board is not None:
            modinstall.apply(board)
        for change in changes:
            modinstall._write(change.path, change.old, change.new, change.backup)
            if change.backup is not None:
                print(msg("mod_backup", change.backup))
            key = "setup_removed" if change.new is None else "setup_wrote"
            print(msg(key, change.agent, change.path))
        if remove:
            for path in skills.keys() & {change.path for change in changes}:
                try:
                    path.parent.rmdir()
                except OSError:
                    pass
            if not changes:
                print(msg("setup_nothing"))
            return 0
    except OSError as err:
        raise EnsembleError(msg("mod_error", err)) from err

    print(msg("setup_other"))
    print(msg("setup_restart"))
    return modinstall.check(board)
