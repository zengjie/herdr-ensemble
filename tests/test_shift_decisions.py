"""换班不丢用户最新的决定、不丢 agy swarm、用户的检查清单不留过时的项（survey-2026-12-20-051441 第 1 到 3 条）。

1. 新一班的第一条消息和接续摘要从「交接说明之后用户做的决定」开始；交接说明早于最新的决定时，自动换班先请指挥
   更新一次（在原来的等待之内），第一条消息明说说明在这些决定之前。
2. 指挥的对话在协调 agy swarm 时，自动换班等到窗口的 95%；非换不可时，第一条消息交代 swarm 和它的成员；
   换下来的对话里没人协调的 swarm（成员 RUNNING、30 分钟没动静）给用户一行。
3. 用户的检查：答过的问题问的就是它、负责任务放弃了、写的是旧版本且有同类新检查，都离开用户的清单。
"""
import json
import os
import time
from pathlib import Path

from ensemble import agyswarm, autoshift, carryover, context, refresh, store, unverified
from ensemble.messages import using_language

from test_agyswarm import CONVERSATION, make_swarm, member
from test_autoshift import conductor, ctx_posts, rstep, sent, step  # noqa: F401
from test_context import home  # noqa: F401


def backdate_note(e, seconds):
    meta = e.meta()
    meta["handoff_note"]["time"] -= seconds
    e.save_meta(meta)


def register_note(w, e, text="goal\n", ago=None):
    """登记交接说明。看板和 said.json 的时刻只到秒：默认先等到下一秒开始，再把说明的时刻放在这一秒之前半秒，
    这样之前记下的都早于说明，之后（同一秒里）记下的都晚于说明。"""
    note = w.workdir / "note.md"
    note.write_text(text)
    if ago is None:
        time.sleep(1.02 - time.time() % 1)
    w.ok("handoff-note", str(note))
    if ago is None:
        meta = e.meta()
        meta["handoff_note"]["time"] = int(time.time()) - 0.5
        e.save_meta(meta)
    elif ago:
        backdate_note(e, ago)
    return note


# 1. 交接说明之后用户做的决定 ----------------------------------------------------------


def test_first_message_and_carry_over_start_with_the_decisions_since_the_note(w):
    w.start()
    e = store.Ensemble(w.dir)
    w.ok("said", "--kind", "instruction", "按效果图做")  # 说明之前就有：不列
    register_note(w, e)
    w.ok("said", "--kind", "correction", "Human Gate 驳回（选 C：暂不部署）")
    w.ok("ask", "先部署吗？", "--option", "部署", "--option", "不部署")
    w.ok("answer", "Q-1", "不部署")
    first = refresh.first_message(e)
    head = first.split("\n\n")[0].splitlines()
    assert head[0].startswith("User decisions since the handoff note (")
    assert "the user's words #3 (correction): “Human Gate 驳回（选 C：暂不部署）”" in head[1]
    assert "Q-1 (answered on the board) “先部署吗？”, the user answered: “不部署”" in head[2]
    assert head[3].startswith("The handoff note was written before these decisions")
    assert "按效果图做" not in first.split("\n\n")[0]
    assert first.index("User decisions") < first.index("You are the conductor")
    with using_language("zh"):
        summary = carryover.summary(e)
    lines = summary.splitlines()
    assert lines[0].startswith("交接说明（") and "选 C：暂不部署" in lines[1] and "（看板上答）问「先部署吗？」" in lines[2]
    assert lines[3] == "交接说明写在这些决定之前：两者不一致时，以这些决定为准。"
    assert lines[5].startswith("接续摘要：合奏")


def test_a_note_written_after_the_decisions_lists_none_and_no_note_counts_from_the_last_shift(w):
    w.start()
    e = store.Ensemble(w.dir)
    assert carryover.decisions_lines(e, agent=True) == []  # 没有说明、没换过班：不列
    w.ok("said", "--kind", "correction", "暂不部署")
    register_note(w, e, ago=0)
    meta = e.meta()
    meta["handoff_note"]["time"] += 5
    e.save_meta(meta)
    assert carryover.decisions_lines(e, agent=True) == [
        carryover.decisions_lines(e, agent=True)[0]]
    assert carryover.decisions_lines(e, agent=True)[0].endswith(" none.")
    assert not carryover.decisions_since_note(e)["note_stale"]


def test_a_ticket_system_clarification_is_listed_with_its_words(w):
    w.start()
    e = store.Ensemble(w.dir)
    register_note(w, e)
    with e.lock():
        from ensemble import ops

        ops._append(e, e.members(), "场记", "@conductor 用户在侧栏对 Q-1 要求澄清", kind="tickets_clarify", notify=[],
                    q="Q-1", reply="你说的部署是哪个环境？")
    rows = carryover.decisions_lines(e, agent=True)
    assert "a clarifying reply to Q-1 in the ticket system: “你说的部署是哪个环境？”" in rows[1]


