import json
import re
import subprocess
from pathlib import Path

import pytest
from xml.etree import ElementTree

from ensemble import messages, modinstall, play, quips, share, store


def test_svg_positions_and_onsets_follow_melody(w):
    w.ok("new", "Title")
    e = store.Ensemble(w.dir)
    tasks = [{"id": f"E-{n}", "state": "accepted"} for n in range(1, 33)]
    e.save_tasks({"tasks": tasks[::-1]})
    staff = play.staff(e)
    svg, frames, beats = share.render(staff, "", "")
    heads = ElementTree.fromstring(svg).findall("{*}ellipse")
    clefs = ElementTree.fromstring(svg).findall("{*}g/{*}svg")
    assert len(clefs) == 2
    assert len(heads) == len(frames) == len(staff) == 32
    start = 0
    for i, (head, frame, note) in enumerate(zip(heads, frames, play.score(staff))):
        assert int(head.get("cy")) == frame["y"] == 316 + i // 16 * 200 - staff[i].pos * 10
        assert int(head.get("cx")) == frame["x"]
        start += note.rest
        assert frame["start"] == start * 60 / play.TEMPO
        start += note.beats
    assert beats == start


def test_share_fallback_is_private_and_uses_saved_instrument(w, monkeypatch):
    w.ok("new", "Secret title")
    w.ok("task", "Secret task")
    w.ok("post", "Secret post")
    (w.root / "instrument").write_text("flute")
    monkeypatch.setattr(share.sys, "platform", "linux")
    code, out, err = w.ens("share", "--no-title")
    assert code == 0 and "SVG" in err
    picture, sound = (w.workdir / (w.dir.name + ext) for ext in (".svg", ".mid"))
    assert out.splitlines() == [str(picture), str(sound)]
    svg = picture.read_text()
    assert w.dir.name in svg and "长笛" in svg and "1 个音" in svg and "Secret" not in svg and "conductor" not in svg
    assert sound.read_bytes() == play.midi(play.notes(store.Ensemble(w.dir)), "flute")


def test_movie_uses_same_midi_and_times_across_pages(w, monkeypatch):
    w.ok("new", "Secret")
    e = store.Ensemble(w.dir)
    tasks = [{"id": f"E-{n}", "state": "accepted"} for n in range(1, 33)]
    tasks.extend([{"id": "E-33", "state": "returned", "owner": "Secret"}, {"id": "E-34", "state": "open"}])
    e.save_tasks({"tasks": tasks})

    w.ok("quip", "title", "A & B")

    def swift(args, *, cwd, **kwargs):
        assert args[-4:] == ["60", "180", "520", str(play.INSTRUMENTS["piano"])]
        assert (cwd / "score.mid").read_bytes() == play.midi(play.notes(e), "piano")
        frames = json.loads((cwd / "frames.json").read_text())
        notes = play.notes(e)
        onset = lambda i: (sum(n.beats + n.rest for n in notes[:i]) + notes[i].rest) * 60 / play.TEMPO
        assert frames[32]["page"] == 1 and frames[32]["start"] == onset(32)
        assert frames[33]["start"] == onset(33)
        svg = (cwd / "1.svg").read_text()
        comments = json.loads((cwd / "comments.json").read_text())
        assert len(comments) == 19  # 收住乐句的音更长，后面的音有空多出一条
        assert comments[-2]["start"] == frames[32]["start"]
        assert comments[-1]["fixed"] and comments[-1]["start"] == frames[-1]["start"]
        assert "Secret" not in str(comments)
        assert "A &amp; B" in svg and "Secret" not in svg and "♯" in svg
        (cwd / "share.mp4").write_bytes(b"video")

    monkeypatch.setattr(share.sys, "platform", "darwin")
    monkeypatch.setattr(share.shutil, "which", lambda name: name)
    monkeypatch.setattr(subprocess, "run", swift)
    path = w.workdir / "my music.mp4"
    assert w.ok("share", "-o", path, "--instrument", "piano").strip() == str(path)
    assert path.read_bytes() == b"video"


