from datetime import datetime, timedelta

from ensemble import ops


def row(output, name):
    return next(line for line in output.splitlines() if line.startswith(name + " "))


def test_no_mentions(w):
    w.start()
    assert row(w.ok("status"), "conductor").endswith("-")
    w.ok("post", "没有点名")
    out = w.ok("status")
    assert "待回" in out and row(out, "conductor").split()[-3:] == ["#1", "-", "-"]


def test_any_post_clears_mentions_but_read_does_not(w):
    w.start()
    dev = w.add("dev")
    w.ok("post", "@dev 进展？")
    w.ok("read", term=dev)
    assert "1 条，最早" in row(w.ok("status"), "dev")
    w.ok("post", "进展", term=dev)
    assert row(w.ok("status"), "dev").endswith("-")


def test_oldest_of_multiple_waits_and_old_question(w, monkeypatch):
    w.start()
    dev = w.add("dev")
    docs = w.add("docs")
    w.ok("ask", "是否继续？")
    w.ok("post", "开始", term=docs)
    w.ok("post", "开始")
    ago = datetime.now() - timedelta(minutes=10)
    monkeypatch.setattr(ops, "now", lambda: str(ago)[:19])
    w.ok("post", "@conductor @docs 确认", term=dev)
    seq = w.board()[-1]["seq"]
    w.ok("post", "@conductor 补充", term=dev)
    out = w.ok("status")
    assert "等用户决定：1" in out
    assert "2 条，最早 10 分钟前" in row(out, "conductor")
    assert "1 条，最早 10 分钟前" in row(out, "docs")
    assert out.count("点名没回") == 1
    assert f"conductor 有 2 条点名没回，最早的是 #{seq}（来自 dev，10 分钟前）" in out


def test_dismissed_member_has_no_wait_even_in_all(w):
    w.start()
    w.add("dev")
    w.ok("dismiss", "dev")
    assert row(w.ok("status", "--all"), "dev").split()[-2:] == ["-", "-"]


def test_all_uses_recorded_mentions_only(w):
    w.start()
    dev = w.add("dev")
    w.ok("post", "准备好", term=dev)
    w.ok("ask", "@all 不通知")
    assert row(w.ok("status"), "dev").endswith("-")
    w.ok("post", "@all 开始")
    out = w.ok("status")
    assert "1 条，最早" in row(out, "dev")
    assert row(out, "conductor").endswith("-")


def test_briefs_and_system_mentions_need_no_reply(w, monkeypatch):
    w.start()
    monkeypatch.setattr(ops, "now", lambda: str(datetime.now() - timedelta(minutes=10))[:19])
    w.add("dev")
    w.ok("task", "新任务")
    w.ok("post", "@dev 做这个", "--task", "E-2")
    w.ok("rotate", "dev")
    assert w.board()[-1]["mentions"] == ["dev"]
    out = w.ok("status")
    assert row(out, "dev").endswith("-") and "点名没回" not in out


def test_warning_only_after_five_minutes(w, monkeypatch):
    from ensemble import waits

    class Clock(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 12, 13, 10, 5, 0)

    monkeypatch.setattr(waits, "datetime", Clock)
    monkeypatch.setenv("ENSEMBLE_LANG", "en")
    w.start()
    monkeypatch.setattr(ops, "now", lambda: "2026-12-13 10:00:00")
    w.add("dev")
    w.ok("post", "@dev progress?")
    assert "unanswered" not in w.ok("status")
    monkeypatch.setattr(Clock, "now", lambda: datetime(2026, 12, 13, 10, 5, 1))
    out = w.ok("status")
    assert "Awaiting reply" in out
    assert "dev has 1 unanswered mention (#2 from conductor, 5 min ago)." in out
