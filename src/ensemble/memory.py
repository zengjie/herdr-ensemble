"""合奏自己的记性：用户说过的话、成果在哪，以及交接时要带上的全部状态。

一场合奏可以换好几班指挥，指挥的对话只是手头的工作区，看板和这些文件才是记忆。

    said.json         用户说过的话，只追加；不再适用的条目标记 retired，留在历史里
    deliverable.json  成果条目：当前一条和换下来的历史

老合奏没有这两个文件，读出来是空列表和 None，什么都不补。
"""
from __future__ import annotations

import os
import time

from . import ops, unverified
from .messages import agent_msg, msg
from .store import CONDUCTOR, Ensemble, EnsembleError

KINDS = ("instruction", "correction", "preference", "decision")
NOTIFY_KINDS = ("instruction", "correction")  # 这两类一记下就通知在场成员；偏好和决定只上看板
REQUEST = "request"  # ens scope --request 记下的那句要求；只有最新一句算在效
CARRY_CAP = 12  # 成员首条消息和交接文字里最多带几条在效条目
STALE_ACCEPTS = 10  # 成果条目之后又接受了这么多任务，ens accept 就提醒一句
# Instructions and corrections recorded within this many seconds of each other reach members in one post,
# sent once this long has passed without a new entry (ENSEMBLE_SAID_BATCH_SECONDS overrides).
BATCH_SECONDS = 60
NOTICE_FILE = "said-notice.json"  # the batch waiting to be announced: {"entries": [n, ...], "last": epoch}


def batch_seconds() -> float:
    try:
        return float(os.environ.get("ENSEMBLE_SAID_BATCH_SECONDS", BATCH_SECONDS))
    except ValueError:
        return BATCH_SECONDS


# 用户说过的话 ------------------------------------------------------------------


def said_entries(e: Ensemble) -> list[dict]:
    """全部条目，包括不再适用的，按记录顺序。"""
    return e._read("said.json", {"entries": []})["entries"]


def _present(members: dict) -> list[str]:
    return [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]


def add_said(e: Ensemble, quote: str, kind: str, by: str, *, quiet: bool = False) -> tuple[dict, dict, list[str]]:
    """追加一条用户原话，场记在看板上记一行（不点名）。返回 (条目, 帖子, 之后会收到合并通知的成员)。

    指示和纠正不再各自点名：60 秒内连着记下的几条，等 60 秒没有新条目后由场记合成一条帖子通知在场成员
    （flush_notice）。quiet 用于补记：只记下，不通知任何人。"""
    quote = quote.strip()
    if not quote:
        raise EnsembleError(msg("said_empty"))
    if kind not in KINDS:
        raise EnsembleError(msg("said_bad_kind", kind, ", ".join(KINDS)))
    if kind == "decision" and by != "user":
        from .acceptance import is_bare

        if is_bare(quote):  # "继续" typed into an agent's terminal decides nothing; it once closed three tickets
            raise EnsembleError(msg("said_bare_decision", quote))
    with e.lock():
        if e.meta().get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        members = e.members()
        now = time.time()
        _flush_locked(e, members, now)
        entries = said_entries(e)
        entry = {"n": len(entries) + 1, "quote": quote, "kind": kind, "at": ops.now(), "by": by}
        post = ops._append(e, members, msg("scribe"), msg("said_post", entry["n"], msg(f"said_kind_{kind}"), quote),
                           kind="said", notify=[], said=entry["n"], said_kind=kind, **({"quiet": True} if quiet else {}))
        entry["seq"] = post["seq"]
        entries.append(entry)
        e._write("said.json", {"entries": entries})
        later = _present(members) if kind in NOTIFY_KINDS and not quiet else []
        waiting = (e.path / NOTICE_FILE).exists()
        if later or waiting:  # any new entry, of any kind, pushes the waiting batch back
            notice = e._read(NOTICE_FILE, {"entries": []})
            e._write(NOTICE_FILE, {"entries": [*notice["entries"], *([entry["n"]] if later else [])], "last": now})
        return entry, post, later


def flush_notice(e: Ensemble, now: float | None = None) -> dict | None:
    """The scribe sends the waiting batch once no entry has come for BATCH_SECONDS. Returns the post."""
    if not (e.path / NOTICE_FILE).exists():
        return None
    with e.lock():
        return _flush_locked(e, e.members(), time.time() if now is None else now)


