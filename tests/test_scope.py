import json

from ensemble import cli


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
    args = ("--request", "Include @unknown", "--done-when", "New\ncriteria", "--left-out", "Art missing")
    assert w.ens("scope", "--request", "partial")[0]
    assert not w.board()
    w.ok("scope", *args)
    post, = w.board()
    assert post["kind"] == "scope" and post["mentions"] == [] and request in post["text"]
    assert "Art missing" in w.ok("status") and request not in w.ok("scope")
    term = w.add("dev")
    prompt = w.calls("run")[0]["argv"][-1]
    assert "Ensemble done when: New criteria" in prompt
    assert "Art missing" not in prompt and "@unknown" not in prompt
    assert w.ens("scope", *args, term=term)[0]
    assert len(w.board()) == 2


def test_old_ensemble_needs_scope_before_add(w):
    w.start()
    path = w.dir / "ensemble.json"
    meta = json.loads(path.read_text())
    del meta["scope"]
    path.write_text(json.dumps(meta))
    assert "ens scope" in w.ens("add", "dev", "--agent", "claude", "Fix it")[2]
    assert not w.calls("run") and not w.tasks() and not w.board()
    w.ok("scope", "--request", "修复", "--done-when", "测试通过", "--left-out", "无")
    assert "不做的部分：无" in w.ok("scope")
    w.add("dev")
