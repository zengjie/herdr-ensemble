"""Tasks and the project's own ticket system.

Some projects keep their work in a ticket system of their own (files in the project that say what each
ticket is and what state it is in, and a panel where the user reads them). When ens finds one in the
ensemble's directory it records that in ensemble.json, links tasks to the tickets they work on, moves
ticket states at the points the system expects, refuses to accept or drop a task while a linked ticket
says something that contradicts it, and has the scribe remind the conductor when the two disagree.

All knowledge of a particular system lives in an adapter (``ensemble.trackers``). An adapter is an
object with these members; ``found`` is the dict ``detect`` returned and is stored in ensemble.json:

- ``name``: short identifier stored in ensemble.json.
- ``detect(cwd) -> dict | None``: cheap check of one directory. The dict has at least ``system`` (=
  ``name``), ``label`` (one line for people) and ``root``.
- ``tickets(found) -> list[dict]`` and ``find(found, ref) -> dict | None``: tickets as dicts with ``id``,
  ``path`` (absolute), ``rel``, ``title``, ``kind``, ``state``, ``meaning`` (see MEANINGS), ``blocked``
  (ids or paths of unfinished prerequisites) and ``parent`` (relative path or None).
- ``id_pattern``: regular expression that finds ticket ids in free text.
- ``target(ticket, event) -> str | None``: the state the system expects after an event (``start``,
  ``deliver``, ``return``, ``close``), or None when the system has no state for it.
- ``allowed(ticket) -> list[str]``: the states a ticket of this kind may be given.
- ``needs_user(ticket, state) -> bool``: whether writing this state needs the user's own acceptance.
- ``write(found, ticket, state, *, assignee=None, note=None) -> dict``: write the state into the ticket
  file in the system's own format (note: text to record in the ticket, such as the user's words),
  check the file was not changed meanwhile, read it back and return the new ticket.
- ``parent_summary(found, ticket) -> dict | None``: the parent record (``parent``) and how many of its
  children are ``advancing``, ``finished``, ``deferred``, ``left`` or ``unknown``.
- ``field_changes(old_text, new_text) -> list[str]`` (optional): the lines of the ticket's field block
  (the state fields ens writes) that differ between two versions of a ticket file, one short phrase each.
  Without it ens cannot say what a member's branch changed in a ticket file.
- ``member_guidance(found) -> list[str]`` (optional): extra rules for members working on tickets of this system.
- ``guidance(found) -> list[str]``: how to work in this system, for agents (English, short).
- ``ask(found, ticket, ens_id, q, text, options) -> dict``: put a question for the user where the system
  keeps them; returns a handle stored with the question.
- ``reply(found, handle) -> str | None``: the user's answer once there is one.
- ``acknowledge(found, handle, answer, evidence) -> None``: declare that the answer was read and processed.
- ``can_link(ticket) -> bool`` (optional): whether a task may be linked to this record (`--ticket`). A system
  that keeps Specs or Maps among the records the conductor sets by name says no for those.
- ``refuse(found, ticket, state) -> {'zh': str, 'en': str} | None`` (optional): why the system's own rules do
  not allow this state now (a Spec with a child still advancing), checked by `ens ticket` before it writes.
- ``where_to_answer(found) -> {'zh': str, 'en': str}``: where the user answers, for people.
- ``where_short(found) -> {'zh': str, 'en': str}`` (optional): the same place in a few words ("the sidebar").
- ``waiting_questions(found) -> list[{'id', 'text'}]`` (optional): every question the user has not answered in
  the system, whoever wrote it. ens shows them on the board and in `ens status`.
- ``is_protocol_file(found, rel) -> bool`` (optional): whether a path (relative to the project root) is one of the
  system's own question or reply files; the guard does not report those as changes to the conductor's directory.
"""
from __future__ import annotations

import os
import re
import subprocess
import time

from .messages import LocalizedMessage, agent_msg, msg
from .store import CONDUCTOR, Ensemble, EnsembleError

# What a ticket's state means, whatever the system calls it.
MEANINGS = ("not_started", "working", "delivered", "finished", "left", "unknown")
MAY_START = ("not_started", "working", "delivered")
RANK = {"not_started": 0, "working": 1, "delivered": 2}
DISAGREE_AFTER = 10 * 60
REMIND_AT_MOST = 5
CHECK_EVERY = 60

_extra: list = []  # adapters registered at run time (tests)


def register(adapter) -> None:
    _extra.append(adapter)


def unregister(adapter) -> None:
    if adapter in _extra:
        _extra.remove(adapter)


def adapters() -> list:
    from . import trackers

    return [*_extra, *trackers.installed()]


def _adapter(name: str | None):
    return next((a for a in adapters() if a.name == name), None) if name else None


# 检测 -------------------------------------------------------------------------


def detect(cwd: str) -> tuple[object, dict] | None:
    for adapter in adapters():
        try:
            found = adapter.detect(cwd)
        except (OSError, ValueError, UnicodeError):
            found = None
        if found:
            return adapter, found
    return None


def record(meta: dict, cwd: str | None = None) -> dict | None:
    """Detect again in the ensemble's directory and store the result in META (the caller saves it)."""
    result = detect(cwd or meta.get("cwd") or os.getcwd())
    if result is None:
        if meta.get("tickets"):
            meta["tickets"] = {"system": None, "checked": time.time()}
        return None
    _, found = result
    meta["tickets"] = {**found, "checked": time.time()}
    return found


def refresh(e: Ensemble) -> dict | None:
    with e.lock():
        meta = e.meta()
        before = meta.get("tickets")
        found = record(meta)
        if meta.get("tickets") != before:
            e.save_meta(meta)
        return found


def system(e: Ensemble) -> tuple[object, dict] | None:
    found = e.meta().get("tickets") or {}
    adapter = _adapter(found.get("system"))
    return (adapter, found) if adapter else None


def status_line(e: Ensemble) -> str | None:
    current = system(e)
    return msg("tickets_status", current[1]["label"]) if current else None


# 工单系统里等用户回答的问题 -----------------------------------------------------------

WAITING_FILE = "ticket-questions.json"
WAITING_FRESH = 5 * 60


