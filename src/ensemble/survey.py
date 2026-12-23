"""Read local state and current terminal status to summarize signs of friction."""
from __future__ import annotations

import os
import re
import shutil
import time
from collections import Counter, defaultdict
from datetime import datetime

from . import ops, store, usage, wait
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
        dialog = ops.startup_dialog(ens_id, name, member, hc.get(member["terminal"]) or {})
        if dialog:
            stamp = _timestamp(dialog["at"])
            # A prompt without a timestamp may have been first observed by this check.
            if stamp is not None and cutoff <= min(now, stamp):
                waiting.append({"ensemble": ens_id, "member": name, "dialog": f"startup/{dialog['kind']}",
                                "terminal": dialog["terminal"], "age_seconds": _age(now, stamp),
                                **({"cwd": dialog["cwd"]} if "cwd" in dialog else {})})
    return waiting


def _failures(directories, cutoff: float, now: float, *, watching: str | None = None) -> tuple[list[dict], list[dict]]:
    groups = {}
    first = {}
    times = defaultdict(list)
    retries = defaultdict(Counter)
    for directory in directories:
        for entry in usage.entries(directory):
            stamp = entry.get("time")
            if not isinstance(stamp, (int, float)) or not cutoff <= stamp <= now or not entry.get("exit_code"):
                continue
            command = entry.get("command")
            error = entry.get("error")
            code = entry["exit_code"]
            if command == "post" and error == "done_unread":
                continue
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
            if watching and ens_id == watching and role == "conductor":
                continue
            line = entry.get("error_line")
            refusal = command == "quip" and code == 1 and error in ("quip_refused", "NonzeroExit")
            guess = (entry.get("attempted"), tuple(entry.get("unknown_options") or ())) if error == "ArgumentError" else (None, ())
            key = (ens_id if watching else None, command, error, line if refusal else None, *guess)
            group = groups.setdefault(key, (line, Counter()))
            if watching:
                first[key] = min(stamp, first.get(key, stamp))
                times[key, ens_id, caller, role].append(stamp)
            group[1][ens_id, caller, role] += 1
            if not refusal and role in ("conductor", "member"):
                retries[ens_id, caller, role, command, tuple(options)][error] += 1
    failures = [
        {"command": command, "error": error, "error_line": line, "count": sum(callers.values()),
         "attempted": attempted, "unknown_options": list(unknown),
         **({"age_seconds": _age(now, first[ens_id, command, error, refusal, attempted, unknown]), "refusal": refusal} if watching else {}),
         "callers": [{"ensemble": ens, "caller": caller, "role": role, "count": count,
                      **({"times": times[(ens_id, command, error, refusal, attempted, unknown), ens, caller, role]}
                         if watching else {})}
                     for (ens, caller, role), count in callers.most_common()]}
        for (ens_id, command, error, refusal, attempted, unknown), (line, callers) in groups.items()
    ]
    repeated = [
        {"ensemble": ens, "caller": caller, "role": role, "command": command,
         "options": list(options), "errors": dict(errors.most_common()), "count": errors.total()}
        for (ens, caller, role, command, options), errors in retries.items() if errors.total() >= 2
    ]
    failures.sort(key=lambda row: (-row["count"], row["command"] or "", row["error"] or ""))
    repeated.sort(key=lambda row: -row["count"])
    return failures, repeated


def _conductor(hc, terminal, posts, now, report):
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
        return {"age_seconds": _age(now, stamp)}
    return None


def _waiting_share(e, posts, now):
    from .share import _WAIT

    # A request post survives completion. Only the caller's transient directory
    # exists during the wait, and a crashed caller can leave one behind.
    request = next((p for p in reversed(posts) if p.get("kind") == "share_request"), None)
    if request:
        age = _age(now, request.get("time"))
        match = re.search(r"--done (share-[a-z0-9_]+)\b", request["text"])
        if match and age is not None and age < _WAIT:
            directory = e.path / match[1]
            if directory.is_dir() and not (directory / "done").exists():
                return {"kind": "share", "age_seconds": age}


