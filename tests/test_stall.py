"""场记用假 hc 取状态，测试直接推进单调时间。"""
from ensemble import delivery, stall, store
from ensemble.hc import Hc


def setup_delivery(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_STALL_AFTER", "10")
    w.start()
    worker = w.add("worker")
    w.set_status(worker, "idle", turn=1)
    w.set_status("t1", "done")
    return delivery.Delivery(store.Ensemble(w.dir), Hc()), worker


def reports(w):
    return [p for p in w.board() if p["agent"] == "场记"]


def test_working_prevents_alert_and_post_after_close_wakes(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    d.check_stall(0)
    w.set_status(worker, "working")
    d.check_stall(10)
    w.set_status(worker, "idle")
    w.set_status("t1", "working")
    d.check_stall(20)
    w.set_status("t1", "idle")
    d.check_stall(29)
    assert not reports(w)
    w.ok("post", "[done] 收尾")
    d.check_stall(30)
    d.check_stall(100)
    assert not reports(w)
    w.ok("post", "@worker 重开")
    d.check_stall(101)
    assert reports(w)[0]["mentions"] == ["worker"]


def test_results_take_priority_and_notice_is_delivered(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    w.ok("post", "[checkpoint] 一", term=worker)
    w.ok("post", "[done] 二", term=worker)
    w.ok("post", "其他", term=worker)
    w.ok("post", "@conductor 请看", term=worker)
    d.check_stall(0)
    d.check_stall(10)
    p, = reports(w)
    assert p["mentions"] == ["conductor"]
    assert p["text"].startswith("@conductor [stall]")
    assert "#2" in p["text"] and "#3" in p["text"] and "#4" in p["text"] and "#5" not in p["text"]
    assert w.board()[1]["time"][-8:-3] in p["text"]
    assert d.deliver_once() == 1
    assert w.calls("send")[-1]["argv"][-2] == "t1"


def test_unread_before_retry_then_escalate(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    w.ok("post", "@conductor 进度", term=worker)
    w.ok("post", "@worker [done] 再看看")
    w.ok("read", term=worker)
    w.set_status(worker, "blocked")
    d.check_stall(0)
    d.check_stall(10)
    assert "未读" in reports(w)[0]["text"] and "#2" in reports(w)[0]["text"]
    w.ok("read")
    d.check_stall(20)
    assert reports(w)[1]["mentions"] == ["worker"]
    d.check_stall(30)
    p = reports(w)[2]
    assert p["mentions"] == ["conductor"]
    assert "worker" in p["text"] and "blocked" in p["text"] and "#3" in p["text"]
    d.check_stall(40)
    assert len(reports(w)) == 3


def test_reply_clears_mention_and_summary_lists_progress(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    other = w.add("other")
    w.ok("post", "@worker @other 看一下")
    w.ok("read", term=worker)
    w.ok("post", "收到", term=worker)
    w.ok("post", "好", term=other)
    w.ok("read")
    d.check_stall(0)
    d.check_stall(10)
    p, = reports(w)
    assert p["mentions"] == ["conductor"]
    for part in ("worker", "#3", "other", "#2", "conductor", "#5", "E-1", "E-2", "claimed"):
        assert part in p["text"]


def test_retry_after_three_ticks_and_sleep_only_after_last_alert(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    for t in range(0, 81, 10):
        d.check_stall(t)
        assert len(reports(w)) == sum(t >= tick for tick in (10, 20, 50))
    before = len(w.calls("get"))
    d.poke()
    d.check_stall(90)
    assert len(w.calls("get")) == before
    w.ok("post", "我处理好了", term=worker)
    d.check_stall(91)
    assert len(reports(w)) == 4


def test_change_allows_early_repeat_but_three_is_limit(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)

    rounds = []

    def check(t):
        d.check_stall(t)
        rounds.append((t, d._history, [p["seq"] for p in reports(w)]))

    w.ok("post", "完成", term=worker)
    check(0)
    check(10)
    w.set_status(worker, "error")
    check(20)
    w.ok("post", "有进展吗")
    check(30)
    assert len(reports(w)) == 3, rounds
    w.set_status(worker, "idle")
    check(40)
    assert len(reports(w)) == 3, rounds


def test_long_work_does_not_go_dormant(w, monkeypatch):
    monkeypatch.setattr(stall, "DORMANT_TICKS", 2)
    d, worker = setup_delivery(w, monkeypatch)
    w.set_status(worker, "working")
    for t in range(0, 51, 10):
        d.check_stall(t)
    assert not reports(w)
    w.set_status(worker, "idle")
    d.check_stall(60)
    assert reports(w)[0]["mentions"] == ["worker"]


def test_default_threshold_and_dismissed_member(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_STALL_AFTER", raising=False)
    w.start()
    w.add("gone")
    w.ok("post", "@gone 继续")
    w.ok("dismiss", "gone")
    w.set_status("t1", "idle")
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d.check_stall(0)
    d.check_stall(179)
    assert not reports(w)
    d.check_stall(180)
    assert not reports(w)
    w.add("new")
    d.check_stall(181)
    assert reports(w)[0]["mentions"] == ["new"]


def test_delivery_loop_posts_and_sends_notice(w, monkeypatch):
    import os
    import subprocess
    import sys
    import time

    w.start()
    w.set_status("t1", "idle")
    worker = w.add("worker")
    w.ok("post", "完成", term=worker)
    env = dict(os.environ, ENSEMBLE_STALL_AFTER="0.1", ENSEMBLE_TICK="0.05")
    with subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name], env=env) as proc:
        try:
            end = time.monotonic() + 10
            while not w.members()["conductor"]["last_nudged_seq"] and time.monotonic() < end:
                time.sleep(0.05)
            assert w.members()["conductor"]["last_nudged_seq"] == reports(w)[0]["seq"] == 3
        finally:
            w.ok("end", "--dismiss-all")
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise


def test_chain_reports_root_and_sequence_numbers(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    other = w.add("other")
    third = w.add("third")
    w.ok("post", "等待 other 的接口", term=worker)
    w.ok("post", "等 third 出结果", term=other)
    w.ok("post", "还没好", term=third)
    w.ok("read")
    d.check_stall(0)
    d.check_stall(10)
    p, = reports(w)
    assert p["mentions"] == ["conductor"]
    for part in ("worker 等 other", "other 等 third", "#4", "#5", "源头是 third"):
        assert part in p["text"]


def test_unread_addressed_to_peer_counts_but_read_result_does_not(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    w.add("other")
    w.ok("post", "[done] 完成", term=worker)
    w.ok("read")
    w.ok("post", "@other 看看", term=worker)
    d.check_stall(0)
    d.check_stall(10)
    p, = reports(w)
    assert "#4" in p["text"] and "#3" not in p["text"] and "没点" in p["text"]


def test_chain_can_use_task_dependencies(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    w.ok("task", "测试接口", "--blocked-by", "E-1")
    other = w.add("other", task="E-2")
    w.ok("post", "接口未完成", term=worker)
    w.ok("post", "尚未开始", term=other)
    w.ok("read")
    d.check_stall(0)
    d.check_stall(10)
    p, = reports(w)
    assert "other 等 worker" in p["text"] and "#2" in p["text"]


def test_cycle_names_both_links_without_guessing_a_root(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    other = w.add("other")
    w.ok("post", "等 other", term=worker)
    w.ok("post", "等 worker", term=other)
    w.ok("read")
    d.check_stall(0)
    d.check_stall(10)
    p, = reports(w)
    assert "循环" in p["text"] and "#3" in p["text"] and "#4" in p["text"]


def test_dormant_threshold_does_not_interrupt_pending_alerts(w, monkeypatch):
    monkeypatch.setattr(stall, "DORMANT_TICKS", 2)
    d, worker = setup_delivery(w, monkeypatch)
    w.ok("post", "新结果", term=worker)
    for t in range(0, 71, 10):
        d.check_stall(t)
        assert len(reports(w)) == sum(t >= tick for tick in (10, 40, 70))


def test_waiting_for_user_suppresses_stall_until_last_answer(w, monkeypatch):
    d, worker = setup_delivery(w, monkeypatch)
    w.ok("ask", "颜色？")
    w.ok("ask", "字体？")
    w.ok("answer", "Q-1", "红")
    d.check_stall(0)
    d.check_stall(10)
    assert not reports(w)
    w.ok("answer", "Q-2", "宋体", "--user", "-e", w.dir.name, term=None)
    d.check_stall(20)
    assert reports(w)


def test_stall_post_lists_at_most_ten_entries_and_stays_short():
    # With hundreds of accepted tasks and several stalled members, the stall post must stay short.
    members = {"conductor": {"last_read_seq": 5, "dismissed": False}}
    members.update({f"m{i}": {"last_read_seq": i, "dismissed": False} for i in range(14)})
    tasks = [{"id": f"E-{i}", "state": "accepted", "owner": None, "blocked_by": [], "brief_seq": 0}
             for i in range(1, 464)]
    tasks.append({"id": "E-464", "state": "claimed", "owner": None, "blocked_by": [], "brief_seq": 0})
    posts = [{"seq": 1, "agent": "conductor", "text": "go", "time": "2026-12-16 23:04:00", "mentions": []},
             {"seq": 2, "agent": "m1", "text": "hi", "time": "2026-12-16 23:04:30", "mentions": []}]
    members["conductor"]["last_read_seq"] = 2
    states = {name: "idle" for name in members}
    history, text = stall.check(stall.History(), posts, members, tasks, states)
    assert text.startswith("@conductor [stall]")
    assert len(text) <= stall.MAX_CHARS
    assert text.count("accepted") <= stall.MAX_ENTRIES
    assert "E-464 claimed" in text and "E-1 accepted" not in text.split("E-464")[0]
    assert "另有 454 项" in text and "另有 5 项" in text
    # a long run of unread posts is capped the same way
    many = [{"seq": n, "agent": "m1", "text": "x", "time": "2026-12-16 23:05:00", "mentions": []}
            for n in range(3, 40)]
    members["conductor"]["last_read_seq"] = 2
    _, text = stall.check(stall.History(), posts + many, members, [], states)
    assert len(text) <= stall.MAX_CHARS and "另有 27 项" in text