def _flush_locked(e: Ensemble, members: dict, now: float) -> dict | None:
    path = e.path / NOTICE_FILE
    if not path.exists():
        return None
    notice = e._read(NOTICE_FILE, {"entries": []})
    if now - notice.get("last", 0) < batch_seconds():
        return None
    path.unlink()
    wanted = set(notice["entries"])
    batch = [x for x in said_entries(e) if x["n"] in wanted and not x.get("retired")]
    present = _present(members)
    if not batch or not present or e.meta().get("ended"):
        return None
    lines = "\n".join(msg("said_notice_line", x["n"], msg(f"said_kind_{x['kind']}"), x["quote"]) for x in batch)
    return ops._append(e, members, msg("scribe"), msg("said_notice_post", len(batch), lines),
                       kind="said_notice", notify=present, said=[x["n"] for x in batch])


def note_request(e: Ensemble, request: str, by: str) -> dict | None:
    """ens new、ens scope 记下的要求也是用户原话，追加一条要求类条目；和上一条要求相同时不重复。调用者必须持有锁。"""
    entries = said_entries(e)
    last = next((x for x in reversed(entries) if x["kind"] == REQUEST), None)
    if not request.strip() or (last and last["quote"] == request.strip()):
        return None
    entry = {"n": len(entries) + 1, "quote": request.strip(), "kind": REQUEST, "at": ops.now(), "by": by}
    entries.append(entry)
    e._write("said.json", {"entries": entries})
    return entry


EXCLUSION_KINDS = ("instruction", "correction", "preference", "decision")
COVERAGE = 0.5  # 「不做的部分」那行的内容词里，至少这一比例要出现在所引的原话里
_PAREN = __import__("re").compile(r"[（(][^）)]*[）)]")
_STOP = frozenset("a an and are as at be but by for from in is it of on or so that the this to we with".split())
_WORD = __import__("re").compile(r"[a-z0-9][a-z0-9._-]*|[\u3400-\u9fff]+")


def _tokens(text: str) -> set[str]:
    """拉丁词和数字串各算一个，汉字取相邻两字。括号里的话（理由、出处）不算内容。"""
    out: set[str] = set()
    for word in _WORD.findall(_PAREN.sub(" ", text.casefold())):
        if word[0] < "\u3400":
            if len(word) > 1 and word not in _STOP:
                out.add(word)
        elif len(word) == 1:
            out.add(word)
        else:
            out.update(word[i:i + 2] for i in range(len(word) - 1))
    return out


def check_exclusion(e: Ensemble, line: str, refs: list, request: str | None) -> tuple[list[dict], str | None]:
    """指挥说「不做的部分」是用户亲口说的，引了 ens said 的条目号（或 request，即同一条命令的 --request）。
    返回 (证据, 不成立的原因)；原因为 None 才算数。检查是机械的：条目要存在、没撤下、是用户的话
    （不是 ens scope 自动记的要求）、而且那一行的内容词至少有一半出现在所引原话里。
    它拦得住凭空写的一行，判断不了意思：证据逐条写进范围帖，由用户看。"""
    entries = {x["n"]: x for x in said_entries(e)}
    evidence: list[dict] = []
    for ref in refs:
        if ref == "request":
            if not (request or "").strip():
                return evidence, msg("left_out_said_no_request")
            evidence.append({"n": "request", "quote": request.strip(), "by": CONDUCTOR, "at": ops.now(), "ago": 0})
            continue
        x = entries.get(ref)
        if x is None:
            return evidence, msg("left_out_said_missing", ref)
        if x.get("retired"):
            return evidence, msg("left_out_said_retired", ref)
        if x["kind"] not in EXCLUSION_KINDS:
            return evidence, msg("left_out_said_kind", ref)
        try:
            ago = max(0, int(time.time() - time.mktime(time.strptime(x["at"], "%Y-%m-%d %H:%M:%S"))))
        except ValueError:
            ago = 0
        evidence.append({"n": ref, "quote": x["quote"], "by": x["by"], "at": x["at"], "ago": ago})
    wanted = _tokens(line)
    if wanted:
        have = set().union(*(_tokens(x["quote"]) for x in evidence)) if evidence else set()
        share = len(wanted & have) / len(wanted)
        if share < COVERAGE:
            return evidence, msg("left_out_said_mismatch", int(share * 100), int(COVERAGE * 100))
    return evidence, None


