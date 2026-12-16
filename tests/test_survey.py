import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from ensemble import ops, usage
from ensemble.hc import Hc, HcError
from ensemble.messages import msg
from ensemble.store import Ensemble, EnsembleError, find


def test_survey_uses_environment_or_explicit_ensemble_language(w, monkeypatch):
    monkeypatch.delenv("ENSEMBLE_LANG")
    monkeypatch.setenv("LC_ALL", "zh_CN.UTF-8")
    assert w.ok("survey", term=None) == "没有发现卡点。\n"
    w.ok("new", "中文合奏", "--lang", "zh")
    assert w.ens("quip", "title", "/private/caption")[0] == 1
    assert w.ok("survey").startswith("失败的命令\n")
    monkeypatch.setenv("ENSEMBLE_LANG", "en")
    monkeypatch.setenv("ENSEMBLE_ID", w.dir.name)
    assert w.ok("survey").startswith("Failed commands\n")
    assert w.ok("survey", "-e", w.dir.name).startswith("失败的命令\n")
    assert json.loads(w.ok("survey", "--json")) == json.loads(w.ok("survey", "-e", w.dir.name, "--json"))


def test_open_ensemble_without_conductor_takes_priority(w, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(usage.time, "time", lambda: now)
    w.start()
    dev = w.add("dev")
    assert "指挥的终端已离场" not in w.ok("post", "@conductor first", term=dev)
    monkeypatch.setattr(ops, "now", lambda: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3600)))
    w.ok("post", "@dev instructions")
    w.ok("post", "@conductor needs review", term=dev)
    assert "ens end --user" not in w.ok("status")
    w.hc_edit(lambda s: s["terminals"]["t1"].update(state="finished", finished_ms=(now - 2400) * 1000))

    status = w.ok("status", "-e", w.dir.name, term=None)
    assert "这场合奏没有指挥，1 位成员仍在场" in status
    assert "ens new" in status and f"ens end --user --dismiss-all -e {w.dir.name}" in status
    assert status.index("conductor") < status.index("这场合奏没有指挥")
    out = w.ok("survey", "-e", w.dir.name, term=None)
    assert out.startswith("仍在进行但没有指挥的合奏\n")
    assert "40 分钟前" in out and f"ens end --user --dismiss-all -e {w.dir.name}" in out
    report = json.loads(w.ok("survey", "--json"))
    assert report["without_conductor"] == [{"ensemble": w.dir.name, "members_present": 1, "age_seconds": 2400,
                                           "directory": str(w.workdir.resolve())}]
    assert {p["member"] for p in report["unread_mentions"]} == {"dev"}
    assert json.loads(w.ok("survey", "--json", "--since", "10m"))["without_conductor"] == report["without_conductor"]
    w.ok("end", "--user", "--dismiss-all", "-e", w.dir.name, term=None)
    assert json.loads(w.ok("survey", "--json"))["without_conductor"] == []


def test_cli_journal_keeps_option_names_and_safe_error_lines(w):
    w.ok("new", "private ensemble title", "--request", "-", "--done-when", "private result",
         "--left-out=private omitted item", stdin="private request from stdin")
    member = w.add("maker", brief="private brief")
    assert w.ens("post", "@private_recipient private body", term=member)[0] == 1
    assert w.ens("post", "-", stdin="@private_stdin_recipient private stdin body", term=member)[0] == 1
    assert w.ens("post", "--task", "private task value", "--", "--private-post-text", term=member)[0] == 1
    assert w.ens("read", "-e" + w.dir.name, "--since", "private invalid number", term=None)[0] == 2
    assert w.ens("read", "--help", term=None)[0] == 0
    assert w.ens("private-command", term=None)[0] == 2

    lines = (w.dir / usage.FILE).read_text()
    assert "private" not in lines
    entries = [json.loads(line) for line in lines.splitlines()]
    assert [entry["command"] for entry in entries] == ["new", "add", "post", "post", "post", "read"]
    assert entries[0]["options"] == ["--done-when", "--left-out", "--request"]
    assert entries[0]["caller"] == entries[0]["role"] == "conductor"
    assert entries[2]["caller"] == "maker" and entries[2]["role"] == "member"
    assert entries[2]["error"] == entries[3]["error"] == "unknown_mention"
    assert "\n" not in entries[2]["error_line"] and "…" in entries[2]["error_line"]
    assert entries[4]["options"] == ["--task"]
    assert entries[5]["options"] == ["--since", "-e"] and entries[5]["exit_code"] == 2
    assert all(entry["ensemble"] == w.dir.name and entry["duration_ms"] >= 0 for entry in entries)
    root_entries = list(usage.entries(w.root))
    assert [(entry["command"], entry["exit_code"], entry["caller"]) for entry in root_entries] == [
        ("read", 0, "outside"), (None, 2, "outside")
    ]


