"""通过 ens model 换模型，假 hc 只记录启动参数。"""
import json
import os
import uuid

from ensemble import delivery, store
from ensemble.hc import Hc


def test_resume_preserves_inviter_workspace_and_conversation(w):
    w.start()
    parent = w.add("lead")
    w.ok("add", "x", "--agent", "claude", "--model", "opus", "--effort", "high", "写测试", term=parent)
    old = w.members()["x"]
    before = w.tasks()
    w.set_status(old["terminal"], "done", 1)
    w.ok("model", "x", "--model", "sonnet")
    m = w.members()["x"]
    assert m["terminal"] != old["terminal"] and old["terminal"] not in w.hc()["terminals"]
    assert w.tasks() == before and m["task"] == old["task"] and m["last_read_seq"] == old["last_read_seq"]
    assert m["model"] == "sonnet" and m["effort"] == "high"
    original, resumed = [c["argv"] for c in w.calls("run")[-2:]]
    assert original[:original.index("--")] == resumed[:resumed.index("--")]
    assert "--resume " + old["session_id"] in resumed[-2]
    assert "--model sonnet --effort high" in resumed[-2]
    assert '"$1"' not in resumed[-2] and resumed[-1] == "ens-member"
    p = w.board()[-1]
    assert not p["mentions"] and all(s in p["text"] for s in ("x", "opus", "sonnet", "high"))
    assert not w.calls("send")


def test_recover_pruned_unread_mentions_at_turn_zero(w):
    w.start()
    old = w.add("x")
    w.set_status(old, "idle", 1)
    w.ok("post", "@x 继续")
    w.ok("read")
    e = store.Ensemble(w.dir)
    d = delivery.Delivery(e, Hc())
    assert d.deliver_once() == 1
    assert d.deliver_once() == 0 and not d._mentions
    members = e.members()
    members["x"]["waiter"] = os.getpid()
    e.save_members(members)
    w.ok("model", "x", "--effort", "medium")
    m = w.members()["x"]
    assert "waiter" not in m and not m["launched"]
    w.set_status(m["terminal"], "idle", 0)
    assert d.deliver_once() == 1 and d.deliver_once() == 0
    assert w.calls("send")[-1]["argv"][-2] == m["terminal"]
    assert "#2" in w.calls("send")[-1]["argv"][-1]


def test_permissions_and_busy(w):
    w.start()
    x = w.add("x", model="opus")
    y = w.add("y", agent="echo -i")
    w.set_status(x, "working", 1)
    for name, caller, reason in [("x", y, "自己"), ("conductor", "t1", "指挥"), ("x", "t1", "--force"),
                                 ("y", "t1", "简写"), ("missing", "t1", "missing")]:
        code, _, err = w.ens("model", name, "--effort", "low", term=caller)
        assert code and reason in err
    assert w.ens("model", "x", "--force")[0]
    assert not w.calls("kill")
    w.ok("model", "x", "--effort", "low", "--force", term=x)
    assert w.members()["x"]["model"] == "opus" and w.board()[-1]["agent"] == "x"
    w.ok("dismiss", "x")
    assert "离场" in w.ens("model", "x", "--effort", "high")[2]


def test_codex_matching_and_ambiguity(w, monkeypatch):
    monkeypatch.setenv("HOME", str(w.tmp))
    sessions = w.tmp / ".codex/sessions/2026/12/13"
    sessions.mkdir(parents=True)
    w.start()
    x = w.add("x", agent="codex")
    y = w.add("y", agent="codex")
    w.set_status(x, "idle", 1)

    def rollout(term, **extra):
        sid = str(uuid.uuid4())
        path = sessions / f"rollout-{sid}.jsonl"
        payload = dict(id=sid, cwd=str(w.workdir.resolve()), **extra)
        message = w.hc()["terminals"][term]["argv"][-1]
        path.write_text(json.dumps(dict(type="session_meta", payload=payload)) + "\n" +
                        json.dumps(dict(type="response_item", payload=dict(role="user", type="message",
                                        content=[dict(type="input_text", text=message)]))) + "\n")
        return sid, path

    rollout(y)
    rollout(x, parent_thread_id="other")
    assert "会话" in w.ens("model", "x", "--model", "new")[2]
    sid, path = rollout(x)
    _, duplicate = rollout(x)
    assert "会话" in w.ens("model", "x", "--model", "new")[2]
    assert not w.calls("kill")
    duplicate.unlink()
    w.ok("model", "x", "--model", "new")
    path.unlink()
    w.set_status(w.members()["x"]["terminal"], "done", 1)
    w.ok("model", "x", "--effort", "low")
    script = w.calls("run")[-1]["argv"][-2]
    assert f"resume {sid}" in script and "--model new" in script and "model_reasoning_effort=low" in script
    assert "--no-daemon" in script and "--sandbox workspace-write" in script
    # codex 0.178.0 恢复会话时带 --add-dir 会报错退出；旧会话记着可写目录，不用再给
    assert "--add-dir" not in script
    first = next(c["argv"] for c in w.calls("run") if c["argv"][c["argv"].index("--name") + 1].endswith("-x"))
    launch = next(a for a in first if "exec codex" in a)
    assert f"--add-dir {w.dir}" in launch and " resume " not in launch


