"""--user-accepted names where the user said it; it never takes words typed by the conductor.

The fixtures copy the 12-19 case (invented ids): the user typed "继续" into the agent's terminal after a network
outage, the conductor recorded it with `ens said` and closed tickets with it, while the user's real answer to the
gate question was option C (do not deploy), written in the ticket system.
"""
import json

from test_tickets import ticket, toy  # noqa: F401

from ensemble import acceptance


def test_bare_continuation_words_are_not_acceptance():
    for word in ("继续", "继续。", "好", "好的", "ok", "OK", "go on", "Go ahead!", "可以", "同意", "yes", "继续吧"):
        assert acceptance.is_bare(word), word
    for words in ("V2 到 V4 可以关", "选 C：暂不部署", "继续，但先别部署", "ok to close TK-101"):
        assert not acceptance.is_bare(words), words


def test_ens_said_will_not_record_a_bare_word_as_a_decision(w):
    w.start()
    code, _, err = w.ens("said", "--kind", "decision", "继续")
    assert code and "不能记成决定" in err
    assert [x["quote"] for x in json.loads((w.dir / "said.json").read_text())["entries"]] == ["Fix it"]
    w.ok("said", "--kind", "decision", "继续做 V2 到 V4，但 Human Gate 过不过还要我看")  # a real decision stays recordable
    w.ok("said", "--user", "--kind", "decision", "继续", "-e", w.dir.name, term=None)  # the user's own entry is not the conductor's to judge


def test_a_typed_phrase_is_refused_with_what_to_quote(w, toy):
    w.start()
    code, _, err = w.ens("ticket", "TK-101=closed", "收口", "--user-accepted", "V2 到 V4 可以关")
    assert code and "said:N" in err and "Q-N" in err and "reply:ID" in err
    code, _, err = w.ens("ticket", "TK-101=closed", "收口", "--user-accepted", "继续")
    assert code and "不是验收" in err
    assert ticket(w, "TK-101")["state"] == "todo"


def test_the_continue_entry_from_the_case_cannot_close_tickets(w, toy):
    """ens said entry 2 is a bare "继续" recorded as a decision by the conductor, as in the 12-19 case. An older
    entry like it (recorded before the check) is refused as evidence too."""
    w.start()
    entries = json.loads((w.dir / "said.json").read_text())["entries"]
    entries.append({"n": 2, "quote": "继续", "kind": "decision", "at": "2026-12-19 22:31:39", "by": "conductor", "seq": 3})
    (w.dir / "said.json").write_text(json.dumps({"entries": entries}))
    for ref in ("said:2", "#2"):
        code, _, err = w.ens("ticket", "TK-101=closed", "TK-102=closed", "V2 V3", "--user-accepted", ref)
        assert code and "只有「继续」一个词" in err, err
    assert [ticket(w, f"TK-{n}")["state"] for n in (101, 102)] == ["todo", "todo"]
    code, _, err = w.ens("ticket", "TK-101=closed", "x", "--user-accepted", "said:9")
    assert code and "没有第 9 条" in err


def test_a_said_entry_with_words_works_and_a_retired_one_does_not(w, toy):
    w.start()
    ref = w.said("TK-101 和 TK-102 通过，可以关")
    out = w.ok("ticket", "TK-101=closed", "TK-102=closed", "用户验收", "--user-accepted", ref)
    assert "TK-101 和 TK-102 通过，可以关（ens said 第 2 条）" in out
    assert "TK-101 和 TK-102 通过，可以关" in ticket(w, "TK-101")["notes"][0]
    w.ok("ticket", "TK-101=todo", "重开")
    w.ok("said", "--retire", "2", "用户后来改了主意")
    code, _, err = w.ens("ticket", "TK-101=closed", "x", "--user-accepted", ref)
    assert code and "不再适用" in err


def test_a_board_answer_is_evidence_only_once_the_user_gave_it(w, toy):
    w.start()
    w.ok("ask", "Human Gate 过了吗？可以关 TK-101 吗？", "--option", "可以关", "--option", "不关")
    code, _, err = w.ens("ticket", "TK-101=closed", "x", "--user-accepted", "Q-1")
    assert code and "还没回答" in err
    code, _, err = w.ens("ticket", "TK-101=closed", "x", "--user-accepted", "Q-7")
    assert code and "没有 Q-7" in err
    w.ok("answer", "Q-1", "可以关", "--user", "-e", w.dir.name)
    out = w.ok("ticket", "TK-101=closed", "x", "--user-accepted", "q-1")
    assert "可以关（看板 Q-1 的回答）" in out
    assert ticket(w, "TK-101")["state"] == "closed"