def refresh_waiting(e: Ensemble, adapter, found: dict, now: float) -> dict | None:
    """Read the questions waiting for the user in the ticket system and write ticket-questions.json for the board.

    The file lists the questions ens did not ask itself (those it asked with `ens ask --ticket` are board
    questions with their own card, and are counted there). A question written by the conductor by hand or by
    the sidebar is listed here. Returns what was written, or None when the system cannot say or has no such
    reading (the previous file stays)."""
    if not hasattr(adapter, "waiting_questions"):
        return None
    try:
        waiting = adapter.waiting_questions(found)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        return None
    from . import ops

    tracked = {((p.get("ticket_question") or {}).get("handle") or {}).get("id") for p in ops.questions(e.posts()).values()}
    where = (getattr(adapter, "where_short", None) or adapter.where_to_answer)(found)
    data = {"at": now, "system": adapter.name, "where": where,
            "questions": [{"id": q["id"], "text": " ".join(q.get("text", "").split())[:160]} for q in waiting
                          if q["id"] not in tracked]}
    if e._read(WAITING_FILE, None) != data:
        e._write(WAITING_FILE, data)
    return data


def waiting_questions(e: Ensemble, live: bool = False) -> list[dict]:
    """The ticket system's questions waiting for the user that ens did not ask itself. From the file the scribe keeps;
    live=True (and no fresh file) asks the system now."""
    data = e._read(WAITING_FILE, None)
    if live and (not data or time.time() - data.get("at", 0) > WAITING_FRESH) and (current := system(e)):
        data = refresh_waiting(e, *current, time.time()) or data
    return list((data or {}).get("questions", []))


def waiting_line(e: Ensemble, live: bool = False) -> str | None:
    """The `ens status` line for those questions, or None when there are none."""
    from .messages import language, environment_language

    questions = waiting_questions(e, live)
    if not questions:
        return None
    where = ((e._read(WAITING_FILE, {}) or {}).get("where") or {}).get(language.get() or environment_language(), "")
    return msg("tickets_waiting_line", len(questions), where)


def waiting_ids(e: Ensemble) -> list[str]:
    """Ids of the ticket system's questions waiting for the user (live when the file is old)."""
    return [q["id"] for q in waiting_questions(e, live=True)]


def guidance(found: dict | None, adapter=None) -> str:
    """The guide's section for this ticket system (agent-facing English), or ''."""
    if not found:
        return ""
    adapter = adapter or _adapter(found.get("system"))
    if adapter is None:
        return ""
    lines = [line for line in adapter.guidance(found) if line is not None]
    body = [agent_msg("tickets_guide_head", found["label"]), *lines, agent_msg("tickets_guide_tools")]
    return "\n".join(body) + "\n"


def guidance_for(e: Ensemble) -> str:
    current = system(e)
    return guidance(current[1], current[0]) if current else ""


# 关联 -------------------------------------------------------------------------


def _require(e: Ensemble):
    current = system(e)
    if current is None:
        raise EnsembleError(msg("tickets_none", e.meta().get("cwd", "")))
    return current


def lookup(adapter, found: dict, ref: str, link: bool = False) -> dict:
    """The ticket REF names, or an error that lists the full ids it could mean, ready to copy. With LINK the
    record must be one a task can be linked to (an adapter may keep Specs and the like for `ens ticket` only)."""
    ticket = adapter.find(found, ref.strip())
    if ticket is not None:
        can = getattr(adapter, "can_link", None)
        if link and can and not can(ticket):
            raise EnsembleError(msg("tickets_not_linkable", ticket["id"], ticket.get("kind", "?")))
        return ticket
    close = getattr(adapter, "candidates", None)
    options = close(found, ref.strip()) if close else []
    if options:  # one message with its key, so the usage log names the refusal
        raise EnsembleError(msg("tickets_unknown_closest", ref, found["label"], "  ".join(options)))
    raise EnsembleError(msg("tickets_unknown", ref, found["label"]))


def resolve(e: Ensemble, refs: list[str]) -> list[dict]:
    """Tickets named on the command line, in order, without repeats. Unknown names are refused."""
    if not refs:
        return []
    adapter, found = _require(e)
    result, seen = [], set()
    for ref in refs:
        ticket = lookup(adapter, found, ref, link=True)
        if ticket["id"] not in seen:
            seen.add(ticket["id"])
            result.append(ticket)
    return result


def infer(e: Ensemble, text: str) -> list[dict]:
    """Tickets the text names by id, only those that exist in the system."""
    current = system(e)
    if current is None or not text:
        return []
    adapter, found = current
    result, seen = [], set()
    for match in re.finditer(adapter.id_pattern, text):
        ref = match.group(0)
        if ref in seen:
            continue
        seen.add(ref)
        ticket = adapter.find(found, ref)
        if ticket is not None and ticket["id"] not in {t["id"] for t in result}:
            result.append(ticket)
    return result


def linked(e: Ensemble, task: dict) -> list[dict]:
    """The current state of the tickets TASK is linked to. A ticket that cannot be read is reported as unknown."""
    ids = task.get("tickets") or []
    current = system(e)
    if not ids or current is None:
        return [{"id": i, "state": "?", "meaning": "unknown", "rel": "", "path": "", "title": "",
                 "blocked": [], "missing": True} for i in ids]
    adapter, found = current
    out = []
    for i in ids:
        ticket = adapter.find(found, i)
        out.append(ticket or {"id": i, "state": "?", "meaning": "unknown", "rel": "", "path": "", "title": "",
                              "blocked": [], "missing": True})
    return out


def _despite(e: Ensemble, pairs: dict[str, str]) -> dict[str, str]:
    """`--ticket-despite` pairs keyed by the tickets' own ids."""
    if not pairs:
        return {}
    adapter, found = _require(e)
    out = {}
    for ref, why in pairs.items():
        out[lookup(adapter, found, ref, link=True)["id"]] = why
    return out


def choose(e: Ensemble, refs: list[str] | None, brief: str, task: dict | None = None,
           despite: dict[str, str] | None = None) -> tuple[list[dict], list[str], dict[str, str]]:
    """Tickets for a task being started, the lines to print about them, and the reasons to keep some as they are.

    Only tickets the conductor names (--ticket, or those the task already has) are linked: a ticket id that
    merely appears in the brief is never linked, only named in one line with the option that would link it.
    Named tickets are checked: a finished or left ticket, or one with unfinished prerequisites, is refused,
    unless DESPITE (ticket -> reason) says to link a blocked one without starting it."""
    despite = _despite(e, despite or {})
    explicit = refs or (task.get("tickets") if task else None)
    if not explicit and not despite:
        return [], mentioned(e, brief, []), {}
    tickets = resolve(e, explicit or [])
    for tid in despite:  # --ticket-despite T=reason links T by itself; --ticket T is not needed beside it
        if tid not in {t["id"] for t in tickets}:
            tickets += resolve(e, [tid])
    keeps = {}
    unneeded = []
    for t in tickets:
        if t["meaning"] not in MAY_START:
            raise EnsembleError(msg("tickets_cannot_start", t["id"], t["state"]))
        if t["id"] in despite and not t.get("blocked"):
            unneeded.append(msg("tickets_despite_unneeded", t["id"]))  # linked and started like any other
        elif t.get("blocked"):
            if t["id"] not in despite:
                raise EnsembleError(msg("tickets_blocked", t["id"], ", ".join(t["blocked"])))
            keeps[t["id"]] = despite[t["id"]]
    lines = [msg("tickets_despite_note", i, why) for i, why in keeps.items()] + unneeded
    return tickets, lines + mentioned(e, brief, [t["id"] for t in tickets]), keeps


