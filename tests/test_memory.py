"""用户说过的话、成果条目、带给成员和交接读取函数。"""
import json

from ensemble import memory, ops, store


def _said(w):
    path = w.dir / "said.json"
    return json.loads(path.read_text())["entries"] if path.exists() else []


def test_old_ensemble_without_files_keeps_working(w):
    w.start()
    (w.dir / "said.json").unlink()
    e = store.Ensemble(w.dir)
    assert memory.in_force(e) == [] and memory.deliverable(e) is None
    assert "还没有记下" in w.ok("said")
    assert "还没有记录" in w.ok("deliverable")
    w.add("dev")
    assert "What the user said" not in w.calls("run")[-1]["argv"][-1]
    state = memory.carry_over(e)
    assert state["said"] == [] and state["deliverable"] is None and state["handoff_note"] is None


def test_new_and_scope_request_append_request_entries(w):
    w.start()
    assert [x["quote"] for x in _said(w)] == ["Fix it"]
    out = w.ok("scope", "--request", "也要改文档", "--done-when", "测试通过", "--left-out", "无")
    assert "ens said" in out.splitlines()[-1]
    w.ok("scope", "--confirm")  # 同一句要求不重复记
    assert [(x["kind"], x["quote"]) for x in _said(w)] == [("request", "Fix it"), ("request", "也要改文档")]
    # 只有最新那句要求算在效
    assert [x["quote"] for x in memory.in_force(store.Ensemble(w.dir))] == ["也要改文档"]
    assert "ens said" not in w.ok("scope")


def test_said_records_lists_and_retires(w):
    w.start()
    dev = w.add("dev")
    w.add("docs")
    out = w.ok("said", "别再改 README 的标题", "--kind", "correction")
    assert "#2" in out and "看板" in out
    post = w.board()[-1]
    assert post["kind"] == "said" and post["agent"] == "场记" and post["mentions"] == []  # 通知合并后再发，见 test_said_batch
    assert "别再改 README 的标题" in post["text"]
    w.ok("said", "我喜欢短句", "--kind", "preference")
    assert w.board()[-1]["mentions"] == []
    # 只有指挥能记；--user 供看板用
    assert w.ens("said", "x", term=dev)[0]
    w.ok("said", "--user", "看板上记的", "--kind", "decision", term=None, env={"ENSEMBLE_ID": w.dir.name})
    assert _said(w)[-1]["by"] == "user"
    listing = w.ok("said")
    assert "在效（4 条）" in listing and "纠正" in listing and "看板上记的" in listing
    assert w.ens("said", "--retire", "2", "")[0]
    w.ok("said", "--retire", "2", "用户改主意了")
    assert sorted(w.board()[-1]["mentions"]) == ["dev", "docs"]
    listing = w.ok("said")
    assert "在效（3 条）" in listing and "不再适用的（1 条）" in listing and "用户改主意了" in listing
    assert w.ens("said", "--retire", "2", "again")[0]
    assert w.ens("said", "--retire", "9", "why")[0]


def test_answers_show_as_decisions_without_copies(w):
    w.start()
    w.ok("ask", "用哪个方案？", "--option", "A", "--option", "B")
    w.ok("answer", "--user", "Q-1", "A", term=None, env={"ENSEMBLE_ID": w.dir.name})
    e = store.Ensemble(w.dir)
    entries = memory.in_force(e)
    assert entries[-1]["q"] == "Q-1" and entries[-1]["answer"] == "A"
    assert not any("q" in x for x in _said(w))
    assert "Q-1 决定" in w.ok("said")


def test_deliverable_replaces_and_keeps_history(w):
    w.start()
    assert w.ens("deliverable", "dist/app", "--open", "open it")[0]
    w.ok("deliverable", "dist/app", "--open", "双击 dist/app", "--state", "能启动，缺图标")
    w.ok("deliverable", "branch feat/x", "--open", "git checkout feat/x", "--state", "已合入主干前的最后一版")
    out = w.ok("deliverable", "--history")
    assert "branch feat/x" in out and "dist/app" in out and "之前的记录（1 条）" in out
    assert w.board()[-1]["kind"] == "deliverable" and w.board()[-1]["mentions"] == []
    dev = w.add("dev")
    assert w.ens("deliverable", "x", "--open", "y", "--state", "z", term=dev)[0]
    assert "branch feat/x" in w.ok("deliverable", term=dev)


def test_first_message_carries_entries_and_deliverable(w, monkeypatch):
    w.start()
    times = iter(f"2026-12-17 01:{i:02d}:00" for i in range(60))
    monkeypatch.setattr(ops, "now", lambda: next(times))
    for i in range(14):
        w.ok("said", f"规矩 {i}")
    w.ok("deliverable", "~/build/app", "--open", "open ~/build/app", "--state", "能跑")
    w.add("dev")
    message = w.calls("run")[-1]["argv"][-1]
    head, _, rest = message.partition("Ensemble done when:")
    assert "What the user said, in force (14" in rest and '"Fix it"' not in rest  # 要求已在目标那一行
    assert '"规矩 13"' in rest and '"规矩 2"' in rest and '"规矩 1"' not in rest and "2 older entries in force" in rest
    assert "Current deliverable: ~/build/app. Open it: open ~/build/app. State: 能跑" in rest
    # 成员入场后再记：指示等 60 秒没有新条目后合成一条通知在场成员（见 test_said_batch.py）
    out = w.ok("said", "不要动 main", "--kind", "instruction")
    assert w.board()[-1]["mentions"] == [] and "dev 会收到一条合并通知" in out


