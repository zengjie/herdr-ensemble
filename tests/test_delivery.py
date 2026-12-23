"""投递进程：把点名通知送到该接手的成员。"""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from ensemble import conductor_activity, delivery, hc as hc_module, ops, store
from ensemble.hc import Hc


def once(w):
    """跑一轮投递，返回这一轮里 hc send 的 (终端, 文字) 列表。"""
    before = len(w.calls("send"))
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    d.deliver_once()
    return [(c["argv"][-2], c["argv"][-1]) for c in w.calls("send")[before:]]


def test_periodic_label_check_repairs_live_conductor_and_member(w):
    w.start()
    member = w.add("dev")
    finished = w.add("finished")
    e = store.Ensemble(w.dir)
    hc = Hc()
    d = delivery.Delivery(e, hc)

    def lose_labels(state):
        terminals = state["terminals"]
        terminals["t1"]["labels"].pop("ensemble.conductor")
        terminals[member]["labels"]["ensemble"] = ""
        terminals[finished]["labels"].pop("ensemble")
        terminals[finished]["state"] = "finished"

    w.hc_edit(lose_labels)
    d.check_labels("t1", hc.get("t1"))
    assert hc.get("t1")["labels"]["ensemble.conductor"] == e.id
    assert hc.get(member)["labels"]["ensemble"] == e.id
    assert "ensemble" not in hc.get(finished)["labels"]
    w.ok("end", "--dismiss-all")
    d.check_labels("t1", hc.get("t1"))
    assert "ensemble.conductor" not in hc.get("t1")["labels"]


def test_periodic_label_check_reports_conflict_without_replacing_it(w, capsys):
    w.start()
    member = w.add("dev")
    first = store.Ensemble(w.dir)
    w.ok("new", "--separate", "另一场")
    hc = Hc()
    other = hc.get("t1")["labels"]["ensemble.conductor"]
    hc.label(member, "ensemble", other)
    d = delivery.Delivery(first, hc)
    before = w.calls("label")
    for _ in range(2):
        d.check_labels("t1", hc.get("t1"))
    assert w.calls("label") == before
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and all(first.id in line and other in line for line in lines)


