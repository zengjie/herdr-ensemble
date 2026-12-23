"""Report changes from the survey on the watching ensemble's own board."""
from __future__ import annotations

import json
import os
import re
import shlex
import time
from collections import Counter
from datetime import datetime
from math import ceil

from . import ops, store, survey
from .hc import CONDUCTOR_LABEL, Hc, HcError
from .messages import msg, using_language
from .store import CONDUCTOR, Ensemble, EnsembleError

FILE = "watch.json"
STARTUP_AGE = 5 * 60
REMIND_AFTER = 24 * 60 * 60
REVIEW_INTERVAL = 6 * 60 * 60
REVIEW_POSTS = 40
RECENTLY_ENDED = 7 * 24 * 60 * 60
FAILURE_THRESHOLD = 3
FAILURE_GROWTH = 3
TERMINAL_SIGNALS = {"without_conductor", "startup_dialogs", "unread_mentions"}
# These count things that happened; the others describe a condition that still holds.
EVENT_SIGNALS = {"failures", "returned_tasks", "conductor_hands_on"}


def state(e: Ensemble) -> dict:
    return e._read(FILE, {})


def _review_baseline(e: Ensemble, now: float) -> dict:
    return {"since": now, "positions": {other.id: other.last_seq() for other in store.all_ensembles()
                                       if other.id != e.id}}


def configure(e: Ensemble, action: str, terminal: str | None, *, note: str | None = None) -> None:
    if action in ("status", "brief"):
        ops.require_conductor(e, terminal, "watch")
        return
    with e.lock():
        ops.require_conductor(e, terminal, "watch")
        if e.meta().get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        current = state(e) or {"board_seq": e.last_seq()}
        if action == "reviewed":
            review = _review_baseline(e, time.time())
            current["review"] = {**review, "reviewed_at": review["since"], "note": note}
            current.pop("briefs", None)
        else:
            current["enabled"] = action == "on"
            if action == "on" and "review" not in current:
                current["review"] = _review_baseline(e, time.time())
        e._write(FILE, current)


BRIEF_OPENING = "Find where agents get stuck using Ensemble"


def _survey_names(e: Ensemble, text: str) -> list[str]:
    """The report files that a brief from `brief` asks its reviewer to write.

    Only that brief counts: it opens with BRIEF_OPENING and gives the path in its
    "Save the English report to <path>, the only file you may write" instruction.
    A later brief that only cites the report, such as a fix task quoting its
    findings, does not (E-205)."""
    text = text or ""
    if BRIEF_OPENING not in text:
        return []
    return re.findall(rf"Save the English report to {re.escape(str(e.path))}/(survey-\d{{4}}-\d\d-\d\d-\d{{6}}\.md), "
                      r"the only file you may write", text)


def accepted(e: Ensemble, brief_text: str, task_id: str, now: float) -> str | None:
    """Accepting a review task given the text of `ens watch brief` counts as `ens watch reviewed`.

    The task's brief names the report file the watch brief asked for. The new counting
    starts where that brief's window ended, so posts written while the review ran stay
    unreviewed. The caller holds the ensemble lock. Returns a line for the accept post."""
    names = _survey_names(e, brief_text)
    if not names:
        return None
    current = state(e) or {"board_seq": e.last_seq()}
    briefs = current.get("briefs", {})
    review = briefs.get(names[0]) or _review_baseline(e, now)
    current["review"] = {"since": review["since"], "positions": review["positions"], "reviewed_at": now,
                         "note": f"ens accept {task_id}"}
    # Briefs printed before this one cover less; later ones stay pending.
    current["briefs"] = {name: b for name, b in briefs.items() if b["since"] > review["since"]}
    e._write(FILE, current)
    return msg("watch_reviewed_on_accept", _review_time(review["since"]))


def status(e: Ensemble) -> str:
    current = state(e)
    stamp = current.get("last_run")
    when = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S") if stamp is not None else msg("watch_never")
    return msg("watch_status", msg("watch_on" if current.get("enabled") else "watch_off"), when)


def _review_time(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).astimezone().isoformat(sep=" ", timespec="seconds")