def test_plain_share_replaces_only_after_staging(w, monkeypatch):
    w.start()
    w.ok("task", "Private")
    destination = w.workdir / f"{w.dir.name}.mp4"
    destination.write_bytes(b"old")
    monkeypatch.setattr(share.sys, "platform", "darwin")
    monkeypatch.setattr(share.shutil, "which", lambda name: name)

    def movie(folder, *args):
        assert destination.read_bytes() == b"old"
        (folder / "share.mp4").write_bytes(b"new")

    monkeypatch.setattr(share, "movie", movie)
    replace = Path.replace

    def publish(source, target):
        assert source.parent == target.parent
        assert source.read_bytes() == b"new"
        assert target.read_bytes() == b"old"
        raise OSError("test publication failure")

    monkeypatch.setattr(Path, "replace", publish)
    assert w.ens("share")[0] == 1
    assert w.ens("share", "-o", destination)[0] == 1
    assert list(w.workdir.glob(".ensemble-share-*")) == []
    assert destination.read_bytes() == b"old"
    monkeypatch.setattr(Path, "replace", replace)
    w.ok("share", "-o", destination)
    assert destination.read_bytes() == b"new"


def test_empty_and_explicit_svg(w):
    w.ok("new", "Title")
    assert w.ens("share")[0] == 1
    w.ok("task", "Secret task")
    w.ok("share", "-o", "sheet.svg")
    assert (w.workdir / "sheet.mid").is_file()
    svg = (w.workdir / "sheet.svg").read_text()
    assert "Title" not in svg and "一场合奏" in svg

def test_instruments_match_each_board_language():
    js = (modinstall._source() / "main.js").read_text(encoding="utf-8")
    labels = re.findall(r"instrument: \{([^}]+)\}", js)
    for lang, row in zip(("zh", "en"), labels, strict=True):
        with messages.using_language(lang):
            assert dict(re.findall(r'(\w+): "([^"]+)"', row)) == {
                name: messages.msg("share_" + name) for name in play.INSTRUMENTS
            }


def test_english_caption(w):
    w.ok("new", "Title", "--lang", "en")
    w.ok("task", "Private")
    w.ok("share", "-o", "score.svg", "--instrument", "musicbox")
    assert "Music box   /   1 note" in (w.workdir / "score.svg").read_text()


def test_only_conductor_can_store_and_batch_keeps_valid_rows(w):
    w.ok("new", "Private")
    w.ok("task", "Secret")
    e = store.Ensemble(w.dir)
    data = e.tasks()
    data["tasks"][0]["state"] = "accepted"
    e.save_tasks(data)
    e.save_members({**e.members(), "guest": {"terminal": "t2", "dismissed": False}})
    assert w.ens("quip", "E-1", "hello", term="t2")[0] == 1
    assert w.ok("quip").splitlines() == ["title", "E-1"]
    code, _, err = w.ens("quip", "-", stdin="title\tGo\nE-1\t/tmp/private\nE-99\toops\nE-1\tE-123")
    assert code == 1 and "E-1" in err and "路径" in err and "E-99" in err and "编号" in err
    assert err.endswith("已保存 1 条，拒绝 3 条。\n")
    assert e.tasks()["share_title"] == "Go" and w.ok("quip").strip() == "E-1"
    w.ok("quip", "-", stdin="title\t小夜曲\nE-1\t一拍即合")
    assert w.ok("quip") == ""
    assert e.tasks()["share_title"] == "小夜曲"
    assert w.tasks()["E-1"]["quip"] == "一拍即合"
    w.ok("quip", "E-1", "收工啦")
    assert w.tasks()["E-1"]["quip"] == "收工啦"
    assert w.ens("quip", "E-99", "oops")[0] == 1
    e.save_members({**e.members(), "收工": {"terminal": "t3"}})
    with messages.using_language("zh"):
        title, lines = quips.captions(e, e.tasks(), play.staff(e), False, False)
        assert title == "小夜曲" and lines[0][1] != "收工啦"
        assert quips.captions(e, e.tasks(), play.staff(e), True, True) == ("", [])


