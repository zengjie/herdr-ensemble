"""ens add / dismiss / status / end：成员入场和离场。"""
import json
import uuid

import pytest
from ensemble.messages import using_language


def run_call(w, i=-1):
    argv = w.calls("run")[i]["argv"]
    split = argv.index("--")
    return argv[:split], argv[split + 1:]


def test_add_starts_a_background_child_that_outlives_its_parent(w):
    w.start("修侧栏")
    term = w.add("parser", brief="只动 src/parser.py")
    opts, program = run_call(w)
    assert "--bg" in opts and "--no-notify" in opts
    assert "--no-parent" not in opts and "--outlive-parent" in opts
    assert opts[opts.index("--parent") + 1] == "t1"
    labels = [opts[i + 1] for i, a in enumerate(opts) if a == "--label"]
    assert f"ensemble={w.dir.name}" in labels and "ensemble.name=parser" in labels
    assert not any(l.startswith("herdr.") for l in labels)
    assert opts[opts.index("--cwd") + 1] == str(w.workdir.resolve())
    assert w.hc()["terminals"][term]["labels"]["ensemble.name"] == "parser"
    m = w.members()["parser"]
    assert m["agent"] == "claude" and m["workspace"] == str(w.workdir.resolve()) and not m["dismissed"]


def test_add_uses_the_inviting_members_terminal_as_parent(w):
    w.start()
    parser = w.add("parser")
    w.ok("add", "helper", "--agent", "claude", "补测试", term=parser)
    opts, _ = run_call(w)
    assert opts[opts.index("--parent") + 1] == parser
    assert not w.calls("run")[-1]["has_terminal_env"]


def test_add_first_message_is_member_rules_plus_brief(w):
    w.start("修侧栏")
    w.add("parser", brief="只动 src/parser.py，跑 pytest tests/test_parser.py")
    _, program = run_call(w)
    msg = program[-1]
    assert "修侧栏" in msg and "parser" in msg and "E-1" in msg and "#1" in msg
    assert "ens post" in msg and "ens read" in msg and "[done]" in msg and "@conductor" in msg
    assert msg.rstrip().endswith("只动 src/parser.py，跑 pytest tests/test_parser.py")
    # 成员跑的 shell 能直接找到 ens：包装里把本场合奏的 bin 目录放进 PATH
    shim = w.dir / "bin" / "ens"
    assert shim.exists() and str(w.dir / "bin") in " ".join(program)
    assert f"ENSEMBLE_ID={w.dir.name}" in " ".join(program)


def test_add_claude_and_codex_launch_commands(w):
    w.start()
    w.add("a", agent="claude", model="opus")
    _, program = run_call(w)
    assert program[:2] == ["/bin/sh", "-c"]
    sid = w.members()["a"]["session_id"]
    assert str(uuid.UUID(sid)) == sid
    assert f'exec claude --model opus --session-id {sid} "$1"' in program[2]
    w.add("b", agent="codex")
    _, program = run_call(w)
    # codex 必须带 --no-daemon；默认沙箱写不了状态目录，所以还要 --add-dir；未信任目录默认只读，所以明写 workspace-write
    assert f'exec codex --no-daemon --sandbox workspace-write --add-dir {w.dir} "$1"' in program[2]


def test_add_rejects_what_this_step_does_not_support(w):
    w.start()
    for args, word in [
        (["add", "x", "--agent", "no-such-agent-program", "b"], "no-such-agent-program"),
        (["add", "x", "--agent", "claude", "--workspace", "unknown", "b"], "inherit"),
        (["add", "conductor", "--agent", "claude", "b"], "conductor"),
        (["add", "all", "--agent", "claude", "b"], "all"),
        (["add", "Bad Name", "--agent", "claude", "b"], "名字"),
    ]:
        code, _, err = w.ens(*args)
        assert code != 0 and word in err, (args, err)
    assert w.calls("run") == [] and w.board() == []


