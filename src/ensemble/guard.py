"""指挥目录的 Git 检查和一次性放行。"""
from __future__ import annotations

import fcntl
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from . import agyswarm, ops, store, workspace
from .messages import msg, using_language
from .store import CONDUCTOR, EnsembleError


SWARM_EVERY = 600  # agy swarm 成员改的文件，隔多久汇总成一帖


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


# HEAD 日志里这几种动作是把别处的提交并进来：成员分支合入、快进、拉取，不是有人在这个目录里改文件。
_JOINED = ("merge ", "commit (merge)", "pull")


def _arrived(cwd, head, current):
    """HEAD 从 head 走到 current 带来的文件，不含用 merge、快进、pull 并进来的那些。

    逐条看 HEAD 日志：普通提交、amend、reset 照常算改动；并进来的不算。
    日志里找不到 head（被清掉了）就退回按提交列表算，全部算改动。"""
    if head == current:
        return set()
    rows = [r.split("\t", 1) for r in _git(cwd, "reflog", "show", "--format=%H%x09%gs", "HEAD").splitlines()]
    rows = [r for r in rows if len(r) == 2]
    for i, (sha, _) in enumerate(rows):
        if sha == head:
            break
    else:
        return _committed(cwd, head, current)
    changed, before = set(), head
    for sha, action in reversed(rows[:i]):
        if sha != before and not action.startswith(_JOINED):
            names = _git(cwd, "diff", "--name-only", "--no-renames", "-z", before, sha, "--", ".")
            changed |= set(names.split("\0")) - {""}
        before = sha
    return changed


def _repo_root(state, cwd):
    root = Path(cwd).resolve()
    if state["prefix"]:
        root = root.parents[len(state["prefix"].strip("/").split("/")) - 1]
    return root


def _protocol_files(e, state, cwd, paths):
    """The question and reply files of the project's ticket system (for example the sidebar's .scratch question and
    reply files). The conductor and the sidebar write them while a question is asked or answered, so they are not
    changes to the directory that the conductor should be told about."""
    from . import tickets
    current = tickets.system(e)
    if not current or not hasattr(current[0], "is_protocol_file"):
        return set()
    adapter, found = current
    root, project = _repo_root(state, cwd), Path(found.get("root") or cwd).resolve()
    out = set()
    for path in paths:
        try:
            rel = (root / path).resolve().relative_to(project).as_posix()
        except (OSError, ValueError):
            continue
        if adapter.is_protocol_file(found, rel):
            out.add(path)
    return out


def _ens_wrote(e, state, cwd):
    """ens 自己写进工单文件、文件里还是 ens 写的那个状态的工单，返回它们相对仓库根的路径。

    ens 每次写工单都记在 ticket-writes.json（不论工单有没有关联任务），关联了任务的还记在任务上（ticket_wrote）。文件里的状态或 Assignee 和记的一致才算 ens 写的；
    被改成别的，说明有人又动过，这条仍然报。"""
    from . import tickets
    current = tickets.system(e)
    if not current:
        return set()
    adapter, found = current
    root = _repo_root(state, cwd)
    paths = set()
    records = [*e._read("ticket-writes.json", {}).items()]
    for task in e.tasks()["tasks"]:
        records.extend((task.get("ticket_wrote") or {}).items())
    for tid, wrote in records:
        try:
            t = adapter.find(found, tid)
            if not t or t.get("missing") or t["state"] != wrote["state"]:
                continue
            if wrote.get("assignee") and "assignee" in t and (t["assignee"] or "") != wrote["assignee"]:
                continue
            paths.add(Path(t["path"]).resolve().relative_to(root).as_posix())
        except (OSError, ValueError, UnicodeError):
            continue
    return paths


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
            changed.update(_arrived(cwd, head, current["head"]))
            changed.difference_update(state["dirty"])
            with e.lock(), using_language(meta.get("lang", "zh")):
                held = False
                members = e.members()
                shared = any(n != CONDUCTOR and not m["dismissed"] and m["workspace"] == cwd
                             for n, m in members.items())
                grant = e._read("allow-edit.json", {})
                path = state["prefix"] + grant.get("file", "")
                wrote = _ens_wrote(e, state, cwd)
                changed -= wrote
                changed -= _protocol_files(e, state, cwd, changed)
                # ens 写的工单不记进「已有改动」：之后有人把它改成别的，那次改动还要报
                current["dirty"] = [p for p in current["dirty"] if p not in wrote]
                if path in changed and grant.get("until", 0) >= time.time():
                    changed.remove(path)
                    e._write("allow-edit.json", {})
                if changed and not shared and not e.meta().get("ended") and agyswarm.running(e):
                    # agy swarm 成员（inherit）直接改指挥的目录：攒着，十分钟一帖，不点名
                    state["swarm_files"] = sorted({*state.get("swarm_files", []), *changed})
                    changed, held = set(), True
                due = time.time() - state.get("swarm_posted", 0) >= SWARM_EVERY
                if state.get("swarm_files") and due and not e.meta().get("ended"):
                    files = ", ".join(json.dumps(p, ensure_ascii=False) for p in state.pop("swarm_files"))
                    ops._append(e, members, msg("scribe"), msg("guard_swarm", files), kind="guard_swarm", notify=[])
                    state["swarm_posted"] = time.time()
                    held = True
                if changed and not shared and not e.meta().get("ended"):
                    files = ", ".join(json.dumps(p, ensure_ascii=False) for p in sorted(changed))
                    ops._append(e, members, msg("scribe"), msg("guard_notice", files),
                                kind="guard", notify=[CONDUCTOR])
                if held or current["head"] != state["head"] or current["dirty"] != state["dirty"]:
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