_WRITE_VERB = re.compile(
    r"\b(set|mark|change|update|close|move|write|flip|resolve|reopen|edit|sync)\b|改|设|标|关闭|写|更新|同步|收口", re.I)
_STATE_WORD = re.compile(
    r"\b(done|resolved|in-review|in-progress|claimed|ready-for-agent|cancelled|deferred|superseded|status)\b|状态|完成|已解决",
    re.I)


_READING = re.compile(r"\b(read|check|see|refer|cite|review|look)\b|读|看|参考|对照|核对|依据", re.I)
_EXPLICIT = re.compile(r"改成|改为|设为|设成|标成|标为|\bset\b.*\bto\b|\bmark\b.*\bas\b|\bchange\b.*\bto\b", re.I)


_FORBID = re.compile(
    r"不要|不得|不许|不能|不可|严禁|禁止|绝不|切勿|勿|别(?:改|动|碰|写)|不(?:改|动|碰|写)|只读|"
    r"\b(?:do not|don't|never|must not|mustn't|not to|read-only|readonly|no edits?)\b", re.I)
_PATH_WRITE = re.compile(
    r"\b(?:set|mark|change|update|close|write|flip|resolve|reopen|edit|sync|add|create|modify|append)\b|"
    r"改|更新|写入|写成|写进|标成|标为|设为|设成|关闭|同步|收口|新增|新建|追加|回填|落盘", re.I)
_BULLET = re.compile(r"(?:\s*(?:[-*•]|\d+[.)])\s|\s+\S)")


def _line_mode(line: str) -> str | None:
    """What one brief line says about records: 'forbid' (a ban or a read-only note, which wins over every other
    word on the line), 'write' (asks to change them), 'read' (names them as reading) or None (says nothing)."""
    if _FORBID.search(line):
        return "forbid"
    if _PATH_WRITE.search(line) and not (_READING.search(line) and not _EXPLICIT.search(line)):
        return "write"
    return "read" if _READING.search(line) else None


def _asks_to_write_records(brief: str, where: str) -> bool:
    """True when a line that names the records directory asks to change it. A line that only names the path
    takes the meaning of the sentence above it (a bullet under 'files you may edit' writes, under 'read first'
    or 'never touch' it does not); a heading or a new plain sentence ends that carry-over."""
    mode = None
    for line in brief.splitlines():
        if not line.strip():
            continue
        own = _line_mode(line)
        if line.lstrip().startswith("#"):
            mode = own
            continue
        if own is None and _BULLET.match(line):
            here = mode  # a list item or indented line that says nothing itself takes the sentence above it
        else:
            here = mode = own
        if where in line and here == "write":
            return True
    return False


def records_warning(e: Ensemble, brief: str, member: dict) -> list[str]:
    """One warning when a member in its own worktree is asked to change ticket states or the records directory.

    A worktree's copy of the records is not the one the project's board reads (the conductor's directory), so
    nothing shows until a merge, and ens's ticket rules do not apply to it. The brief is judged by two signs:
    a line that names the records directory and asks to change it, or one line that names a real ticket
    together with a verb that writes and a state word. A ban ("do not touch .scratch/records"), a read-only
    note and a reading list are neither: a prohibition on a line wins over every other word on it. The
    conductor is warned rather than refused: the heuristic can be wrong, and a member that adds new record
    files to be merged is a legitimate task, so a refusal would cost more than the sentence does."""
    current = system(e)
    if current is None or not member.get("branch"):
        return []
    found = current[1]
    where = found.get("records")
    hit = bool(where and where in brief and _asks_to_write_records(brief, where))
    if not hit:
        for line in brief.splitlines():
            if _FORBID.search(line):
                continue
            reading = _READING.search(line) and not _EXPLICIT.search(line)
            named = infer(e, line) if _WRITE_VERB.search(line) and not reading else []
            if named and (_STATE_WORD.search(line)
                          or any(st in line for t in named for st in current[0].allowed(t))):
                hit = True
                break
    return [msg("tickets_records_warning", member["name"], where or found["label"])] \
        if hit else []


def mentioned(e: Ensemble, text: str, linked_ids: list[str]) -> list[str]:
    """One line naming the real tickets TEXT mentions that are not linked, with the option that links them."""
    rest = [t["id"] for t in infer(e, text) if t["id"] not in linked_ids]
    if not rest:
        return []
    return [msg("tickets_mentioned", ", ".join(rest), " ".join(f"--ticket {i}" for i in rest))]


def start(e: Ensemble, tickets: list[dict], owner: str, keeps: dict[str, str] | None = None,
          task_id: str | None = None) -> list[str]:
    """Move each ticket to the state the system expects when work starts; return lines to print.

    Tickets in KEEPS (linked despite unfinished prerequisites) are not touched."""
    current = system(e)
    if current is None:
        return []
    adapter, found = current
    lines = []
    for t in tickets:
        if t["id"] in (keeps or {}):
            continue
        target = adapter.target(t, "start")
        if target is None or target == t["state"]:
            lines.append(msg("tickets_kept", t["id"], t["state"]))
            continue
        try:
            written = adapter.write(found, t, target, assignee=owner)
            remember(e, task_id, written or t, target, owner)
            lines.append(msg("tickets_moved", t["id"], t["state"], target, t["rel"]))
        except (OSError, ValueError) as err:
            lines.append(msg("tickets_write_failed", t["id"], err))
    return lines


