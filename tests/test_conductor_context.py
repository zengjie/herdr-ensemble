"""指挥自己的对话越线：场记提醒指挥两次（第一道线、硬线），看板在硬线给用户一行和换班面板；和长跑提醒不重复。

会话文件都是测试自己造的；测量走真实的投递进程代码（delivery.check_context）。
"""
import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from ensemble import carryover, context, delivery, pace, settings, store
from ensemble.hc import Hc

from test_context import assistant, catalog, claude_session, home, write  # noqa: F401


def conductor_posts(w):
    return [p for p in w.board() if p.get("kind") == "conductor_context"]


@pytest.fixture
def claude_conductor(w, home, monkeypatch):  # noqa: F811
    """一位 claude 指挥（1M 窗口：第一道线 60% 即 600k，硬线 70% 即 700k），返回往它会话里加一次调用的函数。
    这个文件测自动换班关着时的做法；开着时见 test_autoshift.py。"""
    for name in ("ENSEMBLE_CONTEXT_LIMIT", "ENSEMBLE_CONDUCTOR_FIRST_SHARE", "ENSEMBLE_CONDUCTOR_HARD_SHARE"):
        monkeypatch.delenv(name, raising=False)
    w.start()
    settings.set_option(store.Ensemble(w.dir), settings.ENSEMBLE, "auto_shift", "false")
    cterm = w.members()["conductor"]["terminal"]
    sid = str(uuid.uuid4())
    catalog(home, {"claude-test": 1_000_000})
    w.hc_edit(lambda st: st["terminals"][cterm].update(foreground={"pid": 777, "argv": ["claude"]}))
    write(home / ".claude" / "sessions" / "777.json", [json.dumps({"pid": 777, "sessionId": sid})])
    calls = []

    def call(tokens):
        calls.append(assistant(f"m{len(calls)}", (1, tokens - 1, 0)))
        claude_session(home, sid, calls)

    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    clock = iter(range(0, 10**9, 10**5))
    return call, lambda: d.check_context(next(clock))


def test_conductor_gets_one_notice_per_line_and_lines_rearm_after_compaction(w, claude_conductor):
    call, measure = claude_conductor
    call(550_000)
    measure()
    entry = json.loads((w.dir / "context.json").read_text())["conductor"]
    assert (entry["conductor_first"], entry["limit_hard"]) == (600_000, 700_000)
    assert not conductor_posts(w)
    call(650_000)
    measure()
    measure()  # 没变化：不再发
    [first] = conductor_posts(w)
    assert first["which"] == 1 and first["mentions"] == ["conductor"] and first["share"] == 65
    text = first["text"]
    assert text.startswith("@conductor [context] ") and "65% of its 1.0M window" in text
    assert "ens handoff-note <path>" in text and "have not recorded a handoff note" in text
    assert "ens does not change shifts by itself" in text and "reaches 700k" in text
    call(720_000)
    measure()
    measure()
    second = conductor_posts(w)[1]
    assert len(conductor_posts(w)) == 2 and second["which"] == 2
    assert "last notice" in second["text"] and "does not wait for the note" in second["text"]
    # 压缩回到线以下：两道线都重新算，再越过还会提醒
    call(120_000)
    measure()
    entry = json.loads((w.dir / "context.json").read_text())["conductor"]
    assert not entry["reminded"] and not entry["reminded_hard"]
    call(710_000)
    measure()
    assert [p["which"] for p in conductor_posts(w)] == [1, 2, 2]  # 一下跨过两道线：只发硬线那条


def test_notice_names_the_recorded_handoff_note_and_its_age(w, claude_conductor):
    call, measure = claude_conductor
    note = w.workdir / "note.md"
    note.write_text("goal\n")
    w.ok("handoff-note", str(note))
    w.ok("post", "@conductor 后来的事")
    call(650_000)
    measure()
    text = conductor_posts(w)[0]["text"]
    assert str(note.resolve()) in text and "2 posts came after it"  # 登记说明那条帖子也算 in text


