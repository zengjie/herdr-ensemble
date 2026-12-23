"""agy swarm（用户在 agy 指挥的对话里输入 /swarm）：场记认出它，不再为它误报，看板上写一行。"""
import json
import os
import subprocess
import time
from pathlib import Path

from ensemble import agyswarm, conductor_activity, context, delivery, guard, store
from ensemble.hc import Hc

CONVERSATION = "fab3cc09-188f-490e-a37f-bedff3ef7818"


def member(role="worker", mode="inherit", phase="RUNNING", killed=False, cid=None):
    return {"conversation_id": cid, "role": role, "phase": phase, "killed": killed, "workspace_mode": mode}


def make_swarm(w, members=None, conversation=CONVERSATION, *, age=0, agent="agy", posts=3):
    """让指挥成为 agy 指挥，并在 HOME 下放一个 swarm；所有文件的修改时间都是 age 秒以前。"""
    ens = store.Ensemble(w.dir)
    terminal = ens.members()["conductor"]["terminal"]
    agy = Path.home() / ".gemini" / "antigravity-cli"
    db = agy / "conversations" / f"{conversation}.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    ctx = context.load(ens)
    ctx["conductor"] = {"agent": agent, "path": str(db), "terminal": terminal}
    context.save(ens, ctx)
    folder = agy / "brain" / conversation / ".system_generated" / "swarm"
    folder.mkdir(parents=True)
    if members is None:
        members = {"coordinator": member("coordinator"), "art": member(mode="inherit"),
                   "engineer": member(mode="share"), "monitor": member(mode="inherit"),
                   "old": member(killed=True, phase="KILLED")}
    for name, m in members.items():
        m["conversation_id"] = f"c-{name}"
        (agy / "conversations" / f"c-{name}.db").write_text("x")
    (folder / "swarm.json").write_text(json.dumps({"version": 1, "swarm_id": conversation}))
    (folder / "members.json").write_text(json.dumps({"title": "评审迭代", "members": members}, ensure_ascii=False))
    (folder / "board.jsonl").write_text("".join(json.dumps({"seq": i + 1}) + "\n" for i in range(posts)))
    stamp = time.time() - age
    for path in [*folder.iterdir(), *(agy / "conversations").iterdir()]:
        os.utime(path, (stamp, stamp))
    return ens, agy, folder


def test_a_running_swarm_is_described_from_its_files(w):
    w.start()
    ens, agy, _ = make_swarm(w, age=600)
    now = time.time()
    os.utime(agy / "conversations" / "c-art.db", (now - 30, now - 30))  # art 刚写过对话库
    found = agyswarm.scan(ens)
    assert found == {"id": CONVERSATION, "title": "评审迭代", "members": 3, "working": 1, "posts": 3, "inherit": ["art"]}
    assert agyswarm.running(ens)


def test_a_swarm_that_stopped_or_is_not_the_conductors_does_not_count(w):
    w.start()
    ens, *_ = make_swarm(w, age=20 * 60)  # 所有文件 20 分钟没动
    assert agyswarm.scan(ens) is None


def test_no_swarm_without_running_members_or_for_other_programs(w, tmp_path):
    w.start()
    gone = {"coordinator": member("coordinator"), "art": member(killed=True, phase="KILLED")}
    ens, *_ = make_swarm(w, gone)
    assert agyswarm.scan(ens) is None


def test_a_claude_conductor_has_no_swarm(w):
    w.start()
    ens, *_ = make_swarm(w, agent="claude")
    assert agyswarm.scan(ens) is None


def test_unreadable_swarm_files_mean_no_swarm(w):
    w.start()
    ens, _, folder = make_swarm(w)
    assert agyswarm.running(ens)
    (folder / "members.json").write_text('{"members": [')
    assert agyswarm.scan(ens) is None
    (folder / "members.json").write_text('{"members": 3}')
    assert agyswarm.scan(ens) is None


def test_refresh_writes_the_summary_for_the_board_and_removes_it_when_the_swarm_stops(w):
    w.start()
    ens, _, folder = make_swarm(w)
    found = agyswarm.refresh(ens)
    assert json.loads((w.dir / agyswarm.FILE).read_text())["swarm"] == found
    (folder / "members.json").unlink()
    assert agyswarm.refresh(ens) is None and not (w.dir / agyswarm.FILE).exists()


