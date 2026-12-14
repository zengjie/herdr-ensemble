"""指挥目录的 Git 检查和一次性放行。"""
from __future__ import annotations

import fcntl
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from . import ops, store, workspace
from .messages import msg, using_language
from .store import CONDUCTOR, EnsembleError


def _git(cwd, *args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=cwd,
                                   stderr=subprocess.DEVNULL, timeout=5).decode(errors="replace")


def _snapshot(cwd, git_dir):
    data = _git(cwd, "status", "--porcelain=v2", "--branch", "--no-renames", "-z", "-uall", "--", ".")
    paths = []
    for row in data.split("\0"):
        if row.startswith("# branch.oid "):
            head = row.split()[-1]
        elif row.startswith("# branch.head "):
            branch = row.split()[-1]
        elif row.startswith("u "):
            return None
        elif row.startswith("1 "):
            paths.append(row.split(" ", 8)[8])
        elif row.startswith("? "):
            paths.append(row[2:])
    if workspace._rebasing(git_dir) or (git_dir / "MERGE_HEAD").exists():
        return None
    return dict(head=head, branch=branch, dirty=sorted(paths))


def start(e):
    """在首个任务保存前记住已有改动。调用方持有看板锁。"""
    cwd = e.meta()["cwd"]
    try:
        directory, common, prefix = _git(cwd, "rev-parse", "--path-format=absolute", "--git-dir",
                                         "--git-common-dir", "--show-prefix").splitlines()
        state = _snapshot(cwd, Path(directory))
        if state:
            state.update(directory=directory, common=common, prefix=prefix)
            e._write("guard.json", state)
    except (OSError, subprocess.SubprocessError, ValueError):
        return


def landed(e, before, after):
    state = e._read("guard.json", None)
    if state:
        state.setdefault("lands", []).append([before, after])
        e._write("guard.json", state)


def _committed(cwd, before, after):
    if before == after:
        return set()
    revision = after if before == "(initial)" else f"{before}..{after}"
    names = _git(cwd, "log", "--format=", "--name-only", "--no-renames", "-z", revision, "--", ".")
    return set(names.split("\0")) - {""}


def check(e):
    meta = e.meta()
    if meta.get("ended") or not e.tasks()["tasks"]:
        return
    cwd = meta["cwd"]
    state = e._read("guard.json", None)
    if not state:
        with e.lock():
            start(e)
        return
    try:
        with (Path(state["common"]) / "ensemble-land.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state = e._read("guard.json", None)
            current = _snapshot(cwd, Path(state["directory"]))
            if not current or current["branch"] != state["branch"]:
                return
            head = state["head"]
            changed = set(current["dirty"])
            for before, after in state.pop("lands", []):
                changed.update(_committed(cwd, head, before))
                head = after
            changed.update(_committed(cwd, head, current["head"]))
            changed.difference_update(state["dirty"])
            with e.lock(), using_language(meta.get("lang", "zh")):
                members = e.members()
                shared = any(n != CONDUCTOR and not m["dismissed"] and m["workspace"] == cwd
                             for n, m in members.items())
                grant = e._read("allow-edit.json", {})
                path = state["prefix"] + grant.get("file", "")
                if path in changed and grant.get("until", 0) >= time.time():
                    changed.remove(path)
                    e._write("allow-edit.json", {})
                if changed and not shared and not e.meta().get("ended"):
                    files = ", ".join(json.dumps(p, ensure_ascii=False) for p in sorted(changed))
                    ops._append(e, members, msg("scribe"), msg("guard_notice", files),
                                kind="guard", notify=[CONDUCTOR])
                if current["head"] != state["head"] or current["dirty"] != state["dirty"]:
                    state.update(current)
                    e._write("guard.json", state)
    except (OSError, subprocess.SubprocessError):
        return


def allow(e, terminal, file):
    with e.lock():
        meta = e.meta()
        if meta.get("ended") or ops.who_is(e, terminal):
            raise EnsembleError(msg("guard_external"))
        root = Path(meta["cwd"]).resolve()
        target = (root / file).resolve()
        if not target.is_relative_to(root) or target.is_dir():
            raise EnsembleError(msg("guard_path"))
        name = str(target.relative_to(root))
        text = msg("guard_allowed", json.dumps(name, ensure_ascii=False))
        ops._append(e, e.members(), "user", text, kind="allow-edit", notify=[CONDUCTOR])
        e._write("allow-edit.json", dict(file=name, until=time.time() + 600))
        print(text)


def hook(terminal):
    if not terminal:
        return 0
    try:
        e = store.find(None, terminal)
    except EnsembleError:
        return 0
    if ops.who_is(e, terminal) != CONDUCTOR or not e.tasks()["tasks"]:
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    meta = e.meta()
    root = Path(meta["cwd"]).resolve()
    tool = data.get("tool_name")
    inputs = data.get("tool_input", {})
    if tool == "apply_patch":
        # A hook can only reject the whole patch. A move names both endpoints.
        files = re.findall(r"^[ \t]*\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$",
                           inputs.get("command", ""), re.MULTILINE)
        files = [file.strip() for file in files]
    elif tool in ("Edit", "Write") and inputs.get("file_path"):
        files = [inputs["file_path"]]
    else:
        return 0
    cwd = Path(data.get("cwd") or root)
    targets = [(cwd / file).resolve() for file in files]
    if not any(target.is_relative_to(root) for target in targets):
        return 0
    with e.lock():
        if e.meta().get("ended"):
            return 0
        grant = e._read("allow-edit.json", {})
        if (len(targets) == 1 and grant.get("file") == str(targets[0].relative_to(root))
                and not grant.get("used")
                and grant["until"] >= time.time()):
            grant.update(used=True, until=time.time() + 120)
            e._write("allow-edit.json", grant)
            return 0
    with using_language(meta.get("lang", "zh")):
        print(msg("guard_deny"), file=sys.stderr)
    return 2
