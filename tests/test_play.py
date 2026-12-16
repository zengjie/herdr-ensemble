"""ens play：谱上的音和奏出来的音是同一份；不写文件。"""
import json
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path

import pytest

from ensemble import cli, play, store, tune

MAIN_JS = Path(__file__).parent.parent / "herdr-mod/mods/ensemble/main.js"


def ensemble(w):
    return store.find(next(w.root.iterdir()).name, None)


def test_board_draws_what_play_plays(w):
    """看板的 staffView 照 score.json 画音高；画出来的每个音和 ens play 奏的音一一对上。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed for the Herdr board unit test")
    w.ok("new", "甲")
    for title in "abcdefghijklmn":
        w.ok("task", title)
    e = ensemble(w)
    with e.lock():
        tasks = e.tasks()
        states = ["accepted"] * 9 + ["dropped", "returned", "reported", "open", "open"]
        for k, state in zip(tasks["tasks"], states):
            k["state"] = state
        tasks["tasks"][10]["owner"] = tasks["tasks"][11]["owner"] = "gone"
        e.save_tasks(tasks)
    staff = play.staff(e)
    assert json.loads((e.path / tune.FILE).read_text()) == tune.of(e)
    drawn = json.loads(subprocess.check_output([node, Path(__file__).with_name("mod_staff.cjs"), e.path], timeout=15))
    assert [cy for _, cy in drawn] == [16 + 20 - n.pos * 2.5 for n in staff]
    assert [name for name, _ in drawn] == ["head"] * 8 + ["eighth", "half", "whole", "whole"]
    assert [tune.midi_key(n.pos) + (n.state == "returned") for n in staff] == [x.pitch for x in play.notes(e)]


def _tasks(n, **extra):
    return [{"id": f"E-{i}", "state": "accepted", "owner": f"m{i % 5}", "brief_seq": 2 * i - 1, **extra}
            for i in range(1, n + 1)]


def _posts(n, minutes=5, gap=1):
    """每个任务一条说明一条验收：说明后 minutes 分钟验收，验收后 gap 分钟说明下一个。"""
    posts, clock = [], 1_800_000_000
    fmt = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
    for i in range(1, n + 1):
        posts.append({"seq": 2 * i - 1, "kind": "brief", "task": f"E-{i}", "time": fmt(clock)})
        clock += minutes * 60
        posts.append({"seq": 2 * i, "kind": "accept", "task": f"E-{i}", "time": fmt(clock)})
        clock += gap * 60
    return posts


def test_each_ensemble_has_its_own_tune_and_keeps_it():
    tasks, posts = _tasks(32), _posts(32)
    one = tune.compute(tasks, {}, posts, "1201-0900-aaaa")
    assert tune.compute(tasks, {}, posts, "1201-0900-aaaa") == one
    others = [tune.compute(tasks, {}, posts, f"1205-0001-{i:04x}") for i in range(6)]
    pitches = lambda s: [v[0] for v in s["notes"].values()]
    assert all(pitches(o) != pitches(one) for o in others)
    assert len({o["key"] for o in others + [one]}) > 2


@pytest.mark.parametrize("n", [1, 2, 3, 9, 40])
def test_tune_stays_on_the_staff_moves_by_small_steps_and_ends_at_home(n):
    for ens_id in ("1201-0800-bbbb", "1202-1030-cccc", "1203-2200-dddd", "1204-0001-eeee"):
        score = tune.compute(_tasks(n), {}, _posts(n), ens_id)
        key = tune.Key(ens_id)
        pos = [v[0] for v in score["notes"].values()]
        assert all(tune.LOW <= p <= tune.HIGH and tune.letter(p) in key.notes for p in pos)
        steps = [abs(key.positions.index(b) - key.positions.index(a)) for a, b in zip(pos, pos[1:])]
        assert max(steps, default=0) <= 3
        assert tune.letter(pos[-1]) == key.home and score["notes"][f"E-{n}"][1] == 2.0


def test_lengths_rests_returns_and_scope_changes_come_from_the_record():
    tasks = _tasks(12)
    quick = tune.compute(tasks, {}, _posts(12, minutes=5), "x")["notes"]
    slow = tune.compute(tasks, {}, _posts(12, minutes=30), "x")["notes"]
    long = tune.compute(tasks, {}, _posts(12, minutes=120), "x")["notes"]
    assert quick["E-2"][1] == 0.5 and slow["E-2"][1] == 1.0 and long["E-2"][1] == 2.0
    assert [v[2] for v in quick.values()] == [0.0] * 12
    paused = tune.compute(tasks, {}, _posts(12, gap=45), "x")["notes"]
    assert paused["E-1"][2] == 0.0 and paused["E-2"][2] == 0.5
    assert tune.compute(tasks, {}, _posts(12, gap=200), "x")["notes"]["E-2"][2] == 1.0
    # 退回过的任务是前一个音的上邻音，下一个音回到原处
    plain = tune.compute(tasks, {}, _posts(12), "x")["notes"]
    returned = tune.compute(tasks, {}, _posts(12) + [{"seq": 99, "kind": "return", "task": "E-3"}], "x")["notes"]
    key = tune.Key("x")
    idx = lambda notes, i: key.positions.index(notes[f"E-{i}"][0])
    assert idx(returned, 3) == idx(returned, 2) + 1 and idx(returned, 4) == idx(returned, 2)
    assert returned != plain
    # 范围变了：之后第一个任务起新乐句，前一句收在主音上
    scoped = tune.compute(tasks, {}, _posts(12) + [{"seq": 12, "kind": "scope"}], "x")["notes"]
    assert tune.letter(scoped["E-6"][0]) == key.home and scoped["E-6"][1] >= 1.0 and scoped != plain


def test_score_file_follows_tasks_and_can_be_rewritten(w):
    w.ok("new", "甲")
    w.ok("task", "a")
    e = ensemble(w)
    assert json.loads((e.path / tune.FILE).read_text())["notes"]["E-1"][0] == play.staff(e)[0].pos
    (e.path / tune.FILE).unlink()
    assert w.ok("play", "--write-score").strip() == str(e.path / tune.FILE)
    assert json.loads((e.path / tune.FILE).read_text()) == tune.of(e)


def test_instrument_names_match():
    assert tuple(play.INSTRUMENTS) == cli.PLAY_INSTRUMENTS
    # 看板上成员的乐器图标和选乐器的一行，用的也是这八个名字，每个都有图标文件
    m = re.search(r"^const INSTRUMENTS = \[([^\]]+)\];", MAIN_JS.read_text(encoding="utf-8"), re.M)
    assert tuple(x.strip().strip('"') for x in m.group(1).split(",")) == cli.PLAY_INSTRUMENTS
    assets = MAIN_JS.parent / "assets"
    assert {p.name for p in assets.glob("voice-*.svg")} == {f"voice-{n}.svg" for n in play.INSTRUMENTS} | {"voice-conductor.svg", "voice-none.svg"}


def test_save_remembers_the_instrument_before_playing(w, monkeypatch):
    w.ok("new", "甲")
    w.ok("task", "a")
    monkeypatch.setattr(play.sys, "platform", "linux")  # 不真的发声：存完以后在别的系统上会报错退出
    code, _, err = w.ens("play", "--instrument", "marimba", "--save")
    assert code == 1 and (w.root / "instrument").read_text() == "marimba\n" and play.chosen_instrument() == "marimba"
    code, _, err = w.ens("play", "--save")
    assert code == 1 and "--instrument" in err


def test_notes_follow_the_staff_from_left_to_right(w):
    w.ok("new", "甲")
    for title in "abcdef":
        w.ok("task", title)
    e = ensemble(w)
    with e.lock():
        tasks = e.tasks()
        states = ["accepted", "accepted", "dropped", "returned", "reported", "open"]
        for k, state in zip(tasks["tasks"], states):
            k["state"] = state
        tasks["tasks"][3]["owner"] = tasks["tasks"][4]["owner"] = "gone"  # 不在场的成员：合成一列，取最要紧的状态
        e.save_tasks(tasks)
    pos = {k: v[0] for k, v in tune.of(e)["notes"].items()}
    key = lambda n: tune.midi_key(pos[f"E-{n}"])
    assert play.notes(e) == [
        (key(1), 0.5, 76, True, 0.0), (key(2), 0.5, 62, False, 0.0),  # 已通过：八分音符，作废的 E-3 不上谱
        (key(4) + 1, 2.0, 84, True, 0.0),  # 一列里有退回修改的：二分音符，带升号
        (key(6), 4.0, 50, True, 0.0),  # 没人接：全音符
    ]


def test_midi_goes_to_stdout_and_no_file_is_written(w, monkeypatch):
    import io

    w.ok("new", "甲")
    w.ok("task", "a")
    before = sorted(w.tmp.rglob("*"))

    class Out:
        buffer = io.BytesIO()
        isatty = staticmethod(lambda: False)

    monkeypatch.setattr(play.sys, "stdout", Out)
    assert play.run(ensemble(w), instrument="harp", as_midi=True) == 0
    data = Out.buffer.getvalue()
    assert data[:4] == b"MThd" and struct.unpack(">I", data[18:22])[0] == len(data) - 22
    assert bytes([0xC0, play.INSTRUMENTS["harp"]]) in data
    assert sorted(w.tmp.rglob("*")) == before


def test_empty_staff_and_other_systems_are_explained(w, monkeypatch):
    w.ok("new", "甲")
    code, _, err = w.ens("play")
    assert code == 1 and "任务" in err
    w.ok("task", "a")
    monkeypatch.setattr(play.sys, "platform", "linux")
    code, _, err = w.ens("play")
    assert code == 1 and "--midi" in err


def test_default_instrument_comes_from_a_file_in_the_state_folder(w):
    assert play.chosen_instrument() == "harp"
    w.root.mkdir(exist_ok=True)
    (w.root / "instrument").write_text("Piano\n")
    assert play.chosen_instrument() == "piano"
    (w.root / "instrument").write_text("kazoo")
    assert play.chosen_instrument() == "harp"
