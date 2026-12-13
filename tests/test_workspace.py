"""用临时 git 仓库和假 hc 从 ens 命令验证独立工作区。"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


def git(path, *args):
    return subprocess.check_output(["git", *args], cwd=path, text=True).strip()


def commit(path, filename, text):
    (path / filename).write_text(text)
    git(path, "add", filename)
    git(path, "commit", "-m", text)
    return git(path, "rev-parse", "HEAD")


@pytest.fixture
def repo(w, monkeypatch):
    monkeypatch.setenv("HOME", str(w.tmp))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    git(w.workdir, "init", "-b", "base")
    git(w.workdir, "config", "user.name", "Test")
    git(w.workdir, "config", "user.email", "test@example.invalid")
    commit(w.workdir, "shared", "initial")
    return w.workdir


def add(w, name="author"):
    w.add(name, workspace="worktree", agent="codex")
    return Path(w.members()[name]["workspace"])


def fails(w, *args, term="t1"):
    code, _, err = w.ens(*args, term=term)
    assert code and err
    return err


def test_create_and_launch(w, repo):
    settings = w.tmp / ".config/herdr-app/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"worktrees": {"directory": "~/my trees"}}))
    w.start()
    (repo / "untracked").touch()
    path = add(w)
    m = w.members()["author"]
    assert path == w.tmp / "my trees/work" / f"ens-{w.dir.name}-author"
    assert not (path / "untracked").exists()
    assert git(path, "branch", "--show-current") == m["branch"] == f"ens/{w.dir.name}/author"
    assert m["base_branch"] == "base"
    t = w.hc()["terminals"][m["terminal"]]
    assert t["cwd"] == str(path)
    assert "commit ID" in t["argv"][-1] and m["branch"] in t["argv"][-1]
    for arg in ("--git-dir", "--git-common-dir"):
        assert git(path, "rev-parse", "--path-format=absolute", arg) in t["argv"][2]
    assert t["argv"][2].count("--add-dir") == 3


def test_non_repo(w, monkeypatch):
    monkeypatch.setenv("HOME", str(w.tmp))
    w.start()
    assert "git" in fails(w, "add", "x", "--agent", "claude", "--workspace", "worktree", "x").lower()
    assert not w.board() and not w.calls("run")


@pytest.mark.parametrize("failure", ["launch", "mention"])
def test_add_failure_cleans_up(w, repo, failure):
    w.start()
    w.hc_edit(lambda st: st.update(fail_run=failure == "launch"))
    fails(w, "add", "x", "--agent", "claude", "--workspace", "worktree",
          "@nobody" if failure == "mention" else "x")
    assert "x" not in w.members()
    assert not git(repo, "branch", "--list", "ens/*")
    assert git(repo, "worktree", "list").count("[") == 1


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_land_rebases_checks_twice_and_dismisses(w, repo, lang):
    log = w.tmp / "checks"
    w.ok("new", "--lang", lang, "--check", f'pwd >> "{log}"', "test")
    path = add(w)
    assert path.parent == w.tmp / ".herdr/worktrees/work"
    original = commit(path, "a", "author")
    base = commit(repo, "b", "base")
    output = w.ok("land", "author")
    landed = git(repo, "rev-parse", "HEAD")
    assert landed != original and landed == git(path, "rev-parse", "HEAD")
    assert git(repo, "rev-parse", "HEAD^") == base
    assert log.read_text().splitlines() == [str(path), str(repo)]
    p = w.board()[-1]
    assert not p["mentions"] and landed[:8] in p["text"] and p["text"].count("通过" if lang == "zh" else "passed") == 2
    assert p["text"] == "[land] " + output.strip()
    assert ("新提交" if lang == "zh" else "no new commits") in fails(w, "land", "author")
    w.ok("dismiss", "author")
    assert not path.exists() and not git(repo, "branch", "--list", "ens/*")


def test_land_keeps_member_merge_and_runs_both_checks(w, repo):
    log = w.tmp / "checks"
    w.ok("new", "--check", f'pwd >> "{log}"', "test")
    path = add(w)
    commit(path, "a", "author")
    commit(repo, "b", "base")
    git(path, "merge", "--no-edit", "base")
    merged = git(path, "rev-parse", "HEAD")
    w.ok("land", "author")
    assert git(repo, "rev-parse", "HEAD") == merged
    assert log.read_text().splitlines() == [str(path), str(repo)]


def test_dirty_and_unlanded_are_protected(w, repo):
    w.start()
    path = add(w)
    term = w.members()["author"]["terminal"]
    assert "指挥" in fails(w, "land", "author", term=term)
    assert "新提交" in fails(w, "land", "author")
    (path / "dirty").touch()
    assert "未提交" in fails(w, "land", "author")
    assert "--force" in fails(w, "dismiss", "author")
    commit(path, "dirty", "new")
    assert "--force" in fails(w, "dismiss", "author")
    assert not w.calls("kill") and path.exists()
    (path / "dirty").write_text("other")
    w.ok("dismiss", "author", "--force")
    assert not path.exists() and not git(repo, "branch", "--list", "ens/*")


def test_rebase_conflict_aborts_and_keeps_both_heads(w, repo):
    w.start()
    path = add(w)
    member = commit(path, "shared", "member")
    base = commit(repo, "shared", "base")
    err = fails(w, "land", "author")
    assert "变基" in err and "冲突" in err
    assert git(repo, "rev-parse", "HEAD") == base
    assert git(path, "rev-parse", "HEAD") == member
    assert git(path, "branch", "--show-current") == w.members()["author"]["branch"]
    assert not git(path, "status", "--porcelain")


def test_check_override_and_failures_before_and_after(w, repo):
    w.ok("new", "test", "--check", "exit 17")
    path = add(w)
    member = commit(path, "a", "new")
    assert "合入前" in fails(w, "land", "author")
    assert not (repo / "a").exists()
    err = fails(w, "land", "author", "--check", f'test "$PWD" = "{path}"')
    assert "合入后" in err and member[:8] in err
    assert git(repo, "rev-parse", "HEAD") == member
    assert not w.board()[-1]["mentions"] and "失败" in w.board()[-1]["text"]


def test_skip_checks_and_reject_wrong_base(w, repo):
    w.start()
    path = add(w)
    commit(path, "a", "new")
    git(repo, "switch", "-c", "other")
    assert "base" in fails(w, "land", "author")
    assert not (repo / "a").exists()
    git(repo, "switch", "base")
    assert "没有跑检查" in w.ok("land", "author")


def test_concurrent_lands_are_serial(w, repo):
    w.start()
    for name in ("a", "b"):
        commit(add(w, name), name, name)
    lock = w.tmp / "checking"
    check = f'mkdir "{lock}" && sleep 0.1 && rmdir "{lock}"'
    env = dict(os.environ, HC_TERMINAL_ID="t1")
    procs = [subprocess.Popen([sys.executable, "-m", "ensemble", "land", n, "--check", check],
                              env=env, stderr=subprocess.PIPE, text=True) for n in ("a", "b")]
    for proc in procs:
        _, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
    assert (repo / "a").exists() and (repo / "b").exists()


def test_fast_forward_failure_preserves_conductor_changes(w, repo):
    w.start()
    path = add(w)
    head = commit(path, "shared", "member")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "shared").write_text("local")
    err = fails(w, "land", "author")
    assert "快进" in err and base in err and head in err
    assert git(repo, "rev-parse", "HEAD") == base
    assert (repo / "shared").read_text() == "local"
    assert git(path, "rev-parse", "HEAD") == head


def test_check_cannot_change_commit_under_test(w, repo):
    w.start()
    path = add(w)
    commit(path, "a", "author")
    assert "检查期间" in fails(w, "land", "author", "--check", "git commit --allow-empty -m unexpected")
    assert not (repo / "a").exists()


def test_no_land_for_shared_workspace(w, repo):
    w.start()
    w.add("shared")
    assert "独立工作区" in fails(w, "land", "shared")


def test_preapproved_worktree_trust(w, repo):
    w.ok("new", "test", "--trust-workspace")
    w.hc_edit(lambda s: s.update(initial_records={"startup/trust": {"app": "codex", "state": "blocked"}}))
    w.ok("add", "dev", "--agent", "codex", "--workspace", "worktree", "test", env={"ENSEMBLE_TRUST_WAIT": "1"})
    m = w.members()["dev"]
    assert m["workspace"] != str(repo) and m["workspace"] in w.board()[-1]["text"]
    assert w.calls("keys")[0]["argv"][-1] == "enter"
    w.ok("dismiss", "dev")