def test_idle_member_gets_a_short_notice_not_the_full_text(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 接口改了，详见下文 " + "很长" * 500)
    sent = once(w)
    assert len(sent) == 1
    term, text = sent[0]
    assert term == parser
    assert "#2" in text and "conductor" in text and "ens read" in text
    assert "很长" not in text and len(text) < 200
    assert text.startswith("[Ensemble notice from the delivery process, not typed by the user] ")  # 发进终端的字要和用户打的字分得开
    assert w.members()["parser"]["last_nudged_seq"] == 2


def test_notice_is_sent_without_the_callers_terminal_identity(w, monkeypatch):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 看一下")
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")
    once(w)
    assert w.calls("send")[-1]["has_terminal_env"] is False


def test_done_status_counts_as_available(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "done", turn=1)
    w.ok("post", "@parser 看一下")
    assert len(once(w)) == 1


def test_working_member_is_not_interrupted_and_gets_one_combined_notice_later(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    w.set_status(parser, "working", turn=1)
    w.set_status(docs, "working", turn=1)
    w.ok("post", "@parser 第一件")
    w.ok("post", "@parser 第二件", term=docs)
    w.ok("post", "和 parser 无关的帖子")
    assert once(w) == []
    assert w.members()["parser"]["last_nudged_seq"] == 1
    w.set_status(parser, "idle", turn=2)
    sent = once(w)
    assert len(sent) == 1
    assert "#3" in sent[0][1] and "#4" in sent[0][1] and "#5" not in sent[0][1]
    assert "conductor" in sent[0][1] and "docs" in sent[0][1]
    assert once(w) == []  # 送过的不再送


def test_blocked_or_silent_member_is_not_sent_to(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@parser 看一下")
    w.set_status(parser, "blocked", turn=1)
    assert once(w) == []
    w.set_status(parser, None, turn=1)  # 没上报状态，例如停在信任目录的对话框上
    assert once(w) == []
    assert w.members()["parser"]["last_nudged_seq"] == 1


def test_member_whose_turn_ended_with_an_error_gets_the_notice_like_an_idle_one(w):
    """回合报错结束（比如 API Error: Connection lost）后打进一行通知，它就会开始新回合。"""
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "error", turn=1)
    w.ok("post", "@parser 看一下")
    sent = once(w)
    assert len(sent) == 1 and sent[0][0] == parser and "#2" in sent[0][1]


def test_codex_that_rejected_its_model_gets_no_notice(w):
    """Codex 拒了启动模型时也报 error；那由 ens add、ens model 和 ens status 处理，不往里打字。"""
    w.start()
    rev = w.add("rev", agent="codex")
    w.hc_edit(lambda st: st["terminals"][rev].update(
        status={"app": "codex", "state": "error"}, turn=1,
        screen="■ The 'bad' model is not supported when using Codex with a ChatGPT account."))
    path = w.dir / "members.json"
    data = json.loads(path.read_text())
    data["members"]["rev"].update(model="bad", model_role="build")
    path.write_text(json.dumps(data))
    w.ok("post", "@rev 看一下")
    assert once(w) == []


def test_new_member_is_not_sent_to_before_its_first_turn_ends(w):
    """codex 启动后、处理首条任务前会先报 idle，这时 turn 还是 0。"""
    w.start()
    rev = w.add("rev", agent="codex")
    w.set_status(rev, "idle", turn=0)
    w.ok("post", "@rev 再补充一点")
    assert once(w) == []
    w.set_status(rev, "idle", turn=1)
    assert len(once(w)) == 1


def test_posts_the_member_already_read_need_no_notice(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "working", turn=1)
    w.ok("post", "@parser 看一下")
    w.ok("read", term=parser)  # 它在工作中自己读到了
    w.set_status(parser, "idle", turn=2)
    assert once(w) == []


def test_conductor_is_delivered_to_like_any_member(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@conductor [done] 好了", term=parser)
    assert once(w) == []  # 指挥 t1 还在工作
    w.set_status("t1", "idle")
    sent = once(w)
    assert sent and sent[0][0] == "t1" and "parser" in sent[0][1]


def test_dismissed_member_and_unmentioned_posts_get_nothing(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    w.set_status(parser, "idle", turn=1)
    w.set_status(docs, "idle", turn=1)
    w.ok("post", "@all 注意")
    w.ok("dismiss", "docs")
    w.ok("post", "没有点任何人的名")
    sent = once(w)
    assert [t for t, _ in sent] == [parser]


def test_failed_send_is_retried_next_round(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 看一下")
    # 检查状态之后、发送之前它变成了 blocked：假 hc 的 send 会拒绝
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    real_get = d.hc.get
    d.hc.get = lambda t: (real_get(t), w.set_status(parser, "blocked", turn=1))[0]
    d.deliver_once()
    assert len(w.calls("send")) == 1
    assert w.members()["parser"]["last_nudged_seq"] == 1
    assert "pending_send" not in w.members()["parser"]
    w.set_status(parser, "idle", turn=1)
    assert len(once(w)) == 1


def test_read_during_terminal_lookup_drops_read_mentions_and_rechecks_urgency(w, monkeypatch):
    w.start()
    term = w.add("parser")
    w.set_status(term, "working", turn=1)
    w.ok("post", "--urgent", "@parser change")
    w.ok("post", "@parser ordinary")
    hc = Hc()
    d = delivery.Delivery(store.Ensemble(w.dir), hc, recheck=0)
    real_get = hc.get

    def read_first(target):
        info = real_get(target)
        assert "#2" in w.ok("read", term=term, env={"ENSEMBLE_READ_BUDGET": "1"})
        assert w.members()["parser"]["last_read_seq"] == 2
        return info

    with monkeypatch.context() as patch:
        patch.setattr(hc, "get", read_first)
        assert d.deliver_once() == 0
    assert not w.calls("send")
    w.set_status(term, "idle", turn=2)
    assert d.deliver_once() == 1
    assert "#3" in w.calls("send")[0]["argv"][-1] and "#2" not in w.calls("send")[0]["argv"][-1]
    w.ok("post", "@parser read while idle")

    def read_all(target):
        info = real_get(target)
        w.ok("read", term=term)
        return info

    monkeypatch.setattr(hc, "get", read_all)
    assert d.deliver_once() == 0
    assert len(w.calls("send")) == 1


def test_rotation_during_lookup_delivers_only_to_the_replacement(w, monkeypatch):
    w.start()
    old = w.add("parser")
    w.set_status(old, "idle", turn=1)
    w.ok("post", "@parser look")
    hc = Hc()
    d = delivery.Delivery(store.Ensemble(w.dir), hc, recheck=0)
    real_get = hc.get

    def rotate(target):
        info = real_get(target)
        w.ok("rotate", "parser", "--no-note")
        return info

    with monkeypatch.context() as patch:
        patch.setattr(hc, "get", rotate)
        assert d.deliver_once() == 0
    new = w.members()["parser"]["terminal"]
    assert new != old and not w.calls("send")
    w.set_status(new, "idle", turn=1)
    assert d.deliver_once() == 1
    assert w.calls("send")[0]["argv"][-2] == new


@pytest.mark.parametrize("identity", [
    {"labels": {"ensemble": "other", "ensemble.name": "parser"}},
    {"labels": {"ensemble.name": "someone-else"}},
    {"status": {"app": "codex", "state": "idle"}},
    {"foreground": {"argv": ["/opt/bin/codex", "--resume"]}},
])
def test_live_identity_must_match_the_roster(w, identity):
    w.start()
    term = w.add("parser")
    w.set_status(term, "idle", turn=1)
    w.hc_edit(lambda st: st["terminals"][term].update(identity))
    w.ok("post", "@parser look")
    assert once(w) == []


@pytest.mark.parametrize("outcome", ["processed", "missed"])
def test_unconfirmed_send_survives_restart_and_reconciles_cursor_and_progress(w, monkeypatch, outcome):
    w.ok("new", "--lang", "en", "Test")
    term = w.add("parser")
    w.set_status(term, "idle", turn=1)
    w.ok("post", "@parser look")
    w.hc_edit(lambda st: st.update(send_timeout={term: outcome}))
    monkeypatch.setattr(hc_module, "SEND_TIMEOUT", 0.6)
    e = store.Ensemble(w.dir)
    assert delivery.Delivery(e, Hc(), recheck=0).deliver_once() == 0
    saved = w.members()["parser"]
    assert saved["last_read_seq"] == saved["last_nudged_seq"] == 1 and "last_push" not in saved
    assert "is unconfirmed" in w.ok("status")
    d = delivery.Delivery(e, Hc(), recheck=0)
    w.ok("post", "--urgent", "@parser update")
    assert d.deliver_once() == 0 and len(w.calls("send")) == 1
    timestamp = saved["pending_send"]["retry_at"] + 1
    monkeypatch.setattr(delivery.time, "time", lambda: timestamp)
    if outcome == "processed":
        assert d.deliver_once() == 0  # A new turn gives the member longer to read.
        assert len(w.calls("send")) == 1
        w.ok("read", term=term)
        timestamp = saved["pending_send"]["retry_by"] + 1
        assert d.deliver_once() == 0
        assert len(w.calls("send")) == 1
    else:
        assert d.deliver_once() == 1
        assert len(w.calls("send")) == 2
        text = w.calls("send")[-1]["argv"][-1]
        assert "#2" in text and "#3" in text
        assert d.deliver_once() == 0
    assert "is unconfirmed" not in w.ok("status")


def test_restart_while_send_is_in_flight_gives_the_member_time_to_read(w, monkeypatch):
    w.start()
    term = w.add("parser")
    w.set_status(term, "idle", turn=1)
    w.ok("post", "@parser look")
    e, hc = store.Ensemble(w.dir), Hc()
    real_send = hc.send

    def interrupt(terminal, text):
        real_send(terminal, text)
        raise SystemExit

    monkeypatch.setattr(hc, "send", interrupt)
    with pytest.raises(SystemExit):
        delivery.Delivery(e, hc).deliver_once()
    d = delivery.Delivery(e, Hc(), recheck=0)
    assert d.deliver_once() == 0 and len(w.calls("send")) == 1
    w.ok("read", term=term)
    assert d.deliver_once() == 0 and len(w.calls("send")) == 1


@pytest.mark.parametrize("kind, status, records, label", [
    ("update", None, {"startup/update": {"state": "blocked", "msg": "private command"}}, "software update decision"),
    ("trust", None, {"startup/trust": {"state": "blocked", "app": "codex"}}, "folder trust decision"),
    ("unknown", None, {"startup/private command": {"state": "blocked"}}, "unclassified input"),
    ("permission", {"state": "blocked", "kind": "permission", "msg": "private command"}, {}, "permission request"),
    ("question", {"state": "blocked", "kind": "question", "msg": "private command"}, {}, "question"),
])
def test_late_dialog_is_one_current_item_while_another_member_works(w, kind, status, records, label):
    w.ok("new", "--lang", "en", "Test")
    term = w.add("parser", agent="codex")
    busy = w.add("busy")
    w.set_status(busy, "working", turn=1)
    w.set_status(term, "idle", turn=0)
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    d.check_startup()
    assert "startup_prompt" not in w.members()["parser"]
    w.hc_edit(lambda st: st["terminals"][term].update(status=status, records=records))
    d.check_startup()  # No event and no unread mention are needed to discover it.
    note = w.members()["parser"]["startup_prompt"]
    assert note["kind"] == kind and note["terminal"] == term and note["at"]
    assert ("cwd" in note) == (kind == "trust")
    d.poke()
    d.check_startup()
    assert w.members()["parser"]["startup_prompt"] == note
    output = w.ok("status")
    assert label in output and output.count(f"hc attach {term}") == 1 and "private command" not in output
    dialogs = json.loads(w.ok("survey", "--json"))["startup_dialogs"]
    assert len(dialogs) == 1 and dialogs[0]["dialog"] == f"startup/{kind}" and dialogs[0]["terminal"] == term
    assert "private command" not in json.dumps(note) + json.dumps(dialogs)
    w.ok("post", "--urgent", "@parser next")
    assert d.deliver_once() == 0 and not w.calls("send") and not w.calls("keys")
    w.hc_edit(lambda st: st["terminals"][term].update(status={"state": "working"}, records={}, turn=1))
    d.poke()
    d.check_startup()
    assert "startup_prompt" not in w.members()["parser"]
    assert f"hc attach {term}" not in w.ok("status")
    assert json.loads(w.ok("survey", "--json"))["startup_dialogs"] == []


def test_rotation_during_dialog_lookup_does_not_record_or_answer_old_prompt(w, monkeypatch):
    w.start()
    old = w.add("parser", agent="codex")
    w.hc_edit(lambda st: st["terminals"][old].update(records={"startup/trust": {"state": "blocked"}}))
    hc = Hc()
    real_get = hc.get
    d = delivery.Delivery(store.Ensemble(w.dir), hc, recheck=0)

    def rotate(target):
        info = real_get(target)
        w.ok("rotate", "parser", "--no-note")
        return info

    monkeypatch.setattr(hc, "get", rotate)
    d.check_startup()
    assert w.members()["parser"]["terminal"] != old
    assert "startup_prompt" not in w.members()["parser"]
    assert not w.calls("keys")


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def work_reminders(w):
    return [p for p in w.board() if p.get("kind") == "conductor_work"]


def scope_reminders(w):
    return [p for p in w.board() if p.get("kind") == "scope_stale"]


def user_question_reminders(w):
    return [p for p in w.board() if p.get("kind") == "user_question_reminder"]


def test_user_question_reminder_counts_accepts_and_returns(w, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(ops, "now", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)))
    w.start()
    dev = w.add("dev")
    e = store.Ensemble(w.dir)
    hc = Hc()
    d = delivery.Delivery(e, hc)
    info = hc.get("t1")

    for _ in range(9):
        w.ok("read", term=dev)
        w.ok("post", "@conductor [done] Fixed", term=dev)
        w.ok("return", "E-1", "Try again")
    now += 7199
    d.check_user_questions("t1", info)
    assert not user_question_reminders(w)
    now += 1
    d.check_user_questions("t1", info)
    assert not user_question_reminders(w)

    w.ok("read", term=dev)
    w.ok("post", "@conductor [done] Fixed", term=dev)
    w.ok("accept", "E-1")
    d.check_user_questions("t1", {"state": "finished"})
    assert not user_question_reminders(w)
    d.check_user_questions("t1", info)
    reminder, = user_question_reminders(w)
    assert reminder["agent"] == "场记" and reminder["mentions"] == ["conductor"]
    assert "10 task acceptances or returns in the 2h 0m" in reminder["text"]
    assert "run ens ask now so the user finds it on the board" in reminder["text"]
    assert reminder["text"].endswith("If nothing is waiting on the user, no action is needed.")


def test_user_question_reminder_counts_scope_updates_as_contact(w, monkeypatch):
    # This user answers in the conductor's chat and the conductor records it with ens scope.
    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(ops, "now", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)))
    monkeypatch.setenv("ENSEMBLE_USER_QUESTION_POSTS", "2")
    w.start()
    e = store.Ensemble(w.dir)
    hc = Hc()
    d = delivery.Delivery(e, hc)
    info = hc.get("t1")
    for update in (["--request", "Next thing"], ["--goal", "New aim", "--request", "New aim"], None):
        now += 7000
        w.ok("post", "One")
        w.ok("post", "Two")
        w.ok("scope", *(update and [*update, "--done-when", "Done", "--left-out", "nothing"] or ["--confirm"]))
        now += 7000
        d.check_user_questions("t1", info)
        assert not user_question_reminders(w)
    w.ok("post", "Three")
    w.ok("post", "Four")
    now += 400
    d.check_user_questions("t1", info)
    reminder, = user_question_reminders(w)
    assert "since your last recorded contact with the user" in reminder["text"]


def test_user_question_reminder_counts_recorded_user_words_as_contact(w, monkeypatch):
    """12-22 #2488：用户在指挥终端说了话、ens said 都记了，场记仍说「10 小时没联系用户」。"""
    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(ops, "now", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)))
    monkeypatch.setenv("ENSEMBLE_USER_QUESTION_POSTS", "2")
    w.start()
    e = store.Ensemble(w.dir)
    hc = Hc()
    d = delivery.Delivery(e, hc)
    info = hc.get("t1")
    now += 7300
    w.ok("said", "先别推送", "--kind", "instruction")
    now += 3000
    w.ok("post", "One")
    w.ok("post", "Two")
    d.check_user_questions("t1", info)
    assert not user_question_reminders(w)
    now += 7300
    d.check_user_questions("t1", info)
    reminder, = user_question_reminders(w)
    assert "since your last recorded contact with the user" in reminder["text"]
    assert "2h 51m since" in reminder["text"]


