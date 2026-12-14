import json

import pytest

def configure(w, entries):
    w.root.mkdir(exist_ok=True)
    (w.root / "roles.json").write_text(json.dumps(entries))


def test_add_role_and_explicit_options(w):
    w.start()
    w.add("build", role="build")
    w.add("reviewer", role="review", model="custom", effort="low")
    w.add("no-role")
    members = w.members()
    assert (members["build"]["model"], members["build"]["effort"]) == ("sonnet", "medium")
    assert (members["reviewer"]["model"], members["reviewer"]["effort"]) == ("custom", "low")
    assert members["no-role"]["model"] is members["no-role"]["effort"] is None
    assert "--model sonnet --effort medium" in w.calls("run")[0]["argv"][-3]


def test_roles_file_partial_and_new_program(w):
    w.start()
    configure(w, {"claude": {"build": {"model": "local"}}, "grok": {"look": {"effort": "low"}}})
    w.add("builder", role="build")
    w.add("viewer", agent="grok", role="look")
    members = w.members()
    assert (members["builder"]["model"], members["builder"]["effort"]) == ("local", "medium")
    assert (members["viewer"]["model"], members["viewer"]["effort"]) == (None, "low")
    out = w.ok("roles", term=None)
    lines = {tuple(line.split()[:2]): line for line in out.splitlines()[1:]}
    assert "local (roles.json)" in lines["claude", "build"]
    assert "medium (内置)" in lines["claude", "build"]
    assert "opus (内置)" in lines["claude", "review"]
    assert "程序默认" in lines["grok", "look"]
    assert "low (roles.json)" in lines["grok", "look"]


def test_missing_role_uses_program_defaults(w):
    w.start()
    code, _, error = w.ens("add", "dev", "--agent", "pi", "--role", "look", "test")
    assert code == 0
    assert all(word in error for word in ("pi", "look", "程序默认", "roles.json"))
    assert w.members()["dev"]["model"] is w.members()["dev"]["effort"] is None


def test_rotate_and_model_apply_role(w):
    w.start()
    w.add("dev", role="build")
    w.ok("model", "dev", "--role", "review", "--effort", "low")
    m = w.members()["dev"]
    assert (m["model"], m["effort"]) == ("opus", "low")
    w.ok("rotate", "dev", "--agent", "grok", "--role", "chore", "--no-note")
    m = w.members()["dev"]
    assert m["agent"] == "grok"
    assert m["model"] is m["effort"] is None


def test_rotate_uses_new_program_table(w):
    w.start()
    w.add("dev", agent="grok")
    w.ok("rotate", "dev", "--agent", "claude", "--role", "review", "--model", "explicit", "--no-note")
    m = w.members()["dev"]
    assert (m["agent"], m["model"], m["effort"]) == ("claude", "explicit", "medium")


def test_roles_file_loaded_only_when_requested(w):
    w.start()
    configure(w, {"codex": {"build": {"model": 5}}})
    code, _, error = w.ens("roles", term=None)
    assert code == 1 and "codex/build" in error and "roles.json" in error
    w.add("dev")


def test_custom_command_with_role_options(w):
    w.start()
    configure(w, {"echo -n": {"build": {"model": "test"}}})
    w.add("dev", agent="echo -n", role="build")
    assert "echo -n --model test" in w.calls("run")[-1]["argv"][-3]


@pytest.mark.parametrize("from_role", [True, False])
def test_codex_rejected_model(w, from_role):
    w.start()
    configure(w, {"codex": {"build": {"model": "bad"}}})
    w.hc_edit(lambda status: status.update(
        initial_status={"app": "codex", "state": "error"},
        screen="■ The 'bad' model is not supported when using Codex with a ChatGPT account.",
    ))
    args = [] if from_role else ["--model", "bad"]
    code, out, error = w.ens("add", "dev", "--agent", "codex", "--role", "build", *args, "test",
                             env={"ENSEMBLE_TRUST_WAIT": "1"})
    if from_role:
        assert code == 1
        assert all(word in error for word in ("dev", "build", "bad", "roles.json", "--model"))
        assert "启动失败" in w.ok("status")
    else:
        assert code == 0 and not error