def member_text(e: Ensemble, tickets: list[dict]) -> str:
    """The section of a member's first message (or brief post) that names its tickets, in English.

    In a project with a ticket system a member without linked tickets gets the rule about the records anyway:
    a member whose brief never names a ticket can still be asked to edit one."""
    current = system(e)
    if not tickets:
        if current is None:
            return ""
        found = current[1]
        return agent_msg("tickets_member_unlinked", found["label"], found.get("records") or found["label"])
    adapter = current[0] if current else None
    lines = [agent_msg("tickets_member_head")]
    extra = getattr(adapter, "member_guidance", None)
    lines += list(extra(system(e)[1])) if extra else []
    for t in tickets:
        state = (adapter.target(t, "start") if adapter else None) if t["meaning"] in MAY_START else None
        lines.append(agent_msg("tickets_member_row", t["id"], state or t["state"], t["kind"], t["path"]))
        if t.get("blocked"):
            lines.append(agent_msg("tickets_member_blocked", ", ".join(t["blocked"])))
    return "\n".join(lines)


_STATE_NAMES = frozenset((
    "open", "todo", "ready-for-agent", "claimed", "in-progress", "in-review", "done", "resolved", "deferred",
    "cancelled", "superseded", "closed", "active", "wontfix"))


def two_word_form(words: list[str], reason: str | None = None, e: Ensemble | None = None) -> str | None:
    """The corrected command when WORDS write a ticket and its state as two words (`ens ticket 03-main done`),
    else None. A bare name followed by a state word is such a pair; the last other word is the reason. A word
    is a state when it is a common one or one the named record allows in the project's ticket system."""
    current = system(e) if e is not None else None

    def is_state(ref: str, word: str) -> bool:
        if word.lower() in _STATE_NAMES:
            return True
        try:
            ticket = current[0].find(current[1], ref) if current else None
            return bool(ticket) and word in current[0].allowed(ticket)
        except (OSError, ValueError):
            return False

    pairs, rest, two, i = [], [], False, 0
    while i < len(words):
        word = words[i]
        if "=" not in word and i + 1 < len(words) and is_state(word, words[i + 1]):
            pairs.append(f"{word}={words[i + 1]}")
            two, i = True, i + 2
        else:
            (pairs if "=" in word else rest).append(word)
            i += 1
    if not two:
        return None
    if reason is not None:
        return "ens ticket " + " ".join(pairs) + f' --reason "{reason}"'
    return "ens ticket " + " ".join(pairs) + (f' "{rest[-1]}"' if rest else ' "<reason>"')


def parse_pairs(items: list[str] | None, option: str) -> dict[str, str]:
    """`T-1=value` pairs from repeated options."""
    pairs = {}
    for item in items or []:
        ref, sep, value = item.partition("=")
        if not sep or not ref.strip() or not value.strip():
            raise EnsembleError(msg("tickets_pair", option, item))
        pairs[ref.strip()] = value.strip()
    return pairs


def _named(e: Ensemble, task: dict, pairs: dict[str, str], option: str) -> dict[str, str]:
    """Map the tickets named in PAIRS to the task's ticket ids; a ticket the task is not linked to is refused."""
    if not pairs:
        return {}
    adapter, found = _require(e)
    ids = task.get("tickets") or []
    out = {}
    for ref, value in pairs.items():
        ticket = adapter.find(found, ref)
        tid = ticket["id"] if ticket else ref
        if tid not in ids:
            raise EnsembleError(msg("tickets_not_linked", ref, task["id"], ", ".join(ids) or "-", option))
        out[tid] = value
    return out


def plan(e: Ensemble, task: dict, event: str, states: dict[str, str], keeps: dict[str, str],
         user_words: str | None = None) -> tuple[list[tuple[dict, str]], list[str], dict[str, str]]:
    """What to write when TASK is accepted, returned or dropped.

    event: 'deliver' (ens accept), 'return' (ens return) or 'drop' (ens drop). STATES are explicit new
    states, KEEPS tickets left as they are with a reason. Returns (writes, notes, keeps) or raises with the
    reason. At accept every linked ticket needs an explicit decision (a state or a reason to keep it): a
    task being accepted says nothing about whether its tickets are delivered, so ens never picks a state
    itself there and refuses with the choices. Return and drop move a ticket only back, as the system
    expects, and refuse when that would contradict the task. The third value is KEEPS with the tickets' own ids."""
    states = _named(e, task, states, "--ticket-state")
    keeps = _named(e, task, keeps, "--ticket-keep")
    both = set(states) & set(keeps)
    if both:
        raise EnsembleError(msg("tickets_state_and_keep", ", ".join(sorted(both))))
    tickets = linked(e, task)
    if not tickets:
        if user_words:
            raise EnsembleError(msg("tickets_user_words_unused"))
        return [], [], {}
    adapter, found = _require(e)
    writes, notes, refusals, undecided = [], [], [], []
    others = _working_elsewhere(e, task)
    for t in tickets:
        tid = t["id"]
        if tid in keeps:
            notes.append(msg("tickets_keep_note", tid, t["state"], keeps[tid]))
            continue
        if t.get("missing"):
            refusals.append(msg("tickets_missing", tid))
            continue
        if tid in states:
            wanted = states[tid]
            if wanted not in adapter.allowed(t):
                raise EnsembleError(msg("tickets_bad_state", tid, wanted, ", ".join(adapter.allowed(t))))
            if adapter.needs_user(t, wanted) and not user_words:
                raise EnsembleError(msg("tickets_needs_user", tid, wanted))
            if wanted != t["state"]:
                writes.append((t, wanted))
            else:
                notes.append(msg("tickets_unchanged", tid, t["state"]))
                if event == "deliver":  # "this state is right" is a decision too: keep it on record
                    keeps[tid] = msg("tickets_decided_same", t["state"])
            continue
        if event == "deliver":
            undecided.append(t)
            continue
        expected = _expected(adapter, t, event, tid in others)
        if expected is None:
            notes.append(msg("tickets_unchanged", tid, t["state"]))
        elif expected == "refuse":
            refusals.append(msg(f"tickets_refuse_{event}", tid, t["state"]))
        elif expected != t["state"]:
            writes.append((t, expected))
        else:
            notes.append(msg("tickets_unchanged", tid, t["state"]))
    if refusals:
        raise EnsembleError("\n".join([*refusals, msg(f"tickets_how_{event}", task["id"])]),
                            kind=next((r for r in refusals if isinstance(r, LocalizedMessage)), None))
    if undecided:
        raise EnsembleError(choices(e, task, undecided), kind=msg("tickets_decide_head", "", ""))
    if user_words and not any(adapter.needs_user(t, s) for t, s in writes):
        raise EnsembleError(msg("tickets_user_words_unused"))
    return writes, notes, keeps


