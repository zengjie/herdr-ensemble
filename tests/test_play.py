"""ens play：谱上的音和奏出来的音是同一份；不写文件。"""
import re
import struct
from pathlib import Path

from ensemble import cli, play, store

MAIN_JS = Path(__file__).parent.parent / "herdr-mod/mods/ensemble/main.js"


def ensemble(w):
    return store.find(next(w.root.iterdir()).name, None)


def test_board_and_player_use_the_same_melody():
    m = re.search(r"^const MELODY = \[([^\]]+)\];", MAIN_JS.read_text(encoding="utf-8"), re.M)
    assert [int(x) for x in m.group(1).split(",")] == play.MELODY
    assert len(play.MELODY) % 4 == 0 and all(p in play._KEYS for p in play.MELODY)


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
    key = lambda n: play._KEYS[play.MELODY[n - 1]]
    assert play.notes(e) == [
        (key(1), 0.5, 76, True), (key(2), 0.5, 62, False),  # 已通过：八分音符，作废的 E-3 不上谱
        (key(4) + 1, 2.0, 84, True),  # 一列里有退回修改的：二分音符，带升号
        (key(6), 4.0, 50, True),  # 没人接：全音符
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
