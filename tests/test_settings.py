import json


def ensemble_settings(w):
    return json.loads((w.dir / "settings.json").read_text())


def defaults(w):
    return json.loads((w.root / "settings.json").read_text())


def test_new_ensemble_copies_the_defaults(w):
    w.root.mkdir(exist_ok=True)
    w.ok("settings", "set", "team.build.agent", "codex", "--default", "--user", term=None)
    w.start()
    assert ensemble_settings(w)["team"] == {"build": {"agent": "codex"}}
    # Later changes to the defaults leave the running ensemble alone.
    w.ok("settings", "set", "team.build.agent", "pi", "--default", "--user")
    assert ensemble_settings(w)["team"]["build"]["agent"] == "codex"
    assert defaults(w)["team"]["build"]["agent"] == "pi"


def test_add_without_agent_uses_the_role_setting(w):
    w.start()
    w.ok("settings", "set", "team.build.agent", "codex")
    w.ok("settings", "set", "team.build.model", "gpt-x")
    w.ok("settings", "set", "team.build.effort", "high")
    w.ok("add", "dev", "--role", "build", "do x")
    m = w.members()["dev"]
    assert (m["agent"], m["model"], m["effort"]) == ("codex", "gpt-x", "high")
    assert "differs_from_setting" not in m
    assert "codex" in w.calls("run")[-1]["argv"][-3] and "gpt-x" in w.calls("run")[-1]["argv"][-3]


def test_role_without_setting_uses_the_conductors_program_and_role_table(w):
    w.start()
    w.ok("add", "dev", "--role", "review", "do x")
    m = w.members()["dev"]
    # t1 runs Claude Code, so the member is claude with the built-in review row.
    assert (m["agent"], m["model"], m["effort"]) == ("claude", "opus", "medium")


def test_override_for_one_member_is_marked(w):
    w.start()
    w.ok("settings", "set", "team.build.agent", "codex")
    w.ok("add", "a", "--role", "build", "--agent", "claude", "do x")
    w.ok("settings", "set", "team.look.agent", "claude")
    w.ok("settings", "set", "team.look.model", "sonnet")
    w.ok("add", "b", "--role", "look", "--model", "opus", "do y")
    w.ok("add", "c", "--role", "look", "--model", "sonnet", "do z")
    members = w.members()
    assert members["a"]["differs_from_setting"] == ["agent"]
    assert members["a"]["agent"] == "claude"
    assert members["b"]["differs_from_setting"] == ["model"]
    assert "differs_from_setting" not in members["c"]


def test_agent_change_drops_the_old_programs_model(w):
    w.start()
    w.ok("settings", "set", "team.hard.agent", "claude")
    w.ok("settings", "set", "team.hard.model", "opus")
    w.ok("settings", "set", "team.hard.agent", "codex")
    assert ensemble_settings(w)["team"]["hard"] == {"agent": "codex"}


def test_no_role_and_no_agent(w):
    w.start()
    w.ok("add", "dev", "do x")
    assert w.members()["dev"]["agent"] == "claude"
    members = json.loads((w.dir / "members.json").read_text())
    members["members"]["conductor"]["conductor_program"] = None
    (w.dir / "members.json").write_text(json.dumps(members))
    code, _, err = w.ens("add", "dev2", "do x")
    assert code != 0 and "--agent" in err and "--role" in err


def test_unknown_conductor_program_needs_an_agent(w):
    w.start()
    members = json.loads((w.dir / "members.json").read_text())
    members["members"]["conductor"]["conductor_program"] = None
    (w.dir / "members.json").write_text(json.dumps(members))
    code, _, err = w.ens("add", "dev", "--role", "chore", "do x")
    assert code != 0 and "team.chore.agent" in err