def choices(e: Ensemble, task: dict, undecided: list[dict]) -> str:
    """Why ens accept refused, and the options for each ticket still without a decision, ready to copy."""
    adapter, _ = _require(e)
    wrote = task.get("ticket_wrote") or {}
    lines = [msg("tickets_decide_head", task["id"], ", ".join(t["id"] for t in undecided))]
    for t in undecided:
        allowed = adapter.allowed(t)
        hint = adapter.target(t, "deliver") or adapter.target(t, "close")
        w = wrote.get(t["id"])
        earlier = msg("tickets_decide_wrote", w["state"]) if w and w.get("state") != t["state"] else ""
        lines.append(msg("tickets_decide_row", t["id"], t["kind"], t["state"], earlier, ", ".join(allowed)))
        if hint and hint in allowed:
            lines.append(f"    --ticket-state {t['id']}={hint}")
        lines.append(f'    --ticket-keep {t["id"]}="{msg("tickets_reason_placeholder")}"')
        user = [s for s in allowed if adapter.needs_user(t, s)]
        if user:
            lines.append("    " + msg("tickets_decide_user", ", ".join(user)))
    lines.append(msg("tickets_decide_tail", task["id"]))
    return "\n".join(lines)


def _expected(adapter, t: dict, event: str, worked_elsewhere: bool) -> str | None:
    meaning = t["meaning"]
    if meaning == "unknown":
        return "refuse"
    if event == "deliver":
        if meaning in ("not_started", "working"):
            return adapter.target(t, "deliver")
        return None
    if event == "return":
        if meaning == "finished":
            return "refuse"
        if meaning == "delivered":
            return adapter.target(t, "return")
        return None
    if event == "drop":
        if meaning == "working" and not worked_elsewhere:
            return "refuse"
        return None
    return None


def _working_elsewhere(e: Ensemble, task: dict) -> set[str]:
    """Ticket ids another unfinished task is linked to."""
    out = set()
    for other in e.tasks()["tasks"]:
        if other["id"] != task["id"] and other["state"] in ("open", "claimed", "reported", "returned"):
            out.update(other.get("tickets") or [])
    return out


def apply(e: Ensemble, writes: list[tuple[dict, str]], *, user_words: str | None, task_id: str) -> list[str]:
    """Write the planned states; return the lines to print (and to put on the board)."""
    if not writes:
        return []
    adapter, found = _require(e)
    lines = []
    for t, state in writes:
        note = None
        if user_words and adapter.needs_user(t, state):
            note = msg("tickets_user_note", time.strftime("%Y-%m-%d %H:%M"), e.id, task_id, user_words)
        try:
            written = adapter.write(found, t, state, note=note)
        except (OSError, ValueError) as err:
            raise EnsembleError(msg("tickets_write_failed", t["id"], err)) from err
        remember(e, task_id, written or t, state)
        lines.append(msg("tickets_moved", t["id"], t["state"], state, t["rel"]))
        if adapter.target(t, "close") == state:
            counts = adapter.parent_summary(found, adapter.find(found, t["id"]) or t)
            if counts:
                lines.append(msg("tickets_parent_counts", counts["parent"], counts["advancing"], counts["finished"],
                                 counts["deferred"], counts["left"], counts["unknown"]))
                lines.append(agent_msg("tickets_parent_settled" if not counts["advancing"] and not counts["unknown"]
                                       else "tickets_parent_advancing"))
    return lines


def remember(e: Ensemble, task_id: str | None, ticket: dict, state: str, assignee: str | None = None) -> None:
    """Record, on the task, the state ens wrote into a ticket (and the Assignee, when it wrote one).

    The ticket file is the project's and ens does not commit it, so a merge or an edit by someone else can put
    the old state back. What ens wrote is what lets `ens tickets`, the scribe and `ens accept` notice that."""
    with e.lock():
        _note_write(e, ticket, state, assignee)
        if not task_id:
            return
        tasks = e.tasks()
        task = next((t for t in tasks["tasks"] if t["id"] == task_id), None)
        if task is None:
            return
        entry = task.setdefault("ticket_wrote", {}).setdefault(ticket["id"], {})
        entry.update(state=state, meaning=ticket.get("meaning"), at=time.time())
        if assignee:
            entry["assignee"] = assignee
        elif assignee == "":  # the conductor cleared it: ens no longer expects one
            entry.pop("assignee", None)
        for field in ("ticket_keep", "ticket_keep_state", "ticket_set"):  # a newer decision replaces a kept or set one
            (task.get(field) or {}).pop(ticket["id"], None)
            if task.get(field) == {}:
                task.pop(field)
        e.save_tasks(tasks)


def _note_write(e: Ensemble, ticket: dict, state: str, assignee: str | None) -> None:
    """Record every ticket write ens makes, linked to a task or not, in `ticket-writes.json` (caller holds the lock).

    The scribe's guard reads it to tell ens's own edits to a record file from someone else's."""
    writes = e._read("ticket-writes.json", {})
    entry = writes.setdefault(ticket["id"], {})
    entry.update(state=state, at=time.time())
    if assignee:
        entry["assignee"] = assignee
    elif assignee == "":
        entry.pop("assignee", None)
    e._write("ticket-writes.json", writes)


def store_keeps(e: Ensemble, task: dict, keeps: dict[str, str]) -> None:
    """Keep the conductor's reasons for leaving tickets as they are, with the state each ticket had then, so
    `ens tickets` can tell when the ticket has moved on and the reason no longer describes it."""
    if not keeps:
        return
    task.setdefault("ticket_keep", {}).update(keeps)
    current = system(e)
    if current is None:
        return
    adapter, found = current
    for tid in keeps:
        ticket = adapter.find(found, tid)
        if ticket and not ticket.get("missing"):
            task.setdefault("ticket_keep_state", {})[tid] = ticket["state"]


# 等用户回答的问题 ------------------------------------------------------------------


def publish_question(e: Ensemble, ticket_ref: str | None, task_id: str | None, text: str,
                     options: list[str]) -> tuple[dict, str | None]:
    """Put a conductor's question about a ticket where the project's ticket system keeps questions for the user.

    Only an explicit --ticket sends a question there: it is about that ticket's content, and the user
    answers in the ticket system. Any other question (how the ensemble works, approvals, pushes, the
    left-out proposal) stays on the board and is answered there, also when the task is linked to tickets.
    Returns the fields to store with the board's question post and a line to print. A question the
    system refused stays on the board, and the line says why."""
    import secrets

    current = system(e)
    if ticket_ref and current is None:
        raise EnsembleError(msg("tickets_none", e.meta().get("cwd", "")))
    if current is None:
        return {}, None
    if not ticket_ref:
        linked = False
        if task_id:
            task = next((t for t in e.tasks()["tasks"] if t["id"] == task_id), None)
            linked = bool((task or {}).get("tickets"))
        return {}, msg("tickets_ask_board_linked" if linked else "tickets_ask_board")
    adapter, found = current
    ticket = resolve(e, [ticket_ref])[0]
    where = adapter.where_to_answer(found)
    try:
        handle = adapter.ask(found, ticket, e.id, f"q{secrets.token_hex(3)}", text, options)
    except (OSError, ValueError) as err:
        return {}, msg("tickets_ask_failed", err)
    from .messages import language, environment_language

    fields = {"ticket_question": {"system": adapter.name, "ticket": ticket["id"], "handle": handle, "where": where}}
    return fields, msg("tickets_ask_where", where.get(language.get() or environment_language(), ""))


