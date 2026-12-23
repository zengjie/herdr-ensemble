"""The project's own ticket system: detection, links between tasks and tickets, state changes at
start, accept, return and drop, the scribe's reminder, questions asked in the system and ens tickets.

The adapter here is invented for the tests: a folder `.toy-tickets` holding one JSON file per ticket.
"""
import json
from pathlib import Path

import pytest

from ensemble import tickets

STATES = {"todo": "not_started", "doing": "working", "review": "delivered", "closed": "finished",
          "parked": "left"}


class ToyTickets:
    """A ticket system made up for these tests. Tickets are `.toy-tickets/<ID>.json` files."""

    name = "toy"
    id_pattern = r"\bTK-\d+\b"

    def __init__(self):
        self.asked = []
        self.answers = {}
        self.acknowledged = []

    def _dir(self, found):
        return Path(found["root"]) / ".toy-tickets"

    def detect(self, cwd):
        folder = Path(cwd) / ".toy-tickets"
        if folder.is_dir() and any(folder.glob("TK-*.json")):
            return {"system": self.name, "label": "Toy (.toy-tickets)", "root": str(cwd), "records": ".toy-tickets"}
        return None

    def _ticket(self, found, path):
        data = json.loads(path.read_text())
        return {"id": path.stem, "path": str(path), "rel": f".toy-tickets/{path.name}", "title": data.get("title", ""),
                "kind": data.get("kind", "Ticket"), "state": data["state"],
                "meaning": STATES.get(data["state"], "unknown"),
                "blocked": [b for b in data.get("blocked", [])
                            if json.loads((self._dir(found) / f"{b}.json").read_text())["state"] != "closed"],
                "parent": data.get("parent"), "assignee": data.get("assignee")}

    def tickets(self, found):
        return [self._ticket(found, p) for p in sorted(self._dir(found).glob("TK-*.json"))]

    def find(self, found, ref):
        path = self._dir(found) / f"{ref.removesuffix('.json')}.json"
        return self._ticket(found, path) if path.is_file() else None

    def target(self, ticket, event):
        return {"start": "doing", "deliver": "review", "return": "doing", "close": "closed"}.get(event)

    def allowed(self, ticket):
        return list(STATES)

    def needs_user(self, ticket, state):
        return state == "closed"

    def write(self, found, ticket, state, *, assignee=None, note=None):
        path = Path(ticket["path"])
        data = json.loads(path.read_text())
        data["state"] = state
        if assignee:
            data["assignee"] = assignee
        elif assignee == "":
            data.pop("assignee", None)
        if note:
            data.setdefault("notes", []).append(note)
        path.write_text(json.dumps(data))
        return self.find(found, ticket["id"])

    def parent_summary(self, found, ticket):
        if not ticket.get("parent"):
            return None
        children = [t for t in self.tickets(found) if t.get("parent") == ticket["parent"]]
        advancing = sum(t["meaning"] in ("not_started", "working", "delivered") for t in children)
        return {"parent": ticket["parent"], "advancing": advancing,
                "finished": sum(t["meaning"] == "finished" for t in children), "deferred": 0,
                "left": sum(t["meaning"] == "left" for t in children), "unknown": 0}

    def guidance(self, found):
        return ["- Toy tickets move todo → doing → review → closed."]

    def ask(self, found, ticket, ens_id, q, text, options):
        handle = {"id": f"toy-{len(self.asked) + 1}"}
        self.asked.append((handle["id"], ticket["id"] if ticket else None, text, options))
        return handle

    def reply(self, found, handle):
        return self.answers.get(handle["id"])

    def acknowledge(self, found, handle, answer, evidence):
        self.acknowledged.append((handle["id"], answer["mode"], evidence))

    def where_to_answer(self, found):
        return {"zh": "玩具面板", "en": "the toy panel"}

    def where_short(self, found):
        return {"zh": "玩具面板", "en": "the toy panel"}

    waiting = []

    def waiting_questions(self, found):
        return list(self.waiting)

    def is_protocol_file(self, found, rel):
        return rel.startswith(".toy-questions/")


@pytest.fixture
def toy(w):
    adapter = ToyTickets()
    tickets.register(adapter)
    folder = w.workdir / ".toy-tickets"
    folder.mkdir()
    for tid, data in {"TK-101": {"state": "todo", "title": "Sort the shelf", "parent": "plan-a"},
                      "TK-102": {"state": "todo", "title": "Paint the door", "parent": "plan-a"},
                      "TK-103": {"state": "todo", "title": "Fit the lock", "blocked": ["TK-102"]},
                      "TK-104": {"state": "closed", "title": "Old work"}}.items():
        (folder / f"{tid}.json").write_text(json.dumps(data))
    yield adapter
    tickets.unregister(adapter)


def ticket(w, tid):
    return json.loads((w.workdir / ".toy-tickets" / f"{tid}.json").read_text())


def deliver(w, term, task="E-1"):
    w.ok("post", "--task", task, "@conductor [done] 做完了", term=term)


# 检测 -----------------------------------------------------------------------


def test_new_records_the_system_and_status_shows_one_line(w, toy):
    w.start()
    meta = json.loads((w.dir / "ensemble.json").read_text())
    assert meta["tickets"]["system"] == "toy" and meta["tickets"]["root"] == str(w.workdir)
    assert "工单系统：Toy (.toy-tickets)" in w.ok("status")


def test_without_a_system_nothing_changes(w):
    w.start()
    assert "tickets" not in json.loads((w.dir / "ensemble.json").read_text())
    assert "工单系统" not in w.ok("status")
    assert "没有在" in w.ok("tickets")
    code, _, err = w.ens("task", "x", "--ticket", "TK-1")
    assert code and "没有在" in err


