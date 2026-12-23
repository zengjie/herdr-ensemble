"""场记的模型请求巡查（model_check.py）：agent 的请求连续失败或卡住时，在看板上说一次，恢复后撤掉。

对话记录和 agy 日志都是照 12-19 真实记录的格式写的临时文件；终端是假的，场记不往任何终端里打字。
"""
import json
import time
from pathlib import Path
from datetime import datetime, timezone
from pathlib import Path

from ensemble import model_check, store

NOW = time.mktime((2026, 12, 19, 23, 0, 0, 0, 0, -1))


def claude_log(path, entries):
    path.write_text("\n".join(json.dumps(x) for x in entries) + "\n")


def api_error(at, text="API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)"):
    stamp = datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")
    return {"type": "assistant", "timestamp": stamp, "isApiErrorMessage": True, "error": "server_error",
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def glog(letter, clock, source, body):
    return f"{letter}1219 {clock}.123456  329823 {source}] {body}"


FAIL = ('Run: attempt {n} failed (request failed: Post "https://daily-cloudcode-pa.googleapis.com/v1internal:'
        'streamGenerateContent?alt=sse": Post "https://oauth2.googleapis.com/token": dial tcp: lookup '
        'oauth2.googleapis.com: no such host), retrying in 4s')
OK = "URL: https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse Trace: 0x1 ResponseID: abc"


def test_claude_last_entry_api_error(tmp_path):
    path = tmp_path / "s.jsonl"
    claude_log(path, [{"type": "user", "timestamp": "2026-12-19T09:00:00Z", "message": {"content": "hi"}}, api_error(NOW - 600)])
    at, text = model_check.claude_error(path)
    assert abs(at - (NOW - 600)) < 1 and model_check.cause_of(text) == "dns"
    # 后来用户又说话了：最后一条不是报错，不算
    claude_log(path, [api_error(NOW - 600), {"type": "user", "timestamp": "2026-12-19T15:00:00Z", "message": {"content": "继续"}}])
    assert model_check.claude_error(path) is None


def test_agy_failure_ends_at_a_success_line():
    lines = [glog("I", "16:02:19", "machine_generate.go:599", FAIL.format(n=1)),
             glog("I", "16:02:30", "machine_generate.go:599", FAIL.format(n=2)),
             glog("E", "16:03:00", "client.go:153", 'Post "https://play.googleapis.com/log": dial tcp: lookup play.googleapis.com: no such host')]
    first, last, reason = model_check.agy_failure("\n".join(lines), NOW)
    assert time.strftime("%H:%M:%S", time.localtime(first)) == "16:02:19"
    assert time.strftime("%H:%M:%S", time.localtime(last)) == "16:02:30" and model_check.cause_of(reason) == "dns"
    assert model_check.agy_failure("\n".join([*lines, glog("I", "22:30:54", "http_helpers.go:844", OK)]), NOW) is None


def test_agy_ignores_telemetry_noise():
    noise = glog("E", "16:03:00", "client.go:153", 'Post "https://play.googleapis.com/log": dial tcp: lookup play.googleapis.com: no such host')
    assert model_check.agy_failure(noise, NOW) is None


def seen(problem, terminal="t1"):
    return {"conductor": {"terminal": terminal, "problem": problem}}


def test_error_is_reported_only_after_the_wait():
    young = {"kind": "error", "cause": "dns", "since": NOW - 100}
    track, failing = model_check.step({}, seen(young), NOW)
    assert failing == [] and not track["conductor"]["reported"]
    old = {"kind": "error", "cause": "dns", "since": NOW - 400}
    _, failing = model_check.step(track, seen(old), NOW + 60)
    assert [f["name"] for f in failing] == ["conductor"] and failing[0]["since"] == NOW - 400


def test_clears_only_after_two_clean_checks():
    problem = {"kind": "error", "cause": "dns", "since": NOW - 900}
    track, failing = model_check.step({}, seen(problem), NOW)
    assert failing
    track, failing = model_check.step(track, seen(None), NOW + 60)
    assert failing, "one clean check is not enough"
    track, failing = model_check.step(track, seen(None), NOW + 120)
    assert failing == [] and track == {}


def test_no_progress_needs_the_marker_to_stay_the_same_for_half_an_hour():
    stuck = {"kind": "stuck", "cause": "stuck", "since": None, "marker": [0, 100, 5]}
    track, failing = model_check.step({}, seen(stuck), NOW)
    assert failing == []
    track, failing = model_check.step(track, seen(stuck), NOW + 1700)
    assert failing == []
    track, failing = model_check.step(track, seen(stuck), NOW + 1801)
    assert failing and failing[0]["kind"] == "stuck" and failing[0]["since"] == NOW
    moved = {**stuck, "marker": [1, 120, 9]}
    track, failing = model_check.step(track, seen(moved), NOW + 1900)
    assert failing, "one check with movement is not enough to withdraw it"
    track, failing = model_check.step(track, seen(moved), NOW + 1960)
    assert failing == [] and track["conductor"]["same_since"] == NOW + 1960  # 对话动了，重新算


class StubHc:
    def __init__(self, info):
        self.info = info

    def get(self, terminal):
        return self.info


def conductor_world(w, tmp_path, entries):
    w.ok("new", "测试合奏", "--lang", "zh")
    e = store.Ensemble(w.dir)
    terminal = w.members()["conductor"]["terminal"]
    path = tmp_path / "conductor.jsonl"
    claude_log(path, entries)
    e._write("context.json", {"conductor": {"terminal": terminal, "agent": "claude", "path": str(path), "tokens": 1}, "members": {}})
    info = {"state": "live", "status": {"state": "working"}, "turn": 3}
    return e, info


def kinds(e):
    return [p.get("kind") for p in e.posts() if p.get("kind") in ("model_failing", "model_recovered")]


def test_check_posts_once_writes_the_line_and_withdraws_it(w, tmp_path):
    e, info = conductor_world(w, tmp_path, [api_error(NOW - 900)])
    data = model_check.check(e, StubHc(info), NOW, info)
    assert [f["name"] for f in data["failing"]] == ["conductor"]
    assert "DNS" in data["failing"][0]["cause_text"]["zh"] and "DNS" in data["failing"][0]["cause_text"]["en"]
    assert kinds(e) == ["model_failing"]
    post = next(p for p in e.posts() if p.get("kind") == "model_failing")
    assert post["mentions"] == [] and "DNS" in post["text"] and "conductor" in post["text"]
    model_check.check(e, StubHc(info), NOW + 60, info)
    assert kinds(e) == ["model_failing"], "the same failure is posted once"
    path = Path(e._read("context.json", {})["conductor"]["path"])
    claude_log(path, [api_error(NOW - 900), {"type": "user", "timestamp": "2026-12-19T15:30:00Z", "message": {"content": "继续"}}])
    model_check.check(e, StubHc(info), NOW + 120, info)
    assert model_check.load(e)["failing"], "still shown after one clean check"
    data = model_check.check(e, StubHc(info), NOW + 180, info)
    assert data["failing"] == [] and kinds(e) == ["model_failing", "model_recovered"]


class RosterHc:
    """按终端给 info：指挥的和成员的（成员的要带合奏标签才通过身份核对）。"""

    def __init__(self, infos):
        self.infos = infos

    def get(self, terminal):
        return self.infos[terminal]


def test_several_agents_make_one_post_and_one_line(w, tmp_path):
    e, info = conductor_world(w, tmp_path, [api_error(NOW - 900)])
    w.start()
    terminal = w.add("gates")
    claude_log(tmp_path / "gates.jsonl", [api_error(NOW - 800, "API Error: Can't reach the API server (ENOTFOUND)")])
    ctx = e._read("context.json", {})
    ctx["members"] = {"gates": {"terminal": terminal, "path": str(tmp_path / "gates.jsonl")}}
    e._write("context.json", ctx)
    member_info = {"state": "live", "address": terminal, "status": {"state": "working"}, "turn": 0,
                   "labels": {"ensemble": e.id, "ensemble.name": "gates"}, "foreground": {"argv": ["claude"]}}
    hc = RosterHc({terminal: member_info})
    data = model_check.check(e, hc, NOW, info)
    assert {f["name"] for f in data["failing"]} == {"conductor", "gates"}
    assert kinds(e) == ["model_failing"]
    post = next(p for p in e.posts() if p.get("kind") == "model_failing")
    assert "2 位" in post["text"] and "conductor" in post["text"] and "gates" in post["text"]


def test_board_draws_one_line_for_the_failing_agents(w, tmp_path):
    """看板读真实 check() 写出的 model-check.json：几位失败是一行，按钮打开第一位的终端，恢复后没有这一行。"""
    import shutil
    import subprocess

    import pytest

    if not shutil.which("node"):
        pytest.skip("Node.js is needed for the Herdr board unit test")
    test_several_agents_make_one_post_and_one_line(w, tmp_path)
    e = store.Ensemble(w.dir)
    data = model_check.load(e)
    data["failing"][0]["terminal"] = "t1"
    root = tmp_path / "board"
    root.mkdir()
    (root / "model-check.json").write_text(json.dumps({"failing": [
        {**f, "terminal": "t1" if f["name"] == "conductor" else "t2"} for f in data["failing"]]}))
    subprocess.run(["node", Path(__file__).with_name("mod_modelcheck.cjs"), root], check=True, timeout=10)


FIXTURE = Path(__file__).parent / "data" / "agy-recovery-1220.log"


def test_agy_recovery_follows_a_success_not_a_token_refresh():
    """12-20 一位指挥：11:12 网络断，12:12 令牌刷新成功（网络回来），12:27 有一次成功，12:28 又一次 TLS 超时，12:48 成功。"""
    lines = FIXTURE.read_text().splitlines()
    assert len(lines) == 8
    first, last, reason = model_check.agy_failure("\n".join(lines[:3]), NOW)
    assert time.strftime("%H:%M:%S", time.localtime(first)) == "11:12:19"
    assert time.strftime("%H:%M:%S", time.localtime(last)) == "11:34:17"
    assert model_check.cause_of(reason) == "dns"
    # 令牌刷新不算请求成功（12-21 刷新之后请求还在失败）：这串失败还在
    first, last, _ = model_check.agy_failure("\n".join(lines[:4]), NOW)
    assert time.strftime("%H:%M:%S", time.localtime(first)) == "11:12:19"
    assert model_check.agy_failure("\n".join(lines[:5]), NOW) is None
    # 12:28 的新失败是另一串，从 12:28:04 起算，原因是 TLS 超时
    first, _, reason = model_check.agy_failure("\n".join(lines[:6]), NOW)
    assert time.strftime("%H:%M:%S", time.localtime(first)) == "12:28:04"
    assert model_check.cause_of(reason) == "timeout"
    # 12:48 成功后结束
    assert model_check.agy_failure("\n".join(lines[:7]), NOW) is None


OUTAGE = Path(__file__).parent / "data" / "agy-outage-1221.log"


def at(day, clock):
    hour, minute, second = (int(x) for x in clock.split(":"))
    return time.mktime((2026, 12, day, hour, minute, second, 0, 0, -1))


def agy_world(w, tmp_path, name):
    """agy 指挥：日志路径预先写进 model-check.json 的 logs，免得去 lsof。"""
    w.ok("new", "测试合奏", "--lang", "zh")
    e = store.Ensemble(w.dir)
    terminal = w.members()["conductor"]["terminal"]
    log = tmp_path / name
    log.write_text("")
    e._write("context.json", {"conductor": {"terminal": terminal, "agent": "agy", "path": None, "tokens": 1}, "members": {}})
    e._write("model-check.json", {"logs": {terminal: str(log)}})
    return e, {"state": "live", "status": {"state": "working"}, "turn": 3}, log


def replay(log, lines, now):
    """日志只写到 now 为止的那几行。"""
    log.write_text("".join(line + "\n" for line in lines if model_check._glog_time(model_check.GLOG.match(line), now) <= now))


def test_replay_1221_shows_the_line_until_a_real_success_and_no_work_reminder(w, tmp_path, monkeypatch):
    """12-21 1217 的 agy 指挥：08:51:33 起请求连续失败，08:55:28 令牌刷新成功，08:59:09 第 6 次还失败，
    08:59:52 第一次成功。08:55 场记曾提醒它「10 分钟没跑 ens 命令」（#2145），看板上一直没有那一行。
    探测按最坏情况：令牌刷新之后主机一直连得上。"""
    import os

    from ensemble import conductor_activity, delivery
    from ensemble.hc import Hc

    lines = OUTAGE.read_text().splitlines()
    e, info, log = agy_world(w, tmp_path, "cli-1221.log")
    refreshed = at(21, "08:55:28")
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: clock_now[0] >= refreshed)
    activity = w.dir / conductor_activity.FILE
    activity.touch()
    old = time.time_ns() - 3600 * 10**9  # 上一次 ens 命令早就过去了
    os.utime(activity, ns=(old, old))
    d = delivery.Delivery(e, Hc())
    clock_now = [0.0]
    shown = {}
    for t in range(int(at(21, "08:45:30")), int(at(21, "09:03:00")), 30):
        clock_now[0] = t
        replay(log, lines, t)
        data = model_check.check(e, StubHc(info), t, info)
        d.check_conductor_work(t, info)
        shown[t] = bool(data["failing"])
    first_due = at(21, "08:51:33") + model_check.ERROR_AFTER
    success = at(21, "08:59:52")
    assert all(on for t, on in shown.items() if first_due <= t < success), "the line stays until a real success"
    assert not any(on for t, on in shown.items() if t < first_due)
    assert not any(on for t, on in shown.items() if t >= success + 2 * 60)
    assert kinds(e) == ["model_failing", "model_recovered"]
    failing_post, back = (p for p in e.posts() if p.get("kind") in ("model_failing", "model_recovered"))
    assert "08:51" in failing_post["text"]
    assert not [p for p in e.posts() if p.get("kind") == "conductor_work"], "retrying a failed request is not working without ens"


