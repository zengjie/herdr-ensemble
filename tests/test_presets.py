"""内建支持的五种程序：命令行怎么拼、信任对话框怎么认和答、换模型时怎么接着旧对话。

假 hc 里的状态照 2026-12-13 在真实终端里实测到的原样写。
"""
import re
import subprocess
import uuid

import pytest

from ensemble import agents
from ensemble.store import EnsembleError

AGY = {"app": "antigravity", "kind": "permission", "msg": "Trust this folder?", "state": "blocked"}
PI = {"app": "pi", "kind": "permission", "msg": "Trust project folder?", "state": "blocked"}
GROK = {"app": "grok", "kind": "permission", "msg": "Trust this folder?", "state": "blocked"}
STARTUP = {"state": "live", "turn": 0, "records": {}}


def line(agent, **kw):
    kw = {"model": None, "effort": None, "state_dir": "/state", **kw}
    return agents.command_line(agent, **kw)


def test_five_builtin_agents():
    assert list(agents.PRESETS) == ["claude", "codex", "agy", "pi", "grok"]


@pytest.mark.parametrize("agent,cmd", [
    ("agy", "agy --model gemini-4-neon --effort high -i \"$1\""),
    ("pi", "pi --model fake-1 --thinking high --session-id S \"$1\""),
    ("grok", "grok --allow 'Bash(ens *)' --model grok-4.6 --effort high --session-id S \"$1\""),
])
def test_launch_command_puts_message_last(agent, cmd):
    model = re.search(r"--model (\S+)", cmd).group(1)
    sid = "S" if "session-id" in cmd else None
    assert line(agent, model=model, effort="high", session_id=sid) == cmd


def test_agy_prompt_flag_stays_next_to_the_message():
    # -i 的值就是首条消息，--model、--effort 夹在中间会让 agy 把 --model 当成消息
    assert line("agy", model="gemini-4-neon", effort="low").endswith(' -i "$1"')
    assert line("agy") == 'agy -i "$1"'


@pytest.mark.parametrize("agent,sid,tail", [
    ("agy", "c-1", "--conversation c-1"),
    ("pi", "p-1", "--session-id p-1"),
    ("grok", "g-1", "--resume g-1"),
])
def test_resume_keeps_the_conversation_and_has_no_message(agent, sid, tail):
    out = line(agent, model="m", effort="low", session_id=sid, resume=True)
    assert out.endswith(tail) and "$1" not in out and " -i" not in out
    assert "--model m" in out


def test_agy_model_with_level_suffix_and_effort_is_refused():
    # agy 实测：--model gemini-4-neon-low --effort high 会警告 conflicts，改用默认的 Medium 模型
    with pytest.raises(EnsembleError, match="gemini-4-neon-low"):
        line("agy", model="gemini-4-neon-low", effort="high")
    assert "--model gemini-4-neon-high" in line("agy", model="gemini-4-neon-high")
    assert "--effort high" in line("agy", effort="high")


@pytest.fixture
def bare(monkeypatch):
    """一个什么都没实测通过的预设：用到哪一项，就该报哪一项不支持。"""
    monkeypatch.setitem(agents.PRESETS, "bare", {"command": "echo", "trust": {"status": {}, "yes": []}})
    return "bare"


def test_missing_capabilities_give_clear_errors(bare):
    with pytest.raises(EnsembleError, match="bare 不支持用 --effort 选思考强度"):
        line(bare, effort="low")
    with pytest.raises(EnsembleError, match="bare 不支持用 --model"):
        line(bare, model="m")
    with pytest.raises(EnsembleError, match="bare 没有实测过接着旧对话"):
        line(bare, session_id="x", resume=True)
    assert line(bare) == 'echo "$1"'


def test_missing_capability_errors_reach_the_user(w, bare):
    w.start()
    code, _, err = w.ens("add", "x", "--agent", bare, "--effort", "low", "b")
    assert code and "bare 不支持用 --effort 选思考强度" in err and not w.calls("run")


# 启动时的信任对话框 ----------------------------------------------------------

@pytest.mark.parametrize("agent,status", [("agy", AGY), ("pi", PI), ("grok", GROK)])
def test_trust_dialog_is_recognized_only_for_its_own_agent(agent, status):
    assert agents.trust_prompt(dict(STARTUP, status=status)) == agent
    assert agents.trust_prompt(dict(STARTUP, status=status, turn=1)) is None
    assert agents.trust_prompt(dict(STARTUP, status=dict(status, state="working"))) is None
    assert agents.trust_prompt(dict(STARTUP, status=dict(status, msg="Run the requested check script"))) is None
    assert agents.trust_prompt(dict(STARTUP, status=status, records={"startup/update": {"state": "blocked"}})) is None