def test_reset_goes_back_to_the_defaults(w):
    w.root.mkdir(exist_ok=True)
    w.ok("settings", "set", "team.build.agent", "codex", "--default", "--user", term=None)
    w.ok("settings", "set", "team.build.model", "gpt-x", "--default", "--user", term=None)
    w.start()
    w.ok("settings", "set", "team.build.model", "gpt-y")
    out = w.ok("settings", "reset", "team.build.model")
    assert ensemble_settings(w)["team"]["build"] == {"agent": "codex", "model": "gpt-x"}
    assert "gpt" not in out
    w.ok("settings", "set", "team.build.agent", "pi")
    w.ok("settings", "reset", "team.build")
    assert ensemble_settings(w)["team"]["build"] == {"agent": "codex", "model": "gpt-x"}
    out = w.ok("settings", "reset", "team.build")
    assert "没有改动" in out


def test_save_as_default(w):
    w.start()
    w.ok("settings", "set", "team.review.agent", "codex")
    w.ok("settings", "save-default")
    assert defaults(w)["team"] == {"review": {"agent": "codex"}}


def test_old_ensemble_without_file_reads_the_defaults(w):
    w.start()
    (w.dir / "settings.json").unlink()
    w.root.joinpath("settings.json").write_text(json.dumps({"version": 1, "team": {"chore": {"agent": "pi"}}}))
    w.ok("add", "dev", "--role", "chore", "do x")
    assert w.members()["dev"]["agent"] == "pi"
    # The first change gives the ensemble its own file, starting from the defaults.
    w.ok("settings", "set", "team.look.agent", "grok")
    assert ensemble_settings(w)["team"] == {"chore": {"agent": "pi"}, "look": {"agent": "grok"}}


def test_show_lists_every_role_with_its_source(w):
    w.start()
    w.ok("settings", "set", "team.build.agent", "codex")
    out = w.ok("settings")
    lines = {line.split()[0]: line for line in out.splitlines() if line.split()[:1]}
    assert "codex" in lines["build"] and "这一场" in lines["build"]
    assert "未设置" in lines["conductor"]
    for role in ("hard", "chore", "review", "look"):
        assert role in lines


def test_members_cannot_change_settings_and_user_change_tells_the_conductor(w):
    w.start()
    w.add("dev")
    term = w.members()["dev"]["terminal"]
    code, _, err = w.ens("settings", "set", "team.build.agent", "codex", term=term)
    assert code != 0
    w.ok("settings", "set", "team.build.agent", "codex", "--user", "-e", w.dir.name, term=None)
    posts = [json.loads(line) for line in (w.dir / "board.jsonl").read_text().splitlines()]
    note = posts[-1]
    assert note["kind"] == "settings" and note["mentions"] == ["conductor"]
    assert "team.build.agent = codex" in note["text"]
    # The conductor's own change needs no notice.
    count = len(posts)
    w.ok("settings", "set", "team.build.agent", "pi")
    assert len((w.dir / "board.jsonl").read_text().splitlines()) == count


def test_bad_key_and_bad_file(w):
    w.start()
    code, _, err = w.ens("settings", "set", "team.drummer.agent", "x")
    assert code != 0 and "team.drummer.agent" in err
    (w.dir / "settings.json").write_text('{"version": 1, "team": {"build": {"colour": "red"}}}')
    code, _, err = w.ens("settings")
    assert code != 0 and "build" in err


# Options --------------------------------------------------------------------------------------


def test_option_precedence_env_ensemble_default_builtin(w, monkeypatch):
    from ensemble import settings, store

    monkeypatch.delenv("ENSEMBLE_STALL_AFTER", raising=False)
    w.start()
    e = store.Ensemble(w.dir)
    assert settings.option_source(e, "stall_after") == (180.0, "builtin")
    w.ok("settings", "set", "option.stall_after", "240", "--default", "--user")
    assert settings.option_source(e, "stall_after") == (240.0, "default")
    w.ok("settings", "set", "option.stall_after", "300")
    assert settings.option_source(e, "stall_after") == (300.0, "ensemble")
    monkeypatch.setenv("ENSEMBLE_STALL_AFTER", "30")
    assert settings.option_source(e, "stall_after") == (30.0, "env")
    out = w.ok("settings", "set", "option.stall_after", "400")
    assert "ENSEMBLE_STALL_AFTER" in out
    monkeypatch.delenv("ENSEMBLE_STALL_AFTER")
    w.ok("settings", "reset", "option.stall_after")
    assert settings.option_source(e, "stall_after") == (240.0, "default")


