"""Best-effort invocation journal. Never write argument values or raw exception text."""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextvars import ContextVar

from . import store
from .hc import HcError
from .messages import MESSAGES, environment_language

FILE = "usage.jsonl"
MAX_BYTES = 512 * 1024
current = ContextVar("usage_invocation", default=None)


def error_details(error: BaseException | None, parse_error: str | None) -> tuple[str, str]:
    if parse_error:
        return "ArgumentError", parse_error
    if isinstance(error, store.EnsembleError) and error.args and isinstance(error.args[0], str):
        # Match only our own message templates. Substitutions may include post text,
        # names parsed from a post, subprocess output, or stdin.
        import re
        from string import Formatter

        line = error.args[0].partition("\n")[0][:1024]
        for key, translations in MESSAGES.items():
            for template in translations.values():
                first = template.partition("\n")[0]
                if not first or (first == template and "{" not in first and first != line):
                    continue
                pieces = list(Formatter().parse(first))
                if not line.startswith(pieces[0][0]):
                    continue
                pattern = "".join(re.escape(literal) + (".*?" if field is not None else "")
                                  for literal, field, _, _ in pieces)
                if any(literal for literal, _, _, _ in pieces) and re.fullmatch(pattern, line):
                    safe_line = "".join(literal + ("…" if field is not None else "")
                                        for literal, field, _, _ in pieces)
                    return key, safe_line
    if isinstance(error, HcError) and error.kind in {"no_hc", "timeout"}:
        key = "hc_missing" if error.kind == "no_hc" else "hc_timeout"
        return key, MESSAGES[key]["en"].format("…", "…").partition("\n")[0]
    if isinstance(error, OSError) and error.errno is not None:
        return type(error).__name__, os.strerror(error.errno)
    name = type(error).__name__ if error is not None else "NonzeroExit"
    return name, name


class Invocation:
    def __init__(self, terminal: str | None):
        self.terminal = terminal
        self.started = time.monotonic()
        self.timestamp = time.time()
        self.command = None
        self.options = set()
        self.ensemble_hint = None
        self.ensemble = None
        self.caller = "outside"
        self.role = "outside"
        self.parse_error = None
        self.outcome = None
        self.refusal_rules = set()

    def identify(self, ensemble: store.Ensemble) -> None:
        self.ensemble = ensemble
        if self.terminal:
            try:
                for name, member in ensemble.members().items():
                    if member.get("terminal") == self.terminal and not member.get("dismissed"):
                        self.caller = name
                        self.role = "conductor" if name == store.CONDUCTOR else "member"
                        break
            except Exception:
                pass

    def _new_ensemble(self) -> store.Ensemble | None:
        cwd = os.path.realpath(os.getcwd())
        candidates = []
        for e in store.all_ensembles():
            meta = e.meta()
            member = e.members().get(store.CONDUCTOR, {})
            if not meta.get("ended") and member.get("terminal") == self.terminal and self.terminal:
                candidates.append((meta.get("cwd") == cwd, (e.path / "ensemble.json").stat().st_mtime_ns, e.id, e))
        return max(candidates)[-1] if candidates else None

    def finish(self, code: int, error: BaseException | None) -> None:
        duration = time.monotonic() - self.started
        try:
            if self.ensemble is None:
                try:
                    hint = self.ensemble_hint or os.environ.get("ENSEMBLE_ID")
                    # A successful new resolves against the roster it just wrote,
                    # even if its caller inherited a shim from another ensemble.
                    if self.command == "new" and code == 0 and (e := self._new_ensemble()):
                        self.identify(e)
                    else:
                        self.identify(store.find(None if self.command == "guard" else hint, self.terminal))
                except (OSError, ValueError, store.EnsembleError):
                    pass
            directory = self.ensemble.path if self.ensemble else store.state_root()
            if self.ensemble is None:
                directory.mkdir(parents=True, exist_ok=True)
            entry = {
                "time": self.timestamp,
                "ensemble": self.ensemble.id if self.ensemble else None,
                "caller": self.caller,
                "role": self.role,
                "command": self.command,
                "options": sorted(self.options),
                "exit_code": code,
                "duration_ms": round(duration * 1000, 3),
            }
            if self.outcome is not None:
                entry["outcome"] = self.outcome
            elif code:
                if self.refusal_rules and error is None:
                    entry["error"] = "quip_refused"
                    entry["error_line"] = ", ".join(sorted(self.refusal_rules))
                elif self.command == "guard" and code == 2 and not self.parse_error:
                    key = entry["error"] = "guard_deny"
                    lang = self.ensemble.meta().get("lang", "zh") if self.ensemble else environment_language()
                    entry["error_line"] = MESSAGES[key][lang].partition("\n")[0]
                else:
                    entry["error"], entry["error_line"] = error_details(error, self.parse_error)
            _append(directory, (json.dumps(entry, ensure_ascii=True) + "\n").encode())
        except Exception:
            # A missing, corrupt or unwritable state folder must not change the command's result.
            pass


def _append(directory, line: bytes) -> None:
    path = directory / FILE
    # Separate lock inode: it stays put while the active journal is renamed.
    fd = os.open(directory / "usage.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + 0.02
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return
                time.sleep(0.001)
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            size = 0
        if size and size + len(line) + 1 > MAX_BYTES:
            os.replace(path, directory / (FILE + ".1"))
        log = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            # A killed or interrupted writer may have left a partial line.
            if (end := os.lseek(log, 0, os.SEEK_END)) and os.pread(log, 1, end - 1) != b"\n":
                line = b"\n" + line
            os.write(log, line)
        finally:
            os.close(log)
    finally:
        os.close(fd)


def entries(directory):
    # The journal may rotate during this snapshot. Skip a partial final line.
    seen = set()
    for name in (FILE, FILE + ".1"):
        try:
            with (directory / name).open("rb") as log:
                stat = os.fstat(log.fileno())
                inode = (stat.st_dev, stat.st_ino)
                if inode in seen:
                    continue
                seen.add(inode)
                for line in log:
                    try:
                        entry = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if isinstance(entry, dict):
                        yield entry
        except FileNotFoundError:
            pass