def test_trust_prompts_do_not_mix_up_agents():
    # agy 和 grok 的对话框标题一模一样，只有 app 不同
    assert AGY["msg"] == GROK["msg"]
    assert agents.trust_prompt(dict(STARTUP, status=dict(AGY, app="grok"))) == "grok"
    assert agents.trust_prompt(dict(STARTUP, status=dict(GROK, app="somebody-else"))) is None


@pytest.mark.parametrize("agent,status,keys", [("agy", AGY, ["enter"]), ("pi", PI, ["enter"]), ("grok", GROK, ["y"])])
def test_user_confirms_trust_with_the_verified_keys(w, agent, status, keys):
    w.ok("new", "--ask-trust", "Test")
    w.hc_edit(lambda s: s.update(initial_status=status))
    out = w.ok("add", "dev", "--agent", agent, "test", env={"ENSEMBLE_TRUST_WAIT": "1"})
    assert f"ens trust dev --user -e {w.dir.name}" in out.splitlines()[-1]
    assert not w.calls("keys")
    t = w.members()["dev"]["terminal"]
    w.ok("trust", "dev", "--user", "-e", w.dir.name, term=None)
    assert w.calls("keys")[0]["argv"] == ["keys", "--json", t, *keys]
    assert w.tasks()["E-1"]["state"] == "claimed"


@pytest.mark.parametrize("agent,status,keys", [("agy", AGY, ["down", "enter"]), ("grok", GROK, ["n"])])
def test_declining_trust_ends_the_program_and_reopens_the_task(w, agent, status, keys):
    w.ok("new", "--ask-trust", "Test")
    w.hc_edit(lambda s: s.update(initial_status=status, decline_keys=keys))
    w.ok("add", "dev", "--agent", agent, "test", env={"ENSEMBLE_TRUST_WAIT": "1"})
    w.ok("trust", "dev", "--no", "--user", "-e", w.dir.name, term=None)
    assert [c["argv"][3] for c in w.calls("keys")] == keys
    assert "dev" not in w.members() and w.tasks()["E-1"]["state"] == "open"


def test_pi_cannot_decline_because_it_keeps_running(w):
    # 实测：pi 选「不信任」后不退出，照样干活；ens 不替用户按这一项
    w.ok("new", "--ask-trust", "Test")
    w.hc_edit(lambda s: s.update(initial_status=PI))
    w.ok("add", "dev", "--agent", "pi", "test", env={"ENSEMBLE_TRUST_WAIT": "1"})
    code, _, err = w.ens("trust", "dev", "--user", "--no")
    assert code and "hc attach" in err and not w.calls("keys")


def test_default_workspace_trust_is_answered_for_each_agent(w):
    w.start()
    for name, agent, status in (("a", "agy", AGY), ("p", "pi", PI), ("g", "grok", GROK)):
        w.hc_edit(lambda s: s.update(initial_status=status))
        w.ok("add", name, "--agent", agent, "test", env={"ENSEMBLE_TRUST_WAIT": "1"})
        assert "startup_prompt" not in w.members()[name]
    assert [c["argv"][3:] for c in w.calls("keys")] == [["enter"], ["enter"], ["y"]]


# 新会话的编号和换模型 ---------------------------------------------------------

def test_pi_and_grok_get_a_session_id_up_front_but_agy_does_not(w):
    w.start()
    for name, agent in (("p", "pi"), ("g", "grok"), ("a", "agy")):
        w.add(name, agent=agent)
    m = w.members()
    assert str(uuid.UUID(m["p"]["session_id"])) == m["p"]["session_id"]
    assert str(uuid.UUID(m["g"]["session_id"])) == m["g"]["session_id"]
    assert "session_id" not in m["a"]
    programs = [c["argv"][c["argv"].index("--") + 3] for c in w.calls("run")]
    assert f"--session-id {m['p']['session_id']}" in programs[0]
    assert f"--session-id {m['g']['session_id']}" in programs[1]
    assert "--session-id" not in programs[2] and programs[2].endswith('-i "$1"')


