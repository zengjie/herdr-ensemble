"""ens rotate：用一份交接说明把成员换成同名的新成员；ens read --task。假 hc 只记录启动参数。"""
import json
import subprocess

import pytest

from ensemble import delivery, store
from ensemble.hc import Hc

HANDOFF = """@conductor [handoff]
## 现在做到哪
解析器写完了
## 我负责哪些文件
src/parser.py
## 定下的事和原因
用递归下降，因为错误位置好报
## 踩过的坑
空文件要特判
## 还没做完的事
补 --strict"""


def start_member(w, name="dev", agent="claude", **kw):
    w.start()
    term = w.add(name, agent=agent, brief="实现解析器\n细节：要快", **kw)
    w.set_status(term, "idle", 1)
    return term


def hand_over(w, name="dev"):
    old = w.members()[name]
    w.ok("rotate", name)
    w.ok("post", "--task", old["task"], HANDOFF, term=old["terminal"])


def test_first_run_asks_for_the_note_and_changes_nothing_else(w):
    old = start_member(w)
    out = w.ok("rotate", "dev")
    assert "已请 dev 写交接说明" in out and "再运行一次 ens rotate dev" in out
    post = w.board()[-1]
    assert post["agent"] == "conductor" and post["mentions"] == ["dev"] and post["kind"] == "handoff_request"
    assert post["task"] == "E-1" and post["member"] == "dev"
    for section in ("Where things stand", "Files I own", "Decisions and why", "Pitfalls hit", "Still to do", "[handoff]"):
        assert section in post["text"]
    assert w.members()["dev"]["terminal"] == old and not w.calls("kill") and len(w.calls("run")) == 1


def test_second_run_without_a_note_waits_and_does_not_ask_again(w):
    start_member(w)
    w.ok("rotate", "dev")
    count = len(w.board())
    out = w.ok("rotate", "dev")
    assert "还没收到 dev 的交接说明" in out and "--no-note" in out
    assert len(w.board()) == count and not w.calls("kill")
    # 别人的帖子、没有 [handoff] 的帖子都不算
    w.ok("post", "@conductor [checkpoint] 进展", term=w.members()["dev"]["terminal"])
    assert "还没收到" in w.ok("rotate", "dev")


def test_rotation_replaces_the_member_with_a_new_one_carrying_the_note(w):
    old = start_member(w)
    before_tasks = w.tasks()
    hand_over(w)
    e = store.Ensemble(w.dir)
    seq = w.board()[-1]["seq"]
    out = w.ok("rotate", "dev")
    assert "已换成新成员" in out
    m = w.members()["dev"]
    assert m["terminal"] != old and old not in w.hc()["terminals"] and not m["dismissed"]
    assert [c["argv"][0] for c in w.calls("kill")] == ["kill"] and w.calls("rm")
    assert w.tasks() == before_tasks and m["task"] == "E-1"
    # 同一个名字、同一个父终端、同一个目录，只是会话是新的
    first, second = [c["argv"] for c in w.calls("run")[-2:]]
    assert first[first.index("--name") + 1] == second[second.index("--name") + 1]
    assert first[first.index("--cwd") + 1] == second[second.index("--cwd") + 1]
    assert first[first.index("--parent") + 1] == second[second.index("--parent") + 1]
    command, message = second[-3], second[-1]
    assert "--session-id " + m["session_id"] in command and "--resume" not in command
    # 新成员的第一条消息：成员规矩 + 最初的任务说明 + 交接说明全文 + 查旧帖的办法
    assert "You are dev in the ensemble" in message and "Chinese" in message and "实现解析器\n细节：要快" in message and "Your brief appears below and in board post #1" in message
    assert HANDOFF in message and f"board #{seq}" in message and "ens read --task E-1" in message and "do not read it all" in message
    note = w.board()[-1]
    assert note["kind"] == "rotate" and note["member"] == "dev" and not note["mentions"] and f"#{seq}" in note["text"]
    assert not w.calls("send")
    assert e.members()["dev"]["launched"]


def test_shared_editor_rotation_keeps_commit_rule(w):
    start_member(w, role="build", workspace="inherit")
    w.ok("rotate", "dev", "--no-note")
    assert "Do not commit on any branch" in w.calls("run")[-1]["argv"][-1]


def test_rotation_keeps_model_effort_cursor_and_unread_mentions(w):
    start_member(w, model="opus", effort="high")
    w.ok("post", "@dev 先看这个")  # dev 没读到
    hand_over(w)
    before = w.members()["dev"]
    members = json.loads((w.dir / "members.json").read_text())
    members["members"]["dev"]["waiter"] = 99999
    members["members"]["dev"]["startup_prompt"] = {"kind": "trust"}
    (w.dir / "members.json").write_text(json.dumps(members))
    w.ok("rotate", "dev")
    m = w.members()["dev"]
    assert (m["model"], m["effort"], m["agent"]) == ("opus", "high", "claude")
    command = w.calls("run")[-1]["argv"][-3]
    assert "--model opus --effort high" in command
    assert m["last_read_seq"] == before["last_read_seq"] and m["last_nudged_seq"] == m["last_read_seq"]
    assert "waiter" not in m and "startup_prompt" not in m
    assert m["session_id"] != before["session_id"]


