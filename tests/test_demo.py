"""herdr-mod/demo/make_demo.py：每个档位生成的文件都能被 ensemble.store 读出来，内容符合档位的说明。"""
import importlib.util
import json
import re
from pathlib import Path

import pytest

from ensemble import store

SCRIPT = Path(__file__).parent.parent / "herdr-mod" / "demo" / "make_demo.py"
NOW = "2026-12-20 10:00:00"
SCENARIOS = ("normal", "needs-user", "finished", "fresh", "handoff", "showcase")


@pytest.fixture(scope="module")
def demo():
    spec = importlib.util.spec_from_file_location("make_demo", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make(demo, root, scenario, *extra, ens_id=None):
    args = [str(root), "--scenario", scenario, "--now", NOW, *extra]
    if ens_id:
        args += ["--id", ens_id]
    assert demo.main(args) == 0
    return store.Ensemble(Path(root) / (ens_id or f"demo-{scenario}"))


def unanswered(ens):
    posts = ens.posts()
    answered = {p["q"] for p in posts if p.get("kind") == "answer"}
    return [p for p in posts if p.get("kind") == "question" and p["q"] not in answered]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_files_are_readable_by_the_store(demo, tmp_path, scenario):
    e = make(demo, tmp_path, scenario)
    assert e.meta()["id"] == f"demo-{scenario}"
    members = e.members()
    assert "conductor" in members and members["conductor"]["role"] == "conductor"
    tasks = e.tasks()["tasks"]
    assert tasks and {t["state"] for t in tasks} <= {"open", "claimed", "reported", "returned", "accepted", "dropped"}
    posts = e.posts()
    assert [p["seq"] for p in posts] == list(range(1, len(posts) + 1))
    assert e.last_seq() == len(posts)
    assert e.posts(since=len(posts) - 1) == posts[-1:]
    for p in posts:
        assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", p["time"])
        assert p["mentions"] == store.parse_mentions(p["text"])
        assert "#{" not in p["text"]
    # 任务引用的帖子都存在
    for t in tasks:
        for key in ("brief_seq", "result_seq"):
            assert t[key] is None or 1 <= t[key] <= len(posts)
    # 时间不乱序，最后一条不晚于 --now
    times = [p["time"] for p in posts]
    assert times == sorted(times) and times[-1] <= NOW


def test_all_ensembles_finds_it(demo, tmp_path, monkeypatch):
    make(demo, tmp_path, "normal")
    monkeypatch.setenv("ENSEMBLE_STATE_DIR", str(tmp_path))
    assert [e.id for e in store.all_ensembles()] == ["demo-normal"]


def test_normal(demo, tmp_path):
    e = make(demo, tmp_path, "normal")
    states = {t["id"]: t["state"] for t in e.tasks()["tasks"]}
    assert {"accepted", "reported", "returned", "claimed", "open"} <= set(states.values())
    assert not e.meta()["ended"]
    assert not unanswered(e)  # 有一个问题，已经回答过
    assert any(p.get("kind") == "question" for p in e.posts())
    kinds = {p.get("kind") for p in e.posts()}
    assert {"brief", "accept", "return", "stall", "answer"} <= kinds
    assert len({m["agent"] for m in e.members().values() if m["agent"]}) >= 3  # 不同的程序
    assert any("```" in p["text"] for p in e.posts())  # 带代码块
    assert any(len(p["text"]) > 500 for p in e.posts())  # 有长帖子
    # 有人点了名对方还没读
    last = e.last_seq()
    unread = [n for n, m in e.members().items() if any(n in p["mentions"] and p["seq"] > m["last_read_seq"] for p in e.posts())]
    assert unread and last > 0


def test_needs_user(demo, tmp_path):
    e = make(demo, tmp_path, "needs-user")
    waiting = unanswered(e)
    assert len(waiting) == 1 and waiting[0]["options"]
    texts = [p["text"] for p in e.posts()]
    assert any("[blocked]" in t for t in texts)
    assert e.posts()[-1]["kind"] == "question"
    assert any(t["state"] == "reported" for t in e.tasks()["tasks"])
    assert any(p["agent"] == "场记" for p in e.posts())


def test_finished(demo, tmp_path):
    e = make(demo, tmp_path, "finished")
    assert e.meta()["ended"] and e.meta()["ended_at"]
    assert {t["state"] for t in e.tasks()["tasks"]} == {"accepted"}
    members = e.members()
    assert all(m["dismissed"] for n, m in members.items() if n != "conductor")
    assert sum(p.get("kind") == "dismiss" for p in e.posts()) == 5
    assert not unanswered(e)


def test_fresh(demo, tmp_path):
    e = make(demo, tmp_path, "fresh")
    assert len(e.posts()) <= 5
    assert set(e.members()) == {"conductor", "parser"}
    assert {t["state"] for t in e.tasks()["tasks"]} == {"claimed", "open"}


@pytest.mark.parametrize("n", [500, 2000])
def test_posts_pads_to_exactly_n(demo, tmp_path, n):
    e = make(demo, tmp_path, "normal", "--posts", str(n), ens_id="perf")
    posts = e.posts()
    assert len(posts) == n and e.last_seq() == n
    # 档位结尾的状态不变：最后一条还是场记的提醒之后的指挥回复
    base = make(demo, tmp_path, "normal", ens_id="base").posts()
    assert [p["text"] for p in posts[-3:]] == [p["text"] for p in base[-3:]]
    # 引用的序号在补帖子以后仍然指向同一条帖子的开头
    ref = next(p for p in posts if "详见 #" in p["text"])
    target = int(re.search(r"详见 #(\d+)", ref["text"]).group(1))
    assert posts[target - 1]["kind"] == "brief" and posts[target - 1]["task"] == "E-2"


def test_posts_fewer_than_scenario_is_an_error(demo, tmp_path):
    with pytest.raises(SystemExit):
        make(demo, tmp_path, "fresh", "--posts", "2")


@pytest.mark.parametrize("scenario", ["needs-user", "handoff"])
def test_same_arguments_same_files(demo, tmp_path, scenario):
    a = make(demo, tmp_path / "a", scenario, "--posts", "80")
    b = make(demo, tmp_path / "b", scenario, "--posts", "80")
    names = ["ensemble.json", "members.json", "tasks.json", "board.jsonl"] + (["context.json"] if scenario == "handoff" else [])
    for name in names:
        assert (a.path / name).read_bytes() == (b.path / name).read_bytes()


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_nothing_from_this_machine(demo, tmp_path, scenario):
    e = make(demo, tmp_path, scenario, "--posts", "60")
    blob = "".join((e.path / n).read_text() for n in ("ensemble.json", "members.json", "tasks.json", "board.jsonl", "context.json")
                   if (e.path / n).exists())
    for needle in ("/Users/", str(Path.home()), Path.home().name, "herdr", "Herdr", "ensemble"):
        assert needle not in blob, needle
    assert json.loads(e.path.joinpath("ensemble.json").read_text())["cwd"] == "/work/tl"


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("extra", [(), ("--posts", "200")])
def test_english_demo_has_no_chinese_and_says_lang_en(demo, tmp_path, scenario, extra):
    e = make(demo, tmp_path, scenario, "--lang", "en", *extra)
    assert e.meta()["lang"] == "en"
    for name in ("ensemble.json", "members.json", "tasks.json", "board.jsonl", "context.json"):
        if not (e.path / name).exists():
            continue
        text = (e.path / name).read_text()
        assert not re.search(r"[一-龥]", text), f"{name} still has Chinese"
    assert {p["agent"] for p in e.posts()} <= {"conductor", "parser", "store", "cli", "docs", "review", "user", "Scribe"}
    assert e.last_seq() == len(e.posts())


def test_default_demo_language_is_chinese(demo, tmp_path):
    e = make(demo, tmp_path, "normal")
    assert e.meta()["lang"] == "zh"
    assert any(p["agent"] == "场记" for p in e.posts())


@pytest.mark.parametrize("n", [30, 300, 2000])
def test_tasks_pads_to_exactly_n(demo, tmp_path, n):
    e = make(demo, tmp_path, "normal", "--tasks", str(n), ens_id="many")
    tasks = e.tasks()["tasks"]
    ids = [t["id"] for t in tasks]
    assert len(tasks) == n and len(set(ids)) == n
    assert e.tasks()["next"] == n + 1
    base = make(demo, tmp_path, "normal", ens_id="base").tasks()["tasks"]
    assert tasks[: len(base)] == base  # 原来的任务不变
    assert sum(t["state"] == "accepted" for t in tasks[len(base):]) > (n - len(base)) * 0.8
    assert all(t["owner"] is None for t in tasks if t["state"] == "open")


# 换人档位和 context.json ----------------------------------------------------------------


def context_of(e):
    path = e.path / "context.json"
    return json.loads(path.read_text()) if path.exists() else None


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_handoff_has_the_four_kinds_of_posts_in_order(demo, tmp_path, lang):
    e = make(demo, tmp_path, "handoff", "--lang", lang)
    posts = e.posts()
    scribe = "Scribe" if lang == "en" else "场记"
    reminders = [p for p in posts if p["agent"] == scribe and store.leading_tag(p["text"]) == "context"]
    assert [p["mentions"] for p in reminders] == [["conductor"], ["conductor"]]
    request = next(p for p in posts if p.get("kind") == "handoff_request")
    note = next(p for p in posts if p["agent"] == "parser" and store.leading_tag(p["text"]) == "handoff")
    rotate = next(p for p in posts if p.get("kind") == "rotate")
    limits = next(p for p in posts if p.get("kind") == "limits")
    assert limits["agent"] == scribe and limits["mentions"] == ["conductor"] and store.leading_tag(limits["text"]) == "limits"
    assert limits["seq"] < reminders[0]["seq"] < request["seq"] < note["seq"] < rotate["seq"] < reminders[1]["seq"]
    assert request["member"] == "parser" and request["mentions"] == ["parser"] and request["task"] == "E-5"
    assert note["mentions"] == ["conductor"] and len(note["text"].splitlines()) > 10
    assert rotate["member"] == "parser" and rotate["mentions"] == [] and rotate["text"].endswith(f"#{note['seq']}")
    # 看板 mod 用这几个格式读出成员名、对话长度、提醒线和新旧值（和 src/ensemble/messages.py 的 ctx_reminder、ctx_reminder2、
    # limits_changed、rotate_note 一致；逐字的核对在 test_demo_posts_match_the_messages）
    pattern = (r"^@conductor \[context\] (\w+)’s conversation now holds about (\d+) tokens .*?over (?:the second line, )?(\d+)" if lang == "en"
               else r"^@conductor \[context\] (\w+) 的对话已有约 (\d+) token.*?超过了(?:第二道线)? (\d+)")
    assert [re.match(pattern, p["text"], re.S).groups() for p in reminders] == [("parser", "412000", "400000"), ("store", "345000", "340000")]
    # 第二条是第二道线的提醒；看板 mod 的 CTX_SECOND 也按这一句认
    second = r"over the second line, \d+" if lang == "en" else r"超过了第二道线 \d+"
    assert [bool(re.search(second, p["text"])) for p in reminders] == [False, True]
    changed = (r"^@conductor \[limits\] The reminder lines for (\S+) changed: first line (.+?) → (.+?), second line" if lang == "en"
               else r"^@conductor \[limits\] (\S+) 的提醒线变了：第一道线 (.+?) → (.+?)，第二道线")
    assert re.match(changed, limits["text"]).group(1, 3) == ("codex", "150000")
    rotated = r"^parser rotated: (.+?) -> (.+?); handoff note #\d+$" if lang == "en" else r"^parser 换人：(.+?) → (.+?)；交接说明 #\d+$"
    assert re.match(rotated, rotate["text"])


def test_handoff_writes_mixed_context_by_default(demo, tmp_path):
    e = make(demo, tmp_path, "handoff")
    ctx = context_of(e)
    members = ctx["members"]
    present = {n for n, m in e.members().items() if n != "conductor" and not m["dismissed"]}
    assert set(members) == present and "conductor" not in members
    # 每位成员自己的两道线（src/ensemble/context.py 的格式）；顶层 limit 是各成员第一道线里最小的
    assert ctx["limit"] == min(m["limit"] for m in members.values() if m["limit"])
    for m in members.values():
        assert {"window", "limit", "limit2", "limit_source", "limit_specs"} <= set(m)
    over1 = {n for n, m in members.items() if m["tokens"] is not None and m["limit"] and m["limit"] < m["tokens"] <= m["limit2"]}
    over2 = {n for n, m in members.items() if m["tokens"] is not None and m["limit2"] and m["tokens"] > m["limit2"]}
    unknown = {n for n, m in members.items() if m["tokens"] is None}
    assert over1 == {"cli"} and over2 == {"store"} and unknown == {"review"}
    assert members["cli"]["limit_source"] == "file" and members["review"]["limit"] is None
    assert members["parser"]["tokens"] < 50000  # 刚换过人
    for m in members.values():
        assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", m["measured_at"])


@pytest.mark.parametrize("scenario", ["normal", "needs-user", "finished", "fresh"])
def test_other_scenarios_have_no_context_file_by_default(demo, tmp_path, scenario):
    assert context_of(make(demo, tmp_path, scenario)) is None


def test_context_modes(demo, tmp_path):
    assert context_of(make(demo, tmp_path, "handoff", "--context", "none", ens_id="none")) is None
    unknown = context_of(make(demo, tmp_path, "handoff", "--context", "unknown", ens_id="unknown"))
    assert unknown["members"] and all(m["tokens"] is None for m in unknown["members"].values())
    over = context_of(make(demo, tmp_path, "handoff", "--context", "over", ens_id="over"))
    known = [m for m in over["members"].values() if m["tokens"] is not None]
    assert known and all(m["tokens"] > m["limit"] for m in known)
    mixed = context_of(make(demo, tmp_path, "normal", "--context", "mixed", ens_id="mixed"))
    assert mixed["members"]["store"]["tokens"] > mixed["limit"]
    # 已结束的合奏里成员都离场了，文件里没有人
    assert context_of(make(demo, tmp_path, "finished", "--context", "mixed", ens_id="ended"))["members"] == {}


def test_regenerating_as_none_removes_the_old_context_file(demo, tmp_path):
    make(demo, tmp_path, "handoff", ens_id="same")
    assert context_of(make(demo, tmp_path, "handoff", "--context", "none", ens_id="same")) is None


# 作废的任务 ----------------------------------------------------------------------------


@pytest.mark.parametrize("n_tasks", [None, 300])
def test_dropped_marks_the_last_unpassed_tasks(demo, tmp_path, n_tasks):
    extra = ["--tasks", str(n_tasks)] if n_tasks else []
    base = make(demo, tmp_path, "normal", *extra, ens_id="base").tasks()["tasks"]
    tasks = make(demo, tmp_path, "normal", *extra, "--dropped", "2", ens_id="drop").tasks()["tasks"]
    unpassed = [t["id"] for t in base if t["state"] != "accepted"]
    dropped = [t["id"] for t in tasks if t["state"] == "dropped"]
    assert dropped == unpassed[-2:]
    assert [t["state"] for t in tasks if t["id"] not in dropped] == [t["state"] for t in base if t["id"] not in dropped]
    assert any(t["blocked_by"] == [dropped[0]] for t in tasks)


def test_dropped_tasks_are_nobodys_current_task(demo, tmp_path):
    e = make(demo, tmp_path, "normal", "--dropped", "4", ens_id="drop")
    dropped = {t["id"] for t in e.tasks()["tasks"] if t["state"] == "dropped"}
    assert len(dropped) == 4
    assert not dropped & {m.get("task") for m in e.members().values()}


def test_dropped_more_than_unpassed_is_an_error(demo, tmp_path):
    with pytest.raises(SystemExit):
        demo.main([str(tmp_path), "--scenario", "finished", "--now", NOW, "--dropped", "1"])


def test_demo_posts_match_the_messages(demo):
    """换人档位里场记的三条帖子逐字照抄 src/ensemble 的文字：看板 mod 的正则按这些格式读，src 改了文字这里会提醒。"""
    from ensemble import context, limits, messages
    e1 = {"tokens": 412000, "window": 1000000, "limit": 400000, "limit2": 800000, "calls": 148, "compactions": 1,
          "limit_specs": [["abs", 400000], ["abs", 800000]], "limit_source": "base"}
    e2 = {"tokens": 345000, "window": 400000, "limit": 240000, "limit2": 340000, "calls": 97, "compactions": 0,
          "limit_specs": [["ratio", 0.6], ["ratio", 0.85]], "limit_source": "base"}
    for lang, (c1, c2, ln) in (("zh", (demo.CTX1, demo.CTX2, demo.LIMITS_NOTE)), ("en", (demo.EN_CTX1, demo.EN_CTX2, demo.EN_LIMITS_NOTE))):
        with messages.using_language(lang):
            got = messages.msg("limits_changed", "codex", limits.spec_text(["ratio", 0.6]), limits.spec_text(["ratio", 0.85]),
                               limits.spec_text(["abs", 150000]), limits.spec_text(["ratio", 0.85]), messages.msg("limits_why_file"))
            r1 = context.reminder_text("parser", e1, "E-5", 1)
            r2 = context.reminder_text("store", e2, "E-2", 2)
        assert "@conductor [limits] " + got == ln
        assert "@conductor [context] " + r1 == c1
        assert "@conductor [context] " + r2 == c2


def test_showcase_has_what_the_screenshot_needs(demo, tmp_path):
    """README 的截图要一张图带到这些：四种程序、各种任务状态、一个等用户回答的问题、交付和验收、退回、场记提醒、换人、对话偏长。"""
    for lang in ("zh", "en"):
        e = make(demo, tmp_path / lang, "showcase", "--lang", lang)
        members = e.members()
        present = {n: m for n, m in members.items() if n != "conductor" and not m["dismissed"]}
        assert 4 <= len(present) <= 5
        assert {m["agent"] for m in present.values()} == {"claude", "codex", "agy", "grok"}
        states = [t["state"] for t in e.tasks()["tasks"]]
        assert 10 <= len(states) <= 15
        assert set(states) == {"accepted", "reported", "claimed", "returned", "open", "dropped"}
        assert states.count("accepted") >= 5
        posts = e.posts()
        kinds = {p.get("kind") for p in posts}
        assert {"accept", "return", "rotate", "handoff_request", "drop", "question"} <= kinds
        assert len(unanswered(e)) == 1 and 2 <= len(unanswered(e)[0]["options"]) <= 3
        assert any("[context]" in p["text"] for p in posts) and any("[handoff]" in p["text"] for p in posts)
        assert any("[done]" in p["text"] for p in posts)
        ctx = json.loads((e.path / "context.json").read_text())["members"]
        long_ = [n for n, c in ctx.items() if c["tokens"] and c["tokens"] > c["limit"]]
        assert len(long_) == 1 and members[long_[0]]["agent"] == "codex"


def test_stand_ins_point_members_at_live_terminals(demo, tmp_path, monkeypatch):
    calls = []

    def fake_hc(argv):
        calls.append(argv)
        return json.dumps({"address": f"t9{len(calls)}", "state": "live"}) + "\n"

    monkeypatch.setattr(demo, "_hc", fake_hc)
    e = make(demo, tmp_path, "showcase", "--stand-ins")
    members = e.members()
    assert len(calls) == len(members)
    assert {m["terminal"] for m in members.values()} == {f"t9{i}" for i in range(1, len(calls) + 1)}
    for argv in calls:
        assert argv[:3] == ["run", "--bg", "--no-notify"]
        script = Path(argv[-1])
        assert script.name in {"claude", "codex", "agy", "grok"}
        body = script.read_text()
        assert "7501;state=" in body and "exec sleep" in body
