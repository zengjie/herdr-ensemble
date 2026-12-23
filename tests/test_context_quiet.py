"""成员只有一项任务、交了之后，场记不再提醒指挥换人；领到第二项任务时照常提醒（survey-2026-12-22-172651 第 2 条）。

12-22 一场 agy 指挥的合奏里，场记在 6.5 小时里给指挥发了 28 条成员的 [context] 提醒：16 条第一道线提醒发在成员刚交
[done] 之后，下一两条帖子就是验收和离场；指挥一次也没有运行 ens rotate。
"""
import json

from ensemble import context, delivery, store
from ensemble.hc import Hc

from test_context import assistant, catalog, claude_session, grow, home, report_done, scribe  # noqa: F401  (home 是夹具)


def setup(w, home, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT", raising=False)
    monkeypatch.setenv("ENSEMBLE_STALL_AFTER", "10")
    catalog(home, {"claude-test": 1_000_000})
    w.start()
    term = w.add("dev")
    path = claude_session(home, w.members()["dev"]["session_id"], [assistant("m1", (1, 50000, 0))])
    return delivery.Delivery(store.Ensemble(w.dir), Hc()), path, term


def test_member_with_one_reported_task_gets_no_reminder_until_it_is_given_another(w, home, monkeypatch):
    d, path, term = setup(w, home, monkeypatch)
    d.check_context(0)
    grow(path, 1, 450000)  # 过了第一道线 400000
    report_done(w, d, term, "done")
    assert not scribe(w)
    grow(path, 1, 850000)  # 交了之后又过了第二道线：也不发
    d.check_context(20)
    assert not scribe(w)
    entry = json.loads((w.dir / "context.json").read_text())["members"]["dev"]
    assert not entry["reminded"] and not entry["reminded2"]
    w.ok("accept", "E-1")
    d.deliver_once()
    d.check_context(30)
    assert not scribe(w)
    # 指挥给它第二项任务：它成了长期在场的成员，两道线都还在线以上
    w.ok("assign", "dev", "再做一件事")
    d.deliver_once()
    d.check_context(31)
    [post] = scribe(w)
    assert "超过了第二道线 800000" in post["text"] and "E-2" in post["text"]
    # 第二项也交了：越线标记还在，不重复
    report_done(w, d, term, "done", now=40)
    assert len(scribe(w)) == 1


def test_new_task_is_a_task_boundary_for_the_first_line(w, home, monkeypatch):
    d, path, term = setup(w, home, monkeypatch)
    d.check_context(0)
    grow(path, 1, 450000)
    report_done(w, d, term, "done")
    w.ok("accept", "E-1")
    w.ok("assign", "dev", "再做一件事")
    d.deliver_once()
    d.check_context(5)  # 没到场记周期，领到新任务也马上量
    [post] = scribe(w)
    for words in ("dev 刚领到新任务 E-2", "超过了 400000", "ens rotate dev", "让它继续"):
        assert words in post["text"], words
    assert "刚报告了任务" not in post["text"]


def test_checkpoint_of_the_only_task_does_not_remind_on_the_first_line(w, home, monkeypatch):
    """12-22 #2456、#2457：成员第一项任务还没交 [done]，场记已建议换人，8 分钟后它就交了。
    第一道线不发；越过第二道线（离硬线近）照发。"""
    d, path, term = setup(w, home, monkeypatch)
    d.check_context(0)
    grow(path, 1, 450000)
    report_done(w, d, term, "checkpoint")
    assert not scribe(w)
    grow(path, 1, 850000)
    d.check_context(20)
    [post] = scribe(w)
    assert "超过了第二道线 800000" in post["text"]


def test_checkpoint_of_a_member_with_two_tasks_still_reminds(w, home, monkeypatch):
    d, path, term = setup(w, home, monkeypatch)
    d.check_context(0)
    report_done(w, d, term, "done")
    w.ok("accept", "E-1")
    w.ok("assign", "dev", "再做一件事")
    d.deliver_once()
    d.check_context(5)
    grow(path, 1, 450000)
    report_done(w, d, term, "checkpoint", now=10)
    [post] = scribe(w)
    assert "dev 刚报告了任务 E-2" in post["text"]


def test_finished_single_task():
    tasks = [{"id": "E-1", "owner": "a", "state": "reported"}, {"id": "E-2", "owner": "b", "state": "claimed"},
             {"id": "E-3", "owner": "c", "state": "accepted"}, {"id": "E-4", "owner": "c", "state": "reported"},
             {"id": "E-5", "owner": "d", "state": "dropped"}, {"id": "E-6", "owner": None, "state": "open"}]
    assert context.finished_single_task(tasks) == {"a", "d"}