def pending(*, hc: Hc, now: float) -> dict:
    """Read only the open boards. One corrupt file must not hide other projects."""
    report = {"ensembles": [], "terminal_checks": "ok"}
    root = store.state_root()
    try:
        paths = sorted(root.iterdir(), reverse=True)
    except FileNotFoundError:
        return report
    # all_ensembles sorts by metadata before we can catch individual read errors.
    for path in paths:
        if not path.is_dir():
            continue
        e = store.Ensemble(path)
        group = {"id": e.id, "items": []}
        try:
            try:
                (path / "ensemble.json").stat()
            except FileNotFoundError:
                if not e.board_path.exists():
                    continue
            meta = e.meta()
            if meta.get("ended"):
                continue
            for field in ("title", "cwd"):
                if meta.get(field) is not None and not isinstance(meta[field], str):
                    raise ValueError
                group[field] = meta.get(field)
            if not meta or not (path / "members.json").is_file() or not e.board_path.is_file():
                raise ValueError
            members = e.members()
            posts = e.posts()
            conductor = members.get(store.CONDUCTOR, {})
            terminal = conductor.get("terminal") if not conductor.get("dismissed") else None
            if terminal is not None and not isinstance(terminal, str):
                raise ValueError
            owner = {"member": store.CONDUCTOR, "terminal": terminal}
            items = group["items"]
            if loss := _conductor(hc, terminal, posts, now, report):
                items.append({"kind": "orphan", **owner, **loss})
            for q, post in ops.questions(posts).items():
                if not isinstance(post["text"], str):
                    raise ValueError
                items.append({"kind": "ask", **owner, "q": q, "text": post["text"][:160],
                              "age_seconds": _age(now, post.get("time"))})
            if share := _waiting_share(e, posts, now):
                items.append({**owner, **share})
            roster = [(e.id, name, m) for name, m in members.items()
                      if name != store.CONDUCTOR and not m.get("dismissed") and m.get("terminal")]
            try:
                for row in _startup(hc, roster, float("-inf"), now):
                    items.append({"kind": row["dialog"].removeprefix("startup/"), "member": row["member"],
                                  "terminal": row["terminal"], "age_seconds": row["age_seconds"]})
            except HcError:
                report["terminal_checks"] = "unavailable"
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            group["unreadable"] = True
        if group["items"] or group.get("unreadable"):
            report["ensembles"].append(group)
    return report


def collect(selected: store.Ensemble | None, since: int | None, *, hc: Hc, now: float,
            watching: str | None = None) -> dict:
    ensembles = [selected] if selected else store.all_ensembles()
    if watching:
        ensembles = [e for e in ensembles if not e.meta().get("ended", True)]
    cutoff = now - since if since is not None else float("-inf")
    directories = [e.path for e in ensembles]
    if selected is None and not watching:
        directories.append(store.state_root())
    failures, repeated = _failures(directories, cutoff, now, watching=watching)
    if watching:
        # Older ongoing problems still matter. Only the failure journal rolls over.
        cutoff = float("-inf")
    fast = [entry for d in directories for entry in usage.entries(d)
            if entry.get("fast_accept") and cutoff <= entry.get("time", float("-inf")) <= now]
    with_statement = sum(1 for entry in fast if entry.get("opened"))
    report = {"fast_accepts": len(fast), "fast_accepts_opened": with_statement, "without_conductor": [], "failures": failures, "repeated_failures": repeated, "startup_dialogs": [],
              "returned_tasks": [], "unread_mentions": [], "unacted_done": [],
              "nearby_openings": [], "missing_scope": [], "conductor_hands_on": [], "terminal_checks": "ok"}
    openings = defaultdict(list)
    roster = []
    for e in ensembles:
        meta = e.meta()
        if watching and meta.get("ended", True):
            continue
        opened = _timestamp(meta.get("created"))
        if opened is not None and cutoff <= opened <= now and meta.get("cwd"):
            openings[os.path.realpath(meta["cwd"])].append((opened, e.id))
        if not meta.get("ended") and not meta.get("scope"):
            report["missing_scope"].append({"ensemble": e.id})

        members = {} if meta.get("ended") else {
            name: member for name, member in e.members().items() if not member.get("dismissed")
        }
        if watching:
            report.setdefault("terminals", {})[e.id] = {name: member.get("terminal") for name, member in members.items()}
        roster.extend((e.id, name, member) for name, member in members.items()
                      if name != store.CONDUCTOR and member.get("terminal"))
        posts = e.posts()
        without_conductor = False
        if not meta.get("ended"):
            terminal = members.get(store.CONDUCTOR, {}).get("terminal")
            loss = _conductor(hc, terminal, posts, now, report)
            without_conductor = loss is not None
            if without_conductor:
                report["without_conductor"].append({
                    "ensemble": e.id, "members_present": sum(n != store.CONDUCTOR for n in members),
                    **loss, "directory": meta.get("cwd") or ".",
                })
        tasks = e.tasks()["tasks"]
        pending = {task["result_seq"] for task in tasks
                   if not meta.get("ended") and task["state"] == "reported" and task.get("result_seq")}
        active = {task["id"]: task.get("owner") for task in tasks if task["state"] not in ("accepted", "dropped")}
        returns = Counter()
        returned_at = defaultdict(list)
        # 场记提醒指挥「把调查交给成员」的次数：读了很多项目文件（conductor_research）或很久没跑 ens（conductor_work）
        hands_on = Counter()
        hands_on_times, hands_on_kinds = [], []
        for post in posts:
            stamp = _timestamp(post.get("time"))
            if stamp is None or not cutoff <= stamp <= now:
                continue
            if post.get("kind") in ("conductor_research", "conductor_work"):
                hands_on[post["kind"]] += 1
                hands_on_times.append(stamp)
                hands_on_kinds.append(post["kind"])
            if post.get("kind") == "return" and (task := post.get("task")):
                returns[task] += 1
                if watching:
                    returned_at[task].append(stamp)
            age = int(now - stamp)
            if age < STALE_SECONDS:
                continue
            # A watch report must never become a signal for another watch.
            mentions = () if watching and post.get("kind") == "watch" else post.get("mentions", ())
            for name in mentions:
                if without_conductor and name == store.CONDUCTOR:
                    continue
                if (name in members and members[name].get("last_read_seq", 0) < post["seq"]
                        and post["seq"] not in (members[name].get("read_mentions") or ())):
                    report["unread_mentions"].append({"ensemble": e.id, "member": name,
                                                      "post": post["seq"], "age_seconds": age,
                                                      **({"terminal": members[name].get("terminal")} if watching else {})})
            if post["seq"] in pending and ops.leading_tag_is_done(post, post["agent"]):
                report["unacted_done"].append({"ensemble": e.id, "task": post["task"], "post": post["seq"],
                                               "member": post["agent"], "age_seconds": age})
        if hands_on:
            report["conductor_hands_on"].append({
                "ensemble": e.id, "research": hands_on["conductor_research"], "work": hands_on["conductor_work"],
                "count": sum(hands_on.values()), "age_seconds": _age(now, hands_on_times[-1]),
                **({"times": hands_on_times, "kinds": hands_on_kinds} if watching else {})})
        for task, count in returns.most_common():
            if count < 2 or (watching and task not in active):
                continue
            row = {"ensemble": e.id, "task": task, "count": count}
            if watching:
                row.update(member=active[task], times=returned_at[task])
            report["returned_tasks"].append(row)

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
                **({"age_seconds": _age(now, nearby[0][0])} if watching else {}),
            })
    if watching:
        report["unread_mentions"] = _not_working(hc, report["unread_mentions"], report)
    if not watching:
        report["pace"] = _pace(ensembles, selected, cutoff, now)
        report["posts"] = _posts(ensembles, selected, cutoff, now)
    try:
        if not roster and shutil.which(hc.binary) is None:
            report["terminal_checks"] = "unavailable"
        report["startup_dialogs"] = _startup(hc, roster, cutoff, now)
    except HcError:
        report["terminal_checks"] = "unavailable"
    return report


