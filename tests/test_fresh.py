"""ens new --fresh：同一个终端换成一场新合奏；没有 agent 的 shell 终端当指挥时的警告。"""
import os
import subprocess
import sys

from ensemble import store
from ensemble.cli import shell_without_agent

from test_delivery import wait_for


def _others(first):
    return [e for e in store.all_ensembles() if e.id != first.id]


def test_fresh_ends_old_dismisses_members_and_moves_label(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    dev = w.add("dev")
    out = w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new, = _others(old)
    assert f"Ended the old ensemble {old.id}. Dismissed members: dev." in out
    assert f"Created ensemble “New” with ID {new.id}." in out
    assert old.meta()["ended"] and old.members()["dev"]["dismissed"]
    assert dev not in w.hc()["terminals"] or w.hc()["terminals"][dev]["state"] != "live"
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == new.id
    assert new.members()["conductor"]["terminal"] == "t1"
    # 之后同一终端的 ens new 接着新的一场，不会重开旧的。
    assert f"Reusing ensemble {new.id}." in w.ok("new", "Again")


def test_fresh_keep_old_leaves_it_open_without_conductor(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.add("dev")
    out = w.ok("new", "New", "--lang", "en", "--fresh", "--no-note", "--keep-old")
    new, = _others(old)
    assert f"Left the old ensemble {old.id} open without a conductor. Members still present: dev" in out
    assert f"ens new -e {old.id}" in out
    assert not old.meta().get("ended") and not old.members()["dev"]["dismissed"]
    assert old.members()["conductor"]["terminal"] == ""
    notice, = [p for p in old.posts() if p.get("kind") == "conductor_lost"]
    assert notice["mentions"] == ["dev"] and "[checkpoint]" in notice["text"]
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == new.id
    # 状态里能看出旧的一场没有指挥；以后另一个 agent 终端可以接任。
    assert old.id in w.ok("status", "-e", old.id)
    w.hc_edit(lambda s: s["terminals"].update(t9={"address": "t9", "state": "live", "labels": {},
                                                 "status": {"app": "codex", "state": "idle"}}))
    out = w.ok("new", "x", "-e", old.id, term="t9")
    assert f"Terminal t9 took over as conductor of ensemble {old.id}" in out
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == new.id


def test_fresh_without_open_ensemble_creates_and_after_end_does_not_reopen(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.ok("end")
    out = w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new, = _others(old)
    assert "conducts no open ensemble in this directory" in out
    assert old.meta()["ended"] and not new.meta().get("ended")
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == new.id


def test_fresh_leaves_other_conductors_ensembles_alone(w):
    w.start()
    theirs = store.Ensemble(w.dir)
    w.hc_edit(lambda s: s["terminals"].update(t2={"address": "t2", "state": "live", "labels": {},
                                                 "status": {"app": "codex", "state": "idle"}}))
    w.ok("new", "mine", "--fresh", "--no-note", term="t2")
    assert not theirs.meta().get("ended") and theirs.members()["conductor"]["terminal"] == "t1"
    assert w.hc()["terminals"]["t1"]["labels"]["ensemble.conductor"] == theirs.id


def test_fresh_option_conflicts(w):
    w.start()
    e = store.Ensemble(w.dir)
    for argv in (("--fresh", "--separate"), ("--fresh", "-e", e.id), ("--keep-old",)):
        code, _, err = w.ens("new", "x", *argv)
        assert code and ("--fresh" in err or "--keep-old" in err)
    assert len(store.all_ensembles()) == 1


def test_messages_point_to_fresh(w):
    w.ok("new", "Original", "--lang", "en")
    first = store.Ensemble(w.dir)
    out = w.ok("new", "Second", "--lang", "en", "--separate")
    assert "ens new --fresh" in out
    w.ok("end", "-e", first.id)
    assert "ens new --fresh" in w.ok("guide")


def test_missing_terminal_explains_codex_daemon_and_forbids_a_shell_terminal():
    from ensemble.messages import msg, using_language

    with using_language("en"):
        text = msg("new_terminal")
    assert "codex resume --no-daemon" in text and "hc run" in text


def test_shell_without_agent_detection():
    shell = {"argv": ["/bin/zsh", "-il"], "status": None}
    assert shell_without_agent(shell) == "/bin/zsh -il"
    assert shell_without_agent({"argv": ["-zsh"]}) == "-zsh"
    # Herdr 起 agent 的终端：shell 的命令行里带着 agent。
    assert shell_without_agent({"argv": ["/bin/zsh", "-lic", '"$@"; exec "$0" -li', "/bin/zsh", "codex", "--no-daemon"],
                                "status": {"app": "codex", "state": "working"}}) is None
    assert shell_without_agent({"argv": ["/bin/zsh", "-lic", "claude"], "status": None}) is None
    # 用户在 shell 里手动敲 claude：argv 还是 shell，但上报过 agent 状态。
    assert shell_without_agent({"argv": ["/bin/zsh", "-il"], "status": {"app": "claude", "state": "idle"}}) is None
    assert shell_without_agent({"argv": ["/usr/bin/codex"]}) is None
    assert shell_without_agent(None) is None and shell_without_agent({}) is None


def test_new_from_a_plain_shell_warns(w):
    w.hc_edit(lambda s: s["terminals"]["t1"].update(argv=["/bin/zsh", "-il"], status=None))
    code, _, err = w.ens("new", "x", "--lang", "en", "--fresh", "--no-note")
    assert code == 0
    assert "terminal t1 runs an interactive shell with no agent (/bin/zsh -il)" in err
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "claude-code", "state": "working"}))
    assert "interactive shell" not in w.ens("new", "x")[2]