def test_journal_failure_does_not_change_cli_result(w):
    w.root.write_text("not a directory")
    assert w.ens("--help", term=None)[0] == 0
    assert w.ens("read", term=None)[0] == 1


def test_refused_add_records_its_error_instead_of_the_duration_template(w, monkeypatch):
    w.ok("new", "Launch test", "--lang", "en")

    def fail_run(*args, **kwargs):
        raise HcError("spawn_failed", "private details", 1)

    monkeypatch.setattr(Hc, "run", fail_run)
    code, _, err = w.ens("add", "maker", "--agent", "claude", "test brief")
    assert code == 1 and "Could not start maker: private details" in err
    failure, = [entry for entry in usage.entries(w.dir) if entry["command"] == "add"]
    assert (failure["error"], failure["error_line"]) == ("launch_failed", "Could not start …: …")


def test_keyless_error_matches_only_error_templates():
    assert usage.error_details(EnsembleError("5 秒"), None) == ("EnsembleError", "EnsembleError")
    assert usage.error_details(EnsembleError("现在开不了场：\n- private"), None) == (
        "preflight_blocked", "现在开不了场：",
    )


def test_wait_timeouts_stay_out_of_failure_sections(w):
    w.start()
    member = w.add("maker")
    w.ok("read", term=member)
    assert w.ens("wait", "--timeout", "0", term=member)[0] == 2
    assert w.ens("wait", "--done", "--timeout", "0", term=member)[0] == 2
    assert w.ens("wait", "--timeout", "0", "--follow", term=member)[0] == 0
    assert w.ens("wait", "--timeout", "0", term=None, env={"ENSEMBLE_ID": w.dir.name})[0] == 1
    for _ in range(2):
        assert w.ens("wait", "--timeout", "bad", term=member)[0] == 2
    w.ok("questions")
    w.ok("read", term=member)
    subprocess.run(["git", "init", "-q"], check=True)
    assert w.ens("land", "maker")[0] == 1

    waits = [entry for entry in usage.entries(w.dir) if entry["command"] == "wait"]
    assert [entry.get("outcome") for entry in waits] == ["wait_timeout", "wait_timeout", None, None, None, None]
    assert all("error" not in entry for entry in waits[:2])
    legacy = dict(waits[0], error="NonzeroExit", error_line="NonzeroExit")
    del legacy["outcome"]
    usage._append(w.dir, legacy)

    report = json.loads(w.ok("survey", "--json"))
    assert {(row["command"], row["error"]): row["count"] for row in report["failures"]} == {
        ("wait", "ArgumentError"): 2, ("wait", "wait_member"): 1, ("land", "no_worktree"): 1,
    }
    repeated, = report["repeated_failures"]
    assert repeated["command"] == "wait" and repeated["errors"] == {"ArgumentError": 2}
    assert "NonzeroExit" not in w.ok("survey")


