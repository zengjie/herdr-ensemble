"""看板点名、开头标签和通知文字的边界情况。"""
import pytest

from ensemble.rules import first_message, notice
from ensemble.store import leading_tag, parse_mentions


@pytest.mark.parametrize("text, expected", [
    ("", []),
    ("请看 #3", []),
    ("@tests @docs @tests，@docs", ["tests", "docs"]),
    ("请@docs，@tests看一下。", ["docs", "tests"]),  # 中文紧挨着 @ 也算点名
    ("（@QA_2）: @3-dev!", ["QA_2", "3-dev"]),
    ("a@example.com /@path .@file @@alias @docs", ["docs"]),
    ("@ @_name @-name @中文", []),
    ("@nobody @all", ["nobody", "all"]),
    ("@docs `@hidden`\n```\n@private\n```\n@tests @parser", ["docs", "tests", "parser"]),
])
def test_parse_mentions(text, expected):
    assert parse_mentions(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("", None),
    ("@docs", None),
    ("[done]", "done"),
    ("  \t[checkpoint]  \n进度", "checkpoint"),
    (" @docs，@qa-2：\n[blocked] 等确认", "blocked"),
    ("@docs[done]完成", "done"),
    ("@docs [Done]", None),
    ("[ done ]", None),
    ("进度 [done]", None),
    ("@docs [checkpoint] [done]", "checkpoint"),
    ("[custom] 正文", "custom"),
])
def test_leading_tag(text, expected):
    assert leading_tag(text) == expected


def test_notice_without_posts():
    assert notice([]) == ""


def test_notice_one_post():
    assert notice([{"seq": 7, "agent": "docs", "text": "正文"}]) == (
        "docs mentioned you in post #7. Run ens read to see it."
    )


def test_notice_keeps_all_post_numbers_and_lists_each_author_once():
    posts = [
        {"seq": 3, "agent": "tests"},
        {"seq": 5, "agent": "docs"},
        {"seq": 8, "agent": "tests"},
    ]
    assert notice(posts) == "Mentions in posts #3, #5, #8 from tests, docs. Run ens read to see them."


def test_member_rules_require_permission_for_desktop_launches():
    message = first_message(title="Test", name="dev", task="E-1", seq=1, brief="Run checks")
    assert ("- Do not launch GUI apps, open windows, or run binaries that can raise system dialogs on the user’s "
            "machine unless the brief explicitly allows it. Prefer headless, simulated, or stubbed runs. "
            "If you need a real launch, ask the conductor first.") in message.splitlines()
