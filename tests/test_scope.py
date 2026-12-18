import json

from ensemble import cli, ops, store


def test_new_without_scope_is_rejected_before_creation(w, monkeypatch, capsys):
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")
    assert cli.main(["new", "Test"]) == 1
    assert "--request" in capsys.readouterr().err
    assert not w.calls("label")


def test_new_requires_complete_scope(w):
    for args in [("--request", "do it"), ("--done-when", "done", "--left-out", "nothing"),
                 ("--request", "do it", "--done-when", "done", "--left-out", "  ")]:
        assert w.ens("new", "Test", *args)[0]
    assert not w.calls("label")


def test_scope_is_verbatim_and_changes_are_public(w):
    request = "  Keep @all\nincluding resources.\n"
    out = w.ok("new", "Test", "--lang", "en", "--request", "-", "--done-when", "Build passes",
               "--left-out", "nothing", stdin=request)
    for result in (out, w.ok("scope"), w.ok("status")):
        assert request in result and "Done when: Build passes" in result and "Left out: nothing" in result
    args = ("--request", "Include @unknown", "--done-when", "New\ncriteria", "--left-out", "Art missing, Include @unknown", "--left-out-user-said", "request")
    assert w.ens("scope", "--request", "partial")[0]
    assert not w.board()
    w.ok("scope", *args)
    post, = w.board()
    assert post["kind"] == "scope" and post["mentions"] == [] and request in post["text"]
    # the goal keeps the user's first words; the new request is the latest one
    assert "Art missing" in w.ok("status") and "Latest request: Include @unknown" in w.ok("scope")
    assert request in w.ok("scope")
    term = w.add("dev")
    prompt = w.calls("run")[0]["argv"][-1]
    assert "Ensemble done when: New criteria" in prompt
    assert "Art missing" not in prompt
    assert "The user's goal: Keep @all including resources." in prompt
    assert "The user's latest request: Include @unknown" in prompt
    assert w.ens("scope", *args, term=term)[0]
    assert len(w.board()) == 2


def test_old_ensemble_needs_scope_before_add(w, monkeypatch):
    w.start()
    path = w.dir / "ensemble.json"
    meta = json.loads(path.read_text())
    del meta["scope"]
    path.write_text(json.dumps(meta))
    assert "尚未记录范围" in w.ens("scope", "--confirm")[2]
    assert "ens scope" in w.ens("add", "dev", "--agent", "claude", "Fix it")[2]
    assert not w.calls("run") and not w.tasks() and not w.board()
    monkeypatch.setattr(ops, "now", lambda: "2026-12-14 09:02:00")
    w.ok("scope", "--request", "修复", "--done-when", "测试通过", "--left-out", "无")
    for command in ("scope", "status"):
        output = w.ok(command)
        assert "不做的部分：无" in output
        assert "范围更新时间：2026-12-14 09:02:00" in output
    w.add("dev")


def test_scope_and_status_show_when_the_scope_was_last_set(w, monkeypatch):
    monkeypatch.setattr(ops, "now", lambda: "2026-12-14 09:01:00")
    w.ok("new", "Test", "--lang", "en")
    for command in ("scope", "status"):
        assert "Scope last set: 2026-12-14 09:01:00" in w.ok(command)

    ens = store.Ensemble(w.dir)
    meta = ens.meta()
    del meta["scope"]["updated_at"], meta["scope"]["updated_seq"]
    ens.save_meta(meta)
    assert "Scope last set:" not in w.ok("scope")

    monkeypatch.setattr(ops, "now", lambda: "2026-12-14 09:02:00")
    w.ok("scope", "--request", "Fix it", "--done-when", "Tests pass", "--left-out", "nothing")
    for command in ("scope", "status"):
        output = w.ok(command)
        assert "Scope last set: 2026-12-14 09:02:00" in output
        assert "09:01:00" not in output