def test_add_puts_brief_on_board_and_claims_a_new_task(w):
    w.start()
    w.add("parser", brief="写解析器\n只动 src/parser.py")
    b = w.board()
    assert len(b) == 1
    assert b[0]["kind"] == "brief" and b[0]["agent"] == "conductor" and b[0]["task"] == "E-1"
    assert b[0]["mentions"] == ["parser"] and "只动 src/parser.py" in b[0]["text"]
    t = w.tasks()["E-1"]
    assert t["title"] == "写解析器" and t["owner"] == "parser" and t["state"] == "claimed" and t["brief_seq"] == 1
    m = w.members()["parser"]
    # 任务说明已经随首条消息送到，不需要再通知，也不算未读
    assert m["last_read_seq"] == 1 and m["last_nudged_seq"] == 1 and m["task"] == "E-1"


def test_add_with_task_claims_the_existing_open_task(w):
    w.start()
    w.ok("task", "文档")
    w.add("docs", task="E-1")
    assert w.tasks()["E-1"]["owner"] == "docs" and w.tasks()["E-1"]["state"] == "claimed"
    assert len(w.tasks()) == 1
    code, _, err = w.ens("add", "docs2", "--agent", "claude", "--task", "E-1", "b")
    assert code != 0 and "docs" in err
    code, _, err = w.ens("add", "docs3", "--agent", "claude", "--task", "E-5", "b")
    assert code != 0 and "E-5" in err


def test_add_exact_name_refuses_duplicate_and_reused_names(w):
    w.start()
    w.add("parser")
    code, _, err = w.ens("add", "parser", "--agent", "claude", "--exact-name", "b")
    assert code != 0 and "parser" in err
    w.ok("dismiss", "parser")
    code, _, err = w.ens("add", "parser", "--agent", "claude", "--exact-name", "b")
    assert code != 0 and "用过" in err
    assert len(w.calls("run")) == 1


def test_add_refuses_a_sixth_member(w):
    w.start()
    for i in range(5):
        w.add(f"m{i}")
    code, _, err = w.ens("add", "m5", "--agent", "claude", "b")
    assert code != 0 and "5" in err
    w.ok("dismiss", "m0")
    w.add("m5")


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_member_limit_names_members_with_accepted_or_done_tasks(w, lang):
    with using_language(lang):
        w.ok("new", "Test", "--lang", lang)
        for i in range(5):
            w.add(f"m{i}")
        code, _, err = w.ens("post", "@conductor [done] complete", "--task", "E-3",
                             term=w.members()["m2"]["terminal"])
        assert code == 0, err
        code, _, err = w.ens("add", "m5", "--agent", "claude", "new task")
        expected_marker = "可以离场" if lang == "zh" else "ready to leave"
        assert expected_marker in err
    assert code != 0
    assert "m2 (E-3)" in err and "ens dismiss <name>" in err


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_member_limit_without_finished_members_suggests_wait_or_limits(w, lang):
    with using_language(lang):
        w.ok("new", "Test", "--lang", lang)
        for i in range(5):
            w.add(f"m{i}")
        code, _, err = w.ens("add", "m5", "--agent", "claude", "new task")
        expected_marker = "仍在工作" if lang == "zh" else "still working"
        assert expected_marker in err
    assert code != 0
    assert "ens limits" in err


def test_add_failure_leaves_no_member_and_reopens_the_task(w):
    w.start()
    w.ok("task", "文档")
    w.hc_edit(lambda st: st.update(fail_run=True))
    code, _, err = w.ens("add", "docs", "--agent", "claude", "--task", "E-1", "b")
    assert code != 0 and "fake spawn failure" in err
    assert "docs" not in w.members()
    assert w.tasks()["E-1"]["state"] == "open" and w.tasks()["E-1"]["owner"] is None
    code, _, err = w.ens("post", "@docs 在吗")
    assert code != 0


def test_add_warns_when_member_waits_on_a_startup_dialog(w):
    w.ok("new", "--ask-trust", "Test")
    w.hc_edit(lambda st: st.update(
        initial_records={"startup/trust": {"app": "codex", "kind": "permission", "state": "blocked"}}))
    out = w.ok("add", "rev", "--agent", "codex", "审阅", env={"ENSEMBLE_TRUST_WAIT": "1"})
    assert f"ens trust rev --user -e {w.dir.name}" in out.splitlines()[-1]
    assert not w.calls("keys")


