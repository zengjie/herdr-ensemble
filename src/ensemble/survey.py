"""Read local state and current terminal status to summarize signs of friction."""
from __future__ import annotations

import os
import re
import shutil
import time
from collections import Counter, defaultdict
from datetime import datetime

from . import agents, ops, store, usage, wait
from .hc import Hc, HcError
from .messages import msg

STALE_SECONDS = 30 * 60
OPEN_WINDOW = 60 * 60


def duration(value: str) -> int:
    import argparse

    match = re.fullmatch(r"([1-9][0-9]{0,8})([smhd])", value)
    if match is None:
        raise argparse.ArgumentTypeError(msg("survey_duration"))
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]]


def _timestamp(value) -> float | None:
    if isinstance(value, (int, float)):
        return value / 1000 if value >= 10**12 else value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _age(now: float, value) -> int | None:
    stamp = _timestamp(value)
    return max(0, int(now - stamp)) if stamp is not None else None


def _startup(hc: Hc, roster: list, cutoff: float, now: float) -> list[dict]:
    waiting = []
    for ens_id, name, member in roster:
        info = hc.get(member["terminal"]) or {}
        if info.get("state") != "live":
            continue
        dialogs = {key: record for key, record in (info.get("records") or {}).items()
                   if key.startswith("startup/") and record.get("state") == "blocked"}
        if agents.trust_prompt(info) == member.get("agent") and member.get("agent"):
            dialogs.setdefault("startup/trust", info.get("status") or {})
        for key, record in dialogs.items():
            note = member.get("startup_prompt") or {}
            observed = (record.get("updated_at") or record.get("at")
                        or (note.get("at") if key == "startup/trust" and note.get("kind") == "trust" else None))
            if cutoff != float("-inf"):
                stamp = _timestamp(observed)
                if stamp is None or not cutoff <= stamp <= now:
                    continue
            waiting.append({"ensemble": ens_id, "member": name, "dialog": key,
                            "age_seconds": _age(now, observed)})
    return waiting


def _failures(directories, cutoff: float, now: float) -> tuple[list[dict], list[dict]]:
    groups = {}
    retries = defaultdict(Counter)
    for directory in directories:
        for entry in usage.entries(directory):
            stamp = entry.get("time")
            if not isinstance(stamp, (int, float)) or not cutoff <= stamp <= now or not entry.get("exit_code"):
                continue
            command = entry.get("command")
            error = entry.get("error")
            code = entry["exit_code"]
            options = entry.get("options", ())
            # Older journals used NonzeroExit for a wait that reached its deadline.
            if command == "wait" and code == wait.EXIT_TIMEOUT:
                if entry.get("outcome") == "wait_timeout" or (
                    error == "NonzeroExit" and "--timeout" in options
                ):
                    continue
            if command == "wait" and "--follow" in options and code in wait.SIGNAL_EXITS:
                if entry.get("outcome") == "wait_signal" or error in ("NonzeroExit", "KeyboardInterrupt"):
                    continue
            ens_id, caller, role = entry.get("ensemble"), entry.get("caller"), entry.get("role")
            line = entry.get("error_line")
            refusal = command == "quip" and code == 1 and error in ("quip_refused", "NonzeroExit")
            group = groups.setdefault((command, error, line if refusal else None), (line, Counter()))
            group[1][ens_id, caller, role] += 1
            if not refusal and role in ("conductor", "member"):
                retries[ens_id, caller, role, command, tuple(options)][error] += 1
    failures = [
        {"command": command, "error": error, "error_line": line, "count": sum(callers.values()),
         "callers": [{"ensemble": ens, "caller": caller, "role": role, "count": count}
                     for (ens, caller, role), count in callers.most_common()]}
        for (command, error, _), (line, callers) in groups.items()
    ]
    repeated = [
        {"ensemble": ens, "caller": caller, "role": role, "command": command,
         "options": list(options), "errors": dict(errors.most_common()), "count": errors.total()}
        for (ens, caller, role, command, options), errors in retries.items() if errors.total() >= 2
    ]
    failures.sort(key=lambda row: (-row["count"], row["command"] or "", row["error"] or ""))
    repeated.sort(key=lambda row: -row["count"])
    return failures, repeated


