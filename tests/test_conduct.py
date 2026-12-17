"""ens conduct: the start screen's command, run in the terminal the board opens beside itself."""
import json

from ensemble import settings, store
from test_space import label


def conduct(w, *argv, term="t1"):
    return w.ens("conduct", *argv, term=term, env={"ENSEMBLE_CONDUCT_DRY_RUN": "1"})


def test_conduct_starts_the_ensemble_in_this_terminals_space(w):
    label(w, "t1", "spcA")
    code, out, err = conduct(w, "--agent", "codex", "--model", "gpt-5.5", "让冰面滑行更好控制\n第二行细节")
    assert code == 0, err
    e = store.Ensemble(w.dir)
    meta = e.meta()
    assert meta["space"] == "spcA"
    assert meta["title"] == "让冰面滑行更好控制"
    assert meta["scope"]["goal"] == meta["scope"]["request"] == "让冰面滑行更好控制\n第二行细节"
    assert meta["scope"]["done_when"] == "待指挥和用户商定"
    conductor = w.members()["conductor"]
    assert conductor["terminal"] == "t1" and conductor["conductor_program"] == "codex" and conductor["model"] == "gpt-5.5"
    argv = json.loads(out.strip().splitlines()[-1])
    assert argv[:2] == ["sh", "-c"] and argv[2].startswith("codex --no-daemon") and "--model gpt-5.5" in argv[2]
    assert argv[3] == "sh" and f"conductor of ensemble {e.id}" in argv[4] and "第二行细节" in argv[4]
    labels = [c["argv"] for c in w.calls("label")]
    assert ["label", "--json", "t1", f"ensemble.conductor={e.id}"] in labels


def test_conduct_remembers_the_choice_for_the_next_start(w):
    assert settings.last_start() == {"agent": "claude", "team": "default"}
    w.ok("settings", "set", "team.conductor.agent", "pi", "--default", "--user")
    assert settings.last_start()["agent"] == "pi"
    code, _out, err = conduct(w, "--agent", "codex", "--effort", "high", "--team", "conductor", "做一件事")
    assert code == 0, err
    assert settings.last_start() == {"agent": "codex", "effort": "high", "team": "conductor"}
    own = json.loads((w.dir / "settings.json").read_text())
    assert own["team"]["build"] == {"agent": "codex", "effort": "high"}
    assert "conductor" not in own["team"] or own["team"]["conductor"] != {"agent": "codex", "effort": "high"}
    shown = json.loads(w.ok("settings", "--json", "--default"))
    assert shown["start"]["agent"] == "codex"


def test_conduct_without_agent_uses_the_last_start(w):
    settings.remember_start({"agent": "codex", "model": "gpt-5.5", "team": "default"})
    code, out, err = conduct(w, "做一件事")
    assert code == 0, err
    assert "--model gpt-5.5" in json.loads(out.strip().splitlines()[-1])[2]


def test_conduct_refuses_before_creating_anything(w):
    code, _out, err = conduct(w, "   ")
    assert code != 0 and "目标" in err
    code, _out, err = conduct(w, "做一件事", term=None)
    assert code != 0 and "HC_TERMINAL_ID" in err
    code, _out, err = conduct(w, "--agent", "agy", "--model", "x-low", "--effort", "high", "做一件事")
    assert code != 0
    assert not w.root.exists() or not any((d / "ensemble.json").exists() for d in w.root.iterdir())


def test_conduct_runs_in_the_given_folder(w, tmp_path):
    folder = tmp_path / "space-folder"
    folder.mkdir()
    code, _out, err = conduct(w, "--cwd", str(folder), "做一件事")
    assert code == 0, err
    assert store.Ensemble(w.dir).meta()["cwd"] == str(folder.resolve())


def test_board_start_screen_and_palette_entry():
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    subprocess.run(["node", Path(__file__).with_name("mod_start.cjs")], check=True, timeout=10)


def test_conduct_takes_the_goals_language_and_asks_no_left_out_question(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_LANG", raising=False)
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    code, _out, err = conduct(w, "让冰面滑行更好控制")
    assert code == 0, err
    meta = store.Ensemble(w.dir).meta()
    assert meta["lang"] == "zh"
    assert meta["scope"]["done_when"] == "待指挥和用户商定"
    assert meta["scope"]["left_out"] == "nothing" and "left_out_q" not in meta["scope"]
    assert not [p for p in w.board() if p.get("kind") == "question"]


def test_conduct_language_setting_wins_over_the_goal(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_LANG", raising=False)
    w.ok("settings", "set", "option.lang", "en", "--default", "--user")
    code, _out, err = conduct(w, "让冰面滑行更好控制")
    assert code == 0, err
    assert store.Ensemble(w.dir).meta()["lang"] == "en"
