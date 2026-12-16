"""验收太快的提示，以及 heredoc 结束词残留的拒绝。"""
import json

import pytest

SEE_IT = "open it yourself the way they will before reporting it as done"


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


def test_fast_accept_still_accepts_and_prints_two_lines(w):
    _deliver(w)
    out = w.ok("accept", "E-1")
    assert w.tasks()["E-1"]["state"] == "accepted"
    assert "seconds after the done post" in out and SEE_IT in out and "evidence, not the result" in out


def test_accept_after_the_window_has_no_extra_lines(w):
    _deliver(w)
    _age_done_post(w, 300)
    assert SEE_IT not in w.ok("accept", "E-1")


def test_the_window_can_be_changed_by_environment(w):
    _deliver(w)
    _age_done_post(w, 30)
    assert SEE_IT not in w.ok("accept", "E-1", env={"ENSEMBLE_FAST_ACCEPT_SECONDS": "10"})


def test_a_review_post_after_the_done_post_removes_the_nudge(w):
    _deliver(w)
    term = w.add("rev", role="review")
    w.ok("post", "--task", "E-1", "@conductor 看过了，页面能打开", term=term)
    assert SEE_IT not in w.ok("accept", "E-1")


def test_a_post_by_an_ordinary_member_does_not_count_as_review(w):
    term = _deliver(w)
    w.ok("post", "--task", "E-1", "@conductor 补充一句", term=term)
    assert SEE_IT in w.ok("accept", "E-1")


def test_usage_row_records_fast_accept_and_survey_counts_it(w):
    _deliver(w)
    w.ok("accept", "E-1")
    assert [r for r in _usage(w) if r["command"] == "accept"][-1]["fast_accept"] is True
    report = json.loads(w.ok("survey", "--json"))
    assert report["fast_accepts"] == 1
    assert "1" in w.ok("survey")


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