def test_user_question_reminder_waits_for_answer_and_counts_new_posts(w, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(ops, "now", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)))
    monkeypatch.setenv("ENSEMBLE_USER_QUESTION_POSTS", "2")
    w.start()
    e = store.Ensemble(w.dir)
    hc = Hc()
    d = delivery.Delivery(e, hc)
    info = hc.get("t1")

    now += 3600
    w.ok("ask", "Which threshold?")
    w.ok("post", "First update")
    w.ok("post", "Second update")
    now += 7200
    d.check_user_questions("t1", info)
    assert not user_question_reminders(w)

    w.ok("answer", "Q-1", "Use the first threshold")
    w.ok("post", "Third update in the same second as the answer")
    now += 7199
    d.check_user_questions("t1", info)
    assert not user_question_reminders(w)
    w.ok("post", "Fourth update")
    d.check_user_questions("t1", info)
    assert not user_question_reminders(w)
    now += 1
    d.check_user_questions("t1", info)
    first, = user_question_reminders(w)
    assert "0 task acceptances or returns in the 2h 0m since your last recorded contact with the user" in first["text"]

    w.ok("post", "Fifth update")
    w.ok("post", "Sixth update")
    restarted = delivery.Delivery(e, hc)
    now += 7199
    restarted.check_user_questions("t1", info)
    assert user_question_reminders(w) == [first]
    now += 1
    restarted.check_user_questions("t1", info)
    assert len(user_question_reminders(w)) == 2

    w.ok("post", "Seventh update")
    w.ok("post", "Eighth update")
    w.ok("end", "--dismiss-all")
    now += 7200
    restarted.check_user_questions("t1", info)
    assert len(user_question_reminders(w)) == 2