def test_signaled_follow_wait_stays_out_of_failure_sections(w):
    w.start()
    command = [sys.executable, "-m", "ensemble.cli", "wait", "--follow"]
    env = {**os.environ, "HC_TERMINAL_ID": "t1", "PYTHONPATH": os.pathsep.join(sys.path)}
    process = subprocess.Popen(command, env=env)
    try:
        for _ in range(100):
            if w.members()["conductor"].get("waiter") == process.pid:
                break
            time.sleep(0.05)
        else:
            pytest.fail("wait did not register")
        process.terminate()
        assert process.wait(timeout=5) == 128 + signal.SIGTERM
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert "waiter" not in w.members()["conductor"]
    entry, = [entry for entry in usage.entries(w.dir) if entry["command"] == "wait"]
    assert entry.pop("outcome") == "wait_signal" and "error" not in entry
    entry.update(error="NonzeroExit", error_line="NonzeroExit")
    usage._append(w.dir, entry)
    report = json.loads(w.ok("survey", "--json"))
    assert report["failures"] == report["repeated_failures"] == []


def test_quip_refusal_records_rules_without_repeating_or_leaking_text(w):
    w.start("PrivateTitle")
    for _ in range(2):
        assert w.ens("quip", "title", "PrivateTitle")[0] == 1
    assert w.ens("quip", "-", stdin="title\t/secret/path\ncover\tprivate@sender")[0] == 1
    log = (w.dir / usage.FILE).read_text()
    assert all(secret not in log for secret in ("PrivateTitle", "secret", "private@sender"))
    entries = [entry for entry in usage.entries(w.dir) if entry["command"] == "quip"]
    assert [(entry["error"], entry["error_line"]) for entry in entries] == [
        ("quip_refused", "name"), ("quip_refused", "name"), ("quip_refused", "email, path")
    ]
    report = json.loads(w.ok("survey", "--json"))
    assert [(row["error_line"], row["count"]) for row in report["failures"]] == [("name", 2), ("email, path", 1)]
    assert report["repeated_failures"] == []


def test_separate_new_and_guard_route_to_their_ensembles(w):
    w.start()
    first = w.dir
    w.ok("new", "another", "--separate", env={"ENSEMBLE_ID": first.name})
    second, = [path for path in w.root.iterdir()
               if path != first and (path / "ensemble.json").exists()]
    opened, = list(usage.entries(second))
    assert opened["ensemble"] == second.name and opened["command"] == "new"

    hook = {"tool_name": "Write", "tool_input": {"file_path": str(w.workdir / "private-file")}}
    # The guard resolves the live roster itself and can run from a shim whose
    # ENSEMBLE_ID differs. Its journal stays with the roster it actually used.
    guarded = find(None, "t1")
    other = second if guarded.id == first.name else first
    w.ok("task", "Check the edit guard", "-e", guarded.id)
    assert w.ens("guard", stdin=json.dumps(hook), env={"ENSEMBLE_ID": other.name})[0] == 2
    denial, = [row for row in usage.entries(guarded.path) if row["command"] == "guard"]
    assert denial["error"] == "guard_deny" and "private-file" not in denial["error_line"]


def test_concurrent_cli_writers_and_rotation(w, monkeypatch):
    w.start()
    env = dict(os.environ, HC_TERMINAL_ID="t1", ENSEMBLE_USAGE_LOCK_WAIT="5")  # 并行跑测试时机器忙，等锁久一些
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: subprocess.run(
            [sys.executable, "-m", "ensemble", "tasks"], env=env, capture_output=True, check=True
        ), range(24)))
    entries = list(usage.entries(w.dir))
    assert len(results) == 24 and len(entries) == 25
    assert sum(entry["command"] == "tasks" and entry["exit_code"] == 0 for entry in entries) == 24
    assert [entry["time"] for entry in entries] == sorted(entry["time"] for entry in entries)

    # Make each subsequent record rotate the journal. Every rotated file is kept and read.
    monkeypatch.setattr(usage, "MAX_BYTES", 300)
    w.ok("tasks")
    w.ok("tasks")
    w.ok("tasks")
    assert len(list(usage.entries(w.dir))) == 28
    assert (w.dir / usage.FILE).stat().st_size <= 300
    assert (w.dir / (usage.FILE + ".1")).stat().st_size <= 300
    assert [p.name for p in usage.rotated(w.dir)] == [f"{usage.FILE}.{n}" for n in (1, 2, 3)]

    # Once the kept files are old and large enough, the oldest go.
    monkeypatch.setattr(usage, "KEEP_BYTES", 1)
    monkeypatch.setattr(usage, "KEEP_SECONDS", 0)
    w.ok("tasks")
    assert [p.name for p in usage.rotated(w.dir)] == [f"{usage.FILE}.1"]
    assert len(list(usage.entries(w.dir))) == 2