def test_automatic_shift_asks_once_to_update_a_note_older_than_a_decision(w, conductor):
    call, measure, e = conductor
    note = register_note(w, e, ago=0)
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    meta = e.meta()
    meta["handoff_note"]["time"] = since + 1  # 越线后写的说明
    e.save_meta(meta)
    w.ok("said", "--kind", "correction", "暂不部署")
    meta = e.meta()
    meta["handoff_note"]["time"] = time.time() - 30  # 说明在这句话之前
    e.save_meta(meta)
    now = time.time()
    assert step(w, e, now, state="idle") == "asked"
    [ask] = [p for p in ctx_posts(e) if p.get("which") == 4]
    assert ask["mentions"] == ["conductor"] and "older than these user decisions" in ask["text"] and "暂不部署" in ask["text"]
    assert step(w, e, now + 60, state="idle") is None  # 等它更新
    assert len([p for p in ctx_posts(e) if p.get("which") == 4]) == 1  # 只问一次
    w.ok("handoff-note", str(note))  # 更新并重新登记
    assert step(w, e, now + 70, state="idle") == "requested"
    assert e.meta()["conductor_reset"]["auto"]["note"] == "fresh"


def test_a_stale_note_does_not_hold_the_shift_past_the_deadline(w, conductor):
    call, measure, e = conductor
    register_note(w, e, ago=0)
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    w.ok("said", "--kind", "correction", "暂不部署")
    backdate_note(e, 600)
    assert step(w, e, since + 30, state="idle") == "asked"
    assert step(w, e, since + 60, state="idle") is None
    assert step(w, e, since + autoshift.DEADLINE + 1, state="working") == "requested"  # 截止：不再等
    assert e.meta()["conductor_reset"]["auto"]["note"] == "stale"
    assert rstep(w, e, status={"app": "claude-code", "state": "idle"}, turn=99) == "done"
    _, first = sent(w)
    assert first.startswith("User decisions since the handoff note") and "暂不部署" in first
    assert "The handoff note was written before these decisions" in first
    step(w, e, time.time() + 60)
    shift = [p for p in e.posts() if p.get("kind") == "conductor_shift"][-1]
    assert "早于用户最新的决定" in shift["text"]


# 2. agy swarm 和换班 ----------------------------------------------------------------


SNAP = {"id": "s-1", "title": "评审迭代", "members": 2, "working": 1, "posts": 4, "inherit": [],
        "folder": "/x/swarm", "coordinator": "c-old",
        "roster": [{"name": "art", "role": "worker", "phase": "RUNNING"}, {"name": "monitor", "role": "worker", "phase": "RUNNING"}],
        "last_posts": [{"seq": 4, "agent": "coordinator", "text": "Round 2 begins"}]}


def test_automatic_shift_waits_for_a_running_swarm_up_to_the_cap(w, conductor, monkeypatch):
    call, measure, e = conductor
    running = {"on": True}
    monkeypatch.setattr(agyswarm, "scan", lambda ens, now=None: SNAP if running["on"] else None)
    monkeypatch.setattr(agyswarm, "snapshot", lambda ens, now=None: SNAP if running["on"] else None)
    register_note(w, e, ago=0)
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    # 过了截止时刻和截止 token 也不换：swarm 在跑，对话还没到窗口的 95%
    call(800_000)
    measure()
    assert step(w, e, since + autoshift.DEADLINE + 60, state="idle") == "swarm"
    assert step(w, e, since + autoshift.DEADLINE + 70, state="idle") == "swarm"
    rec = e.meta()["auto_shift"]
    assert rec["state"] == "waiting" and rec["swarm_hold"] and rec["swarm_cap"] == 950_000
    [hold] = [p for p in e.posts() if p.get("kind") == "auto_shift_swarm"]
    assert "最晚等到对话占窗口的 95%" in hold["text"] and hold["mentions"] == []
    # 到了 95%：照样换，第一条消息交代 swarm
    call(960_000)
    measure()
    assert step(w, e, since + autoshift.DEADLINE + 80, state="working") == "requested"
    assert "swarm_hold" not in e.meta()["auto_shift"] and e.meta()["conductor_reset"]["swarm"]["title"] == "评审迭代"
    assert rstep(w, e, status={"app": "claude-code", "state": "idle"}, turn=99) == "done"
    _, first = sent(w)
    assert "An agy swarm “评审迭代” (id s-1)" in first and "The coordinator is gone" in first
    assert "art, monitor" in first and "#4 coordinator: Round 2 begins" in first
    assert e.meta()["past_conversations"]  # 换下来的对话记下了，场记能找到没人协调的 swarm