def test_model_reports_a_restart_that_exits_at_once(w):
    """恢复会话的程序启动后马上退出：ens model 要照实报告，不能说成功。"""
    w.start()
    x = w.add("x", agent="codex", model="gpt")
    w.set_status(x, "done", 1)
    e = store.Ensemble(w.dir)
    members = e.members()
    members["x"]["session_id"] = str(uuid.uuid4())
    e.save_members(members)
    error = "Error: Cannot confirm --add-dir in the current workspace before resuming."
    w.hc_edit(lambda st: st.update(run_exits={"exit_code": 1, "screen": "\n" + error + "\n\n"}))
    code, _, err = w.ens("model", "x", "--effort", "high", env={"ENSEMBLE_MODEL_WAIT": "2"})
    m = w.members()["x"]
    assert code == 1 and m["terminal"] != x
    assert all(s in err for s in (m["terminal"], "退出码 1", error, "ens rotate x --no-note", "ens dismiss x"))
    p = w.board()[-1]
    assert p["kind"] == "model" and error in p["text"] and not p["mentions"]
    # 一直在跑的终端：等满时间后照常报成功
    w.ok("model", "x", "--effort", "low", env={"ENSEMBLE_MODEL_WAIT": "0.2"})
    assert "退出" not in w.board()[-1]["text"]


def test_retry_failed_restart(w):
    w.start()
    x = w.add("x", model="opus")
    w.set_status(x, "done", 1)
    w.hc_edit(lambda st: st.update(fail_run=True))
    assert "fake spawn failure" in w.ens("model", "x", "--model", "sonnet")[2]
    assert w.members()["x"]["model"] == "opus" and w.tasks()["E-1"]["owner"] == "x"
    w.hc_edit(lambda st: st.update(fail_run=False))
    w.ok("model", "x", "--model", "sonnet")


def test_older_claude_uses_foreground_pid(w, monkeypatch):
    monkeypatch.setenv("HOME", str(w.tmp))
    w.start()
    x = w.add("x")
    w.set_status(x, "done", 1)
    e = store.Ensemble(w.dir)
    members = e.members()
    members["x"].pop("session_id")
    members["x"].pop("parent")
    e.save_members(members)
    w.hc_edit(lambda st: st["terminals"][x].update(parent="t1", foreground={"pid": 1234}))
    sid = str(uuid.uuid4())
    sessions = w.tmp / ".claude/sessions"
    sessions.mkdir(parents=True)
    (sessions / "1234.json").write_text(json.dumps({"sessionId": sid}))
    w.ok("model", "x", "--effort", "high")
    assert "--resume " + sid in w.calls("run")[-1]["argv"][-2]


def test_delivery_finishing_after_switch_does_not_mark_new_terminal_notified(w, monkeypatch):
    w.start()
    x = w.add("x")
    w.set_status(x, "idle", 1)
    w.ok("post", "@x 继续")
    hc = Hc()
    send = hc.send

    def switch_during_send(terminal, text):
        result = send(terminal, text)
        w.ok("model", "x", "--effort", "high")
        return result

    monkeypatch.setattr(hc, "send", switch_during_send)
    delivery.Delivery(store.Ensemble(w.dir), hc).deliver_once()
    assert w.members()["x"]["last_nudged_seq"] == 1
