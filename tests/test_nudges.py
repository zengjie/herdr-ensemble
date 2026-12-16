"""验收太快的提示，以及 heredoc 结束词残留的拒绝。"""
import json

import pytest

SEE_IT = "open it yourself the way they will before reporting it as done"


@pytest.fixture(autouse=True)
def _default_window(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_FAST_ACCEPT_SECONDS", raising=False)


def _deliver(w):
    w.start()
    term = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] 做完了", term=term)
    return term


def _usage(w):
    path = w.dir / "usage.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def _age_done_post(w, seconds):
    import time
    path = w.dir / "board.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - seconds))
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def test_fast_accept_without_a_statement_is_refused_and_accepts_nothing(w):
    _deliver(w)
    code, _, err = w.ens("accept", "E-1")
    assert code != 0
    assert "seconds after the done post and no reviewer has looked" in err
    assert '--opened "<what you ran or looked at, and what you saw>"' in err
    assert '--opened "nothing to open: <why>"' in err
    assert w.tasks()["E-1"]["state"] == "reported"
    assert not [p for p in w.board() if p.get("kind") == "accept"]


def test_fast_accept_with_a_statement_records_it_on_the_board_and_in_show(w):
    _deliver(w)
    w.ok("accept", "E-1", "--opened", "ran ens board once and saw the new row")
    assert w.tasks()["E-1"]["state"] == "accepted"
    post = [p for p in w.board() if p.get("kind") == "accept"][-1]
    assert post["opened"] == "ran ens board once and saw the new row"
    assert "Opened: ran ens board once and saw the new row" in post["text"]
    shown = w.ok("show", "E-1")
    assert "Opened: ran ens board once and saw the new row" in shown


def test_opened_is_recorded_for_a_slow_acceptance_too(w):
    _deliver(w)
    _age_done_post(w, 300)
    w.ok("accept", "E-1", "--opened", "read the document end to end")
    post = [p for p in w.board() if p.get("kind") == "accept"][-1]
    assert post["opened"] == "read the document end to end"
    row = [r for r in _usage(w) if r["command"] == "accept"][-1]
    assert "fast_accept" not in row


@pytest.mark.parametrize("statement", ["too short", "E-1", "done", "  Done  ", "e-1 e-1 e-1 e-1", ""])
def test_a_short_or_empty_statement_is_refused(w, statement):
    _deliver(w)
    code, _, err = w.ens("accept", "E-1", "--opened", statement)
    assert code != 0 and "--opened 的说明至少 12 个字符" in err
    assert w.tasks()["E-1"]["state"] == "reported"


def test_a_slow_acceptance_also_checks_the_statement(w):
    _deliver(w)
    _age_done_post(w, 300)
    code, _, _ = w.ens("accept", "E-1", "--opened", "ok")
    assert code != 0 and w.tasks()["E-1"]["state"] == "reported"


def test_accept_after_the_window_has_no_extra_lines(w):
    _deliver(w)
    _age_done_post(w, 300)
    assert "seconds after" not in w.ok("accept", "E-1")


def test_the_window_can_be_changed_by_environment(w):
    _deliver(w)
    _age_done_post(w, 30)
    assert "seconds after" not in w.ok("accept", "E-1", env={"ENSEMBLE_FAST_ACCEPT_SECONDS": "10"})


def test_a_review_post_after_the_done_post_removes_the_nudge(w):
    _deliver(w)
    term = w.add("rev", role="review")
    w.ok("post", "--task", "E-1", "@conductor 看过了，页面能打开", term=term)
    w.ok("accept", "E-1")
    assert w.tasks()["E-1"]["state"] == "accepted"


def test_a_post_by_an_ordinary_member_does_not_count_as_review(w):
    term = _deliver(w)
    w.ok("post", "--task", "E-1", "@conductor 补充一句", term=term)
    code, _, err = w.ens("accept", "E-1")
    assert code != 0 and "no reviewer has looked" in err


def test_usage_row_records_fast_accept_with_opened_and_survey_counts_it(w):
    _deliver(w)
    w.ok("accept", "E-1", "--opened", "opened the page and saw the table")
    row = [r for r in _usage(w) if r["command"] == "accept"][-1]
    assert row["fast_accept"] is True and row["opened"] is True
    report = json.loads(w.ok("survey", "--json"))
    assert report["fast_accepts"] == 1 and report["fast_accepts_opened"] == 1
    assert "其中写了 --opened 的 1 个，没写的 0 个" in w.ok("survey")


def test_survey_counts_fast_accepts_without_a_statement(w):
    _deliver(w)
    # 没有声明的快速验收现在会被拒；日志里仍可能有旧版本写的 fast_accept 行。
    path = w.dir / "usage.jsonl"
    old = {"time": __import__("time").time(), "command": "accept", "exit_code": 0, "fast_accept": True}
    with path.open("a") as f:
        f.write(json.dumps(old) + "\n")
    w.ok("accept", "E-1", "--opened", "opened the page and saw the table")
    report = json.loads(w.ok("survey", "--json"))
    assert report["fast_accepts"] == 2 and report["fast_accepts_opened"] == 1
    assert "2 个，其中写了 --opened 的 1 个，没写的 1 个" in w.ok("survey")


@pytest.mark.parametrize("last", ["EOF; ens read", "EOF && ens read", "EOF)", "'EOF'; ens read", 'EOT | cat', "END", "EOF"])
def test_post_refuses_heredoc_residue_and_publishes_nothing(w, last):
    w.start()
    term = w.add("dev")
    before = len(w.board())
    code, _, err = w.ens("post", "-", stdin=f"@conductor 做完了\n{last}\n", term=term)
    assert code != 0 and last in err and ("own line" in err or "单独占一行" in err)
    assert len(w.board()) == before


def test_post_allows_the_word_eof_in_ordinary_text(w):
    w.start()
    term = w.add("dev")
    w.ok("post", "-", stdin="@conductor 读到 EOF 时要停。\nEOF 是文件结束。\nBEGIN END 不是结束词\n", term=term)
    assert w.board()[-1]["text"].startswith("@conductor 读到 EOF")


@pytest.mark.parametrize("command", [("add", "x", "--agent", "claude", "-"), ("return", "E-1", "-"), ("ask", "-")])
def test_other_stdin_commands_refuse_residue(w, command):
    _deliver(w)
    code, _, err = w.ens(*command, stdin="说明\nEOF; ens read\n")
    assert code != 0 and "EOF; ens read" in err
    assert w.tasks()["E-1"]["state"] == "reported"


def test_quip_batch_refuses_residue(w):
    w.start()
    code, _, err = w.ens("quip", "-", stdin="a\tb\nEOF; ens read\n")
    assert code != 0 and "EOF; ens read" in err