def retire(e: Ensemble, n: int, why: str, by: str) -> dict:
    why = why.strip()
    if not why:
        raise EnsembleError(msg("said_retire_why"))
    with e.lock():
        entries = said_entries(e)
        entry = next((x for x in entries if x["n"] == n), None)
        if entry is None:
            raise EnsembleError(msg("said_missing", n))
        if entry.get("retired"):
            raise EnsembleError(msg("said_already_retired", n))
        entry["retired"] = {"at": ops.now(), "by": by, "why": why}
        members = e.members()
        notify = _present(members) if entry["kind"] in NOTIFY_KINDS else []
        ops._append(e, members, msg("scribe"), msg("said_retired_post", n, entry["quote"], why),
                    kind="said_retired", notify=notify, said=n)
        e._write("said.json", {"entries": entries})
        return entry


def decisions(posts: list[dict]) -> list[dict]:
    """用户在看板上答过的问题，从问答帖子里读，不另存一份。撤回的问题不算。"""
    out = []
    for q, p in ops.questions(posts, include_answered=True).items():
        if "answer" in p and not p.get("withdrawn"):
            at = next((a["time"] for a in reversed(posts) if a.get("kind") == "answer" and a.get("q") == q), p["time"])
            out.append({"q": q, "question": p["text"], "answer": p["answer"], "at": at, "kind": "decision"})
    return out


def in_force(e: Ensemble, posts: list[dict] | None = None) -> list[dict]:
    """在效的条目，按时间先后：没有撤下的原话、最新那句要求，加上用户答过的问题。"""
    entries = [x for x in said_entries(e) if not x.get("retired")]
    requests = [x for x in entries if x["kind"] == REQUEST]
    entries = [x for x in entries if x["kind"] != REQUEST or x is requests[-1]]
    answered = decisions(e.posts() if posts is None else posts)
    return sorted(entries + answered, key=lambda x: x["at"])


def _one_line(text: str, limit: int | None = None) -> str:
    line = " ".join(text.split())
    return line if limit is None or len(line) <= limit else line[: limit - 1] + "…"


def entry_line(x: dict, limit: int | None = None) -> str:
    """一条在效条目的一行英文，给 agent 和交接文字用。"""
    if "q" in x:
        return f"- {x['q']} decision {x['at'][5:16]}: {_one_line(x['question'], limit)} -> answer: \"{_one_line(x['answer'], limit)}\""
    return f"- #{x['n']} {x['kind']} {x['at'][5:16]} ({x['by']}): \"{_one_line(x['quote'], limit)}\""


def human_line(x: dict, limit: int | None = None) -> str:
    """同一条，给人看，跟随合奏语言。"""
    if "q" in x:
        return msg("said_row_answer", x["q"], x["at"][5:16], _one_line(x["question"], limit), _one_line(x["answer"], limit))
    return msg("said_row", x["n"], msg(f"said_kind_{x['kind']}"), x["at"][5:16], x["by"], _one_line(x["quote"], limit))


# 成果 -------------------------------------------------------------------------


def deliverable(e: Ensemble) -> dict | None:
    return e._read("deliverable.json", {}).get("current")


def deliverable_history(e: Ensemble) -> list[dict]:
    return e._read("deliverable.json", {}).get("history", [])


def set_deliverable(e: Ensemble, where: str, open_: str, state: str, by: str) -> dict:
    where, open_, state = where.strip(), open_.strip(), state.strip()
    if not (where and open_ and state):
        raise EnsembleError(msg("deliverable_required"))
    with e.lock():
        if e.meta().get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        data = e._read("deliverable.json", {})
        history = data.get("history", [])
        if data.get("current"):
            history.append(data["current"])
        entry = {"where": where, "open": open_, "state": state, "at": ops.now(), "by": by}
        post = ops._append(e, e.members(), msg("scribe"), msg("deliverable_post", where, open_, state),
                           kind="deliverable", notify=[], deliverable=entry)
        entry["seq"] = post["seq"]
        data.update(current=entry, history=history)  # keeps open_unverified and what is closed
        e._write("deliverable.json", data)
        return entry


def deliverable_text(d: dict | None, open_items: list[dict] | None = None) -> str:
    text = msg("deliverable_none") if not d else msg("deliverable_text", d["where"], d["open"], d["state"], d["at"][5:16], d["by"])
    if open_items:
        text += "\n" + msg("unverified_deliverable", len(open_items),
                           "; ".join(f"{x['id']} {_one_line(x['item'])} ({x['task']})" for x in open_items))
    return text


