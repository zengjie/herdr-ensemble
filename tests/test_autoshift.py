"""指挥自动换班（autoshift.py）：到硬线时请指挥登记交接说明，在安全的时刻自己换班，换成了一条帖子，
没换成重试一次再告诉用户；关着时硬线提醒按 15、30、60… 分钟重复。

会话文件、hc 都是假的；测量走真实的投递进程代码（delivery.check_context），换班走真实的 refresh.step。
"""
import json
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from ensemble import autoshift, carryover, context, delivery, refresh, settings, store
from ensemble.hc import Hc

from test_context import assistant, catalog, claude_session, home, write  # noqa: F401


@pytest.fixture
def conductor(w, home, monkeypatch):  # noqa: F811
    """claude 指挥，1M 窗口：硬线 70%（700k），截止 72%（720k）。返回 (加一次调用, 量一次, Ensemble)。"""
    for name in ("ENSEMBLE_CONTEXT_LIMIT", "ENSEMBLE_CONDUCTOR_FIRST_SHARE", "ENSEMBLE_CONDUCTOR_HARD_SHARE"):
        monkeypatch.delenv(name, raising=False)
    w.ok("new", "测试合奏", "--lang", "zh")
    e = store.Ensemble(w.dir)
    cterm = w.members()["conductor"]["terminal"]
    sid = str(uuid.uuid4())
    catalog(home, {"claude-test": 1_000_000})
    w.hc_edit(lambda st: st["terminals"][cterm].update(foreground={"pid": 777, "argv": ["claude"]}))
    write(home / ".claude" / "sessions" / "777.json", [json.dumps({"pid": 777, "sessionId": sid})])
    monkeypatch.setattr(autoshift, "_ens_running", lambda info: False)
    calls = []

    def call(tokens):
        calls.append(assistant(f"m{len(calls)}", (1, tokens - 1, 0)))
        claude_session(home, sid, calls)

    d = delivery.Delivery(e, Hc())
    clock = iter(range(0, 10**9, 10**5))
    return call, lambda: d.check_context(next(clock)), e


def ctx_posts(e):
    return [p for p in e.posts() if p.get("kind") == "conductor_context"]


def step(w, e, now, **status):
    if status:
        w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "claude-code", **status}))
    hc = Hc()
    return autoshift.step(e, hc, "t1", hc.get("t1"), now=now)


def rstep(w, e, **changes):
    if changes:
        w.hc_edit(lambda s: s["terminals"]["t1"].update(changes))
    hc = Hc()
    return refresh.step(e, hc, "t1", hc.get("t1"), sleep=lambda _: None)


def sent(w):
    return [c["argv"][3] for c in w.calls("send") if c["argv"][2] == "t1"]


def board_line(w, mode, meta):
    script = Path(__file__).with_name("mod_ctxline.cjs")
    members = json.loads((w.dir / "members.json").read_text())["members"]
    return subprocess.run(["node", script, w.dir / "context.json", json.dumps(members), mode, json.dumps(meta)],
                          check=True, timeout=10, stdout=subprocess.PIPE, text=True).stdout


def test_hard_line_asks_for_the_note_and_shifts_at_a_safe_moment(w, conductor):
    call, measure, e = conductor
    dev = w.add("dev", workspace="inherit")
    w.ok("read", term=dev)
    w.ok("post", "--task", "E-1", "@conductor [done] 做完了", term=dev)
    call(710_000)
    measure()
    [notice] = ctx_posts(e)
    assert notice["which"] == 2 and notice["auto"] and "Automatic shift change is on" in notice["text"]
    assert "within 5 minutes" in notice["text"].lower() or "Within 5 minutes" in notice["text"]
    rec = e.meta()["auto_shift"]
    assert rec["state"] == "waiting" and rec["share"] == 71 and rec["deadline_tokens"] == 720_000
    since = rec["since"]
    # 指挥在工作、还没写交接说明：不动
    assert step(w, e, since + 30) is None
    # 写了交接说明，但这一回合还没结束：仍不动
    note = w.workdir / "note.md"
    note.write_text("goal\n")
    w.ok("handoff-note", str(note))
    assert step(w, e, time.time() + 30, state="working") is None
    # 回合结束：排上换班，refresh 打 /clear 和第一条消息
    assert step(w, e, time.time() + 40, state="idle") == "requested"
    assert e.meta()["conductor_reset"]["auto"]["note"] == "fresh"
    assert rstep(w, e) == "done"
    clear, first = sent(w)
    assert clear == "/clear"
    assert "This shift change was automatic" in first and "71%" in first
    assert "Done posts waiting for your acceptance: #" in first and "(E-1, dev" in first
    assert str(note.resolve()) in first
    assert step(w, e, time.time() + 50) == "done"
    shifts = [p for p in e.posts() if p.get("kind") == "conductor_shift"]
    assert len(shifts) == 1 and shifts[0]["auto"]
    assert shifts[0]["text"] == "指挥换班：第 1 班交给第 2 班（自动换班：对话到了窗口的 71%，交接说明是换班前 1 分钟写的）"
    assert not [p for p in e.posts() if p.get("kind", "").startswith(("auto_shift", "conductor_reset_failed"))]