def _not_working(hc, rows: list[dict], report: dict) -> list[dict]:
    """场记巡查只报回合已经结束的成员没读的点名。

    成员按规矩只在发 [done] 前读一次看板，指挥不急的点名也要等它这一轮结束才送进终端；终端还报 working 时
    没读是正常的（12-22 的 #2313 和 12-21 的 #2129，两次都是在干活的成员，没有一次真卡住）。指挥的点名照旧报。
    hc 读不到时照旧报，并记下终端检查不可用。"""
    states: dict[str, str | None] = {}
    kept = []
    for row in rows:
        terminal = row.pop("terminal", None)
        if row["member"] != store.CONDUCTOR and terminal:
            if terminal not in states:
                try:
                    states[terminal] = ((hc.get(terminal) or {}).get("status") or {}).get("state")
                except HcError:
                    report["terminal_checks"] = "unavailable"
                    states[terminal] = None
            if states[terminal] == "working":
                continue
        kept.append(row)
    return kept


def _pace(ensembles, selected, cutoff: float, now: float) -> list[dict]:
    """每场合奏的节奏，以及每位成员 ens read 的次数和其中没读到新东西的次数。场记不用这一节。"""
    from . import pace

    rows = []
    for e in ensembles:
        if not selected and e.meta().get("ended"):
            continue
        reads = defaultdict(lambda: [0, 0])
        for entry in usage.entries(e.path):
            stamp = entry.get("time")
            if (entry.get("command") != "read" or entry.get("role") != "member" or entry.get("exit_code")
                    or not isinstance(stamp, (int, float)) or not cutoff <= stamp <= now):
                continue
            row = reads[entry.get("caller")]
            row[0] += 1
            row[1] += bool(entry.get("empty_read"))
        numbers = pace.numbers(e)
        if not numbers["accepted"] and not reads:
            continue
        rows.append({"ensemble": e.id, **numbers,
                     "reads": [{"member": name, "reads": total, "empty": empty}
                               for name, (total, empty) in sorted(reads.items(), key=lambda item: -item[1][0])]})
    return rows


