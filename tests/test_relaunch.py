"""换班时结束指挥终端里的程序、在同一个终端里起一个新的（ens.relaunch），以及 agy、pi、grok 的原地换对话。

真的起一个 ens conduct 进程当包装，指挥程序是 PATH 里的假 agy、codex、claude：每个把启动参数和收到的
SIGTERM 记进日志。看板、投递进程那一侧用假 hc 和直接调用 refresh.step。
"""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from ensemble import agents, refresh, relaunch, store
from ensemble.hc import Hc
from test_delivery import wait_for

FAKE_AGENT = """#!/bin/sh
echo "start $(basename "$0") $*" >> "$FAKE_AGENT_LOG"
if [ -n "$FAKE_EXIT" ] && [ "$(basename "$0")" = "$FAKE_EXIT" ]; then exit 3; fi
trap 'echo "TERM $(basename "$0")" >> "$FAKE_AGENT_LOG"; exit 0' TERM
while :; do sleep 0.05; done
"""


@pytest.fixture
def fake_agents(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("agy", "codex", "claude"):
        path = bin_dir / name
        path.write_text(FAKE_AGENT)
        path.chmod(0o755)
    return bin_dir, tmp_path / "agents.log"


def _log(path):
    return path.read_text().splitlines() if path.exists() else []


def _start_conduct(w, fake_agents, extra_env=None):
    bin_dir, log = fake_agents
    env = dict(os.environ, HC_TERMINAL_ID="t1", PATH=f"{bin_dir}:{os.environ['PATH']}", FAKE_AGENT_LOG=str(log),
               ENSEMBLE_CONDUCT_POLL="0.05", ENSEMBLE_CONDUCT_START_GRACE="5", **(extra_env or {}))
    proc = subprocess.Popen([sys.executable, "-m", "ensemble", "conduct", "--agent", "agy", "--", "Polish the art"],
                            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=str(w.workdir))
    assert wait_for(lambda: w.root.exists() and any((d / "members.json").exists() for d in w.root.iterdir())
                    and (w.members().get("conductor") or {}).get("wrapper"), timeout=20), proc.stdout.read1().decode()
    assert wait_for(lambda: any(line.startswith("start agy") for line in _log(log)))
    e = store.Ensemble(w.dir)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(
        status={"app": "antigravity", "state": "idle"}, turn=5, labels={"ensemble.conductor": e.id}))
    return proc, e


def _stop_conduct(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=20)


def _step(w, e):
    hc = Hc()
    return refresh.step(e, hc, "t1", hc.get("t1"), sleep=lambda _: None)


def _launched(w, e, app):
    """hc 看到新程序在干活（状态时间在启动之后）。"""
    stamp = int(time.time() * 1000) + 1
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": app, "state": "working"}, status_ms=stamp))


def test_conduct_stays_as_parent_and_switches_the_program(w, fake_agents):
    _, log = fake_agents
    proc, e = _start_conduct(w, fake_agents)
    try:
        wrapper = w.members()["conductor"]["wrapper"]
        assert wrapper["pid"] == proc.pid and wrapper["terminal"] == "t1" and wrapper["agent"] == "agy"
        out = w.ok("refresh", "--user", "-e", e.id, "--agent", "codex", term=None)
        assert f"ends the conductor's program in terminal t1, starts codex" in out or "启动 codex" in out
        record = e.meta()["conductor_reset"]
        assert record["method"] == "relaunch" and record["agent"] == "codex" and record["state"] == "pending"
        assert _step(w, e) == "go"
        assert wait_for(lambda: e.meta()["conductor_reset"]["state"] == "launched", timeout=20)
        assert wait_for(lambda: any(line.startswith("start codex") for line in _log(log)))
        lines = _log(log)
        assert "TERM agy" in lines
        started = [line for line in lines if line.startswith("start codex")]
        assert len(started) == 1 and f"conductor of ensemble {e.id}" in started[0] and "ens status --carry-over" in started[0]
        # 还没看到新程序干活：班数、名册都没动
        assert _step(w, e) is None
        assert e.meta()["conductor_shift"] == 1 and w.members()["conductor"]["conductor_program"] == "agy"
        _launched(w, e, "codex")
        assert _step(w, e) == "done"
        conductor = w.members()["conductor"]
        assert conductor["conductor_program"] == "codex" and conductor["wrapper"]["agent"] == "codex"
        assert e.meta()["conductor_shift"] == 2
        shift, = [p for p in e.posts() if p.get("kind") == "conductor_shift"]
        assert shift["mentions"] == []
    finally:
        _stop_conduct(proc)
    assert "TERM codex" in _log(log)  # 终端关掉时包装把信号转给程序
    assert "wrapper" not in w.members()["conductor"]


