"""指挥在两次 ens 命令之间读项目文件：从各程序的对话记录里数，过了界限场记提醒一次。"""
import json
import os
import time
from datetime import datetime, timezone

from ensemble import conductor_activity, conductor_reads as cr, context, delivery, store, survey, watch
from ensemble.hc import Hc


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def scope(tmp_path):
    ws = tmp_path / "proj"
    (ws / ".scratch" / "records").mkdir(parents=True)
    return ws, cr.Scope(str(ws), [str(ws / ".scratch" / "records"), str(ws / "handoff.md")])


def test_shell_reads_counts_project_reads_only(tmp_path):
    ws, sc = scope(tmp_path)
    assert cr.shell_reads("sed -n 1,80p app/core/dispatch.ts", sc) == ["app/core/dispatch.ts"]
    assert cr.shell_reads("rg -n foo app/ | head -5; cat README.md", sc) == ["app/", "README.md"]
    assert cr.shell_reads("rg -n TryFind", sc) == ["."]
    assert cr.shell_reads("git show HEAD:src/a.py && git log --oneline -3", sc) == ["HEAD:src/a.py"]
    # ens、hc、工单记录、交接说明、工作目录之外、图片都不算
    assert cr.shell_reads("ens read && hc read t1 | tail -3", sc) == []
    assert cr.shell_reads("cat .scratch/records/specs/30/spec.md", sc) == []
    assert cr.shell_reads(f"cat {ws}/handoff.md", sc) == []
    assert cr.shell_reads("cat ~/.agents/skills/ensemble/SKILL.md", sc) == []
    assert cr.shell_reads(f"cat {tmp_path}/other/file.py", sc) == []
    assert not sc.counts(str(ws / "shots" / "home.png"))
    assert sc.counts(str(ws / "app" / "x.mjs")) and sc.counts("app/x.mjs")


def test_reads_since_for_each_program(tmp_path):
    ws, sc = scope(tmp_path)
    t0 = 1_800_000_000
    since = t0 + 10

    claude = tmp_path / "c.jsonl"
    claude.write_text("\n".join(json.dumps(x) for x in [
        {"type": "assistant", "timestamp": iso(t0), "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": str(ws / "old.py")}}]}},
        {"type": "assistant", "timestamp": iso(t0 + 20), "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": str(ws / "a.py")}},
            {"type": "tool_use", "name": "Grep", "input": {"pattern": "x"}},
            {"type": "tool_use", "name": "Bash", "input": {"command": "ens read"}}]}},
        {"type": "assistant", "isSidechain": True, "timestamp": iso(t0 + 30), "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": str(ws / "b.py")}}]}},
    ]) + "\n")
    assert cr.reads_since("claude", claude, since, sc) == [str(ws / "a.py"), "."]

    codex = tmp_path / "rollout.jsonl"
    codex.write_text("\n".join(json.dumps(x) for x in [
        {"timestamp": iso(t0 + 20), "type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "exec",
            "input": "await eval(load('e'))(`rg -n 'Route' reference/methods | head -3; ens questions`)"}},
        {"timestamp": iso(t0 + 21), "type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "exec",
            "input": "text((await tools.exec_command({cmd:'sed -n 1,40p app/a.mjs',max_output_tokens:2000})))"}},
        {"timestamp": iso(t0 + 22), "type": "response_item", "payload": {
            "type": "function_call", "name": "exec_command", "arguments": json.dumps({"cmd": "cat docs/x.md"})}},
    ]) + "\n")
    assert cr.reads_since("codex", codex, since, sc) == ["reference/methods", "app/a.mjs", "docs/x.md"]

    conversations = tmp_path / "agy" / "conversations"
    conversations.mkdir(parents=True)
    db = conversations / "abc.db"
    db.write_bytes(b"")
    logs = tmp_path / "agy" / "brain" / "abc" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    (logs / "transcript_full.jsonl").write_text("\n".join(json.dumps(x) for x in [
        {"type": "PLANNER_RESPONSE", "created_at": iso(t0 + 20), "tool_calls": [
            {"name": "read_file", "args": {"Path": str(ws / "app" / "dispatch.ts")}},
            {"name": "read_file", "args": {"Path": str(ws / ".scratch" / "records" / "T-1.md")}},
            {"name": "run_command", "args": {"CommandLine": "rg -n x app/ && ens post hi"}}]},
    ]) + "\n")
    assert cr.reads_since("agy", db, since, sc) == [str(ws / "app" / "dispatch.ts"), "app/"]

    assert cr.reads_since("grok", claude, since, sc) == []
    assert cr.reads_since("claude", tmp_path / "missing.jsonl", since, sc) == []