def _poll_answers(e: Ensemble, adapter, found: dict, seen: dict) -> None:
    from . import ops
    from .messages import language, environment_language

    pending = [p for p in ops.questions(e.posts()).values() if (p.get("ticket_question") or {}).get("system") == adapter.name]
    handled = seen.setdefault("replies", {})
    for question in pending:
        info = question["ticket_question"]
        try:
            answer = adapter.reply(found, info["handle"])
        except (OSError, ValueError):
            continue
        if not answer:
            continue
        reply_id = answer["reply"].get("id") or ""
        if handled.get(question["q"]) == reply_id:
            continue
        where = info.get("where", {}).get(language.get() or environment_language(), "")
        if answer["mode"] == "answer":
            post = ops.answer(e, question["q"], answer["text"], None, from_tickets=True)
            evidence = f"Recorded on ensemble {e.id} board as the answer to {question['q']} (#{post['seq']})."
        else:
            with e.lock():
                ops._append(e, e.members(), msg("scribe"),
                            f"@{CONDUCTOR} " + msg("tickets_clarify", question["q"], where, answer["text"]),
                            kind="tickets_clarify", notify=[CONDUCTOR], q=question["q"],
                            reply=answer["text"])
            evidence = f"Clarification shown to the conductor of ensemble {e.id} for {question['q']}."
        handled[question["q"]] = reply_id
        try:
            adapter.acknowledge(found, info["handle"], answer, evidence)
        except (OSError, ValueError) as err:
            with e.lock():
                ops._append(e, e.members(), msg("scribe"), msg("tickets_ack_failed", question["q"], err),
                            kind="tickets_ack_failed", notify=[])


# 不一致 ----------------------------------------------------------------------


def drift(e: Ensemble, task: dict) -> list[dict]:
    """Linked tickets whose file no longer says what ens last wrote for TASK (a lost or overwritten write).

    Each entry: ticket (current dict), wrote (the record), what (what differs: 'state' or 'assignee').
    Only tasks that are still being worked on are looked at: once a task is accepted the ticket belongs to
    whoever moves it next."""
    wrote = task.get("ticket_wrote") or {}
    if not wrote or task["state"] not in ("open", "claimed", "reported", "returned") or system(e) is None:
        return []
    keeps = task.get("ticket_keep") or {}
    out = []
    for t in linked(e, task):
        w = wrote.get(t["id"])
        if not w or t.get("missing") or t["id"] in keeps:
            continue
        if t["state"] != w["state"]:
            out.append({"ticket": t, "wrote": w, "what": "state"})
        elif w.get("assignee") and "assignee" in t and (t["assignee"] or "") != w["assignee"]:
            out.append({"ticket": t, "wrote": w, "what": "assignee"})
    return out


def _lost_text(d: dict) -> str:
    key = "tickets_why_lost" if d["what"] == "state" else "tickets_why_lost_assignee"
    return agent_msg(key, d["wrote"]["state"], d["ticket"]["state"], d["wrote"].get("assignee") or "-",
                     d["ticket"].get("assignee") or "-")


def restore(e: Ensemble, task: dict, skip: set[str] | frozenset = frozenset()) -> list[str]:
    """Write again the working state ens wrote for TASK where the ticket file has gone back to an earlier state.

    Only the state written when the work started (in progress, or a decision ticket's claimed) is written
    again, and only while the task is being worked on: that state is the conductor's decision when it linked
    the ticket and still holds. Anything else (a ticket that has moved on, or a state ens wrote at another
    step) is only reported, with the command that would write it, because writing it would move the ticket
    without a decision. Tickets in SKIP (the conductor decides them in the same command) are left out.
    Returns the lines to print and put on the board."""
    lines = []
    current = system(e)
    for d in drift(e, task):
        t, w = d["ticket"], d["wrote"]
        if t["id"] in skip:
            continue
        rank = RANK.get(t["meaning"])
        behind = rank is not None and rank < RANK.get(w.get("meaning"), 99) if d["what"] == "state" else True
        if not behind or current is None or w.get("meaning") != "working":
            lines.append(msg("tickets_lost_left", t["id"], w["state"], t["state"], t["rel"]))
            lines.append(msg("tickets_lost_how", f'ens ticket {t["id"]}={w["state"]} "<reason>"'))
            continue
        adapter, found = current
        try:
            written = adapter.write(found, t, w["state"], assignee=w.get("assignee"))
        except (OSError, ValueError) as err:
            lines.append(msg("tickets_write_failed", t["id"], err))
            continue
        remember(e, task["id"], written or t, w["state"], w.get("assignee"))
        lines.append(msg("tickets_lost_restored", t["id"], t["state"], w["state"], w.get("assignee") or "-", t["rel"]))
    return lines


