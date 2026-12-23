"""Evidence that the user accepted something: `--user-accepted` names where the user said it.

The conductor does not type the user's words. It gives one of

    said:N         an `ens said` entry (not retired, not a bare continuation word)
    Q-N            a board question the user answered (a ticket-system answer ens read is one too)
    reply:ID       a reply in the project's ticket system that ens can read (its reply id)

and ens quotes the words from there. A bare continuation word ("继续", "好", "ok", "go on") typed into an agent's
terminal does not say which ticket the user accepted, so it counts as no evidence.
"""
from __future__ import annotations

import re

from .messages import msg
from .store import Ensemble, EnsembleError

_PUNCT = re.compile(r"[\s,.!?;:~，。！？；：、…~～\-—'\"“”‘’()（）\[\]【】]+")
BARE = {
    "继续", "继续吧", "继续做", "继续干", "继续推进", "接着", "接着来", "接着做", "往下", "往下做", "下一步", "开始", "开始吧", "做吧", "干吧",
    "好", "好的", "好吧", "好啊", "好呀", "行", "行吧", "可以", "可以的", "可以了", "嗯", "嗯嗯", "对", "对的", "是", "是的", "没问题", "同意",
    "确认", "通过", "收到", "知道了", "ok", "okay", "k", "yes", "y", "yep", "sure", "go", "go on", "go ahead", "goahead", "continue",
    "proceed", "keep going", "carry on", "next", "lgtm", "approved", "agree", "fine", "alright", "done", "继续继续", "好好",
}


def is_bare(words: str) -> bool:
    """Whether WORDS is only a continuation or agreement word, with no ticket, choice or reason in it."""
    plain = _PUNCT.sub(" ", words).strip().casefold()
    return plain in BARE or plain.replace(" ", "") in BARE


def _from_said(e: Ensemble, n: int) -> str:
    from . import memory

    entry = next((x for x in memory.said_entries(e) if x["n"] == n), None)
    if entry is None:
        raise EnsembleError(msg("accepted_no_said", n))
    if entry.get("retired"):
        raise EnsembleError(msg("accepted_said_retired", n))
    if is_bare(entry["quote"]):
        raise EnsembleError(msg("accepted_said_bare", n, entry["quote"].strip()))
    return msg("accepted_from_said", entry["quote"].strip(), n)


def _from_question(e: Ensemble, q: str) -> str:
    from . import ops

    question = ops.questions(e.posts(), include_answered=True).get(q)
    if question is None:
        raise EnsembleError(msg("accepted_no_question", q))
    if question.get("withdrawn") or not question.get("answer"):
        raise EnsembleError(msg("accepted_question_open", q))
    return msg("accepted_from_question", question["answer"].strip(), q)


def _from_reply(e: Ensemble, reply_id: str) -> str:
    from . import tickets

    adapter, found = tickets._require(e)
    finder = getattr(adapter, "find_reply", None)
    if finder is None:
        raise EnsembleError(msg("accepted_no_reply_reader", adapter.name))
    try:
        reply = finder(found, reply_id)
    except (OSError, ValueError) as err:
        raise EnsembleError(msg("accepted_reply_unreadable", reply_id, err)) from err
    if reply is None:
        raise EnsembleError(msg("accepted_no_reply", reply_id))
    return msg("accepted_from_reply", reply["text"].strip(), reply["id"])


def resolve(e: Ensemble, ref: str | None) -> str | None:
    """The user's words behind REF (see the module text), ready for the ticket note and the board line.

    None stays None. Anything else that is not a reference is refused with what to give instead."""
    if ref is None:
        return None
    text = ref.strip()
    if not text:
        raise EnsembleError(msg("accepted_empty"))
    if m := re.fullmatch(r"(?:said:|#)(\d+)", text, re.I):
        return _from_said(e, int(m.group(1)))
    if m := re.fullmatch(r"(Q-\d+)", text, re.I):
        return _from_question(e, m.group(1).upper())
    if m := re.fullmatch(r"(?:reply:|matt:)?(reply-[\w-]+)", text, re.I):
        return _from_reply(e, m.group(1))
    raise EnsembleError(msg("accepted_bare_word" if is_bare(text) else "accepted_not_a_reference", text))
