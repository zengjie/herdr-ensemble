"""通过 ens new 验证复用、交接和显式另开。"""
import os
import subprocess

import pytest

from ensemble import store


def add_terminal(w, name="t2"):
    w.hc_edit(lambda s: s["terminals"].update({
        name: {"address": name, "state": "live", "labels": {"other": "keep"}}
    }))


def test_same_conductor_reuses_and_prints_status_without_applying_new_arguments(w):
    w.ok("new", "Original", "--lang", "en")
    w.add("dev")
    e = store.Ensemble(w.dir)
    state = (e.meta(), e.members(), e.tasks(), e.posts())
    labels = w.calls("label")
    out = w.ok("new", "Another title", "--lang", "zh", "--ask-trust", "--check", "false",
               "--request", "Another request", "--done-when", "Another result", "--left-out", "Different exclusions")
    assert out.splitlines()[0] == f"Reusing ensemble {e.id}."
    assert "The new arguments were not applied." in out and f"ens scope -e {e.id}" in out
    assert out.endswith(w.ok("status", "-e", e.id))
    assert len(store.all_ensembles()) == 1 and w.calls("label") == labels
    assert (e.meta(), e.members(), e.tasks(), e.posts()) == state
    # 复用时不会要求给齐新开场的范围参数，也不会去读标准输入。
    assert f"Reusing ensemble {e.id}." in w.ok("new", "Another title", "--request", "-", stdin="")


@pytest.mark.parametrize("finished", [False, True])
def test_takeover_preserves_ensemble_and_moves_only_its_label(w, finished):
    w.start()
    w.add("dev")
    w.ok("task", "待分派")
    e = store.Ensemble(w.dir)
    before = (e.meta(), e.tasks(), e.posts(), e.members()["dev"])
    add_terminal(w)
    if finished:
        w.hc_edit(lambda s: s["terminals"]["t1"].update(state="finished", labels={
            "ensemble.conductor": e.id, "other": "keep",
        }))
    else:
        w.hc_edit(lambda s: s["terminals"].pop("t1"))

    code, out, err = w.ens("new", "其他标题", term="t2")
    assert code == 0 and not err
    assert out.startswith(f"终端 t2 已接任合奏 {e.id} 的指挥。")
    assert out.endswith(w.ok("status", term="t2"))
    assert e.members()["conductor"]["terminal"] == "t2"
    assert (e.meta(), e.tasks(), e.posts(), e.members()["dev"]) == before
    assert w.hc()["terminals"]["t2"]["labels"] == {"ensemble.conductor": e.id, "other": "keep"}
    if finished:
        assert w.hc()["terminals"]["t1"]["labels"] == {"other": "keep"}
    assert len(store.all_ensembles()) == 1


def test_different_live_conductor_requires_separate(w):
    w.start()
    e = store.Ensemble(w.dir)
    add_terminal(w)
    code, _, err = w.ens("new", "另一场", term="t2")
    assert code and all(text in err for text in (e.id, "t1", "ens new --separate"))
    assert len(store.all_ensembles()) == 1
    assert w.hc()["terminals"]["t2"]["labels"] == {"other": "keep"}

    w.ok("new", "--separate", "另一场", term="t2")
    assert len(store.all_ensembles()) == 2
    assert w.hc()["terminals"]["t2"]["labels"]["ensemble.conductor"] != e.id
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == e.id


def test_most_recent_board_activity_wins_and_lists_others(w):
    w.start()
    first = store.Ensemble(w.dir)
    add_terminal(w)
    w.ok("new", "--separate", "另一场", term="t2")
    second = next(e for e in store.all_ensembles() if e.id != first.id)
    w.ok("post", "继续第一场", "-e", first.id)
    os.utime(first.board_path, ns=(2, 2))
    os.utime(second.board_path, ns=(1, 1))

    out = w.ok("new", "测试排序")
    assert out.startswith(f"正在复用合奏 {first.id}。")
    assert "其他未结束的合奏" in out and second.id in out
    code, _, err = w.ens("new", "测试冲突", term="t2")
    assert code and first.id in err and "其他未结束的合奏" in err and second.id in err
    guide = w.ok("guide")
    assert f"open ensembles: {first.id}, {second.id}" in guide
    assert f"ens read -e {first.id}" in guide


def test_same_git_root_and_resolved_paths_but_ended_ensembles_are_ignored(w, monkeypatch):
    subprocess.run(["git", "init", "-q"], cwd=w.workdir, check=True)
    folder_a = w.workdir / "a"
    folder_b = w.workdir / "b"
    folder_a.mkdir()
    folder_b.mkdir()
    alias = w.tmp / "alias"
    alias.symlink_to(folder_b, target_is_directory=True)
    monkeypatch.chdir(folder_a)
    w.start()
    first = w.dir.name
    monkeypatch.chdir(alias)
    assert f"正在复用合奏 {first}" in w.ok("new", "同一个 Git 工作区")
    assert first in w.ok("guide")
    w.ok("end")
    assert first not in w.ok("guide")
    w.ok("new", "结束后可以另开")
    assert len(store.all_ensembles()) == 2


def test_unrelated_non_git_directories_can_each_start(w, monkeypatch):
    w.start()
    first = w.dir.name
    add_terminal(w)
    folder = w.workdir / "nested"
    folder.mkdir()
    monkeypatch.chdir(folder)
    assert first not in w.ok("guide")
    w.ok("new", "另一目录", term="t2")
    assert len(store.all_ensembles()) == 2


def test_active_member_terminal_cannot_take_over_its_own_ensemble(w):
    w.start()
    member = w.add("dev")
    w.hc_edit(lambda s: s["terminals"].pop("t1"))
    e = store.Ensemble(w.dir)
    before = e.members()
    code, _, err = w.ens("new", "兼任", term=member)
    assert code and "已是合奏" in err
    assert e.members() == before
