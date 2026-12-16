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
    args = ("--request", "Include @unknown", "--done-when", "New\ncriteria", "--left-out", "Art missing", "--left-out-user-said")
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
