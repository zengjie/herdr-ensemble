import json
import os
import subprocess
import sys
import time

import pytest

from ensemble import ops, store, watch
from ensemble.hc import Hc

from test_delivery import wait_for

NOW = 1_800_000_000


@pytest.fixture
def setup_watch(w, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)
    monkeypatch.setattr(ops, "now", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time())))
    w.start()
    home = store.Ensemble(w.dir)
    assert "已关闭" in w.ok("watch", "status")
    assert "尚未运行" in w.ok("watch", "on")
    w.hc_edit(lambda s: s["terminals"].update(t2={"address": "t2", "state": "live", "labels": {}}))
    monkeypatch.chdir(w.tmp)
    w.ok("new", "另一场", "--separate", term="t2")
    other, = (e for e in store.all_ensembles() if e.id != home.id)
    return home, other


def reports(home):
    return [p for p in home.posts() if p.get("kind") == "watch"]


def add_member(w, e, name="dev"):
    w.ok("add", name, "--agent", "codex", "-e", e.id, "Test the watch", term="t2")
    return e.members()[name]["terminal"]


@pytest.mark.parametrize("kind, summary", [
    ("failure", "accept [no_task]"),
    ("startup", "startup/update dialog"),
    ("orphan", "no live conductor"),
    ("return", "E-1 returned ×2"),
    ("unread", "unread mention"),
    ("duplicate", "opened within an hour in the same directory"),
])
def test_each_signal_posts_once_to_watching_board(w, setup_watch, monkeypatch, kind, summary):
    home, other = setup_watch
    member = add_member(w, other) if kind in ("startup", "return", "unread") else None
    if kind == "failure":
        for _ in range(3):
            assert w.ens("accept", "-e", other.id, "E-999", term="t2")[0] == 1
    elif kind == "startup":
        w.hc_edit(lambda s: s["terminals"][member].update(
            records={"startup/update": {"state": "blocked", "updated_at": NOW}}))
    elif kind == "orphan":
        w.hc_edit(lambda s: s["terminals"]["t2"].update(state="finished", finished_ms=NOW * 1000))
    elif kind == "return":
        for _ in range(2):
            w.ok("read", "-e", other.id, term=member)
            w.ok("post", "-e", other.id, "--task", "E-1", "@conductor [done] ready", term=member)
            w.ok("return", "-e", other.id, "E-1", "needs work", term="t2")
        w.ok("read", "-e", other.id, term=member)
        w.ok("read", "-e", other.id, term="t2")
    elif kind == "unread":
        w.ok("read", "-e", other.id, term=member)
        w.ok("post", "-e", other.id, "@dev check", term="t2")
    elif kind == "duplicate":
        other.save_meta(dict(other.meta(), cwd=home.meta()["cwd"], created=ops.now()))
    before = {p.name: p.read_bytes() for p in other.path.iterdir() if p.is_file()}
    calls = len(w.hc()["calls"])
    monkeypatch.setattr(time, "time", lambda: NOW + 1800)
    watch.check(home, Hc(), time.time())
    notice, = reports(home)
    assert notice["agent"] == "场记" and notice["mentions"] == ["conductor"]
    assert summary in notice["text"] and other.id in notice["text"]
    assert notice["text"].count("\n- ") == 1
    assert "since " in notice["text"] and "ens survey -e " in notice["text"]
    if member:
        assert f"/dev ({member})" in notice["text"]
    assert {p.name: p.read_bytes() for p in other.path.iterdir() if p.is_file()} == before
    assert all(c["argv"][0] == "get" for c in w.hc()["calls"][calls:])
    watch.check(store.Ensemble(home.path), Hc(), NOW + 2700)
    assert reports(home) == [notice]


def test_quiet_off_own_conductor_interval_and_status(w, setup_watch, monkeypatch):
    home, other = setup_watch
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "60")
    for _ in range(3):
        assert w.ens("accept", "-e", home.id, "E-999")[0] == 1
    watch.check(home, Hc(), NOW)
    assert reports(home) == []
    assert "已开启" in w.ok("status", "-e", home.id)
    assert ops.now() in w.ok("watch", "status", "-e", home.id)
    for _ in range(3):
        assert w.ens("accept", "-e", other.id, "E-999", term="t2")[0] == 1
    watch.check(home, Hc(), NOW + 59)
    assert reports(home) == []
    assert watch.state(home)["last_run"] == NOW
    w.ok("watch", "off", "-e", home.id)
    calls = len(w.hc()["calls"])
    watch.check(home, Hc(), NOW + 60)
    assert len(w.hc()["calls"]) == calls
    assert reports(home) == [] and watch.state(home)["last_run"] == NOW
    w.ok("watch", "on", "-e", home.id)
    watch.check(home, Hc(), NOW + 60)
    notice, = reports(home)
    assert f"{other.id}/conductor (t2)" in notice["text"] and home.id not in notice["text"]
    assert w.ens("watch", "off", "-e", home.id, term="t2")[0] == 1
    assert watch.state(home)["enabled"]