def test_long_run_and_context_notice_do_not_both_nag(w, claude_conductor, monkeypatch):
    call, measure = claude_conductor
    e = store.Ensemble(w.dir)
    now = time.time()
    # 长跑提醒刚发过：第一道线记作提醒过，不再发同样的话
    assert pace.check_long_run(e, now + 13 * 3600)
    assert "conversation is at" not in e.posts()[-1]["text"]  # 还没量过指挥：不写百分比
    call(650_000)
    measure()
    assert not conductor_posts(w)
    assert json.loads((w.dir / "context.json").read_text())["conductor"]["reminded"]
    # 硬线照发
    call(720_000)
    measure()
    assert [p["which"] for p in conductor_posts(w)] == [2]
    # 上下文提醒发过：长跑提醒等 12 小时（这里让长跑一直到点，只看间隔）
    monkeypatch.setenv("ENSEMBLE_LONG_RUN_HOURS", "0")
    assert not pace.check_long_run(e, time.time() + 60)
    assert pace.check_long_run(e, time.time() + 13 * 3600)
    assert "Your own conversation is at" not in e.posts()[-1]["text"]  # 测量是 13 小时以前的：不写


def test_long_run_text_names_the_measured_share(w, claude_conductor):
    call, measure = claude_conductor
    call(300_000)
    measure()
    e = store.Ensemble(w.dir)
    assert pace.check_long_run(e, time.time() + 60) is False  # 刚开场：不到 12 小时
    assert pace._conductor_share(e, time.time()) == 30
    assert "Your own conversation is at 30% of its window." in pace.long_run_text(13 * 3600, 5, 30)


def test_a_shift_change_starts_the_long_run_count_again(w):
    w.start()
    e = store.Ensemble(w.dir)
    with e.lock():
        from ensemble import ops

        meta = e.meta()
        ops.next_shift(e, e.members(), meta, "shift_refresh")
        e.save_meta(meta)
    start, accepted = pace.conductor_span(e, e.posts())
    assert abs(start - time.time()) < 60 and accepted == 0


def test_carry_over_says_when_there_is_no_note_and_how_old_the_note_is(w):
    w.start()
    e = store.Ensemble(w.dir)
    assert "没有登记过" in carryover.summary(e) and "换班照样进行" in carryover.summary(e)
    note = w.workdir / "note.md"
    note.write_text("goal\n")
    w.ok("handoff-note", str(note))
    w.ok("post", "@conductor 一条")
    w.ok("post", "@conductor 两条")
    out = carryover.summary(e)
    assert "没有登记过" not in out and "之后看板上又有 3 条帖子" in out


def test_without_a_window_the_conductor_lines_fall_back_to_the_member_lines():
    assert context.conductor_lines({"limit": 120_000, "limit2": 250_000, "window": None}) == (120_000, 250_000)
    assert context.conductor_lines({"agent": "agy", "window": 512_000}) == (307_200, 435_200)
    assert context.conductor_lines({"agent": "codex", "window": 475_000}) == (285_000, 403_750)


def test_board_shows_the_user_a_shift_line_at_the_hard_line(w, claude_conductor):
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    call, measure = claude_conductor
    call(650_000)
    measure()
    members = json.loads((w.dir / "members.json").read_text())["members"]
    script = Path(__file__).with_name("mod_ctxline.cjs")
    out = subprocess.run(["node", script, w.dir / "context.json", json.dumps(members), "below"],
                         check=True, timeout=10, stdout=subprocess.PIPE, text=True).stdout
    assert "no line" in out
    call(720_000)
    measure()
    out = subprocess.run(["node", script, w.dir / "context.json", json.dumps(members), "over"],
                         check=True, timeout=10, stdout=subprocess.PIPE, text=True).stdout
    assert "line: 指挥的对话已到窗口的 72%，该换班了" in out