def test_old_delivery_delivers_the_leave_notice_and_exits(w):
    w.start()
    dev = w.add("dev")
    w.set_status(dev, "idle", turn=1)
    old = store.Ensemble(w.dir)
    env = dict(os.environ, ENSEMBLE_TICK="0.05", ENSEMBLE_CONDUCTOR_CHECK="0.1")
    cmd = [sys.executable, "-m", "ensemble", "deliver", "-e", old.id]
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert wait_for(lambda: (old.path / "delivery.pid").exists())
        w.ok("new", "New", "--fresh", "--no-note", "--keep-old")
        assert proc.wait(timeout=10) == 0
        notice, = [p for p in old.posts() if p.get("kind") == "conductor_lost"]
        sends = [c for c in w.calls("send") if c["argv"][2] == dev]
        assert sends and f"#{notice['seq']}" in sends[-1]["argv"][3]
        assert not [c for c in w.calls("send") if c["argv"][2] == "t1"]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def _with_history(w):
    w.ok("new", "Old", "--lang", "en", "--request", "Make the game feel good", "--done-when", "Players notice",
         "--left-out", "nothing")
    w.ok("said", "Sound, the user said so", "--kind", "instruction")
    w.ok("scope", "--request", "Make the game feel good", "--done-when", "Players notice",
         "--left-out", "Sound, the user said so", "--left-out-user-said", "2")
    old = store.Ensemble(w.dir)
    w.ok("ask", "Which color?")
    w.ok("ask", "Which font?")
    w.ok("answer", "Q-1", "Blue")
    w.add("dev")
    return old


