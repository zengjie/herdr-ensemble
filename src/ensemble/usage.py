"""Best-effort invocation journal. Never write argument values or raw exception text."""
from __future__ import annotations

import fcntl
import json
import os
import re
import time
from contextlib import ExitStack
from contextvars import ContextVar
from string import Formatter

from . import store
from .hc import HcError
from .messages import MESSAGES, environment_language

FILE = "usage.jsonl"
# 每个文件写到这么大就轮转成 usage.jsonl.1，旧的依次改成 .2、.3……
MAX_BYTES = 4 * 1024 * 1024
# 审阅要看整场合奏：最旧的文件只在剩下的文件已经够 50 MB、并且它本身早于 7 天时才删。
KEEP_BYTES = 50 * 1024 * 1024
KEEP_SECONDS = 7 * 24 * 60 * 60
# 磁盘上限：再忙的合奏，轮转出来的文件合计也不超过这么多。
CAP_BYTES = 200 * 1024 * 1024
current = ContextVar("usage_invocation", default=None)


# Only errors can identify a keyless exception. Help, status and formatting
# templates can match unrelated messages (for example, the English "{0}s").
_ERROR_MESSAGE_KEYS = frozenset("""
    aborted agent_empty agent_missing agent_model_effort agent_no_effort agent_no_model
    agent_no_resume agent_options agent_parse already_left assign_busy assign_not_present answer_changed bad_workspace base_changed
    base_wrong brief_needs_task check_failed detached done_unread drop_accepted drop_again
    empty_answer empty_brief empty_post empty_question end_members end_user_member end_user_target
    ensemble_ended ensemble_missing git_failed git_unavailable guard_external guard_path
    guard_settings handoff_note_missing heredoc_residue home_missing install_path_conflict install_plan_changed install_receipt_conflict
    invalid_member invalid_name kill_error land_failed launch_failed left_mention many_tasks
    member_changed member_dirty member_limit mod_error mod_force mod_incomplete name_taken need_id
    new_active_conductor new_fresh_conflict new_fresh_only new_keep_old_without_fresh new_note_without_fresh
    new_reopen_window_invalid new_takeover_member new_terminal no_commits note_conflict
    refresh_no_conductor refresh_note_needed refresh_user_member refresh_user_target
    no_dismiss_conductor no_parent no_question no_task no_worktree not_attached not_open not_owner
    not_reported not_running nothing_to_merge only_conductor play_empty play_failed play_midi_tty
    play_no_player play_save_needs preflight_blocked preflight_terminal_unknown protected
    quip_done_help quip_request_expired quip_usage rebasing reserved restart_ended restart_failed
    rm_error role_file_entry role_file_error role_file_shape role_model_unavailable rotate_conductor
    rotate_failed rotate_no_task scope_confirm_conflict scope_missing scope_required score_consent
    score_mp4 score_required session_unknown setup_destination_conflict setup_differs
    setup_guard_conflict share_exists share_failed share_format share_pending state_not_writable
    survey_pending_help switch_conductor switch_preset switch_required switch_self task_outside
    terminal_changed trust_card trust_custom trust_exit trust_gone trust_manual_decline
    trust_mismatch trust_no_member trust_pending trust_target trust_unchanged trust_unverified
    trust_user trust_wrong unknown_member unknown_mention urgent_conductor wait_member
    watch_note_only working workspace_failure wrong_branch
""".split())


def _first_line_parts(template: str):
    return list(Formatter().parse(template.partition("\n")[0]))


def _safe_line(parts) -> str:
    return "".join(literal + ("…" if field is not None else "") for literal, field, _, _ in parts)


_WORD = re.compile(r"[A-Za-z0-9-]{1,30}")
_OPTION = re.compile(r"--?[A-Za-z0-9][A-Za-z0-9-]{0,29}")


def attempted_word(value) -> str | None:
    """A guessed subcommand, only when it is a plain word. Anything else could be free text."""
    return value if isinstance(value, str) and _WORD.fullmatch(value) else None