def collect(selected: store.Ensemble | None, since: int | None, *, hc: Hc, now: float) -> dict:
    ensembles = [selected] if selected else store.all_ensembles()
    cutoff = now - since if since is not None else float("-inf")
    directories = [e.path for e in ensembles]
    if selected is None:
        directories.append(store.state_root())
    failures, repeated = _failures(directories, cutoff, now)
    report = {"without_conductor": [], "failures": failures, "repeated_failures": repeated, "startup_dialogs": [],
              "returned_tasks": [], "unread_mentions": [], "unacted_done": [],
              "nearby_openings": [], "missing_scope": [], "terminal_checks": "ok"}
    openings = defaultdict(list)
    roster = []
    for e in ensembles:
        meta = e.meta()
        opened = _timestamp(meta.get("created"))
        if opened is not None and cutoff <= opened <= now and meta.get("cwd"):
            openings[os.path.realpath(meta["cwd"])].append((opened, e.id))
        if not meta.get("ended") and not meta.get("scope"):
            report["missing_scope"].append({"ensemble": e.id})

        members = {} if meta.get("ended") else {
            name: member for name, member in e.members().items() if not member.get("dismissed")
        }
        roster.extend((e.id, name, member) for name, member in members.items()
                      if name != store.CONDUCTOR and member.get("terminal"))
        posts = e.posts()
        without_conductor = False
        if not meta.get("ended"):
            terminal = members.get(store.CONDUCTOR, {}).get("terminal")
            loss = ops.conductor_loss(posts, terminal)
            try:
                info = hc.get(terminal) if terminal else None
                without_conductor = not info or info.get("state") != "live"
            except HcError:
                report["terminal_checks"] = "unavailable"
                info = None
                without_conductor = loss is not None
            if without_conductor:
                finished_ms = (info or {}).get("finished_ms") or (loss or {}).get("finished_ms")
                stamp = finished_ms / 1000 if finished_ms is not None else (loss or {}).get("time")
                report["without_conductor"].append({
                    "ensemble": e.id, "members_present": sum(n != store.CONDUCTOR for n in members),
                    "age_seconds": _age(now, stamp), "directory": meta.get("cwd") or ".",
                })
        pending = {task["result_seq"] for task in e.tasks()["tasks"]
                   if not meta.get("ended") and task["state"] == "reported" and task.get("result_seq")}
        returns = Counter()
        for post in posts:
            stamp = _timestamp(post.get("time"))
            if stamp is None or not cutoff <= stamp <= now:
                continue
            if post.get("kind") == "return" and post.get("task"):
                returns[post["task"]] += 1
            age = int(now - stamp)
            if age < STALE_SECONDS:
                continue
            for name in post.get("mentions", ()):
                if without_conductor and name == store.CONDUCTOR:
                    continue
                if name in members and members[name].get("last_read_seq", 0) < post["seq"]:
                    report["unread_mentions"].append({"ensemble": e.id, "member": name,
                                                      "post": post["seq"], "age_seconds": age})
            if post["seq"] in pending and ops.leading_tag_is_done(post, post["agent"]):
                report["unacted_done"].append({"ensemble": e.id, "task": post["task"], "post": post["seq"],
                                               "member": post["agent"], "age_seconds": age})
        report["returned_tasks"].extend({"ensemble": e.id, "task": task, "count": count}
                                        for task, count in returns.most_common() if count >= 2)

    # With -e, compare that ensemble with its neighbors in the same folder.
    if selected and openings:
        for e in store.all_ensembles():
            if e.id == selected.id:
                continue
            meta = e.meta()
            directory = os.path.realpath(meta["cwd"]) if meta.get("cwd") else None
            opened = _timestamp(meta.get("created"))
            if directory in openings and opened is not None and cutoff <= opened <= now:
                openings[directory].append((opened, e.id))
    # Each id contributes its original creation date. Reuse and reopen keep that id.
    for directory, items in sorted(openings.items()):
        items.sort()
        if selected:
            selected_start = next(stamp for stamp, ens_id in items if ens_id == selected.id)
            nearby = [item for item in items if abs(item[0] - selected_start) <= OPEN_WINDOW]
        else:
            nearby = sorted({item for first, second in zip(items, items[1:])
                             if second[0] - first[0] <= OPEN_WINDOW for item in (first, second)})
        if len(nearby) > 1:
            report["nearby_openings"].append({
                "directory": directory, "count": len(nearby),
                "ensembles": [ens_id for _, ens_id in nearby],
                "first_started": datetime.fromtimestamp(nearby[0][0]).isoformat(sep=" ", timespec="seconds"),
                "last_started": datetime.fromtimestamp(nearby[-1][0]).isoformat(sep=" ", timespec="seconds"),
            })
    try:
        if not roster and shutil.which(hc.binary) is None:
            report["terminal_checks"] = "unavailable"
        report["startup_dialogs"] = _startup(hc, roster, cutoff, now)
    except HcError:
        report["terminal_checks"] = "unavailable"
    return report