def test_fresh_posts_carry_over_summary_and_links_back(w):
    old = _with_history(w)
    out = w.ok("new", "New", "--lang", "en", "--fresh", "--keep-old", "--note", "User wants it calmer.\nBuild at /tmp/x")
    new, = _others(old)
    first, = [p for p in new.posts() if p.get("kind") == "carryover"]
    assert f"The carry-over summary from {old.id} is post #{first['seq']}" in out
    text = first["text"]
    assert text.startswith(f"This ensemble continues from {old.id}.")
    for part in ("Goal: Make the game feel good", "Done when: Players notice",
                 "Left out: Sound, the user said so (stated by the user)",
                 "Questions still waiting for the user (1):", "- Q-2 Which font?",
                 "Questions the user answered (1, latest last):", "- Q-1 Which color? → Blue",
                 "Tasks not accepted (1):", "- E-1 claimed dev", f"to read recent posts run `ens read --since N`): {old.board_path}",
                 "Conductor's handoff note:", "  User wants it calmer.", "  Build at /tmp/x"):
        assert part in text, part
    assert len(text.splitlines()) <= 61
    assert first["mentions"] == [] and new.meta()["predecessor"] == old.id
    assert old.meta()["handoff_note"]["path"] == str(old.path / "handoff-note.md")
    status = w.ok("status", "-e", new.id)
    assert f"Previous ensemble: {old.id}" in status
    carried = w.ok("status", "-e", new.id, "--carry-over")
    assert carried.startswith(text) and f"Carry-over summary: ensemble {new.id}" in carried


def test_fresh_note_from_stdin_and_requires_fresh(w):
    old = _with_history(w)
    code, _, err = w.ens("new", "x", "--note", "hi")
    assert code and "--note" in err
    w.ok("new", "New", "--lang", "en", "--fresh", "--note", "-", stdin="from stdin\n")
    assert (old.path / "handoff-note.md").read_text() == "from stdin\n"


def test_summary_caps_lists_and_lines(w):
    from ensemble import carryover
    from ensemble.messages import using_language

    w.ok("new", "Old", "--lang", "en")
    for i in range(25):
        w.ok("ask", f"Question {i}?")
    e = store.Ensemble(w.dir)
    with using_language("en"):
        text = carryover.summary(e)
    assert "Questions still waiting for the user (25):" in text and "… and 15 more" in text
    assert "Question 9?" in text and "Question 10?" not in text
    note = w.tmp / "note.md"
    note.write_text("\n".join(f"line {i}" for i in range(40)))
    with e.lock():
        meta = e.meta()
        meta["handoff_note"] = {"path": str(note), "time": 0, "seq": 0}
        e.save_meta(meta)
    with using_language("en"):
        text = carryover.summary(e)
    assert "  line 11" in text and "line 12\n" not in text and "… and 28 more" in text
    assert len(text.splitlines()) <= carryover.MAX_LINES


def test_takeover_prints_the_summary(w):
    old = _with_history(w)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(state="finished"))
    w.hc_edit(lambda s: s["terminals"].update(t2={"address": "t2", "state": "live", "labels": {},
                                                 "status": {"app": "codex", "state": "idle"}}))
    out = w.ok("new", "x", term="t2")
    assert f"Terminal t2 took over as conductor of ensemble {old.id}" in out
    assert f"Carry-over summary: ensemble {old.id}" in out and "- Q-1 Which color? → Blue" in out


# 同一终端换新对话 ------------------------------------------------------------

def _new_ensemble(old):
    new, = _others(old)
    return new


def test_fresh_requires_a_note_decision_before_replacing_the_conversation(w):
    w.ok("new", "Old", "--lang", "en")
    code, _, err = w.ens("new", "New", "--lang", "en", "--fresh")
    assert code and "--no-note" in err and "State of the deliverable" in err
    assert len(store.all_ensembles()) == 1
    for argv in (("--no-note",), ("--keep-conversation",)):
        code, _, err = w.ens("new", "x", *argv)
        assert code and argv[0] in err and "--fresh" in err
    code, _, err = w.ens("new", "x", "--fresh", "--note", "a", "--no-note")
    assert code and "--no-note" in err


def test_fresh_schedules_a_reset_for_the_callers_own_terminal(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    out = w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    assert f"the scribe starts a new conductor conversation in terminal t1 with /clear" in out
    record = new.meta()["conductor_reset"]
    assert record["terminal"] == "t1" and record["app"] == "claude-code" and record["state"] == "pending"
    assert record["working"] and record["turn"] == 3
    assert "Conductor conversation: a new one starts in terminal t1 after this turn" in w.ok("status", "-e", new.id)


def test_fresh_keeps_conversation_when_asked_or_unsupported(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    out = w.ok("new", "New", "--lang", "en", "--fresh", "--keep-conversation")
    assert "Kept the current conversation" in out and "conductor_reset" not in _new_ensemble(old).meta()
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "aider", "state": "working"}))
    out = w.ok("new", "Third", "--lang", "en", "--fresh")  # 不支持原地换对话的程序不要求交接说明
    assert "(aider) has no known way to start a new conversation in place" in out
    assert "quit and restart the program in terminal t1 yourself" in out


