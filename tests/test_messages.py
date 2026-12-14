"""检查两种语言的文案、选择顺序和整场合奏的输出。"""
import argparse
import json
import os
import re
import subprocess
import sys
from string import Formatter

import pytest

from ensemble import cli, delivery, messages, store
from ensemble.hc import Hc


def english(text):
    assert not re.search(r"[\u3400-\u9fff，。、；：（）「」]", text), text
    return text


def test_translations_are_complete():
    def fields(text):
        return sorted((name, spec, conv) for _, name, spec, conv in Formatter().parse(text) if name is not None)

    for key, pair in messages.MESSAGES.items():
        assert set(pair) == {"zh", "en"} and all(pair.values()), key
        assert fields(pair["zh"]) == fields(pair["en"]), key
        english(pair["en"])


@pytest.mark.parametrize("setting,lc,lang,expected", [
    ("zh", "en_US", "en_US", "zh"), ("en", "zh_CN", "zh_CN", "en"),
    ("", "zh_TW", "en_US", "zh"), ("", "C", "zh_CN", "en"),
    ("", "", "ZH_CN.UTF-8", "zh"), ("", "", "fr_FR", "en"), ("", "", "", "en"),
])
def test_environment_order(w, setting, lc, lang, expected):
    env = {"ENSEMBLE_LANG": setting, "LC_ALL": lc, "LANG": lang}
    out = w.ok("new", "Test", env=env)
    assert store.Ensemble(w.dir).meta()["lang"] == expected
    assert ("已建立" in out) == (expected == "zh")
    assert "You are the conductor" in w.ok("guide", env=env)  # 只给 agent 看的文字不随语言变


def test_legacy_ensemble_stays_chinese(w, monkeypatch):
    w.start("Test")
    e = store.Ensemble(w.dir)
    meta = e.meta()
    meta.pop("lang")
    e.save_meta(meta)
    monkeypatch.setenv("ENSEMBLE_LANG", "en")
    assert "合奏" in w.ok("status")
    term = w.add("dev", brief="Fix")
    first = w.hc()["terminals"][term]["argv"][-1]
    assert "You are dev" in first and "in Chinese" in first and "成员" in first  # 英文规矩，加一行中文称呼表
    w.ok("post", "@dev Check")
    waited = w.ok("wait", "--timeout", "0", term=term)
    assert "mentioned you in post" in waited and "not typed by the user" not in waited  # 命令自己的输出不用加来源标记
    english(w.ok("guide", "member"))


def test_english_help_and_standalone_commands(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_LANG", "en")

    def check_help(parser, *path):
        english(w.ok(*path, "--help", term=None))
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    check_help(child, *path, name)

    check_help(cli.build_parser())
    # 指挥提示词里只有一处中文：中文合奏的称呼表
    assert "--lang en" in english(w.ok("guide", term=None).replace("指挥, member = 成员, reviewer = 审阅, scribe = 场记, dismissed or left = 离场", ""))
    assert "[done]" in english(w.ok("guide", "member", term=None))
    english(w.ok("--version", term=None))
    monkeypatch.setenv("PATH", str(w.tmp))
    monkeypatch.setenv("HERDR_APP_HOME", str(w.tmp))
    english(w.ok("mod", "install", term=None))
    english(w.ok("mod", "status", term=None))
    assert "HC_TERMINAL_ID" in english(w.ens("new", "Test", term=None)[2])


def test_english_commands_in_chinese_environment(w):
    def run(*args, term="t1"):
        return english(w.ok(*args, term=term))

    run("new", "Test", "--lang", "en")
    e = store.Ensemble(w.dir)
    assert e.meta()["lang"] == "en"
    run("task", "Fix")
    run("add", "dev", "--agent", "claude", "--task", "E-1", "Fix it")
    old = w.members()["dev"]["terminal"]
    assert "[checkpoint]" in english(w.hc()["terminals"][old]["argv"][-1])
    w.set_status(old, "done", 1)
    run("model", "dev", "--effort", "high")
    dev = w.members()["dev"]["terminal"]
    w.set_status(dev, "idle", 0)
    run("post", "@dev Continue")
    assert "ens read" in run("wait", "--timeout", "0", term=dev)
    run("read", term=dev)
    run("post", "@dev Verify")
    run("post", "@dev Again")
    d = delivery.Delivery(e, Hc())
    assert d.deliver_once() == 1
    assert "ens read" in english(w.calls("send")[-1]["argv"][-1])
    run("ask", "Which?", "--option", "A")
    run("answer", "Q-1", "A", "--user", "-e", e.id, term=None)
    run("questions", "--all")
    assert "Unread mentions (2)" in run("tasks", term=dev)
    run("read", term=dev)
    run("post", "@conductor [done] Ready", term=dev)
    run("return", "E-1", "Check")
    run("read", term=dev)
    run("post", "@conductor [done] Checked", term=dev)
    run("accept", "E-1")
    w.set_status("t1", "idle")
    d.check_stall(0)
    d.check_stall(1000)
    assert w.board()[-1]["agent"] == "Scribe" and "[stall]" in w.board()[-1]["text"]
    run("status")
    run("tasks")
    run("board", "--once")
    run("read")
    for args in (("land", "dev"), ("post", "@unknown Test"), ("answer", "Q-9", "X")):
        code, _, err = w.ens(*args)
        assert code and english(err)
    run("dismiss", "dev")
    run("end")
    english(json.dumps(w.board(), ensure_ascii=False))
    # 已结束的合奏会让 deliver 读完元数据就退出，不需要真的 hc 终端。
    result = subprocess.run([sys.executable, "-m", "ensemble", "deliver", "-e", e.id],
                            env=dict(os.environ, ENSEMBLE_TICK="0.01"), timeout=10,
                            capture_output=True, text=True, check=True)
    assert "Stopping delivery" in english(result.stdout + result.stderr)
