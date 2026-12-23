"""指挥在上一次 ens 命令之后读了多少个项目文件：从指挥程序自己的对话记录里数。

指挥只做快速回答（看板、ens 命令、成员的帖子），读代码、追行为、比方案交给成员。
「多久没跑 ens 命令」（delivery.check_conductor_work）抓不住一边隔几分钟跑一次 ens read、一边读源码的指挥：
2026-12-18 那场 agy 指挥换班后 25 分钟里读了 20 多个源文件，两次 ens 命令之间从没超过 2 分钟。
所以这里改数读文件的次数。回放本机历史（claude、codex、agy 指挥共 16 段对话）定的界限：两次 ens 命令之间
6 次，提醒之后 30 分钟内不再提醒；写任务说明的那一段（接着是 ens add 或 ens assign）298 段里 5 段过线。

算作「读项目文件」的：读文件、搜索、列目录的工具，以及 shell 里的 cat、sed、head、tail、nl、rg、grep、awk、
less、bat、jq、diff、git show、git diff、git grep、git blame、git log -p。不算的：工作目录之外的文件（成员的
工作区、ens 状态目录、agent 自己的配置和技能）、工单记录目录、交接说明、图片和音视频（验收时看成果）。
grok 的对话记录里没有工具调用，读不到；它只受「多久没跑 ens 命令」那条检查。
"""
from __future__ import annotations

import json
import os
import re
import shlex
from datetime import datetime
from pathlib import Path

TAIL_BYTES = 4 * 1024 * 1024
COOLDOWN = 30 * 60
MEDIA = re.compile(r"\.(png|jpe?g|webp|gif|bmp|mp4|mov|webm|mp3|wav|ogg|m4a|svg|pdf)$", re.I)
READ_HEADS = {"cat", "sed", "head", "tail", "nl", "rg", "grep", "awk", "less", "bat", "jq", "diff"}
GIT_READS = {"show", "diff", "grep", "blame"}
READ_TOOLS = {"read", "read_file", "view_file", "view_file_outline", "view_code_item"}
SEARCH_TOOLS = {"grep", "glob", "grep_search", "find_by_name", "list_dir", "codebase_search", "find", "ls"}
SHELL_TOOLS = {"bash", "run_command", "exec_command", "shell"}
# codex 的 exec 工具收一段 JavaScript，命令写在 exec_command({cmd: …}) 或作者自己的封装 eval(load('e'))(`…`) 里
_JS_COMMAND = re.compile(
    r"(?:cmd\s*:\s*|exec_command\(\s*|\)\(\s*)(`(?:[^`\\]|\\.)*`|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")", re.S)
_SPLIT = re.compile(r"&&|\|\||;|\n")


def _stamp(value) -> float | None:
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Scope:
    """哪些路径算项目文件。"""

    def __init__(self, workspace: str, skip: list[str]):
        self.workspace = os.path.realpath(workspace) if workspace else ""
        self.skip = [os.path.realpath(p) for p in skip if p]

    def counts(self, target: str) -> bool:
        target = os.path.expanduser(target.strip("'\""))
        if MEDIA.search(target):
            return False
        if not target or target == ".":
            return True
        full = os.path.realpath(target if os.path.isabs(target) else os.path.join(self.workspace, target))
        if self.workspace and not (full == self.workspace or full.startswith(self.workspace + os.sep)):
            return False
        return not any(full == s or full.startswith(s + os.sep) for s in self.skip)


def shell_reads(command: str, scope: Scope) -> list[str]:
    """一行 shell 里读项目文件的命令，每条给出它读的路径（没写路径时是工作目录）。管道后面的部分不算。"""
    found = []
    for part in _SPLIT.split(command):
        part = part.split("|")[0].strip()
        try:
            words = shlex.split(part)
        except ValueError:
            words = part.split()
        while words and "=" in words[0] and not words[0].startswith("-"):
            words = words[1:]
        if not words:
            continue
        head = os.path.basename(words[0])
        reads = head in READ_HEADS or (head == "git" and len(words) > 1 and (
            words[1] in GIT_READS or (words[1] == "log" and "-p" in words)))
        if not reads or "ens" in words or "hc" in words:
            continue
        paths = [w for w in words[1:] if not w.startswith(("-", "$")) and ("/" in w or "." in w)]
        target = paths[-1] if paths else "."
        if all(scope.counts(p) for p in paths or ["."]):
            found.append(target)
    return found