def test_the_hold_ends_when_the_swarm_stops(w, conductor, monkeypatch):
    call, measure, e = conductor
    running = {"on": True}
    monkeypatch.setattr(agyswarm, "scan", lambda ens, now=None: SNAP if running["on"] else None)
    call(710_000)
    measure()
    since = e.meta()["auto_shift"]["since"]
    assert step(w, e, since + 30, state="idle") == "swarm"
    running["on"] = False
    assert step(w, e, since + autoshift.DEADLINE + 1, state="idle") == "requested"
    assert "swarm" not in e.meta()["conductor_reset"]


def test_board_says_the_shift_is_held_for_the_swarm(w):
    import shutil
    import subprocess

    import pytest

    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    script = Path(__file__).with_name("mod_swarm.cjs")
    out = subprocess.run(["node", script], check=True, timeout=10, stdout=subprocess.PIPE, text=True).stdout
    assert "hold: 换班暂缓：指挥在带 agy swarm" in out and "最晚到窗口的 95%" in out
    assert "orphan: agy swarm「评审迭代」没有协调者了：3 位成员还在等" in out
    assert "orphans: 2 个 agy swarm 没有协调者了：共 5 位成员" in out
    assert "none: -" in out


def test_snapshot_names_the_members_and_last_posts(w):
    w.start()
    ens, _, folder = make_swarm(w)
    (folder / "board.jsonl").write_text("".join(json.dumps({"seq": i, "agent": "coordinator", "text": f"post {i}"}) + "\n"
                                                for i in range(1, 6)))
    snap = agyswarm.snapshot(ens)
    assert [m["name"] for m in snap["roster"]] == ["art", "engineer", "monitor"]
    assert [p["seq"] for p in snap["last_posts"]] == [3, 4, 5] and snap["coordinator"] == CONVERSATION
    text = agyswarm.handover_text(snap)
    assert "members (art, engineer, monitor)" in text and "#5 coordinator: post 5" in text


def test_an_orphaned_swarm_in_a_replaced_conversation_is_shown_after_30_quiet_minutes(w):
    w.start()
    ens, agy, folder = make_swarm(w, age=40 * 60)
    old = str(agy / "conversations" / f"{CONVERSATION}.db")
    meta = ens.meta()
    meta["past_conversations"] = [old]
    ens.save_meta(meta)
    ctx = context.load(ens)
    ctx["conductor"]["path"] = str(agy / "conversations" / "new-conversation.db")
    context.save(ens, ctx)
    # 协调者那段对话（members.json 里 coordinator 的 conversation_id）就是换下来的那段
    data = json.loads((folder / "members.json").read_text())
    data["members"]["coordinator"]["conversation_id"] = CONVERSATION
    (folder / "members.json").write_text(json.dumps(data))
    stamp = time.time() - 40 * 60
    os.utime(folder / "members.json", (stamp, stamp))
    [lost] = agyswarm.orphans(ens)
    assert lost["title"] == "评审迭代" and lost["members"] == 3 and lost["names"] == ["art", "engineer", "monitor"]
    agyswarm.refresh(ens)
    saved = json.loads((ens.path / agyswarm.FILE).read_text())
    assert saved["swarm"] is None and saved["orphans"][0]["members"] == 3
    # 刚换下来（10 分钟前还有动静）不算；成员都结束了也不算
    os.utime(folder / "members.json", (time.time() - 600, time.time() - 600))
    assert agyswarm.orphans(ens) == []
    data["members"] = {"coordinator": data["members"]["coordinator"], "art": member(killed=True, phase="KILLED", cid="c-art")}
    (folder / "members.json").write_text(json.dumps(data))
    os.utime(folder / "members.json", (stamp, stamp))
    assert agyswarm.orphans(ens) == []
    agyswarm.refresh(ens)
    assert not (ens.path / agyswarm.FILE).exists()


def test_the_current_conversations_swarm_is_never_an_orphan(w):
    w.start()
    ens, agy, folder = make_swarm(w, age=40 * 60)
    meta = ens.meta()
    meta["past_conversations"] = [str(agy / "conversations" / f"{CONVERSATION}.db")]
    ens.save_meta(meta)
    assert agyswarm.orphans(ens) == []


# 3. 过时的检查 ----------------------------------------------------------------------


def keep(e, items, state="已上线 2694-56"):
    data = e._read("deliverable.json", {})
    data["current"] = {"where": "https://x.example", "open": "打开 https://x.example", "state": state, "at": "2026-12-20 04:00:00"}
    data["open_unverified"] = items
    e._write("deliverable.json", data)


