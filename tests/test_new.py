"""通过 ens new 验证复用、交接和显式另开。"""
import os
import subprocess
import time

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
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == e.id
    assert (e.meta(), e.members(), e.tasks(), e.posts()) == state
    # 复用时不会要求给齐新开场的范围参数，也不会去读标准输入。
    assert f"Reusing ensemble {e.id}." in w.ok("new", "Another title", "--request", "-", stdin="")


def test_same_conductor_reuse_repairs_missing_label(w):
    w.ok("new", "Original", "--lang", "en")
    w.hc_edit(lambda s: s["terminals"]["t1"]["labels"].pop("ensemble.conductor"))
    status = w.ok("status")
    assert status.count("Conductor terminal t1 is missing label ensemble.conductor.") == 1
    out = w.ok("new", "Reused")
    assert "is missing label" not in out
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == w.dir.name


@pytest.mark.parametrize("old_label", [None, "same", "another-ensemble"])
def test_takeover_preserves_ensemble_and_moves_only_its_label(w, old_label):
    w.start()
    w.add("dev")
    w.ok("task", "待分派")
    e = store.Ensemble(w.dir)
    before = (e.meta(), e.tasks(), e.posts(), e.members()["dev"])
    add_terminal(w)
    if old_label:
        w.hc_edit(lambda s: s["terminals"]["t1"].update(state="finished", labels={
            "ensemble.conductor": e.id if old_label == "same" else old_label, "other": "keep",
        }))
    else:
        w.hc_edit(lambda s: s["terminals"].pop("t1"))

    code, out, err = w.ens("new", "其他标题", term="t2")
    assert code == 0 and not err
    assert out.startswith(f"终端 t2 已接任合奏 {e.id} 的指挥。")
    assert out.endswith(w.ok("status", term="t2"))
    assert e.members()["conductor"]["terminal"] == "t2"
    meta = e.meta()
    assert (meta.pop("conductor_shift"), meta.pop("conductor_since") is not None) == (2, True)
    before[0].pop("conductor_shift"), before[0].pop("conductor_since")
    assert (meta, e.tasks(), e.posts()[:-2], e.members()["dev"]) == before
    assert [p["kind"] for p in e.posts()[-2:]] == ["conductor_back", "conductor_shift"]
    assert e.posts()[-1]["mentions"] == [] and "第 1 班交给第 2 班" in e.posts()[-1]["text"]
    assert w.hc()["terminals"]["t2"]["labels"] == {"ensemble.conductor": e.id, "other": "keep"}
    if old_label == "same":
        assert w.hc()["terminals"]["t1"]["labels"] == {"other": "keep"}
    elif old_label:
        assert w.hc()["terminals"]["t1"]["labels"] == {"ensemble.conductor": old_label, "other": "keep"}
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
    assert f"正在复用合奏 {second.id}" in w.ok("new", "自己那场", term="t2")
    add_terminal(w, "t3")
    code, _, err = w.ens("new", "测试冲突", term="t3")
    assert code and first.id in err and "其他未结束的合奏" in err and second.id in err
    guide = w.ok("guide")
    assert f"open ensembles: {first.id}, {second.id}" in guide
    assert f"ens read -e {first.id}" in guide


def test_same_git_root_and_resolved_paths_for_reuse_and_reopen(w, monkeypatch):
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
    guide = w.ok("guide")
    assert "open ensembles" not in guide and f"Terminal t1 conducts ensemble {first}" in guide
    assert f"已重开结束的合奏 {first}" in w.ok("new", "继续同一场")
    assert len(store.all_ensembles()) == 1
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == first


