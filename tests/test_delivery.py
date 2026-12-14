"""投递进程：把点名通知送到该接手的成员。"""
import json
import os
import signal
import subprocess
import sys
import time

from ensemble import delivery, store
from ensemble.hc import Hc


def once(w):
    """跑一轮投递，返回这一轮里 hc send 的 (终端, 文字) 列表。"""
    before = len(w.calls("send"))
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    d.deliver_once()
    return [(c["argv"][-2], c["argv"][-1]) for c in w.calls("send")[before:]]


def test_idle_member_gets_a_short_notice_not_the_full_text(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 接口改了，详见下文 " + "很长" * 500)
    sent = once(w)
    assert len(sent) == 1
    term, text = sent[0]
    assert term == parser
    assert "#2" in text and "conductor" in text and "ens read" in text
    assert "很长" not in text and len(text) < 200
    assert text.startswith("[Ensemble notice from the delivery process, not typed by the user] ")  # 发进终端的字要和用户打的字分得开
    assert w.members()["parser"]["last_nudged_seq"] == 2


def test_notice_is_sent_without_the_callers_terminal_identity(w, monkeypatch):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 看一下")
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")
    once(w)
    assert w.calls("send")[-1]["has_terminal_env"] is False


def test_done_status_counts_as_available(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "done", turn=1)
    w.ok("post", "@parser 看一下")
    assert len(once(w)) == 1


def test_working_member_is_not_interrupted_and_gets_one_combined_notice_later(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    w.set_status(parser, "working", turn=1)
    w.set_status(docs, "working", turn=1)
    w.ok("post", "@parser 第一件")
    w.ok("post", "@parser 第二件", term=docs)
    w.ok("post", "和 parser 无关的帖子")
    assert once(w) == []
    assert w.members()["parser"]["last_nudged_seq"] == 1
    w.set_status(parser, "idle", turn=2)
    sent = once(w)
    assert len(sent) == 1
    assert "#3" in sent[0][1] and "#4" in sent[0][1] and "#5" not in sent[0][1]
    assert "conductor" in sent[0][1] and "docs" in sent[0][1]
    assert once(w) == []  # 送过的不再送


def test_blocked_or_silent_member_is_not_sent_to(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@parser 看一下")
    w.set_status(parser, "blocked", turn=1)
    assert once(w) == []
    w.set_status(parser, None, turn=1)  # 没上报状态，例如停在信任目录的对话框上
    assert once(w) == []
    w.set_status(parser, "error", turn=1)
    assert once(w) == []
    assert w.members()["parser"]["last_nudged_seq"] == 1


def test_new_member_is_not_sent_to_before_its_first_turn_ends(w):
    """codex 启动后、处理首条任务前会先报 idle，这时 turn 还是 0。"""
    w.start()
    rev = w.add("rev", agent="codex")
    w.set_status(rev, "idle", turn=0)
    w.ok("post", "@rev 再补充一点")
    assert once(w) == []
    w.set_status(rev, "idle", turn=1)
    assert len(once(w)) == 1


def test_posts_the_member_already_read_need_no_notice(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "working", turn=1)
    w.ok("post", "@parser 看一下")
    w.ok("read", term=parser)  # 它在工作中自己读到了
    w.set_status(parser, "idle", turn=2)
    assert once(w) == []


def test_conductor_is_delivered_to_like_any_member(w):
    w.start()
    parser = w.add("parser")
    w.ok("post", "@conductor [done] 好了", term=parser)
    assert once(w) == []  # 指挥 t1 还在工作
    w.set_status("t1", "idle")
    sent = once(w)
    assert sent and sent[0][0] == "t1" and "parser" in sent[0][1]


def test_dismissed_member_and_unmentioned_posts_get_nothing(w):
    w.start()
    parser = w.add("parser")
    docs = w.add("docs")
    w.set_status(parser, "idle", turn=1)
    w.set_status(docs, "idle", turn=1)
    w.ok("post", "@all 注意")
    w.ok("dismiss", "docs")
    w.ok("post", "没有点任何人的名")
    sent = once(w)
    assert [t for t, _ in sent] == [parser]


def test_failed_send_is_retried_next_round(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 看一下")
    # 检查状态之后、发送之前它变成了 blocked：假 hc 的 send 会拒绝
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=0)
    real_get = d.hc.get
    d.hc.get = lambda t: (real_get(t), w.set_status(parser, "blocked", turn=1))[0]
    d.deliver_once()
    assert w.members()["parser"]["last_nudged_seq"] == 1
    w.set_status(parser, "idle", turn=1)
    assert len(once(w)) == 1


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_delivery_process_delivers_and_exits_when_ensemble_ends(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    env = dict(os.environ, ENSEMBLE_TICK="0.05", HC_TERMINAL_ID="t1")
    proc = subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        assert int((w.dir / "delivery.pid").read_text()) == proc.pid
        w.ok("post", "@parser 看一下")
        assert wait_for(lambda: len(w.calls("send")) == 1), proc.stdout
        assert w.calls("send")[0]["has_terminal_env"] is False
        w.ok("end", "--dismiss-all")
        assert proc.wait(timeout=10) == 0
        assert not (w.dir / "delivery.pid").exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_delivery_process_exits_when_conductor_terminal_is_gone(w):
    w.start()
    env = dict(os.environ, ENSEMBLE_TICK="0.05", ENSEMBLE_CONDUCTOR_CHECK="0.1")
    proc = subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        w.hc_edit(lambda st: st["terminals"].pop("t1"))
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_events_exit_when_delivery_is_killed(w):
    w.start()
    with subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", w.dir.name]) as proc:
        events = {}

        def find_events():
            out = subprocess.check_output(["ps", "-axww", "-o", "pid=,ppid=,command="], text=True)
            processes = {int(pid): (int(parent), cmd)
                         for pid, parent, cmd in (line.split(None, 2) for line in out.splitlines())}
            for pid, (parent, command) in processes.items():
                if "fake_hc.py events --json" in command:
                    if parent == proc.pid or processes.get(parent, (None, ""))[0] == proc.pid:
                        events[pid] = command
            return len(events) == 2

        def running_events():
            pids = ",".join(map(str, events))
            out = subprocess.run(["ps", "-ww", "-p", pids, "-o", "pid=,command="],
                                 capture_output=True, text=True).stdout
            for line in out.splitlines():
                pid, command = line.split(None, 1)
                if events.get(int(pid)) == command:
                    yield int(pid)

        try:
            assert wait_for(find_events)
            proc.kill()
            assert proc.wait(timeout=5) == -signal.SIGKILL
            assert wait_for(lambda: not list(running_events()))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for pid in running_events() if events else ():
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_new_starts_the_delivery_process_and_end_stops_it(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_NO_DELIVERY")
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.ok("new", "真的起投递进程")
    try:
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        pid = int((w.dir / "delivery.pid").read_text())
        os.kill(pid, 0)
        assert "投递进程" in w.ok("status")
        w.ok("end", "--dismiss-all")
        assert wait_for(lambda: not (w.dir / "delivery.pid").exists())

        def gone():
            try:
                os.waitpid(pid, os.WNOHANG)  # 这里是测试进程自己起的子进程，退出后要收掉才算消失
                os.kill(pid, 0)
                return False
            except (ProcessLookupError, ChildProcessError):
                return True
        assert wait_for(gone)
    finally:
        _kill_delivery(w)


def _alive(pid):
    try:
        os.waitpid(pid, os.WNOHANG)  # 投递进程是测试进程自己起的子进程，退出后要收掉才算消失
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, ChildProcessError):
        return False


def _kill_delivery(w):
    p = w.dir / "delivery.pid"
    try:
        pid = int(p.read_text())
        if not _alive(pid):
            return
        os.kill(pid, signal.SIGTERM)
    except (FileNotFoundError, ProcessLookupError):
        return
    if not wait_for(lambda: not _alive(pid), timeout=5):
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        raise AssertionError(f"投递进程 {pid} 没有响应 SIGTERM")


def test_deliver_restart_replaces_the_running_delivery_process(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.start()
    try:
        out = w.ok("deliver", "--restart")  # 原来没有投递进程：只起新的
        assert "旧进程号 无" in out
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
        first = int((w.dir / "delivery.pid").read_text())
        assert f"新进程号 {first}" in out
        out = w.ok("deliver", "--restart")
        assert wait_for(lambda: (w.dir / "delivery.pid").exists()
                        and int((w.dir / "delivery.pid").read_text()) != first)
        second = int((w.dir / "delivery.pid").read_text())
        assert f"旧进程号 {first}，新进程号 {second}" in out
        assert not _alive(first) and _alive(second)
    finally:
        _kill_delivery(w)


def test_deliver_restart_does_not_touch_a_process_that_is_not_delivery(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.start()
    other = subprocess.Popen(["sleep", "60"])  # delivery.pid 里的进程号被别的程序占了
    try:
        (w.dir / "delivery.pid").write_text(str(other.pid))
        out = w.ok("deliver", "--restart")
        assert f"进程号 {other.pid}" in out and "没有动它" in out and "旧进程号 无" in out
        assert other.poll() is None
        assert wait_for(lambda: (w.dir / "delivery.pid").exists()
                        and int((w.dir / "delivery.pid").read_text()) != other.pid)
    finally:
        other.kill()
        other.wait()
        _kill_delivery(w)


def test_deliver_restart_with_a_dead_pid_and_after_end(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.start()
    gone = subprocess.Popen(["true"])
    gone.wait()
    (w.dir / "delivery.pid").write_text(str(gone.pid))
    try:
        assert "旧进程号 无" in w.ok("deliver", "--restart")
        ens_id = w.dir.name
        w.ok("end")
        code, _, err = w.ens("deliver", "--restart", "-e", ens_id)
        assert code and "已结束" in err
    finally:
        _kill_delivery(w)


def test_deliver_restart_in_english(w, monkeypatch):
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    w.ok("new", "T", "--lang", "en")
    try:
        out = w.ok("deliver", "--restart")
        assert "Old process ID: none" in out and "New process ID:" in out
        assert wait_for(lambda: (w.dir / "delivery.pid").exists())
    finally:
        _kill_delivery(w)


def test_urgent_rechecks_working_presets_even_during_first_turn(w):
    w.start()
    claude = w.add("first")
    codex = w.add("second", agent="codex")
    other = w.add("other", agent="echo")
    for term in (claude, codex, other):
        w.set_status(term, "working", turn=0)
    d = delivery.Delivery(store.Ensemble(w.dir), Hc(), recheck=600)
    w.ok("post", "@all ordinary")
    assert d.deliver_once() == 0
    out = w.ok("post", "--urgent", "@all change direction")
    assert "other" in out and "echo" in out and "空闲" in out
    assert d.deliver_once() == 2
    assert {c["argv"][-2] for c in w.calls("send")} == {claude, codex}
    assert d.deliver_once() == 0
    w.set_status(other, "idle", turn=1)
    d.poke()
    assert d.deliver_once() == 1
    assert w.calls("send")[-1]["argv"][-2] == other


def test_urgent_is_conductor_only_and_does_not_answer_prompts(w):
    w.start()
    member = w.add("parser")
    code, _, err = w.ens("post", "--urgent", "--force", "@conductor change", term=member)
    assert code == 1 and "指挥" in err and len(w.board()) == 1
    w.ok("post", "--urgent", "@parser change")
    for state in ("blocked", "error", "idle"):
        w.set_status(member, state, turn=0)
        assert once(w) == []
    w.set_status(member, "working", turn=0)
    assert once(w)[0][0] == member


def test_agy_idle_at_turn_zero_needs_finished_answer(w, monkeypatch):
    w.start()
    term = w.add("ag", agent="agy")
    w.set_status(term, "idle", turn=0)
    w.ok("post", "@ag 接着做")
    session = w.tmp / "conversations/sid.db"
    monkeypatch.setattr(delivery.context, "session_file", lambda *a, **kw: session)
    transcript = w.tmp / "brain/sid/.system_generated/logs/transcript_full.jsonl"
    assert once(w) == []
    transcript.parent.mkdir(parents=True)
    answer = dict(type="PLANNER_RESPONSE", status="DONE", content="OK")
    for step in [dict(answer, tool_calls=[{}]), dict(answer, status="RUNNING")]:
        transcript.write_text(json.dumps(step) + "\n")
        assert once(w) == []
    transcript.write_text(json.dumps(answer) + "\n")
    w.set_status(term, "blocked", turn=0)
    assert once(w) == []
    w.set_status(term, "idle", turn=0)
    assert len(once(w)) == 1
    assert once(w) == []