def test_stale_scope_reminds_once_after_the_last_task_is_accepted(w, monkeypatch):
    # Ordering must still work when the scope updates and acceptances share a timestamp.
    monkeypatch.setattr(ops, "now", lambda: "2026-12-14 09:01:00")
    fields = ("--request", "Fix it", "--done-when", "Tests pass", "--left-out", "Skip art")
    w.ok("new", "Test", "--lang", "zh", *fields)
    once(w)
    assert not scope_reminders(w)

    dev = w.add("dev")
    w.ok("post", "@conductor [done] Fixed", term=dev)
    w.ok("task", "More work")
    w.ok("accept", "E-1")
    once(w)
    assert not scope_reminders(w)
    next_dev = w.add("next", task="E-2")
    once(w)
    assert not scope_reminders(w)

    w.ok("post", "@conductor [done] Fixed", term=next_dev)
    w.ok("accept", "E-2")
    w.set_status("t1", "idle")
    sent = once(w)
    first, = scope_reminders(w)
    assert first["agent"] == "场记" and first["mentions"] == ["conductor"]
    assert "Left out line may no longer be true" in first["text"]
    assert "ens scope --confirm" in first["text"]
    assert "ens scope with --request, --done-when and --left-out" in first["text"]
    assert sent[0][0] == "t1" and f"#{first['seq']}" in sent[0][1]
    once(w)
    assert scope_reminders(w) == [first]

    last = w.add("last")
    w.ok("post", "@conductor [done] Fixed", term=last)
    w.ok("accept", "E-3")
    once(w)
    assert scope_reminders(w) == [first]


@pytest.mark.parametrize("confirm", [("--confirm",), (
    "--request", "Fix more", "--done-when", "Both fixes pass", "--left-out", "Skip art",
)])
def test_confirmed_scope_waits_a_day_and_still_reminds_only_once(w, monkeypatch, confirm):
    now = 1_800_000_000
    monkeypatch.setattr(ops.time, "time", lambda: now)
    w.ok("new", "Test", "--request", "Fix it", "--done-when", "Tests pass", "--left-out", "Skip art")
    dev = w.add("dev")
    w.ok("post", "@conductor [done] Fixed", term=dev)
    w.ok("accept", "E-1")
    once(w)
    first, = scope_reminders(w)

    w.ok("scope", *confirm)
    confirmed = w.board()[-1]
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d.check_scope()
    assert scope_reminders(w) == [first]
    next_dev = w.add("next")
    w.ok("post", "@conductor [done] Fixed", term=next_dev)
    w.ok("accept", "E-2")
    now += 24 * 60 * 60 - 1
    d.check_scope()
    once(w)
    assert scope_reminders(w) == [first]

    now += 1
    d.check_scope()
    _, second = scope_reminders(w)
    assert second["scope_seq"] == confirmed["seq"]
    now += 24 * 60 * 60
    once(w)
    assert scope_reminders(w) == [first, second]


def test_changed_left_out_can_remind_without_waiting_a_day(w):
    w.ok("new", "Test", "--request", "Fix it", "--done-when", "Tests pass", "--left-out", "Skip art")
    w.ok("scope", "--confirm")
    w.ok("scope", "--request", "Fix it", "--done-when", "Tests pass", "--left-out", "Skip sound")
    changed = w.board()[-1]
    once(w)
    assert not scope_reminders(w)

    dev = w.add("dev")
    w.ok("post", "@conductor [done] Fixed", term=dev)
    w.ok("accept", "E-1")
    once(w)
    reminder, = scope_reminders(w)
    assert reminder["scope_seq"] == changed["seq"]


@pytest.mark.parametrize("left_out", [" Nothing. ", "无。", "None"])
def test_scope_with_nothing_left_out_does_not_remind(w, left_out):
    w.ok("new", "Test", "--request", "Fix it", "--done-when", "Tests pass", "--left-out", left_out)
    dev = w.add("dev")
    w.ok("post", "@conductor [done] Fixed", term=dev)
    w.ok("accept", "E-1")
    once(w)
    assert not scope_reminders(w)


def test_conductor_work_reminder_needs_a_new_command_to_repeat(w):
    w.start()
    parser = w.add("parser")
    ens = store.Ensemble(w.dir)
    activity = w.dir / conductor_activity.FILE
    working = Hc().get("t1")
    d = delivery.Delivery(ens, Hc())

    old = time.time_ns() - 700 * 10**9
    os.utime(activity, ns=(old, old))
    w.ok("--help", term=parser)
    w.ok("--help", term=None)
    assert activity.stat().st_mtime_ns == old

    d.check_conductor_work(0, working)
    d.check_conductor_work(600, working)
    assert not work_reminders(w)
    d.check_conductor_work(601, working)
    reminder, = work_reminders(w)
    assert "10m 1s" in reminder["text"] and "brief for a member" in reminder["text"]
    assert reminder["agent"] == "场记" and reminder["mentions"] == ["conductor"]
    assert once(w) == []
    w.set_status("t1", "idle")
    assert once(w)[0][0] == "t1"

    restarted = delivery.Delivery(ens, Hc())
    restarted.check_conductor_work(0, working)
    restarted.check_conductor_work(601, working)
    assert work_reminders(w) == [reminder]

    w.ok("--help")
    assert activity.stat().st_mtime_ns > old
    d.check_conductor_work(602, working)
    assert work_reminders(w) == [reminder]
    os.utime(activity, ns=(old, old))
    assert w.ens("unknown-command")[0] == 2
    assert activity.stat().st_mtime_ns > old
    os.utime(activity, ns=(old + 1, old + 1))
    d.check_conductor_work(1203, working)
    assert len(work_reminders(w)) == 2


def test_conductor_needs_continuous_working_status(w):
    w.start()
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    working = Hc().get("t1")
    d.check_conductor_work(0, working)
    for index, state in enumerate(("idle", "blocked", None)):
        now = 601 * (index + 1)
        w.set_status("t1", state)
        d.check_conductor_work(now, Hc().get("t1"))
        d.check_conductor_work(now + 1, working)
        assert not work_reminders(w)
    d.check_conductor_work(2404, {**working, "turn": working["turn"] + 1})
    d.check_conductor_work(3005, None)
    assert not work_reminders(w)