def test_reopen_transfers_conductor_and_preserves_history(w, monkeypatch):
    from ensemble import cli

    w.ok("new", "Original", "--lang", "en")
    e = store.Ensemble(w.dir)
    w.ok("task", "Finished task")
    member = w.add("dev", task="E-1")
    w.ok("read", term=member)
    w.ok("post", "--task", "E-1", "@conductor [done] Finished", term=member)
    w.ok("accept", "E-1")
    w.ok("post", "[done] Previous round")
    w.ok("end", "--dismiss-all")
    assert "ensemble.conductor" not in w.hc()["terminals"]["t1"]["labels"]
    rejected, _, err = w.ens("post", "-e", e.id, "While ended")
    assert rejected and "ended" in err
    before = e.meta()
    posts = e.posts()
    tasks = e.tasks()
    dismissed = e.members()["dev"]
    assert dismissed["dismissed"]
    add_terminal(w)
    w.hc_edit(lambda s: s["terminals"]["t1"]["labels"].update({"ensemble.conductor": "other-ensemble"}))
    spawned = []

    def spawn(ensemble):
        spawned.append((ensemble.id, ensemble.meta()["ended"], ensemble.members()["conductor"]["terminal"]))
        return 123456

    monkeypatch.delenv("ENSEMBLE_NO_DELIVERY")
    monkeypatch.setattr(cli, "spawn_delivery", spawn)
    out = w.ok("new", "Different", "--request", "-", "--done-when", "New tests pass",
               "--left-out", "Another request: deployment", "--left-out-user-said", "request", term="t2", stdin="Another request\nSecond line")
    assert out.startswith(f"Reopened ended ensemble {e.id} with terminal t2 as conductor.")
    assert "Kept the original title “Original”." in out
    assert all(text in out for text in ("E-1 accepted", f"ens tasks -e {e.id}", f"ens recap -e {e.id}"))
    assert spawned == [(e.id, False, "t2")]
    assert e.members()["dev"] == dismissed
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == "other-ensemble"
    assert w.hc()["terminals"]["t2"]["labels"] == {"ensemble.conductor": e.id, "other": "keep"}
    assert e.tasks() == tasks
    meta = e.meta()
    assert meta["ended"] is False and "ended_at" not in meta
    assert meta["title"] == before["title"] and meta["lang"] == "en"
    assert e.posts()[:-2] == posts
    reopened, scope = e.posts()[-2:]
    assert meta["scope"] == {
        "request": "Another request\nSecond line", "goal": "Another request\nSecond line", "done_when": "New tests pass", "left_out": "Another request: deployment",
        "left_out_state": "user_said", "left_out_said": meta["scope"]["left_out_said"],
        "updated_at": scope["scope"]["updated_at"], "updated_seq": scope["seq"],
    }
    assert (reopened["agent"], reopened["kind"], reopened["mentions"]) == ("Scribe", "reopen", [])
    assert scope["kind"] == "scope" and {**scope["scope"], "updated_seq": scope["seq"]} == meta["scope"]
    assert before["scope"]["request"] in scope["text"]
    for command in ("tasks", "recap"):
        assert "Finished task" in w.ok(command, term="t2")
    assert w.ens("wait", "--done", "--timeout", "0", term="t2")[0] != 0
    assert "E-2" in w.ok("task", "Follow-up", term="t2")
    w.ok("post", "[done] Follow-up finished", term="t2")
    assert "Follow-up finished" in w.ok("wait", "--done", "--timeout", "0", term="t2")


def test_reopen_on_same_terminal_restores_label(w):
    w.start()
    w.ok("end")
    assert "ensemble.conductor" not in w.hc()["terminals"]["t1"]["labels"]
    w.ok("new", "Reopen")
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == w.dir.name


@pytest.mark.parametrize("age,window,separate,reopens", [
    (11 * 3600, None, False, True),
    (13 * 3600, None, False, False),
    (13 * 3600, "50400", False, True),
    (0, "0", False, False),
    (0, None, True, False),
])
def test_reopen_window_and_separate(w, monkeypatch, age, window, separate, reopens):
    monkeypatch.delenv("ENSEMBLE_REOPEN_WINDOW", raising=False)
    w.ok("new", "Original", "--lang", "en")
    e = store.Ensemble(w.dir)
    w.ok("end")
    e.save_meta(dict(e.meta(), ended_at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - age))))
    env = {"ENSEMBLE_REOPEN_WINDOW": window} if window is not None else None
    args = ["--separate"] if separate else []
    out = w.ok("new", "Original", "--lang", "en", *args, env=env)
    prefix = f"Reopened ended ensemble {e.id}" if reopens else "Created ensemble"
    assert out.startswith(prefix)
    assert "Kept the original title" not in out
    assert e.meta()["ended"] is not reopens
    assert len(store.all_ensembles()) == (1 if reopens else 2)


