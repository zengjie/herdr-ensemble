"""提醒线怎么定：内置基础值、context-limits.json、环境变量，以及线变了要在看板上告诉指挥。"""
import json
import time

import pytest

from ensemble import delivery, limits, store
from ensemble.hc import Hc

from test_context import assistant, catalog, claude_session, home, report_done, setup_delivery  # noqa: F401


@pytest.fixture(autouse=True)
def state(w, monkeypatch):
    """限制文件放在测试自己的状态目录里；不带环境变量。"""
    monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT", raising=False)
    return w.root


def settings(w, data):
    w.root.mkdir(parents=True, exist_ok=True)
    (w.root / "context-limits.json").write_text(json.dumps(data))


def lines(agent, window, *names):
    got = limits.resolve(agent, list(names), window)
    return got["first"], got["second"], got["source"]


def test_base_values_by_program_and_window(w):
    assert lines("claude", 1_000_000) == (400_000, 800_000, "base")
    assert lines("claude", 200_000) == (120_000, 170_000, "base")  # 窗口小于 1M：60% 和 85%
    assert lines("codex", 475_000) == (285_000, 403_750, "base")
    assert lines("agy -i", None) == (120_000, 250_000, "base")  # 绝对数，不需要窗口
    assert lines("grok", 500_000) == (250_000, 400_000, "base")
    assert lines("pi", 600_000) == (300_000, 510_000, "base")  # 其他程序：窗口的 50% 和 85%
    assert lines("pi", 2_000_000) == (500_000, 1_700_000, "base")  # 第一道线最多 500000


def test_lines_that_need_a_window_are_missing_when_the_window_is_unknown(w):
    assert lines("claude", None) == (None, None, "base")
    assert lines("codex", None) == (None, None, "base")
    assert lines("pi", None) == (None, None, "base")


def test_environment_variable_integer_percent_zero_and_garbage(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "150000")
    assert lines("claude", 1_000_000) == (150_000, 800_000, "env")  # 只设第一道线
    assert lines("claude", None) == (150_000, None, "env")
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "40%")
    assert lines("codex", 475_000) == (190_000, 403_750, "env")
    assert lines("codex", None) == (None, None, "env")  # 比例要窗口
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "0")
    assert lines("claude", 1_000_000) == (None, None, "env")
    for bad in ("abc", "-5", "40%%", "1.5"):
        monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", bad)
        assert lines("claude", 1_000_000) == (400_000, 800_000, "base"), bad  # 写错的按没设处理


def test_context_limits_file_program_model_and_object_forms(w, monkeypatch):
    settings(w, {"claude": 350_000, "claude:opus": "30%", "claude:claude-opus-5-5": {"first": 111_000, "second": "90%"},
                 "codex": "50%", "grok": 0, "agy": "bad", "pi": {"first": "x"}})
    assert lines("claude", 1_000_000, None, "claude-sonnet-5-5") == (350_000, 800_000, "file")  # 只写第一道线，第二道用基础值
    assert lines("claude", 1_000_000, None, "claude-fable-5-2") == (350_000, 800_000, "file")
    # 「claude:opus」对得上 claude-opus-4-8（- 隔开的整段）；整个名字对得上的更优先
    assert lines("claude", 1_000_000, None, "claude-opus-4-8") == (300_000, 800_000, "file")
    assert lines("claude", 1_000_000, None, "claude-opus-5-5") == (111_000, 900_000, "file")
    assert lines("codex", 400_000) == (200_000, 340_000, "file")
    assert lines("grok", 500_000) == (None, None, "file")  # 0：两道线一起关
    assert lines("agy", None) == (120_000, 250_000, "base")  # 写错的那条被忽略
    assert lines("pi", 600_000) == (300_000, 510_000, "base")
    settings(w, "not an object")
    assert lines("claude", 1_000_000) == (400_000, 800_000, "base")


def test_model_key_matches_whole_dash_separated_pieces_and_the_longest_wins(w):
    settings(w, {"claude": 900_000, "claude:opus": 500_000, "claude:opus-5-5": 450_000, "claude:opu": 1})
    assert lines("claude", 1_000_000, "claude-opus-5-5")[0] == 450_000
    assert lines("claude", 1_000_000, "claude-opus-4-8")[0] == 500_000
    assert lines("claude", 1_000_000, "claude-sonnet-5-5")[0] == 900_000  # 「opu」不是整段
    assert lines("claude", 1_000_000, "opus")[0] == 500_000  # 启动时的 --model 写法


def test_environment_variable_beats_the_file_and_the_file_beats_the_base(w, monkeypatch):
    settings(w, {"claude": 300_000})
    assert lines("claude", 1_000_000) == (300_000, 800_000, "file")
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "200000")
    assert lines("claude", 1_000_000) == (200_000, 800_000, "env")


# 线变了要让指挥（再转告用户）知道 ----------------------------------------------------------------