def _tool(name: str, args: dict, scope: Scope) -> list[str]:
    name = (name or "").lower()
    if name in SHELL_TOOLS:
        command = args.get("command") or args.get("CommandLine") or args.get("cmd") or ""
        if isinstance(command, list):
            command = " ".join(map(str, command))
        return shell_reads(str(command), scope)
    if name in READ_TOOLS or name in SEARCH_TOOLS:
        target = str(args.get("file_path") or args.get("Path") or args.get("AbsolutePath") or args.get("path")
                     or args.get("SearchPath") or args.get("DirectoryPath") or args.get("SearchDirectory") or ".")
        return [target] if scope.counts(target) else []
    return []


def _lines(path: Path):
    with path.open("rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - TAIL_BYTES))
        if size > TAIL_BYTES:
            f.readline()
        for raw in f:
            try:
                yield json.loads(raw)
            except ValueError:
                continue


def _claude(path: Path, scope: Scope):
    for d in _lines(path):
        if d.get("type") != "assistant" or d.get("isSidechain"):
            continue
        content = (d.get("message") or {}).get("content")
        for item in content if isinstance(content, list) else []:
            if item.get("type") == "tool_use":
                for target in _tool(item.get("name"), item.get("input") or {}, scope):
                    yield _stamp(d.get("timestamp")), target


def _codex(path: Path, scope: Scope):
    for d in _lines(path):
        p = d.get("payload") or {}
        if d.get("type") != "response_item" or p.get("type") not in ("function_call", "custom_tool_call"):
            continue
        when = _stamp(d.get("timestamp"))
        if p.get("type") == "custom_tool_call":
            for m in _JS_COMMAND.finditer(p.get("input") or ""):
                for target in shell_reads(m.group(1)[1:-1], scope):
                    yield when, target
            continue
        try:
            args = json.loads(p.get("arguments") or "{}")
        except ValueError:
            continue
        for target in _tool(p.get("name"), args if isinstance(args, dict) else {}, scope):
            yield when, target


def _agy(path: Path, scope: Scope):
    # conversations/<id>.db 是 agy 的会话库；工具调用在 brain/<id>/ 下的 transcript_full.jsonl 里
    transcript = path.parents[1] / "brain" / path.stem / ".system_generated" / "logs" / "transcript_full.jsonl"
    for d in _lines(transcript):
        for call in d.get("tool_calls") or []:
            for target in _tool(call.get("name"), call.get("args") or {}, scope):
                yield _stamp(d.get("created_at")), target


def _pi(path: Path, scope: Scope):
    for d in _lines(path):
        message = d.get("message") or {}
        content = message.get("content")
        for item in content if isinstance(content, list) else []:
            if item.get("type") == "toolCall":
                args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
                for target in _tool(item.get("name"), args, scope):
                    yield _stamp(message.get("timestamp") or d.get("timestamp")), target


READERS = {"claude": _claude, "codex": _codex, "agy": _agy, "pi": _pi}


def reads_since(agent: str | None, path: str | Path | None, since: float, scope: Scope) -> list[str]:
    """since（纪元秒）之后指挥读的项目文件，按时间先后；程序或记录读不到时返回空表。"""
    reader = READERS.get(agent or "")
    if reader is None or not path:
        return []
    try:
        return [target for when, target in reader(Path(path), scope) if when is not None and when > since]
    except OSError:
        return []


def notice(count: int, targets: list[str], workspace: str) -> str:
    names = []
    for target in targets:
        short = os.path.relpath(target, workspace) if os.path.isabs(target) and workspace else target
        short = "(search in the project)" if short == "." else short
        if short not in names:
            names.append(short)
    listed = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return (f"@conductor Since your last ens command you have read or searched project files {count} times "
            f"({listed}). The conductor answers from the board, ens commands and members' posts. Stop reading: "
            "put the open question in a brief for a member (`--role look` for read-only research), tell the user "
            "who is finding out, and answer a member's implementation question with the goal and the acceptance "
            "criteria, or send it to a reviewer.")