def test_most_recent_end_wins_and_open_reuse_takes_priority(w):
    w.start()
    first = store.Ensemble(w.dir)
    first.save_meta(dict(first.meta(), created="2000-01-01 00:00:00"))
    add_terminal(w)
    w.ok("new", "另开", "--separate", term="t2")
    second = next(e for e in store.all_ensembles() if e.id != first.id)
    w.ok("end", "-e", second.id, term="t2")
    second.save_meta(dict(second.meta(), ended_at=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 30))))
    assert f"正在复用合奏 {first.id}" in w.ok("new", "继续")
    w.ok("end", "-e", first.id)
    add_terminal(w, "t3")
    assert f"已重开结束的合奏 {first.id}" in w.ok("new", "继续", term="t3")
    assert second.meta()["ended"]


def test_reopen_requires_complete_scope(w):
    w.start()
    e = store.Ensemble(w.dir)
    w.ok("end")
    before = (e.meta(), e.members(), e.posts())
    code, _, err = w.ens("new", "继续", "--request", "还有事")
    assert code and "--done-when" in err
    assert (e.meta(), e.members(), e.posts()) == before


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


def test_ended_ensemble_in_another_directory_is_not_reopened(w, monkeypatch):
    w.start()
    first = store.Ensemble(w.dir)
    w.ok("end")
    folder = w.workdir / "nested"
    folder.mkdir()
    monkeypatch.chdir(folder)
    assert "已建立" in w.ok("new", "另一目录")
    assert first.meta()["ended"]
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


def test_own_ended_ensemble_reopens_despite_another_live_conductor(w):
    """指挥终端每轮都 ens end 时，下一次 ens new 接着自己那场，不被别人的合奏挡住。"""
    w.start()
    other = store.Ensemble(w.dir)
    add_terminal(w)
    w.ok("new", "--separate", "我的一场", term="t2")
    mine = next(e for e in store.all_ensembles() if e.id != other.id)
    w.ok("end", "-e", mine.id, term="t2")
    out = w.ok("new", "第二个请求", "--request", "再改一下", "--done-when", "改完", "--left-out", "无", term="t2")
    assert f"已重开结束的合奏 {mine.id}" in out
    assert not mine.meta()["ended"] and mine.meta()["scope"]["request"] == "再改一下"
    assert len(store.all_ensembles()) == 2
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == other.id


def test_own_open_ensemble_is_reused_before_others(w):
    w.start()
    other = store.Ensemble(w.dir)
    add_terminal(w)
    w.ok("new", "--separate", "我的一场", term="t2")
    mine = next(e for e in store.all_ensembles() if e.id != other.id)
    w.ok("post", "让别人那场更新", "-e", other.id)
    assert f"正在复用合奏 {mine.id}" in w.ok("new", "继续", term="t2")
    assert len(store.all_ensembles()) == 2


def test_separate_names_earlier_own_ensemble_and_new_e_continues_it(w):
    w.ok("new", "Original", "--lang", "en")
    first = store.Ensemble(w.dir)
    w.ok("end")
    out = w.ok("new", "Second", "--lang", "en", "--separate")
    second = next(e for e in store.all_ensembles() if e.id != first.id)
    assert f"terminal t1 already conducts ensemble {first.id}" in out and "(ended recently)" in out
    assert f"ens end -e {second.id}" in out and f"ens new -e {first.id}" in out

    code, _, err = w.ens("new", "x", "--separate", "-e", first.id)
    assert code and "--separate" in err and "-e" in err
    w.ok("end", "-e", second.id)
    out = w.ok("new", "Third", "-e", first.id, "--request", "r", "--done-when", "d", "--left-out", "n")
    assert out.startswith(f"Reopened ended ensemble {first.id}")
    assert not first.meta()["ended"] and second.meta()["ended"]


def test_separate_without_earlier_own_ensemble_prints_no_note(w):
    w.start()
    add_terminal(w)
    out = w.ok("new", "--separate", "另一场", term="t2")
    assert "--separate 又开了第二场" not in out


def test_guide_names_own_ensemble(w):
    w.start()
    e = store.Ensemble(w.dir)
    w.ok("end")
    out = w.ok("guide")
    assert f"Terminal t1 conducts ensemble {e.id} in this directory" in out and "do not pass --separate" in out
