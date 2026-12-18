"""任务切得太细的代价：ens assign、节奏数字、ens add 的提示、空读提醒、长跑提醒和交接说明。"""
import json
import time

from ensemble import pace, store


def deliver(w, name, task, term):
    w.ok("read", term=term)
    w.ok("post", "--task", task, "@conductor [done] 做完了", term=term)
    w.ok("accept", task)


def test_assign_gives_a_new_task_to_a_present_member_and_keeps_its_terminal(w):
    w.start()
    term = w.add("dev")
    deliver(w, "dev", "E-1", term)
    runs = len(w.calls("run"))
    out = w.ok("assign", "dev", "接着做 y\n细节在这里")
    assert "E-2" in out and "dev" in out
    t = w.tasks()["E-2"]
    assert t["owner"] == "dev" and t["state"] == "claimed" and t["title"] == "接着做 y"
    post = w.board()[-1]
    assert post["kind"] == "brief" and post["task"] == "E-2" and post["mentions"] == ["dev"]
    assert post["text"].startswith("@dev 接着做 y") and t["brief_seq"] == post["seq"]
    m = w.members()["dev"]
    assert m["task"] == "E-2" and m["terminal"] == term
    assert len(w.calls("run")) == runs  # 没有起新终端
    # 成员照常交付新任务
    deliver(w, "dev", "E-2", term)
    assert w.tasks()["E-2"]["state"] == "accepted"


def test_assign_an_open_task_and_refusals(w):
    w.start()
    term = w.add("dev")
    code, _, err = w.ens("assign", "dev", "再来一个")
    assert code and "E-1" in err and w.tasks().get("E-2") is None  # 还在干 E-1
    code, _, err = w.ens("assign", "nobody", "x")
    assert code and "nobody" in err
    code, _, err = w.ens("assign", "dev", "x", term=term)
    assert code and "只有指挥" in err
    w.ok("post", "--task", "E-1", "@conductor [done] 好了", term=term)
    w.ok("task", "已有的任务")
    w.ok("assign", "dev", "--task", "E-2", "说明")
    assert w.tasks()["E-2"]["owner"] == "dev" and w.members()["dev"]["task"] == "E-2"


def test_status_shows_pace_and_run_length(w):
    w.start()
    term = w.add("dev", role="build")
    deliver(w, "dev", "E-1", term)
    out = w.ok("status")
    assert "节奏：已验收 1 个任务，先后来过 1 位成员；最近 1 个验收的任务从说明到验收中位 0 分钟" in out
    assert "其中 1 个由只做过这一个任务的成员完成；成员角色：build 1" in out
    assert "运行：合奏开了 0h 0m；现任指挥已指挥 0h 0m，其间验收 1 个任务" in out


def test_numbers_use_the_last_twenty_accepted_tasks(w):
    w.start()
    e = store.Ensemble(w.dir)
    term = w.add("dev")
    deliver(w, "dev", "E-1", term)
    for i in range(2, 5):
        w.ok("assign", "dev", f"第 {i} 步")
        deliver(w, "dev", f"E-{i}", term)
    # 把每个任务的说明挪到验收前 i 分钟
    posts = e.posts()
    path = e.board_path
    briefs = {t["brief_seq"]: int(t["id"][2:]) for t in e.tasks()["tasks"]}
    accepts = {p["task"]: p for p in posts if p.get("kind") == "accept"}
    rows = []
    for p in posts:
        if p["seq"] in briefs:
            n = briefs[p["seq"]]
            at = pace._stamp(accepts[f"E-{n}"]["time"])
            p["time"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(at - n * 60))
        rows.append(json.dumps(p, ensure_ascii=False))
    path.write_text("\n".join(rows) + "\n")
    n = pace.numbers(e)
    assert n["accepted"] == 4 and n["recent"] == 4 and n["members"] == 1
    assert round(n["median_minutes"]) == 2 or round(n["median_minutes"]) == 3  # (2+3)/2
    assert round(n["p75_minutes"]) == 3
    assert n["single_task"] == 0  # dev 做了四个任务


def test_add_hints_when_recent_tasks_are_small_and_done_by_one_task_members(w, monkeypatch):
    w.start()
    for i, name in enumerate(("a", "b"), start=1):
        term = w.add(name)
        deliver(w, name, f"E-{i}", term)
    out = w.ok("add", "c", "--agent", "claude", "实现 z")
    assert "Each new member pays" not in out  # 默认要 15 个
    monkeypatch.setenv("ENSEMBLE_SINGLE_TASK_MEMBERS", "2")
    out = w.ok("add", "d", "--agent", "claude", "实现 w")
    assert "Last 2 accepted tasks: median 0 minutes from brief to acceptance, 2 done by a member on its first and only task." in out
    assert "ens assign <name>" in out and "Each new member pays for starting up and rereading the code" in out
    assert w.members()["d"]["terminal"]  # 提示不挡 ens add
    assert not any(p.get("kind") == "watch" for p in w.board())  # 场记不为这个发帖
    monkeypatch.setenv("ENSEMBLE_SMALL_TASK_MINUTES", "0")
    assert "Each new member" not in w.ok("add", "e", "--agent", "claude", "实现 v")