def _review_activity(e: Ensemble, review: dict, now: float) -> list[dict]:
    if not review:
        return []
    rows = []
    since, positions = review["since"], review["positions"]
    for other in store.all_ensembles():
        if other.id == e.id:
            continue
        meta = other.meta()
        ended = survey._timestamp(meta.get("ended_at")) if meta.get("ended") else None
        if meta.get("ended") and (ended is None or not max(int(since), now - RECENTLY_ENDED) <= ended <= now):
            continue
        start = positions.get(other.id, 0)
        posts = other.posts(start)
        created = survey._timestamp(meta.get("created"))
        completed = other.id not in positions and ended is not None and created is not None and int(since) <= created <= ended
        count = sum(post.get("kind") != "watch" for post in posts)
        if count or completed:
            rows.append({"ensemble": other, "directory": meta.get("cwd") or ".", "posts": count,
                         "start": start, "last": posts[-1]["seq"] if posts else start, "completed": completed})
    return rows


def _review_program(e: Ensemble, hc: Hc) -> str | None:
    conductor = e.members().get(CONDUCTOR, {})
    if conductor.get("conductor_program"):
        return conductor["conductor_program"]
    # Old rosters did not record the program. Only trust a terminal still
    # labelled for this ensemble, since terminal addresses can be reused.
    if terminal := conductor.get("terminal"):
        try:
            info = hc.get(terminal) or {}
        except HcError:
            return None
        if (info.get("labels") or {}).get(CONDUCTOR_LABEL) == e.id:
            return ops.conductor_program(info)
    return None


def review_status(e: Ensemble, now: float) -> str:
    review = state(e).get("review", {})
    reviewed = review.get("reviewed_at")
    lines = [msg("watch_last_review", _review_time(reviewed) if reviewed is not None else msg("watch_not_reviewed"))]
    if review.get("note"):
        lines.append(msg("watch_review_note", review["note"]))
    if review:
        lines.append(msg("watch_review_since", _review_time(review["since"])))
    rows = _review_activity(e, review, now)
    lines.append(msg("watch_review_total", sum(row["posts"] for row in rows),
                     sum(row["completed"] for row in rows)))
    lines.extend(msg("watch_review_count", row["ensemble"].id, row["posts"]) for row in rows)
    return "\n".join(lines)


def brief(e: Ensemble, hc: Hc, now: float) -> str:
    review = state(e).get("review", {})
    rows = _review_activity(e, review, now)
    if not rows:
        return "No ensembles have unreviewed activity."
    scope = []
    for row in rows:
        other = row["ensemble"]
        program = _review_program(other, hc) or "unknown"
        positions = f"board #{row['start'] + 1} through #{row['last']}" if row["last"] > row["start"] else "no new board positions"
        completed = " | started and ended in this window" if row["completed"] else ""
        scope.append(f"- {other.id} | directory {row['directory']} | conductor program {program} | "
                     f"{row['posts']} new posts | {positions}{completed} | state {other.path}")
    listing = "\n".join(scope)
    suffix = datetime.fromtimestamp(now).strftime("%Y-%m-%d-%H%M%S")
    path = e.path / f"survey-{suffix}.md"
    # Remember where this review's window ends: accepting the task that carries
    # this brief moves the baseline here (see accepted).
    with e.lock():
        current = state(e) or {"board_seq": e.last_seq()}
        briefs = {name: b for name, b in current.get("briefs", {}).items() if now - b["since"] < RECENTLY_ENDED}
        current["briefs"] = {**briefs, path.name: _review_baseline(e, now)}
        e._write(FILE, current)
    return f"""{BRIEF_OPENING} and rank the findings by cost to the user.
Review window: {_review_time(review["since"])} to {_review_time(now)}.
Review these ensembles and use {e.id} as a comparison for watch reports and fix history.
{listing}

Evidence to read:
- Under {store.state_root()}, read ensemble.json, board.jsonl, tasks.json, members.json, delivery.log and usage.jsonl where available. Read the Scribe's [watch] posts in {e.path}/board.jsonl for mechanical signals.
- Use `ens status --read-only -e <id>` for open ensembles. Use `hc get <terminal>` and `hc read <terminal>` on their conductor and member terminals. List available terminals with `hc ls` and look for agent terminals outside the rosters where an attempt to start an ensemble failed before ens could log it, such as “command not found: ens” or a sandbox denial.
- Search Codex JSONL logs under ~/.codex/sessions/YYYY/MM/DD/ and Claude Code JSONL logs under ~/.claude/projects/<project>/. Search by ensemble ID, directory and time, including sessions that started before the window. Read the surrounding tool calls and results. Quote only the relevant evidence.

What to check:
- Compare the original user request, the scope, the member briefs and the accepted work. Look for scope silently narrowed, instructions misunderstood, commands the conductor gave the user that would fail, and accepted work that misses requirements.
- Read the evidence behind command failures and retries, blocked dialogs, absent conductors, returned tasks, unread mentions and repeated openings. Check delays after delivery, polling and workarounds. Look for failed starts that have no usage entry and report how you found them.
- Distinguish observed evidence from inference. Mark behavior already fixed and cite the fix when known.

Read only. Do not reproduce failures, change ensemble or terminal state, or run hc send, hc keys or hc kill. Save the English report to {path}, the only file you may write. Use a ranked list with the impact, observed count, evidence pointers (ensemble ID and board post number, terminal ID, or log path and timestamp), and confidence for each finding. Include the command and relevant output when available, and state what you could not verify. After saving, use the board only to post `@conductor [done]` with the report path and up to five top findings with evidence and confidence."""