def test_no_work_or_research_reminder_while_a_swarm_runs(w):
    w.start()
    parser = w.add("parser")
    ens, *_ = make_swarm(w)
    activity = w.dir / conductor_activity.FILE
    old = time.time_ns() - 900 * 10**9
    os.utime(activity, ns=(old, old))
    working = Hc().get("t1")
    d = delivery.Delivery(ens, Hc())
    d.check_conductor_work(0, working)
    d.check_conductor_work(700, working)
    assert not [p for p in w.board() if p.get("kind") == "conductor_work"]
    d.check_conductor_research(time.time())
    assert not [p for p in w.board() if p.get("kind") == "conductor_research"]


def test_the_work_reminder_still_fires_without_a_swarm(w):
    w.start()
    w.add("parser")
    ens, *_ = make_swarm(w, age=20 * 60)
    activity = w.dir / conductor_activity.FILE
    old = time.time_ns() - 900 * 10**9
    os.utime(activity, ns=(old, old))
    working = Hc().get("t1")
    d = delivery.Delivery(ens, Hc())
    d.check_conductor_work(0, working)
    d.check_conductor_work(700, working)
    assert [p for p in w.board() if p.get("kind") == "conductor_work"]


def test_the_unread_wake_up_says_the_conductor_coordinates_a_swarm(w):
    w.start()
    parser = w.add("parser")
    for _ in range(2):
        w.ok("post", "@conductor 看一下", term=parser)
    board = store.Ensemble(w.dir).board_path
    rows = [json.loads(line) for line in board.read_text().splitlines()]
    for row in rows:
        if row["agent"] == "parser":
            row["time"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 20 * 60))
    board.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    old = time.time_ns() - 40 * 60 * 10**9
    if (w.dir / conductor_activity.FILE).exists():
        os.utime(w.dir / conductor_activity.FILE, ns=(old, old))
    ens, *_ = make_swarm(w)
    delivery.Delivery(ens, Hc()).check_conductor_unread(time.time(), Hc().get("t1"))
    wake, = [p for p in w.board() if p.get("kind") == "conductor_unread"]
    assert "agy swarm" in wake["text"] and wake["mentions"] == ["conductor"]


def git(w, *args):
    return subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
                          cwd=w.workdir, check=True, capture_output=True, text=True).stdout


def test_swarm_edits_are_summed_up_once_every_ten_minutes_without_a_mention(w):
    git(w, "init", "-q", "-b", "main")
    (w.workdir / "a.css").write_text("a")
    git(w, "add", ".")
    git(w, "commit", "-qm", "init")
    w.start()
    w.add("dev", workspace="worktree")
    ens, *_ = make_swarm(w)
    guard.check(ens)  # 记下起点
    notes = lambda kind: [p for p in w.board() if p.get("kind") == kind]
    (w.workdir / "a.css").write_text("b")
    guard.check(ens)
    one, = notes("guard_swarm")
    assert "a.css" in one["text"] and one["mentions"] == [] and not notes("guard")
    (w.workdir / "b.css").write_text("b")
    guard.check(ens)
    guard.check(ens)  # 十分钟没到：攒着，不再发
    assert len(notes("guard_swarm")) == 1
    state = json.loads((w.dir / "guard.json").read_text())
    state["swarm_posted"] -= 601
    (w.dir / "guard.json").write_text(json.dumps(state))
    guard.check(ens)
    last = notes("guard_swarm")[-1]
    assert len(notes("guard_swarm")) == 2 and "b.css" in last["text"] and "a.css" not in last["text"]
    assert not notes("guard")


def test_edits_without_a_swarm_still_notify_the_conductor(w):
    git(w, "init", "-q", "-b", "main")
    (w.workdir / "a.css").write_text("a")
    git(w, "add", ".")
    git(w, "commit", "-qm", "init")
    w.start()
    w.add("dev", workspace="worktree")
    ens = store.Ensemble(w.dir)
    guard.check(ens)
    (w.workdir / "a.css").write_text("b")
    guard.check(ens)
    note, = [p for p in w.board() if p.get("kind") == "guard"]
    assert note["mentions"] == ["conductor"]