def test_board_hides_the_shift_line_while_the_scribe_handles_it(w, conductor):
    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    call, measure, e = conductor
    call(710_000)
    measure()
    rec = e.meta()["auto_shift"]
    assert "no line" in board_line(w, "below", {"auto_shift": rec})
    failed = {**rec, "state": "failed"}
    assert "line: 自动换班没换成，指挥的对话已到 71%" in board_line(w, "over", {"auto_shift": failed})
    other = {**rec, "path": "/another/conversation"}  # 记录对的是别的对话：照常画手动那一行
    assert "line: 指挥的对话已到窗口的 71%，该换班了" in board_line(w, "over", {"auto_shift": other})


def test_without_a_note_it_waits_five_minutes_then_shifts_with_the_old_note(w, conductor):
    call, measure, e = conductor
    note = w.workdir / "note.md"
    note.write_text("old\n")
    w.ok("handoff-note", str(note))
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    assert step(w, e, since + 60, state="idle") is None
    assert step(w, e, since + autoshift.NOTE_WAIT + 1, state="idle") == "requested"
    assert e.meta()["conductor_reset"]["auto"]["note"] == "old"
    assert rstep(w, e) == "done" and step(w, e, since + 400) == "done"
    shift = [p for p in e.posts() if p.get("kind") == "conductor_shift"][-1]
    assert "没有新写交接说明，交出的是" in shift["text"]


def test_deadline_shifts_even_while_an_ens_command_runs(w, conductor, monkeypatch):
    call, measure, e = conductor
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    monkeypatch.setattr(autoshift, "_ens_running", lambda info: True)  # 例如 ens land 还在跑
    assert step(w, e, since + autoshift.NOTE_WAIT + 1, state="idle") is None
    assert step(w, e, since + autoshift.DEADLINE + 1, state="working") == "requested"
    assert e.meta()["auto_shift"]["late"] is True
    # refresh 仍等这一回合结束才打字
    assert rstep(w, e) is None and sent(w) == []


def test_failed_shift_is_retried_once_then_shown_to_the_user(w, conductor):
    call, measure, e = conductor
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    w.hc_edit(lambda s: s.update(send_unstarted={"t1": 4}))
    assert step(w, e, since + autoshift.NOTE_WAIT + 1, state="idle") == "requested"
    assert rstep(w, e) == "sent"
    with e.lock():
        meta = e.meta()
        meta["conductor_reset"]["sent_at"] -= refresh.CONFIRM_SECONDS + 1
        e.save_meta(meta)
    assert rstep(w, e) == "failed"
    assert not [p for p in e.posts() if p.get("kind") == "conductor_reset_failed"]  # 第一次不打扰用户
    now = since + 400
    assert step(w, e, now) == "retry"
    assert step(w, e, now + 10) is None  # 等一分钟
    assert step(w, e, now + autoshift.RETRY_AFTER + 1, state="idle") == "requested"
    assert rstep(w, e) == "sent"
    with e.lock():
        meta = e.meta()
        meta["conductor_reset"]["sent_at"] -= refresh.CONFIRM_SECONDS + 1
        e.save_meta(meta)
    assert rstep(w, e) == "failed"
    assert step(w, e, now + 200) == "failed"
    [post] = [p for p in e.posts() if p.get("kind") == "auto_shift_failed"]
    assert post["mentions"] == [] and "自动换班试了两次都没换成" in post["text"]
    assert e.meta()["auto_shift"]["state"] == "failed"
    assert not [p for p in e.posts() if p.get("kind") == "conductor_shift"]


