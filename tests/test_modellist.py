"""各程序自己报的模型列表（modellist.py）：解析三种输出、缓存、读失败不坏面板，以及设置里不写 ens add 会拒绝的组合。"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ensemble import agents, cli, modellist, settings, store
from ensemble.store import EnsembleError

AGY = "Fetching available models...\ngemini-4-neon-high\tGemini 4 Neon (High)\ngemini-pro-orchestrator\tOrchestrator (Carbon)\nclaude-opus-5-5-low\tClaude Opus 5.5 (Low)\n"
GROK = "You are not authenticated.\n\nDefault model: grok-4.6\n\nAvailable models:\n  - grok-4.7\n  * grok-4.6 (default)\n  - grok-4.5\n"
PI = ("provider      model                      context  max-out  thinking  images\n"
      "anthropic     claude-opus-5-5            1M       128K     yes       yes   \n"
      "ollama        gemma4                     131.1K   16.4K    yes       yes   \n")


def test_parse_the_three_program_outputs():
    assert [m["id"] for m in modellist.parse("agy", AGY)] == ["gemini-4-neon-high", "gemini-pro-orchestrator", "claude-opus-5-5-low"]
    assert modellist.parse("agy", AGY)[0]["label"] == "Gemini 4 Neon (High)"
    grok = modellist.parse("grok", GROK)
    assert [m["id"] for m in grok] == ["grok-4.6", "grok-4.7", "grok-4.5"], "the program's default comes first"
    assert grok[0]["default"] and not grok[1]["default"]
    assert [m["id"] for m in modellist.parse("pi", PI)] == ["anthropic/claude-opus-5-5", "ollama/gemma4"]
    assert modellist.parse("agy", "Error: not logged in\n") == []


@pytest.fixture
def fake_programs(tmp_path, monkeypatch):
    """PATH 上假的 agy、grok、pi：输出固定文字；环境变量 FAKE_FAIL 非空时退出码为 1。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("agy", AGY), ("grok", GROK), ("pi", PI)):
        path = bin_dir / name
        path.write_text(f"#!/bin/sh\n[ -n \"$FAKE_FAIL\" ] && {{ echo boom >&2; exit 1; }}\ncat <<'EOF'\n{text}EOF\n")
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ENSEMBLE_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    return bin_dir


def test_refresh_writes_the_cache_and_a_failed_read_keeps_the_old_list(fake_programs, monkeypatch):
    assert modellist.stale("agy") and modellist.cached("agy") is None
    entry, error = modellist.refresh("agy")
    assert error is None and len(entry["models"]) == 3
    assert modellist.cached("agy")["read_at"] and not modellist.stale("agy")
    monkeypatch.setenv("FAKE_FAIL", "1")
    entry, error = modellist.refresh("agy")
    assert entry is None and error == "boom"
    assert len(modellist.cached("agy")["models"]) == 3, "the old list stays"
    assert not modellist.stale("agy"), "a failed read is not retried within the hour"


def test_a_program_that_is_not_installed_is_not_stale(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("ENSEMBLE_STATE_DIR", str(tmp_path))
    assert not any(modellist.stale(a) for a in modellist.COMMANDS)


def test_model_list_command_and_the_settings_choices(w, fake_programs, capsys):
    code, out, err = w.ens("model-list", "--json", term=None)
    assert code == 0 and json.loads(out)["agy"]["models"] == []
    code, out, err = w.ens("model-list", "agy", "--refresh", term=None)
    assert code == 0 and "agy：3 个模型，读于 " in out and "gemini-pro-orchestrator" in out, out
    code, out, err = w.ens("model-list", "--refresh", "--json", term=None)
    assert set(json.loads(out)) == {"agy", "grok", "pi"} and json.loads(out)["grok"]["models"][0]["default"]
    code, out, err = w.ens("settings", "--json", "--default", term=None)
    choices = json.loads(out)["choices"]
    assert choices["listed"]["agy"] == ["gemini-4-neon-high", "gemini-pro-orchestrator", "claude-opus-5-5-low"]
    assert choices["listed"]["pi"] == ["anthropic/claude-opus-5-5", "ollama/gemma4"]
    assert choices["listed_at"]["agy"] and choices["stale"] == []
    assert choices["effort_in_model"] == {"agy": agents.PRESETS["agy"]["model_has_effort"]}
    assert "agy" not in choices["models"], "role-table models stay separate from the program's own list"


def test_settings_does_not_run_the_programs(w, fake_programs):
    (fake_programs / "agy").write_text("#!/bin/sh\ntouch " + str(fake_programs / "ran") + "\n")
    code, out, _err = w.ens("settings", "--json", "--default", term=None)
    assert code == 0 and "agy" in json.loads(out)["choices"]["stale"]
    assert not (fake_programs / "ran").exists(), "opening the panel only reads the cache"


def test_settings_refuse_an_effort_next_to_a_model_name_that_carries_one(w):
    assert w.ens("settings", "set", "team.build.agent", "agy", "--default", "--user", term=None)[0] == 0
    assert w.ens("settings", "set", "team.build.effort", "high", "--default", "--user", term=None)[0] == 0
    code, _out, err = w.ens("settings", "set", "team.build.model", "gemini-4-neon-high", "--default", "--user", term=None)
    assert code != 0 and "team.build.effort" in err
    assert w.ens("settings", "set", "team.build.model", "gemini-pro-orchestrator", "--default", "--user", term=None)[0] == 0
    assert w.ens("settings", "reset", "team.build.effort", "--default", "--user", term=None)[0] == 0
    assert w.ens("settings", "set", "team.build.model", "gemini-4-neon-high", "--default", "--user", term=None)[0] == 0
    code, _out, err = w.ens("settings", "set", "team.build.effort", "low", "--default", "--user", term=None)
    assert code != 0 and "gemini-4-neon-high" in err


def test_the_chosen_model_reaches_the_program_command_line():
    for agent, model in (("agy", "claude-opus-5-5-low"), ("pi", "anthropic/claude-opus-5-5"), ("grok", "grok-4.7")):
        line = agents.command_line(agent, model=model, effort=None, state_dir="/st")
        assert f"--model {model}" in line or f"--model '{model}'" in line, line


def test_board_model_lists_unit_test():
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    subprocess.run(["node", Path(__file__).with_name("mod_models.cjs")], check=True, timeout=10)