def _step(w, e, **info_changes):
    from ensemble import refresh
    from ensemble.hc import Hc

    if info_changes:
        w.hc_edit(lambda s: s["terminals"]["t1"].update(info_changes))
    hc = Hc()
    return refresh.step(e, hc, "t1", hc.get("t1"), sleep=lambda _: None)


def _sent(w):
    return [c["argv"][3] for c in w.calls("send") if c["argv"][2] == "t1"]


def test_reset_waits_for_the_turn_then_clears_and_sends_the_first_message(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    assert _step(w, new) is None  # 还在这一回合里
    assert _step(w, new, status={"app": "claude-code", "state": "done"}) is None  # 回合数还没变
    assert _sent(w) == []
    assert _step(w, new, status={"app": "claude-code", "state": "done"}, turn=4) == "done"
    first, second = _sent(w)
    assert first == "/clear"
    assert f"conductor of ensemble {new.id}" in second and "ens guide" in second and "--carry-over" in second
    assert new.meta()["conductor_reset"]["state"] == "done"
    assert _step(w, new) is None and len(_sent(w)) == 2
    assert "Conductor conversation" not in w.ok("status", "-e", new.id)


def test_codex_reset_answers_the_worktree_picker(w):
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "codex", "state": "working"}))
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    w.hc_edit(lambda s: s.update(screen="  Where should the new conversation run?\n› 1. Use current Git worktree"))
    assert _step(w, new, status={"app": "codex", "state": "idle"}, turn=4) == "done"
    assert _sent(w)[0] == "/new"
    assert [c["argv"][3:] for c in w.calls("keys")] == [["enter"]]


def test_unconfirmed_reset_is_reported(w, monkeypatch):
    from ensemble import refresh

    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    w.hc_edit(lambda s: s.update(send_unstarted={"t1": 2}))
    assert _step(w, new, status={"app": "claude-code", "state": "idle"}, turn=4) == "sent"
    assert _step(w, new) is None
    later = new.meta()["conductor_reset"]["sent_at"] + refresh.CONFIRM_SECONDS + 1
    monkeypatch.setattr(refresh.time, "time", lambda: later)
    assert _step(w, new) == "failed"
    post, = [p for p in new.posts() if p.get("kind") == "conductor_reset_failed"]
    assert post["mentions"] == [] and "terminal t1" in post["text"]
    assert "could not confirm a new one in terminal t1" in w.ok("status", "-e", new.id)


def test_reset_never_types_into_another_terminal(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    w.hc_edit(lambda s: s["terminals"]["t1"]["labels"].update({"ensemble.conductor": old.id}))
    assert _step(w, new, status={"app": "claude-code", "state": "idle"}, turn=4) is None
    with new.lock():
        members = new.members()
        members["conductor"]["terminal"] = "t9"
        new.save_members(members)
    assert _step(w, new) == "cancelled"
    assert _sent(w) == []


def test_refresh_command(w):
    w.ok("new", "Run", "--lang", "en")
    e = store.Ensemble(w.dir)
    code, _, err = w.ens("refresh")
    assert code and "--no-note" in err
    out = w.ok("refresh", "--note", "Deliverable at build/index.html")
    assert "starts a new conductor conversation in terminal t1 with /clear" in out
    assert (e.path / "handoff-note.md").read_text().startswith("Deliverable")
    code, _, err = w.ens("refresh", "--user", term=None)
    assert code and "-e" in err
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "claude-code", "state": "idle"}))
    w.ok("refresh", "--user", "-e", e.id, term=None)
    assert not e.meta()["conductor_reset"]["working"]
    assert _step(w, e) == "done"  # 用户从外面触发、指挥空闲时不用等回合数变
    assert _sent(w)[0] == "/clear"


