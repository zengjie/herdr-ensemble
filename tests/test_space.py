import shutil
import subprocess
from pathlib import Path

import pytest

from ensemble import store
from test_new import add_terminal


def label(w, term, space):
    w.hc_edit(lambda s: s["terminals"][term].setdefault("labels", {}).update({"herdr.space": space}))


def test_new_records_the_conductors_space(w):
    label(w, "t1", "spcA")
    w.start()
    assert store.Ensemble(w.dir).meta()["space"] == "spcA"
    assert "spcA" in w.ok("status")


def test_terminal_without_a_tab_records_no_space(w):
    w.start()
    assert "space" not in store.Ensemble(w.dir).meta()
    assert "没有记录" in w.ok("status")


def test_takeover_keeps_the_space(w):
    label(w, "t1", "spcA")
    w.start()
    add_terminal(w)
    label(w, "t2", "spcB")
    w.hc_edit(lambda s: s["terminals"].pop("t1"))
    w.ok("new", "接任", term="t2")
    assert store.Ensemble(w.dir).meta()["space"] == "spcA"


def test_old_ensemble_takes_the_space_on_reuse_or_takeover(w):
    w.start()
    label(w, "t1", "spcA")
    w.ok("new", "再来")
    assert store.Ensemble(w.dir).meta()["space"] == "spcA"


def test_old_ensemble_takes_the_new_conductors_space(w):
    w.start()
    add_terminal(w)
    label(w, "t2", "spcB")
    w.hc_edit(lambda s: s["terminals"].pop("t1"))
    w.ok("new", "接任", term="t2")
    assert store.Ensemble(w.dir).meta()["space"] == "spcB"


def test_board_finds_its_ensemble_by_space():
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    subprocess.run(["node", Path(__file__).with_name("mod_space.cjs")], check=True, timeout=10)


def test_board_folds_routine_posts_and_shows_the_shift():
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    subprocess.run(["node", Path(__file__).with_name("mod_tab.cjs")], check=True, timeout=10)
