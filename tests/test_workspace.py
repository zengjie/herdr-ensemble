"""用临时 git 仓库和假 hc 从 ens 命令验证独立工作区。"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from ensemble.messages import msg, using_language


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


@pytest.mark.parametrize("agent,options,isolated", [
    ("claude", ("--role", "build"), True),
    ("claude", ("--role", "hard"), True),
    ("echo", ("--role", "chore"), True),
    ("claude", ("--role", "review"), False),
    ("claude", ("--role", "look"), False),
    ("claude", (), False),
    ("echo", (), False),
    ("claude", ("--role", "build", "--workspace", "inherit"), False),
    ("claude", ("--role", "review", "--workspace", "worktree"), True),
])
def test_workspace_defaults_and_overrides(w, repo, agent, options, isolated):
    w.start()
    out = w.ok("add", "dev", "--agent", agent, *options, "test")
    member = w.members()["dev"]
    actual = w.hc()["terminals"][member["terminal"]]["cwd"]
    assert actual == member["workspace"]
    if isolated:
        assert actual != str(repo.resolve())
        assert git(actual, "branch", "--show-current") == member["branch"] == f"ens/{w.dir.name}/dev"
    else:
        assert actual == str(repo.resolve()) and "branch" not in member
    first_message = w.hc()["terminals"][member["terminal"]]["argv"][-1]
    shared_rule = ("Do not commit on any branch unless the brief explicitly authorizes a commit "
                   "and names the branch. By default, leave your changes in place and report them.")
    assert (shared_rule in first_message) == ("inherit" in options)
    assert "没有可用的 Git 提交" not in out


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_parallel_shared_editors_warn_on_add_and_status(w, repo, lang):
    w.ok("new", "--lang", lang, "test")
    with using_language(lang):
        warning = msg("workspace_parallel_editors")

    def add_in_role(name, role, *options):
        return w.ok("add", name, "--agent", "claude", "--role", role, *options, "test")

    assert warning not in add_in_role("first", "build", "--workspace", "inherit")
    assert warning not in add_in_role("isolated", "hard")
    assert warning not in add_in_role("reviewer", "review", "--workspace", "inherit")
    assert warning not in w.ok("status")
    assert add_in_role("second", "chore", "--workspace", "inherit").splitlines().count(warning) == 1
    assert warning not in add_in_role("observer", "look", "--workspace", "inherit")
    assert w.ok("status").splitlines().count(warning) == 1
    w.ok("dismiss", "first")
    assert warning not in w.ok("status", "--all")


@pytest.mark.parametrize("initialized,lang,notice", [
    (True, "zh", "dev 与指挥共用目录，因为当前目录没有可用的 Git 提交。"),
    (False, "en", "dev shares the conductor’s directory because there is no Git commit checked out there."),
])
def test_workspace_default_falls_back_without_commit(w, initialized, lang, notice):
    if initialized:
        git(w.workdir, "init", "-b", "base")
    w.ok("new", "--lang", lang, "test")
    out = w.ok("add", "dev", "--agent", "claude", "--role", "build", "test")
    member = w.members()["dev"]
    assert w.hc()["terminals"][member["terminal"]]["cwd"] == member["workspace"] == str(w.workdir.resolve())
    assert "branch" not in member and out.splitlines().count(notice) == 1
    assert "Do not commit on any branch" in w.hc()["terminals"][member["terminal"]]["argv"][-1]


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
    w.add("author", role="build")
    path = Path(w.members()["author"]["workspace"])
    assert path.parent == w.tmp / ".herdr/worktrees/work"
    original = commit(path, "a", "author")
    base = commit(repo, "b", "base")
    output = w.ok("land", "author")
    landed = git(repo, "rev-parse", "HEAD")
    assert landed != original and landed == git(path, "rev-parse", "HEAD")
    assert git(repo, "rev-parse", "HEAD^") == base
    # 基准分支在检查期间没动：合入后的树就是检查过的树，不再跑第二遍
    assert log.read_text().splitlines() == [str(path)]
    p = w.board()[-1]
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    assert not p["mentions"] and landed in p["text"] and p["text"].count("退出码 0" if lang == "zh" else "exit code 0") == 1
    assert tree[:12] in p["text"]
    assert p["text"] == "[land] " + output.strip()
    assert (p["kind"], p["member"], p["task"], p["target_sha"], p["merged"]) == ("land", "author", "E-1", landed, True)
    assert p["before_check"] == {"status": "exited", "exit_code": 0}
    assert p["after_check"] == {"status": "identical", "tree": tree}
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
    w.ok("land", "author", "--check-twice")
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


def test_dismiss_after_a_rebased_landing_at_a_commit(w, repo):
    """ens land --at 在临时工作区变基，基准分支里是新提交号；成员分支还指着旧提交号，补丁却等价，离场不能被拦。"""
    w.start()
    path = add(w)
    original = commit(path, "a", "author")
    commit(repo, "b", "base")
    w.ok("land", "author", "--at", original)
    landed = git(repo, "rev-parse", "HEAD")
    assert landed != original and git(path, "rev-parse", "HEAD") == original
    assert git(repo, "cherry", "HEAD", original) == f"- {original}"
    w.ok("dismiss", "author")
    assert not path.exists() and not git(repo, "branch", "--list", "ens/*")
    assert (repo / "a").exists()


def test_dismiss_refuses_only_the_commits_without_an_equivalent_in_main(w, repo):
    w.start()
    path = add(w)
    original = commit(path, "a", "author")
    commit(repo, "b", "base")
    w.ok("land", "author", "--at", original)
    extra = commit(path, "c", "extra")
    err = fails(w, "dismiss", "author")
    assert "--force" in err and extra[:12] in err and original[:12] not in err
    assert not w.calls("kill") and path.exists()
    w.ok("dismiss", "author", "--force")
    assert not path.exists() and not git(repo, "branch", "--list", "ens/*")


def test_dismiss_refuses_uncommitted_changes_even_when_commits_are_merged(w, repo):
    w.start()
    path = add(w)
    original = commit(path, "a", "author")
    commit(repo, "b", "base")
    w.ok("land", "author", "--at", original)
    (path / "dirty").touch()
    err = fails(w, "dismiss", "author")
    assert "未提交" in err and original[:12] not in err
    assert not w.calls("kill") and path.exists()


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
    code, _, err = w.ens("land", "author")
    assert code == 1 and "合入前" in err and "退出码 17" in err
    assert not (repo / "a").exists()
    pre = w.board()[-1]
    assert pre["kind"] == "land" and pre["target_sha"] == member and pre["merged"] is False
    assert pre["before_check"] == {"status": "exited", "exit_code": 17}
    assert pre["after_check"] == {"status": "not_run"}
    assert "lands" not in json.loads((w.dir / "guard.json").read_text())
    code, _, err = w.ens("land", "author", "--check-twice", "--check", f'test "$PWD" = "{path}" || exit 23')
    assert code == 1 and "合入后" in err and member in err and "退出码 23" in err
    assert git(repo, "rev-parse", "HEAD") == member
    post = w.board()[-1]
    assert not post["mentions"] and "失败" in post["text"]
    assert post["target_sha"] == member and post["merged"] is True
    assert post["before_check"] == {"status": "exited", "exit_code": 0}
    assert post["after_check"] == {"status": "exited", "exit_code": 23}
    assert json.loads((w.dir / "guard.json").read_text())["lands"][-1][-1] == member
    recap = w.ok("recap")
    assert f"#{post['seq']} author  任务 E-1  {member}  已合入" in recap and "退出码 23" in recap
    assert f"#{pre['seq']} author" not in recap

    later = commit(path, "b", "second commit")
    recap = w.ok("recap")
    assert member in recap and later not in recap
    w.ok("land", "author", "--check-twice", "--check", "false | true")
    retry = w.board()[-1]
    assert retry["target_sha"] == later and retry["merged"] is True
    assert retry["before_check"] == retry["after_check"] == {"status": "exited", "exit_code": 0}
    recap = w.ok("recap")
    assert later in recap and member not in recap
    assert "退出码 0" in recap and "通过" not in recap


def test_land_records_skipped_checks_and_excludes_check_command_and_output(w, repo):
    w.ok("new", "test")
    path = add(w)
    first = commit(path, "a", "first")
    w.ok("land", "author")
    event = w.board()[-1]
    assert event["target_sha"] == first and event["merged"] is True
    assert event["before_check"] == event["after_check"] == {"status": "skipped"}
    out = w.ok("recap")
    assert first in out and out.count("没有跑检查") == 2

    commit(path, "b", "second")
    w.ok("land", "author", "--check", "printf '%s%s' check-output- private")
    for private in ("check-output-", "check-output-private", "printf"):
        assert private not in (w.dir / "board.jsonl").read_text()
        assert private not in w.ok("recap")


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


@pytest.mark.parametrize("ask_trust", [False, True])
def test_default_worktree_trust(w, repo, ask_trust):
    w.ok("new", *(["--ask-trust"] if ask_trust else []), "test")
    w.hc_edit(lambda s: s.update(initial_records={"startup/trust": {"app": "codex", "state": "blocked"}}))
    out = w.ok("add", "dev", "--agent", "codex", "--role", "build", "test", env={"ENSEMBLE_TRUST_WAIT": "1"})
    m = w.members()["dev"]
    assert m["workspace"] != str(repo.resolve())
    if ask_trust:
        assert not w.calls("keys")
        assert m["startup_prompt"]["cwd"] == m["workspace"]
        assert f"ens trust dev --user -e {w.dir.name}" in out
    else:
        assert w.board()[-1]["automatic"] and m["workspace"] == w.board()[-1]["cwd"]
        assert [call["argv"][-1] for call in w.calls("keys")] == ["enter"]
    w.ok("dismiss", "dev")


def test_guard_tracks_dirty_and_committed_across_land(w, repo):
    from ensemble.delivery import Delivery
    from ensemble.store import Ensemble
    w.start()
    e = Ensemble(w.dir)
    d = Delivery(e, None)
    (repo / "old").touch()
    d.check_guard(0)
    assert not (w.dir / "guard.json").exists()
    w.add("author", role="build")
    path = Path(w.members()["author"]["workspace"])
    (repo / "新 @all").touch()
    d.check_guard(59)
    assert w.board()[-1]["kind"] == "brief"
    d.check_guard(60)
    assert w.board()[-1]["mentions"] == ["conductor"]
    assert "新 @all" in w.board()[-1]["text"] and "old" not in w.board()[-1]["text"]
    Delivery(e, None).check_guard(0)
    git(repo, "add", ".")
    git(repo, "commit", "-m", "same batch")
    commit(repo, "direct", "outside land")
    commit(path, "member", "landed")
    w.ok("land", "author")
    commit(repo, "after", "after land")
    d.check_guard(120)
    notes = [p["text"] for p in w.board() if p.get("kind") == "guard"]
    assert len(notes) == 2
    assert "direct" in notes[-1] and "after" in notes[-1]
    assert all(x not in notes[-1] for x in ("member", "old", "新 @all"))


def test_guard_ignores_merges_and_fast_forwards_but_not_commits(w, repo):
    from ensemble import guard
    from ensemble.store import Ensemble
    w.start()
    w.add("author", role="build", workspace="worktree")
    path = Path(w.members()["author"]["workspace"])
    e = Ensemble(w.dir)
    guard.check(e)
    commit(path, "ff", "member work")
    git(repo, "merge", "--ff-only", git(path, "rev-parse", "HEAD"))  # a plain merge, not ens land
    guard.check(e)
    commit(path, "joined", "more member work")
    commit(repo, "side", "conductor side")
    git(repo, "merge", "--no-edit", git(path, "rev-parse", "HEAD"))  # a merge commit
    guard.check(e)
    commit(repo, "typed", "someone committed")
    guard.check(e)
    notes = [p["text"] for p in w.board() if p.get("kind") == "guard"]
    # the plain commits are still reported; what the two merges brought is not
    assert len(notes) == 2 and notes[0].endswith('"side"') and notes[1].endswith('"typed"')


def test_guard_skips_shared_and_busy_worktree(w, repo):
    from ensemble import guard, workspace
    from ensemble.store import Ensemble
    w.start()
    w.add("shared", role="build", workspace="inherit")
    e = Ensemble(w.dir)
    (repo / "shared").write_text("member")
    w.ok("dismiss", "shared", "--force")
    guard.check(e)
    (repo / "new").touch()
    with workspace.land_lock(repo):
        guard.check(e)
    for name in ("MERGE_HEAD", "rebase-merge"):
        flag = repo / ".git" / name
        flag.touch()
        guard.check(e)
        flag.unlink()
    assert not any(p.get("kind") == "guard" for p in w.board())
    guard.check(e)
    assert '"new"' in w.board()[-1]["text"] and '"shared"' not in w.board()[-1]["text"]


def test_guard_hook_one_edit(w, repo, monkeypatch):
    from ensemble import guard
    from ensemble.store import Ensemble
    w.start()
    def edit(file="shared", tool="Edit", term="t1"):
        data = dict(cwd=str(repo), tool_name=tool, tool_input={"file_path": str(file)})
        return w.ens("guard", term=term, stdin=json.dumps(data))[0]
    assert edit() == 0
    member = add(w)
    assert edit() == edit(tool="Write") == 2
    assert edit(term=w.members()["author"]["terminal"]) == edit(member / "x") == 0
    assert edit(term=None) == edit(tool="Read") == 0
    args = ("allow-edit", "-e", w.dir.name)
    assert w.ens(*args, "shared")[0] == w.ens(*args, "../out", term=None)[0] == 1
    w.ok(*args, "shared", term=None)
    assert w.board()[-1]["agent"] == "user"
    assert edit("other") == 2 and edit() == 0 and edit() == 2
    (repo / "shared").write_text("approved")
    guard.check(Ensemble(w.dir))
    assert w.board()[-1]["kind"] == "allow-edit"
    w.ok(*args, "other", term=None)
    monkeypatch.setattr(guard.time, "time", lambda: 10**10)
    assert edit("other") == 2


def test_guard_external_permission_and_end(w, repo):
    from ensemble import guard
    from ensemble.store import Ensemble
    w.start()
    w.ok("task", "docs")
    e = Ensemble(w.dir)
    w.ok("allow-edit", "-e", e.id, "shared", term="external")
    commit(repo, "shared", "approved")
    guard.check(e)
    assert w.board()[-1]["kind"] == "allow-edit"
    commit(repo, "shared", "another edit")
    guard.check(e)
    assert w.board()[-1]["kind"] == "guard"
    e.save_meta({**e.meta(), "ended": True})
    w.ok("guard", stdin=json.dumps({"tool_name": "Write", "tool_input": {"file_path": "shared"}}))
    assert w.ens("allow-edit", "-e", e.id, "shared", term=None)[0] == 1


def test_codex_conductor_patch(w, repo):
    w.start()
    w.ok("task", "demo")

    def patch(body):
        data = dict(cwd=str(repo), tool_name="apply_patch",
                    tool_input={"command": f"*** Begin Patch\n{body}\n*** End Patch"})
        return w.ens("guard", stdin=json.dumps(data))[0]

    assert patch("*** Add File: demo\n+test") == 2
    assert patch("*** Delete File: ../outside") == 0
    w.ok("allow-edit", "-e", w.dir.name, "my file", term=None)
    assert patch("*** Delete File: my file\n*** Add File: demo\n+test") == 2
    assert patch("*** Update File: my file\n*** Move to: other\n@@\n-x\n+y") == 2
    assert patch("*** Update File: ../outside\n*** Move to: my file\n@@\n-x\n+y") == 2
    assert patch("*** Update File: my file\n@@\n-x\n+y") == 0
    assert patch("*** Delete File: my file") == 2


def scratch_left(w, repo):
    """临时合入工作区留下的目录和 git 记录。"""
    root = w.tmp / ".herdr/worktrees/work"
    dirs = sorted(p.name for p in root.glob(".ens-land-*")) if root.exists() else []
    listed = [line for line in git(repo, "worktree", "list", "--porcelain").splitlines()
              if line.startswith("worktree ") and ".ens-land-" in line]
    return dirs + listed


def checkpoint(w, name, text):
    w.ok("post", f"@conductor [checkpoint] {text}", term=w.members()[name]["terminal"])


def test_land_from_a_dirty_worktree_uses_a_temporary_one_and_tells_the_member(w, repo):
    log = w.tmp / "checks"
    w.ok("new", "--check", f'pwd >> "{log}"', "test")
    path = add(w)
    first = commit(path, "a", "first")
    checkpoint(w, "author", f"提交 {first}，基于 {git(repo, 'rev-parse', 'HEAD')[:7]}")
    base = commit(repo, "b", "base")
    (path / "wip").write_text("still editing")
    out = w.ok("land", "author")
    landed = git(repo, "rev-parse", "HEAD")
    assert git(repo, "rev-parse", "HEAD^") == base and (repo / "a").exists()
    # 成员工作区没动：没变基，未提交的改动还在
    assert git(path, "rev-parse", "HEAD") == first and (path / "wip").read_text() == "still editing"
    checked = log.read_text().splitlines()
    assert len(checked) == 1 and ".ens-land-" in checked[0]
    assert not scratch_left(w, repo)
    record, notice = w.board()[-2:]
    assert record["text"] == "[land] " + out.strip()
    assert first in out and landed in out and "接着做" in out
    assert record["at"] == first and record["target_sha"] == landed and record["continues"] is True
    assert notice["mentions"] == ["author"] and notice["kind"] == "land_notice"
    assert f"git rebase --onto base {first}" in notice["text"] and f"#{record['seq']}" in notice["text"]
    assert "到 " + first[:12] in w.ok("status")
    (path / "wip").unlink()
    git(path, "rebase", "--onto", "base", first)
    assert first[:12] not in w.ok("status")


def test_land_stops_at_the_checkpoint_commit_when_the_branch_moved_on(w, repo):
    w.start()
    path = add(w)
    first = commit(path, "a", "first")
    checkpoint(w, "author", f"代码 {first[:7]}")
    commit(path, "later", "after the checkpoint")
    w.ok("land", "author")
    assert (repo / "a").exists() and not (repo / "later").exists()
    assert w.board()[-2]["at"] == first
    assert not scratch_left(w, repo)


def test_land_at_names_the_commit_and_rejects_others(w, repo):
    w.start()
    path = add(w)
    first = commit(path, "a", "first")
    commit(path, "c", "second")
    assert "不是" in fails(w, "land", "author", "--at", "deadbeef")
    assert "不是" in fails(w, "land", "author", "--at", git(repo, "rev-parse", "HEAD") + "^")
    w.ok("land", "author", "--at", first[:8])
    assert (repo / "a").exists() and not (repo / "c").exists()


def test_member_moving_during_the_check_does_not_stop_the_landing(w, repo):
    w.start()
    path = add(w)
    commit(path, "a", "first")
    # 检查在成员工作区里跑的那一次，模拟成员在检查期间又提交了一次
    move = f'if [ "$PWD" = "{path}" ]; then git -C "{path}" commit -q --allow-empty -m more; fi'
    out = w.ok("land", "author", "--check", move)
    assert "临时工作区" in out and "两遍" in out
    assert (repo / "a").exists() and git(repo, "log", "-1", "--format=%s") == "first"
    assert git(path, "log", "-1", "--format=%s") == "more"
    assert w.board()[-1]["mentions"] == ["author"]
    assert not scratch_left(w, repo)
    # 用 --at 时成员在检查期间提交，也不影响合入
    second = commit(path, "b", "second")
    w.ok("land", "author", "--at", second, "--check", f'git -C "{path}" commit -q --allow-empty -m again')
    assert (repo / "b").exists() and git(path, "log", "-1", "--format=%s") == "again"
    assert not scratch_left(w, repo)


def test_temporary_landing_conflict_and_failed_check_leave_nothing_behind(w, repo):
    w.start()
    path = add(w)
    member = commit(path, "shared", "member")
    (path / "wip").write_text("x")
    base = commit(repo, "shared", "base")
    err = fails(w, "land", "author")
    assert "变基" in err and "冲突" in err
    assert git(repo, "rev-parse", "HEAD") == base and git(path, "rev-parse", "HEAD") == member
    assert (path / "wip").exists() and not scratch_left(w, repo)
    assert not [p for p in w.board() if p.get("kind") == "land_notice"]

    (path / "wip").unlink()
    git(path, "reset", "-q", "--hard", "base")
    fresh = commit(path, "a", "fresh")
    code, _, err = w.ens("land", "author", "--at", fresh, "--check", "exit 17")
    assert code == 1 and "退出码 17" in err
    assert git(repo, "rev-parse", "HEAD") == base and not scratch_left(w, repo)
    assert w.board()[-1]["merged"] is False and w.board()[-1]["at"] == fresh


def test_check_cannot_change_the_commit_in_the_temporary_worktree(w, repo):
    w.start()
    path = add(w)
    first = commit(path, "a", "author")
    assert "检查期间" in fails(w, "land", "author", "--at", first, "--check", "git commit -q --allow-empty -m unexpected")
    assert not (repo / "a").exists() and not scratch_left(w, repo)


def test_post_merge_check_runs_when_the_base_moved_during_the_check(w, repo):
    """检查期间基准分支前进了：把检查过的提交再变基到新基准上合入，合入后的检查照跑。"""
    log = w.tmp / "checks"
    w.start()
    path = add(w)
    commit(path, "a", "member")
    once = w.tmp / "moved"
    move = (f'pwd >> "{log}"; if [ ! -e "{once}" ]; then touch "{once}"; '
            f'(cd "{repo}" && echo x > c && git add c && git commit -q -m base-moved); fi')
    out = w.ok("land", "author", "--check", move)
    assert git(repo, "log", "-2", "--format=%s").splitlines() == ["member", "base-moved"]
    assert log.read_text().splitlines() == [str(path), str(repo)]
    p = w.board()[-1]
    assert p["base_moved"] is True and p["after_check"] == {"status": "exited", "exit_code": 0}
    assert p["target_sha"] == git(repo, "rev-parse", "HEAD") and out.count("退出码 0") == 2


def test_land_queue_skips_a_conflict_and_a_failed_check_and_lands_the_rest(w, repo):
    w.start()
    paths = {name: add(w, name) for name in ("a", "b", "c", "d")}
    commit(paths["a"], "shared", "a changes shared")
    commit(paths["b"], "shared", "b changes shared too")
    commit(paths["c"], "c", "c")
    commit(paths["d"], "bad", "d")
    code, out, err = w.ens("land", "a", "b", "c", "d", "--check", "test ! -e bad")
    assert code == 1
    assert git(repo, "log", "--format=%s", "-2").splitlines() == ["c", "a changes shared"]
    assert not (repo / "bad").exists()
    assert "2" in out.splitlines()[-5] and "4" in out.splitlines()[-5]
    lines = out.splitlines()[-4:]
    assert lines[0].startswith("  a：已合入") and lines[2].startswith("  c：已合入")
    assert lines[1].startswith("  b：跳过") and "变基" in lines[1]
    assert lines[3].startswith("  d：跳过") and "合入前检查" in lines[3]
    assert "冲突" in err and "退出码 1" in err
    notices = [p for p in w.board() if p.get("kind") == "land_notice"]
    assert [p["mentions"] for p in notices] == [["b"], ["d"]]
    assert all("Rebase onto base" in p["text"] for p in notices)
    assert not scratch_left(w, repo)


def test_land_queue_stops_after_a_failed_check_after_merging(w, repo):
    w.start()
    for name in ("a", "b"):
        commit(add(w, name), name, name)
    code, out, _ = w.ens("land", "a", "b", "--check-twice", "--check", f'test "$PWD" != "{repo}"')
    assert code == 1 and (repo / "a").exists() and not (repo / "b").exists()
    assert "合入后的检查失败" in out and "  b：没有合入" in out
    assert not [p for p in w.board() if p.get("kind") == "land_notice"]


def test_land_queue_checks_names_first(w, repo):
    w.start()
    commit(add(w, "a"), "a", "a")
    assert "--at" in fails(w, "land", "a", "a", "--at", "HEAD")
    assert "两次" in fails(w, "land", "a", "a")
    assert "nobody" in fails(w, "land", "a", "nobody")
    assert not (repo / "a").exists()
    out = w.ok("land", "a")
    assert "已合入" in out and "排队" not in out


def test_a_codex_member_in_the_shared_git_directory_is_warned_about_commit_approvals(w, repo):
    """The Codex sandbox keeps .git of the shared directory read-only, so every commit there asks the user.
    One line says so and names the worktree; the member is still added."""
    w.start()
    out = w.ok("add", "shared", "--agent", "codex", "--workspace", "inherit", "实现 x")
    assert "shared 是 Codex" in out and "每次提交都要用户批准" in out and "--workspace worktree" in out
    assert w.members()["shared"]["workspace"] == str(repo)
    out = w.ok("add", "own", "--agent", "codex", "--workspace", "worktree", "实现 y")
    assert "每次提交" not in out  # a worktree has its .git directories opened to the sandbox
    out = w.ok("add", "other", "--agent", "claude", "--workspace", "inherit", "实现 z")
    assert "每次提交" not in out  # only Codex's sandbox does this


def test_a_codex_member_outside_a_git_repository_gets_no_commit_warning(w):
    w.start()
    out = w.ok("add", "plain", "--agent", "codex", "--workspace", "inherit", "实现 x")
    assert "每次提交" not in out
