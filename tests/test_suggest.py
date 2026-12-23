import re
import json

import pytest

from ensemble import cli, suggest, usage


def argument_errors(w):
    return [e for e in usage.entries(w.dir) if e.get("error") == "ArgumentError"]


def test_unknown_command_names_the_right_one_and_keeps_exit_code(w):
    w.start()
    member = w.add("maker")
    code, _, err = w.ens("view", "1556", term=member)
    assert code == 2
    assert "invalid choice: 'view'" in err
    assert "ens read" in err
    assert "show" not in suggest.COMMAND_HINTS
    code, _, err = w.ens("help", term=member)
    assert code == 2 and "ens guide member" in err and "ens <command> --help" in err
    code, _, err = w.ens("done", term=member)
    assert code == 2 and 'ens post --task E-n "@conductor [done]' in err


def test_unmapped_unknown_command_lists_closest_real_commands(w):
    code, _, err = w.ens("pots")
    assert code == 2
    assert "Closest commands: ens post" in err
    assert "ens --help" in err


def test_every_hint_points_at_a_real_command():
    commands = set(next(a for a in cli.build_parser()._actions if hasattr(a, "choices") and a.choices).choices)
    for word, (_, example) in suggest.COMMAND_HINTS.items():
        assert word not in commands, f"{word} is a real command and needs no hint"
        assert example.split()[0] == "ens" and example.split()[1] in commands, word
    for (command, option), text in suggest.OPTION_HINTS.items():
        assert command in commands and text.split()[1] in commands


def test_unknown_option_hint(w):
    w.start()
    member = w.add("maker")
    code, _, err = w.ens("read", "--all", term=member)
    assert code == 2
    assert "ens read --since 0" in err and "ens read --help" in err
    assert w.ens("read", "--since", "0", term=member)[0] == 0


def test_journal_records_attempted_word_and_option_names_only(w):
    w.start()
    member = w.add("maker")
    w.ens("peek", "1556", term=member)
    w.ens("read", "--all", "--token=secret-value", term=member)
    w.ens("read", "free text with spaces", "-x", term=member)
    w.ens("x" * 31, term=member)
    w.ens("sh ow", term=member)
    show, read, read_text, long_word, spaced = argument_errors(w)
    assert (show["attempted"], show.get("unknown_options")) == ("peek", None)
    assert read["unknown_options"] == ["--all", "--token"] and "attempted" not in read
    assert read_text["unknown_options"] == ["-x"]
    assert "attempted" not in long_word and "attempted" not in spaced
    journal = json.dumps(argument_errors(w))
    assert "secret-value" not in journal and "free text" not in journal and "1556" not in journal


def test_survey_groups_argument_errors_by_attempted_word(w):
    w.start()
    first, second = w.add("maker"), w.add("tester")
    w.ens("peek", term=first)
    w.ens("peek", "7", term=second)
    w.ens("help", term=first)
    w.ens("read", "--all", term=first)
    report = json.loads(w.ok("survey", "--json"))
    rows = {(r["command"], r["attempted"], tuple(r["unknown_options"])): r for r in report["failures"]}
    assert rows[(None, "peek", ())]["count"] == 2
    assert {c["caller"] for c in rows[(None, "peek", ())]["callers"]} == {"maker", "tester"}
    assert rows[(None, "help", ())]["count"] == 1
    assert rows[("read", None, ("--all",))]["count"] == 1
    text = w.ok("survey")
    assert "tried peek" in text and "tried help" in text and "--all" in text


def test_show_prints_posts_and_tasks_without_moving_read_position(w):
    w.start()
    member = w.add("maker")
    first = w.board()[0]["seq"]
    w.ok("post", "--task", "E-1", "@conductor [checkpoint] first line\nsecond line", term=member)
    seq = w.board()[-1]["seq"]
    def status():  # 两次之间可能跨过一秒，「最早 N 秒前」不算区别
        return re.sub(r"\d+ 秒前", "N 秒前", w.ok("status", "--read-only"))

    before = status()
    out = w.ok("show", f"#{seq}", str(first), term=member)
    assert f"#{seq} maker" in out and "second line" in out and f"#{first} " in out
    assert status() == before
    task = w.ok("show", "E-1", term=member)
    assert task.startswith("E-1 | 状态 claimed | 负责人 maker | ")
    assert "之后的帖子：" in task and f"#{seq} maker @conductor [checkpoint] first line" in task
    assert "second line" not in task.split("之后的帖子：")[1]


def test_show_unknown_references_are_clear_errors(w):
    w.start()
    code, _, err = w.ens("show", "99999")
    assert code == 1 and "看板上没有 #99999" in err
    code, _, err = w.ens("show", "E-99")
    assert code == 1 and "任务清单里没有 E-99" in err
    code, _, err = w.ens("show", "bogus")
    assert code == 1 and "不是帖子编号" in err


def test_an_option_without_a_value_says_which_one_and_what_it_takes(w):
    w.start()
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--workspace", "--ticket", "T-1", "实现 x")
    assert code == 2
    assert "argument --workspace: expected one argument" in err
    assert "--workspace has no value (it is followed directly by --ticket)" in err
    assert "worktree or inherit" in err and "--workspace worktree" in err
    code, _, err = w.ens("add", "dev", "--agent", "claude", "实现 x", "--workspace")
    assert code == 2 and "--workspace has no value (nothing follows it)" in err


def test_the_usage_log_keeps_the_parser_sentence_without_values(w):
    w.start()
    w.ens("add", "dev", "--agent", "claude", "--workspace", "--ticket", "T-1", "私人的任务说明")
    w.ens("add", "dev", "--agent", "claude", "--nope", "私人的任务说明")
    w.ens("pots", "私人的任务说明")
    w.ens("read", "--since", "私人的数字")
    lines = [e["error_line"] for e in argument_errors(w)]
    assert "argument --workspace: expected one argument" in lines
    assert "unrecognized arguments: --nope (+2 other words)" in lines or \
        any(line.startswith("unrecognized arguments: --nope") for line in lines)
    assert "argument --since: invalid int value" in lines
    assert not any("私人" in line for line in lines)
    assert not any("私人" in json.dumps(e, ensure_ascii=False) for e in argument_errors(w))


def test_board_tail_names_the_command_that_reads_recent_posts(w):
    w.start()
    code, _, err = w.ens("board", "--tail", "10")
    assert code == 2 and "ens read --since N" in err
    assert w.ens("board", "-n", "10")[2].count("ens read --since N") == 1


def test_said_invalid_kind_prints_the_valid_kinds_and_an_example(w):
    w.start()
    code, _, err = w.ens("said", "--kind", "feedback", "quote")
    assert code == 2 and 'ens said --kind correction "<quote>"' in err
    assert "feedback" not in err.split("Use instruction")[1]


def test_deliverable_status_is_an_alias_of_state(w):
    w.start()
    assert w.ens("deliverable", "main", "--open", "run it", "--status", "works")[0] == 0
    assert "works" in w.ens("deliverable")[1]