def test_guide_includes_the_section_only_when_detected(w, toy):
    w.start()
    out = w.ok("guide")
    assert "## Ticket system" in out and "Toy tickets move" in out and "ens tickets" in out
    section = tickets.guidance_for(tickets.Ensemble(w.dir))
    assert len(section.splitlines()) <= 25
    tickets.unregister(toy)
    assert "## Ticket system" not in w.ok("guide")
    tickets.register(toy)


def test_carry_over_summary_and_refresh_message_include_the_section(w, toy):
    w.start()
    assert "## Ticket system" in w.ok("status", "--carry-over")
    from ensemble import refresh
    assert "## Ticket system" in refresh.first_message(tickets.Ensemble(w.dir))


# 关联和开工 ---------------------------------------------------------------------


def test_add_with_ticket_links_starts_and_tells_the_member(w, toy):
    w.start()
    out = w.ok("add", "dev", "--agent", "claude", "--ticket", "TK-101", "整理架子")
    assert "TK-101：todo → doing" in out
    assert w.tasks()["E-1"]["tickets"] == ["TK-101"]
    assert ticket(w, "TK-101")["state"] == "doing" and ticket(w, "TK-101")["assignee"] == "dev"
    first = json.dumps(w.calls("run"), ensure_ascii=False)
    assert "TK-101 (doing, Ticket)" in first and "TK-101.json" in first
    assert "TK-101" in w.ok("tasks") and "TK-101 doing" in w.ok("show", "E-1")


def test_ids_in_the_brief_are_not_linked_and_one_line_names_them(w, toy):
    """12-17: a docs-sync task whose brief named three tickets got them linked, and its accept moved them."""
    w.start()
    out = w.ok("add", "dev", "--agent", "claude", "同步文档：TK-101、TK-102 仍开放，参考 TK-999")
    assert "tickets" not in w.tasks()["E-1"]
    assert ticket(w, "TK-101")["state"] == "todo" and "assignee" not in ticket(w, "TK-101")
    line = next(x for x in out.splitlines() if "TK-101" in x)
    assert "TK-102" in line and "TK-999" not in line and "--ticket TK-101 --ticket TK-102" in line
    assert "TK-999" not in out
    # a named ticket is linked; the others the brief mentions are still only named
    out = w.ok("add", "dev2", "--agent", "claude", "--ticket", "TK-101", "做 TK-101，之后 TK-102")
    assert w.tasks()["E-2"]["tickets"] == ["TK-101"]
    assert "--ticket TK-102" in out and "--ticket TK-101" not in out


def test_start_refuses_blocked_and_finished_tickets(w, toy):
    w.start()
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--ticket", "TK-103", "装锁")
    assert code and "TK-103" in err and "TK-102" in err
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--ticket", "TK-104", "旧活")
    assert code and "closed" in err
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--ticket", "TK-999", "没有这张")
    assert code and "TK-999" in err
    assert not w.tasks() and "dev" not in w.members()


def test_ids_only_named_in_the_brief_never_refuse_the_dispatch(w, toy):
    w.start()
    out = w.ok("add", "dev", "--agent", "claude", "做 TK-101；之后才轮到 TK-103（要等前置），别碰已完成的 TK-104")
    assert "tickets" not in w.tasks()["E-1"]
    assert "没有关联" in out and "TK-103" in out and "TK-104" in out
    assert ticket(w, "TK-103")["state"] == "todo" and "assignee" not in ticket(w, "TK-103")


def test_a_named_blocked_ticket_is_refused_with_a_way_through_that_keeps_its_state(w, toy):
    w.start()
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--ticket", "TK-103", "补证据")
    assert code and '--ticket-despite TK-103="' in err  # the copyable form is the whole option
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--ticket", "TK-103", "--ticket-despite", "TK-103", "补证据")
    assert code and not w.tasks()
    out = w.ok("add", "dev", "--agent", "claude", "--ticket", "TK-101", "--ticket", "TK-103",
               "--ticket-despite", "TK-103=只补证据，前置还没完", "整理并补证据")
    assert w.tasks()["E-1"]["tickets"] == ["TK-101", "TK-103"]
    assert w.tasks()["E-1"]["ticket_keep"] == {"TK-103": "只补证据，前置还没完"}
    assert ticket(w, "TK-101")["state"] == "doing"
    assert ticket(w, "TK-103")["state"] == "todo" and "assignee" not in ticket(w, "TK-103")
    assert "TK-103 只关联、不开工" in out and "只补证据，前置还没完" in out
    shown = w.ok("tickets")
    assert "TK-103" in shown
    assert not [line for line in shown.splitlines() if "TK-103" in line and "should" in line]


def test_ticket_despite_alone_links_a_blocked_ticket_and_an_unblocked_one_is_linked_normally(w, toy):
    w.start()
    out = w.ok("add", "dev", "--agent", "claude", "--ticket-despite", "TK-103=只补证据", "补证据")
    assert w.tasks()["E-1"]["tickets"] == ["TK-103"]
    assert w.tasks()["E-1"]["ticket_keep"] == {"TK-103": "只补证据"}
    assert ticket(w, "TK-103")["state"] == "todo" and "TK-103 只关联、不开工" in out
    out = w.ok("add", "dev2", "--agent", "claude", "--ticket-despite", "TK-101=没被挡", "整理")
    assert w.tasks()["E-2"]["tickets"] == ["TK-101"] and "ticket_keep" not in w.tasks()["E-2"]
    assert ticket(w, "TK-101")["state"] == "doing"  # started like a plain --ticket
    assert "TK-101 没有被前置挡住" in out
    code, _, err = w.ens("add", "dev3", "--agent", "claude", "--ticket-despite", "TK-104=x", "旧活")
    assert code and "TK-104" in err  # a finished ticket is still refused