def test_conductor_work_with_claude_background_tasks(w):
    w.start()
    w.ok("--help")
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    activity = w.dir / conductor_activity.FILE
    old = time.time_ns() - 700 * 10**9
    os.utime(activity, ns=(old, old))

    # Claude Code 的后台记录、turn 和 status_ms 在开始新回合时也可能不变。
    status = {"app": "claude-code", "state": "working"}
    working = {**Hc().get("t1"), "status": status, "status_ms": 123,
               "records": {"monitor": {**status, "title": "ens wait --follow"}}}
    for now, summary in enumerate(("1 monitor", "1 shell, 1 monitor", "1 shell")):
        started = now * 700
        d.check_conductor_work(started, working)
        waiting = {**working, "status": {**status, "msg": f"{summary} still running"}}
        d.check_conductor_work(started + 601, waiting)
        assert not work_reminders(w)
    d.check_conductor_work(2100, working)
    d.check_conductor_work(2700, working)
    assert not work_reminders(w)
    d.check_conductor_work(2701, working)
    reminder, = work_reminders(w)
    assert "10m 1s" in reminder["text"]


def test_delivery_checks_foreground_wait_for_its_full_duration(w):
    w.start()
    parser = w.add("parser")
    ens = store.Ensemble(w.dir)
    cmd = [sys.executable, "-m", "ensemble"]
    wait_env = dict(os.environ, HC_TERMINAL_ID="t1", ENSEMBLE_WAIT_POLL="0.02")
    delivery_env = dict(os.environ, ENSEMBLE_TICK="0.05", ENSEMBLE_CONDUCTOR_CHECK="0.05",
                        ENSEMBLE_CONDUCTOR_WORK_AFTER="0.3", ENSEMBLE_WAIT_GRACE="0")
    with subprocess.Popen([*cmd, "wait"], env=wait_env, start_new_session=True) as waiter:
        try:
            assert wait_for(lambda: conductor_activity.snapshot(ens)[1])
            started, _ = conductor_activity.snapshot(ens)
            with subprocess.Popen([*cmd, "deliver", "-e", ens.id], env=delivery_env) as proc:
                try:
                    assert wait_for(lambda: len(w.calls("get")) >= 3)
                    time.sleep(0.5)
                    assert not work_reminders(w)
                    w.ok("post", "@conductor 继续", term=parser)
                    assert waiter.wait(timeout=10) == 0
                    ended, waiting = conductor_activity.snapshot(ens)
                    assert ended > started and not waiting
                    assert wait_for(lambda: len(work_reminders(w)) == 1)
                    assert w.calls("send") == []
                    w.set_status("t1", "idle")
                    assert wait_for(lambda: any("#" + str(work_reminders(w)[0]["seq"]) in c["argv"][-1]
                                                for c in w.calls("send")))
                    w.ok("end", "--dismiss-all")
                    assert proc.wait(timeout=10) == 0
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=10)
        finally:
            if waiter.poll() is None:
                waiter.terminate()
                waiter.wait(timeout=10)


def test_delivery_process_delivers_and_exits_when_ensemble_ends(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    env = dict(os.environ, ENSEMBLE_TICK="0.05", HC_TERMINAL_ID="t1")
    proc = subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        assert int((w.dir / "delivery.pid").read_text()) == proc.pid
        w.ok("post", "@parser 看一下")
        assert wait_for(lambda: len(w.calls("send")) == 1), proc.stdout
        assert w.calls("send")[0]["has_terminal_env"] is False
        w.ok("end", "--dismiss-all")
        assert proc.wait(timeout=10) == 0
        assert not (w.dir / "delivery.pid").exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_delivery_process_posts_and_delivers_user_question_reminder(w):
    w.start()
    w.set_status("t1", "idle")
    w.ok("post", "Progress update")
    env = dict(os.environ, ENSEMBLE_TICK="0.05", ENSEMBLE_USER_QUESTION_AFTER="0",
               ENSEMBLE_USER_QUESTION_POSTS="1")
    cmd = [sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name]
    with subprocess.Popen(cmd, env=env) as proc:
        try:
            assert wait_for(lambda: len(w.calls("send")) == 1)
            reminder, = user_question_reminders(w)
            assert w.calls("send")[0]["argv"][-2] == "t1"
            assert f"#{reminder['seq']}" in w.calls("send")[0]["argv"][-1]
            w.ok("end", "--dismiss-all")
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def test_delivery_process_exits_when_conductor_terminal_is_gone(w):
    w.start()
    idle = w.add("idle")
    busy = w.add("busy", agent="pi")
    blocked = w.add("blocked")
    w.add("left")
    w.ok("dismiss", "left")
    w.set_status(idle, "idle", turn=1)
    w.set_status(busy, "working", turn=1)
    w.set_status(blocked, "blocked", turn=1)
    env = dict(os.environ, ENSEMBLE_TICK="0.05", ENSEMBLE_CONDUCTOR_CHECK="0.1")
    cmd = [sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name]
    proc = subprocess.Popen(cmd, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        w.hc_edit(lambda st: st["terminals"].pop("t1"))
        assert proc.wait(timeout=10) == 0
        assert not (w.dir / "delivery.pid").exists()
        notice, = [p for p in w.board() if p.get("kind") == "conductor_lost"]
        assert notice["agent"] == "场记"
        assert notice["mentions"] == ["idle", "busy", "blocked"]
        assert all(notice["text"].count(f"@{name}") == 1 for name in notice["mentions"])
        assert all(s in notice["text"] for s in ("[checkpoint]", "Start no new work", "do not poll"))
        assert {c["argv"][2] for c in w.calls("send")} == {idle, busy}
        assert all(f"#{notice['seq']}" in c["argv"][3] for c in w.calls("send"))
        assert f"#{notice['seq']}" in w.ok("wait", "--follow", "--timeout", "1", term=idle)
        result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stdout
        assert [p for p in w.board() if p.get("kind") == "conductor_lost"] == [notice]
        assert len(w.calls("send")) == 2
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_events_exit_when_delivery_is_killed(w):
    w.start()
    with subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name]) as proc:
        events = {}

        def find_events():
            out = subprocess.check_output(["ps", "-axww", "-o", "pid=,ppid=,command="], text=True)
            processes = {int(pid): (int(parent), cmd)
                         for pid, parent, cmd in (line.split(None, 2) for line in out.splitlines())}
            for pid, (parent, command) in processes.items():
                if "fake_hc.py events --json" in command:
                    if parent == proc.pid or processes.get(parent, (None, ""))[0] == proc.pid:
                        events[pid] = command
            return len(events) == 2

        def running_events():
            pids = ",".join(map(str, events))
            out = subprocess.run(["ps", "-ww", "-p", pids, "-o", "pid=,command="],
                                 capture_output=True, text=True).stdout
            for line in out.splitlines():
                pid, command = line.split(None, 1)
                if events.get(int(pid)) == command:
                    yield int(pid)

        try:
            assert wait_for(find_events)
            proc.kill()
            assert proc.wait(timeout=5) == -signal.SIGKILL
            assert wait_for(lambda: not list(running_events()))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for pid in running_events() if events else ():
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_new_starts_the_delivery_process_and_end_stops_it(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_NO_DELIVERY")
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.ok("new", "真的起投递进程")
    try:
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        pid = int((w.dir / "delivery.pid").read_text())
        os.kill(pid, 0)
        assert "投递进程" in w.ok("status")
        w.ok("end", "--dismiss-all")
        assert wait_for(lambda: not (w.dir / "delivery.pid").exists())

        def gone():
            try:
                os.waitpid(pid, os.WNOHANG)  # 这里是测试进程自己起的子进程，退出后要收掉才算消失
                os.kill(pid, 0)
                return False
            except (ProcessLookupError, ChildProcessError):
                return True
        assert wait_for(gone)
    finally:
        _kill_delivery(w)


def _alive(pid):
    try:
        os.waitpid(pid, os.WNOHANG)  # 投递进程是测试进程自己起的子进程，退出后要收掉才算消失
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, ChildProcessError):
        return False