def set_states(e: Ensemble, pairs: dict[str, str], reason: str, user_words: str | None = None,
               assignee: str | None = None) -> tuple[list[str], list[dict]]:
    """The conductor sets tickets' states outside accept, return and drop (`ens ticket`).

    PAIRS maps ticket -> state; one reason (and one set of the user's words) covers all of them. Every pair is
    checked before any file is written. Each state must be one the ticket's record type allows; a state that
    needs the user's acceptance also needs the user's words; words that no pair needs are not recorded, and the
    returned lines say so. A ticket that already has the state is a decision too: nothing is written, the
    decision is recorded. A ticket no task is linked to may be set as well (the user approved closing it): it is written in the ensemble's directory,
    where the project's own tools read it, and nothing is recorded on a task. For a linked ticket ens's record
    of what it wrote is updated on every task linked to it, so a later repair does not put the old state back,
    and the reason is kept (``ticket_set``) so the scribe does not flag the ticket for disagreeing with its
    task; a merge that takes the state back is still noticed. ASSIGNEE sets the Assignee ('' clears it) for a
    record type that has one. Returns the lines to print (the first ones are the board lines) and the tickets as
    they now read."""
    adapter, found = _require(e)
    all_tasks = e.tasks()["tasks"]
    plan_ = []
    for ref, state in pairs.items():
        ticket = lookup(adapter, found, ref)
        allowed = adapter.allowed(ticket)
        if state not in allowed:
            raise EnsembleError(msg("tickets_bad_state", ticket["id"], state, ", ".join(allowed)))
        refuse = getattr(adapter, "refuse", None)
        why_not = refuse(found, ticket, state) if refuse and state != ticket["state"] else None
        if why_not:
            from .messages import environment_language, language

            raise EnsembleError(msg("tickets_refused", ticket["id"], state,
                                    why_not.get(language.get() or environment_language(), "")))
        if adapter.needs_user(ticket, state) and not user_words:
            raise EnsembleError(msg("tickets_needs_user", ticket["id"], state))
        if assignee is not None and "assignee" not in ticket:
            raise EnsembleError(msg("tickets_no_assignee", ticket["id"]))
        tasks = [t for t in all_tasks if ticket["id"] in (t.get("tickets") or [])]
        plan_.append((ticket, state, tasks))
    ignored = bool(user_words) and not any(adapter.needs_user(t, s) for t, s, _ in plan_)
    if ignored:  # no state needs the words: write the states, record no words, and say so once
        user_words = None
    lines, out, linked_ids = [], [], {}
    for ticket, state, tasks in plan_:
        assignee_change = assignee is not None and assignee != (ticket.get("assignee") or "")
        written = ticket
        if state != ticket["state"] or assignee_change:
            note = msg("tickets_user_note", time.strftime("%Y-%m-%d %H:%M"), e.id,
                       tasks[-1]["id"] if tasks else "ens ticket", user_words) \
                if user_words and adapter.needs_user(ticket, state) and state != ticket["state"] else None
            try:
                written = adapter.write(found, ticket, state, assignee=assignee if assignee_change else None,
                                        note=note) or ticket
            except (OSError, ValueError) as err:
                raise EnsembleError(msg("tickets_write_failed", ticket["id"], err)) from err
        for task in tasks:
            remember(e, task["id"], written, state, assignee if assignee_change else None)
        if not tasks and (state != ticket["state"] or assignee_change):  # nothing is linked: still on record for the guard
            remember(e, None, written, state, assignee if assignee_change else None)
        for task in tasks:
            linked_ids.setdefault(task["id"], []).append(ticket["id"])
        names = ", ".join(t["id"] for t in tasks) or msg("tickets_set_no_task")
        lines.append(msg("tickets_set_same" if state == ticket["state"] else "tickets_set_line", ticket["id"],
                         *((state,) if state == ticket["state"] else (ticket["state"], state)), names, reason))
        if assignee_change:
            lines.append(msg("tickets_set_assignee", ticket["id"], ticket.get("assignee") or "-", assignee or "-"))
        out.append(written)
    if ignored:
        lines.append(msg("tickets_user_words_ignored"))
    if linked_ids:
        with e.lock():
            data = e.tasks()
            for task in data["tasks"]:
                for tid in linked_ids.get(task["id"], []):
                    task.setdefault("ticket_set", {})[tid] = reason
            e.save_tasks(data)
    if user_words:
        lines.append(msg("tickets_user_words_line", user_words))
    return lines, out


def branch_changes(e: Ensemble, task: dict) -> list[str]:
    """Lines naming the linked tickets whose field block the task owner's branch changes against its base, and
    the files under the system's records directory the branch changes (ticket files or not: the project's own
    tools read that directory in the conductor's checkout, so they see nothing of it until it is merged).

    Only a branch that is not merged yet can be compared (a merged one has no difference left; `restore`
    covers that case from what ens wrote). Returns [] when there is nothing to say or git cannot tell."""
    from . import workspace

    current = system(e)
    member = e.members().get(task.get("owner") or "")
    if current is None or not member or not member.get("branch"):
        return []
    adapter, found = current
    cwd = e.meta().get("cwd")
    out = []
    try:
        head = workspace.branch_head(member)
        if workspace._is_ancestor(cwd, head, member["base_branch"]):
            return []
        base = workspace._git(cwd, "merge-base", member["base_branch"], head)
        top = workspace._git(cwd, "rev-parse", "--show-toplevel")
    except EnsembleError:
        return []
    out += _record_files(cwd, top, found, base, head, member)
    if not hasattr(adapter, "field_changes"):
        return out
    for t in linked(e, task):
        if t.get("missing") or not t.get("path"):
            continue
        rel = os.path.relpath(os.path.realpath(t["path"]), os.path.realpath(top))
        texts = []
        for rev in (base, head):
            try:
                texts.append(workspace._git(cwd, "show", f"{rev}:{rel}"))
            except EnsembleError:
                texts.append("")
        if texts[0] == texts[1]:
            continue
        changes = adapter.field_changes(texts[0], texts[1])
        if changes:
            out.append(msg("tickets_branch_changes", t["id"], member["branch"], "; ".join(changes[:4])))
    return out


def _record_files(cwd: str, top: str, found: dict, base: str, head: str, member: dict) -> list[str]:
    """One line naming the files under the records directory that the branch changes, or []."""
    from . import workspace

    where = found.get("records")
    if not where:
        return []
    rel = os.path.relpath(os.path.realpath(os.path.join(found["root"], where)), os.path.realpath(top))
    try:
        names = workspace._git(cwd, "diff", "--name-only", base, head, "--", rel).split()
    except EnsembleError:
        return []
    if not names:
        return []
    shown = ", ".join(n.removeprefix(rel + "/") for n in names[:4])
    more = f" (+{len(names) - 4})" if len(names) > 4 else ""
    return [msg("tickets_branch_files", member["branch"], len(names), rel, shown + more)]


def disagreements(e: Ensemble) -> list[dict]:
    """Linked tickets whose state contradicts what ens has on record, or that no longer say what ens wrote.

    A decision on record is what ens wrote into the ticket (`ticket_wrote`), what the conductor kept
    (`ticket_keep`) or set (`ens ticket`, `ticket_set`). A ticket and task that look different with no decision
    on record are listed too, as a neutral note (`neutral`): the conductor has not said what is right, so the
    scribe does not remind."""
    current = system(e)
    if current is None:
        return []
    out = []
    tasks = e.tasks()["tasks"]
    for task in tasks:
        ids = task.get("tickets") or []
        if not ids:
            continue
        decided = {**(task.get("ticket_set") or {}), **(task.get("ticket_keep") or {})}
        for t in linked(e, {"tickets": ids}):
            lost = next((x for x in drift(e, task) if x["ticket"]["id"] == t["id"]), None)
            if not lost and t["id"] in decided:
                continue
            why = "lost" if lost else _disagree(task, t, tasks, (task.get("ticket_wrote") or {}).get(t["id"]))
            if why:
                neutral = why == "undecided"
                text = _lost_text(lost) if lost else (msg("tickets_undecided", t["id"], t["state"]) if neutral
                                                      else agent_msg(f"tickets_why_{why}"))
                out.append({"task": task["id"], "task_state": task["state"], "ticket": t["id"],
                            "ticket_state": t["state"], "why": why, "neutral": neutral, "text": text})
    return out


