"""ens said: instructions and corrections recorded close together reach members in one post; --quiet; several entries per call."""
import json

from ensemble import memory, store


def test_entries_within_a_minute_are_announced_once_after_a_quiet_minute(w, monkeypatch):
    w.start()
    w.add("dev")
    w.add("docs")
    clock = [1000.0]
    monkeypatch.setattr(memory.time, "time", lambda: clock[0])
    out = w.ok("said", "别改标题", "--kind", "correction")
    assert "dev、docs 会收到一条合并通知" in out
    clock[0] += 30
    w.ok("said", "测试要在本地跑")
    clock[0] += 10
    w.ok("said", "我喜欢短句", "--kind", "preference")  # preferences are not announced
    said_posts = [p for p in w.board() if p.get("kind") == "said"]
    assert len(said_posts) == 3 and all(p["mentions"] == [] for p in said_posts)
    e = store.Ensemble(w.dir)
    clock[0] += 59
    assert memory.flush_notice(e) is None  # 59 seconds after the last entry (the preference): still waiting
    clock[0] += 1
    post = memory.flush_notice(e)
    assert post["kind"] == "said_notice" and sorted(post["mentions"]) == ["dev", "docs"]
    assert post["said"] == [2, 3] and "别改标题" in post["text"] and "测试要在本地跑" in post["text"]
    assert "我喜欢短句" not in post["text"]
    assert memory.flush_notice(e) is None  # sent once
    # a later entry starts a new batch
    clock[0] += 5
    w.ok("said", "再说一句")
    clock[0] += 61
    assert memory.flush_notice(e)["said"] == [5]


def test_the_next_entry_sends_an_old_batch_when_the_scribe_has_not(w, monkeypatch):
    w.start()
    w.add("dev")
    clock = [1000.0]
    monkeypatch.setattr(memory.time, "time", lambda: clock[0])
    w.ok("said", "一")
    clock[0] += 120
    w.ok("said", "二")
    notices = [p for p in w.board() if p.get("kind") == "said_notice"]
    assert [p["said"] for p in notices] == [[2]]


def test_quiet_records_without_notifying_anyone(w, monkeypatch):
    w.start()
    w.add("dev")
    monkeypatch.setattr(memory.time, "time", lambda: 1000.0)
    out = w.ok("said", "--quiet", "以前说过的规矩", "--kind", "correction")
    assert "--quiet" in out and "合并通知" not in out
    assert w.board()[-1]["mentions"] == [] and w.board()[-1]["quiet"] is True
    assert not (w.dir / memory.NOTICE_FILE).exists()
    monkeypatch.setattr(memory.time, "time", lambda: 5000.0)
    assert memory.flush_notice(store.Ensemble(w.dir)) is None


def test_several_quotes_and_stdin_with_kind_prefix(w):
    w.start()
    w.ok("said", "第一句", "第二句", "--kind", "decision")
    text = "correction: 不要停 Herdr\n\npreference: 少用表格\n没写类别的一句\nnote: 冒号前不是类别\n"
    w.ok("said", "--quiet", "-", stdin=text)
    entries = json.loads((w.dir / "said.json").read_text())["entries"]
    got = [(x["quote"], x["kind"]) for x in entries if x["kind"] != "request"]
    assert got == [("第一句", "decision"), ("第二句", "decision"), ("不要停 Herdr", "correction"),
                   ("少用表格", "preference"), ("没写类别的一句", "instruction"), ("note: 冒号前不是类别", "instruction")]
