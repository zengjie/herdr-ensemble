"""测试只向假 hc 发送按键，不打开真实终端。"""
import pytest

from ensemble import store

CLAUDE = {"app": "claude-code", "kind": "permission", "msg": "trust this folder", "state": "blocked"}
CODEX = {"startup/trust": {"app": "codex", "kind": "permission", "state": "blocked"}}
DIALOGS = [("claude", CLAUDE, {}, ["down", "enter"]), ("codex", None, CODEX, ["enter"])]


def add(w, agent, status, records, **extra):
    w.hc_edit(lambda s: s.update(initial_status=status, initial_records=records, **extra))
    return w.ok("add", "dev", "--agent", agent, "test", env={"ENSEMBLE_TRUST_WAIT": "1"})


@pytest.mark.parametrize("agent,status,records,keys", DIALOGS)
def test_explicit_user_confirmation_only(w, agent, status, records, keys):
    w.start()
    out = add(w, agent, status, records)
    assert "ens trust dev --user" in out and "--trust-workspace" in out and "看板" in out
    status = w.ok("status")
    assert "未授权" in status
    assert f"dev 停在「是否信任目录」的对话框上，问的是 {w.workdir.resolve()}。请用户运行 ens trust dev --user" in status
    assert "--user" in w.ens("trust", "dev")[2]
    assert not w.calls("keys")
    prompt = w.members()["dev"]["startup_prompt"]
    assert prompt["kind"] == "trust" and prompt["cwd"] == str(w.workdir.resolve()) and prompt["at"]
    t = w.members()["dev"]["terminal"]
    out = w.ok("trust", "dev", "--user", "-e", w.dir.name, term=None)
    assert "dev" in out and str(w.workdir.resolve()) in out
    assert w.calls("keys")[0]["argv"] == ["keys", "--json", t, *keys]
    assert w.ens("trust", "dev", "--user")[0]
    assert len(w.calls("keys")) == 1
    assert w.tasks()["E-1"]["state"] == "claimed"
    assert "startup_prompt" not in w.members()["dev"]
    assert w.board()[-1]["automatic"] is False
    assert "对话框" not in w.ok("status")


@pytest.mark.parametrize("agent,status,records,keys", DIALOGS)
def test_preapproved_directory_is_recorded_in_english(w, agent, status, records, keys):
    w.ok("new", "--lang", "en", "--trust-workspace", "Test")
    assert store.Ensemble(w.dir).meta()["trust_workspace"] is True
    out = add(w, agent, status, records)
    assert "pre-authorized" in w.ok("status")
    assert w.calls("keys")[0]["argv"][3:] == keys
    assert "startup_prompt" not in w.members()["dev"]
    post = w.board()[-1]
    assert post["automatic"] and post["member"] == "dev" and post["cwd"] == str(w.workdir.resolve())
    assert not post["mentions"] and post["kind"] == "trust"
    for text in (out, post["text"]):
        assert "dev" in text and str(w.workdir.resolve()) in text and "--trust-workspace" in text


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


def test_mismatch_never_auto_confirms(w):
    w.ok("new", "--trust-workspace", "test")
    out = add(w, "claude", CLAUDE, {}, foreground={"cwd": str(w.tmp)})
    assert "目录" in out and not w.calls("keys")


def test_unconfirmed_result_is_not_reported_as_approved(w):
    w.start()
    add(w, "claude", CLAUDE, {}, keys_stuck=True)
    code, _, err = w.ens("trust", "dev", "--user")
    assert code and "仍" in err and len(w.calls("keys")) == 1
    assert len(w.board()) == 1 and w.tasks()["E-1"]["state"] == "claimed"


def test_rejection_reopens_task(w):
    w.start()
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
    w.start()
    add(w, "codex", None, CODEX)
    code, _, err = w.ens("trust", "dev", "--user", "--no")
    assert code and "hc attach" in err and not w.calls("keys")
    assert w.members()["dev"]["startup_prompt"]["kind"] == "trust"
    w.ok("dismiss", "dev")
    assert "startup_prompt" not in w.members()["dev"]


@pytest.mark.parametrize("body", ["--task E-2 @conductor [done] 完成", "@conductor [done] --task E-2 完成"])
def test_task_flag_inside_post_is_explained(w, body):
    w.start()
    code, _, err = w.ens("post", body)
    assert code and "引号" in err and not w.board()


def test_english_user_confirmation_and_permissions(w):
    w.ok("new", "Test", "--lang", "en")
    assert "ens trust dev --user" in add(w, "codex", None, CODEX)
    assert f"dev is stopped at the “trust this folder?” dialog for {w.workdir.resolve()}. Ask the user to run ens trust dev --user." in w.ok("status")
    assert "Only the user" in w.ens("trust", "dev")[2]
    assert "decline in the terminal" in w.ens("trust", "dev", "--user", "--no")[2]
    assert not w.calls("keys")
    assert "confirmed trust" in w.ok("trust", "dev", "--user", "-e", w.dir.name, term=None)
    assert "confirmed trust" in w.board()[-1]["text"]


def test_working_member_cannot_be_trusted_from_stale_prompt(w):
    w.start()
    add(w, "claude", CLAUDE, {})
    t = w.members()["dev"]["terminal"]
    w.set_status(t, "working", 1)
    assert "working" in w.ens("trust", "dev", "--user")[2]
    assert not w.calls("keys")
