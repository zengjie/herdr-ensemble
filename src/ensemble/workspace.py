"""独立工作区的创建、串行合入和清理。"""
from __future__ import annotations

import fcntl
import json
import re
import shutil
import subprocess
import tempfile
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


def is_repository(cwd):
    try:
        _git(cwd, "rev-parse", "--git-dir")
    except EnsembleError:
        return False
    return True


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


def _unmerged(member):
    """成员分支上，基准分支里没有等价补丁的提交（git cherry 标 + 的那些），从旧到新。

    ens land 变基后，基准分支里是同一补丁的新提交号，旧提交号不在基准分支上，但补丁是等价的，这里不算未合入。
    基准分支的祖先本来就不在 cherry 的输出里。
    """
    out = _git(member["workspace"], "cherry", f"refs/heads/{member['base_branch']}", f"refs/heads/{member['branch']}")
    return [line.split()[1] for line in out.splitlines() if line.startswith("+ ")]


def protect(member, force):
    """离场或删除前检查：工作区不能有未提交的改动，分支上也不能有还没合入基准分支的提交。force 跳过检查。"""
    _verify(member)
    if force:
        return
    if _dirty(member["workspace"]):
        raise EnsembleError(msg("protected", member["workspace"], member["base_branch"]))
    commits = _unmerged(member)
    if commits:
        raise EnsembleError(msg("unmerged_commits", member["workspace"], member["base_branch"], " ".join(c[:12] for c in commits)))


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
    if result["status"] == "identical":
        return msg("land_check_identical", result["tree"][:12])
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


def _is_ancestor(cwd, older, newer):
    r = subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=cwd, capture_output=True)
    return r.returncode == 0


def _resolve(cwd, rev):
    try:
        return _git(cwd, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    except EnsembleError:
        return None


def branch_head(member):
    return _git(member["workspace"], "rev-parse", f"refs/heads/{member['branch']}")


def resolve_at(member, rev):
    """--at 给的提交：要能解析，并且在成员分支上（是分支头或它的祖先）。"""
    path = member["workspace"]
    sha = _resolve(path, rev)
    if not sha or not _is_ancestor(path, sha, branch_head(member)):
        raise EnsembleError(msg("land_at_unknown", rev, member["branch"]))
    return sha


HEX = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])")


def named_commit(member, text):
    """交付帖里写到的提交中，在成员分支上、还不在基准分支上的最新那个；一个也没有时返回 None。"""
    path = member["workspace"]
    try:
        head, base = branch_head(member), _git(path, "rev-parse", f"refs/heads/{member['base_branch']}")
    except EnsembleError:
        return None
    found = []
    for word in dict.fromkeys(HEX.findall(text)):
        sha = _resolve(path, word)
        if sha and sha not in found and _is_ancestor(path, sha, head) and not _is_ancestor(path, sha, base):
            found.append(sha)
    newest = [sha for sha in found if all(other == sha or _is_ancestor(path, other, sha) for other in found)]
    return newest[0] if newest else None


def plan(member, at, named):
    """决定合入哪个提交、在哪合入。返回 (提交, 是否用临时工作区)。

    给了 --at，或成员工作区有未提交改动，或分支已经走到要合入的提交后面时，用临时工作区，不碰成员工作区。
    """
    head = branch_head(member)
    if at:
        return resolve_at(member, at), True
    commit = named or head
    return commit, commit != head or _dirty(member["workspace"])


def _rebase_onto(path, target, git_dir):
    if _git(path, "rev-list", "-1", f"HEAD..{target}"):
        try:
            _git(path, "rebase", "--no-autostash", "--no-update-refs", target)
        except EnsembleError as err:
            if _rebasing(git_dir):
                _git(path, "rebase", "--abort")
                raise EnsembleError(msg("aborted", err)) from err
            raise
    return _git(path, "rev-parse", "HEAD")


def land(cwd, member, command, record, *, at=None, temporary=False, twice=False):
    """调用者持有合入锁。快进成功后，即使复查失败也记录事实。

    temporary 为假时照旧在成员工作区变基、检查。为真时在 at 提交上建一个临时工作区，变基、检查都在那里做，
    成员工作区不动；临时工作区在任何结果下都删掉。成员工作区在检查期间有变化时，改用临时工作区接着合入
    刚检查过的提交，再跑一次检查。

    合入后的检查只在基准分支于检查期间前进过（这时把检查过的提交再变基一次）或 twice 为真时才跑；
    否则快进到的正是检查过的提交，树相同，记下树的哈希，不再跑。
    """
    if not temporary:
        try:
            return _land(cwd, member, command, record, None, twice=twice)
        except _MemberChanged as changed:
            return _land(cwd, member, command, record, changed.head, retried=True, twice=twice)
    return _land(cwd, member, command, record, at or branch_head(member), twice=twice)