def limits_posts(w):
    return [p for p in w.board() if p.get("kind") == "limits"]


def test_changed_lines_are_posted_once_with_the_reason_and_remembered_in_the_state_root(w, home, monkeypatch):
    d, path, term = setup_delivery(w, home, monkeypatch)
    d.check_context(0)
    assert not limits_posts(w)  # 第一次见到：只记下，不发
    seen = json.loads((w.root / "context-limits-seen.json").read_text())
    assert seen["claude:claude-test"]["specs"] == [["abs", 400_000], ["abs", 800_000]] and seen["claude:claude-test"]["source"] == "base"
    d.check_context(10)
    assert not limits_posts(w)  # 没变，不发
    settings(w, {"claude": 300_000})  # 用户改了 context-limits.json
    d.check_context(20)
    [post] = limits_posts(w)
    assert post["mentions"] == ["conductor"] and post["agent"] == "场记" and post["text"].startswith("@conductor [limits] ")
    for words in ("claude:claude-test", "400000 → 300000", "context-limits.json", "ens 不会自己改线", "告诉用户"):
        assert words in post["text"], words
    d.check_context(30)
    assert len(limits_posts(w)) == 1  # 同一次变化只发一次
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "250000")
    d.check_context(40)
    assert "环境变量 ENSEMBLE_CONTEXT_LIMIT" in limits_posts(w)[1]["text"]
    monkeypatch.delenv("ENSEMBLE_CONTEXT_LIMIT")
    (w.root / "context-limits.json").unlink()
    d.check_context(50)
    assert "回到内置基础值" in limits_posts(w)[2]["text"] and "250000 → 400000" in limits_posts(w)[2]["text"]
    # ens 升级后基础值变了：上次记的基础值和现在的不一样，来源都是基础值
    seen = json.loads((w.root / "context-limits-seen.json").read_text())
    seen["claude:claude-test"]["specs"][0] = ["abs", 350_000]
    (w.root / "context-limits-seen.json").write_text(json.dumps(seen))
    d.check_context(60)
    assert "升级" in limits_posts(w)[3]["text"] and "350000 → 400000" in limits_posts(w)[3]["text"]
    assert len(limits_posts(w)) == 4


def test_a_line_that_only_gained_the_window_cap_wording_is_not_posted(w, home, monkeypatch):
    """12-22 #2431：[limits] 写「120000 → 120000，250000 → 250000」，只是多了「(最多到窗口的 85%)」。"""
    d, path, term = setup_delivery(w, home, monkeypatch)
    d.check_context(0)
    seen = json.loads((w.root / "context-limits-seen.json").read_text())
    seen["claude:claude-test"]["specs"] = [["abs", 400_000], ["abs", 800_000, 0.85]]  # 记下时第二道线带着上限的写法
    (w.root / "context-limits-seen.json").write_text(json.dumps(seen))
    d.check_context(10)
    assert not limits_posts(w)
    seen = json.loads((w.root / "context-limits-seen.json").read_text())
    assert seen["claude:claude-test"]["specs"] == [["abs", 400_000], ["abs", 800_000]]  # 记的值跟上了，下次不再比出差别


def test_ens_limits_lists_lines_sources_and_when_they_changed(w, home, monkeypatch):
    out = w.ok("limits", term=None)
    assert "还没有记录" in out and "claude，窗口 1M 的模型" in out and "400000" in out and "800000" in out
    assert "窗口的 60%" in out and "没有官方阈值" in out
    d, path, term = setup_delivery(w, home, monkeypatch)
    d.check_context(0)
    settings(w, {"claude:claude-test": "25%", "grok": "oops"})
    monkeypatch.setenv("ENSEMBLE_CONTEXT_LIMIT", "300000")
    out = w.ok("limits", term=None)
    assert "claude:claude-test" in out and "基础值，来自社区经验" in out and time.strftime("%Y-%m-%d") in out
    assert 'claude:claude-test: "25%"' in out and "ENSEMBLE_CONTEXT_LIMIT=300000" in out and "写法不对" in out
    d.check_context(10)
    assert "环境变量 ENSEMBLE_CONTEXT_LIMIT" in w.ok("limits", term=None)
    assert "Built-in" in w.ens("limits", term=None, env={"ENSEMBLE_LANG": "en"})[1]


def test_agy_second_line_stays_below_a_smaller_window(w):
    """agy 有时给一段对话报 256000 的窗口，并在约 99% 自己压缩。12-22 一位成员在 255732 token 时才收到第二道线提醒
    （「占窗口的 100%」），下一次调用就压缩了。第二道线最多到窗口的 85%。"""
    assert lines("agy", 512_000) == (120_000, 250_000, "base")
    assert lines("agy", 256_000) == (120_000, 217_600, "base")
    assert limits.spec_text(limits.base("agy", None)[1]) == "250000（最多到窗口的 85%）"
    assert "250000（最多到窗口的 85%）" in limits.report()
