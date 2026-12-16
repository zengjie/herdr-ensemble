import hashlib
import json
import re
import shlex
import subprocess
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from ensemble import play, quips, share, soundtrack, store


@pytest.fixture
def score(w, monkeypatch):
    w.ok("new", "Private title")
    w.ok("task", "Secret task")
    w.ok("quip", "title", "Private encore")
    w.ok("quip", "E-1", "Private caption")
    log = w.workdir / "calls"
    executable = w.workdir / "provider"
    executable.write_text(f"#!{sys.executable}\n" + """
import json, os, sys, wave
from pathlib import Path
args = sys.argv[1:]
cmd = args[0]
with open(os.environ['CALLS'], 'a') as log:
    print(json.dumps(args), file=log)
fail = os.environ.get('FAIL')
if fail == cmd:
    print("first detail", file=sys.stderr)
    print("last error", file=sys.stderr)
    print('{"task_id":"pending42"}')
    sys.exit(8)
if fail == 'login':
    sys.exit(3)
if fail == 'budget' and cmd == 'music':
    sys.exit(4)
if cmd == 'estimate':
    print(json.dumps(dict(cost=.05, currency='USD', seconds=60)))
elif cmd == 'music':
    assert list(Path('.').iterdir()) == [Path('melody.wav')]
    assert Path(args[2]).read_bytes().endswith(b'pcm!')
    print('{"token":"abc"}')
elif cmd == 'cover':
    print('{"token":"def"}')
elif cmd == 'resume':
    if args[1] == 'abc':
        for i in (1,2):
            with wave.open(str(i)+'.wav', 'wb') as out:
                out.setparams((2, 2, 100, 0, 'NONE', ''))
                out.writeframes(bytes(4 if fail=='short' else 4000))
    else:
        Path('cover').write_bytes(b'image')
    print('{}')
else:
    sys.exit(2)
""")
    executable.chmod(0o755)
    monkeypatch.setenv("CALLS", str(log))
    monkeypatch.delenv("ENSEMBLE_SCORE_PROVIDER", raising=False)
    (w.root / "score-provider").write_text(str(executable))
    monkeypatch.setattr(share.sys, "platform", "darwin")
    monkeypatch.setattr(share.shutil, "which", lambda name: name)

    def swift(folder, instrument, *mode):
        if mode == ("wav",):
            with wave.open(str(folder / "render.wav"), "wb") as out:
                out.setparams((2, 2, 44100, 0, "NONE", ""))
                out.writeframes(b"pcm!")
            with (folder / "render.wav").open("ab") as out:
                out.write(b"Private metadata")
        elif mode:
            assert mode[-1] == "cover" and (folder / "cover").exists()
            assert (folder / "take.wav").is_file()
            svg = (folder / "0.svg").read_text()
            assert re.search(r"\d+ 个音", svg) and any(style in svg for style in ("室内乐", "配乐", "Lo-fi"))
            assert "钢琴" not in svg and "竖琴" not in svg
            assert json.loads((folder / "comments.json").read_text()) == []
            (folder / "share.mp4").write_text(folder.name)
        else:
            (folder / "share.mp4").write_bytes(b"plain")

    monkeypatch.setattr(share, "swift", swift)
    return lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_paid_share_and_reuse(w, score):
    args = ("share", "--score", "--yes")
    w.ok("quip", "cover", "Open door")
    code, out, err = w.ens(*args, "-o", "music.mp4")
    assert code == 0 and "0.05 USD" in err and "melody.wav" in err
    assert out.splitlines() == [str(w.workdir / f"music-{i}.mp4") for i in (1, 2)]
    assert [(w.workdir / f"music-{i}.mp4").read_text() for i in (1, 2)] == ["1", "2"]
    calls = score()
    assert calls == [
        ["estimate"],
        ["music", "--audio", "melody.wav", "--style", "chamber", "--prompt",
         soundtrack.STYLES["chamber"] + " No singing, humming or spoken words."],
        ["resume", "abc", "--kind", "music"],
        ["cover", "--prompt", "Open door " + soundtrack.ART["chamber"], "--size", "1280x720"],
        ["resume", "def", "--kind", "cover"],
    ]
    assert not any(key in str(calls) for key in (w.dir.name, "Private", "Secret", "E-1", "music.mp4"))
    w.ok("quip", "title", "Another encore")
    w.ok(*args, "--take", "2", "-o", "second")
    assert score() == calls
    w.ok("quip", "-", stdin="cover\tA glowing bell")
    w.ok(*args, "-o", "newart")
    assert score()[5] == ["estimate", "--cover-only"]
    w.ok(*args, "--take", "1", "--score-refresh", "-o", "fresh")
    w.ok(*args, "--instrument", "piano", "-o", "piano")
    w.ok("share", "--score-prompt", "Quiet jazz", "--yes", "-o", "custom")
    music = [c for c in score() if c[0] == "music"]
    assert len(music) == 4 and "Quiet jazz" in music[-1][-1] and "No singing" in music[-1][-1]