def test_delivery_process_runs_the_reset(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "claude-code", "state": "done"}, turn=4))
    env = dict(os.environ, ENSEMBLE_TICK="0.05", ENSEMBLE_CONDUCTOR_CHECK="0.1")
    proc = subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", new.id], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert wait_for(lambda: new.meta()["conductor_reset"]["state"] == "done", timeout=20)
        assert _sent(w)[0] == "/clear"
    finally:
        proc.kill()
        proc.wait()


def test_refresh_starts_the_next_shift_but_fresh_starts_at_one(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    assert old.meta()["conductor_shift"] == 1
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    assert _step(w, new, status={"app": "claude-code", "state": "idle"}, turn=4) == "done"
    assert new.meta()["conductor_shift"] == 1
    assert not [p for p in new.posts() if p.get("kind") == "conductor_shift"]
    w.ok("refresh", "--no-note", "-e", new.id)
    assert _step(w, new, status={"app": "claude-code", "state": "idle"}, turn=6) == "done"
    meta = new.meta()
    assert meta["conductor_shift"] == 2 and meta["conductor_since"]
    shift = [p for p in new.posts() if p.get("kind") == "conductor_shift"]
    assert len(shift) == 1 and shift[0]["mentions"] == [] and shift[0]["shift"] == 2
    assert "shift 1 handed over to shift 2" in shift[0]["text"]


def _register_note(e, minutes_ago):
    import time

    note = e.path / "registered-note.md"
    note.write_text("Deliverable at build/index.html\n")
    with e.lock():
        meta = e.meta()
        meta["handoff_note"] = {"path": str(note), "time": time.time() - minutes_ago * 60, "seq": e.last_seq()}
        e.save_meta(meta)
    return note


def test_shift_from_the_board_hands_over_the_registered_note_with_its_age(w):
    """refresh --no-note --user means "do not wait for a new note", not "ignore the one that exists"."""
    w.ok("new", "Run", "--lang", "en")
    e = store.Ensemble(w.dir)
    note = _register_note(e, 20)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "claude-code", "state": "idle"}))
    w.ok("refresh", "--no-note", "--user", "-e", e.id, term=None)
    assert _step(w, e) == "done"
    second = _sent(w)[1]
    assert str(note) in second and "written 20 minutes before this shift" in second and "Read the whole file" in second


def test_shift_says_plainly_when_there_is_no_note(w):
    w.ok("new", "Run", "--lang", "en")
    e = store.Ensemble(w.dir)
    w.hc_edit(lambda s: s["terminals"]["t1"].update(status={"app": "claude-code", "state": "idle"}))
    w.ok("refresh", "--no-note", "--user", "-e", e.id, term=None)
    assert _step(w, e) == "done"
    assert "No handoff note was recorded" in _sent(w)[1]


def test_fresh_first_message_hands_over_the_old_ensembles_note(w):
    w.ok("new", "Old", "--lang", "en")
    old = store.Ensemble(w.dir)
    note = _register_note(old, 130)
    w.ok("new", "New", "--lang", "en", "--fresh", "--no-note")
    new = _new_ensemble(old)
    assert _step(w, new, status={"app": "claude-code", "state": "done"}, turn=4) == "done"
    second = _sent(w)[1]
    assert str(note) in second and "written 2 h 10 min before this shift" in second


def test_carry_over_summary_states_the_notes_age():
    import time
    from ensemble import carryover
    from ensemble.messages import using_language

    class Fake:
        def meta(self):
            return {"handoff_note": {"path": "/x", "time": 1000.0, "seq": 3}}

        def last_seq(self):
            return 7

    with using_language("en"):
        assert "25 minutes before now; 4 posts came after it" in carryover.note_age(Fake(), now=2500.0)