def test_assign_with_a_blocked_ticket_follows_the_same_rules(w, toy):
    w.start()
    term = w.add("dev")
    deliver(w, term)
    w.ok("accept", "E-1")
    out = w.ok("assign", "dev", "第三件，TK-103 以后再做，别碰 TK-104")
    assert "没有关联" in out and "tickets" not in w.tasks()["E-2"]
    w.ok("read", term=term)
    deliver(w, term, "E-2")  # dev is free again, so the ticket rule is what refuses the next assign
    w.ok("accept", "E-2")
    code, _, err = w.ens("assign", "dev", "--ticket", "TK-103", "x")
    assert code and "--ticket-despite" in err


def test_task_and_assign_link_tickets(w, toy):
    w.start()
    term = w.add("dev")
    deliver(w, term)
    w.ok("accept", "E-1")
    w.ok("task", "刷门", "--ticket", "TK-102")
    assert w.tasks()["E-2"]["tickets"] == ["TK-102"] and ticket(w, "TK-102")["state"] == "todo"
    out = w.ok("assign", "dev", "--task", "E-2", "刷门")
    assert "TK-102：todo → doing" in out
    assert "TK-102 (doing" in w.board()[-1]["text"]


# 验收、打回、作废 ------------------------------------------------------------------


def test_accept_refuses_until_every_linked_ticket_is_decided(w, toy):
    w.start()
    (w.workdir / ".toy-tickets" / "TK-105.json").write_text(json.dumps({"state": "todo"}))
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    code, _, err = w.ens("accept", "E-1")
    assert code and w.tasks()["E-1"]["state"] == "reported" and ticket(w, "TK-101")["state"] == "doing"
    assert "TK-101" in err and "现在是 doing" in err
    assert "--ticket-state TK-101=review" in err and '--ticket-keep TK-101="原因"' in err
    assert "todo, doing, review, closed, parked" in err and "写 closed 还要加 --user-accepted" in err
    assert not [p for p in w.board() if p.get("kind") == "accept"]


