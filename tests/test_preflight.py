"""开场前检查：坏环境下 ens new 说明原因且不开场，ens guide 把问题列在说明后面。"""
import json
import os

from ensemble import usage


def test_new_logs_the_refusal_without_creating_an_ensemble_when_hc_is_missing(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_HC", str(w.tmp / "no-such-hc"))
    code, _, err = w.ens("new", "甲")
    assert code == 1 and "no-such-hc" in err and "Herdr" in err
    assert not [path for path in w.root.iterdir() if path.is_dir()]
    entry, = list(usage.entries(w.root))
    assert entry["command"] == "new" and entry["exit_code"] == 1 and entry["ensemble"] is None


def test_new_refuses_a_terminal_hc_does_not_know(w):
    code, _, err = w.ens("new", "甲", term="t999")
    assert code == 1 and "t999" in err
    assert not w.root.exists() or not [d for d in w.root.iterdir() if d.is_dir()]


def test_new_refuses_when_the_state_folder_cannot_be_written(w):
    w.root.mkdir()
    w.root.chmod(0o500)
    try:
        code, _, err = w.ens("new", "甲")
    finally:
        w.root.chmod(0o700)
    assert code == 1 and str(w.root) in err and "Traceback" not in err
    assert not list(w.root.iterdir())


def test_new_reports_every_blocking_problem_at_once(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_HC", str(w.tmp / "no-such-hc"))
    w.root.mkdir()
    w.root.chmod(0o500)
    try:
        code, _, err = w.ens("new", "甲")
    finally:
        w.root.chmod(0o700)
    assert code == 1 and "no-such-hc" in err and str(w.root) in err


def test_guide_prints_the_guide_and_then_the_problems(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_HC", str(w.tmp / "no-such-hc"))
    code, out, err = w.ens("guide")
    assert code == 0 and "conductor" in out  # 说明照常打印，检查不过不算命令失败
    assert out.rstrip().splitlines()[-1].startswith("- ") and "no-such-hc" in out.rstrip().splitlines()[-1]


def test_guide_is_quiet_on_a_working_machine(w, monkeypatch):
    bin_dir = w.tmp / "path"
    bin_dir.mkdir()
    (bin_dir / "ens").write_text("#!/bin/sh\n")
    (bin_dir / "ens").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    code, out, err = w.ens("guide")
    assert code == 0 and err == "" and "ens:" not in out
    assert not [p for p in w.root.iterdir() if p.name.startswith(".write-check")]


def test_new_only_notes_that_ens_is_not_on_path(w, monkeypatch):
    empty = w.tmp / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    code, out, err = w.ens("new", "甲")
    assert code == 0 and "PATH" in err
    assert json.loads(next(w.root.glob("*/ensemble.json")).read_text())["title"] == "甲"