def deliverable_stale(e: Ensemble) -> bool:
    """成果条目缺失，或者记下它之后又接受了 STALE_ACCEPTS 个以上的任务。"""
    d = deliverable(e)
    since = d.get("seq", 0) if d else 0
    accepts = sum(1 for p in e.posts(since) if p.get("kind") == "accept")
    return d is None or accepts >= STALE_ACCEPTS


# 带给成员 ---------------------------------------------------------------------


def member_lines(e: Ensemble) -> str:
    """成员首条消息里接在目标和完成标准后面的几行。没有条目也没有成果时为空。

    要求类条目不带：目标和最近的要求已经在前面几行里。
    """
    entries = [x for x in in_force(e) if x["kind"] != REQUEST]
    d = deliverable(e)
    if not entries and not d:
        return ""
    out = []
    if entries:
        shown = entries[-CARRY_CAP:]
        out.append(agent_msg("carried_said", len(entries)))
        out += [entry_line(x, 400) for x in shown]
        if len(entries) > len(shown):
            out.append(agent_msg("carried_more", len(entries) - len(shown)))
    if d:
        out.append(agent_msg("carried_deliverable", _one_line(d["where"]), _one_line(d["open"]), _one_line(d["state"]),
                             d["at"][5:16]))
    return "\n".join(out)


# 交接 -------------------------------------------------------------------------


def carry_over(e: Ensemble) -> dict:
    """新一班指挥需要的全部状态，只读。

    键：goal、latest_request、done_when、left_out、left_out_state、said（在效条目，最近 CARRY_CAP 条）、
    said_more（另外还有几条在效）、deliverable、open_questions、answered_questions、unaccepted、
    predecessor（meta 里的上一场编号）、handoff_note（meta 里 handoff_note 原样）。
    """
    from . import rules

    meta, posts = e.meta(), e.posts()
    scope = meta.get("scope") or {}
    entries = [x for x in in_force(e, posts) if x["kind"] != REQUEST]  # 目标和最近的要求另有字段
    asked = ops.questions(posts, include_answered=True)
    open_q = [{"q": q, "text": p["text"], "at": p["time"], "options": p.get("options", [])}
              for q, p in asked.items() if "answer" not in p and not p.get("withdrawn")]
    answered = [{"q": x["q"], "text": x["question"], "answer": x["answer"], "at": x["at"]} for x in decisions(posts)]
    unaccepted = [{"id": t["id"], "owner": t.get("owner"), "state": t["state"], "title": t["title"],
                   "result_seq": t.get("result_seq")}
                  for t in e.tasks()["tasks"] if t["state"] not in ("accepted", "dropped")]
    return {
        "id": e.id,
        "title": meta.get("title"),
        "goal": rules.scope_goal(scope) if scope else None,
        "latest_request": scope.get("request"),
        "done_when": scope.get("done_when"),
        "left_out": scope.get("left_out"),
        "left_out_state": scope.get("left_out_state"),
        "said": entries[-CARRY_CAP:],
        "said_more": max(0, len(entries) - CARRY_CAP),
        "deliverable": deliverable(e),
        "open_questions": open_q,
        "answered_questions": answered,
        "unaccepted": unaccepted,
        "predecessor": meta.get("predecessor"),
        "handoff_note": meta.get("handoff_note"),
    }


def carry_over_text(e: Ensemble) -> str:
    """同样内容的文字，不超过 60 行，跟随合奏语言。

    只有一份：就是 carryover.summary，ens new --fresh 发到新看板的接续摘要和 ens status --carry-over 打印的都是它。
    """
    from . import carryover

    return carryover.summary(e)


def status_lines(e: Ensemble) -> list[str]:
    """ens status 里的几行：在效条目数、最近三条、成果。"""
    entries = in_force(e)
    d = deliverable(e)
    if not entries and not d:
        return []
    out = [msg("said_status", len(entries))]
    out += ["  " + human_line(x, 100) for x in entries[-3:]]
    if d:
        out.append(deliverable_text(d, unverified.open_items(e)))
    return out


def recap_lines(e: Ensemble, posts: list[dict]) -> list[str]:
    entries = in_force(e, posts)
    out = ["", msg("said_status", len(entries))]
    out += ["  " + human_line(x, 200) for x in entries[-CARRY_CAP:]] or [msg("recap_none")]
    if len(entries) > CARRY_CAP:
        out.append(msg("said_more_human", len(entries) - CARRY_CAP))
    out.append(deliverable_text(deliverable(e), unverified.open_items(e)))
    return out