@pytest.mark.parametrize(("text", "rule"), [
    ("/tmp/foo", "path"), (r"C:\tmp", "path"), ("www.example.org", "url"),
    ("https://example.org", "url"), ("me@home.net", "email"), ("deadbeef", "id"),
    ("E-12", "id"), ("12345678", "id"), ("t123", "terminal"), ("Ｔ１２３", "terminal"),
    ("Conductor", "name"), ("work", "name"), ("真实合奏标题", "name"),
    ("太" * 25, "length"), ("long " * 13, "length"), ("a\nb", "line"),
])
def test_safety_checks_on_write_and_render(w, text, rule):
    w.ok("new", "真实合奏标题")
    w.ok("task", "Secret")
    code, _, err = w.ens("quip", "title", text)
    assert code == 1 and messages.msg("quip_" + rule) in err
    e = store.Ensemble(w.dir)
    data = e.tasks()
    data["share_title"] = text
    data["tasks"][0].update(state="accepted", quip=text)
    e.save_tasks(data)
    with messages.using_language("zh"):
        title, lines = quips.captions(e, data, play.staff(e), False, False)
        assert title == "一场合奏" and lines[0][1] != text


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("state", ["accepted", "reported", "returned", "claimed"])
def test_deterministic_lanes_and_no_repeated_visible_lines(w, lang, state):
    w.ok("new", "Private")
    e = store.Ensemble(w.dir)
    # Deliberately repeat IDs modulo the template count and repeat stored captions.
    tasks = [dict(id=f"E-{24*i}", state=state, quip="Encore" if i % 2 else "") for i in range(96)]
    data = {"tasks": tasks}
    staff = [play.StaffNote(i % 9, state, t["id"], 0.5 if state == "accepted" else play._STATE_BEATS[state], 0.0)
             for i, t in enumerate(tasks)]
    with messages.using_language(lang):
        args = (e, data, staff, False, False)
        title, lines = quips.captions(*args)
        assert quips.captions(*args) == (title, lines)
    _, frames, _ = share.render(staff, "", "", scrolling=True)
    comments = share.comments(frames, lines)
    assert len(comments) >= len(staff) // 2
    for i, c in enumerate(comments):
        assert c["top"] + 37 < 400 - 140 or 600 + 40 < c["top"] <= 800 - 37
        assert c["start"] == frames[lines[i][0]]["start"]
        visible = [p for p in comments[:i] if c["start"] - p["start"] < (1080 + quips.MAX_WIDTH) / quips.SPEED]
        assert len(visible) < 18
        assert c["text"] not in {p["text"] for p in visible}
        for p in visible:
            if p["top"] == c["top"]:
                assert (c["start"] - p["start"]) * quips.SPEED > quips.MAX_WIDTH + 50


def test_chinese_reactions_use_return_counts_without_post_text(w):
    w.ok("new", "Private")
    e = store.Ensemble(w.dir)
    tasks = [dict(id=f"E-{i}", state="accepted") for i in range(1, 19)]
    data = {"tasks": tasks + [dict(id="E-19", state="dropped")]}
    for seq in range(1, 3):
        e.append_post(dict(seq=seq, task="E-9", kind="return", text="Private reason"))
    staff = play.staff(e, data)
    with messages.using_language("zh"):
        _, lines = quips.captions(e, data, staff, False, False)
    by_note = dict(lines)
    assert "前排" in by_note[0] and "下次一定" in by_note[2]
    assert by_note[6] == "前方高能" and "退回2次" in by_note[8]
    # E-9 收住第一句，是四分音符，所以紧接着的 E-10 也有一条
    assert by_note[9] == "卡点狂魔实锤" and by_note[17] == "完结撒花！"
    assert "Private" not in str(lines)
    _, frames, _ = share.render(staff, "", "", scrolling=True)
    comments = share.comments(frames, lines)
    assert [c["text"] for c in comments if c["fixed"]] == ["前方高能", "完结撒花！"]
    assert len({c["tint"] for c in comments}) > 1
    with messages.using_language("en"):
        _, english = quips.captions(e, data, staff, False, False)
    assert all(text.isascii() for _, text in english)
    assert not any(c["fixed"] for c in share.comments(frames, english))


def test_highlights_do_not_overlap_the_finale():
    frames = [{"start": 0}, {"start": 1}]
    comments = share.comments(frames, [(0, "前方高能"), (1, "完结撒花！")])
    assert [c["fixed"] for c in comments] == [False, True]


def missing_captions(w):
    w.start("Private")
    w.ok("task", "Secret")
    e = store.Ensemble(w.dir)
    data = e.tasks()
    data["tasks"][0]["state"] = "accepted"
    e.save_tasks(data)
    return e