def test_accept_moves_the_ticket_to_review(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    out = w.ok("accept", "E-1", "--ticket-state", "TK-101=review")
    assert "TK-101：doing → review" in out
    assert ticket(w, "TK-101")["state"] == "review"
    assert "TK-101：doing → review" in w.board()[-1]["text"]


def test_closing_needs_the_users_words(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    code, _, err = w.ens("accept", "E-1", "--ticket-state", "TK-101=closed")
    assert code and "--user-accepted" in err
    assert w.tasks()["E-1"]["state"] == "reported" and ticket(w, "TK-101")["state"] == "doing"
    out = w.ok("accept", "E-1", "--ticket-state", "TK-101=closed", "--user-accepted",
               w.said("TK-101 做得可以，关掉吧"))
    assert "TK-101：doing → closed" in out and "plan-a" in out and "推进中 1" in out
    data = ticket(w, "TK-101")
    assert data["state"] == "closed" and "TK-101 做得可以，关掉吧" in data["notes"][0]
    assert "TK-101 做得可以，关掉吧" in w.board()[-1]["text"]


def test_keep_records_the_reason_and_silences_the_disagreement(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    w.ok("accept", "E-1", "--ticket-keep", "TK-101=还有一半没做")
    assert ticket(w, "TK-101")["state"] == "doing"
    assert w.tasks()["E-1"]["ticket_keep"] == {"TK-101": "还有一半没做"}
    assert "还有一半没做" in w.board()[-1]["text"]
    assert tickets.disagreements(tickets.Ensemble(w.dir)) == []


def test_bad_options_are_refused_before_anything_changes(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    for argv, words in ((["--ticket-state", "TK-102=review"], "不是 E-1 关联的工单"),
                        (["--ticket-state", "TK-101=nope"], "不能写成"),
                        (["--ticket-state", "TK-101"], "工单=值"),
                        (["--ticket-state", "TK-101=review", "--ticket-keep", "TK-101=x"], "二选一"),
                        (["--user-accepted", "好"], "不是验收")):
        code, _, err = w.ens("accept", "E-1", *argv)
        assert code and words in err, (argv, err)
    assert w.tasks()["E-1"]["state"] == "reported" and ticket(w, "TK-101")["state"] == "doing"


def test_return_moves_review_back_and_refuses_closed(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    tickets_dir = w.workdir / ".toy-tickets"
    data = ticket(w, "TK-101")
    data["state"] = "review"
    (tickets_dir / "TK-101.json").write_text(json.dumps(data))
    out = w.ok("return", "E-1", "还差一点")
    assert "TK-101：review → doing" in out and ticket(w, "TK-101")["state"] == "doing"
    w.ok("read", term=term)
    deliver(w, term)
    data = ticket(w, "TK-101")
    data["state"] = "closed"
    (tickets_dir / "TK-101.json").write_text(json.dumps(data))
    code, _, err = w.ens("return", "E-1", "不对")
    assert code and "TK-101" in err and "--ticket-state" in err
    assert w.tasks()["E-1"]["state"] == "reported"
    w.ok("return", "E-1", "不对", "--ticket-state", "TK-101=doing")
    assert ticket(w, "TK-101")["state"] == "doing" and w.tasks()["E-1"]["state"] == "returned"


def test_drop_refuses_while_the_ticket_is_still_being_worked_on(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    code, _, err = w.ens("drop", "E-1", "不做了")
    assert code and "TK-101" in err and w.tasks()["E-1"]["state"] == "claimed"
    w.ok("drop", "E-1", "不做了", "--ticket-state", "TK-101=todo")
    assert ticket(w, "TK-101")["state"] == "todo" and w.tasks()["E-1"]["state"] == "dropped"


# 场记提醒 ----------------------------------------------------------------------


def test_the_scribe_reminds_once_after_ten_minutes_listing_at_most_five(w, toy):
    w.start()
    folder = w.workdir / ".toy-tickets"
    for n in range(201, 208):
        (folder / f"TK-{n}.json").write_text(json.dumps({"state": "todo"}))
        w.ok("task", f"活 {n}", "--ticket", f"TK-{n}")
    e = tickets.Ensemble(w.dir)
    tasks = e.tasks()
    for t in tasks["tasks"]:
        t["state"] = "accepted"
        # the accept decision on record: delivered; the files then went back to todo
        t["ticket_wrote"] = {tid: {"state": "review", "meaning": "delivered"} for tid in t["tickets"]}
    e.save_tasks(tasks)
    tickets.check(e, 1000.0)
    assert not [p for p in w.board() if p.get("kind") == "tickets_disagree"]
    tickets.check(e, 1000.0 + 9 * 60)
    assert not [p for p in w.board() if p.get("kind") == "tickets_disagree"]
    tickets.check(e, 1000.0 + 10 * 60 + 1)
    posts = [p for p in w.board() if p.get("kind") == "tickets_disagree"]
    assert len(posts) == 1 and posts[0]["mentions"] == ["conductor"]
    rows = [line for line in posts[0]["text"].splitlines() if line.startswith("- TK-")]
    assert len(rows) == 5 and "2 more" in posts[0]["text"]
    tickets.check(e, 1000.0 + 30 * 60)
    assert len([p for p in w.board() if p.get("kind") == "tickets_disagree"]) == 1


def test_ens_tickets_lists_links_and_disagreements(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    data = ticket(w, "TK-101")
    data["state"] = "todo"
    (w.workdir / ".toy-tickets" / "TK-101.json").write_text(json.dumps(data))
    out = w.ok("tickets")
    assert "Toy (.toy-tickets)" in out and "TK-101" in out and "E-1 claimed" in out
    assert "ens wrote doing here, but the file now says todo" in out  # a write that went missing is named
    assert "TK-102" not in out
    assert "TK-102" in w.ok("tickets", "--all") and "TK-104" not in w.ok("tickets", "--all")


def test_an_accepted_task_with_no_decision_on_record_is_a_neutral_note_and_the_scribe_stays_quiet(w, toy):
    w.start()
    w.ok("task", "活", "--ticket", "TK-101")
    e = tickets.Ensemble(w.dir)
    data = e.tasks()
    data["tasks"][0]["state"] = "accepted"  # accepted before accept asked for a decision
    e.save_tasks(data)
    found = tickets.disagreements(e)
    assert [(d["ticket"], d["neutral"]) for d in found] == [("TK-101", True)]
    out = w.ok("tickets")
    assert 'ens ticket TK-101=todo "' in out and "没有记下" in out
    assert "should be in review or done" not in out
    tickets.check(e, 1000.0)
    tickets.check(e, 1000.0 + 11 * 60)
    assert not [p for p in w.board() if p.get("kind") == "tickets_disagree"]
    w.ok("ticket", "TK-101=todo", "仍是 todo")  # the same state: recorded, nothing written
    assert tickets.disagreements(e) == []
    assert w.tasks()["E-1"]["ticket_set"]["TK-101"] == "仍是 todo" and ticket(w, "TK-101")["state"] == "todo"


def test_the_accept_refusal_is_logged_under_a_named_kind(w, toy):
    from ensemble import usage
    from ensemble.store import EnsembleError

    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    with pytest.raises(EnsembleError) as raised:
        tickets.plan(tickets.Ensemble(w.dir), w.tasks()["E-1"], "deliver", {}, {})
    assert usage.error_details(raised.value, None)[0] == "tickets_decide_head"
    put(w, "TK-101", state="closed")  # a refusal built from several lines (a finished ticket cannot go back)
    with pytest.raises(EnsembleError) as again:
        tickets.plan(tickets.Ensemble(w.dir), w.tasks()["E-1"], "return", {}, {})
    assert usage.error_details(again.value, None)[0] == "tickets_refuse_return"


def test_accepting_with_the_state_the_ticket_already_has_records_the_decision(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    w.ok("accept", "E-1", "--ticket-state", "TK-101=doing")
    assert "TK-101" in w.tasks()["E-1"]["ticket_keep"]
    assert tickets.disagreements(tickets.Ensemble(w.dir)) == []


def test_a_decision_on_record_that_the_file_contradicts_is_still_a_disagreement(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    w.ok("accept", "E-1", "--ticket-state", "TK-101=review")
    put(w, "TK-101", state="todo")  # a merge took the delivery back
    found = tickets.disagreements(tickets.Ensemble(w.dir))
    assert [(d["ticket"], d["why"], d["neutral"]) for d in found] == [("TK-101", "accepted", False)]


def test_ens_ticket_sets_and_clears_the_assignee(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    code, _, err = w.ens("ticket", "TK-101=doing", "x", "--assignee", "boss")
    assert not code and ticket(w, "TK-101")["assignee"] == "boss" and ticket(w, "TK-101")["state"] == "doing"
    assert w.tasks()["E-1"]["ticket_wrote"]["TK-101"]["assignee"] == "boss"
    out = w.ok("ticket", "TK-101=doing", "接手人清掉", "--assignee", "")
    assert "assignee" not in ticket(w, "TK-101") and "TK-101 的 Assignee：boss → -" in out
    assert "assignee" not in w.tasks()["E-1"]["ticket_wrote"]["TK-101"]
    assert tickets.disagreements(tickets.Ensemble(w.dir)) == []


# 丢失的写入 -----------------------------------------------------------------------


def put(w, tid, **changes):
    data = ticket(w, tid)
    data.update(changes)
    (w.workdir / ".toy-tickets" / f"{tid}.json").write_text(json.dumps(data))


def test_accept_shows_a_lost_write_and_writes_only_what_the_conductor_decides(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    assert w.tasks()["E-1"]["ticket_wrote"]["TK-101"]["state"] == "doing"
    put(w, "TK-101", state="todo")  # a merge put the old file back
    deliver(w, term)
    code, _, err = w.ens("accept", "E-1")
    assert code and "现在是 todo；ens 之前写过 doing" in err
    assert ticket(w, "TK-101")["state"] == "todo"  # nothing written while the conductor has not decided
    out = w.ok("accept", "E-1", "--ticket-keep", "TK-101=文档任务，票仍开放")
    assert ticket(w, "TK-101")["state"] == "todo" and "TK-101 保持 todo" in out
    assert tickets.disagreements(tickets.Ensemble(w.dir)) == []


def test_return_writes_back_only_a_lost_working_state(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    put(w, "TK-101", state="todo")
    deliver(w, term)
    out = w.ok("return", "E-1", "还差一点")
    assert "已按 ens 记下的重新写入" in out and ticket(w, "TK-101")["state"] == "doing"


def test_a_lost_state_that_is_not_working_is_reported_not_written(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    e = tickets.Ensemble(w.dir)
    tickets.remember(e, "E-1", tickets.linked(e, w.tasks()["E-1"])[0] | {"meaning": "delivered"}, "review")
    put(w, "TK-101", state="doing")
    lines = tickets.restore(e, e.tasks()["tasks"][0])
    assert ticket(w, "TK-101")["state"] == "doing"
    assert any("没有重写" in x for x in lines) and any('ens ticket TK-101=review' in x for x in lines)
    put(w, "TK-101", state="closed")  # moved on: left alone too
    assert ticket(w, "TK-101")["state"] == "closed" and tickets.restore(e, e.tasks()["tasks"][0])
    assert ticket(w, "TK-101")["state"] == "closed"
    del term


# ens ticket ---------------------------------------------------------------------


def test_ens_ticket_puts_a_wrongly_moved_ticket_back(w, toy):
    """The repair for the 12-17 case: three tickets moved to in-review by a docs task go back to open."""
    w.start()
    term = w.add("dev", ticket="TK-101")
    deliver(w, term)
    w.ok("accept", "E-1", "--ticket-state", "TK-101=review")
    out = w.ok("ticket", "TK-101=todo", "成员和指挥都说仍开放")
    assert ticket(w, "TK-101")["state"] == "todo"
    assert "TK-101：review → todo" in out and "E-1" in out and "成员和指挥都说仍开放" in out
    post = w.board()[-1]
    assert post["kind"] == "ticket_set" and post["text"].startswith("[ticket] TK-101") and not post["mentions"]
    task = w.tasks()["E-1"]
    assert task["ticket_wrote"]["TK-101"]["state"] == "todo"  # ens's record is in step
    assert task["ticket_set"]["TK-101"] == "成员和指挥都说仍开放"
    assert tickets.disagreements(tickets.Ensemble(w.dir)) == []  # the scribe does not flag it
    assert "指挥改过: 成员和指挥都说仍开放" in w.ok("tickets")


def test_ens_ticket_validates_and_is_for_the_conductor(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    for argv, words in ((["TK-101=nope", "x"], "不能写成"),
                        (["TK-999=todo", "x"], "TK-999"),
                        (["TK-101=closed", "x"], "--user-accepted"),
                        (["TK-101", "x"], "工单=值"),
                        (["TK-101=todo", " "], "原因")):
        code, _, err = w.ens("ticket", *argv)
        assert code and words in err, (argv, err)
    code, _, err = w.ens("ticket", "TK-101=todo", "x", term=term)
    assert code and ticket(w, "TK-101")["state"] == "doing"
    out = w.ok("ticket", "TK-101=closed", "用户验收了", "--user-accepted", w.said("TK-101 可以关"))
    assert ticket(w, "TK-101")["state"] == "closed" and "可以关" in ticket(w, "TK-101")["notes"][0]
    assert "可以关" in out


def test_ens_ticket_takes_several_tickets_linked_or_not_with_one_reason(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    out = w.ok("ticket", "TK-101=review", "TK-102=review", "用户批准一起交付")
    assert ticket(w, "TK-101")["state"] == "review" and ticket(w, "TK-102")["state"] == "review"  # TK-102: no task
    assert "没有任务关联" in out and "用户批准一起交付" in out
    assert "ticket_set" in w.tasks()["E-1"] and "ticket_set" not in w.tasks().get("E-2", {})
    assert len([p for p in w.board() if p.get("kind") == "ticket_set"]) == 1  # one board line for the call
    out = w.ok("ticket", "TK-101=closed", "TK-102=closed", "用户验收", "--user-accepted", w.said("两张都可以关"))
    assert [ticket(w, t)["state"] for t in ("TK-101", "TK-102")] == ["closed", "closed"]
    assert out.count("可以关") >= 1 and "可以关" in ticket(w, "TK-102")["notes"][0]


def test_ens_ticket_checks_every_pair_before_writing_any(w, toy):
    w.start()
    code, _, err = w.ens("ticket", "TK-101=review", "TK-102=nope", "x")
    assert code and "TK-102" in err and ticket(w, "TK-101")["state"] == "todo"
    code, _, err = w.ens("ticket", "TK-101=review", "TK-102=closed", "x")  # one pair needs the user's words
    assert code and "--user-accepted" in err and ticket(w, "TK-101")["state"] == "todo"
    out = w.ok("ticket", "TK-101=review", "TK-102=review", "x", "--user-accepted", w.said("可以交付"))  # none needs them: written, not recorded
    assert [ticket(w, t)["state"] for t in ("TK-101", "TK-102")] == ["review", "review"]
    assert "没有记下" in out and "可以交付" not in out


def test_ens_ticket_takes_the_reason_as_a_flag_and_names_the_wrong_flags(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    out = w.ok("ticket", "TK-101=review", "TK-102=review", "--reason", "用户批准一起交付")
    assert "用户批准一起交付" in out and ticket(w, "TK-102")["state"] == "review"
    code, _, err = w.ens("ticket", "TK-101=todo", "--note", "x")
    assert code and "--reason" in err and "ens ticket" in err and "--note" in err
    code, _, err = w.ens("ticket", "TK-101=todo", "--why", "x")
    assert code and "--reason" in err
    code, _, err = w.ens("ticket", "TK-101=todo", "x", "--reason", "y")  # a reason given twice
    assert code and ticket(w, "TK-101")["state"] == "review"


def test_ens_ticket_help_gives_two_examples(w, toy):
    w.start()
    code, out, err = w.ens("ticket", "--help")
    text = out + err
    assert code == 0 and "--reason" in text
    assert "014=open 015=open --reason" in text and "--user-accepted" in text and "014=done" in text


def test_ens_ticket_refusals_are_named_in_the_usage_log(w, toy):
    from ensemble import usage
    w.start()
    w.add("dev", ticket="TK-101")
    w.ens("ticket", "TK-10X=review", "x")  # no such ticket: the closest ids come with it
    w.ens("ticket", "TK-101=review")  # no reason
    keys = [e.get("error") for e in usage.entries(w.dir) if e.get("command") == "ticket"]
    assert len(keys) == 2 and all(k and k != "EnsembleError" for k in keys), keys
    assert keys[1] == "tickets_set_reason" and keys[0] in ("tickets_unknown", "tickets_unknown_closest")


def test_the_scribe_names_a_lost_write(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    put(w, "TK-101", state="todo")
    e = tickets.Ensemble(w.dir)
    tickets.check(e, 1000.0)
    tickets.check(e, 1000.0 + 10 * 60 + 1)
    post = [p for p in w.board() if p.get("kind") == "tickets_disagree"][-1]
    assert "TK-101" in post["text"] and "ens wrote doing here, but the file now says todo" in post["text"]


def test_a_drop_does_not_write_the_old_state_back(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    put(w, "TK-101", state="todo")
    w.ok("drop", "E-1", "不做了")
    assert ticket(w, "TK-101")["state"] == "todo"


def test_a_member_is_told_the_conductor_keeps_the_ticket_state(w, toy):
    w.start()
    term = w.add("dev", ticket="TK-101")
    first = json.dumps(w.calls("run"), ensure_ascii=False)
    assert "The conductor keeps each ticket" in first and "leave the ticket file alone" in first
    assert "what you would have recorded" in first
    guide = w.ok("guide", "member", term=term)
    assert "the conductor keeps their state" in guide and "Do not edit a ticket file's field block" in guide


def test_the_member_guide_has_no_ticket_rule_without_a_system(w):
    w.start()
    term = w.add("dev")
    assert "ticket file" not in w.ok("guide", "member", term=term)


# 等用户回答的问题 ------------------------------------------------------------------


def test_a_ticket_question_is_answered_in_the_system_and_closed_on_the_board(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    out = w.ok("ask", "--ticket", "TK-101", "门刷什么颜色？", "--option", "白", "--option", "绿")
    assert "玩具面板" in out
    assert toy.asked == [("toy-1", "TK-101", "门刷什么颜色？", ["白", "绿"])]
    question = w.board()[-1]
    assert question["ticket_question"]["handle"] == {"id": "toy-1"}
    code, _, err = w.ens("answer", question["q"], "白", "--user")
    assert code and "玩具面板" in err
    e = tickets.Ensemble(w.dir)
    tickets.check(e, 5000.0)
    assert "Q-1" in w.ok("questions")
    toy.answers["toy-1"] = {"mode": "answer", "text": "绿", "reply": {"id": "r1"}, "items": []}
    tickets.check(e, 5100.0)
    answer = w.board()[-1]
    assert answer["kind"] == "answer" and answer["text"] == "绿" and answer["mentions"] == ["conductor"]
    assert toy.acknowledged and toy.acknowledged[0][:2] == ("toy-1", "answer")
    assert "Q-1" not in w.ok("questions")
    tickets.check(e, 5200.0)
    assert len(toy.acknowledged) == 1


def test_a_clarification_is_shown_to_the_conductor_and_the_question_stays(w, toy):
    w.start()
    w.ok("ask", "--ticket", "TK-102", "门刷什么颜色？")
    toy.answers["toy-1"] = {"mode": "clarify", "text": "哪扇门？", "reply": {"id": "r1"}, "items": []}
    tickets.check(tickets.Ensemble(w.dir), 5000.0)
    post = w.board()[-1]
    assert post["kind"] == "tickets_clarify" and "哪扇门？" in post["text"]
    assert "Q-1" in w.ok("questions")


def test_a_question_without_ticket_stays_on_the_board_even_in_a_project_with_a_system(w, toy):
    """12-17 correction to Q-44: the ensemble's own questions are asked and answered on the board."""
    w.start()
    out = w.ok("ask", "要不要推送？", "--option", "推送", "--option", "不推")
    assert "玩具面板" not in out and "--ticket" in out
    assert toy.asked == [] and "ticket_question" not in w.board()[-1]
    w.ok("answer", "Q-1", "推送", "--user")
    assert "Q-1" not in w.ok("questions")


def test_a_linked_ticket_that_is_not_named_does_not_send_the_question_to_the_system(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    out = w.ok("ask", "--task", "E-1", "门刷什么颜色？")
    assert toy.asked == [] and "ticket_question" not in w.board()[-1]
    assert "关联的工单没有让它进工单系统" in out and "--ticket" in out
    w.ok("answer", "Q-1", "白", "--user")


def test_a_question_asked_in_the_system_is_still_read_after_the_routing_change(w, toy):
    w.start()
    w.ok("ask", "--ticket", "TK-102", "门刷什么颜色？")
    w.ok("ask", "要不要推送？")
    toy.answers["toy-1"] = {"mode": "answer", "text": "绿", "reply": {"id": "r1"}, "items": []}
    tickets.check(tickets.Ensemble(w.dir), 5000.0)
    assert [q for q in w.ok("questions").split() if q.startswith("Q-")] == ["Q-2"]


def test_a_question_stays_on_the_board_when_the_system_refuses_it(w, toy):
    w.start()

    def refuse(*args):
        raise ValueError("helper missing")

    toy.ask = refuse
    out = w.ok("ask", "--ticket", "TK-101", "要不要推送？")
    assert "helper missing" in out and "ticket_question" not in w.board()[-1]
    w.ok("answer", "Q-1", "推送", "--user")


def test_a_question_without_a_ticket_system_stays_on_the_board(w):
    w.start()
    w.ok("ask", "要不要推送？")
    assert "ticket_question" not in w.board()[-1]
    w.ok("answer", "Q-1", "推送", "--user")


# 场记的改动提醒 -------------------------------------------------------------------


def _guard_notes(w):
    return [p["text"] for p in w.board() if p.get("kind") == "guard"]


def test_the_scribe_does_not_report_a_ticket_state_ens_wrote(w, toy):
    import subprocess
    from ensemble import guard
    from ensemble.store import Ensemble
    git = lambda *a: subprocess.run(["git", *a], cwd=w.workdir, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("-c", "user.name=T", "-c", "user.email=t@example.invalid", "add", ".")
    git("-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "tickets")
    w.start()
    w.add("dev", ticket="TK-101", workspace="worktree")  # ens writes doing and the Assignee into the ticket file
    e = Ensemble(w.dir)
    assert git("status", "--porcelain") and (w.workdir / ".toy-tickets/TK-101.json").read_text()
    guard.check(e)
    assert _guard_notes(w) == []
    put(w, "TK-102", state="doing")  # someone else moved a ticket ens never wrote
    guard.check(e)
    assert len(_guard_notes(w)) == 1 and "TK-102.json" in _guard_notes(w)[0]
    put(w, "TK-101", state="todo")  # the ticket ens wrote was changed by someone afterwards
    guard.check(e)
    assert "TK-101.json" in _guard_notes(w)[-1]


def test_the_scribe_does_not_report_an_ens_ticket_write_on_a_ticket_no_task_is_linked_to(w, toy):
    import subprocess
    from ensemble import guard
    from ensemble.store import Ensemble
    git = _git_repo(w)
    w.start()
    w.add("dev", ticket="TK-101", workspace="worktree")  # a task exists, so the guard is watching
    e = Ensemble(w.dir)
    guard.check(e)
    out = w.ok("ticket", "TK-102=doing", "改成进行中", "--assignee", "boss")  # TK-102 has no task
    assert "没有任务" in out or "no task" in out or "TK-102" in out
    assert git("status", "--porcelain").count("TK-102") == 1
    guard.check(e)
    assert _guard_notes(w) == []
    put(w, "TK-102", state="todo")  # a later hand edit to another state is still reported
    guard.check(e)
    assert "TK-102.json" in _guard_notes(w)[-1]


def test_a_keep_note_is_marked_outdated_when_the_ticket_moved_on(w, toy):
    w.start()
    w.add("dev", ticket="TK-101")
    term = w.members()["dev"]["terminal"]
    w.ok("post", "--task", "E-1", "@conductor [done] x", term=term)
    w.ok("accept", "E-1", "--ticket-keep", "TK-101=先保持开着")
    assert w.tasks()["E-1"]["ticket_keep_state"] == {"TK-101": "doing"}
    shown = w.ok("tickets")
    assert "先保持开着" in shown and "已过期" not in shown
    put(w, "TK-101", state="closed")  # the ticket moved on after the note was written
    shown = w.ok("tickets")
    assert "先保持开着" in shown and "已过期：票现在是 closed，写下时是 doing" in shown
    # an old note with no recorded state: marked only once the ticket is finished
    data = w.tasks()
    data["E-1"].pop("ticket_keep_state")
    (w.dir / "tasks.json").write_text(json.dumps({"tasks": list(data.values())}))
    assert "可能已过期" in w.ok("tickets")


# 规则送到用的地方 ----------------------------------------------------------------


def _git_repo(w):
    import subprocess
    git = lambda *a: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *a],
                                    cwd=w.workdir, check=True, capture_output=True, text=True).stdout
    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "tickets")
    return git


def test_a_member_without_linked_tickets_still_gets_the_records_rule_in_a_ticket_project(w, toy):
    w.start()
    w.add("dev")  # no --ticket
    first = json.dumps(w.calls("run"), ensure_ascii=False)
    assert "keeps the tickets' states and the record files under `.toy-tickets`" in first
    assert "do not edit or commit files under" in first


def test_the_records_rule_is_not_sent_without_a_ticket_system(w):
    w.start()
    w.add("dev")
    assert "record files" not in json.dumps(w.calls("run"), ensure_ascii=False)


def test_a_worktree_member_asked_to_change_ticket_states_gets_a_warning_not_a_refusal(w, toy):
    _git_repo(w)
    w.start()
    out = w.ok("add", "dev", "--agent", "claude", "--workspace", "worktree", "把 TK-101 改成 closed，TK-102 也一样")
    assert "提醒：dev 用独立工作区" in out and "ens ticket" in out and "--workspace inherit" in out
    out = w.ok("add", "dev2", "--agent", "claude", "--workspace", "worktree", "更新 .toy-tickets 里的索引")
    assert "提醒：dev2" in out
    out = w.ok("add", "dev3", "--agent", "claude", "--workspace", "worktree", "读 TK-101 的说明，看它 done 的条件，改 src 里的代码")
    assert "提醒" not in out  # a ticket cited only as reading
    out = w.ok("add", "dev4", "--agent", "claude", "--workspace", "inherit", "把 TK-101 改成 closed")
    assert "提醒" not in out  # no worktree: the member writes in the conductor's directory
    deliver(w, w.members()["dev"]["terminal"])
    w.ok("accept", "E-1")
    out = w.ok("assign", "dev", "把 TK-102 标成 review")
    assert "提醒：dev 用独立工作区" in out


def test_accept_and_land_name_the_record_files_a_branch_changes(w, toy):
    _git_repo(w)
    w.start()
    term = w.add("dev", workspace="worktree")
    member = w.members()["dev"]
    import subprocess
    work = member["workspace"]
    folder = Path(work) / ".toy-tickets"
    (folder / "TK-102.json").write_text(json.dumps({"state": "closed", "title": "Paint the door", "parent": "plan-a"}))
    (folder / "NEW.md").write_text("notes")
    run = lambda *a: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *a],
                                    cwd=work, check=True, capture_output=True)
    run("add", ".")
    run("commit", "-qm", "edit records")
    deliver(w, term)
    out = w.ok("accept", "E-1")
    assert "改了 2 个 .toy-tickets 下的文件" in out and "TK-102.json" in out and "NEW.md" in out


def test_a_ticket_and_its_state_as_two_words_is_refused_with_the_corrected_form(w, toy):
    w.start()
    code, _, err = w.ens("ticket", "TK-101", "closed", "收口", "--user-accepted", "同意")
    assert code and 'ens ticket TK-101=closed "收口"' in err
    code, _, err = w.ens("ticket", "TK-101", "closed", "TK-102", "review", "--reason", "一起改")
    assert code and 'ens ticket TK-101=closed TK-102=review --reason "一起改"' in err
    code, _, err = w.ens("ticket", "TK-101", "closed")
    assert code and 'ens ticket TK-101=closed "<reason>"' in err
    assert tickets.two_word_form(["TK-101=closed", "原因"]) is None


def test_questions_waiting_in_the_ticket_system_show_in_status_whoever_asked_them(w, toy):
    import json as _json
    w.start()
    w.add("dev", ticket="TK-101")
    e = tickets.Ensemble(w.dir)
    toy.waiting = [{"id": "gate-2-q1", "text": "V4 通过吗？"}]
    tickets.check(e, 5000.0)
    assert "1 个问题在 玩具面板等你回答" in w.ok("status", "--read-only")
    data = _json.loads((w.dir / "ticket-questions.json").read_text())
    assert [q["id"] for q in data["questions"]] == ["gate-2-q1"]
    # a question ens asked with --ticket has its own card on the board and is not counted twice
    w.ok("ask", "--ticket", "TK-101", "门刷什么颜色？", "--option", "白", "--option", "绿")
    toy.waiting = [{"id": "gate-2-q1", "text": "V4 通过吗？"}, {"id": "toy-1", "text": "门刷什么颜色？"}]
    tickets.check(e, 5100.0)
    data = _json.loads((w.dir / "ticket-questions.json").read_text())
    assert [q["id"] for q in data["questions"]] == ["gate-2-q1"]
    toy.waiting = []
    tickets.check(e, 5200.0)
    assert "等你回答" not in w.ok("status", "--read-only")


def test_the_guard_does_not_report_the_ticket_systems_own_question_files(w, toy):
    from ensemble import guard
    from ensemble.store import Ensemble
    git = _git_repo(w)
    w.start()
    w.add("dev", ticket="TK-101", workspace="worktree")
    e = Ensemble(w.dir)
    guard.check(e)
    (w.workdir / ".toy-questions").mkdir()
    (w.workdir / ".toy-questions" / "q-001.json").write_text("{}")
    guard.check(e)
    assert _guard_notes(w) == []
    (w.workdir / "other.txt").write_text("x")
    guard.check(e)
    assert "other.txt" in _guard_notes(w)[-1] and "q-001" not in _guard_notes(w)[-1]