def test_changed_tune_does_not_reuse_the_old_soundtrack(w, score):
    for title in "abcde":
        w.ok("task", title)
    args = ("share", "--score", "--yes")
    w.ok(*args, "-o", "first")
    e = store.Ensemble(w.dir)
    before = play.notes(e)
    with e.lock():  # E-3 通过了：全音符变成按用时的短音，曲调变了
        data = e.tasks()
        data["tasks"][2]["state"] = "accepted"
        e.save_tasks(data)
    assert play.notes(e) != before
    w.ok(*args, "-o", "second")
    assert len([c for c in score() if c[0] == "music"]) == 2
    assert len(list((w.dir / "scores").iterdir())) == 2


def test_old_score_cache_survives_provider_move_after_migration(w, score):
    args = ("share", "--score", "--yes", "-o", "music")
    w.ok(*args)
    calls = score()
    cache, = (w.dir / "scores").iterdir()
    setting = w.root / "score-provider"
    provider = Path(setting.read_text())
    e = store.Ensemble(w.dir)
    midi = play.midi(play.score(play.staff(e)), play.chosen_instrument())
    prompt = soundtrack.STYLES["chamber"] + " No singing, humming or spoken words."
    legacy_key = hashlib.sha256(midi + str(provider).encode() + b"\0" + prompt.encode()).hexdigest()
    legacy = cache.rename(cache.with_name(legacy_key))
    w.ok(*args)
    assert cache.is_dir() and not legacy.exists() and score() == calls

    moved = provider.rename(provider.with_name("renamed-provider"))
    setting.write_text(str(moved))
    w.ok(*args)
    assert score() == calls


def test_scored_share_preserves_old_takes_through_rendering(w, score, monkeypatch):
    destinations = [w.workdir / f"music-{i}.mp4" for i in (1, 2)]
    for dest in destinations:
        dest.write_bytes(b"old")
    swift = share.swift

    def check_old_takes(folder, instrument, *mode):
        assert [dest.read_bytes() for dest in destinations] == [b"old", b"old"]
        swift(folder, instrument, *mode)

    monkeypatch.setattr(share, "swift", check_old_takes)
    w.ok("share", "--score", "--yes", "-o", "music")
    assert [dest.read_bytes() for dest in destinations] == [b"1", b"2"]
    assert list(w.workdir.glob(".ensemble-share-*")) == []


def test_daily_motif_and_handoff(w, score, monkeypatch):
    e = store.Ensemble(w.dir)
    for text in ("hidden.txt", "A"*201, "琴"*81, "E-99", "t12"):
        assert w.ens("quip", "cover", text)[0] == 1
    w.ok("quip", "cover", "琴"*80)
    data = e.tasks()
    assert quips.motif(e, data) == "琴"*80
    data["cover_date"] = "1999-01-01"
    e.save_tasks(data)
    assert not quips.motif(e, data)

    def respond(_):
        text = w.board()[-1]["text"]
        assert "ens quip cover" in text
        w.ok("quip", "cover", "A silver bell")
        w.ok(*shlex.split(re.search(r"run `(ens quip [^`]+)`", text)[1])[1:])

    monkeypatch.setattr(share, "_online", lambda e: True)
    # subprocess.wait 也会调用 time.sleep，只有分享流程的等待才应触发交接。
    monkeypatch.setattr(share, "time", SimpleNamespace(monotonic=time.monotonic, sleep=respond))
    w.ok("share", "-e", e.id, "--score", "lofi", "--yes", "--ask", term=None)
    assert score()[3][2].startswith("A silver bell ")