def test_survey_counts_both_files_after_a_long_invocation_crosses_rotation(w, monkeypatch):
    now = time.time()
    monkeypatch.setattr(usage.time, "time", lambda: now)
    w.start()
    monkeypatch.setattr(usage, "MAX_BYTES", 512)
    slow = usage.Invocation("t1")
    slow.identify(Ensemble(w.dir))
    slow.command = "accept"
    now += 120
    assert w.ens("accept", "E-999")[0] == 1
    now += 1
    slow.finish(1, EnsembleError(msg("no_task", "E-999")))

    rotated = [json.loads(line) for line in (w.dir / (usage.FILE + ".1")).read_text().splitlines()]
    active = [json.loads(line) for line in (w.dir / usage.FILE).read_text().splitlines()]
    assert [entry["command"] for entry in rotated] == ["new", "accept"]
    assert [entry["command"] for entry in active] == ["accept"]
    assert max(entry["time"] for entry in rotated) < active[0]["time"]
    report = json.loads(w.ok("survey", "-e", w.dir.name, "--json", "--since", "1m"))
    failure, = report["failures"]
    assert (failure["command"], failure["error"], failure["count"]) == ("accept", "no_task", 2)


def test_survey_signals_and_time_filter(w, monkeypatch):
    now = time.time()
    monkeypatch.setattr(usage.time, "time", lambda: now)

    def at(seconds_ago):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - seconds_ago))
        monkeypatch.setattr(ops, "now", lambda: stamp)
        return stamp

    started = at(3600)
    w.start()
    e = Ensemble(w.dir)
    maker = w.add("maker", agent="codex")
    w.ok("post", "@conductor [done] ready", "--task", "E-1", term=maker)
    w.ok("return", "E-1", "needs work")
    w.ok("read", term=maker)
    w.ok("post", "@conductor [done] ready again", "--task", "E-1", term=maker)
    w.ok("return", "E-1", "needs more work")
    w.ok("read", term=maker)
    w.ok("post", "@conductor [done] third delivery", "--task", "E-1", term=maker)
    w.ok("read")  # The conductor saw the delivery and has not accepted or returned it.
    w.ok("post", "@maker please check", "--task", "E-1")
    for _ in range(2):
        assert w.ens("accept", "E-999")[0] == 1
    old = at(5400)
    monkeypatch.setattr(usage.time, "time", lambda: now - 5400)
    assert w.ens("read", term=None)[0] == 1
    monkeypatch.setattr(usage.time, "time", lambda: now)

    w.hc_edit(lambda st: st["terminals"][maker].update(
        state="live", status=None, turn=None,
        records={"startup/update": {"state": "blocked", "updated_at": started},
                 "approval": {"state": "blocked"}},
    ))
    other = w.root / "another"
    other.mkdir()
    other_ensemble = Ensemble(other)
    other_ensemble.save_meta({"id": "another", "created": old, "cwd": str(w.workdir), "ended": True})
    # The default surveys every ensemble and the root log, even from a member's shim.
    report = json.loads(w.ok("survey", "--json", "--since", "2h", term=maker, env={"ENSEMBLE_ID": e.id}))
    assert report["terminal_checks"] == "ok"
    assert report["repeated_failures"] == [{"ensemble": e.id, "caller": "conductor", "role": "conductor",
                                           "command": "accept", "options": [], "errors": {"no_task": 2}, "count": 2}]
    assert {row["command"]: row["count"] for row in report["failures"]} == {"accept": 2, "read": 1}
    assert report["returned_tasks"] == [{"ensemble": e.id, "task": "E-1", "count": 2}]
    assert report["unacted_done"][0]["task"] == "E-1"
    assert [row["member"] for row in report["unread_mentions"]] == ["maker"]
    assert report["startup_dialogs"][0]["dialog"] == "startup/update"
    assert report["startup_dialogs"][0]["age_seconds"] in (3600, 3601)
    assert report["missing_scope"] == []
    assert report["nearby_openings"][0]["ensembles"] == ["another", e.id]

    unavailable = {"ENSEMBLE_HC": str(w.tmp / "does-not-exist")}
    one = json.loads(w.ok("survey", "-e", e.id, "--json", "--since", "45m", env=unavailable))
    assert one["terminal_checks"] == "unavailable" and one["startup_dialogs"] == []
    assert [row["command"] for row in one["failures"]] == ["accept"]
    assert one["returned_tasks"] == one["nearby_openings"] == one["missing_scope"] == []
    assert one["unread_mentions"] == one["unacted_done"] == []
    assert json.loads(w.ok("survey", "--json", "--since", "45m"))["startup_dialogs"] == []
    assert "已跳过启动对话框检查" in w.ok("survey", "-e", e.id, env=unavailable)
    assert w.ens("survey", "--since", "0h")[0] == 2

    e.save_meta(dict(e.meta(), lang="en"))
    assert "Startup dialog checks skipped." in w.ok("survey", "-e", e.id, env=unavailable)