def _caller(row: dict) -> str:
    role = row["role"]
    name = msg(f"survey_{role}") if role in ("conductor", "outside") else row["caller"]
    return f"{row['ensemble']}/{name}" if row["ensemble"] else name


def _elapsed(seconds: int | None) -> str:
    if seconds is None:
        return msg("survey_unknown_age")
    if seconds < 60:
        return msg("survey_secs", seconds)
    if seconds < 3600:
        return msg("survey_mins", seconds // 60)
    return msg("survey_hours", seconds // 3600, (seconds % 3600) // 60)


def print_report(report: dict) -> None:
    found = False
    for key, items in report.items():
        if key == "terminal_checks" or not items:
            continue
        found = True
        print(msg(f"survey_{key}"))
        for row in items:
            if key == "without_conductor":
                age = row["age_seconds"]
                when = msg("survey_conductor_loss_ago", _elapsed(age)) if age is not None else msg("survey_conductor_loss_unknown")
                print("  " + msg("survey_conductor_loss", row["ensemble"], row["members_present"], when))
                for line in msg("conductor_recover", row["directory"], row["ensemble"]).splitlines():
                    print("    " + line)
            elif key == "failures":
                callers = msg("separator").join(f"{_caller(c)} ×{c['count']}" for c in row["callers"])
                print(f"  {row['command'] or 'ens'} [{row['error']}] ×{row['count']} | {row['error_line']} | {callers}")
            elif key == "repeated_failures":
                command = " ".join([row["command"] or "ens", *row["options"]])
                errors = msg("separator").join(f"{error} ×{count}" for error, count in row["errors"].items())
                print(f"  {_caller(row)} | {command} ×{row['count']} | {errors}")
            elif key == "nearby_openings":
                print(f"  {row['directory']} | ×{row['count']} | {row['first_started']} – {row['last_started']}"
                      f" | {' / '.join(row['ensembles'])}")
            else:
                reference = " ".join(str(row[field]) for field in ("ensemble", "member", "dialog", "task") if field in row)
                if "post" in row:
                    reference += f" #{row['post']}"
                if "count" in row:
                    reference += f" ×{row['count']}"
                if "age_seconds" in row:
                    reference += f" | {_elapsed(row['age_seconds'])}"
                print(f"  {reference}")
    if not found:
        print(msg("survey_empty"))
    if report["terminal_checks"] == "unavailable":
        print(msg("survey_no_hc"))
