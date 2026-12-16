"""用户在对话和看板上回答同一组问题。"""
from ensemble import store, wait


def test_ask_options_task_and_read_only_listing(w):
    w.start()
    w.ok("task", "布局")
    assert "Q-1" in w.ok("ask", "@all 用哪个？", "--option", "左", "--option", "右", "--task", "E-1")
    w.ok("post", "进展")
    assert "Q-2" in w.ok("ask", "还有别的意见吗？")
    first, _, second = w.board()
    assert first["kind"] == "question" and first["agent"] == "conductor" and first["q"] == "Q-1"
    assert first["text"] == "@all 用哪个？" and first["mentions"] == []
    assert first["options"] == ["左", "右"] and first["task"] == "E-1"
    assert "options" not in second and "task" not in second
    assert w.tasks()["E-1"]["state"] == "open"
    before = w.members()
    out = w.ok("questions", "-e", w.dir.name, term=None)
    assert all(s in out for s in ("Q-1", "Q-2", "conductor", "前", "左", "右", "还有别的意见吗？"))
    assert before == w.members()


def test_answers_notify_only_for_direct_user_and_last_answer_wins(w):
    w.start()
    w.ok("ask", "颜色？")
    w.ok("ask", "字体？")
    w.ok("answer", "Q-1", "蓝色 @all")
    via = w.board()[-1]
    assert via["agent"] == "user" and via["via"] == "conductor" and via["mentions"] == []
    assert via["kind"] == "answer" and via["q"] == "Q-1" and via["text"] == "蓝色 @all"
    w.ok("answer", "Q-1", "蓝色", "--user", "-e", w.dir.name)
    recorded = w.board()[-1]
    assert recorded["via"] == "conductor" and recorded["mentions"] == []
    w.ok("answer", "Q-1", "绿色 @none", "--user", "-e", w.dir.name, term=None)
    direct = w.board()[-1]
    assert direct["agent"] == "user" and "via" not in direct and direct["mentions"] == ["conductor"]
    assert wait.pending(store.Ensemble(w.dir), "conductor") == [direct]
    assert "Q-1" not in w.ok("questions") and "Q-2" in w.ok("questions")
    out = w.ok("questions", "--all")
    assert "绿色" in out and "蓝色" not in out and "Q-1" in out
    out = w.ok("read")
    assert "Q-1" in out and "绿色" in out
    assert "等用户决定：1" in w.ok("status")
    w.ok("answer", "Q-2", "宋体")
    assert "等用户决定：0" in w.ok("status")
    assert "Q-3" in w.ok("ask", "字号？")


def test_bad_input_does_not_create_posts(w):
    w.start()
    t = w.add("dev")
    w.ok("ask", "怎么办？")
    before = w.board()
    for term, args in [(t, ["ask", "问题"]), ("t1", ["ask", "  "]), ("t1", ["ask", "?", "--task", "E-9"]),
                       ("t1", ["answer", "Q-99", "a"]), ("t1", ["answer", "Q-1", " "]),
                       (None, ["answer", "Q-1", "a", "-e", w.dir.name])]:
        assert w.ens(*args, term=term)[0] != 0
    assert w.board() == before


def test_user_is_reserved_and_never_a_notification_target(w):
    w.start()
    assert w.ens("add", "user", "--agent", "claude", "x")[0]
    w.ok("post", "@user 请看")
    assert not w.board()[-1]["mentions"]
    w.add("dev")
    w.ok("task", "布局")
    w.ok("post", "@user @dev 布局", "--task", "E-2")
    assert w.board()[-1]["mentions"] == ["dev"] and w.tasks()["E-2"]["owner"] == "dev"


def test_two_views_answer_once_and_reject_stale_correction(w):
    from concurrent.futures import ThreadPoolExecutor
    from ensemble import ops

    w.start()
    w.ok("ask", "颜色？")
    e = store.Ensemble(w.dir)
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: ops.answer(e, "Q-1", "A", None, previous=0), range(2))
    assert a == b and w.board() == [w.board()[0], a]
    assert wait.pending(e, "conductor") == [a]
    w.ok("answer", "--previous", str(a["seq"]), "Q-1", "B")
    assert w.ens("answer", "--previous", str(a["seq"]), "Q-1", "C")[0]
    assert w.ens("answer", "--previous", "0", "Q-1", "C")[0]
    w.ok("answer", "Q-1", "A")
    w.ok("answer", "Q-1", "A")
    assert [p["text"] for p in w.board()[1:]] == ["A", "B", "A"]


def test_board_cards(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    subprocess.run(["node", Path(__file__).with_name("mod_cards.cjs"), tmp_path], check=True, timeout=10)


def test_ask_tells_conductor_to_ask_once_and_answer_here_closes_it(w):
    # Codex 的 request_user_input 提问框在看板答完后不会关，同一问题再问一遍，用户就得答两次。
    w.start()
    out = w.ok("ask", "颜色？", "--option", "蓝")
    assert "Q-1" in out
    assert "Ask it only there" in out and "request_user_input" in out and "AskUserQuestion" in out
    assert 'ens answer Q-1 "<answer>"' in out
    w.ok("answer", "Q-1", "蓝")
    assert "Q-1" not in w.ok("questions")
    assert w.board()[-1]["mentions"] == []


def test_guide_asks_in_one_place(w):
    guide = w.ok("guide", term=None)
    section = guide.split("## Ask the user for decisions", 1)[1].split("\n## ", 1)[0]
    assert "request_user_input" in section and "AskUserQuestion" in section
    assert "Explain what needs deciding" not in section
    assert 'ens answer Q-2 "<answer>"' in section
