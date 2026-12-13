"""ens wait：等点名、--follow、--done、登记等待者，以及投递进程对等待者的让路。"""
import io
import os
import signal
import subprocess
import sys
import threading
import time

from ensemble import delivery, ops, store, wait
from ensemble.hc import Hc

FAST = 0.02


def ens(w):
    return store.Ensemble(w.dir)


def run(w, who, **kw):
    out = io.StringIO()
    kw.setdefault("interval", FAST)
    code = wait.run(ens(w), who, out=out, **kw)
    return code, out.getvalue()


def later(delay, fn):
    t = threading.Timer(delay, fn)
    t.start()
    return t


def test_existing_mention_returns_at_once_and_marks_nudged(w):
    w.start()
    w.add("parser")
    w.ok("post", "@parser 先看接口")
    code, out = run(w, "parser", timeout=5)
    assert code == 0 and "#2" in out and "conductor" in out and "ens read" in out
    assert w.members()["parser"]["last_nudged_seq"] == 2
    assert "waiter" not in w.members()["parser"]


def test_blocks_until_a_mention_arrives(w):
    w.start()
    w.add("parser")
    t0 = time.monotonic()
    t = later(0.3, lambda: ops.post(ens(w), "conductor", "@parser 来活了"))
    code, out = run(w, "parser", timeout=5)
    t.join()
    assert code == 0 and "#2" in out and time.monotonic() - t0 >= 0.25


def test_ignores_own_posts_other_names_read_and_nudged_ones(w):
    w.start()
    parser = w.add("parser")
    w.add("docs")
    w.ok("post", "@parser 已读的")
    w.ok("read", term=parser)
    w.ok("post", "@docs 点的是别人")
    w.ok("post", "@conductor 我点了指挥", term=parser)
    code, out = run(w, "parser", timeout=0.2)
    assert code == wait.EXIT_TIMEOUT and "没有新的点名" in out


def test_mention_already_nudged_by_delivery_is_not_reported_again(w):
    w.start()
    w.add("parser")
    w.ok("post", "@parser 一")
    m = ens(w).members()
    m["parser"]["last_nudged_seq"] = 2
    ens(w).save_members(m)
    code, _ = run(w, "parser", timeout=0.2)
    assert code == wait.EXIT_TIMEOUT


def test_waiter_pid_is_registered_while_waiting_and_cleared_after(w):
    w.start()
    w.add("parser")
    seen = {}

    def peek():
        seen["during"] = ens(w).members()["parser"].get("waiter")
        ops.post(ens(w), "conductor", "@parser 醒醒")
    t = later(0.2, peek)
    run(w, "parser", timeout=5)
    t.join()
    assert seen["during"] == os.getpid()
    assert "waiter" not in ens(w).members()["parser"]


def test_waiter_is_cleared_when_killed_by_signal(w):
    w.start()
    w.add("parser")
    code = ("import sys; from ensemble import store, wait; "
            f"wait.run(store.Ensemble({str(w.dir)!r}), 'parser', interval=0.05)")
    p = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    try:
        for _ in range(100):
            if ens(w).members()["parser"].get("waiter") == p.pid:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("等待者没有登记")
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=5)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    assert "waiter" not in ens(w).members()["parser"]


def test_wait_returns_when_the_ensemble_ends(w):
    w.start()
    w.add("parser")
    t = later(0.2, lambda: ops.end(ens(w)))
    code, out = run(w, "parser", timeout=5)
    t.join()
    assert code == 0 and "已结束" in out


def test_follow_prints_each_batch_and_stops_at_the_end(w):
    w.start()
    w.add("parser")
    ts = [later(0.15, lambda: ops.post(ens(w), "conductor", "@parser 一")),
          later(0.4, lambda: ops.post(ens(w), "conductor", "@parser 二")),
          later(0.7, lambda: ops.end(ens(w)))]
    code, out = run(w, "parser", follow=True, timeout=10)
    for t in ts:
        t.join()
    lines = [l for l in out.splitlines() if l]
    assert code == 0 and len(lines) == 2 and "#2" in lines[0] and "#3" in lines[1]
    assert w.members()["parser"]["last_nudged_seq"] == 3


def test_done_waits_for_the_conductors_closing_post_only(w):
    w.start()
    parser = w.add("parser")
    ops.post(ens(w), "conductor", "@parser [done] 不算：点了人")
    w.ok("read", term=parser)
    ops.post(ens(w), "parser", "[done] 不算：不是指挥发的")
    t = later(0.3, lambda: ops.post(ens(w), "conductor", "[done] 全部验收\n第二行"))
    code, out = run(w, None, done=True, timeout=5)
    t.join()
    assert code == 0 and "全部验收" in out and "第二行" not in out and "#4" in out


def test_done_returns_when_the_ensemble_has_ended_without_a_closing_post(w):
    w.start()
    ops.end(ens(w))
    code, out = run(w, None, done=True, timeout=5)
    assert code == 0 and "已结束" in out


def test_done_timeout(w):
    w.start()
    code, _ = run(w, None, done=True, timeout=0.2)
    assert code == wait.EXIT_TIMEOUT


def test_wait_needs_a_member_unless_done(w):
    w.start()
    try:
        run(w, None, timeout=0.1)
    except ValueError as e:
        assert "成员" in str(e)
    else:
        raise AssertionError


def test_delivery_leaves_a_member_with_a_live_waiter_alone_then_resumes(w):
    w.start()
    parser = w.add("parser")
    w.set_status(parser, "idle", turn=1)
    w.ok("post", "@parser 看一下")
    m = ens(w).members()
    m["parser"]["waiter"] = os.getpid()  # 本进程活着
    ens(w).save_members(m)

    def once():
        before = len(w.calls("send"))
        delivery.Delivery(ens(w), Hc(), recheck=0).deliver_once()
        return len(w.calls("send")) - before
    assert once() == 0
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    m = ens(w).members()
    m["parser"]["waiter"] = dead.pid  # 进程已经不在
    ens(w).save_members(m)
    assert once() == 1