def test_failure_crosses_threshold_and_stays_reported_after_restart(w, setup_watch, monkeypatch):
    home, other = setup_watch
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "60")
    member = add_member(w, other)

    for count in (1, 2, 3):
        now = NOW + (count - 1) * 60
        monkeypatch.setattr(time, "time", lambda: now)
        assert w.ens("post", "-e", other.id, "@nobody check", term=member)[0] == 1
        assert f"post [unknown_mention] ×{count}" in w.ok("survey", "-e", other.id, "--since", "70m")
        watch.check(store.Ensemble(home.path), Hc(), now)
        assert len(reports(home)) == (1 if count == 3 else 0)

    notice, = reports(home)
    assert f"/dev ({member}) — post [unknown_mention] ×3" in notice["text"]
    watch.check(store.Ensemble(home.path), Hc(), NOW + 180)
    assert reports(home) == [notice]


def test_done_unread_is_surveyed_but_not_a_watch_failure(w, setup_watch, monkeypatch):
    home, other = setup_watch
    member = add_member(w, other)
    w.ok("post", "@dev update", "-e", other.id, term="t2")
    for _ in range(3):
        w.ok("read", "-e", other.id, term=member)
        w.ok("post", "@dev update", "-e", other.id, term="t2")
        assert w.ens("post", "-e", other.id, "@conductor [done] ready", term=member)[0] != 0
    report = __import__("ensemble.survey", fromlist=["collect"]).collect(
        other, 70 * 60, hc=Hc(), now=NOW)
    assert report["failures"] == []
    watch.check(home, Hc(), NOW)
    assert not reports(home)


@pytest.mark.parametrize("third_caller", [True, False])
def test_failure_from_different_callers(w, setup_watch, monkeypatch, third_caller):
    home, other = setup_watch
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "60")
    dev = add_member(w, other)
    writer = add_member(w, other, "writer")
    for term in ("t2", dev):
        assert w.ens("post", "-e", other.id, "@nobody check", term=term)[0] == 1
    watch.check(home, Hc(), NOW)
    assert not reports(home)

    assert w.ens("post", "-e", other.id, "@nobody check", term=writer if third_caller else dev)[0] == 1
    w.ok("dismiss", "writer", "--force", "-e", other.id, term="t2")
    watch.check(home, Hc(), NOW + 60)
    if not third_caller:
        assert not reports(home)
        return
    notice, = reports(home)
    assert "post [unknown_mention] ×3" in notice["text"]
    assert f"{other.id}/conductor (t2)" in notice["text"]
    assert f"{other.id}/dev ({dev})" in notice["text"]
    assert f"{other.id}/writer —" in notice["text"]


def test_failure_growth_clearing_and_restart(w, setup_watch, monkeypatch):
    home, other = setup_watch
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "60")

    def fail():
        assert w.ens("accept", "-e", other.id, "E-999", term="t2")[0] == 1

    for _ in range(3):
        fail()
    watch.check(home, Hc(), NOW)
    initial, = reports(home)
    monkeypatch.setattr(time, "time", lambda: NOW + 30)
    for _ in range(watch.FAILURE_GROWTH - 1):
        fail()
    watch.check(home, Hc(), NOW + 60)
    assert reports(home) == [initial]
    fail()
    watch.check(home, Hc(), NOW + 120)
    assert len(reports(home)) == 2 and "×3" in reports(home)[-1]["text"]
    watch.check(home, Hc(), NOW + 4201)
    assert len(reports(home)) == 2
    monkeypatch.setattr(time, "time", lambda: NOW + 4201)
    for _ in range(3):
        fail()
    watch.check(home, Hc(), NOW + 4261)
    assert len(reports(home)) == 3 and "×3" in reports(home)[-1]["text"]