def _setup(w, reads, when):
    """指挥（t1，claude）在 when 之后读了 reads 个项目文件；上次 ens 命令在 when。"""
    w.start()
    ens = store.Ensemble(w.dir)
    activity = w.dir / conductor_activity.FILE
    stamp = int(when * 1e9)
    activity.touch()
    os.utime(activity, ns=(stamp, stamp))
    transcript = w.tmp / "conductor.jsonl"
    with transcript.open("a") as f:
        for i in range(reads):
            f.write(json.dumps({"type": "assistant", "timestamp": iso(when + 1 + i), "message": {"content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": str(w.workdir / f"src{i}.py")}}]}}) + "\n")
    context.save(ens, {"members": {}, "conductor": {"path": str(transcript), "agent": "claude", "terminal": "t1"}})
    return ens, transcript


def research(w):
    return [p for p in w.board() if p.get("kind") == "conductor_research"]


def test_scribe_reminds_once_per_ens_command_and_waits_30_minutes(w):
    now = time.time()
    ens, transcript = _setup(w, 6, now - 120)
    d = delivery.Delivery(ens, Hc())
    d.check_conductor_research(now)
    post, = research(w)
    assert post["mentions"] == ["conductor"] and post["reads"] == 6
    assert "6 times" in post["text"] and "src0.py" in post["text"] and "--role look" in post["text"]
    d._next_research = 0
    d.check_conductor_research(now + 60)
    assert len(research(w)) == 1

    # 跑了一次 ens 命令，又读了 6 个：30 分钟内不提醒，过了才提醒；投递进程重启后也记得上次的时间
    later = now + 100
    stamp = int(later * 1e9)
    os.utime(w.dir / conductor_activity.FILE, ns=(stamp, stamp))
    with transcript.open("a") as f:
        for i in range(6):
            f.write(json.dumps({"type": "assistant", "timestamp": iso(later + 1 + i), "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": f"cat lib{i}.py"}}]}}) + "\n")
    restarted = delivery.Delivery(ens, Hc())
    restarted.check_conductor_research(now + 200)
    assert len(research(w)) == 1
    restarted._next_research = 0
    restarted._research_seen = None
    restarted.check_conductor_research(now + cr.COOLDOWN + 10)
    assert len(research(w)) == 2


def test_scribe_stays_quiet_below_the_line_and_during_a_wait(w):
    now = time.time()
    ens, _ = _setup(w, 5, now - 60)
    d = delivery.Delivery(ens, Hc())
    d.check_conductor_research(now)
    assert not research(w)

    w.monkeypatch.setenv("ENSEMBLE_CONDUCTOR_RESEARCH_READS", "3")
    d._next_research = 0
    d._research_seen = None
    with open(w.dir / conductor_activity.FILE, "rb") as held:
        import fcntl
        fcntl.flock(held, fcntl.LOCK_SH)  # 前台 ens wait
        d.check_conductor_research(now + 1)
    assert not research(w)
    d._next_research = 0
    d._research_seen = None
    d.check_conductor_research(now + 2)
    assert len(research(w)) == 1


def test_watch_counts_the_reminders(w):
    w.start()
    ens = store.Ensemble(w.dir)
    from ensemble import ops
    ops._append(ens, ens.members(), "场记", "@conductor x", kind="conductor_research", activity=1)
    ops._append(ens, ens.members(), "场记", "@conductor y", kind="conductor_work", activity=2)
    report = survey.collect(ens, None, hc=Hc(), now=time.time() + 5, watching="elsewhere")
    row, = report["conductor_hands_on"]
    assert (row["research"], row["work"], row["count"]) == (1, 1, 2)
    report["terminals"] = {ens.id: {"conductor": "t1"}}
    signal, = [s for s in watch._signals(report) if s[0][0] == "conductor_hands_on"]
    assert signal[1] == 2 and "read project files ×1" in signal[4] and "worked without ens ×1" in signal[4]


def test_conductor_texts_carry_the_quick_answer_rule(w):
    from importlib.resources import files
    guide = files("ensemble").joinpath("prompts/conductor.md").read_text()
    assert "Answer quickly from what you already have" in guide.split("## Start an ensemble")[0]
    assert "Investigate doubts yourself" not in guide
    w.start()
    out = w.ok("status", "--carry-over")
    assert "Answer quickly from what you already have" in out