def test_survey_groups_openings_and_only_reports_missing_scope_for_open_ensembles(w, monkeypatch):
    now = time.time()
    monkeypatch.setattr(usage.time, "time", lambda: now)

    def add(ens_id, minutes_ago, *, ended=False):
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - minutes_ago * 60))
        path = w.root / ens_id
        path.mkdir(parents=True)
        Ensemble(path).save_meta({"created": stamp, "cwd": str(w.workdir), "ended": ended,
                                  "scope": {} if ens_id.startswith("no-scope") else {"request": "Test"}})
        return stamp

    add("old", 240, ended=True)
    add("no-scope-ended", 230, ended=True)
    add("no-scope-open", 120)
    first = add("first", 55)
    add("second", 45)
    add("third", 35)
    add("fourth", 25)
    last = add("last", 15)
    expected = {"directory": str(w.workdir), "count": 5, "first_started": first, "last_started": last,
                "ensembles": ["first", "second", "third", "fourth", "last"]}

    report = json.loads(w.ok("survey", "--since", "1h", "--json"))
    assert report["nearby_openings"] == [expected]
    assert report["missing_scope"] == [{"ensemble": "no-scope-open"}]
    assert json.loads(w.ok("survey", "-e", "first", "--since", "1h", "--json"))["nearby_openings"] == [expected]
    text = w.ok("survey", "--since", "1h")
    directory_line, = [line for line in text.splitlines() if line.startswith(f"  {w.workdir}")]
    assert f"×5 | {first} – {last} | first / second / third / fourth / last" in directory_line
    assert json.loads(w.ok("survey", "--since", "20m", "--json"))["nearby_openings"] == []


def test_survey_does_not_count_reuse_or_reopen_as_a_new_opening(w):
    w.start()
    e = Ensemble(w.dir)
    original = e.meta()["created"]
    w.ok("new", "reuse this ensemble")
    w.ok("end")
    w.ok("new", "reopen this ensemble")

    assert e.meta()["created"] == original
    assert any(post.get("kind") == "reopen" for post in e.posts())
    assert json.loads(w.ok("survey", "--since", "6h", "--json"))["nearby_openings"] == []
