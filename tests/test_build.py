"""ens 重装之后：投递进程换到新版本、指挥收到说明改动的提醒、用量记录保留整场。"""
import json
import os
import signal
import subprocess
import sys
import time

from ensemble import build, delivery, store, usage
from ensemble.hc import Hc

from test_delivery import _alive, _kill_delivery, wait_for


def _exists(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _kill_grandchild(pid):
    """交班后的投递进程不是测试进程的子进程，_kill_delivery 认不出它。"""
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    if not wait_for(lambda: not _exists(pid), timeout=5):
        os.kill(pid, signal.SIGKILL)


def _fake_delivery(w, build_id=None):
    """一个活着的进程顶替投递进程；build_id 给出时写一份它的 delivery.json。"""
    proc = subprocess.Popen(["sleep", "60"])
    (w.dir / "delivery.pid").write_text(str(proc.pid))
    if build_id is not None:
        (w.dir / build.STATE).write_text(json.dumps({"pid": proc.pid, "build": build_id, "started": 0}))
    return proc


# Q-2 那种撤回只针对「不做的部分」生成的问题 ---------------------------------------


def test_scope_change_withdraws_only_the_left_out_question(w):
    w.start()
    w.ok("ask", "用哪个方案？", "--option", "甲", "--option", "乙")
    w.ok("scope", "--request", "做 x", "--done-when", "测试通过", "--left-out", "不做 y")
    left_out_q = w.board()[-1]["scope"]["left_out_q"]
    w.ok("scope", "--request", "做 x，补一句", "--done-when", "测试通过", "--left-out", "nothing")
    withdrawn = [p["q"] for p in w.board() if p.get("kind") == "withdraw"]
    assert withdrawn == [left_out_q] and "Q-1" not in withdrawn
    assert "Q-1" in w.ok("questions")


# 投递进程的版本 ---------------------------------------------------------------


def test_status_reports_a_delivery_process_without_a_build_record(w):
    w.start()
    proc = _fake_delivery(w)
    try:
        out = w.ok("status")
        assert f"进程号 {proc.pid}" in out and "还不记录版本" in out
        assert f"ens deliver --restart -e {w.dir.name}" in out
    finally:
        proc.kill()
        proc.wait()


def test_status_compares_the_running_build_with_the_installed_one(w):
    w.start()
    proc = _fake_delivery(w, "0ld0ld0ld0ld")
    try:
        out = w.ok("status")
        assert "跑的是旧版 ens（0ld0ld0ld0ld，已装的是 " + build.current() in out
        (w.dir / build.STATE).write_text(json.dumps({"pid": proc.pid, "build": build.current()}))
        assert "旧版" not in w.ok("status")
    finally:
        proc.kill()
        proc.wait()


def test_conductor_commands_print_the_stale_line_at_most_once_an_hour(w, monkeypatch):
    w.start()
    w.add("dev")
    dev = w.members()["dev"]["terminal"]
    proc = _fake_delivery(w, "0ld0ld0ld0ld")
    try:
        assert "旧版" not in w.ens("tasks", term=dev)[2]  # 成员的命令不提示
        first = w.ens("tasks")[2]
        assert first.startswith("ens: 投递进程") and "ens deliver --restart" in first
        assert "旧版" not in w.ens("read")[2]
        marker = w.dir / build.NOTICE_FILE
        past = time.time() - build.NOTICE_EVERY - 1
        os.utime(marker, (past, past))
        assert "旧版" in w.ens("read")[2]
    finally:
        proc.kill()
        proc.wait()


def test_check_build_keeps_running_and_logs_once_when_the_new_build_cannot_start(w, monkeypatch, capsys):
    w.start()
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    monkeypatch.setattr(build, "current", lambda: "new000000000")
    calls = []

    def broken(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", "ModuleNotFoundError: No module named 'ensemble'\n")

    monkeypatch.setattr(delivery.subprocess, "run", broken)
    capsys.readouterr()
    assert d.check_build("old000000000") is False
    assert d.check_build("old000000000") is False
    out = capsys.readouterr().out
    assert out.count("运行 --version 失败") == 1 and "ModuleNotFoundError" in out
    assert calls and calls[0][-1] == "--version"
    assert d.check_build("new000000000") is False  # 版本没变：不试


def test_check_build_is_off_with_the_environment_variable(w, monkeypatch):
    w.start()
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    monkeypatch.setattr(build, "current", lambda: "new000000000")
    monkeypatch.setenv("ENSEMBLE_NO_AUTO_RESTART", "1")
    monkeypatch.setattr(delivery.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert d.check_build("old000000000") is False


def test_delivery_hands_over_to_the_new_build_and_keeps_pending_notices(w, monkeypatch, tmp_path):
    build_file = tmp_path / "build"
    build_file.write_text("aaaaaaaaaaaa")
    monkeypatch.setenv("ENSEMBLE_BUILD_FILE", str(build_file))
    monkeypatch.setenv("ENSEMBLE_BUILD_CHECK", "0.3")
    monkeypatch.setenv("ENSEMBLE_TICK", "0.05")
    monkeypatch.setenv("ENSEMBLE_WAIT_GRACE", "0")
    w.start()
    term = w.add("dev")
    w.set_status(term, "working")
    second = None
    try:
        w.ok("deliver", "--restart")
        assert wait_for(lambda: (build.running(store.Ensemble(w.dir)) or {}).get("build") == "aaaaaaaaaaaa")
        first = build.running(store.Ensemble(w.dir))["pid"]
        w.ok("post", "@dev 看一下 #1")  # dev 在忙，通知等着
        build_file.write_text("bbbbbbbbbbbb")
        assert wait_for(lambda: (build.running(store.Ensemble(w.dir)) or {}).get("build") == "bbbbbbbbbbbb")
        second = build.running(store.Ensemble(w.dir))["pid"]
        assert second != first and wait_for(lambda: not _alive(first))
        assert wait_for(lambda: (w.dir / "delivery.pid").exists() and int((w.dir / "delivery.pid").read_text()) == second)
        log = (w.dir / "delivery.log").read_text()
        assert "aaaaaaaaaaaa → bbbbbbbbbbbb" in log and f"进程号 {second}" in log
        assert not w.calls("send")
        w.set_status(term, "idle", turn=1)
        assert wait_for(lambda: any(term in c["argv"] for c in w.calls("send")))
        assert "旧版" not in w.ok("status")
    finally:
        _kill_delivery(w)
        if second:
            _kill_grandchild(second)


# 指挥说明 ---------------------------------------------------------------------


def test_guide_changes_prints_only_changed_sections(w, monkeypatch):
    out = w.ok("guide", "--changes")
    assert "没有你上次读的记录" in out and "## Finish" in out
    assert w.ok("guide", "--changes").strip() == "和你上次读的一样，没有改动。"
    text = build.guide_text()
    edited = text.replace("## Finish\n", "## Finish\n\nA new rule.\n").replace("## Language", "## Speech")
    monkeypatch.setattr(build, "guide_text", lambda: edited)
    out = w.ok("guide", "--changes")
    assert "A new rule." in out and "## Speech" in out and "已删掉的段落：## Language" in out
    assert "## Start an ensemble" not in out
    assert build.seen_guide("t1") == edited


def test_full_guide_is_remembered_per_terminal(w):
    w.ok("guide")
    assert build.seen_guide("t1") == build.guide_text()
    assert build.seen_guide("t9") is None


def _guide_notices(w):
    return [p for p in w.board() if p.get("kind") == "guide_changed"]


def test_scribe_tells_the_conductor_once_per_build_when_the_guide_changed(w, monkeypatch):
    w.start()
    e = store.Ensemble(w.dir)
    d = delivery.Delivery(e, Hc())
    build.remember_guide("t1", "## Old\nold text\n")
    d.check_guide({"build": "aaaaaaaaaaaa"}, "bbbbbbbbbbbb")
    d.check_guide({"build": "aaaaaaaaaaaa"}, "bbbbbbbbbbbb")
    notice, = _guide_notices(w)
    assert notice["mentions"] == ["conductor"] and "ens guide --changes" in notice["text"]
    assert "aaaaaaaaaaaa → bbbbbbbbbbbb" in notice["text"]
    d.check_guide({"build": "bbbbbbbbbbbb"}, "bbbbbbbbbbbb")  # 没换版本
    assert len(_guide_notices(w)) == 1
    w.ok("guide", "--changes")  # 指挥读过了
    d.check_guide({"build": "bbbbbbbbbbbb"}, "cccccccccccc")
    assert len(_guide_notices(w)) == 1


def test_a_changed_ticket_section_alone_triggers_the_notice_and_carries_the_rules(w, monkeypatch):
    from ensemble import tickets

    w.start()
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    build.remember_guide("t1", build.guide_text())  # the conductor read the shared text, no ticket section yet
    d.check_guide({"build": "aaaaaaaaaaaa"}, "bbbbbbbbbbbb")
    assert not _guide_notices(w)  # nothing changed, no ticket system
    monkeypatch.setattr(tickets, "guidance_for", lambda e: "## Ticket system\n\nOnly you write ticket state.\n")
    d.check_guide({"build": "aaaaaaaaaaaa"}, "cccccccccccc")
    notice, = _guide_notices(w)
    assert "ens guide --changes" in notice["text"] and "只有你写" in notice["text"] and "ens ask" in notice["text"]
    monkeypatch.setattr(tickets, "guidance_for", lambda e: "")
    build.remember_guide("t1", build.guide_text() + "\n## Ticket system\n\nOnly you write ticket state.\n")
    monkeypatch.setattr(tickets, "guidance_for", lambda e: "## Ticket system\n\nOnly you write ticket state.\n")
    d.check_guide({"build": "cccccccccccc"}, "dddddddddddd")  # read since: no new notice
    assert len(_guide_notices(w)) == 1


def test_no_guide_notice_for_a_new_ensemble_without_a_build_record(w, monkeypatch):
    w.start()
    d = delivery.Delivery(store.Ensemble(w.dir), Hc())
    d.check_guide(None, "bbbbbbbbbbbb")
    assert not _guide_notices(w)
    monkeypatch.setattr(delivery, "UNKNOWN_BUILD_AGE", -1)  # 这个功能之前就开着的合奏
    d.check_guide(None, "bbbbbbbbbbbb")
    assert len(_guide_notices(w)) == 1


# 用量记录保留 -----------------------------------------------------------------


def test_usage_keeps_recent_files_and_caps_the_total(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "MAX_BYTES", 200)
    for i in range(12):
        usage._append(tmp_path, {"n": i, "pad": "x" * 150})
    assert [e["n"] for e in usage.entries(tmp_path)] == list(range(12))
    assert len(usage.rotated(tmp_path)) == 11
    monkeypatch.setattr(usage, "CAP_BYTES", 1000)
    usage._append(tmp_path, {"n": 12, "pad": "x" * 150})
    kept = [e["n"] for e in usage.entries(tmp_path)]
    assert kept == list(range(13 - len(kept), 13)) and 4 <= len(kept) <= 6
    assert sum(p.stat().st_size for p in usage.rotated(tmp_path)) <= 1000


# ens add 用过的名字 -----------------------------------------------------------


def test_add_uses_the_first_free_name_and_keeps_a_stdin_brief(w):
    w.start()
    w.add("tune")
    brief = "A long brief\nsecond line\nthird line"
    code, out, err = w.ens("add", "tune", "--agent", "claude", "-", stdin=brief)
    assert code == 0, err
    first = out.splitlines()[0]
    assert first == "名字 tune 在这场合奏里用过了，这位成员以 tune2 入场"
    assert "tune2 已入场" in out
    members = w.members()
    assert "tune2" in members and not members["tune2"]["dismissed"]
    task = w.tasks()[members["tune2"]["task"]]
    assert task["owner"] == "tune2"
    post = next(p for p in w.board() if p.get("kind") == "brief" and p["seq"] == task["brief_seq"])
    assert post["text"].startswith("@tune2 A long brief") and "third line" in post["text"]
    run = w.calls("run")[-1]
    assert any("tune2" in a for a in run["argv"])
    # 第二次撞名得到 tune3；要 tune2 也一样
    code, out, _ = w.ens("add", "tune2", "--agent", "claude", "实现 z")
    assert code == 0 and out.splitlines()[0] == "名字 tune2 在这场合奏里用过了，这位成员以 tune3 入场"
    assert "tune3" in w.members()


def test_add_renames_after_a_dismissed_member(w):
    w.start()
    w.add("dev")
    w.ok("dismiss", "dev", "--force")
    code, out, err = w.ens("add", "dev", "--agent", "claude", "实现 y")
    assert code == 0, err
    assert out.splitlines()[0].endswith("以 dev2 入场")
    assert w.members()["dev"]["dismissed"] and "dev2" in w.members()


def test_add_exact_name_refuses_a_used_name(w):
    w.start()
    w.add("dev")
    w.add("dev2")
    code, _, err = w.ens("add", "dev", "--agent", "claude", "--exact-name", "实现 y")
    assert code == 1 and "比如 dev3" in err
    assert set(w.members()) == {"conductor", "dev", "dev2"}


def test_add_still_refuses_invalid_names(w):
    w.start()
    code, _, err = w.ens("add", "Bad Name", "--agent", "claude", "实现 y")
    assert code == 1 and "不合规" in err


def test_member_name_limit_matches_the_terminal_name_limit(w):
    from ensemble import ops

    assert ops.NAME_MAX + len("ens-0000-") == ops.TERMINAL_NAME_LIMIT == 32
    w.start()
    longest = "a" * ops.NAME_MAX
    w.add(longest)
    assert w.calls("run")[-1]["argv"] and len(f"ens-{w.dir.name[-4:]}-{longest}") == 32
    too_long = "level-end-disconnect-fix"  # 24 characters: the terminal name would be 33
    code, _, err = w.ens("add", too_long, "--agent", "claude", "实现 y")
    assert code == 1 and "上限是 23" in err and "level-end-disconnect-fi" in err
    assert too_long not in w.members() and len(w.calls("run")) == 1  # nothing was created
