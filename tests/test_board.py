"""ens new / task / post / read / tasks / accept / return：看板和任务清单。"""
import json
import multiprocessing
import os

import pytest


def test_user_can_end_from_outside_after_the_conductor_leaves(w):
    w.start()
    dev = w.add("dev")
    args = ("end", "--user", "-e", w.dir.name)
    assert w.ens(*args, "--dismiss-all", term="t1")[0] == 1
    assert w.ens(*args, "--dismiss-all", term=dev)[0] == 1

    w.hc_edit(lambda s: s["terminals"].pop("t1"))
    assert w.ens("end", "--dismiss-all", "-e", w.dir.name, term=None)[0] == 1
    assert w.ens("end", "--user", "--dismiss-all", term=None, env={"ENSEMBLE_ID": w.dir.name})[0] == 1
    assert w.ens(*args, term=None)[0] == 1
    assert not w.members()["dev"]["dismissed"]

    w.ok(*args, "--dismiss-all", term=None)
    assert w.members()["dev"]["dismissed"]
    assert json.loads((w.dir / "ensemble.json").read_text())["ended"]
    note = w.board()[-1]
    assert note["kind"] == "user_end" and note["agent"] == "user" and "用户结束" in note["text"]
    w.ok(*args, "--dismiss-all", term=None)
    assert w.board()[-1] == note


def test_new_registers_current_terminal_as_conductor(w):
    out = w.ok("new", "修侧栏")
    meta = json.loads((w.dir / "ensemble.json").read_text())
    assert meta["title"] == "修侧栏"
    assert meta["id"] == w.dir.name and meta["id"] in out
    assert meta["cwd"] == str(w.workdir.resolve())
    assert w.members()["conductor"]["terminal"] == "t1"
    assert w.board() == []


def test_new_needs_a_terminal(w):
    code, _, err = w.ens("new", "x", term=None)
    assert code != 0 and "HC_TERMINAL_ID" in err


def test_legacy_metadata_still_opens(w):
    w.start()
    path = w.dir / "ensemble.json"
    meta = json.loads(path.read_text())
    assert "track" not in meta
    meta["track"] = "none"
    path.write_text(json.dumps(meta))
    assert meta["title"] in w.ok("status")
    w.ok("end", "--dismiss-all")
    assert json.loads(path.read_text())["ended"]


def test_task_adds_open_tasks_with_increasing_ids(w):
    w.start()
    assert "E-1" in w.ok("task", "解析器")
    w.ok("task", "文档", "--blocked-by", "E-1")
    t = w.tasks()
    assert t["E-1"] == {"id": "E-1", "title": "解析器", "owner": None, "state": "open",
                        "brief_seq": None, "result_seq": None, "blocked_by": []}
    assert t["E-2"]["blocked_by"] == ["E-1"]


def test_task_rejects_unknown_blocker(w):
    w.start()
    code, _, err = w.ens("task", "x", "--blocked-by", "E-9")
    assert code != 0 and "E-9" in err
    assert w.tasks() == {}


def test_post_appends_one_line_with_next_seq(w):
    w.start()
    assert "#1" in w.ok("post", "第一条")
    w.ok("post", "第二条")
    b = w.board()
    assert [p["seq"] for p in b] == [1, 2]
    assert b[0]["agent"] == "conductor" and b[0]["text"] == "第一条" and b[0]["mentions"] == []
    assert len(b[0]["time"]) == 19  # 2026-12-13 01:55:02


def test_post_reads_text_from_stdin(w):
    w.start()
    w.ok("post", "-", stdin="多行\n正文 `$x` \"引号\"\n")
    assert w.board()[0]["text"] == "多行\n正文 `$x` \"引号\""