def _kill_delivery(w):
    p = w.dir / "delivery.pid"
    try:
        pid = int(p.read_text())
        if not _alive(pid):
            return
        os.kill(pid, signal.SIGTERM)
    except (FileNotFoundError, ProcessLookupError):
        return
    if not wait_for(lambda: not _alive(pid), timeout=5):
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        raise AssertionError(f"投递进程 {pid} 没有响应 SIGTERM")


def test_takeover_restarts_delivery_and_notifies_the_new_conductor(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    monkeypatch.setenv("ENSEMBLE_CONDUCTOR_CHECK", "0.1")
    w.start()
    member = w.add("dev")
    w.set_status("t1", "idle")
    w.ok("post", "@conductor 等待审阅", term=member)
    before_loss = w.board()[-1]["seq"]
    w.ok("deliver", "--restart")
    assert wait_for(lambda: (w.dir / "delivery.pid").exists())
    first = int((w.dir / "delivery.pid").read_text())

    def update(s):
        s["terminals"]["t1"]["state"] = "finished"
        s["terminals"]["t2"] = {"address": "t2", "state": "live", "labels": {},
                                "status": {"app": "claude-code", "state": "idle"}}

    try:
        assert wait_for(lambda: any(c["argv"][2] == "t1" and f"#{before_loss}" in c["argv"][3]
                                    for c in w.calls("send")))
        w.hc_edit(update)
        assert wait_for(lambda: not _alive(first))
        loss, = [p for p in w.board() if p.get("kind") == "conductor_lost"]
        assert "指挥的终端已离场" in w.ok("post", "@conductor 离场期间的交接", term=member)
        during_loss = w.board()[-1]["seq"]
        monkeypatch.delenv("ENSEMBLE_NO_DELIVERY")
        out = w.ok("new", "接任", term="t2")
        assert "已接任" in out and "投递进程：运行中" in out
        assert wait_for(lambda: (w.dir / "delivery.pid").exists()
                        and int((w.dir / "delivery.pid").read_text()) != first)
        back = next(p for p in reversed(w.board()) if p.get("kind") == "conductor_back")
        assert back["supersedes"] == loss["seq"]
        assert w.board()[-1]["kind"] == "conductor_shift"  # 接任算新的一班
        assert back["agent"] == "场记" and "A conductor is back" in back["text"]
        assert wait_for(lambda: any(c["argv"][2] == "t2" and f"#{before_loss}" in c["argv"][3]
                                    and f"#{during_loss}" in c["argv"][3] for c in w.calls("send")))
        out = w.ok("read", term="t2")
        assert "等待审阅" in out and "离场期间的交接" in out
    finally:
        _kill_delivery(w)


def test_deliver_restart_replaces_the_running_delivery_process(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.start()
    try:
        out = w.ok("deliver", "--restart")  # 原来没有投递进程：只起新的
        assert "旧进程号 无" in out
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        first = int((w.dir / "delivery.pid").read_text())
        assert f"新进程号 {first}" in out
        out = w.ok("deliver", "--restart")
        assert wait_for(lambda: (w.dir / "delivery.pid").exists()
                        and int((w.dir / "delivery.pid").read_text()) != first)
        second = int((w.dir / "delivery.pid").read_text())
        assert f"旧进程号 {first}，新进程号 {second}" in out
        assert not _alive(first) and _alive(second)
    finally:
        _kill_delivery(w)


def test_deliver_restart_does_not_touch_a_process_that_is_not_delivery(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.start()
    other = subprocess.Popen(["sleep", "60"])  # delivery.pid 里的进程号被别的程序占了
    try:
        (w.dir / "delivery.pid").write_text(str(other.pid))
        out = w.ok("deliver", "--restart")
        assert f"进程号 {other.pid}" in out and "没有动它" in out and "旧进程号 无" in out
        assert other.poll() is None
        assert wait_for(lambda: (w.dir / "delivery.pid").exists()
                        and int((w.dir / "delivery.pid").read_text()) != other.pid)
    finally:
        other.kill()
        other.wait()
        _kill_delivery(w)


def test_deliver_restart_with_a_dead_pid_and_after_end(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.start()
    gone = subprocess.Popen(["true"])
    gone.wait()
    (w.dir / "delivery.pid").write_text(str(gone.pid))
    try:
        assert "旧进程号 无" in w.ok("deliver", "--restart")
        ens_id = w.dir.name
        w.ok("end")
        code, _, err = w.ens("deliver", "--restart", "-e", ens_id)
        assert code and "已结束" in err
    finally:
        _kill_delivery(w)


def test_deliver_restart_in_english(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.ok("new", "T", "--lang", "en")
    try:
        out = w.ok("deliver", "--restart")
        assert "Old process ID: none" in out and "New process ID:" in out
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
    finally:
        _kill_delivery(w)


def test_urgent_rechecks_working_presets_even_during_first_turn(w):
    w.start()
    claude = w.add("first")
    codex = w.add("second", agent="codex")
    other = w.add("other", agent="echo")
    for term in (claude, codex, other):
        w.set_status(term, "working", turn=0)
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=600)
    w.ok("post", "@all ordinary")
    assert d.deliver_once() == 0
    out = w.ok("post", "--urgent", "@all change direction")
    assert "other" in out and "echo" in out and "空闲" in out
    assert d.deliver_once() == 2
    assert {c["argv"][-2] for c in w.calls("send")} == {claude, codex}
    assert d.deliver_once() == 0
    w.set_status(other, "idle", turn=1)
    d.poke()
    assert d.deliver_once() == 1
    assert w.calls("send")[-1]["argv"][-2] == other


def test_urgent_is_conductor_only_and_does_not_answer_prompts(w):
    w.start()
    member = w.add("parser")
    code, _, err = w.ens("post", "--urgent", "--force", "@conductor change", term=member)
    assert code == 1 and "指挥" in err and len(w.board()) == 1
    w.ok("post", "--urgent", "@parser change")
    for state in ("blocked", "error", "idle"):
        w.set_status(member, state, turn=0)
        assert once(w) == []
    w.set_status(member, "working", turn=0)
    assert once(w)[0][0] == member


def test_agy_idle_at_turn_zero_needs_finished_answer(w, monkeypatch):
    w.start()
    term = w.add("ag", agent="agy")
    w.set_status(term, "idle", turn=0)
    w.ok("post", "@ag 接着做")
    session = w.tmp / "conversations/sid.db"
    monkeypatch.setattr(delivery.context, "session_file", lambda *a, **kw: session)
    transcript = w.tmp / "brain/sid/.system_generated/logs/transcript_full.jsonl"
    assert once(w) == []
    transcript.parent.mkdir(parents=True)
    answer = dict(type="PLANNER_RESPONSE", status="DONE", content="OK")
    for step in [dict(answer, tool_calls=[{}]), dict(answer, status="RUNNING")]:
        transcript.write_text(json.dumps(step) + "\n")
        assert once(w) == []
    transcript.write_text(json.dumps(answer) + "\n")
    w.set_status(term, "blocked", turn=0)
    assert once(w) == []
    w.set_status(term, "idle", turn=0)
    assert len(once(w)) == 1
    assert once(w) == []


def test_notice_that_starts_no_turn_is_resent_until_the_member_reads(w, monkeypatch, capsys):
    """codex 的侧栏有焦点时，hc send 打的字进不了输入框，hc 报 started=false。"""
    w.start()
    term = w.add("parser")
    w.set_status(term, "done", turn=1)
    w.ok("post", "@parser look")
    w.hc_edit(lambda st: st.update(send_unstarted={term: 2}))
    clock = [1000.0]
    monkeypatch.setattr(delivery.time, "time", lambda: clock[0])
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    assert d.deliver_once() == 1
    saved = w.members()["parser"]
    # 没确认：游标不动，状态里能看到，日志写「已送出」而不是「已通知」
    assert "last_push" not in saved and saved["last_nudged_seq"] == 1
    assert saved["pending_send"]["retry_at"] == 1000 + delivery.RETRY_UNSTARTED
    out = capsys.readouterr().out
    assert "已送出" in out and "已通知" not in out
    assert "尚未确认" in w.ok("status")
    # 送进侧栏后 codex 从 done 变成 idle，回合数没变，这不算它动过
    w.set_status(term, "idle", turn=1)
    clock[0] += delivery.RETRY_UNSTARTED - 1
    assert d.deliver_once() == 0
    clock[0] += 2
    assert d.deliver_once() == 1 and len(w.calls("send")) == 2
    # 第二次也没开始：间隔加倍
    assert w.members()["parser"]["pending_send"]["retry_at"] == clock[0] + 2 * delivery.RETRY_UNSTARTED
    clock[0] += 2 * delivery.RETRY_UNSTARTED + 1
    assert d.deliver_once() == 1 and len(w.calls("send")) == 3
    saved = w.members()["parser"]
    assert "pending_send" not in saved and saved["last_push"]["seq"] == 2
    assert "已通知" in capsys.readouterr().out
    clock[0] += 1000
    assert d.deliver_once() == 0 and len(w.calls("send")) == 3


def test_unstarted_notice_is_confirmed_by_reading_or_given_time_after_a_turn(w, monkeypatch, capsys):
    w.start()
    term = w.add("parser")
    w.set_status(term, "idle", turn=1)
    w.ok("post", "@parser look")
    w.hc_edit(lambda st: st.update(send_unstarted={term: 1}))
    clock = [1000.0]
    monkeypatch.setattr(delivery.time, "time", lambda: clock[0])
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    assert d.deliver_once() == 1
    attempt = w.members()["parser"]["pending_send"]
    # 它其实收到了，只是开始得慢：回合数变了，就等到 retry_by 再说
    w.set_status(term, "idle", turn=2)
    clock[0] = attempt["retry_at"] + 1
    assert d.deliver_once() == 0 and len(w.calls("send")) == 1
    w.ok("read", term=term)
    capsys.readouterr()
    assert d.deliver_once() == 0
    assert "已读到 #2" in capsys.readouterr().out
    assert "尚未确认" not in w.ok("status")
    clock[0] = attempt["retry_by"] + 1
    assert d.deliver_once() == 0 and len(w.calls("send")) == 1


def test_send_result_without_started_counts_as_delivered(w, monkeypatch):
    w.start()
    term = w.add("parser")
    w.set_status(term, "idle", turn=1)
    w.ok("post", "@parser look")
    hc = Hc()
    monkeypatch.setattr(hc, "send", lambda terminal, text: {"started": None, "status": "idle", "turn": 1})
    d = delivery.Delivery(store.Ensemble(w.dir), hc, recheck=0)
    assert d.deliver_once() == 1
    saved = w.members()["parser"]
    assert "pending_send" not in saved and saved["last_push"]["seq"] == 2


def test_member_that_never_starts_on_notices_is_reported_once(w, monkeypatch, capsys):
    """成员收到通知后一直没开始干活：重发到第三次，再点指挥的名，而且只报一次。"""
    w.start()
    term = w.add("parser")
    w.set_status(term, "done", turn=1)
    w.ok("post", "@parser look")
    w.hc_edit(lambda st: st.update(send_unstarted={term: 5}))
    clock = [1000.0]
    monkeypatch.setattr(delivery.time, "time", lambda: clock[0])
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)

    def resend():
        clock[0] = w.members()["parser"]["pending_send"]["retry_at"] + 1
        assert d.deliver_once() == 1

    assert d.deliver_once() == 1
    resend()
    resend()
    assert not [p for p in w.board() if p.get("kind") == "unreachable"]
    resend()  # 第三次重发也没开始
    report, = [p for p in w.board() if p.get("kind") == "unreachable"]
    hhmm = time.strftime("%H:%M", time.localtime(1000.0))
    assert report["mentions"] == ["conductor"] and report["agent"] == "场记" and report["member"] == "parser"
    assert all(s in report["text"] for s in (
        "[stall]", "parser", hhmm, "送出 4 次都没开始干活", "1 条帖子", "ens rotate parser", "ens dismiss parser"))
    assert "@" not in report["text"].replace("@conductor", "")
    assert f"收不到通知（从 {hhmm} 起）" in w.ok("status")
    # 之后按最长间隔继续试，不再发第二帖
    assert w.members()["parser"]["pending_send"]["retry_at"] == clock[0] + delivery.RETRY_UNSTARTED_MAX
    resend()
    assert len([p for p in w.board() if p.get("kind") == "unreachable"]) == 1
    capsys.readouterr()
    resend()  # 这次开始干活了
    assert d.deliver_once() == 0
    out = capsys.readouterr().out
    assert "又收到通知了" in out and "已通知" in out
    assert "unreachable" not in w.members()["parser"] and "收不到通知" not in w.ok("status")


def test_member_whose_agent_exited_or_terminal_vanished_is_reported_at_once(w, monkeypatch, capsys):
    w.start()
    a = w.add("a")
    b = w.add("b")
    w.set_status(a, "done", turn=1)
    w.set_status(b, "done", turn=1)
    w.hc_edit(lambda st: (st["terminals"][a].update(state="finished", exit_code=1),
                          st["terminals"].pop(b)))
    w.ok("post", "@a @b look")
    w.ok("post", "@a again")
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    assert d.deliver_once() == 0
    reports = {p["member"]: p for p in w.board() if p.get("kind") == "unreachable"}
    assert "agent 已退出，退出码 1" in reports["a"]["text"] and "2 条帖子" in reports["a"]["text"]
    assert "终端不在了" in reports["b"]["text"] and "1 条帖子" in reports["b"]["text"]
    assert d.deliver_once() == 0 and d.deliver_once() == 0
    assert len([p for p in w.board() if p.get("kind") == "unreachable"]) == 2 and not w.calls("send")
    status = w.ok("status")
    assert status.count("收不到通知") == 2
    # 离场或换了终端后，记录随之去掉，不再算收不到通知
    w.ok("dismiss", "b")
    m = w.members()["a"]
    e = store.Ensemble(w.dir)
    members = e.members()
    members["a"]["terminal"] = w.add("a2")  # 模拟 ens model / rotate 换了终端
    e.save_members(members)
    d.deliver_once()
    assert "unreachable" not in w.members()["a"] and "unreachable" not in w.members()["b"]
    assert m["unreachable"]["terminal"] == a


# 点名指挥的帖子很久没读：先唤醒，再让用户在看板上看到 ---------------------------------------------------

def unread_posts(w, kind):
    return [p for p in w.board() if p.get("kind") == kind]


def unread_setup(w, ages=(20, 18)):
    """一位成员发了几条点名指挥的帖子，最早的一条 ages[0] 分钟前，指挥终端在工作且没动静。"""
    w.start()
    parser = w.add("parser")
    for _ in ages:
        w.ok("post", "@conductor 看一下", term=parser)
    board = store.Ensemble(w.dir).board_path
    rows = [json.loads(line) for line in board.read_text().splitlines()]
    stamp = lambda minutes: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - minutes * 60))
    ours = [r for r in rows if r["agent"] == "parser" and "conductor" in r["mentions"]]
    for row, age in zip(ours, ages):
        row["time"] = stamp(age)
    board.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    ens = store.Ensemble(w.dir)
    old = time.time_ns() - 40 * 60 * 10**9
    os.utime(w.dir / conductor_activity.FILE, ns=(old, old)) if (w.dir / conductor_activity.FILE).exists() else None
    return ens, parser, delivery.Delivery(ens, Hc())


def test_unread_mentions_wake_the_working_conductor_then_tell_the_user(w):
    ens, parser, d = unread_setup(w)
    working = Hc().get("t1")
    assert working["status"]["state"] == "working"
    d.check_conductor_unread(time.time(), working)
    wake, = unread_posts(w, "conductor_unread")
    assert wake["agent"] == "场记" and wake["mentions"] == ["conductor"] and "ens read" in wake["text"]
    sent = once(w)  # 指挥在工作，唤醒也送进去，而且文字是唤醒
    assert sent and sent[0][0] == "t1" and "Wake-up" in sent[0][1] and f"#{wake['seq']}" in sent[0][1]
    # 唤醒只发一次，用户那一步要再等一段时间
    d._next_unread = 0
    d.check_conductor_unread(time.time() + 300, working)
    assert len(unread_posts(w, "conductor_unread")) == 1 and not unread_posts(w, "conductor_unread_user")
    d._next_unread = 0
    d.check_conductor_unread(time.time() + 11 * 60, working)
    flag, = unread_posts(w, "conductor_unread_user")
    assert flag["mentions"] == [] and flag["unread_count"] == 2 and flag["unread_first"] < flag["unread_last"]
    d._next_unread = 0
    d.check_conductor_unread(time.time() + 40 * 60, working)
    assert len(unread_posts(w, "conductor_unread_user")) == 1
    # 重启后不重发
    restarted = delivery.Delivery(ens, Hc())
    restarted.check_conductor_unread(time.time() + 50 * 60, working)
    assert len(unread_posts(w, "conductor_unread")) == 1 and len(unread_posts(w, "conductor_unread_user")) == 1


def test_unread_rule_stays_quiet_for_a_conductor_that_reads_or_is_busy_but_active(w):
    ens, parser, d = unread_setup(w)
    working = Hc().get("t1")
    # 才 14 分钟的不算
    d.check_conductor_unread(time.time() - 6 * 60, working)
    assert not unread_posts(w, "conductor_unread")
    # 指挥刚运行过 ens 命令：它在用 ens，只是没读
    d._next_unread = 0
    w.ok("--help")
    d.check_conductor_unread(time.time() + 60, working)
    assert not unread_posts(w, "conductor_unread")
    # 指挥正在前台 ens wait：它在等
    d._next_unread = 0
    os.utime(w.dir / conductor_activity.FILE, ns=(1, 1))
    held = (w.dir / conductor_activity.FILE).open("rb")
    import fcntl
    fcntl.flock(held, fcntl.LOCK_SH)
    try:
        d.check_conductor_unread(time.time() + 3600, working)
    finally:
        held.close()
    assert not unread_posts(w, "conductor_unread")


def test_one_old_mention_is_not_enough_unless_it_is_a_done_or_blocked_post(w):
    ens, parser, d = unread_setup(w, ages=(40,))
    working = Hc().get("t1")
    os.utime(w.dir / conductor_activity.FILE, ns=(1, 1)) if (w.dir / conductor_activity.FILE).exists() else None
    d.check_conductor_unread(time.time(), working)
    assert not unread_posts(w, "conductor_unread")
    w.ok("post", "@conductor [blocked] 要你定", term=parser)
    board = ens.board_path
    rows = [json.loads(line) for line in board.read_text().splitlines()]
    rows[-1]["time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 20 * 60))
    board.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    d._next_unread = 0
    d.check_conductor_unread(time.time(), working)
    assert len(unread_posts(w, "conductor_unread")) == 1


def test_unread_state_clears_when_the_conductor_reads(w):
    ens, parser, d = unread_setup(w)
    working = Hc().get("t1")
    d.check_conductor_unread(time.time(), working)
    assert (w.dir / "conductor-unread.json").exists()
    w.ok("read")
    d._next_unread = 0
    d.check_conductor_unread(time.time() + 11 * 60, working)
    assert not unread_posts(w, "conductor_unread_user")
    assert json.loads((w.dir / "conductor-unread.json").read_text()) == {}
    # 唤醒帖自己不算未读：读完以后不会再来一轮
    d._next_unread = 0
    d.check_conductor_unread(time.time() + 3600, working)
    assert len(unread_posts(w, "conductor_unread")) == 1
