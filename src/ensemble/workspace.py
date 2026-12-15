"""独立工作区的创建、串行合入和清理。"""
from __future__ import annotations

import fcntl
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path

from .messages import msg
from .store import EnsembleError


def _git(cwd, *args):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)
    except OSError as err:
        raise EnsembleError(msg("git_unavailable", cwd, err)) from err
    if r.returncode:
        raise EnsembleError(msg("git_failed", args[0], r.stderr.strip() or r.stdout.strip()))
    return r.stdout.strip()


def _directory():
    settings = Path.home() / ".config/herdr-app/settings.json"
    try:
        data = json.loads(settings.read_text())
        directory = data.get("worktrees", {}).get("directory") or data.get("worktrees.directory")
        return Path(directory or "~/.herdr/worktrees").expanduser().resolve()
    except (OSError, ValueError, TypeError, AttributeError):
        return Path.home() / ".herdr/worktrees"


def _branch(cwd):
    return _git(cwd, "branch", "--show-current")


def _common(cwd):
    return _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")


def has_head_commit(cwd):
    try:
        _git(cwd, "rev-parse", "--verify", "HEAD^{commit}")
    except EnsembleError:
        return False
    return True


def create(cwd, ens_id, name):
    repo = Path(_git(cwd, "rev-parse", "--show-toplevel"))
    base = _branch(cwd)
    if not base:
        raise EnsembleError(msg("detached"))
    branch = f"ens/{ens_id}/{name}"
    path = _directory() / repo.name / branch.replace("/", "-")
    _git(cwd, "worktree", "add", "-b", branch, str(path), "HEAD")
    return {"workspace": str(path), "branch": branch, "base_branch": base}


def git_dirs(path):
    # Codex 会单独保护 worktree 的索引目录，即使它在共用 .git 内。
    return _common(path), _git(path, "rev-parse", "--absolute-git-dir")


@contextmanager
def land_lock(cwd):
    """同仓库的所有合奏共用这把锁，跑检查时不占用看板锁。"""
    try:
        with (Path(_common(cwd)) / "ensemble-land.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
    except OSError as err:
        raise EnsembleError(msg("workspace_failure", err)) from err


def _verify(member):
    path = member["workspace"]
    if _branch(path) != member["branch"]:
        raise EnsembleError(msg("wrong_branch", path, member['branch']))


def _dirty(path):
    return bool(_git(path, "status", "--porcelain", "--untracked-files=all"))


def _pending(member):
    return _git(member["workspace"], "rev-list", "-1", f"refs/heads/{member['base_branch']}..HEAD")


def protect(member, force):
    _verify(member)
    if not force and (_dirty(member["workspace"]) or _pending(member)):
        raise EnsembleError(msg("protected", member['workspace'], member['base_branch']))


def remove(cwd, member, force=False):
    protect(member, force)
    _git(cwd, "worktree", "remove", *(["--force"] if force else []), member["workspace"])
    _git(cwd, "branch", "-D", member["branch"])


def _check(path, command, result):
    if not command:
        result["status"] = "skipped"
        return
    try:
        code = subprocess.run(command, cwd=path, shell=True).returncode
    except OSError:
        result["status"] = "start_failed"
        raise
    except KeyboardInterrupt:
        result["status"] = "interrupted"
        raise
    result.update(status="exited", exit_code=code)
    if code:
        raise EnsembleError(msg("check_failed", code, command))


def check_text(result):
    if result["status"] == "exited":
        code = result["exit_code"]
        return msg("land_check_failed_exit" if code else "land_check_exit", code)
    return msg({
        "skipped": "skipped",
        "not_run": "land_check_not_run",
        "start_failed": "land_check_start_failed",
        "interrupted": "land_check_interrupted",
    }[result["status"]])


def _describe(path):
    try:
        branch = _branch(path) or "detached HEAD"
        head = _git(path, "rev-parse", "HEAD")
        return msg("git_state", path, branch, head, msg("dirty") if _dirty(path) else msg("clean"))
    except EnsembleError as err:
        return msg("git_error", path, err)


def _rebasing(git_dir):
    return any((git_dir / d).exists() for d in ("rebase-merge", "rebase-apply"))


def land(cwd, member, command, record):
    """调用者持有合入锁。快进成功后，即使复查失败也记录事实。"""
    path, base = member["workspace"], member["base_branch"]
    stage = msg("preflight")
    advice = msg("verify_advice", base)
    evidence = None
    try:
        _verify(member)
        if _branch(cwd) != base:
            raise EnsembleError(msg("base_wrong", base))
        if _dirty(path):
            raise EnsembleError(msg("member_dirty"))
        if not _pending(member):
            raise EnsembleError(msg("nothing_to_merge"))
        target = _git(cwd, "rev-parse", "HEAD")
        stage = msg("rebase")
        advice = msg("conflict_advice")
        git_dir = Path(_git(path, "rev-parse", "--absolute-git-dir"))
        if _rebasing(git_dir):
            raise EnsembleError(msg("rebasing"))
        if _git(path, "rev-list", "-1", f"HEAD..{target}"):
            try:
                _git(path, "rebase", "--no-autostash", "--no-update-refs", target)
            except EnsembleError as err:
                if _rebasing(git_dir):
                    _git(path, "rebase", "--abort")
                    raise EnsembleError(msg("aborted", err)) from err
                raise
        head = _git(path, "rev-parse", "HEAD")
        if head == target:
            raise EnsembleError(msg("no_commits"))
        stage = msg("before_check")
        advice = msg("fix_advice")
        evidence = {
            "target_sha": head, "merged": False,
            "before_check": {"status": "not_run"},
            "after_check": {"status": "not_run"},
        }
        _check(path, command, evidence["before_check"])
        _verify(member)
        if _dirty(path) or _git(path, "rev-parse", "HEAD") != head:
            raise EnsembleError(msg("member_changed"))
        stage = msg("merge")
        advice = msg("base_advice", base)
        if _branch(cwd) != base or _git(cwd, "rev-parse", "HEAD") != target:
            raise EnsembleError(msg("base_changed"))
        _git(cwd, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", head)
        evidence["merged"] = True
        stage = msg("after_check")
        advice = msg("merged_advice", base, head)
        _check(cwd, command, evidence["after_check"])
    except (EnsembleError, OSError) as err:
        raise EnsembleError(msg("land_failed", stage, err, _describe(path), _describe(cwd), advice)) from err
    finally:
        if evidence is not None:
            summary = msg("land_merged" if evidence["merged"] else "land_stopped", member["branch"], base, head,
                          check_text(evidence["before_check"]), check_text(evidence["after_check"]))
            record(summary, target, evidence)
    return summary