def _disagree(task: dict, t: dict, tasks: list[dict], wrote: dict | None) -> str | None:
    """Why TASK and ticket T look different: a reason when a decision on record contradicts the ticket, 'undecided'
    when nothing on record says what is right, None when they fit.

    WROTE is what ens wrote into T for this task. At accept and drop the decision is the state ens wrote then
    (not the in-progress state it wrote when the work started); a state the conductor kept or set is handled
    by the caller."""
    meaning, state = t["meaning"], task["state"]
    if meaning == "unknown":
        return "unknown"
    if state in ("claimed", "returned") and meaning != "working":
        return "working" if wrote else "undecided"
    if state == "reported" and meaning not in ("working", "delivered"):
        return "reported" if wrote else "undecided"
    if state == "accepted" and meaning in ("not_started", "working"):
        return "accepted" if wrote and wrote.get("meaning") in ("delivered", "finished") else "undecided"
    if state == "dropped" and meaning == "working":
        busy = any(o["id"] != task["id"] and o["state"] in ("claimed", "reported", "returned")
                   and t["id"] in (o.get("tickets") or []) for o in tasks)
        if busy:
            return None
        return "dropped" if wrote and wrote.get("meaning") not in (None, "working") else "undecided"
    return None


def check(e: Ensemble, now: float) -> None:
    """Scribe: remind the conductor once when linked tickets and tasks have disagreed for DISAGREE_AFTER."""
    if system(e) is None:
        return
    path = e.path / "tickets-watch.json"
    seen = e._read(path.name, {})
    if now - seen.get("last_run", 0) < CHECK_EVERY:
        return
    adapter, system_found = system(e)
    _poll_answers(e, adapter, system_found, seen)
    refresh_waiting(e, adapter, system_found, now)
    found = [d for d in disagreements(e) if not d["neutral"]]
    first = seen.get("first", {})
    current = {}
    for d in found:
        key = f"{d['task']}|{d['ticket']}|{d['task_state']}|{d['ticket_state']}"
        current[key] = first.get(key, now)
    due = [d for d in found if now - current[f"{d['task']}|{d['ticket']}|{d['task_state']}|{d['ticket_state']}"]
           >= DISAGREE_AFTER]
    reminded = set(seen.get("reminded", []))
    fresh = [d for d in due if f"{d['task']}|{d['ticket']}|{d['task_state']}|{d['ticket_state']}" not in reminded]
    if fresh:
        from . import ops

        lines = [agent_msg("tickets_remind_head")]
        for d in due[:REMIND_AT_MOST]:
            lines.append(agent_msg("tickets_remind_row", d["ticket"], d["ticket_state"], d["task"], d["task_state"],
                                   d["text"]))
        if len(due) > REMIND_AT_MOST:
            lines.append(agent_msg("tickets_remind_more", len(due) - REMIND_AT_MOST))
        with e.lock():
            members = e.members()
            if CONDUCTOR in members and not members[CONDUCTOR].get("dismissed") and not e.meta().get("ended"):
                ops._append(e, members, msg("scribe"), f"@{CONDUCTOR} " + "\n".join(lines),
                            kind="tickets_disagree", notify=[CONDUCTOR])
        reminded.update(f"{d['task']}|{d['ticket']}|{d['task_state']}|{d['ticket_state']}" for d in due)
    reminded &= set(current)  # 一组不一致消失后再出现，算新的一次
    e._write(path.name, {"last_run": now, "first": current, "reminded": sorted(reminded),
                         "replies": seen.get("replies", {})})


# ens tickets ------------------------------------------------------------------


def rows(e: Ensemble, show_all: bool = False) -> list[tuple]:
    adapter, found = _require(e)
    tasks = e.tasks()["tasks"]
    by_ticket: dict[str, list[dict]] = {}
    for task in tasks:
        for tid in task.get("tickets") or []:
            by_ticket.setdefault(tid, []).append(task)
    problems = {(d["task"], d["ticket"]): d["text"] for d in disagreements(e)}
    out = []
    ids = list(by_ticket)
    if show_all:
        for t in adapter.tickets(found):
            if t["id"] not in by_ticket and t["meaning"] not in ("finished", "left"):
                ids.append(t["id"])
    for tid in ids:
        t = adapter.find(found, tid) or {"id": tid, "state": "?", "title": msg("tickets_missing_title"), "rel": ""}
        linked_tasks = by_ticket.get(tid, [])
        work = ", ".join(f"{task['id']} {task['state']}" for task in linked_tasks) or "-"
        notes = [problems[(task["id"], tid)] for task in linked_tasks
                 if (task["id"], tid) in problems]
        keeps = [f"{msg('tickets_kept_reason')}{_keep_outdated(task, t)}: {task['ticket_keep'][tid]}"
                 for task in linked_tasks if tid in (task.get("ticket_keep") or {})]
        keeps += list(dict.fromkeys(f"{msg('tickets_set_by_conductor')}: {task['ticket_set'][tid]}"
                                    for task in linked_tasks if tid in (task.get("ticket_set") or {})))
        out.append((tid, t["state"], work, "; ".join(notes + keeps) or "-", t.get("title") or "-"))
    return out


def _keep_outdated(task: dict, t: dict) -> str:
    """A mark for a keep note written for a state the ticket no longer has; empty when it still fits.

    Notes written before ens recorded the state have none: those are marked only when the ticket is finished or
    left, where the reason ("leave it open") cannot still be right."""
    then = (task.get("ticket_keep_state") or {}).get(t["id"])
    if t.get("missing") or t["state"] == "?":
        return ""
    if then is not None:
        return msg("tickets_keep_outdated", t["state"], then) if then != t["state"] else ""
    return msg("tickets_keep_outdated_unknown", t["state"]) if t.get("meaning") in ("finished", "left") else ""


def task_label(task: dict) -> str:
    ids = task.get("tickets") or []
    return ",".join(ids) if ids else "-"