def test_bad_option_values_are_refused(w):
    w.start()
    for key, value in (("option.member_limit", "0"), ("option.shift_line", "120"), ("option.lang", "fr"),
                       ("option.fast_accept_statement", "maybe"), ("option.nonsense", "1")):
        code, _, err = w.ens("settings", "set", key, value)
        assert code != 0 and key.split(".")[1] in err, (key, err)


def test_ensemble_json_settings_and_new_ensembles_use_the_defaults(w, monkeypatch):
    w.root.mkdir(exist_ok=True)
    w.ok("settings", "set", "option.trust_workspace", "false", "--default", "--user", term=None)
    w.ok("settings", "set", "option.check", "make test", "--default", "--user", term=None)
    w.start()
    meta = json.loads((w.dir / "ensemble.json").read_text())
    assert meta["trust_workspace"] is False and meta["check"] == "make test"
    assert "trust_workspace" not in ensemble_settings(w).get("options", {})
    w.ok("settings", "set", "option.check", "uv run pytest -q")
    assert json.loads((w.dir / "ensemble.json").read_text())["check"] == "uv run pytest -q"
    w.ok("settings", "reset", "option.check")
    assert json.loads((w.dir / "ensemble.json").read_text())["check"] == "make test"


def test_default_language_for_new_ensembles(w, monkeypatch):
    w.root.mkdir(exist_ok=True)
    w.ok("settings", "set", "option.lang", "en", "--default", "--user", term=None)
    monkeypatch.delenv("ENSEMBLE_LANG")
    out = w.ok("new", "Lang")
    assert json.loads((w.dir / "ensemble.json").read_text())["lang"] == "en"
    assert "Created" in out or "created" in out.lower()


def test_member_limit_and_fast_accept_statement(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_FAST_ACCEPT_SECONDS")
    w.start()
    w.ok("settings", "set", "option.member_limit", "1")
    w.add("one")
    code, _, err = w.ens("add", "two", "--agent", "claude", "x")
    assert code != 0 and "1" in err
    w.ok("post", "--task", "E-1", "@conductor [done] finished", term=w.members()["one"]["terminal"])
    code, _, err = w.ens("accept", "E-1")
    assert code != 0 and "--opened" in err
    w.ok("settings", "set", "option.fast_accept_statement", "false")
    w.ok("accept", "E-1")


def test_json_and_scribe_note_only_for_conductor_facing_options(w):
    w.start()
    data = json.loads(w.ok("settings", "--json"))
    assert data["layer"] == "ensemble" and data["options"]["member_limit"] == {
        "value": 5, "from": "builtin", "env": None, "builtin": 5, "default": 5}
    assert data["options"]["trust_workspace"]["from"] == "ensemble"
    assert "member_limit" in data["conductor_facing"] and "stall_after" not in data["conductor_facing"]
    before = len((w.dir / "board.jsonl").read_text().splitlines())
    w.ok("settings", "set", "option.stall_after", "200", "--user", "-e", w.dir.name, term=None)
    assert len((w.dir / "board.jsonl").read_text().splitlines()) == before
    w.ok("settings", "set", "option.member_limit", "3", "--user", "-e", w.dir.name, term=None)
    note = json.loads((w.dir / "board.jsonl").read_text().splitlines()[-1])
    assert note["kind"] == "settings" and "option.member_limit = 3" in note["text"]


def test_delivery_reads_options_without_restarting(w, monkeypatch):
    from ensemble import delivery, store
    from ensemble.hc import Hc

    monkeypatch.delenv("ENSEMBLE_STALL_AFTER", raising=False)
    w.start()
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    assert d._stall_after == 180.0
    w.ok("settings", "set", "option.stall_after", "90")
    assert d._stall_after == 90.0
