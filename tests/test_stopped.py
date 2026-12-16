"""场记的第二条巡查：成员结束回合却没交付。时间由测试直接传入。"""
import json

from ensemble import delivery, store
from ensemble.hc import Hc


def setup(w, monkeypatch, status="done"):
    monkeypatch.setenv("ENSEMBLE_STOPPED_AFTER", "180")
    monkeypatch.setenv("ENSEMBLE_STOPPED_REPORT_AFTER", "300")
    monkeypatch.setenv("ENSEMBLE_STOPPED_ERROR_AFTER", "60")
    monkeypatch.setenv("ENSEMBLE_STOPPED_ERROR_REPORT_AFTER", "120")
    monkeypatch.setenv("ENSEMBLE_STOPPED_CHECK", "0")
    w.start()
    worker = w.add("worker")
    w.ok("read", term=worker)
    w.set_status(worker, status, turn=1)
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    return d, worker


def conductor(w):
    return Hc().get("t1")


def sends(w, terminal):
    return [c["argv"][-1] for c in w.calls("send") if c["argv"][-2] == terminal]


def reports(w):
    return [p for p in w.board() if p.get("kind") == "stopped"]


def test_nudge_then_one_report_to_the_conductor(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1179, conductor(w))
    assert not sends(w, worker)
    d.check_stopped(1180, conductor(w))
    text, = sends(w, worker)
    assert "ended your turn without delivering task E-1" in text and "blocked" in text and "done post" in text
    assert text.startswith("[Ensemble notice")
    assert not reports(w)
    d.check_stopped(1479, conductor(w))
    assert not reports(w)
    d.check_stopped(1480, conductor(w))
    p, = reports(w)
    assert p["mentions"] == ["conductor"] and p["agent"] == "场记" and "worker" in p["text"] and "E-1" in p["text"]
    d.check_stopped(5000, conductor(w))
    assert len(sends(w, worker)) == 1 and len(reports(w)) == 1