def test_unread_mention_is_delivered_to_the_new_member(w):
    start_member(w)
    hand_over(w)
    w.ok("post", "@dev 补一个测试")
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    w.ok("rotate", "dev")
    new = w.members()["dev"]["terminal"]
    w.set_status(new, "idle", 1)
    assert d.deliver_once() == 1 and w.calls("send")[-1]["argv"][-2] == new


def test_options_change_model_effort_or_program(w):
    start_member(w, model="opus", effort="high")
    hand_over(w)
    w.ok("rotate", "dev", "--model", "sonnet", "--effort", "low")
    m = w.members()["dev"]
    assert (m["model"], m["effort"]) == ("sonnet", "low")
    assert "--model sonnet --effort low" in w.calls("run")[-1]["argv"][-3]
    # 换成另一种程序：模型和强度是上一种程序的，不沿用
    hand_over(w)
    w.ok("rotate", "dev", "--agent", "codex")
    m = w.members()["dev"]
    assert m["agent"] == "codex" and m["model"] is None and m["effort"] is None and "session_id" not in m and m["started"]
    argv = w.calls("run")[-1]["argv"]
    assert "exec codex" in argv[-3] and argv[-1].startswith("Ensemble ") and "ens read --task E-1" in argv[-1]
    # 换成任意命令行程序
    hand_over(w)
    w.ok("rotate", "dev", "--agent", "echo -i")
    m = w.members()["dev"]
    assert m["agent"] == "echo -i" and "session_id" not in m and "started" not in m
    assert "exec echo -i" in w.calls("run")[-1]["argv"][-3]


def test_a_bad_option_is_refused_before_the_old_member_is_touched(w):
    old = start_member(w)
    hand_over(w)
    code, _, err = w.ens("rotate", "dev", "--agent", "echo -i", "--model", "x")
    assert code and "--model" in err
    assert w.members()["dev"]["terminal"] == old and not w.calls("kill")


def test_no_note_skips_the_request_and_tells_the_newcomer_to_start_from_the_files(w):
    old = start_member(w)
    w.set_status(old, "working", 1)  # 卡住了：状态不是空闲也照样换
    count = len(w.board())
    out = w.ok("rotate", "dev", "--no-note")
    assert "已换成新成员" in out
    message = w.calls("run")[-1]["argv"][-1]
    assert "left no handoff note" in message and "git diff" in message and "ens read --task E-1" in message
    assert [p["kind"] for p in w.board()[count:]] == ["rotate"] and "无" in w.board()[-1]["text"]
    assert w.members()["dev"]["terminal"] != old


def test_second_rotation_asks_again_instead_of_reusing_the_old_note(w):
    start_member(w)
    hand_over(w)
    w.ok("rotate", "dev")
    asks = [p for p in w.board() if p.get("kind") == "handoff_request"]
    out = w.ok("rotate", "dev")
    assert "已请 dev 写交接说明" in out
    assert len([p for p in w.board() if p.get("kind") == "handoff_request"]) == len(asks) + 1


def test_worktree_is_handed_over_as_is(w):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=w.workdir, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i"],
                   cwd=w.workdir, check=True)
    w.start()
    old = w.add("dev", workspace="worktree")
    before = w.members()["dev"]
    path = before["workspace"]
    w.set_status(old, "idle", 1)
    hand_over(w)
    w.ok("rotate", "dev")
    m = w.members()["dev"]
    assert (m["workspace"], m["branch"]) == (path, before["branch"])
    assert w.calls("run")[-1]["argv"][w.calls("run")[-1]["argv"].index("--cwd") + 1] == path
    assert subprocess.run(["git", "worktree", "list"], cwd=w.workdir, capture_output=True, text=True).stdout.count(path)
    assert "your own worktree" in w.calls("run")[-1]["argv"][-1]


def test_who_may_rotate_and_what_is_refused(w):
    start_member(w)
    other = w.add("other")
    for argv, caller, reason in [(("rotate", "dev"), other, "只有指挥"), (("rotate", "conductor"), "t1", "指挥不能"),
                                 (("rotate", "ghost"), "t1", "ghost")]:
        code, _, err = w.ens(*argv, term=caller)
        assert code and reason in err, argv
    w.ok("dismiss", "other")
    assert "离场" in w.ens("rotate", "other")[2]
    # 没有任务的成员没有可交接的内容
    members = json.loads((w.dir / "members.json").read_text())
    members["members"]["dev"]["task"] = None
    (w.dir / "members.json").write_text(json.dumps(members))
    assert "没有任务" in w.ens("rotate", "dev")[2]


def test_failed_start_keeps_the_note_and_can_be_retried(w):
    start_member(w)
    hand_over(w)
    w.hc_edit(lambda st: st.update(fail_run=True))
    code, _, err = w.ens("rotate", "dev")
    assert code and "没启动起来" in err
    assert w.members()["dev"]["terminal"] is None and w.members()["dev"]["task"] == "E-1"
    w.hc_edit(lambda st: st.update(fail_run=False))
    assert "已换成新成员" in w.ok("rotate", "dev")
    assert w.members()["dev"]["terminal"]