def test_coalesces_and_recovers_post_if_stopped_before_saving(w, setup_watch):
    home, other = setup_watch
    w.hc_edit(lambda s: s["terminals"]["t2"].update(state="finished", finished_ms=NOW * 1000))
    for _ in range(3):
        assert w.ens("accept", "-e", other.id, "E-999", term="t2")[0] == 1
    before = watch.state(home)
    watch.check(home, Hc(), NOW)
    notice, = reports(home)
    assert notice["text"].count("\n- ") == 2 and notice["text"].count("ens survey") == 1
    home._write(watch.FILE, before)
    watch.check(store.Ensemble(home.path), Hc(), NOW + 900)
    assert reports(home) == [notice]
    watch.check(home, Hc(), NOW + watch.REMIND_AFTER)
    assert len(reports(home)) == 2
    assert "no live conductor" in reports(home)[-1]["text"]
    assert "unread mention" not in reports(home)[-1]["text"]


@pytest.mark.parametrize("kind", ["conductor_work", "return"])
def test_event_signals_count_only_what_is_new(w, setup_watch, monkeypatch, kind):
    home, other = setup_watch
    if kind == "return":
        add_member(w, other)

    def happen(when):
        monkeypatch.setattr(time, "time", lambda: when)
        if kind == "return":
            fields = {"task": "E-1"}
        else:
            fields = {"activity": when}
        ops._append(other, other.members(), "场记", "x", kind=kind, **fields)

    def check(when):
        monkeypatch.setattr(time, "time", lambda: when)
        watch.check(store.Ensemble(home.path), Hc(), when)
        return reports(home)

    days = 6 * 24 * 60 * 60
    happen(NOW - days)
    happen(NOW - days + 60)
    assert check(NOW) == []

    happen(NOW + 600)
    notice, = check(NOW + 900)
    summary = "E-1 returned ×1 (3 in total)" if kind == "return" else "worked without ens ×1 "
    assert summary in notice["text"] and "--since 70m`" in notice["text"]
    assert f"since {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(NOW + 600))}" in notice["text"]

    # 没有新的事件，隔多久都不再报
    for later in (1800, watch.REMIND_AFTER + 900, 3 * watch.REMIND_AFTER):
        assert check(NOW + later) == [notice]

    happen(NOW + 3 * watch.REMIND_AFTER + 60)
    _, second = check(NOW + 3 * watch.REMIND_AFTER + 900)
    assert ("returned ×1 (4 in total)" if kind == "return" else "worked without ens ×1 ") in second["text"]
    assert "--since 70m`" in second["text"]


def test_review_threshold_floor_restart_and_reset(w, setup_watch, monkeypatch):
    home, other = setup_watch
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "1")
    hc = Hc()
    due_at = NOW + 6 * 3600
    monkeypatch.setattr(time, "time", lambda: due_at - 60)
    for _ in range(39):
        w.ok("post", "-e", other.id, "Progress", term="t2")
    with other.lock():
        ops._append(other, other.members(), "Scribe", "Routine watch report", kind="watch", notify=[])
    watch.check(home, hc, due_at - 59)
    assert not reports(home)

    watch.check(home, hc, due_at)
    assert not reports(home)
    w.ok("post", "-e", other.id, "Progress", term="t2")
    watch.check(home, hc, due_at + 1)
    monkeypatch.setattr(time, "time", lambda: due_at + 2)
    notice, = reports(home)
    assert "只读审阅" in notice["text"]
    assert notice["mentions"] == ["conductor"]
    assert f"{other.id} | 目录 {other.meta()['cwd']} | 指挥程序 未知 | 40 条新帖" in notice["text"]
    assert "40 条新帖" in w.ok("watch", "status", "-e", home.id)
    assert "尚未审阅" in w.ok("watch", "status", "-e", home.id)
    watch.check(store.Ensemble(home.path), hc, due_at + 3599)
    assert reports(home) == [notice]
    assert w.ens("watch", "reviewed", "-e", home.id, term="t2")[0] == 1
    result = w.ok("watch", "reviewed", "-e", home.id, "--note", "report accepted")
    assert ops.now() in result and "report accepted" in result and "0 条新帖" in result
    assert "No ensembles have unreviewed activity" in w.ok("watch", "brief", "-e", home.id)
    w.ok("post", "-e", other.id, "New work", term="t2")
    watch.check(store.Ensemble(home.path), hc, due_at + 6 * 3600 + 2)
    assert reports(home) == [notice]
    assert "1 条新帖" in w.ok("watch", "status", "-e", home.id)