def test_new_program_that_exits_at_once_brings_the_old_one_back(w, fake_agents):
    _, log = fake_agents
    proc, e = _start_conduct(w, fake_agents, {"FAKE_EXIT": "claude"})
    try:
        w.ok("refresh", "--user", "-e", e.id, "--agent", "claude", term=None)
        assert _step(w, e) == "go"
        assert wait_for(lambda: e.meta()["conductor_reset"]["state"] == "failed", timeout=20)
        record = e.meta()["conductor_reset"]
        assert record["rolled_back"] and not record["resumed"]  # 假 agy 没有会话编号可接
        assert wait_for(lambda: len([l for l in _log(log) if l.startswith("start agy")]) == 2)
        assert e.meta()["conductor_shift"] == 1
        conductor = w.members()["conductor"]
        assert conductor["conductor_program"] == "agy" and conductor["wrapper"]["agent"] == "agy"
        post, = [p for p in e.posts() if p.get("kind") == "conductor_reset_failed"]
        assert post["mentions"] == [] and "t1" in post["text"] and f"ens refresh --user -e {e.id}" in post["text"]
        assert proc.poll() is None
    finally:
        _stop_conduct(proc)


def test_same_program_without_in_place_command_is_relaunched(w, fake_agents):
    _, log = fake_agents
    proc, e = _start_conduct(w, fake_agents)
    try:
        w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "mystery", "state": "idle"}))
        w.ok("refresh", "--user", "-e", e.id, term=None)
        record = e.meta()["conductor_reset"]
        assert record["method"] == "relaunch" and record["agent"] is None
        assert _step(w, e) == "go"
        assert wait_for(lambda: e.meta()["conductor_reset"]["state"] == "launched", timeout=20)
        assert wait_for(lambda: len([l for l in _log(log) if l.startswith("start agy")]) == 2)
        stamp = int(time.time() * 1000) + 1
        w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "mystery", "state": "working"}, status_ms=stamp))
        assert _step(w, e) == "done"
        assert e.meta()["conductor_shift"] == 2 and w.members()["conductor"]["conductor_program"] == "agy"
    finally:
        _stop_conduct(proc)


def test_unconfirmed_relaunch_is_reported_without_a_shift(w, fake_agents, monkeypatch):
    proc, e = _start_conduct(w, fake_agents)
    try:
        w.ok("refresh", "--user", "-e", e.id, "--agent", "codex", term=None)
        assert _step(w, e) == "go"
        assert wait_for(lambda: e.meta()["conductor_reset"]["state"] == "launched", timeout=20)
        later = e.meta()["conductor_reset"]["launched_at"] + refresh.CONFIRM_SECONDS + 1
        monkeypatch.setattr(refresh.time, "time", lambda: later)
        assert _step(w, e) == "failed"
        assert e.meta()["conductor_shift"] == 1 and w.members()["conductor"]["conductor_program"] == "agy"
        post, = [p for p in e.posts() if p.get("kind") == "conductor_reset_failed"]
        assert "t1" in post["text"]
    finally:
        _stop_conduct(proc)


def _old_conductor(w, app):
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": app, "state": "idle"}))
    w.ok("new", "Run", "--lang", "en")
    return store.Ensemble(w.dir)


def test_older_conductor_cannot_switch_program_and_the_board_says_so(w):
    e = _old_conductor(w, "antigravity")
    code, out, _ = w.ens("refresh", "--user", "-e", e.id, "--agent", "codex", term=None)
    assert code == 1 and "older ens" in out and "nothing was changed" in out
    assert "conductor_reset" not in e.meta() or not e.meta()["conductor_reset"]
    post, = [p for p in e.posts() if p.get("kind") == "conductor_reset_failed"]
    assert post["mentions"] == [] and "terminal t1" in post["text"]
    assert e.meta()["conductor_shift"] == 1