def test_english_ensemble_speaks_english_end_to_end(w):
    w.ok("new", "Test", "--lang", "en")
    w.ok("add", "dev", "--agent", "claude", "Fix the parser")
    old = w.members()["dev"]["terminal"]
    out = w.ok("rotate", "dev")
    request = w.board()[-1]["text"]
    for text in (out, request):
        assert not any("一" <= c <= "鿿" for c in text), text
    assert "Where things stand" in request and "[handoff]" in request
    w.ok("post", "@conductor [handoff] ## Where things stand\nhalf done", term=old)
    out = w.ok("rotate", "dev")
    message = w.calls("run")[-1]["argv"][-1]
    assert "half done" in message and "ens read --task E-1" in message and "Fix the parser" in message
    assert not any("一" <= c <= "鿿" for c in out + message), out + message


# ens read --task ----------------------------------------------------------


def test_read_task_prints_only_that_task_and_leaves_the_cursor_alone(w):
    term = start_member(w)
    w.ok("task", "另一件事")
    other = w.add("other", brief="别的活", task="E-2")
    w.ok("post", "--task", "E-1", "@conductor [checkpoint] 一半", term=term)
    w.ok("post", "--task", "E-2", "@conductor [checkpoint] 别的进展", term=other)
    w.ok("post", "@dev 无关帖子")
    before = w.members()["conductor"]["last_read_seq"]
    out = w.ok("read", "--task", "E-1")
    assert "一半" in out and "实现解析器" in out and "别的进展" not in out and "无关帖子" not in out and "别的活" not in out
    assert w.members()["conductor"]["last_read_seq"] == before
    assert "一半" not in w.ok("read", "--task", "E-1", "--since", "100")
    assert "没有属于 E-1" in w.ok("read", "--task", "E-1", "--since", "100")
    assert "E-9" in w.ens("read", "--task", "E-9")[2]


def test_read_task_cuts_at_the_budget_and_says_how_to_continue(w):
    term = start_member(w)
    for i in range(5):
        w.ok("post", "--task", "E-1", f"@conductor [checkpoint] 第{i}段 " + "字" * 100, term=term)
    out = w.ok("read", "--task", "E-1", env={"ENSEMBLE_READ_BUDGET": "250"})
    assert "第0段" in out and "第4段" not in out and "ens read --task E-1 --since" in out
    shown = [int(x[1:]) for x in out.split() if x.startswith("#") and x[1:].isdigit()]
    rest = w.ok("read", "--task", "E-1", "--since", str(max(shown)))
    assert "第4段" in rest and "第0段" not in rest


def test_rotate_assigns_open_task_and_preserves_handoff(w):
    start_member(w)
    w.ok("task", "写文档")
    hand_over(w)
    old = w.tasks()["E-1"]
    w.ok("rotate", "dev", "--task", "E-2", "补上安装说明")
    task = w.tasks()["E-2"]
    assert w.tasks()["E-1"] == old and w.members()["dev"]["task"] == "E-2"
    assert task["owner"] == "dev" and task["state"] == "claimed"
    brief, rotation = w.board()[-2:]
    assert brief["seq"] == task["brief_seq"] and brief["kind"] == "brief"
    assert brief["task"] == rotation["task"] == "E-2"
    message = w.calls("run")[-1]["argv"][-1]
    assert f'board post #{brief["seq"]}' in message and "You own task E-2" in message
    assert "补上安装说明" in message and "实现解析器" not in message and HANDOFF in message


def test_rotate_checks_task_before_killing_and_claims_only_on_success(w):
    start_member(w)
    w.ok("task", "下一项")
    for task in ("E-1", "E-9"):
        assert w.ens("rotate", "dev", "--no-note", "--task", task)[0]
    assert not w.calls("kill")
    w.hc_edit(lambda st: st.update(fail_run=True))
    assert w.ens("rotate", "dev", "--no-note", "--task", "E-2")[0]
    assert w.tasks()["E-2"]["state"] == "open" and w.members()["dev"]["task"] == "E-1"
    w.hc_edit(lambda st: st.update(fail_run=False))
    w.ok("rotate", "dev", "--no-note", "--task", "E-2")
    assert "下一项" in w.calls("run")[-1]["argv"][-1]


@pytest.mark.parametrize("note", [True, False])
def test_rotate_accepted_task_waits_without_repeating_brief(w, note):
    term = start_member(w)
    w.ok("post", "@conductor [done] 完成", term=term)
    w.ok("accept", "E-1")
    if note:
        hand_over(w)
    w.ok("rotate", "dev", *([] if note else ["--no-note"]))
    message = w.calls("run")[-1]["argv"][-1]
    assert "already been accepted" in message and "实现解析器" not in message
    assert "Do not redo" in message and "Wait for the next mention from the conductor" in message
    assert (HANDOFF in message) == note
    assert w.tasks()["E-1"]["state"] == "accepted"
