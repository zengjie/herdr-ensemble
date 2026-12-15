"""测试只向假 hc 发送按键，不打开真实终端。"""
import pytest

from ensemble import store

CLAUDE = {"app": "claude-code", "kind": "permission", "msg": "trust this folder", "state": "blocked"}
CODEX = {"startup/trust": {"app": "codex", "kind": "permission", "state": "blocked"}}
DIALOGS = [("claude", CLAUDE, {}, ["down", "enter"]), ("codex", None, CODEX, ["enter"])]


def add(w, agent, status, records, *, name="dev", **extra):
    w.hc_edit(lambda s: s.update(initial_status=status, initial_records=records, **extra))
    return w.ok("add", name, "--agent", agent, "test", env={"ENSEMBLE_TRUST_WAIT": "1"})


@pytest.mark.parametrize("agent,status,records,keys", DIALOGS)
def test_explicit_user_confirmation_only(w, agent, status, records, keys):
    w.ok("new", "--ask-trust", "Test")
    out = add(w, agent, status, records)
    command = f"ens trust dev --user -e {w.dir.name}"
    assert command in out.splitlines()[-1] and "看板" in out
    status = w.ok("status")
    assert "由用户逐次确认" in status
    assert f"dev ({w.workdir.resolve()})" in status.splitlines()[-1]
    assert command in status.splitlines()[-1]
    assert command in w.ens("trust", "dev")[2]
    assert not w.calls("keys")
    prompt = w.members()["dev"]["startup_prompt"]
    assert prompt["kind"] == "trust" and prompt["cwd"] == str(w.workdir.resolve()) and prompt["at"]
    t = w.members()["dev"]["terminal"]
    out = w.ok("trust", "dev", "--user", "-e", w.dir.name, term=None)
    assert "dev" in out and str(w.workdir.resolve()) in out
    assert [c["argv"] for c in w.calls("keys")] == [["keys", "--json", t, key] for key in keys]
    assert w.ens("trust", "dev", "--user")[0]
    assert len(w.calls("keys")) == len(keys)
    assert w.tasks()["E-1"]["state"] == "claimed"
    assert "startup_prompt" not in w.members()["dev"]
    assert w.board()[-1]["automatic"] is False
    assert "对话框" not in w.ok("status")


@pytest.mark.parametrize("agent,status,records,keys", DIALOGS)
@pytest.mark.parametrize("flags", [(), ("--trust-workspace",)])
def test_automatic_workspace_trust_is_recorded_in_english(w, agent, status, records, keys, flags):
    w.ok("new", "--lang", "en", *flags, "Test")
    assert store.Ensemble(w.dir).meta()["trust_workspace"] is True
    out = add(w, agent, status, records)
    assert "automatic for the ensemble folder" in w.ok("status")
    assert [c["argv"][3] for c in w.calls("keys")] == keys
    assert "startup_prompt" not in w.members()["dev"]
    post = w.board()[-1]
    assert post["automatic"] and post["member"] == "dev" and post["cwd"] == str(w.workdir.resolve())
    assert not post["mentions"] and post["kind"] == "trust"
    for text in (out, post["text"]):
        assert "dev" in text and str(w.workdir.resolve()) in text and "automatically trusted" in text


@pytest.mark.parametrize("agent,status,records", [
    ("codex", None, {"startup/update": {"state": "blocked"}}),
    ("claude", dict(CLAUDE, msg="allow command"), {}),
    ("claude", dict(CLAUDE, kind="other"), {}),
    ("claude", dict(CLAUDE, state="working"), {}),
    ("claude", None, CODEX),
    ("codex", CLAUDE, {}),
    ("codex", {"state": "working"}, CODEX),
    ("echo -i", CLAUDE, {}),
])
def test_never_answers_other_prompts(w, agent, status, records):
    w.ok("new", "--trust-workspace", "test")
    out = add(w, agent, status, records)
    code, _, err = w.ens("trust", "dev", "--user")
    assert code and err and not w.calls("keys")
    if "startup/update" in records:
        assert "startup/update" in out and "hc attach" in out and "ens trust" not in out
        assert "startup/update" in err
    if agent == "echo -i":
        assert "hc attach" in err


@pytest.mark.parametrize("bulk", [False, True])
def test_other_folder_waits_for_user(w, bulk):
    w.start()
    outside = str(w.tmp.resolve())
    out = add(w, "claude", CLAUDE, {}, foreground={"cwd": outside})
    assert f"dev ({outside})" in out and not w.calls("keys")
    assert w.members()["dev"]["startup_prompt"]["cwd"] == outside
    name = () if bulk else ("dev",)
    w.ok("trust", *name, "--user", "-e", w.dir.name, term=None)
    assert [c["argv"][3] for c in w.calls("keys")] == ["down", "enter"]
    assert w.board()[-1]["cwd"] == outside and not w.board()[-1]["automatic"]


