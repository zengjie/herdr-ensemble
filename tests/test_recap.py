"""ens recap：让新开的或被压缩过的指挥对话能接着干。只读状态目录，不调模型。"""
import json

from ensemble import store


def build(w):
    """一场做到一半的合奏：两位成员、三个任务、两个问题（一个答了）、一份 [done]、一份 [handoff]。"""
    w.start("做个解析器")
    a = w.add("parser", brief="实现解析器", model="opus", effort="high")
    b = w.add("docs", brief="写文档")
    w.ok("task", "之后再做的清理")
    w.ok("ask", "解析器要不要支持严格模式？", "--option", "要", "--option", "不要")
    w.ok("ask", "文档用中文还是英文？\n第二行不该出现在一行摘要里", "--task", "E-2")
    w.ok("answer", "Q-1", "要，而且默认关闭", "--user", term=None, env={"ENSEMBLE_ID": w.dir.name})
    w.ok("post", "--task", "E-1", "@conductor [done] 解析器完成，pytest 通过\n第二行", term=a)
    w.ok("post", "@conductor [handoff] ## 现在做到哪\n文档写了一半", term=b)
    return a, b


def test_recap_has_every_part(w):
    build(w)
    out = w.ok("recap")
    assert "合奏「做个解析器」" in out and w.dir.name in out and str(w.workdir.resolve()) in out
    # 用户答过的每个问题和答案，带选项
    assert "Q-1" in out and "解析器要不要支持严格模式？" in out and "要、不要" in out and "答：要，而且默认关闭" in out
    assert "用户答过的问题（1 个）" in out
    # 任务的状态和负责人
    for line in ("E-1  reported  负责人 parser  实现解析器", "E-2  claimed  负责人 docs  写文档",
                 "E-3  open  负责人 -  之后再做的清理"):
        assert line in out, line
    # 每位在场成员最近一次 [done] 或 [handoff] 的第一行
    assert "parser（claude opus/high）任务 E-1" in out and "@conductor [done] 解析器完成，pytest 通过" in out
    assert "第二行" not in out.split("在场成员")[1].split("还没答")[0]
    assert "@conductor [handoff] ## 现在做到哪" in out
    # 还没答的问题只列一次，答过的不在这里
    pending = out.split("还没答的问题")[1]
    assert "Q-2" in pending and "文档用中文还是英文？ 第二行不该出现在一行摘要里" in pending and "Q-1" not in pending
    assert "还没答的问题（1 个）" in out
    assert "看板最新 #" in out and "指挥读到 #" in out


def test_recap_shows_the_latest_report_and_a_member_with_none(w):
    a, b = build(w)
    w.ok("post", "@conductor [done] 第二次交付", term=a)
    w.add("fresh", brief="还没交付")
    w.ok("dismiss", "docs")
    out = w.ok("recap")
    assert "第二次交付" in out and "解析器完成，pytest 通过" not in out
    assert "fresh" in out and "还没有交付过" in out
    assert "docs" not in out.split("在场成员")[1].split("还没答")[0]


def test_recap_of_an_empty_ensemble_and_answer_edits(w):
    w.start("空的")
    out = w.ok("recap")
    assert out.count("（没有）") == 4
    w.ok("ask", "选哪个？")
    w.ok("answer", "Q-1", "甲", "--user", term=None, env={"ENSEMBLE_ID": w.dir.name})
    w.ok("answer", "Q-1", "乙", "--user", term=None, env={"ENSEMBLE_ID": w.dir.name})
    out = w.ok("recap")
    assert "答：乙" in out and "答：甲" not in out  # 用户改过答案时只保留最后一次


def test_recap_is_read_only_and_never_calls_hc_or_a_model(w):
    build(w)
    before = {n: (w.dir / n).read_text() for n in ("board.jsonl", "members.json", "tasks.json")}
    calls = len(w.hc()["calls"])
    w.ok("recap")
    assert {n: (w.dir / n).read_text() for n in before} == before and len(w.hc()["calls"]) == calls
    assert not (w.dir / "context.json").exists()


def test_recap_works_from_a_fresh_conversation_outside_the_terminal(w):
    """指挥的对话换了新的，没有终端身份时，用编号也能取到摘要。"""
    build(w)
    out = w.ok("recap", "-e", w.dir.name, term=None)
    assert "做个解析器" in out and "E-2" in out


def test_recap_truncates_long_text_but_points_to_the_post(w):
    w.start("长")
    w.ok("ask", "问" * 2000)
    out = w.ok("recap")
    assert "问" * 500 in out and "问" * 600 not in out and "…" in out
    assert json.loads((w.dir / "ensemble.json").read_text())["title"] == "长" and store.Ensemble(w.dir).last_seq() == 1


def test_recap_in_english(w):
    w.ok("new", "Parser", "--lang", "en")
    w.ok("add", "dev", "--agent", "claude", "Build it")
    w.ok("ask", "Strict mode?", "--option", "yes")
    w.ok("answer", "Q-1", "yes", "--user", term=None, env={"ENSEMBLE_ID": w.dir.name})
    out = w.ok("recap")
    assert not any("一" <= c <= "鿿" for c in out), out
    assert "Questions the user has answered (1)" in out and "Answer: yes" in out and "owner dev" in out