def _posts(ensembles, selected, cutoff: float, now: float) -> list[dict]:
    """The post-length trial: how long delivery posts are, how often the nudge fired, and whether
    attachments are read (by someone other than their author, with ens show --attach)."""
    from . import notes

    limit = notes.limits()[0]
    rows = []
    for e in ensembles:
        if not selected and e.meta().get("ended"):
            continue
        lengths, nudged, written, read = [], 0, {}, set()
        reads = []
        for entry in usage.entries(e.path):
            stamp = entry.get("time")
            if entry.get("exit_code") or not isinstance(stamp, (int, float)) or not cutoff <= stamp <= now:
                continue
            post = entry.get("post")
            if isinstance(post, dict) and entry.get("command") in ("post", "return"):
                if post.get("kind") in notes.DELIVERY_TAGS:
                    lengths.append(int(post.get("length") or 0))
                nudged += bool(post.get("nudged"))
                if post.get("attachments"):
                    written[post.get("seq")] = (entry.get("caller"), int(post["attachments"]))
            if isinstance(entry.get("attach_read"), list):
                reads.append((entry.get("caller"), entry["attach_read"]))
        for caller, seqs in reads:
            read.update(seq for seq in seqs if seq in written and written[seq][0] != caller)
        if not lengths and not written:
            continue
        lengths.sort()
        count = len(lengths)
        attachments = sum(n for _, n in written.values())
        rows.append({
            "ensemble": e.id, "delivery_posts": count,
            "median": lengths[(count - 1) // 2] if count else None,
            "p90": lengths[max(0, -(-9 * count // 10) - 1)] if count else None,
            "limit": limit, "over_share": round(100 * sum(n > limit for n in lengths) / count) if count else 0,
            "nudged": nudged, "attachments": attachments,
            "attachments_read": sum(written[seq][1] for seq in read),
        })
    return rows


def _print_posts(row: dict) -> None:
    share = f"{round(100 * row['attachments_read'] / row['attachments'])}%" if row["attachments"] else "-"
    print(f"  {row['ensemble']} | " + msg("survey_posts_row", row["delivery_posts"], row["median"] if row["median"] is not None else "-",
                                          row["p90"] if row["p90"] is not None else "-", row["limit"], row["over_share"],
                                          row["nudged"], row["attachments"], row["attachments_read"], share))


def _print_pace(row: dict) -> None:
    from . import pace

    print(f"  {row['ensemble']} | " + msg("status_pace", row["accepted"], row["members"], row["recent"],
                                          pace.minutes_text(row["median_minutes"]), pace.minutes_text(row["p75_minutes"]),
                                          row["single_task"], pace.roles_text(row["roles"])))
    reads = row["reads"]
    if reads:
        total, empty = sum(r["reads"] for r in reads), sum(r["empty"] for r in reads)
        print("    " + msg("survey_reads", total, empty, round(100 * empty / total)))
        for r in reads[:10]:
            print(f"    {r['member']}: " + msg("survey_reads", r["reads"], r["empty"], round(100 * r["empty"] / r["reads"])))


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


def dialog_line(name: str, kind: str, terminal: str, age: int | None) -> str:
    return msg("terminal_dialog", name, msg(f"dialog_{kind}"), _elapsed(age), terminal)


def print_report(report: dict) -> None:
    found = False
    for key, items in report.items():
        if key == "fast_accepts":
            if items:
                found = True
                print(msg("survey_fast_accepts", items, report["fast_accepts_opened"], items - report["fast_accepts_opened"]))
            continue
        if key == "fast_accepts_opened":
            continue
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
                guessed = ([f"tried {row['attempted']}"] if row.get("attempted") else []) + list(row.get("unknown_options") or [])
                detail = f" | {' '.join(guessed)}" if guessed else ""
                print(f"  {row['command'] or 'ens'} [{row['error']}] ×{row['count']} | {row['error_line']}{detail} | {callers}")
            elif key == "repeated_failures":
                command = " ".join([row["command"] or "ens", *row["options"]])
                errors = msg("separator").join(f"{error} ×{count}" for error, count in row["errors"].items())
                print(f"  {_caller(row)} | {command} ×{row['count']} | {errors}")
            elif key == "nearby_openings":
                print(f"  {row['directory']} | ×{row['count']} | {row['first_started']} – {row['last_started']}"
                      f" | {' / '.join(row['ensembles'])}")
            elif key == "pace":
                _print_pace(row)
            elif key == "posts":
                _print_posts(row)
            elif key == "startup_dialogs":
                print("  " + dialog_line(f"{row['ensemble']}/{row['member']}", row["dialog"].split("/")[1],
                                         row["terminal"], row["age_seconds"]))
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