def test_rotation_carries_entries(w):
    from test_rotate import hand_over, start_member

    start_member(w)
    w.ok("said", "测试一律无头运行", "--kind", "instruction")
    hand_over(w)
    w.ok("rotate", "dev")
    assert '"测试一律无头运行"' in w.calls("run")[-1]["argv"][-1]


def test_status_recap_and_accept_hint(w):
    w.start()
    for i in range(4):
        w.ok("said", f"第 {i} 句")
    out = w.ok("status")
    assert "用户原话在效 5 条" in out and "第 3 句" in out and "第 0 句" not in out
    recap = w.ok("recap")
    assert "第 0 句" in recap and "成果：还没有记录" in recap
    dev = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] ok", term=dev)
    out = w.ok("accept", "E-1")
    assert "ens deliverable" in out and "no deliverable recorded" in out
    w.ok("deliverable", "a", "--open", "b", "--state", "c")
    for i in range(2, 12):
        w.ok("task", f"t{i}")
        w.ok("post", "--task", f"E-{i}", f"@dev 做 {i}")
        w.ok("post", "--task", f"E-{i}", "--force", "@conductor [done] ok", term=dev)
        out = w.ok("accept", f"E-{i}")
        assert ("older than the last 10" in out) == (i == 11), i


def test_carry_over_structure_and_text(w):
    w.start()
    e = store.Ensemble(w.dir)
    meta = e.meta()
    meta.update(predecessor="1204-0001-eeee", handoff_note={"path": "/tmp/note.md", "at": "x"})
    e.save_meta(meta)
    w.ok("said", "保持中文界面", "--kind", "preference")
    w.ok("deliverable", "docs/out.html", "--open", "open docs/out.html", "--state", "初稿")
    w.ok("ask", "要不要发版？")
    for i in range(12):
        w.ok("task", f"任务 {i}")
    state = memory.carry_over(e)
    assert set(state) >= {"goal", "latest_request", "done_when", "left_out", "left_out_state", "said", "said_more",
                          "deliverable", "open_questions", "answered_questions", "unaccepted", "predecessor",
                          "handoff_note"}
    assert state["goal"] == "Fix it" and state["predecessor"] == "1204-0001-eeee"
    assert [q["q"] for q in state["open_questions"]] == ["Q-1"] and len(state["unaccepted"]) == 12
    # 文字只有一份：和接续摘要相同
    from ensemble import carryover

    text = memory.carry_over_text(e)
    assert text == carryover.summary(e) and len(text.splitlines()) <= 60
    assert "用户说过、仍然有效的（1 条" in text and "保持中文界面" in text
    assert "成果：docs/out.html｜打开：open docs/out.html｜状态：初稿" in text and "Q-1" in text
    assert "另有 2 条" in text and "/tmp/note.md" in text and "前一场：1204-0001-eeee" in text


def test_conductor_guide_says_to_record_as_the_work_goes():
    from pathlib import Path
    text = (Path(__file__).parents[1] / "src/ensemble/prompts/conductor.md").read_text()
    for needle in ("## Keep the ensemble's memory", "record it at once, quoting the user's words",
                   "ens deliverable", "run `ens said` and check against it instead of relying on memory"):
        assert needle in text, needle


def test_assign_brief_carries_entries(w):
    w.start()
    dev = w.add("dev")
    w.ok("post", "--task", "E-1", "@conductor [done] ok", term=dev)
    w.ok("accept", "E-1")
    w.ok("said", "界面文字中英各一份 @nobody", "--kind", "preference")
    w.ok("deliverable", "~/app", "--open", "open ~/app", "--state", "能跑")
    w.ok("assign", "dev", "再做一件事")
    brief = w.board()[-1]
    assert brief["kind"] == "brief" and brief["text"].startswith("@dev 再做一件事")
    assert brief["mentions"] == ["dev"]
    assert '"界面文字中英各一份 @nobody"' in brief["text"] and "Current deliverable: ~/app" in brief["text"]


def test_carry_over_lists_only_three_recent_answers_in_one_line_each(w):
    from ensemble import carryover

    w.start()
    for i in range(5):
        w.ok("ask", f"要推送第 {i} 批吗？" + "很长的说明" * 40)
        w.ok("answer", "--user", f"Q-{i + 1}", "推", term=None, env={"ENSEMBLE_ID": w.dir.name})
    text = carryover.summary(store.Ensemble(w.dir))
    lines = [x for x in text.splitlines() if x.startswith("- Q-")]
    assert [x.split()[1] for x in lines] == ["Q-3", "Q-4", "Q-5"]
    assert all(len(x) <= 100 for x in lines)
    assert "用户回答过的问题（5" in text and "更早的 2 个" in text