def check(n, task, post, item, *, owner="user", do="", open_="", pass_="", at="2026-12-19 23:40:00"):
    x = {"id": f"U-{n}", "at": at, "task": task, "item": item, "reason": do, "post": post, "owner": owner}
    if owner == "user":
        x["check"] = {"open": open_, "do": do or item, "pass": pass_ or "看起来对"}
    return x


def test_a_check_whose_question_the_user_answered_leaves_the_list(w):
    w.start()
    e = store.Ensemble(w.dir)
    w.ok("task", "画线框稿")
    seq = len(w.board())
    keep(e, [
        check(1, "E-1", seq, "用户本人对阶段 1 铅笔线框稿的审阅拍板", open_="design/stage1-pencil-l1.png"),
        check(2, "E-9", seq, "用户本人对大型关卡 2K 铅笔线框稿的审阅拍板", do="审阅大型关卡铅笔线框构图"),
        check(3, "E-9", seq, "真实 iPhone Safari 真机触控与外放音频", do="在手机上试玩第 1 关"),
    ])
    w.ok("ask", "线框稿（stage1-pencil-l1.png）可以进入阶段 2 吗？", "--option", "可以", "--option", "重画")
    w.ok("answer", "Q-1", "认可阶段 1（含大型关 2K）铅笔线框构图稿")
    with e.lock(), using_language("zh"):
        lines = unverified.settle(e)
    assert [x["id"] for x in unverified.open_items(e)] == ["U-3"]
    assert any(line.startswith("U-1 离开用户的清单：用户已在") and "回答 Q-1" in line for line in lines)
    closed = {x["id"]: x for x in e._read("deliverable.json", {})["closed_unverified"]}
    assert closed["U-1"]["how"] == closed["U-2"]["how"] == "answered" and closed["U-1"]["answered_by"] == "Q-1"


def test_an_answer_given_before_the_check_was_kept_does_not_close_it(w):
    w.start()
    e = store.Ensemble(w.dir)
    w.ok("ask", "线框稿（stage1-pencil-l1.png）可以吗？")
    w.ok("answer", "Q-1", "可以")
    seq = w.board()[-1]["seq"]
    keep(e, [check(1, "E-1", seq + 1, "用户对 stage1-pencil-l1.png 的审阅拍板")])
    with e.lock():
        assert not unverified.settle(e)
    assert [x["id"] for x in unverified.open_items(e)] == ["U-1"]


def test_an_item_whose_owner_task_was_dropped_goes_back_to_the_conductor(w):
    w.start()
    e = store.Ensemble(w.dir)
    w.ok("task", "动效升级")
    w.ok("task", "另一件")
    keep(e, [check(1, "E-2", 1, "未在真手机上观察 60fps 动效", owner="E-1", do="交给 E-1")])
    w.ok("drop", "E-1", "并进新工单")
    assert unverified.check_followups(e, time.time())
    post = w.board()[-1]
    assert post["kind"] == "unverified_settled" and post["mentions"] == ["conductor"]
    assert "原来交给的任务已经放弃，现在归你" in post["text"] and "U-1" in post["text"]
    [x] = unverified.open_items(e)
    assert x["owner"] == "conductor" and x["returned_from"] == "E-1"
    assert "指挥（原任务 E-1 已放弃）" in unverified.list_text(e)
    assert not unverified.check_followups(e, time.time())  # 只交回一次


def test_a_check_of_an_older_release_leaves_when_a_newer_check_of_its_kind_exists(w):
    w.start()
    e = store.Ensemble(w.dir)
    keep(e, [
        check(1, "E-1", 1, "真机 iPhone Safari 与 PWA 实机触控（2694-52）", at="2026-12-19 23:44:54"),
        check(2, "E-2", 2, "真实 iPhone Safari 与 Android Chrome 真机运行（2694-56）", at="2026-12-20 04:44:50"),
        check(3, "E-3", 3, "已存在的付费航次在断网后的衔接", at="2026-12-20 01:21:45"),
    ])
    with e.lock(), using_language("zh"):
        lines = unverified.settle(e)
    assert [x["id"] for x in unverified.open_items(e)] == ["U-2", "U-3"]
    assert any("U-1 写的是旧版本 2694-52，同类的新检查 U-2" in line for line in lines)


def test_an_old_release_check_without_a_newer_one_stays(w):
    w.start()
    e = store.Ensemble(w.dir)
    keep(e, [check(1, "E-1", 1, "真机 iPhone Safari 实机触控（2694-52）")])
    with e.lock():
        unverified.settle(e)
    assert [x["id"] for x in unverified.open_items(e)] == ["U-1"]
