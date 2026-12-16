"""收场和交接时指挥看到的提示：ens read 的验收提示、ens end 的拒绝和 --dismiss-all、结束后不能发帖、ens guide。"""
import re

from ensemble import messages


def deliver(w, name="dev"):
    w.start()
    term = w.add(name)
    w.ok("post", "--task", "E-1", "@conductor [done] 做完了，pytest 通过", term=term)
    return term


def test_read_prints_accept_commands_for_a_done_post_that_mentions_the_conductor(w):
    deliver(w)
    out = w.ok("read")
    assert "ens accept E-1" in out and 'ens return E-1 "原因"' in out
    # 已经验收的任务、成员自己读、没点指挥名的 [done] 都不提示
    w.ok("accept", "E-1")
    assert "ens accept" not in w.ok("read", "--since", "0")


def test_no_hint_for_members_or_for_other_posts(w):
    term = deliver(w)
    assert "ens accept" not in w.ok("read", term=term, env={"ENSEMBLE_READ_BUDGET": "99999"})
    w.ok("post", "@conductor [checkpoint] 进展", term=term)
    w.ok("post", "[done] 没有点名", term=term)
    out = w.ok("read")
    assert out.count("ens accept") == 1  # 只有第一条 [done] 在任务上并且点了指挥


def test_end_refuses_while_members_are_present_and_names_them(w):
    w.start()
    w.add("a")
    w.add("b")
    code, _, err = w.ens("end")
    assert code and "a、b" in err and "--dismiss-all" in err
    assert not w.calls("kill") and not json_meta(w).get("ended")
    w.ok("dismiss", "a")
    code, _, err = w.ens("end")
    assert code and "b" in err and "a、" not in err


def json_meta(w):
    import json
    return json.loads((w.dir / "ensemble.json").read_text())


def test_end_dismiss_all_dismisses_everyone_then_ends(w):
    w.start()
    ta, tb = w.add("a"), w.add("b")
    out = w.ok("end", "--dismiss-all")
    assert "已结束" in out and json_meta(w)["ended"]
    members = w.members()
    assert members["a"]["dismissed"] and members["b"]["dismissed"]
    assert ta not in w.hc()["terminals"] and tb not in w.hc()["terminals"]


def test_end_with_nobody_present_needs_no_flag(w):
    w.start()
    assert "已结束" in w.ok("end")


def test_status_after_end_has_no_delivery_line_and_post_is_refused(w):
    w.start()
    assert "投递进程" in w.ok("status")
    ens_id = w.dir.name
    w.ok("end")
    out = w.ok("status", "-e", ens_id)
    assert "投递进程" not in out and "已结束" in out
    code, _, err = w.ens("post", "@conductor 还在吗", "-e", ens_id)
    assert code and "已结束" in err
    assert w.board() == []


def test_post_refusal_in_english(w):
    w.ok("new", "T", "--lang", "en")
    ens_id = w.dir.name
    w.ok("end")
    code, _, err = w.ens("post", "hello", "-e", ens_id)
    assert code and "has ended" in err and not re.search(r"[一-鿿]", err)


def test_guide_has_trouble_section_brief_example_and_member_note(w):
    text = w.ok("guide", term=None)
    for needle in ("## When something goes wrong", "A complete brief looks like this", "## Split the work",
                   "## Reuse, add, or rotate", "ens end --dismiss-all", "`ens rotate <name>`",
                   "Use `--separate` only for a different piece of work that must stay apart from a live ensemble of another conductor",
                   "Run `ens end` only when the user's whole piece of work is finished or the user asks you to end"):
        assert needle in text, needle
    assert not re.search(r"[一-鿿]", text.replace("指挥, member = 成员, reviewer = 审阅, scribe = 场记, dismissed or left = 离场", ""))
    member = w.ok("guide", "member", term=None)
    assert member.startswith("These are the rules every member receives") and "{name}" in member and "{language_rule}" in member


def test_agent_text_is_english_only_and_language_line_follows_the_ensemble(w):
    zh = messages.AGENT_MESSAGES["language_zh"]
    assert "指挥" in zh and "场记" in zh and "Chinese" in zh
    assert not re.search(r"[一-鿿]", messages.AGENT_MESSAGES["language_en"])
    for key, text in messages.AGENT_MESSAGES.items():
        if key != "language_zh":
            assert not re.search(r"[一-鿿]", text), key
    # 成员的第一条消息、点名通知、交接请求全是英文；中文合奏只多出称呼表这一行
    w.start()
    term = w.add("dev", brief="实现 x")
    first = w.hc()["terminals"][term]["argv"][-1]
    assert "You are dev" in first and "Write board posts and talk to the user in Chinese" in first and "指挥" in first
    w.ok("rotate", "dev")
    request = w.board()[-1]["text"]
    assert "Please post a handoff note" in request and not re.search(r"[一-鿿]", request)