def test_unconfirmed_result_is_not_reported_as_approved(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "claude", CLAUDE, {}, keys_stuck=True)
    code, _, err = w.ens("trust", "dev", "--user")
    assert code and "仍" in err and len(w.calls("keys")) == 2
    assert len(w.board()) == 1 and w.tasks()["E-1"]["state"] == "claimed"


def test_rejection_reopens_task(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "claude", CLAUDE, {})
    out = w.ok("trust", "dev", "--no", "--user", "-e", w.dir.name, term=None)
    assert w.calls("keys")[0]["argv"][3:] == ["enter"]
    assert "open" in out and "dev" not in w.members()
    assert w.tasks()["E-1"]["owner"] is None and w.tasks()["E-1"]["state"] == "open"
    assert not w.board()[-1]["mentions"] and "open" in w.board()[-1]["text"]
    assert not w.calls("kill")


@pytest.mark.parametrize("screen", [
    "  1. Trust and continue\n› 2. Back to Agent Command Center",
    "› 1. Open restricted\n  2. Trust and continue",
    "1. Trust and continue",
    "",
])
def test_codex_requires_visibly_selected_trust(w, screen):
    w.ok("new", "Test", "--trust-workspace")
    out = add(w, "codex", None, CODEX, screen=screen)
    assert "hc attach" in out and not w.calls("keys")
    assert w.members()["dev"]["startup_prompt"]["kind"] == "trust"
    assert w.ens("trust", "dev", "--user")[0] and not w.calls("keys")


def test_codex_no_requires_manual_choice_and_dismiss_clears_prompt(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "codex", None, CODEX)
    code, _, err = w.ens("trust", "dev", "--user", "--no")
    assert code and "hc attach" in err and not w.calls("keys")
    assert w.members()["dev"]["startup_prompt"]["kind"] == "trust"
    w.ok("dismiss", "dev")
    assert "startup_prompt" not in w.members()["dev"]


@pytest.mark.parametrize("body", ["--task E-2 @conductor [done] 完成", "@conductor [done] --task E-2 完成"])
def test_task_flag_inside_post_is_explained(w, body):
    w.ok("new", "--ask-trust", "Test")
    code, _, err = w.ens("post", body)
    assert code and "引号" in err and not w.board()


def test_english_user_confirmation_and_permissions(w):
    w.ok("new", "Test", "--lang", "en", "--ask-trust")
    command = f"ens trust dev --user -e {w.dir.name}"
    assert command in add(w, "codex", None, CODEX).splitlines()[-1]
    status_hint = w.ok("status").splitlines()[-1]
    assert "trust this folder?" in status_hint and f"dev ({w.workdir.resolve()})" in status_hint
    assert command in status_hint
    assert command in w.ens("trust", "dev")[2]
    assert "decline in the terminal" in w.ens("trust", "dev", "--user", "--no")[2]
    assert not w.calls("keys")
    assert "confirmed trust" in w.ok("trust", "dev", "--user", "-e", w.dir.name, term=None)
    assert "confirmed trust" in w.board()[-1]["text"]