def test_replay_1220_still_recovers_when_the_network_comes_back(w, tmp_path, monkeypatch):
    """12-20：11:34 之后 agy 进了每小时一次的慢重试，12:12 令牌刷新成功。探测连得上就撤，不等 12:27 的那次成功；
    之后日志里还是那串旧失败，也不再报。"""
    lines = FIXTURE.read_text().splitlines()
    e, info, log = agy_world(w, tmp_path, "cli-1220.log")
    up = [False]
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: up[0])
    shown = {}
    for t in range(int(at(20, "11:12:00")), int(at(20, "12:50:00")), 60):
        up[0] = t >= at(20, "12:12:13")
        replay(log, lines, t)
        shown[t] = bool(model_check.check(e, StubHc(info), t, info)["failing"])
    assert shown[int(at(20, "11:18:00"))] and shown[int(at(20, "12:12:00"))]
    assert not any(on for t, on in shown.items() if at(20, "12:13:00") <= t < at(20, "12:28:04") + model_check.ERROR_AFTER)
    # 12:28 的 TLS 超时是新的一串（agy 在快速重试），满 5 分钟又报，12:48 成功后撤
    assert shown[int(at(20, "12:34:00"))]
    assert not any(on for t, on in shown.items() if t >= at(20, "12:49:00"))
    assert [p.get("kind") for p in e.posts() if p.get("kind", "").startswith("model_")] == \
        ["model_failing", "model_recovered", "model_failing", "model_recovered"]