def test_older_unknown_program_is_refused_with_what_to_do(w):
    e = _old_conductor(w, "aider")
    code, out, _ = w.ens("refresh", "--user", "-e", e.id, term=None)
    assert code == 1 and "quit and restart the program in terminal t1 yourself" in out
    assert not e.meta().get("conductor_reset")


@pytest.mark.parametrize("app,command", [("antigravity", "/clear"), ("pi", "/new"), ("grok", "/new")])
def test_agy_pi_and_grok_get_their_measured_command(w, app, command):
    e = _old_conductor(w, app)
    out = w.ok("refresh", "--user", "-e", e.id, term=None)
    assert f"with {command}" in out
    w.hc_edit(lambda s: s["terminals"]["t1"].update(labels={"ensemble.conductor": e.id}))
    assert _step(w, e) == "done"
    sent = [c["argv"][3] for c in w.calls("send") if c["argv"][2] == "t1"]
    assert sent[0] == command and f"conductor of ensemble {e.id}" in sent[1]
    assert not any(c["has_terminal_env"] for c in w.calls("send"))


def test_failed_in_place_command_falls_back_to_a_relaunch(w, monkeypatch):
    e = _old_conductor(w, "antigravity")
    w.ok("refresh", "--user", "-e", e.id, term=None)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(labels={"ensemble.conductor": e.id}, status={"app": "antigravity", "state": "idle"}))
    w.hc_edit(lambda s: s.update(send_unstarted={"t1": 2}))
    assert _step(w, e) == "sent"
    later = e.meta()["conductor_reset"]["sent_at"] + refresh.CONFIRM_SECONDS + 1
    monkeypatch.setattr(refresh.time, "time", lambda: later)
    monkeypatch.setattr(relaunch, "alive", lambda e, t: {"agent": "agy"})
    assert _step(w, e) == "go"
    record = e.meta()["conductor_reset"]
    assert record["method"] == "relaunch" and record["fallback"]
    assert not [p for p in e.posts() if p.get("kind") == "conductor_reset_failed"]


def test_relaunch_nobody_takes_up_changes_nothing(w, monkeypatch):
    e = _old_conductor(w, "aider")
    monkeypatch.setattr(relaunch, "alive", lambda e, t: {"agent": "agy"})
    w.ok("refresh", "--user", "-e", e.id, term=None)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(labels={"ensemble.conductor": e.id}))
    assert _step(w, e) == "go"
    later = time.time() + refresh.PICKUP_SECONDS + 1
    monkeypatch.setattr(refresh.time, "time", lambda: later)
    assert _step(w, e) == "failed"
    assert e.meta()["conductor_shift"] == 1
    post, = [p for p in e.posts() if p.get("kind") == "conductor_reset_failed"]
    assert "untouched" in post["text"]


def test_model_without_agent_is_refused(w):
    e = _old_conductor(w, "antigravity")
    code, _, err = w.ens("refresh", "--user", "-e", e.id, "--model", "x", term=None)
    assert code and "--agent" in err


def test_agy_latest_conversation_follows_clear(tmp_path):
    log = tmp_path / "cli.log"
    old, new = "ee89e4c5-f85e-4f25-b69d-10af54b640db", "580b38e6-a988-45f0-ab63-1e00b38909e4"
    log.write_text(
        f"I1217 10:39:57.785617    2502 server.go:2186] Sending user message to conversation {old} (items=1)\n"
        f"I1217 10:40:46.545968    5510 conversation_manager.go:1950] Streaming conversation {new}\n")
    assert agents.agy_latest_conversation([str(log)]) == new
    assert agents.agy_latest_conversation([str(tmp_path / "missing.log")]) is None


def test_agent_pid_looks_below_the_wrapper_shell(tmp_path):
    fake = tmp_path / "agy"
    fake.symlink_to("/bin/sleep")
    proc = subprocess.Popen(["sh", "-c", f"'{fake}' 30; true"])
    try:
        assert wait_for(lambda: agents.agent_pid(proc.pid, "agy") not in (None, proc.pid), timeout=5)
        assert agents.agent_pid(proc.pid, "codex") is None
    finally:
        proc.kill()
        proc.wait()
        subprocess.run(["pkill", "-f", str(fake)])