def test_working_member_cannot_be_trusted_from_stale_prompt(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "claude", CLAUDE, {})
    t = w.members()["dev"]["terminal"]
    w.set_status(t, "working", 1)
    assert "working" in w.ens("trust", "dev", "--user")[2]
    assert not w.calls("keys")


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_bulk_trust_from_another_terminal(w, lang):
    w.ok("new", "Test", "--lang", lang, "--ask-trust")
    add(w, "codex", None, CODEX, name="stale")
    stale = w.members()["stale"]["terminal"]
    w.set_status(stale, "working", turn=1)
    w.add("late", agent="codex")  # Trust was not detected when add returned.
    late = w.members()["late"]["terminal"]
    assert "startup_prompt" not in w.members()["late"]
    w.hc_edit(lambda s: s["terminals"][late].update(status=None, records=CODEX))
    out = add(w, "claude", CLAUDE, {})
    w.add("working", agent="claude")
    w.set_status(w.members()["working"]["terminal"], "working", turn=1)
    w.add("updating", agent="codex")
    updating = w.members()["updating"]["terminal"]
    w.hc_edit(lambda s: s["terminals"][updating].update(
        status=None, records={"startup/update": {"state": "blocked"}}))

    command = f"ens trust --user -e {w.dir.name}"
    for output in (out, w.ok("status", "-e", w.dir.name, term=None)):
        hint = output.splitlines()[-1]
        assert output.count("ens trust ") == 1
        assert command in hint
        assert f"late ({w.workdir.resolve()})" in hint and f"dev ({w.workdir.resolve()})" in hint
        assert all(name not in hint for name in ("stale", "working", "updating"))

    assert command in w.ens("trust", "-e", w.dir.name, term=None)[2]
    assert w.ens("trust", "--no", "--user", "-e", w.dir.name, term=None)[0]
    assert not w.calls("keys")
    dev = w.members()["dev"]["terminal"]
    w.ok(*command.split()[1:], term=None)
    assert [call["argv"][2:] for call in w.calls("keys")] == [[late, "enter"], [dev, "down"], [dev, "enter"]]
    assert [(p["member"], p["automatic"]) for p in w.board() if p["kind"] == "trust"] == [
        ("late", False), ("dev", False)
    ]
    assert "ens trust " not in w.ok("status")
    w.ok(*command.split()[1:], term=None)
    assert len(w.calls("keys")) == 3


def test_bulk_trust_continues_after_rejected_codex_selection(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "codex", None, CODEX, name="codex", screen="› 2. Back")
    add(w, "claude", CLAUDE, {})
    code, out, err = w.ens("trust", "--user", "-e", w.dir.name, term=None)
    assert code and "dev" in out and "hc attach" in err
    assert [call["argv"][2:] for call in w.calls("keys")] == [
        [w.members()["dev"]["terminal"], key] for key in ["down", "enter"]
    ]
    assert w.members()["codex"]["startup_prompt"]["kind"] == "trust"


def card(w):
    import json

    m = w.members()["dev"]
    sp = m["startup_prompt"]
    return json.dumps([m["terminal"], m["agent"], m["workspace"], sp["cwd"], sp["at"]])


def test_card_identity_and_wrapped_selection(w):
    import json

    w.ok("new", "--ask-trust", "Test")
    add(w, "codex", None, CODEX, screen="› 1. Tr\nust and\n continue")
    args = ("trust", "dev", "--user", "--card")
    original = card(w)
    for i, value in enumerate(["t999", "claude", "/work2", "/work2", 1]):
        changed = json.loads(original)
        changed[i] = value
        assert w.ens(*args, json.dumps(changed))[0]
    assert not w.calls("keys")
    w.ok(*args, original)
    assert w.ens(*args, original)[0]
    assert len(w.calls("keys")) == 1


def test_focus_must_move_before_enter(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "claude", CLAUDE, {}, screen="❯ No, exit")
    for _ in range(2):
        assert w.ens("trust", "dev", "--user", "--card", card(w))[0]
    assert [c["argv"][3:] for c in w.calls("keys")] == [["down"]]
    assert not w.calls("kill")


def test_lost_ack_prevents_second_view_replaying_keys(w, monkeypatch):
    from ensemble.hc import Hc, HcError

    w.ok("new", "--ask-trust", "Test")
    add(w, "codex", None, CODEX, keys_stuck=True)
    send = Hc.keys

    def timeout(self, term, keys):
        send(self, term, keys)
        raise HcError("timeout", "timeout", 1)

    monkeypatch.setattr(Hc, "keys", timeout)
    for _ in range(2):
        assert w.ens("trust", "dev", "--user", "--card", card(w))[0]
    assert w.ens("trust", "dev", "--user")[0]
    assert len(w.calls("keys")) == 1 and not w.calls("kill")


def test_pi_wrapped_parent_is_not_project_trust():
    from ensemble import agents

    assert not agents.trust_selected("→ Trust\n parent folder (/tmp)", "→ Trust")
    assert agents.trust_selected("→ Tr\nust\n Trust parent\n folder (/tmp)", "→ Trust")


def test_changed_live_generation_and_path_reject_board_card(w):
    w.ok("new", "--ask-trust", "Test")
    add(w, "codex", None, CODEX)
    term = w.members()["dev"]["terminal"]
    original = card(w)
    w.hc_edit(lambda s: s["terminals"][term]["records"]["startup/trust"].update(updated_at=1234))
    assert w.ens("trust", "dev", "--user", "--card", original)[0]
    w.hc_edit(lambda s: s["terminals"][term].update(records=CODEX, cwd=str(w.workdir)+"2"))
    assert w.ens("trust", "dev", "--user", "--card", original)[0]
    assert not w.calls("keys")