def unknown_option_names(args, message: str) -> list[str]:
    """Names (never values) of the options argparse reported as unrecognized."""
    reported = set(message.partition(": ")[2].split())
    names = {a.split("=", 1)[0] for a in args if a in reported or a.split("=", 1)[0] in reported}
    return sorted(n for n in names if _OPTION.fullmatch(n))[:5]


_ARG = r"argument (-[\w-]+(?:/-[\w-]+)*|[A-Za-z_][\w-]*)"
_REQUIRED = re.compile(r"the following arguments are required: [\w\s,.=\[\]/-]{1,200}")


def parse_error_line(message: str, args=()) -> str:
    """The argparse sentence for the usage log, without any value the caller typed: option names and the
    parser's own words only. A sentence the parser built from free text (a custom type's message, a rejected
    value) is cut down to what kind of fault it was."""
    if message.startswith("unrecognized arguments"):
        names = unknown_option_names(args, message)
        others = len(message.partition(": ")[2].split()) - len(names)
        return "unrecognized arguments: " + " ".join(names) + (f" (+{others} other words)" if others > 0 else "")
    if _REQUIRED.fullmatch(message):
        return message
    if m := re.fullmatch(_ARG + r": expected (one argument|at least one argument|\d+ arguments)", message):
        return message
    if m := re.fullmatch(_ARG + r": (invalid choice): '.*' \(choose from .*\)", message, re.S):
        return f"argument {m[1]}: invalid choice"
    if m := re.fullmatch(_ARG + r": (invalid \w+ value): '.*'", message, re.S):
        return f"argument {m[1]}: {m[2]}"
    if m := re.fullmatch(_ARG + r": not allowed with argument (-[\w-]+(?:/-[\w-]+)*|[A-Za-z_][\w-]*)", message):
        return message
    if m := re.match(_ARG + r": ", message):
        return f"argument {m[1]}: invalid value"
    if m := re.match(r"ambiguous option: (--[\w-]{1,30})", message):
        return f"ambiguous option: {m[1]}"
    return "Invalid command-line arguments"


def error_details(error: BaseException | None, parse_error: str | None) -> tuple[str, str]:
    if parse_error:
        return "ArgumentError", parse_error
    if isinstance(error, store.EnsembleError):
        if error.key is not None:
            return error.key, _safe_line(_first_line_parts(MESSAGES[error.key][error.lang]))
        # Some errors are assembled from plain text. Never log the rendered
        # substitutions, which can include post text or subprocess output.
        if error.args and isinstance(error.args[0], str):
            line = error.args[0].partition("\n")[0][:1024]
            for key, translations in MESSAGES.items():
                if key not in _ERROR_MESSAGE_KEYS:
                    continue
                for template in translations.values():
                    parts = _first_line_parts(template)
                    if not parts or not line.startswith(parts[0][0]):
                        continue
                    if not any(literal for literal, _, _, _ in parts):
                        continue
                    pattern = "".join(re.escape(literal) + (".*?" if field is not None else "")
                                      for literal, field, _, _ in parts)
                    if re.fullmatch(pattern, line):
                        return key, _safe_line(parts)
    if isinstance(error, HcError) and error.kind in {"no_hc", "timeout"}:
        key = "hc_missing" if error.kind == "no_hc" else "hc_timeout"
        return key, _safe_line(_first_line_parts(MESSAGES[key]["en"]))
    if isinstance(error, OSError) and error.errno is not None:
        return type(error).__name__, os.strerror(error.errno)
    name = type(error).__name__ if error is not None else "NonzeroExit"
    return name, name