def _signals(report, after=lambda identity: float("-inf"), now=None):
    """Yield identity, current count, ensemble, age and summary.

    Event signals count only what happened later than after(identity); their age
    is that of the oldest event counted."""
    now = time.time() if now is None else now
    terminals = report.get("terminals", {})

    def location(ens_id, name, terminal=None):
        terminal = terminal or terminals.get(ens_id, {}).get(name)
        address = f"{ens_id}/{name}"
        return f"{address} ({terminal})" if terminal else address

    for row in report["failures"]:
        if row["command"] == "post" and row["error"] == "done_unread":
            continue
        callers = row["callers"]
        if len(callers) < FAILURE_THRESHOLD and all(c["count"] < FAILURE_THRESHOLD for c in callers):
            continue
        ens_id = callers[0]["ensemble"]
        if ens_id not in terminals:
            continue
        error = row["error"] or "failure"
        if row["refusal"]:
            error += f": {row['refusal']}"
        guessed = " ".join(([row["attempted"]] if row.get("attempted") else []) + list(row.get("unknown_options") or []))
        key = ("failures", ens_id, row["command"], row["error"], row["refusal"], guessed)
        label = f" ({guessed})" if guessed else ""
        since = after(key)
        new = [(c["caller"], [t for t in c["times"] if t > since]) for c in callers]
        times = [t for _, stamps in new for t in stamps]
        if not times:
            continue
        where = ", ".join(location(ens_id, caller) for caller, stamps in new if stamps)
        yield key, len(times), ens_id, int(now - min(times)), \
            f"{where} — {row['command'] or 'ens'} [{error}]{label} ×{len(times)}"
    for row in report["startup_dialogs"]:
        age = row["age_seconds"]
        if age < STARTUP_AGE:
            continue
        ens_id, member, terminal, dialog = (row[k] for k in ("ensemble", "member", "terminal", "dialog"))
        yield ("startup_dialogs", ens_id, member, terminal, dialog), 1, ens_id, age, \
            f"{location(ens_id, member, terminal)} — {dialog} dialog"
    for row in report["without_conductor"]:
        ens_id = row["ensemble"]
        terminal = terminals[ens_id].get(CONDUCTOR)
        yield ("without_conductor", ens_id, terminal), 1, ens_id, row["age_seconds"], \
            f"{location(ens_id, CONDUCTOR)} — no live conductor"
    for row in report["returned_tasks"]:
        ens_id, task, count = row["ensemble"], row["task"], row["count"]
        where = location(ens_id, row["member"]) if row["member"] else ens_id
        key = ("returned_tasks", ens_id, task)
        since = after(key)
        times = [t for t in row["times"] if t > since]
        if not times:
            continue
        total = f" ({count} in total)" if count > len(times) else ""
        yield key, len(times), ens_id, int(now - min(times)), \
            f"{where} — {task} returned ×{len(times)}{total}"
    for row in report["unread_mentions"]:
        ens_id, member, post = row["ensemble"], row["member"], row["post"]
        yield ("unread_mentions", ens_id, member, post), 1, ens_id, row["age_seconds"], \
            f"{location(ens_id, member)} — unread mention #{post}"
    for row in report.get("conductor_hands_on", []):
        ens_id = row["ensemble"]
        key = ("conductor_hands_on", ens_id)
        since = after(key)
        new = [(kind, t) for kind, t in zip(row["kinds"], row["times"]) if t > since]
        if not new:
            continue
        counts = Counter(kind for kind, _ in new)
        parts = [f"read project files ×{counts['conductor_research']}" if counts["conductor_research"] else "",
                 f"worked without ens ×{counts['conductor_work']}" if counts["conductor_work"] else ""]
        yield key, len(new), ens_id, int(now - min(t for _, t in new)), \
            f"{location(ens_id, CONDUCTOR)} — reminded to hand research to a member: {', '.join(p for p in parts if p)}"
    for row in report["nearby_openings"]:
        ids = row["ensembles"]
        yield ("nearby_openings", row["directory"], *ids), 1, ids[0], row["age_seconds"], \
            f"{', '.join(ids)} — opened within an hour in the same directory"