def test_share_request_delivered_once_and_result_revealed(w, monkeypatch):
    import shlex
    from types import SimpleNamespace
    from ensemble import delivery
    from ensemble.hc import Hc

    e = missing_captions(w)
    w.set_status("t1", "idle", turn=1)
    real_run = subprocess.run
    reveals = []

    def run(args, **kwargs):
        if args[0] == "open":
            reveals.append(args)
            return
        return real_run(args, **kwargs)

    def respond(_):
        post = w.board()[-1]
        assert post["kind"] == "share_request" and post["mentions"] == ["conductor"]
        assert "Secret" not in post["text"] and "Private" not in post["text"]
        assert "quips: 1" in post["text"] and "title: yes" in post["text"]
        delivery.Delivery(e, Hc(), recheck=0).deliver_once()
        assert w.calls("send")[-1]["argv"][-2] == "t1"
        code, _, err = w.ens("share", "-e", e.id, "--ask", "-o", "other.mp4", term=None)
        assert code == 1 and "上一次" in err
        assert "share_request" in w.ok("read")
        w.ok("quip", "-", stdin="title\t小夜曲\nE-1\t妙啊")
        args = shlex.split(re.search(r"run `(ens quip [^`]+)`", post["text"])[1])
        assert args[:5] == ["ens", "quip", "-e", e.id, "--done"]
        assert len(args) == 6
        assert str(w.workdir) not in post["text"] and str(e.path) not in post["text"]
        assert w.ens(*args[1:], term=None)[0] == 1
        assert w.ens(*args[1:], "title", "Extra")[0] == 1
        w.ok(*args[1:])
        assert not (w.workdir / "my music.svg").exists()
        assert (e.path / "conductor-activity").exists()

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(share, "time", SimpleNamespace(monotonic=lambda: 0, sleep=respond))
    monkeypatch.setattr(share.shutil, "which", lambda name: None)
    path = w.workdir / "my music.mp4"
    code, _, err = w.ens("share", "-e", e.id, "--ask", "--instrument", "piano",
                         "--reveal", "-o", path, term=None)
    assert code == 0 and "SVG" in err
    requests = [p for p in w.board() if p.get("kind") == "share_request"]
    assert len(requests) == 1
    args = shlex.split(re.search(r"run `(ens quip [^`]+)`", requests[0]["text"])[1])
    assert "已过期" in w.ens(*args[1:])[2]
    assert "小夜曲" in path.with_suffix(".svg").read_text()
    assert reveals == [["open", "-R", str(path.with_suffix(".svg")), str(path.with_suffix(".mid"))]]
    assert not list(w.dir.glob("share-*"))


@pytest.mark.parametrize("reason", ["ended", "gone", "timeout", "offline_while_waiting"])
def test_ask_falls_back_without_hanging(w, monkeypatch, reason):
    from types import SimpleNamespace
    e = missing_captions(w)
    if reason == "ended":
        e.save_meta({**e.meta(), "ended": True})
    if reason == "gone":
        w.hc_edit(lambda state: state["terminals"].clear())
    if reason == "timeout":
        monkeypatch.setattr(share, "_WAIT", 0)
    if reason == "offline_while_waiting":
        clock = iter([0, 0, 6, 6])
        monkeypatch.setattr(share, "time", SimpleNamespace(monotonic=lambda: next(clock)))
        online = iter([True, False])
        monkeypatch.setattr(share, "_online", lambda e: next(online))
    code, _, err = w.ens("share", "-e", e.id, "--ask", "-o", "a.svg", term=None)
    assert code == 0 and "内置" in err
    assert (w.workdir / "a.svg").exists()
    assert bool(w.board()) == (reason in ("timeout", "offline_while_waiting"))
    assert not list(w.dir.glob("share-*"))


def test_conductor_direct_external_hint_and_complete_or_hidden_skip_requests(w, monkeypatch):
    from ensemble import conductor_activity
    e = missing_captions(w)
    monkeypatch.setattr(share.shutil, "which", lambda name: None)
    before = conductor_activity.snapshot(e)
    assert w.ens("share", "--ask", "-o", "direct.svg")[2] == ""
    assert conductor_activity.snapshot(e) != before
    code, _, err = w.ens("share", "-e", e.id, "-o", "outside.mp4", term=None)
    assert code == 0 and "--ask" in err and "1 条" in err
    w.ok("share", "-e", e.id, "--ask", "--no-title", "--no-danmaku", "-o", "hidden.mp4", term=None)
    before = conductor_activity.snapshot(e)
    w.ok("quip", "-", stdin="title\t小夜曲\nE-1\t妙啊")
    assert conductor_activity.snapshot(e) != before
    w.ok("share", "-e", e.id, "--ask", "-o", "complete.mp4", term=None)
    assert not w.board()