def test_review_brief_covers_open_and_newly_ended_ensembles(w, setup_watch, monkeypatch):
    home, other = setup_watch
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "1")
    monkeypatch.setattr(time, "time", lambda: NOW + 60)
    w.ok("post", "-e", other.id, "Still working", term="t2")
    w.hc_edit(lambda s: s["terminals"].update(t3={
        "address": "t3", "state": "live", "status": {"app": "codex"}, "labels": {}}))
    directory = w.tmp / "short"
    directory.mkdir()
    monkeypatch.chdir(directory)
    w.ok("new", "Short run", "--separate", term="t3")
    short, = (e for e in store.all_ensembles() if e.id not in (home.id, other.id))
    w.ok("end", "-e", short.id, term="t3")
    w.hc_edit(lambda s: s["terminals"].pop("t3"))
    initial = watch.state(home)
    hc = Hc()
    due_at = NOW + 6 * 3600
    watch.check(home, hc, due_at - 1)
    assert not reports(home)
    watch.check(home, hc, due_at)
    notice, = reports(home)
    assert short.id in notice["text"] and other.id in notice["text"]
    assert "指挥程序 codex | 0 条新帖" in notice["text"]
    assert "1 场在统计期间开场并结束" in w.ok("watch", "status", "-e", home.id)

    monkeypatch.setattr(time, "time", lambda: due_at)
    output = w.ok("watch", "-e", home.id, "brief")
    for entry in (other, short):
        assert entry.id in output and str(entry.path) in output and entry.meta()["cwd"] in output
    assert watch._review_time(NOW) in output and watch._review_time(due_at) in output
    for text in ("board #1 through #1", "conductor program codex", "started and ended in this window",
                 "ens status --read-only -e", "hc get", "hc read", "hc ls", "hc send", "hc keys", "hc kill",
                 "command not found: ens", "sandbox denial", "~/.codex/sessions/", "~/.claude/projects/",
                 "accepted work", "already fixed", "confidence", str(home.path / "survey-")):
        assert text in output
    before = {p.name: p.read_bytes() for p in other.path.iterdir() if p.is_file()}
    w.ok("status", "--read-only", "-e", other.id, term="t2")
    assert {p.name: p.read_bytes() for p in other.path.iterdir() if p.is_file()} == before

    # The delivery process can stop after posting, before it saves watch.json.
    home._write(watch.FILE, initial)
    watch.check(store.Ensemble(home.path), hc, due_at + 1)
    assert reports(home) == [notice]
    assert watch.state(home)["last_review_due"] == due_at
    watch.check(home, hc, NOW + watch.RECENTLY_ENDED + 61)
    assert reports(home) == [notice]
    assert w.ens("watch", "brief", "-e", home.id, term="t2")[0] == 1


def test_running_delivery_reports_only_to_its_conductor_then_exits(w, setup_watch):
    home, other = setup_watch
    w.hc_edit(lambda s: s["terminals"]["t2"].update(state="finished"))
    w.set_status("t1", "idle")
    env = dict(os.environ, ENSEMBLE_TICK="0.05", HC_TERMINAL_ID="t1")
    cmd = [sys.executable, "-m", "ensemble", "deliver", "-e", home.id]
    with subprocess.Popen(cmd, env=env) as proc:
        try:
            assert wait_for(lambda: w.calls("send"))
            notice, = reports(home)
            sent, = w.calls("send")
            assert sent["argv"][-2] == "t1" and f"#{notice['seq']}" in sent["argv"][-1]
            assert reports(other) == []
            assert "[watch]" in w.ok("read", "-e", home.id)
            w.ok("end", "-e", home.id)
            assert proc.wait(timeout=10) == 0
            assert not (home.path / "delivery.pid").exists()
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


def test_accepting_the_review_task_records_the_review(w, setup_watch, monkeypatch):
    """#1681 and #1694: the conductor accepted the survey but did not run `ens watch reviewed`,
    so the next review counted the same posts again. Accepting the task does it now."""
    home, other = setup_watch
    for _ in range(3):
        w.ok("post", "-e", other.id, "Progress", term="t2")
    briefed_at = NOW + 60
    monkeypatch.setattr(time, "time", lambda: briefed_at)
    brief = w.ok("watch", "brief", "-e", home.id)
    report, = watch._survey_names(home, brief)
    # Posts written while the review runs are not in its window.
    w.ok("post", "-e", other.id, "Later work", term="t2")
    w.ok("add", "survey", "--agent", "codex", "-e", home.id, brief)
    member = home.members()["survey"]["terminal"]
    task = next(t for t in home.tasks()["tasks"] if t["id"] == home.members()["survey"]["task"])
    accepted_at = NOW + 600
    monkeypatch.setattr(time, "time", lambda: accepted_at)
    w.ok("read", "-e", home.id, term=member)
    w.ok("post", "-e", home.id, "--task", task["id"], "@conductor [done] report saved", "--all-verified", term=member)
    out = w.ok("accept", "-e", home.id, task["id"])
    assert "已记为审阅过" in out and watch._review_time(briefed_at) in out
    review = watch.state(home)["review"]
    assert review["since"] == briefed_at and review["reviewed_at"] == accepted_at
    assert review["note"] == f"ens accept {task['id']}"
    assert watch.state(home)["briefs"] == {}
    status = w.ok("watch", "status", "-e", home.id)
    assert "1 条新帖" in status and f"- {other.id} 有 1 条新帖" in status
    assert "已记为审阅过" in home.posts()[-1]["text"]