def test_scope_confirm_preserves_the_three_fields_and_refreshes_timestamp(w, monkeypatch):
    monkeypatch.setattr(ops, "now", lambda: "2026-12-14 09:01:00")
    request = "  Include @all\nwith its context.\n"
    w.ok("new", "Test", "--lang", "en", "--request", "-", "--done-when", "Pass\nall tests",
         "--left-out", "Skip art", stdin=request)
    ens = store.Ensemble(w.dir)
    before = ens.meta()["scope"]
    assert "Use --confirm on its own" in w.ens("scope", "--confirm", "--left-out", "Skip sound")[2]
    term = w.add("dev")
    assert w.ens("scope", "--confirm", term=term)[0]
    assert ens.meta()["scope"] == before

    monkeypatch.setattr(ops, "now", lambda: "2026-12-14 09:02:00")
    output = w.ok("scope", "--confirm")
    assert request in output and "Scope last set: 2026-12-14 09:02:00" in output
    after = ens.meta()["scope"]
    for key in ("request", "done_when", "left_out"):
        assert after[key] == before[key]
    post = w.board()[-1]
    assert post["kind"] == "scope" and post["mentions"] == []
    assert post["seq"] == after["updated_seq"] and post["seq"] > before["updated_seq"]
    assert post["scope"]["updated_at"] == after["updated_at"]


def test_request_leaves_the_goal_and_goal_changes_it(w):
    w.ok("new", "Test", "--lang", "en", "--request", "Build the whole game", "--done-when", "Playable",
         "--left-out", "nothing")
    assert "User request: Build the whole game" in w.ok("status") and "Latest request" not in w.ok("status")
    w.ok("scope", "--request", "please continue", "--done-when", "Level 2", "--left-out", "nothing")
    for text in (w.ok("scope"), w.ok("status"), w.board()[-1]["text"]):
        assert "User goal: Build the whole game\nLatest request: please continue\nDone when: Level 2" in text
    assert meta_scope(w)["goal"] == "Build the whole game"
    w.ok("scope", "--request", "again", "--done-when", "Level 3", "--left-out", "nothing")
    assert "User goal: Build the whole game\nLatest request: again" in w.ok("scope")
    # a request equal to the goal shows one line again
    w.ok("scope", "--request", "Build the whole game", "--done-when", "x", "--left-out", "nothing")
    assert "User request: Build the whole game\nDone when" in w.ok("scope")
    w.ok("scope", "--goal", "Ship the demo", "--request", "go on", "--done-when", "x", "--left-out", "nothing")
    assert "User goal: Ship the demo\nLatest request: go on" in w.ok("scope")
    assert w.ens("scope", "--goal", "alone")[0]
    term = w.add("dev")
    prompt = w.calls("run")[0]["argv"][-1]
    assert "The user's goal: Ship the demo\nThe user's latest request: go on" in prompt


def test_old_scope_request_becomes_the_goal(w):
    w.ok("new", "Test", "--lang", "en", "--request", "Old words", "--done-when", "Done", "--left-out", "nothing")
    ens = store.Ensemble(w.dir)
    meta = ens.meta()
    del meta["scope"]["goal"]
    ens.save_meta(meta)
    assert "User request: Old words" in w.ok("scope")
    w.ok("scope", "--request", "More", "--done-when", "Done", "--left-out", "nothing")
    assert "User goal: Old words\nLatest request: More" in w.ok("scope")


def test_scope_title_renames_the_ensemble(w):
    w.ok("new", "Phase zero", "--lang", "en", "--request", "Goal", "--done-when", "Done", "--left-out", "nothing")
    assert "Phase one" in w.ok("scope", "--title", "Phase one")
    assert "Phase one" in w.ok("status").splitlines()[0] and not w.board()
    assert w.ens("scope", "--title", "Nope", term="t9")[0]
    assert w.ens("scope", "--title", "x", "--confirm")[0]


def test_left_out_question_shows_goal_then_latest_request(w):
    w.ok("new", "Test", "--lang", "en", "--request", "Make a snake game", "--done-when", "Done", "--left-out", "nothing")
    w.ok("scope", "--request", "go", "--done-when", "Done", "--left-out", "Skip sound")
    question, = [p for p in w.board() if p.get("kind") == "question"]
    assert "Make a snake game (latest request: go)" in question["text"]


def meta_scope(w):
    return store.Ensemble(w.dir).meta()["scope"]