class Invocation:
    def __init__(self, terminal: str | None):
        self.terminal = terminal
        self.started = time.monotonic()
        self.command = None
        self.options = set()
        self.ensemble_hint = None
        self.ensemble = None
        self.caller = "outside"
        self.role = "outside"
        self.parse_error = None
        self.attempted = None
        self.unknown_options = []
        self.outcome = None
        self.refusal_rules = set()
        self.fast_accept = False
        self.empty_read = False
        self.opened = False
        # ens post / ens return: seq, kind, length, attachments, nudged. ens show --attach: post numbers read.
        self.post = None
        self.attach_read = None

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
                "ensemble": self.ensemble.id if self.ensemble else None,
                "caller": self.caller,
                "role": self.role,
                "command": self.command,
                "options": sorted(self.options),
                "exit_code": code,
                "duration_ms": round(duration * 1000, 3),
            }
            if self.fast_accept:
                entry["fast_accept"] = True
                entry["opened"] = self.opened
            if self.empty_read:
                entry["empty_read"] = True
            if self.post is not None:
                entry["post"] = self.post
            if self.attach_read is not None:
                entry["attach_read"] = self.attach_read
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
                    if self.parse_error and self.attempted:
                        entry["attempted"] = self.attempted
                    if self.parse_error and self.unknown_options:
                        entry["unknown_options"] = self.unknown_options
            _append(directory, entry)
        except Exception:
            # A missing, corrupt or unwritable state folder must not change the command's result.
            pass


def _append(directory, entry: dict) -> None:
    path = directory / FILE
    # Separate lock inode: it stays put while the active journal is renamed.
    fd = os.open(directory / "usage.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        # 20 毫秒拿不到锁就不记这一条，命令不能因为记录变慢。ENSEMBLE_USAGE_LOCK_WAIT 只给测试用：
        # 并行跑测试时机器很忙，并发写的测试需要等得久一些才能断言一条都不少。
        deadline = time.monotonic() + float(os.environ.get("ENSEMBLE_USAGE_LOCK_WAIT") or 0.02)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return
                time.sleep(0.001)
        # A long invocation can finish after a newer one has rotated the log.
        # Record time in append order under the same lock as rotation.
        entry["time"] = time.time()
        line = (json.dumps(entry, ensure_ascii=True) + "\n").encode()
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            size = 0
        if size and size + len(line) + 1 > MAX_BYTES:
            _rotate(directory)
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


def rotated(directory) -> list:
    """轮转出来的文件，从新到旧：usage.jsonl.1、.2……"""
    numbered = []
    for path in directory.glob(FILE + ".*"):
        suffix = path.name[len(FILE) + 1:]
        if suffix.isdigit() and suffix[0] != "0":
            numbered.append((int(suffix), path))
    return [path for _, path in sorted(numbered)]


def _rotate(directory) -> None:
    """调用者持有 usage.lock。把 .n 改成 .n+1，当前文件改成 .1，再按保留规则删最旧的。"""
    for path in reversed(rotated(directory)):
        n = int(path.name[len(FILE) + 1:])
        os.replace(path, directory / f"{FILE}.{n + 1}")
    os.replace(directory / FILE, directory / (FILE + ".1"))
    files = [(path, path.stat()) for path in rotated(directory)]
    total = sum(st.st_size for _, st in files)
    now = time.time()
    while len(files) > 1:
        path, st = files[-1]
        rest = total - st.st_size
        if not (rest >= KEEP_BYTES and now - st.st_mtime >= KEEP_SECONDS) and total <= CAP_BYTES:
            break
        path.unlink(missing_ok=True)
        files.pop()
        total = rest


def entries(directory):
    with ExitStack() as files:
        logs = []
        # Pin both files before a writer can rename either. Release the lock
        # before reading so a survey cannot delay writes while it parses JSON.
        with ExitStack() as locks:
            try:
                lock = locks.enter_context((directory / "usage.lock").open("rb"))
            except FileNotFoundError:
                pass  # No writer yet, or a journal copied without its lock.
            else:
                fcntl.flock(lock, fcntl.LOCK_SH)
            for path in [*reversed(rotated(directory)), directory / FILE]:
                try:
                    logs.append(files.enter_context(path.open("rb")))
                except FileNotFoundError:
                    pass
        for log in logs:
            for line in log:
                try:
                    entry = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(entry, dict):
                    yield entry