def test_accepting_an_ordinary_task_leaves_the_review_alone(w, setup_watch, monkeypatch):
    home, other = setup_watch
    w.ok("post", "-e", other.id, "Progress", term="t2")
    w.ok("watch", "brief", "-e", home.id)
    before = watch.state(home)["review"]
    w.ok("add", "dev", "--agent", "codex", "-e", home.id, "Fix a bug")
    member = home.members()["dev"]["terminal"]
    w.ok("read", "-e", home.id, term=member)
    w.ok("post", "-e", home.id, "--task", "E-1", "@conductor [done] ready", "--all-verified", term=member)
    out = w.ok("accept", "-e", home.id, "E-1")
    assert "审阅过" not in out
    assert watch.state(home)["review"] == before
    assert "1 条新帖" in w.ok("watch", "status", "-e", home.id)


def test_unread_mention_waits_until_the_member_turn_is_over(w, setup_watch, monkeypatch):
    """#2129 and #2313: both members were still working and read the mention before their [done]."""
    home, other = setup_watch
    member = add_member(w, other)
    w.ok("read", "-e", other.id, term=member)
    w.ok("post", "-e", other.id, "@dev the user said something", term="t2")
    w.set_status(member, "working")
    monkeypatch.setattr(time, "time", lambda: NOW + 1800)
    watch.check(home, Hc(), time.time())
    assert not reports(home)
    assert "unread_mentions" not in json.dumps(watch.state(home).get("reported", {}))
    w.set_status(member, "idle")
    monkeypatch.setenv("ENSEMBLE_WATCH_INTERVAL", "1")
    watch.check(home, Hc(), NOW + 1802)
    notice, = reports(home)
    assert "unread mention" in notice["text"] and f"{other.id}/dev" in notice["text"]


def test_a_later_task_that_cites_the_report_is_not_the_review(w, setup_watch, monkeypatch):
    """E-205: accepting E-203, whose brief cited the survey report path, marked the watch reviewed.
    Only the task given the brief from `ens watch brief` counts."""
    home, other = setup_watch
    w.ok("post", "-e", other.id, "Progress", term="t2")
    briefed_at = NOW + 60
    monkeypatch.setattr(time, "time", lambda: briefed_at)
    brief = w.ok("watch", "brief", "-e", home.id)
    report, = watch._survey_names(home, brief)
    w.ok("add", "survey", "--agent", "codex", "-e", home.id, brief)
    w.ok("add", "fixer", "--agent", "codex", "-e", home.id,
         f"Goal: cut scribe posts found by the review in {home.path / report} (read findings 1 and 2).")
    before = watch.state(home).get("review")
    monkeypatch.setattr(time, "time", lambda: NOW + 300)
    fixer = home.members()["fixer"]
    w.ok("read", "-e", home.id, term=fixer["terminal"])
    w.ok("post", "-e", home.id, "--task", fixer["task"], "@conductor [done] fixed", "--all-verified", term=fixer["terminal"])
    out = w.ok("accept", "-e", home.id, fixer["task"])
    assert "审阅过" not in out and watch.state(home).get("review") == before
    assert report in watch.state(home)["briefs"]
    # The review task itself still counts.
    monkeypatch.setattr(time, "time", lambda: NOW + 600)
    survey = home.members()["survey"]
    w.ok("read", "-e", home.id, term=survey["terminal"])
    w.ok("post", "-e", home.id, "--task", survey["task"], "@conductor [done] saved", "--all-verified", term=survey["terminal"])
    assert "已记为审阅过" in w.ok("accept", "-e", home.id, survey["task"])
    assert watch.state(home)["review"]["since"] == briefed_at