def test_terminal_that_cannot_shift_says_so_once(w, conductor):
    call, measure, e = conductor
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "aider", "state": "working"}))
    call(710_000)
    measure()
    measure()
    [post] = [p for p in e.posts() if p.get("kind") == "auto_shift_impossible"]
    assert "(aider)" in post["text"] or "（aider）" in post["text"]
    assert e.meta()["auto_shift"]["state"] == "impossible"
    assert [p["which"] for p in ctx_posts(e)] == [2] and "last notice" in ctx_posts(e)[0]["text"]


def test_when_off_the_hard_line_reminder_repeats_at_growing_intervals(w, conductor, monkeypatch):
    call, measure, e = conductor
    settings.set_option(e, settings.ENSEMBLE, "auto_shift", "false")
    call(710_000)
    measure()
    assert e.meta()["auto_shift"]["state"] == "off"
    since = e.meta()["auto_shift"]["since"]
    d = delivery.Delivery(e, Hc())
    for minutes, expected in ((5, 1), (16, 2), (30, 2), (46, 3), (100, 3), (106, 4)):
        monkeypatch.setattr(delivery.time, "time", lambda m=minutes: since + m * 60)
        d._next_context = None
        d.check_context(0)
        assert len(ctx_posts(e)) == expected, minutes
    again = ctx_posts(e)[1]
    assert again["which"] == 3 and "automatic shift change is off" in again["text"]
    # 打开自动换班：下一次量的时候接上
    settings.set_option(e, settings.ENSEMBLE, "auto_shift", "true")
    d._next_context = None
    d.check_context(0)
    assert e.meta()["auto_shift"]["state"] == "waiting"


def test_compaction_below_the_hard_line_drops_the_record(w, conductor):
    call, measure, e = conductor
    call(710_000)
    measure()
    assert e.meta()["auto_shift"]["state"] == "waiting"
    call(100_000)
    measure()
    assert "auto_shift" not in e.meta()


def test_ens_command_detection():
    assert autoshift._is_ens_command("/home/x/.local/bin/ens land dev")
    assert autoshift._is_ens_command("python -m ensemble accept E-1")
    assert not autoshift._is_ens_command("/usr/bin/python3 /home/x/.local/bin/ens conduct --agent agy")
    assert not autoshift._is_ens_command("ens wait --follow")
    assert not autoshift._is_ens_command("grep ensemble file")
    # 12-18 真实终端里的两行：场记进程，和第一条消息里写着 `ens guide` 的指挥程序
    assert not autoshift._is_ens_command("/w/.venv/bin/python -m ensemble deliver -e 1201-0000-abcd")
    assert not autoshift._is_ens_command("/x/claude --model haiku You are the conductor ... Run `ens guide` and follow it")
    assert autoshift._is_ens_command("/w/.venv/bin/python /w/.venv/bin/ens accept E-1")


def test_deadline_tokens_leave_room_before_claude_compacts():
    assert autoshift.deadline_tokens({"agent": "claude", "window": 1_000_000, "limit_hard": 700_000}) == 720_000
    assert autoshift.deadline_tokens({"agent": "agy", "window": 512_000, "limit_hard": 435_200}) == 471_040


def test_shift_line_settings_move_the_conductor_lines(w):
    w.start()
    e = store.Ensemble(w.dir)
    entry = {"agent": "claude", "window": 1_000_000}
    assert context.conductor_lines(entry, e) == (600_000, 700_000)
    settings.set_option(e, settings.ENSEMBLE, "shift_hard_line", "80")
    settings.set_option(e, settings.ENSEMBLE, "shift_line", "50")
    assert context.conductor_lines(entry, e) == (500_000, 800_000)