class _MemberChanged(Exception):
    def __init__(self, head):
        self.head = head


def _land(cwd, member, command, record, at, retried=False, twice=False):
    base = member["base_branch"]
    temporary = at is not None
    path = member["workspace"]
    stage = msg("preflight")
    advice = msg("verify_advice", base)
    evidence = None
    scratch = None
    head = target = None
    try:
        if not temporary:
            _verify(member)
        if _branch(cwd) != base:
            raise EnsembleError(msg("base_wrong", base))
        target = _git(cwd, "rev-parse", "HEAD")
        if temporary:
            if _is_ancestor(cwd, at, target):
                raise EnsembleError(msg("nothing_to_merge"))
            scratch = Path(tempfile.mkdtemp(prefix=".ens-land-", dir=_scratch_root(cwd)))
            work = scratch / "tree"
            _git(cwd, "worktree", "add", "--detach", str(work), at)
            work = str(work)
        else:
            if _dirty(path):
                raise EnsembleError(msg("member_dirty"))
            if not _pending(member):
                raise EnsembleError(msg("nothing_to_merge"))
            work = path
        stage = msg("rebase")
        advice = msg("conflict_advice")
        git_dir = Path(_git(work, "rev-parse", "--absolute-git-dir"))
        if _rebasing(git_dir):
            raise EnsembleError(msg("rebasing"))
        head = _rebase_onto(work, target, git_dir)
        if head == target:
            raise EnsembleError(msg("no_commits"))
        stage = msg("before_check")
        advice = msg("fix_advice")
        evidence = {
            "target_sha": head, "merged": False,
            "before_check": {"status": "not_run"},
            "after_check": {"status": "not_run"},
        }
        if temporary:
            evidence.update(at=at, continues=True)
        _check(work, command, evidence["before_check"])
        if temporary:
            if _dirty(work) or _git(work, "rev-parse", "HEAD") != head:
                raise EnsembleError(msg("scratch_changed"))
        else:
            _verify(member)
            if _dirty(path) or _git(path, "rev-parse", "HEAD") != head:
                raise _MemberChanged(head)
        stage = msg("merge")
        advice = msg("base_advice", base)
        if _branch(cwd) != base:
            raise EnsembleError(msg("base_changed"))
        moved = _git(cwd, "rev-parse", "HEAD")
        if moved != target:
            # 检查期间基准分支前进了：把检查过的提交再变基到新的基准上，合入后的检查必须跑。
            stage = msg("rebase")
            advice = msg("conflict_advice")
            target = moved
            head = _rebase_onto(work, target, git_dir)
            evidence.update(target_sha=head, base_moved=True)
            stage = msg("merge")
            advice = msg("base_advice", base)
        _git(cwd, "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", head)
        evidence["merged"] = True
        stage = msg("after_check")
        advice = msg("merged_advice", base, head)
        if command and not twice and not evidence.get("base_moved"):
            # 合入后的树和检查过的树是同一棵：快进到的就是检查过的提交。
            evidence["after_check"] = {"status": "identical", "tree": _git(cwd, "rev-parse", f"{head}^{{tree}}")}
        else:
            _check(cwd, command, evidence["after_check"])
    except _MemberChanged:
        evidence = None
        raise
    except (EnsembleError, OSError) as err:
        failure = EnsembleError(msg("land_failed", stage, err, _describe(path), _describe(cwd), advice))
        failure.merged = bool(evidence and evidence["merged"])  # 合入后检查失败：基准分支已经前进
        failure.reason = f"{stage}: {(str(err).splitlines() or [''])[0]}"
        raise failure from err
    finally:
        if scratch is not None:
            _remove_scratch(cwd, scratch)
        if evidence is not None:
            if temporary:
                summary = msg("land_merged_at" if evidence["merged"] else "land_stopped_at", member["branch"], base,
                              head, at, check_text(evidence["before_check"]), check_text(evidence["after_check"]))
                if retried:
                    summary += msg("land_retried")
            else:
                summary = msg("land_merged" if evidence["merged"] else "land_stopped", member["branch"], base, head,
                              check_text(evidence["before_check"]), check_text(evidence["after_check"]))
            record(summary, target, evidence)
    return summary


def _scratch_root(cwd):
    root = _directory() / Path(_git(cwd, "rev-parse", "--show-toplevel")).name
    root.mkdir(parents=True, exist_ok=True)
    return root


def _remove_scratch(cwd, scratch):
    """删掉临时工作区：先让 git 忘掉它，再删目录。哪一步失败都接着做下一步。"""
    try:
        _git(cwd, "worktree", "remove", "--force", str(scratch / "tree"))
    except EnsembleError:
        pass
    shutil.rmtree(scratch, ignore_errors=True)
    try:
        _git(cwd, "worktree", "prune")
    except EnsembleError:
        pass