def test_post_records_mentions_and_identifies_poster_by_terminal(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    w.ok("post", "@docs 看 #1，然后告诉 @parser", term=parser)
    p = w.board()[-1]
    assert p["agent"] == "parser" and p["mentions"] == ["docs"]  # 发帖人点自己的名不算
    w.ok("post", "@all 收工", term="t1")
    assert w.board()[-1]["mentions"] == ["parser", "docs"]
    assert docs != parser


def test_post_rejects_unknown_and_dismissed_names(w):
    w.start()
    w.add("parser")
    n = len(w.board())
    code, _, err = w.ens("post", "@nobody 你好")
    assert code != 0 and "nobody" in err
    w.ok("dismiss", "parser")
    n = len(w.board())
    code, _, err = w.ens("post", "@parser 还在吗")
    assert code != 0 and "离场" in err
    assert len(w.board()) == n


@pytest.mark.parametrize("lang,expected", [
    ("zh", "如果这不是要通知某人的内容（如代码、包名、CSS 规则或占位符），请去掉 at 号或用反引号括起来；如果要通知某人，请从在场名单里选名字。"),
    ("en", "If this is not meant to notify anyone (such as code, a package name, a CSS rule, or a placeholder), remove the at-sign or wrap it in backticks; if it is, choose a name from the active list."),
])
def test_unknown_mention_error_explains_how_to_fix(w, lang, expected):
    from ensemble.messages import MESSAGES

    assert expected in MESSAGES["unknown_mention"][lang]


def test_unknown_mention_error_keeps_refused_word_and_present_members(w):
    w.start()
    code, _, err = w.ens("post", "@nobody hello")
    assert code != 0
    assert "@nobody" in err and "在场的有：conductor" in err


def test_post_ignores_at_signs_inside_code(w):
    w.start()
    w.ok("post", "用 `@dataclass` 装饰，邮箱 a@b.com\n```\n@property\n```")
    assert w.board()[0]["mentions"] == []


def test_post_accepts_unknown_at_sign_word_inside_backticks(w):
    w.start()
    w.ok("post", "use `@package` in the example")
    assert w.board()[0]["text"] == "use `@package` in the example"
    assert w.board()[0]["mentions"] == []


def test_post_from_unknown_terminal_is_refused(w):
    w.start()
    code, _, err = w.ens("post", "hi", term="t999")
    assert code != 0 and "t999" in err


def _post_many(args):
    root, ens_id, who, n = args
    os.environ["ENSEMBLE_STATE_DIR"] = root
    from ensemble import ops, store
    e = store.Ensemble(store.state_root() / ens_id)
    for i in range(n):
        ops.post(e, who, f"{who} 的第 {i} 条 " + "x" * 500)


def test_concurrent_posts_get_unique_consecutive_seqs(w):
    w.start()
    names = ["a", "b", "c", "d"]
    for n in names:
        w.add(n)
    base = len(w.board())
    with multiprocessing.get_context("spawn").Pool(4) as pool:
        pool.map(_post_many, [(str(w.root), w.dir.name, n, 40) for n in names])
    b = w.board()
    assert [p["seq"] for p in b] == list(range(1, base + 160 + 1))


def test_read_prints_unread_once_and_advances_cursor(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@parser 先看接口")
    w.ok("post", "补充一句")
    out = w.ok("read", term=parser)
    assert "#2" in out and "先看接口" in out and "#3" in out and "conductor" in out
    assert "#1" not in out  # 任务说明已经在首条消息里，不算未读
    assert w.members()["parser"]["last_read_seq"] == 3
    assert "没有未读" in w.ok("read", term=parser)


def test_read_since_reprints_without_moving_cursor_back(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "一")
    w.ok("read", term=parser)
    out = w.ok("read", "--since", "0", term=parser)
    assert "#1" in out and "#2" in out
    assert w.members()["parser"]["last_read_seq"] == 2


def test_read_pages_long_output_and_cursor_stops_at_last_printed(w):
    w.start()
    parser = w.add("parser")
    for i in range(5):
        w.ok("post", f"帖子{i} " + "长" * 3000)
    out = w.ok("read", term=parser, env={"ENSEMBLE_READ_BUDGET": "7000"})
    assert "#2" in out and "#3" in out and "#4" not in out
    assert "还有 3 条" in out
    assert w.members()["parser"]["last_read_seq"] == 3
    out = w.ok("read", term=parser, env={"ENSEMBLE_READ_BUDGET": "100"})
    assert "#4" in out and "#5" not in out  # 预算再小也至少打印一条


def test_done_post_marks_task_reported_then_accept(w):
    w.start()
    parser = w.add("parser")
    assert w.tasks()["E-1"]["state"] == "claimed"
    w.ok("post", "@conductor [checkpoint] 一半了", term=parser)
    assert w.tasks()["E-1"]["state"] == "claimed"
    w.ok("post", "@conductor [done] 跑了 pytest，全过", term=parser)
    t = w.tasks()["E-1"]
    assert t["state"] == "reported" and t["result_seq"] == 3
    assert w.board()[-1]["task"] == "E-1"
    w.ok("accept", "E-1")
    assert w.tasks()["E-1"]["state"] == "accepted"


def test_return_sends_task_back_and_tells_the_owner(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@conductor [done] 好了", term=parser)
    w.ok("return", "E-1", "缺少对空输入的测试")
    assert w.tasks()["E-1"]["state"] == "returned"
    last = w.board()[-1]
    assert last["agent"] == "conductor" and last["mentions"] == ["parser"]
    assert "缺少对空输入的测试" in last["text"] and last["task"] == "E-1"
    w.ok("read", term=parser)
    w.ok("post", "@conductor [done] 补上了", term=parser)
    t = w.tasks()["E-1"]
    assert t["state"] == "reported" and t["result_seq"] == len(w.board())


def test_accept_and_return_need_a_reported_task_and_the_conductor(w):
    w.start()
    parser = w.add("parser")
    code, _, err = w.ens("accept", "E-1")
    assert code != 0 and "claimed" in err
    code, _, err = w.ens("accept", "E-7")
    assert code != 0 and "E-7" in err
    w.ok("post", "@conductor [done] 好了", term=parser)
    code, _, err = w.ens("accept", "E-1", term=parser)
    assert code != 0 and "指挥" in err
    code, _, err = w.ens("return", "E-1", "不行", term=parser)
    assert code != 0 and "指挥" in err
    assert w.tasks()["E-1"]["state"] == "reported"


def test_done_with_several_tasks_needs_task_flag(w):
    w.start()
    parser = w.add("parser")
    w.ok("task", "第二件")
    w.ok("add", "parser2", "--agent", "claude", "--task", "E-2", "做第二件")
    # 把 E-2 也交给 parser，模拟一位成员同时有两个任务
    from ensemble import store
    e = store.Ensemble(w.dir)
    with e.lock():
        tasks = e.tasks()
        tasks["tasks"][1]["owner"] = "parser"
        e.save_tasks(tasks)
    code, _, err = w.ens("post", "@conductor [done] 好了", term=parser)
    assert code != 0 and "--task" in err
    w.ok("post", "@conductor [done] 好了", "--task", "E-2", term=parser)
    t = w.tasks()
    assert t["E-2"]["state"] == "reported" and t["E-1"]["state"] == "claimed"


def test_tasks_lists_every_task_with_state(w):
    w.start()
    w.ok("task", "还没人接的")
    w.add("parser", brief="写解析器\n细节若干")
    out = w.ok("tasks")
    assert "E-1" in out and "open" in out and "还没人接的" in out
    assert "E-2" in out and "claimed" in out and "parser" in out and "写解析器" in out


def test_commands_find_the_ensemble_by_terminal_or_env(w):
    st = json.loads(w.hc_state.read_text())
    st["terminals"]["t2"] = {**st["terminals"]["t1"], "address": "t2"}
    w.hc_state.write_text(json.dumps(st))
    w.ok("new", "甲", term="t1")
    w.ok("new", "--separate", "乙", term="t2")
    w.ok("post", "甲的帖子", term="t1")
    w.ok("post", "乙的帖子", term="t2")
    dirs = {json.loads((d / "ensemble.json").read_text())["title"]: d for d in w.root.iterdir()}
    assert "甲的帖子" in (dirs["甲"] / "board.jsonl").read_text()
    assert "乙的帖子" in (dirs["乙"] / "board.jsonl").read_text()
    # 不是成员的人可以用 -e 只读地看
    out = w.ok("read", "-e", dirs["乙"].name, term=None)
    assert "乙的帖子" in out
    code, _, err = w.ens("post", "x", term="t3")
    assert code != 0 and "ens new" in err


def test_read_skips_own_posts_but_moves_cursor_past_them(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@parser 自己发的一条")
    w.ok("post", "@conductor [checkpoint] 成员的帖子", term=parser)
    w.ok("post", "指挥又发一条")
    out = w.ok("read")
    assert "成员的帖子" in out and "自己发的一条" not in out and "指挥又发一条" not in out
    assert w.members()["conductor"]["last_read_seq"] == 4
    assert "没有未读" in w.ok("read")


def test_read_with_only_own_posts_is_empty_and_advances(w):
    w.start()
    w.add("parser")
    w.ok("post", "只有我自己的")
    assert "没有未读" in w.ok("read")
    assert w.members()["conductor"]["last_read_seq"] == 2


def test_read_since_also_hides_own_posts(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "指挥的话")
    w.ok("post", "@conductor 成员的话", term=parser)
    out = w.ok("read", "--since", "0")
    assert "成员的话" in out and "指挥的话" not in out and "实现 x" not in out


def test_read_remaining_count_ignores_own_posts(w):
    w.start()
    parser = w.add("parser")
    for i in range(3):
        w.ok("post", f"成员{i} " + "长" * 3000, term=parser)
        w.ok("post", f"指挥{i}")
    out = w.ok("read", env={"ENSEMBLE_READ_BUDGET": "100"})
    assert "成员0" in out and "还有 2 条" in out


def test_observer_still_sees_everything(w):
    w.start()
    w.add("parser")
    w.ok("post", "指挥的话")
    out = w.ok("read", "-e", w.dir.name, term=None)
    assert "指挥的话" in out and "实现 x" in out


def _open_task(w):
    out = w.ok("task", "补边界测试", term="t1")
    return out.split()[0]


def test_conductor_post_with_task_claims_open_task_for_one_mentioned_member(w):
    w.start()
    w.add("parser")
    tid = _open_task(w)
    p = w.ok("post", "@parser 接着做这个", "--task", tid)
    t = w.tasks()[tid]
    assert t["state"] == "claimed" and t["owner"] == "parser" and t["brief_seq"] == w.board()[-1]["seq"]
    assert w.members()["parser"]["task"] == tid


def test_claim_needs_open_task_one_mention_and_present_member(w):
    w.start()
    w.add("parser")
    w.add("docs")
    tid = _open_task(w)
    w.ok("post", "@parser @docs 一起看", "--task", tid)           # 点了两位
    w.ok("post", "没点人", "--task", tid)                          # 没点人
    assert w.tasks()[tid]["state"] == "open"
    w.ok("post", "@parser 做 E-1 之外的", "--task", "E-1")         # E-1 已是 claimed
    assert w.tasks()["E-1"]["owner"] == "parser"
    w.ok("dismiss", "docs")
    code, _, _ = w.ens("post", "@docs 来做", "--task", tid)         # 点离场成员：照旧报错，不认领
    assert code != 0 and w.tasks()[tid]["state"] == "open"


def test_member_post_with_task_does_not_claim(w):
    w.start()
    parser = w.add("parser")
    tid = _open_task(w)
    w.ok("post", "@conductor 随便说", "--task", tid, term=parser)
    assert w.tasks()[tid]["state"] == "open"


def test_unread_hints_follow_read_position_not_notifications(w):
    w.start()
    member = w.add("parser")
    w.ok("post", "--task", "E-1", "@parser first")
    w.ok("post", "unrelated")
    w.ok("post", "@all last")
    hint = "你有 2 条未读点名：#2 #4，运行 ens read"
    for args in [("wait", "--timeout", "0"), ("post", "progress"), ("tasks",), ("read", "--task", "E-1")]:
        assert w.ok(*args, term=member).splitlines()[-1] == hint
    out = w.ok("read", term=member, env={"ENSEMBLE_READ_BUDGET": "1"})
    assert out.splitlines()[-1] == "你有 1 条未读点名：#4，运行 ens read"
    assert "未读点名" not in w.ok("read", term=member)
    assert "未读点名" not in w.ok("tasks", term=member)


def test_done_requires_read_even_after_notice_unless_forced(w):
    w.start()
    member = w.add("parser")
    w.ok("post", "@parser change")
    w.ok("wait", "--timeout", "0", term=member)
    code, _, err = w.ens("post", "@conductor [done] ok", term=member)
    assert code == 1 and "#2" in err and "change" in err and "重新发 [done]" in err
    assert w.members()["parser"]["last_read_seq"] == 2
    assert len(w.board()) == 2 and w.tasks()["E-1"]["state"] == "claimed"
    assert "#3" in w.ok("post", "--force", "@conductor [done] ok", term=member)
    assert w.tasks()["E-1"]["state"] == "reported"
    w.ok("read", term=member)
    w.ok("post", "@conductor [done] revised", term=member)
    w.ok("post", "[done] closing")