@pytest.mark.parametrize("agent,flag", [("pi", "--session-id"), ("grok", "--resume")])
def test_model_switch_resumes_the_recorded_session(w, agent, flag):
    w.start()
    parent = w.add("lead")
    w.ok("add", "x", "--agent", agent, "--model", "m1", "写测试", term=parent)
    old = w.members()["x"]
    w.set_status(old["terminal"], "done", 1)
    w.ok("model", "x", "--model", "m2", "--effort", "low")
    resumed = w.calls("run")[-1]["argv"]
    script = resumed[resumed.index("--") + 3]
    assert f"--model m2" in script and f"{flag} {old['session_id']}" in script and "$1" not in script
    assert w.members()["x"]["session_id"] == old["session_id"]


def test_agy_model_switch_finds_the_conversation_from_open_files(w, monkeypatch):
    w.start()
    parent = w.add("lead")
    w.ok("add", "x", "--agent", "agy", "写测试", term=parent)
    old = w.members()["x"]
    w.set_status(old["terminal"], "done", 1)
    cid = "90f7c099-b870-4ff5-abea-0107d1940dd8"
    seen = {}

    real_run = subprocess.run

    def fake_lsof(argv, **kw):
        if argv[0] != "lsof":
            return real_run(argv, **kw)
        seen["argv"] = argv
        out = f"p1\nn/Users/u/.gemini/antigravity-cli/conversations/{cid}.db\nn/Users/u/.gemini/antigravity-cli/conversations/{cid}.db-wal\n"
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(subprocess, "run", fake_lsof)
    w.hc_edit(lambda s: s["terminals"][old["terminal"]].update(foreground={"pid": 4242}))
    w.ok("model", "x", "--model", "gemini-4-neon", "--effort", "high")
    assert seen["argv"][:3] == ["lsof", "-p", "4242"]
    script = w.calls("run")[-1]["argv"][-2]
    assert f"--conversation {cid}" in script and "--model gemini-4-neon --effort high" in script
    assert w.members()["x"]["session_id"] == cid


def test_agy_conversation_falls_back_to_the_open_log_when_the_db_is_closed(w, monkeypatch, tmp_path):
    # 实测：agy 空闲时不打开 .db，但一直打开着自己的日志，日志里每条用户消息都写着会话编号
    cid = "c6f755ef-7551-4474-94ab-f6e84849b011"
    log = tmp_path / "antigravity-cli" / "log" / "cli-20261213_174837.log"
    log.parent.mkdir(parents=True)
    log.write_text(f"I1213 17:48:38 conversation_manager.go:1514] Forwarding user message to conversation {cid} (items=1)\n"
                   f"I1213 17:48:38 server.go:2094] Sending user message to conversation {cid} (items=1, media=0)\n"
                   f"I1213 17:49:02 server.go:2094] Sending user message to conversation {cid} (items=1, media=0)\n")
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, f"p1\nn{log}\nn/x/crashes/crash_1.log\n", "")
                        if argv[0] == "lsof" else real_run(argv, **kw))
    assert agents._agy_conversation(4242) == cid
    # /clear 之后（2026-12-17 实测）日志写新编号，最后出现的就是现在这段对话
    later = "a9c18f42-676a-427b-8b5d-03c9179a64a5"
    log.write_text(log.read_text() + f"I1213 18:02:11.5 conversation_manager.go:1950] Streaming conversation {later}\n")
    assert agents._agy_conversation(4242) == later


@pytest.mark.parametrize("out", ["", "n/x/conversations/90f7c099-b870-4ff5-abea-0107d1940dd8.db\n"
                                     "n/x/conversations/a9c18f42-676a-427b-8b5d-03c9179a64a5.db\n"])
def test_agy_switch_stops_when_the_conversation_is_not_unique(w, monkeypatch, out):
    w.start()
    parent = w.add("lead")
    w.ok("add", "x", "--agent", "agy", "写测试", term=parent)
    old = w.members()["x"]
    w.set_status(old["terminal"], "done", 1)
    real_run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, out, "")
                        if argv[0] == "lsof" else real_run(argv, **kw))
    w.hc_edit(lambda s: s["terminals"][old["terminal"]].update(foreground={"pid": 4242}))
    code, _, err = w.ens("model", "x", "--effort", "low")
    assert code and "唯一" in err and not w.calls("kill")


def test_effort_conflict_for_agy_is_reported_by_ens_add(w):
    w.start()
    code, _, err = w.ens("add", "x", "--agent", "agy", "--model", "gemini-4-neon-low", "--effort", "high", "b")
    assert code and "gemini-4-neon-low" in err and not w.calls("run")


def test_every_preset_records_where_the_conversation_length_lives():
    for name in ("agy", "pi", "grok"):
        ctx = agents.PRESETS[name]["context"]
        assert ctx["file"] and ctx["used"] and ctx["limit"] and ctx["format"] in ("sqlite", "jsonl", "json")
