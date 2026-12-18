"""ens conduct stays in the conductor's terminal as the parent of the conductor's program.

Why: a shift change must work for any conductor program, also one without a known in-place command
for a new conversation, and also when the next shift uses another program. Ending the program and
starting a fresh one in the same terminal does both, and the terminal keeps its id and labels. Only
the terminal's own parent can start something in it again, so ens conduct no longer replaces itself
with the program (exec) but starts it as a child and waits.

How a relaunch runs (the request is ensemble.json's conductor_reset with method "relaunch"):
1. ens refresh records it (state pending); the delivery process waits for the conductor's turn to
   end and sets state go (refresh.step).
2. This process sees go, sets stopping, finds the old conversation's id when it can, ends the
   program (SIGTERM, then SIGKILL after STOP_SECONDS), starts the new one with the handoff first
   message, and sets launched.
3. The delivery process confirms that the new program reports a status from after the launch, then
   counts the next shift and records the new program on the conductor's row (refresh.step).
4. If the new program exits within START_GRACE seconds, this process starts the old program again,
   resuming the old conversation when its id is known, and marks the request failed.

members.json's conductor record carries "wrapper": {pid, terminal, agent, model, effort, child} while
this process runs. A conductor started before this change has no such record: ens refresh then
offers only an in-place command and says so.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import agents
from .messages import msg, using_language
from .store import CONDUCTOR, Ensemble, EnsembleError

POLL = float(os.environ.get("ENSEMBLE_CONDUCT_POLL", "1"))
STOP_SECONDS = 10.0
START_GRACE = float(os.environ.get("ENSEMBLE_CONDUCT_START_GRACE", "15"))


def alive(e: Ensemble, terminal: str) -> dict | None:
    """The wrapper record when an ens conduct process still runs in this terminal as the conductor's parent."""
    record = (e.members().get(CONDUCTOR) or {}).get("wrapper")
    if not record or record.get("terminal") != terminal:
        return None
    try:
        os.kill(int(record["pid"]), 0)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    try:
        command = subprocess.run(["ps", "-o", "command=", "-p", str(int(record["pid"]))], capture_output=True,
                                 text=True, timeout=5, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return record if "conduct" in command else None  # the pid was reused by something else


def _set_wrapper(e: Ensemble, value: dict | None) -> None:
    with e.lock():
        members = e.members()
        if CONDUCTOR not in members:
            return
        if value is None:
            mine = members[CONDUCTOR].get("wrapper") or {}
            if mine.get("pid") != os.getpid():
                return
            members[CONDUCTOR].pop("wrapper", None)
        else:
            members[CONDUCTOR]["wrapper"] = value
        e.save_members(members)


def _command(e: Ensemble, choice: dict, *, resume: str | None = None) -> str:
    return agents.command_line(choice["agent"], model=choice.get("model"), effort=choice.get("effort"),
                               state_dir=str(e.path), session_id=resume, resume=bool(resume))


def _start(command: str, first: str | None) -> subprocess.Popen:
    argv = ["sh", "-c", command, "sh"] + ([first] if first is not None else [])
    return subprocess.Popen(argv)


def _reset_terminal(note: str = "") -> None:
    """A program ended by a signal may leave the terminal in raw mode or on the alternate screen. Clear the
    screen too: the next program draws inline and its picture would mix with the old one (seen with agy, then claude)."""
    try:
        sys.stdout.write("\x1b[?1049l\x1b[?2004l\x1b[?25h\x1b[0m\x1b[2J\x1b[3J\x1b[H" + note + "\r\n")
        sys.stdout.flush()
        subprocess.run(["stty", "sane"], stdin=sys.stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def _stop(child: subprocess.Popen) -> int | None:
    if child.poll() is not None:
        return child.returncode
    try:
        child.terminate()
        return child.wait(timeout=STOP_SECONDS)
    except subprocess.TimeoutExpired:
        child.kill()
        return child.wait()
    except OSError:
        return child.poll()


def session_of(agent: str, pid: int) -> str | None:
    """The id of the conversation the running program has open, for resuming it; None when unknown."""
    pid = agents.agent_pid(pid, agent) or pid
    if agent == "agy":
        return agents._agy_conversation(pid)
    if agent == "claude":
        try:
            return json.loads((Path.home() / ".claude" / "sessions" / f"{pid}.json").read_text())["sessionId"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
    if agent == "codex":
        from . import context

        mine = [p for p in context._open_rollouts(pid) if context._main_thread(p)]
        if len(mine) == 1:
            import re

            found = re.search(r"([0-9a-f]{8}-[0-9a-f-]{27})\.jsonl$", mine[0])
            return found.group(1) if found else None
    return None


def _transition(e: Ensemble, requested, before: str, **fields) -> dict | None:
    """Change the request's state only when it is still this request in state `before`."""
    with e.lock():
        meta = e.meta()
        current = meta.get("conductor_reset")
        if not current or current.get("requested") != requested or current.get("state") != before:
            return None
        current.update(fields)
        e.save_meta(meta)
        return current


def _go(e: Ensemble, terminal: str) -> dict | None:
    record = e.meta().get("conductor_reset")
    if record and record.get("method") == "relaunch" and record.get("state") == "go" and record.get("terminal") == terminal:
        return record
    return None


def _report(e: Ensemble, key: str, *args) -> None:
    from . import ops

    with e.lock(), using_language(e.meta().get("lang", "zh")):
        ops._append(e, e.members(), msg("scribe"), msg(key, *args), kind="conductor_reset_failed", notify=[])


class Wrapper:
    def __init__(self, e: Ensemble, terminal: str, choice: dict):
        self.e, self.terminal = e, terminal
        self.choice = {k: choice.get(k) for k in ("agent", "model", "effort")}
        self.child: subprocess.Popen | None = None
        self.launched: dict | None = None  # the last relaunch while it may still fail to start
        self.signal: int | None = None

    def _record(self) -> None:
        _set_wrapper(self.e, {"pid": os.getpid(), "terminal": self.terminal, **self.choice,
                              "child": self.child.pid if self.child else None})

    def run(self, first: str) -> int:
        signal.signal(signal.SIGINT, lambda *_: None)  # ctrl+c is for the program; a handler, not SIG_IGN, so the child keeps the default
        signal.signal(signal.SIGQUIT, lambda *_: None)
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, self._on_signal)
        self.child = _start(_command(self.e, self.choice), first)
        self._record()
        try:
            return self._loop()
        finally:
            _set_wrapper(self.e, None)

    def _on_signal(self, sig, _frame) -> None:
        self.signal = sig

    def _loop(self) -> int:
        while True:
            if self.signal is not None:
                if self.child.poll() is None:
                    try:
                        self.child.send_signal(self.signal)
                    except OSError:
                        pass
                    _stop(self.child)
                return 128 + self.signal
            try:
                code = self.child.wait(timeout=POLL)
            except subprocess.TimeoutExpired:
                code = None
            if code is None:
                if self.launched and time.time() - self.launched["at"] > START_GRACE:
                    self.launched = None
                if (record := _go(self.e, self.terminal)) is not None:
                    self.relaunch(record)
                continue
            if self.launched and time.time() - self.launched["at"] <= START_GRACE:
                self.roll_back(code)
                continue
            return code

    def relaunch(self, record: dict) -> None:
        requested = record.get("requested")
        if record.get("agent"):
            target = {"agent": record["agent"], "model": record.get("model"), "effort": record.get("effort")}
        else:
            target = dict(self.choice)
        try:
            from . import refresh

            command = _command(self.e, target)
            first = refresh.first_message(self.e)
        except EnsembleError as err:
            if _transition(self.e, requested, "go", state="failed", reason=str(err)) is not None:
                _report(self.e, "relaunch_failed_kept", self.terminal, str(err), self.e.id)
            return
        if _transition(self.e, requested, "go", state="stopping", stopping_at=time.time()) is None:
            return
        previous = dict(self.choice)
        session = session_of(previous["agent"], self.child.pid) if previous["agent"] in agents.PRESETS else None
        _stop(self.child)
        with using_language(self.e.meta().get("lang", "zh")):
            note = msg("relaunch_terminal_note", previous["agent"], target["agent"],
                       agents.command_line(previous["agent"], model=previous.get("model"), effort=previous.get("effort"),
                                           state_dir=str(self.e.path), session_id=session, resume=True)
                       if session and "resume" in agents.PRESETS.get(previous["agent"], {}) else "-")
        _reset_terminal(note)
        self.child = _start(command, first)
        self.choice = target
        self.launched = {"at": time.time(), "requested": requested, "previous": previous, "session": session}
        self._record()
        _transition(self.e, requested, "stopping", state="launched", launched_at=self.launched["at"],
                    launched_pid=self.child.pid, previous=previous, previous_session=session)

    def roll_back(self, code: int) -> None:
        """The new program exited right after its start: bring the old one back."""
        launched, self.launched = self.launched, None
        previous, session = launched["previous"], launched["session"]
        reason = msg("relaunch_exited", code)
        _reset_terminal()
        resumed = False
        if session and "resume" in agents.PRESETS.get(previous["agent"], {}):
            try:
                self.child = _start(_command(self.e, previous, resume=session), None)
                resumed = True
            except EnsembleError:
                resumed = False
        if not resumed:
            from . import refresh

            self.child = _start(_command(self.e, previous), refresh.first_message(self.e))
        self.choice = previous
        self._record()
        if _transition(self.e, launched["requested"], "launched", state="failed", reason=reason,
                       rolled_back=True, resumed=resumed) is not None:
            _report(self.e, "relaunch_failed_resumed" if resumed else "relaunch_failed_restarted",
                    self.terminal, reason, self.e.id)


def run(e: Ensemble, terminal: str, choice: dict, first: str) -> int:
    return Wrapper(e, terminal, choice).run(first)