def test_add_passes_effort_the_way_each_agent_takes_it(w):
    w.start()
    w.add("a", agent="claude", model="opus", effort="high")
    _, program = run_call(w)
    assert 'exec claude --model opus --effort high --session-id ' in program[2]
    w.add("b", agent="codex", effort="low")
    _, program = run_call(w)
    assert f'exec codex --no-daemon --sandbox workspace-write --add-dir {w.dir} -c model_reasoning_effort=low "$1"' in program[2]
    m = w.members()
    assert m["a"]["model"] == "opus" and m["a"]["effort"] == "high" and m["b"]["effort"] == "low"
    out = w.ok("status")
    assert "opus/high" in out


def test_agent_can_be_any_command_line(w):
    """代码不认识任何一家：--agent 就是一条命令行，首条消息接在最后。claude 和 codex 只是自带的简写。"""
    w.start()
    w.add("x", agent="echo -i --fast")
    _, program = run_call(w)
    assert 'exec echo -i --fast "$1"' in program[2]
    assert w.members()["x"]["agent"] == "echo -i --fast"
    w.add("y", agent="echo --dir {state_dir}")
    _, program = run_call(w)
    assert f'exec echo --dir {w.dir} "$1"' in program[2]


def test_agent_errors_are_explained(w):
    w.start()
    code, _, err = w.ens("add", "x", "--agent", "no-such-agent-program", "b")
    assert code != 0 and "no-such-agent-program" in err and "claude" in err
    # 别的程序的模型和思考强度怎么传，ens 不猜
    code, _, err = w.ens("add", "x", "--agent", "echo", "--effort", "high", "b")
    assert code != 0 and "--effort" in err
    assert w.calls("run") == [] and w.board() == []


def test_conductor_prompt_prefers_roles_and_explains_overrides(w):
    from importlib import resources
    text = (resources.files("ensemble") / "prompts" / "conductor.md").read_text()
    assert "Normally specify just `--role`" in text
    assert "the team settings (`ens settings`)" in text
    assert "`--model` or `--effort` only when the user asks or a member runs out of quota" in text
    assert "`build` to the author and `review` to the reviewer" in text
    assert "Sol and Astra respectively" in text


def test_conductor_prompt_covers_review_scaling_roster_board_and_closing(w):
    from importlib import resources
    text = (resources.files("ensemble") / "prompts" / "conductor.md").read_text()
    for needle in ("**One member.**", "**Two members.**", "**Three or more members.**", "ens board -e", "ens dismiss",
                   "--task E-n", "without any mentions", "one per three to four"):
        assert needle in text, needle
    assert "ens model" in text
    assert "## Choose a program, model, and effort" in text
    assert "strongest model at medium effort" in text