def test_third_empty_read_within_five_minutes_tells_the_member_not_to_poll(w):
    w.start()
    term = w.add("dev")
    outs = [w.ok("read", term=term) for _ in range(3)]
    assert all("没有未读的帖子" in o for o in outs)
    assert "Do not poll" not in outs[0] + outs[1]
    assert "Nothing new (3 empty reads within 5 minutes). Do not poll." in outs[2]
    assert "remove it from the helper" in outs[2] and "end your turn, or run `ens wait`" in outs[2]
    # ens status 把正在轮询的成员标出来，指挥不用等场记发帖
    assert "dev 在 5 分钟内空读 ens read 3 次" in w.ok("status")
    assert len(w.members()["dev"]["empty_reads"]) == 3
    w.ok("post", "--task", "E-1", "@dev 补一句")
    assert "补一句" in w.ok("read", term=term)
    assert "empty_reads" not in w.members()["dev"]
    assert "Do not poll" not in w.ok("read", term=term)
    assert "空读 ens read" not in w.ok("status")  # 读到新东西后计数清零，标记消失
    # 用量记录里记下空读，ens survey 报每位成员的读帖次数
    rows = [json.loads(line) for line in (w.dir / "usage.jsonl").read_text().splitlines()]
    reads = [r for r in rows if r["command"] == "read" and r["caller"] == "dev"]
    assert [bool(r.get("empty_read")) for r in reads] == [True, True, True, False, True]
    out = w.ok("survey", "-e", w.dir.name)
    assert "节奏和读帖" in out and "dev: 5 次 ens read，其中 4 次没有新东西（80%）" in out


def test_empty_reads_outside_the_window_do_not_count(w):
    w.start()
    term = w.add("dev")
    e = store.Ensemble(w.dir)
    now = time.time()
    assert pace.note_read(e, "dev", True, now - 400) == 1
    assert pace.note_read(e, "dev", True, now - 10) == 1
    assert pace.note_read(e, "dev", True, now) == 2


def test_survey_json_has_pace(w):
    w.start()
    term = w.add("dev", role="hard")
    deliver(w, "dev", "E-1", term)
    report = json.loads(w.ok("survey", "-e", w.dir.name, "--json"))
    row = report["pace"][0]
    assert row["accepted"] == 1 and row["roles"] == {"hard": 1} and row["single_task"] == 1


def test_long_run_reminder_once_per_twelve_hours_and_reset_by_takeover(w, monkeypatch):
    w.start()
    e = store.Ensemble(w.dir)
    now = time.time()
    assert not pace.check_long_run(e, now + 11 * 3600)
    assert pace.check_long_run(e, now + 13 * 3600)
    post = e.posts()[-1]
    assert post["kind"] == "long_run" and post["mentions"] == ["conductor"] and post["agent"] == "场记"
    text = post["text"]
    assert "for 13h 0m" in text and "ens handoff-note <path>" in text and "Shift change" in text
    assert "ens refresh" in text and "ens new" not in text and "compacted" not in text
    assert "the user's goal, each correction the user made, open decisions" in post["text"]
    # 12 小时内不再发
    assert not pace.check_long_run(e, now + 24 * 3600)
    assert pace.check_long_run(e, now + 25.5 * 3600)
    # 任务数也能触发
    monkeypatch.setenv("ENSEMBLE_LONG_RUN_TASKS", "0")
    term = w.add("dev")
    deliver(w, "dev", "E-1", term)
    # 换了指挥：从接手那一刻重新算
    w.hc_edit(lambda s: s["terminals"].update({"t2": {"address": "t2", "state": "live", "labels": {}}}))
    w.hc_edit(lambda s: s["terminals"]["t1"].update(state="finished"))
    w.ok("new", "接手", term="t2")
    monkeypatch.setenv("ENSEMBLE_LONG_RUN_TASKS", "300")
    assert not pace.check_long_run(e, time.time() + 60)
    assert pace.conductor_span(e, e.posts())[1] == 0


def test_handoff_note_is_shown_to_the_conductor_who_takes_over(w):
    w.start()
    note = w.workdir / "handoff.md"
    code, _, err = w.ens("handoff-note", str(note))
    assert code and "handoff.md" in err
    note.write_text("goal\n")
    out = w.ok("handoff-note", str(note))
    assert str(note.resolve()) in out
    assert w.board()[-1]["text"] == f"[handoff-note] 指挥的交接说明：{note.resolve()}"
    w.hc_edit(lambda s: s["terminals"].update({"t2": {"address": "t2", "state": "live", "labels": {}}}))
    w.hc_edit(lambda s: s["terminals"]["t1"].update(state="finished"))
    out = w.ok("new", "接手", term="t2")
    assert out.splitlines()[1].startswith(f"前任指挥的交接说明（") and str(note.resolve()) in out.splitlines()[1]