def test_state_survives_a_delivery_restart(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    d.check_stopped(1000, conductor(w))
    d2 = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d2.check_stopped(1180, conductor(w))
    assert len(sends(w, worker)) == 1
    d3 = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d3.check_stopped(1480, conductor(w))
    d3.check_stopped(1481, conductor(w))
    assert len(reports(w)) == 1 and len(sends(w, worker)) == 1


def test_working_again_resets_and_a_new_stop_is_nudged_again(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1180, conductor(w))
    w.set_status(worker, "working", turn=2)
    d.check_stopped(1200, conductor(w))
    assert "stopped" not in w.members()["worker"]
    w.set_status(worker, "idle", turn=2)
    d.check_stopped(1300, conductor(w))
    d.check_stopped(1480, conductor(w))
    assert len(sends(w, worker)) == 2 and not reports(w)


def test_a_turn_between_checks_resets_before_the_nudge(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    d.check_stopped(1000, conductor(w))
    w.set_status(worker, "idle", turn=2)
    d.check_stopped(1180, conductor(w))
    assert not sends(w, worker)


def test_delivering_posts_count_and_other_posts_do_not(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    w.ok("post", "@conductor 进度很顺利", term=worker)
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1180, conductor(w))
    assert len(sends(w, worker)) == 1
    w.ok("post", "@conductor [blocked] 缺材料", term=worker)
    d.check_stopped(1300, conductor(w))
    d.check_stopped(2000, conductor(w))
    assert len(sends(w, worker)) == 1 and not reports(w)


def test_checkpoint_counts_but_a_return_starts_over(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    w.ok("post", "@conductor [checkpoint] 一半", term=worker)
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1200, conductor(w))
    assert not sends(w, worker)
    w.ok("post", "@conductor [done] 完", term=worker)
    w.ok("return", "E-1", "再来")
    w.ok("read", term=worker)
    d.check_stopped(1300, conductor(w))
    d.check_stopped(1500, conductor(w))
    assert len(sends(w, worker)) == 1


def test_unread_mentions_waiting_and_other_states_are_left_alone(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    w.ok("post", "@worker 看一下")
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1500, conductor(w))
    assert not sends(w, worker)
    w.ok("read", term=worker)
    w.set_status(worker, None)
    d.check_stopped(2000, conductor(w))
    d.check_stopped(2500, conductor(w))
    w.set_status(worker, "working")
    d.check_stopped(3000, conductor(w))
    d.check_stopped(3500, conductor(w))
    assert not sends(w, worker)


def test_ens_wait_conductor_dismissed_ended_and_lost_conductor_stay_quiet(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    import os
    def edit(fn):
        path = w.dir / "members.json"
        data = json.loads(path.read_text())
        fn(data["members"])
        path.write_text(json.dumps(data))
    edit(lambda m: m["worker"].update(waiter=os.getpid()))
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1500, conductor(w))
    edit(lambda m: m["worker"].pop("waiter"))
    d.check_stopped(2000, conductor(w))
    assert not sends(w, worker)
    d.check_stopped(2500, None)
    d.check_stopped(3000, None)
    assert not sends(w, worker) and not sends(w, "t1")
    edit(lambda m: m["worker"].update(dismissed=True))
    d.check_stopped(4000, conductor(w))
    d.check_stopped(4500, conductor(w))
    assert not sends(w, worker)


def test_status_shows_stopped_without_delivering(w, monkeypatch):
    d, worker = setup(w, monkeypatch)
    import time
    d.check_stopped(time.time() - 1000, conductor(w))
    d.check_stopped(time.time() - 1000 + 1, conductor(w))
    out = w.ok("status")
    assert "停了没交付 E-1" in out
    w.ok("post", "@conductor [done] 好了", term=worker)
    assert "停了没交付" not in w.ok("status")


CLAUDE_SCREEN = """⏺ Running 1 shell command
  ⎿  API Error: Connection lost mid-response
✻ Worked for 3m

────────────────────────────────────────
❯
────────────────────────────────────────
  Opus 5.5  [██░░░░░░░░] 28%
  ⏵⏵ auto mode on (shift+tab to cycle)"""


def test_error_is_nudged_after_a_minute_then_reported_with_the_last_line(w, monkeypatch):
    d, worker = setup(w, monkeypatch, status="error")
    w.hc_edit(lambda st: st["terminals"][worker].update(screen=CLAUDE_SCREEN))
    w.ok("post", "@conductor [checkpoint] 一半", term=worker)  # 报错前发过 checkpoint 也要叫醒
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1059, conductor(w))
    assert not sends(w, worker)
    d.check_stopped(1060, conductor(w))
    text, = sends(w, worker)
    assert "Your last turn ended with an error" in text and "Continue where you stopped" in text and "E-1" in text
    w.set_status(worker, "error", turn=2)  # 通知开始的回合又报错了
    d.check_stopped(1179, conductor(w))
    assert not reports(w)
    d.check_stopped(1180, conductor(w))
    p, = reports(w)
    assert p["mentions"] == ["conductor"] and "worker" in p["text"] and "E-1" in p["text"]
    assert "API Error: Connection lost mid-response" in p["text"] and "auto mode" not in p["text"]
    d.check_stopped(3000, conductor(w))
    assert len(sends(w, worker)) == 1 and len(reports(w)) == 1


def test_error_that_resumes_is_not_reported(w, monkeypatch):
    d, worker = setup(w, monkeypatch, status="error")
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1060, conductor(w))
    w.set_status(worker, "working", turn=2)
    d.check_stopped(1100, conductor(w))
    assert "stopped" not in w.members()["worker"]
    d.check_stopped(1300, conductor(w))
    assert len(sends(w, worker)) == 1 and not reports(w)


def test_error_with_unread_mentions_is_left_to_the_mention_delivery(w, monkeypatch):
    d, worker = setup(w, monkeypatch, status="error")
    w.ok("post", "@worker 看一下")
    d.check_stopped(1000, conductor(w))
    d.check_stopped(1500, conductor(w))
    assert not sends(w, worker)


def test_last_line_is_capped_and_skips_the_input_box():
    from ensemble import stopped
    assert stopped.last_line(CLAUDE_SCREEN) == "⎿  API Error: Connection lost mid-response"
    assert stopped.last_line("ok\n" + "x" * 500) == "x" * 199 + "…"
    assert stopped.last_line("") == ""


def test_status_shows_how_long_a_member_has_been_in_error(w, monkeypatch):
    import time
    d, worker = setup(w, monkeypatch, status="error")
    w.hc_edit(lambda st: st["terminals"][worker].update(status_ms=int((time.time() - 7 * 60) * 1000)))
    assert "error 7 分钟" in w.ok("status")
