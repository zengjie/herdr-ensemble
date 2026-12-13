"""ens drop：指挥作废任务。"""
import re


def test_drop_marks_the_task_dropped_and_tells_the_owner(w):
    w.start()
    term = w.add("dev")
    out = w.ok("drop", "E-1", "需求取消了")
    assert "E-1 已作废" in out and "dev" in out
    t = w.tasks()["E-1"]
    assert t["state"] == "dropped"
    post = w.board()[-1]
    assert post["text"] == "@dev [dropped] E-1 需求取消了" and post["mentions"] == ["dev"] and post["task"] == "E-1"
    assert w.members()["dev"]["task"] is None
    assert "dropped" in w.ok("tasks")


def test_drop_an_open_task_without_reason_notifies_nobody(w):
    w.start()
    w.ok("task", "还没人接的")
    out = w.ok("drop", "E-1")
    assert "没有通知到谁" in out
    assert w.tasks()["E-1"]["state"] == "dropped"
    assert w.board()[-1]["text"] == "[dropped] E-1" and w.board()[-1]["mentions"] == []


def test_drop_after_the_owner_left_still_works(w):
    w.start()
    w.add("dev")
    w.ok("dismiss", "dev", "--force")
    assert w.tasks()["E-1"]["state"] == "open"
    w.ok("drop", "E-1", "不要了")
    assert w.tasks()["E-1"]["state"] == "dropped"


def test_accepted_and_already_dropped_tasks_cannot_be_dropped(w):
    w.start()
    term = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] 做完了", term=term)
    w.ok("accept", "E-1")
    code, _, err = w.ens("drop", "E-1")
    assert code and "已经接受" in err and w.tasks()["E-1"]["state"] == "accepted"
    w.ok("task", "另一个")
    w.ok("drop", "E-2")
    code, _, err = w.ens("drop", "E-2")
    assert code and "已经作废" in err
    code, _, err = w.ens("drop", "E-9")
    assert code and "E-9" in err


def test_only_the_conductor_can_drop(w):
    w.start()
    term = w.add("dev")
    code, _, err = w.ens("drop", "E-1", term=term)
    assert code and "只有指挥" in err
    assert w.tasks()["E-1"]["state"] == "claimed"


def test_a_dropped_task_is_not_reopened_when_its_owner_leaves(w):
    w.start()
    w.add("dev")
    w.ok("drop", "E-1", "取消")
    w.ok("dismiss", "dev", "--force")
    assert w.tasks()["E-1"]["state"] == "dropped"


def test_drop_in_english(w):
    w.ok("new", "T", "--lang", "en")
    w.ok("task", "x")
    out = w.ok("drop", "E-1", "no longer needed")
    assert "Dropped E-1" in out and "nobody was notified" in out and not re.search(r"[一-鿿]", out)
    code, _, err = w.ens("drop", "E-1")
    assert code and "already dropped" in err and not re.search(r"[一-鿿]", err)
    assert "drop" in w.ok("drop", "--help")