def test_score_consent(w, score):
    w.ok("share", "-o", "plain")
    assert w.ens("share", "--score", "lofi", stdin="")[0] == 1
    assert w.ens("share", "--take", "1")[0] == 1
    assert w.ens("share", "--score", "lofi", "--yes", "-o", "sheet.svg")[0] == 1
    assert not score()


def test_score_availability_only_requests_an_estimate(w, score, monkeypatch):
    def availability():
        return json.loads(w.ok("share", "--score-available", term=None))

    setting = w.root / "score-provider"
    command = setting.read_text()
    expected = {"available": True, "cost": .05, "currency": "USD", "seconds": 60}
    assert availability() == expected
    setting.unlink()
    assert availability() == {"available": False}
    monkeypatch.setenv("ENSEMBLE_SCORE_PROVIDER", command)
    assert availability() == expected
    monkeypatch.setenv("FAIL", "estimate")
    assert availability() == {"available": True}
    assert score() == [["estimate"]] * 3
    assert list(w.dir.glob("score-*.log")) == []


def test_scored_share_ignores_missing_quips_and_reveals_first_take(w, score, monkeypatch):
    e = store.Ensemble(w.dir)
    data = e.tasks()
    task = data["tasks"][0]
    task["state"] = "accepted"
    del task["quip"]
    e.save_tasks(data)
    w.ok("quip", "cover", "A glowing bell")
    assert list(quips.missing(e, e.tasks())) == ["E-1"]
    monkeypatch.setattr(share, "_online", lambda _: True)
    monkeypatch.setattr(share, "_WAIT", 0)
    run = subprocess.run
    reveals = []

    def fake_open(args, **kwargs):
        if args[0] == "open":
            reveals.append(args)
            return
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_open)
    out = w.ok("share", "-e", e.id, "--score", "--yes", "--ask", "--reveal", "-o", "board.mp4", term=None)
    takes = [w.workdir / f"board-{i}.mp4" for i in (1, 2)]
    assert out.splitlines() == [str(path) for path in takes]
    assert [path.read_text() for path in takes] == ["1", "2"]
    assert not any(post.get("kind") == "share_request" for post in w.board())
    assert reveals == [["open", "-R", str(takes[0])]]


@pytest.mark.parametrize("failure, reason", [
    ("missing", "score-provider"), ("login", "登录"), ("budget", "预算"), ("music", "music"),
    ("cover", "cover"), ("resume", "resume"), ("timeout", "超时"), ("short", "短"),
])
def test_score_fallback(w, score, monkeypatch, failure, reason):
    args = ("share", "--score", "--yes")
    with monkeypatch.context() as m:
        m.setenv("FAIL", failure)
        if failure == "missing":
            m.setenv("ENSEMBLE_SCORE_PROVIDER", "")
        if failure == "timeout":
            run = subprocess.run

            def timeout(argv, **kw):
                if argv[1:2] == ["resume"]:
                    raise subprocess.TimeoutExpired(argv, 300)
                return run(argv, **kw)

            m.setattr(soundtrack.subprocess, "run", timeout)
        code, _, err = w.ens(*args, "-o", "fallback")
    assert code == 0 and reason in err
    assert (w.workdir / "fallback.mp4").read_bytes() == b"plain"
    if failure in ("music", "resume", "cover", "timeout"):
        log, = w.dir.glob("score-*.log")
        assert str(log) in err
        assert ("abc" if failure in ("resume", "timeout") else "pending42") in err
        if failure != "timeout":
            assert "first detail" not in err and "last error" in err
            assert "first detail" in log.read_text() and "pending42" in log.read_text()
    if failure in ("resume", "timeout"):
        w.ok(*args, "-o", "fallback")
        assert (w.workdir / "fallback-2.mp4").read_bytes() == b"2"
        assert len([c for c in score() if c[0] == "music"]) == 1