def test_cheers_are_not_ids_and_all_templates_pass_the_check():
    for group in quips._LINES.values():
        for pair in group:
            for text in pair:
                assert quips.check(text, set()) is None, text
    for text in ("散场了还能返场，233333", "233", "23333333333", "666666666", "８８８８８８", "前排！火钳刘明",
                 "前方高能", "完结撒花！", "第51个音符打卡", "跳过的7个？下次一定", "好家伙，退回2次的名场面"):
        assert quips.check(text, set()) is None, text
    for text in ("123456", "12333333", "6666667", "8888880", "E-233333", "#666666", "f2333333",
                 "88888888aa", "abc666666", "t666666", "123-666666", "deadbeef"):
        assert quips.check(text, set()) in ("id", "terminal"), text


def test_batch_reports_every_result_and_preserves_previous_values(w):
    e = missing_captions(w)
    assert w.ok("quip", "-", stdin="title\t开场啦\nE-1\t散场了还能返场，233333").strip() == "已保存 2 条，拒绝 0 条。"
    code, _, err = w.ens("quip", "-", stdin="E-1\t123456\ntitle\t66666666\nE-2\t无效\nE-1\t")
    assert code == 1 and "E-2" in err and "第 4 行 E-1" in err
    assert err.endswith("已保存 1 条，拒绝 3 条。\n")
    assert e.tasks()["share_title"] == "66666666"
    assert w.tasks()["E-1"]["quip"] == "散场了还能返场，233333"
    assert "已保存 0 条，拒绝 0 条" in w.ok("quip", "-", stdin="")


def test_caller_sees_actual_template_count_from_render_snapshot(w, monkeypatch):
    import shlex
    from types import SimpleNamespace

    e = missing_captions(w)
    tasks = [{"id": f"E-{i}", "state": "accepted"} for i in range(1, 6)]
    e.save_tasks({"tasks": tasks})

    ready = False

    def respond(_):
        nonlocal ready
        post = w.board()[-1]
        args = shlex.split(re.search(r"run `(ens quip [^`]+)`", post["text"])[1])
        assert w.ens("quip", "-", stdin="title\t新曲\nE-1\t妙啊\nE-3\t/tmp/private")[0] == 1
        w.ok(*args[1:])
        ready = True

    def movie(folder, staff, title, subtitle, instrument, lines):
        assert ready and instrument == "piano"
        assert title == "新曲" and len(lines) == 3 and lines[0][1] == "妙啊"
        w.ok("quip", "E-3", "好耶")  # Saved after the caller took its render snapshot.
        (folder / "share.mp4").write_bytes(b"video")

    monkeypatch.setattr(share, "time", SimpleNamespace(monotonic=lambda: 0, sleep=respond))
    monkeypatch.setattr(share, "movie", movie)
    monkeypatch.setattr(share.sys, "platform", "darwin")
    monkeypatch.setattr(share.shutil, "which", lambda name: name)
    code, _, err = w.ens("share", "-e", e.id, "--ask", "--instrument", "piano",
                         "-o", "result.mp4", term=None)
    assert code == 0 and "共 3 条弹幕，其中 2 条用了内置文案" in err
    assert not list(w.dir.glob("share-*"))
    assert (w.workdir / "result.mp4").read_bytes() == b"video"


@pytest.mark.parametrize("sandbox", [True, False])
def test_share_abort_explains_fallback_and_retry(w, monkeypatch, sandbox):
    w.ok("new", "Title", "--lang", "en")
    w.ok("task", "Task")
    if sandbox:
        monkeypatch.setenv("CODEX_SANDBOX", "seatbelt")
    else:
        monkeypatch.delenv("CODEX_SANDBOX", raising=False)

    def abort(*args):
        raise subprocess.CalledProcessError(-6, ["swift"], stderr=b"AVAudioUnitSampler init")

    monkeypatch.setattr(share, "movie", abort)
    monkeypatch.setattr(share.sys, "platform", "darwin")
    monkeypatch.setattr(share.shutil, "which", lambda name: name)
    code, _, err = w.ens("share", "-o", "result.mp4")
    assert code == 0 and "Saved SVG and MIDI instead" in err
    assert "your own terminal" in err and "Share on the board" in err
    assert ("Codex sandbox" if sandbox else "SIGABRT") in err
    assert (w.workdir / "result.svg").exists() and (w.workdir / "result.mid").exists()
    assert not (w.workdir / "result.mp4").exists()


def test_member_words_in_quips(w):
    w.start()
    w.ok("task", "Secret")
    for name in ("stage", "note", "note_2"):
        w.add(name)
    for key in ("cover", "E-1"):
        w.ok("quip", key, "One note on stage")
        code, _, err = w.ens("quip", key, "On stage with NOTE_2")
        assert code == 1 and "note_2" in err