def test_carry_over_lists_work_in_flight(w):
    w.start()
    e = store.Ensemble(w.dir)
    dev = w.add("dev", workspace="inherit")
    w.ok("read", term=dev)
    w.ok("post", "--task", "E-1", "@conductor [done] 做完了", term=dev)
    w.ok("post", "@conductor 还有一件事", term=dev)
    out = carryover.summary(e)
    assert "交付了、等指挥验收的（1）" in out and "E-1 dev 交付帖 #" in out
    assert "点了指挥、指挥还没读的帖子：#" in out
    text = carryover.in_flight_text(e)
    assert text.startswith("In flight when the shift changed") and "unread" not in text.split("\n")[0]


def test_a_new_conversation_already_over_the_line_is_not_shifted_again(w, conductor):
    call, measure, e = conductor
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    assert step(w, e, since + autoshift.NOTE_WAIT + 1, state="idle") == "requested"
    assert rstep(w, e) == "done" and step(w, e, since + 400) == "done"
    # 新对话：会话文件换了，第一次量就在硬线以上
    with e.lock():
        meta = e.meta()
        meta["auto_shift"]["done_at"] = time.time() - 60
        e.save_meta(meta)
    data = json.loads((w.dir / "context.json").read_text())
    assert "conductor" not in data  # 换班时清掉了旧对话的记录
    measure()
    rec = e.meta()["auto_shift"]
    assert rec["state"] == "held"
    [post] = [p for p in e.posts() if p.get("kind") == "auto_shift_impossible"]
    assert "离上一次自动换班才 1 分钟" in post["text"]


def test_a_background_shell_does_not_keep_the_turn_open(w, conductor):
    """12-18 真实终端：新一班的 claude 把 ens wait 放在后台，hc 报 working 和「1 shell still running」。"""
    call, measure, e = conductor
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    w.hc_edit(lambda s: s["terminals"]["t1"].update(turn=5))
    assert step(w, e, since + autoshift.NOTE_WAIT + 1, state="working", msg="1 shell still running") == "requested"
    assert e.meta()["conductor_reset"]["working"] is False
    assert rstep(w, e) == "done" and sent(w)[0] == "/clear"
    assert not refresh.turn_over({"state": "working", "msg": "Running tests"})


@pytest.mark.parametrize("summary", ["1 monitor still running", "1 shell, 1 monitor still running"])
def test_a_background_monitor_does_not_keep_the_turn_open(w, conductor, summary):
    """12-21 实测：claude 开着 Monitor 结束回合，hc 报 working、msg 是后台任务汇总、回合数不变。
    之前只认「shell still running」，换班要等 Monitor 退出（那天晚了 15 分钟）。"""
    call, measure, e = conductor
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    w.hc_edit(lambda s: s["terminals"]["t1"].update(turn=5))
    # 回合进行中：msg 是 claude 正在做的事，Monitor 同时在跑也不换
    assert step(w, e, since + autoshift.NOTE_WAIT + 1, state="working",
                msg="Waiting 30 seconds in the foreground") != "requested"
    assert step(w, e, since + autoshift.NOTE_WAIT + 2, state="working", msg=summary) == "requested"
    assert e.meta()["conductor_reset"]["working"] is False
    assert rstep(w, e) == "done" and sent(w)[0] == "/clear"


def test_only_a_background_summary_counts_as_turn_over():
    for msg in ("1 shell still running", "2 shells still running", "1 monitor still running",
                "1 shell, 1 monitor still running", "2 shells, 3 monitors still running"):
        assert refresh.turn_over({"state": "working", "msg": msg}), msg
    for msg in ("Waiting 30 seconds in the foreground", "Checking whether the server is still running", None):
        assert not refresh.turn_over({"state": "working", "msg": msg}), msg


def test_a_conductor_already_past_the_hard_line_is_picked_up(w, conductor):
    """这一版装上之前就过了硬线、硬线提醒已经发过的指挥：下一次量时接上自动换班。"""
    call, measure, e = conductor
    call(710_000)
    measure()
    with e.lock():
        meta = e.meta()
        meta.pop("auto_shift")  # 旧版本没有这份记录
        e.save_meta(meta)
    measure()
    assert e.meta()["auto_shift"]["state"] == "waiting"
    assert [p["which"] for p in ctx_posts(e)] == [2, 2] and ctx_posts(e)[1]["auto"]