def test_dismiss_ends_only_that_members_terminal(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    out = w.ok("dismiss", "parser")
    assert "parser" in out
    assert [c["argv"][-1] for c in w.calls("kill")] == [parser]
    assert [c["argv"][-1] for c in w.calls("rm")] == [parser]
    assert parser not in w.hc()["terminals"] and docs in w.hc()["terminals"] and "t1" in w.hc()["terminals"]
    assert w.members()["parser"]["dismissed"] and not w.members()["docs"]["dismissed"]


def test_dismiss_reopens_unfinished_task_but_keeps_reported_ones(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    w.ok("post", "@conductor [done] 好了", term=docs)
    w.ok("dismiss", "parser")
    w.ok("dismiss", "docs")
    t = w.tasks()
    assert t["E-1"]["state"] == "open" and t["E-1"]["owner"] is None
    assert t["E-2"]["state"] == "reported" and t["E-2"]["owner"] == "docs"
    assert parser


def test_dismiss_rules(w):
    w.start()
    parser = w.add("parser")
    code, _, err = w.ens("dismiss", "conductor")
    assert code != 0
    code, _, err = w.ens("dismiss", "nobody")
    assert code != 0 and "nobody" in err
    code, _, err = w.ens("dismiss", "parser", term=parser)
    assert code != 0 and "指挥" in err
    assert w.calls("kill") == []
    # 终端已经不在了也能离场
    w.hc_edit(lambda st: st["terminals"].pop(parser))
    w.ok("dismiss", "parser")
    assert w.members()["parser"]["dismissed"]


def test_status_shows_each_member_state_and_cursors(w):
    w.start()
    parser = w.add("parser", agent="codex")
    w.set_status(parser, "working", turn=1)
    w.ok("post", "@conductor 有个问题", term=parser)
    out = w.ok("status")
    lines = {l.split()[0]: l for l in out.splitlines() if l.strip()}
    assert "working" in lines["parser"] and "codex" in lines["parser"] and parser in lines["parser"]
    assert "E-1" in lines["parser"] and "#2" in lines["parser"]  # 最后发帖是 #2
    assert "conductor" in lines and "t1" in lines["conductor"]
    w.ok("dismiss", "parser")
    assert "parser" not in w.ok("status")
    assert "离场" in w.ok("status", "--all")


def test_end_refuses_while_members_are_present_and_dismiss_all_ends(w):
    w.start()
    parser = w.add("parser")
    code, _, err = w.ens("end")
    assert code != 0 and "parser" in err  # 还有成员在场：拒绝结束，并列出名字
    assert not json.loads((w.dir / "ensemble.json").read_text())["ended"] and w.calls("kill") == []
    w.ok("end", "--dismiss-all")
    assert json.loads((w.dir / "ensemble.json").read_text())["ended"]
    assert w.members()["parser"]["dismissed"] and parser not in w.hc()["terminals"]
    code, _, err = w.ens("post", "x")
    assert code != 0


def test_assigning_task_ignores_conductors_own_name_in_instructions(w):
    w.start()
    parser = w.add("parser")
    w.ok("task", "后续任务")
    w.ok("post", "@all 看看", "--task", "E-2")
    assert w.tasks()["E-2"]["state"] == "open"
    w.ok("post", "@parser 接着做，做完发 @conductor [done]", "--task", "E-2")
    assert w.board()[-1]["mentions"] == ["parser"]
    assert w.tasks()["E-2"]["owner"] == "parser"
    w.ok("read", term=parser)
    w.ok("post", "@conductor [done] 完成", "--task", "E-2", term=parser)
    assert w.tasks()["E-2"]["state"] == "reported"


def test_conductor_label_follows_latest_ensemble(w):
    w.hc_edit(lambda s: s["terminals"]["t1"]["labels"].update(other="keep"))
    w.start()
    first = w.dir.name
    assert w.hc()["terminals"]["t1"]["labels"] == {"other": "keep", "ensemble.conductor": first}
    w.ok("new", "--separate", "第二场")
    second = next(p.name for p in w.root.iterdir() if p.name != first and (p / "ensemble.json").exists())
    w.ok("end", "-e", first)
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == second
    assert len(w.calls("label")) == 2
    w.ok("end", "-e", second)
    assert w.hc()["terminals"]["t1"]["labels"] == {"other": "keep"}
    assert w.calls("label")[-1]["argv"][-2:] == ["t1", "ensemble.conductor="]


def test_end_switches_label_back_to_the_open_ensemble(w):
    w.start()
    first = w.dir.name
    w.ok("new", "--separate", "第二场")
    second = w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"]
    assert first != second
    w.ok("end", "-e", second)
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == first
    assert w.calls("label")[-1]["argv"][-2:] == ["t1", f"ensemble.conductor={first}"]


def test_conductor_label_failures_are_warnings(w):
    w.hc_edit(lambda s: s.update(fail_label=True))
    code, out, err = w.ens("new", "测试")
    assert code == 0 and "标签" in err and "fake label failure" in err
    w.hc_edit(lambda s: s["terminals"]["t1"]["labels"].update({"ensemble.conductor": w.dir.name}))
    code, out, err = w.ens("end")
    assert code == 0 and "标签" in err and "fake label failure" in err
    assert json.loads((w.dir / "ensemble.json").read_text())["ended"]


def test_end_when_conductor_terminal_disappeared(w):
    w.start()
    w.hc_edit(lambda s: s["terminals"].pop("t1"))
    code, _, err = w.ens("end")
    assert code == 0 and "标签" in err