def test_probe_needs_every_host_of_the_agent_kind(monkeypatch):
    asked = []
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: asked.append(host) or host != "oauth2.googleapis.com")
    assert model_check.reachable("claude") and asked == ["api.anthropic.com"]
    assert not model_check.reachable("agy"), "the token host is down"
    assert not model_check.reachable("grok") and not model_check.reachable(None), "unknown kinds are not guessed"


REAL_PROBE = model_check.probe_host  # conftest swaps the module attribute for a fake; this keeps the real one


def test_real_probe_returns_false_on_errors_and_on_a_hang(monkeypatch):
    import socket as socket_module

    def refuse(*args, **kwargs):
        raise OSError("no such host")

    monkeypatch.setattr(model_check.socket, "create_connection", refuse)
    assert REAL_PROBE("example.invalid", 1.0) is False

    def hang(*args, **kwargs):
        time.sleep(3)
        return socket_module.socket()

    monkeypatch.setattr(model_check.socket, "create_connection", hang)
    started = time.monotonic()
    assert REAL_PROBE("example.invalid", 0.2) is False and time.monotonic() - started < 2


def recovery_world(w, tmp_path, monkeypatch, up):
    e, info = conductor_world(w, tmp_path, [api_error(NOW - 900)])
    info["status"] = {"state": "idle"}
    asked = []
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: asked.append(host) or up)
    return e, info, asked