def check(e: Ensemble, hc, now: float) -> None:
    current = state(e)
    if not current.get("enabled"):
        return
    interval = float(os.environ.get("ENSEMBLE_WATCH_INTERVAL", "900"))
    last = current.get("last_run")
    if last is not None and 0 <= now - last < interval:
        return
    if e.meta().get("ended"):
        return

    window = max(70 * 60, ceil(interval))
    report = survey.collect(None, window, hc=hc, now=now, watching=e.id)
    review = current.get("review")
    if review is None:
        review = _review_baseline(e, now)
    last_due = current.get("last_review_due")
    rows = []
    if now - review["since"] >= REVIEW_INTERVAL and (last_due is None or now - last_due >= REVIEW_INTERVAL):
        rows = _review_activity(e, review, now)
    enough_activity = sum(row["posts"] for row in rows) >= REVIEW_POSTS or any(row["completed"] for row in rows)
    if enough_activity:
        for row in rows:
            row["program"] = _review_program(row["ensemble"], hc)
    with e.lock():
        if state(e) != current or e.meta().get("ended"):
            return
        members = e.members()
        if CONDUCTOR not in members or members[CONDUCTOR].get("dismissed"):
            return
        previous = current.get("reported", {})
        # A shutdown between appending the post and replacing watch.json leaves
        # the report on the board. Recover its keys before deciding what to send.
        for post in e.posts(current["board_seq"]):
            if post.get("kind") == "watch":
                previous.update(post["watch_reported"])
                if "watch_review_due_at" in post:
                    last_due = max(last_due or 0, post["watch_review_due_at"])
        # Keep what was reported even while nothing new shows, or the same events
        # would count again. After REMIND_AFTER the floor below covers them.
        reported = {key: value for key, value in previous.items()
                    if json.loads(key)[0] in EVENT_SIGNALS and now - value[1] < REMIND_AFTER}

        def after(identity):
            old = previous.get(json.dumps(identity))
            return max(old[1] if old else float("-inf"), now - max(REMIND_AFTER, window))

        if report["terminal_checks"] == "unavailable":
            reported.update((key, value) for key, value in previous.items()
                            if json.loads(key)[0] in TERMINAL_SIGNALS)
        lines, changes = [], {}
        details = {}
        for identity, count, ens_id, age, description in _signals(report, after, now):
            openings = identity[0] == "nearby_openings"
            key = json.dumps(identity[:2] if openings else identity)
            old = previous.get(key)
            if old and now - old[1] < REMIND_AFTER:
                if openings:
                    changed = bool(set(identity[2:]) - set(old[2]))
                elif identity[0] in EVENT_SIGNALS:
                    changed = count >= (FAILURE_GROWTH if identity[0] == "failures" else 1)
                else:
                    changed = count > old[0]
                if not changed:
                    reported[key] = [*old[:2], identity[2:]] if openings else old
                    continue
            stamp = datetime.fromtimestamp(now - age).strftime("%Y-%m-%d %H:%M:%S") if age is not None else "unknown"
            lines.append(f"- {description} (since {stamp})")
            details[ens_id] = max(details.get(ens_id, window), (age or 0) + 1)
            changes[key] = reported[key] = [count, now, identity[2:]] if openings else [count, now]
        board_seq = e.last_seq()
        due = enough_activity and (last_due is None or now - last_due >= REVIEW_INTERVAL)
        if lines or due:
            commands = [f"`ens survey -e {shlex.quote(ens_id)} --since {ceil(seconds / 60)}m`"
                        for ens_id, seconds in details.items()]
            with using_language(e.meta().get("lang", "zh")):
                body = ["Local ensemble signals", *lines, *commands] if lines else []
                fields = {}
                if due:
                    last_due = fields["watch_review_due_at"] = now
                    body.append(msg("watch_review_due"))
                    for row in rows:
                        other = row["ensemble"]
                        program = row["program"] or msg("watch_program_unknown")
                        body.append(msg("watch_review_row", other.id, row["directory"], program, row["posts"]))
                    body.append("`ens watch brief`")
                ops._append(e, members, msg("scribe"),
                            "@conductor [watch] " + "\n".join(body),
                            kind="watch", notify=[CONDUCTOR], watch_reported=changes, **fields)
        e._write(FILE, {**current, "last_run": now, "reported": reported,
                        "review": review, "last_review_due": last_due, "board_seq": board_seq + bool(lines or due)})
