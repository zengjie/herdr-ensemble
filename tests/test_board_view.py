"""ens board：一帧的文字、--once、只读、刷新判断。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ensemble import board
from ensemble.store import Ensemble


def test_mod_share_control():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is needed for the Herdr board unit test")
    test = Path(__file__).with_name("mod_share.cjs")
    subprocess.run([node, str(test)], check=True, timeout=10)


def frame(w, **kw):
    out = w.ok("board", "--once", **kw)
    return out.splitlines()


def test_once_shows_three_sections(w):
    w.start("修侧栏")
    w.add("alice", brief="做解析器")
    w.ok("post", "@alice 先看一下", term="t1")
    out = w.ok("board", "--once")
    for s in ("合奏「修侧栏」", "名册", "任务清单", "最近的帖子", "alice", "E-1", "先看一下"):
        assert s in out
    assert "\x1b" not in out  # 管道里不带颜色


def test_once_is_read_only(w):
    w.start()
    w.add("alice")
    w.ok("post", "@alice hi")
    before = (w.dir / "members.json").read_text()
    w.ok("board", "--once", term=None, env={"ENSEMBLE_ID": w.dir.name})
    assert (w.dir / "members.json").read_text() == before


def test_unread_mention_is_visible_and_clears_after_read(w):
    w.start()
    t = w.add("alice")
    w.ok("post", "@alice 请看这条", term="t1")
    out = w.ok("board", "--once")
    assert "alice 未读" in out
    row = [l for l in out.splitlines() if l.startswith("alice")][0]
    assert "1 条" in row
    w.ok("read", term=t)
    out = w.ok("board", "--once")
    assert "alice 已读" in out and "alice 未读" not in out


def test_blocked_member_is_marked(w):
    w.start()
    t = w.add("alice")
    w.set_status(t, "blocked")
    out = w.ok("board", "--once")
    row = [l for l in out.splitlines() if l.startswith("alice")][0]
    assert "blocked" in row and "等人批准" in row


def test_missing_terminal_state(w):
    w.start()
    t = w.add("alice")
    w.hc_edit(lambda st: st["terminals"].pop(t))
    out = w.ok("board", "--once")
    assert "终端不在了" in out


def _members(**over):
    m = {"role": "member", "terminal": "t9", "agent": "claude", "model": None, "effort": None, "task": "E-1",
         "last_read_seq": 0, "dismissed": False}
    m.update(over)
    return m


def _post(seq, text, who="conductor", mentions=()):
    return {"seq": seq, "agent": who, "text": text, "time": f"2026-12-13T10:{seq % 60:02d}:00", "mentions": list(mentions)}


def render(posts, members=None, tasks=(), states=None, w=60, h=0, color=False):
    members = members or {"a": _members()}
    return board.render_frame(meta={"title": "T"}, ens_id="x", last_seq=posts[-1]["seq"] if posts else 0,
                              delivery_pid=None, posts=posts, members=members, tasks=list(tasks),
                              states=states or {"a": "idle"}, w=w, h=h, color=color)


def test_lines_fit_width_with_chinese():
    posts = [_post(1, "这是一段很长的中文帖子，" * 20, mentions=["a"])]
    members = {"a": _members(task="一个很长很长的任务编号" * 3)}
    for w_ in (20, 40, 80):
        for line in render(posts, members, w=w_):
            assert board.width(line) <= w_, (w_, line)


def test_long_post_truncated_to_few_lines():
    posts = [_post(1, "\n".join(f"第{i}行" for i in range(30)))]
    lines = render(posts)
    body = [l for l in lines if l.startswith("  ") and "行" in l]
    assert len(body) == board.MAX_POST_LINES
    assert "还有" in body[-1]


def test_height_limits_posts_newest_kept():
    posts = [_post(i, f"帖子{i}") for i in range(1, 30)]
    lines = render(posts, h=20)
    assert len(lines) <= 20
    text = "\n".join(lines)
    assert "帖子29" in text and "帖子1\n" not in text
    assert text.index("帖子28") < text.index("帖子29")  # 新的在下


def test_color_marks_blocked_row_and_stays_in_width():
    lines = render([], states={"a": "blocked"}, color=True)
    row = [l for l in lines if "\x1b[1;97;41m" in l]
    assert len(row) == 1 and "等人批准" in row[0]


def test_dismissed_members_hidden():
    lines = render([], {"a": _members(), "b": _members(dismissed=True)}, states={"a": "idle"})
    assert not any(l.startswith("b ") for l in lines)


def test_fingerprint_changes_only_when_files_change(w):
    w.start()
    w.add("alice")
    e = Ensemble(w.dir)
    f1 = board.fingerprint(e)
    assert board.fingerprint(e) == f1
    w.ok("post", "@alice 新帖")
    assert board.fingerprint(e) != f1


def test_board_needs_no_membership(w):
    w.start()
    code, out, err = w.ens("board", "--once", term="t77", env={"ENSEMBLE_ID": w.dir.name})
    assert code == 0 and "名册" in out


def test_questions_older_than_recent_posts_still_count(w):
    w.start()
    w.ok("ask", "颜色？")
    for i in range(42):
        w.ok("post", f"进度 {i}")
    w.ok("read")
    assert "等用户决定：1" in w.ok("board", "--once")
    w.ok("answer", "Q-1", "蓝")
    assert "等用户决定：0" in w.ok("board", "--once")
