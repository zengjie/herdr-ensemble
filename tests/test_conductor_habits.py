"""指挥的三个坏习惯：验收不看成品、简报里写没查过的事实、验收后在旧任务下派新活或重复纠正。"""
import json



def _deliver(w):
    w.start()
    term = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] 做完了", term=term)
    return term


def test_conductor_guide_has_the_three_habits():
    from pathlib import Path
    text = (Path(__file__).parents[1] / "src/ensemble/prompts/conductor.md").read_text()
    for needle in ("open the result itself the way the user will",
                   "a member's report and passing checks are evidence, and the result is what you accept",
                   "check the whole against the request before you report progress as done",
                   "what the user said (quoted), what you verified (say where), and what you assume",
                   "against the reference itself before members build on them",
                   "New work after a task is accepted gets a new task",
                   "never a plain post under the accepted task",
                   "never both, and combine several corrections into one message"):
        assert needle in text, needle


def test_return_right_after_a_post_to_the_owner_still_works_and_says_so(w):
    _deliver(w)
    w.ok("post", "--task", "E-1", "@dev 还差空字符串")
    seq = w.board()[-1]["seq"]
    out = w.ok("return", "E-1", "还差空字符串")
    assert w.tasks()["E-1"]["state"] == "returned"
    assert f"post #{seq}" in out and "extra turn" in out and "return reason alone" in out


def test_return_without_an_earlier_post_or_after_a_minute_has_no_extra_line(w):
    _deliver(w)
    # 派活的简报在成员交付之前，不算纠正
    assert "extra turn" not in w.ok("return", "E-1", "漏了")


def test_a_post_older_than_a_minute_does_not_count(w):
    _deliver(w)
    w.ok("post", "--task", "E-1", "@dev 再看一遍")
    path = w.dir / "board.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["time"] = "2000-01-01 00:00:00"
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    assert "extra turn" not in w.ok("return", "E-1", "又漏了")


def test_conductor_post_to_the_owner_of_an_accepted_task_is_published_with_a_hint(w):
    _deliver(w)
    w.ok("accept", "E-1")
    out = w.ok("post", "--task", "E-1", "@dev 再加个功能")
    assert w.board()[-1]["text"] == "@dev 再加个功能"
    assert "E-1 is accepted" in out and "ens add --task" in out and "ens task" in out


def test_no_hint_for_open_tasks_members_or_posts_that_do_not_mention_the_owner(w):
    term = _deliver(w)
    assert "is accepted" not in w.ok("post", "--task", "E-1", "@dev 说明一下")
    w.ok("accept", "E-1")
    assert "is accepted" not in w.ok("post", "--task", "E-1", "@conductor 补充", term=term)
    assert "is accepted" not in w.ok("post", "--task", "E-1", "没有点名")