def test_probe_success_withdraws_the_line_and_notifies_the_idle_agent_once(w, tmp_path, monkeypatch):
    e, info, asked = recovery_world(w, tmp_path, monkeypatch, up=False)
    data = model_check.check(e, StubHc(info), NOW, info)
    assert [f["name"] for f in data["failing"]] == ["conductor"] and "model_back" not in kinds_all(e)
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: asked.append(host) or True)
    data = model_check.check(e, StubHc(info), NOW + 60, info)
    assert data["failing"] == [], "the line goes at once, no second clean check"
    assert kinds(e) == ["model_failing", "model_recovered"]
    done = next(p for p in e.posts() if p.get("kind") == "model_recovered")
    assert "恢复了" in done["text"] and done["mentions"] == []
    back = [p for p in e.posts() if p.get("kind") == "model_back"]
    assert len(back) == 1 and back[0]["mentions"] == ["conductor"] and "ens read" in back[0]["text"]
    for step_ in (120, 180, 240):
        data = model_check.check(e, StubHc(info), NOW + step_, info)
    assert data["failing"] == [] and len([p for p in e.posts() if p.get("kind") == "model_back"]) == 1, "one notice per recovery"
    assert kinds(e) == ["model_failing", "model_recovered"]


def kinds_all(e):
    return [p.get("kind") for p in e.posts()]


def test_no_notice_when_the_agent_already_resumed_or_is_working(w, tmp_path, monkeypatch):
    e, info, _ = recovery_world(w, tmp_path, monkeypatch, up=False)
    model_check.check(e, StubHc(info), NOW, info)
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: True)
    path = Path(e._read("context.json", {})["conductor"]["path"])
    claude_log(path, [api_error(NOW - 900), {"type": "user", "timestamp": "2026-12-19T15:30:00Z", "message": {"content": "继续"}}])
    model_check.check(e, StubHc(info), NOW + 60, info)
    model_check.check(e, StubHc(info), NOW + 120, info)
    assert "model_back" not in kinds_all(e), "it resumed by itself"


def test_no_notice_when_the_agent_is_working_at_recovery(w, tmp_path, monkeypatch):
    e, info, _ = recovery_world(w, tmp_path, monkeypatch, up=False)
    model_check.check(e, StubHc(info), NOW, info)
    monkeypatch.setattr(model_check, "probe_host", lambda host, timeout=5.0: True)
    info["status"] = {"state": "working"}
    data = model_check.check(e, StubHc(info), NOW + 60, info)
    assert data["failing"] == [] and "model_back" not in kinds_all(e)
