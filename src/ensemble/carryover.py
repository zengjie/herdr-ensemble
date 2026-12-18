"""接续摘要：换一场新合奏或换一位指挥时，ens 自己（不经模型）从看板整理出新指挥需要知道的事。

ens new --fresh 把旧合奏的摘要写成新合奏的第一条帖子（场记发，kind carryover）；
新终端接任时在输出里打印当前这场的摘要；ens status --carry-over 随时打印。
指挥的交接说明和 E-106 的长跑提醒共用 ensemble.json 的 handoff_note 字段：
{"path": 绝对路径, "time": epoch 秒, "seq": 记录时看板最新帖号}。
"""
from __future__ import annotations

from pathlib import Path

from . import ops, rules
from .messages import msg
from .store import CONDUCTOR, Ensemble

LIST_CAP = 10
ANSWERED_SHOWN = 3
ANSWERED_WIDTH = 100
NOTE_LINES = 12
MAX_LINES = 60
DONE_STATES = ("accepted", "dropped")


def _line(text: str, width: int = 160) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= width else one[:width - 1] + "…"


def _capped(items: list[str], keep_last: bool = False) -> list[str]:
    if len(items) <= LIST_CAP:
        return items
    rest = len(items) - LIST_CAP
    shown = items[-LIST_CAP:] if keep_last else items[:LIST_CAP]
    return shown + [msg("carry_more", rest)]


def left_out_state(scope: dict) -> str:
    state = scope.get("left_out_state")
    if state in ("proposed", "agreed", "user_said"):
        return msg(f"carry_left_out_{state}")
    return msg("carry_left_out_in_force")


def note_of(e: Ensemble) -> tuple[str, list[str]] | None:
    """指挥的交接说明：(路径, 前几行)。没有或读不到时返回 None。"""
    note = e.meta().get("handoff_note")
    if not isinstance(note, dict) or not note.get("path"):
        return None
    path = str(note["path"])
    try:
        lines = [ln.rstrip() for ln in Path(path).read_text().splitlines() if ln.strip()]
    except OSError:
        return path, [msg("carry_note_unreadable")]
    shown = lines[:NOTE_LINES]
    if len(lines) > NOTE_LINES:
        shown.append(msg("carry_more", len(lines) - NOTE_LINES))
    return path, shown


def ago(seconds: float, english: bool = False) -> str:
    """一段时间说成「20 分钟」「2 小时 5 分钟」「不到 1 分钟」。"""
    minutes = int(max(0, seconds) // 60)
    key = "ago_en" if english else "ago"
    if minutes < 1:
        return msg(f"{key}_under")
    if minutes < 60:
        return msg(f"{key}_minutes", minutes)
    if minutes < 48 * 60:
        return msg(f"{key}_hours", minutes // 60, minutes % 60)
    return msg(f"{key}_days", minutes // 1440)


def note_age(e: Ensemble, now: float | None = None) -> str:
    """交接说明是什么时候记的、距现在多久、之后看板上又有多少条帖子：帖子多就说明有些事它没写到。"""
    import time

    now = time.time() if now is None else now
    note = e.meta().get("handoff_note") or {}
    when = time.strftime("%m-%d %H:%M", time.localtime(note.get("time") or 0))
    return msg("carry_note_age", when, ago(now - (note.get("time") or 0)),
               max(0, e.last_seq() - int(note.get("seq") or 0)))


def handover_text(e: Ensemble, now: float | None = None) -> str:
    """换班第一条消息里关于交接说明的一段（英文，只给 agent 看）：有登记就给路径和「换班前多久写的」，
    没有就明说没有。--no-note 的意思是不等指挥现写，不是不交已经登记的说明。
    新合奏（ens new --fresh）自己还没有说明，用上一场的。"""
    import time
    from . import store
    from .messages import agent_msg

    now = time.time() if now is None else now
    holder = e
    note = holder.meta().get("handoff_note")
    if not (isinstance(note, dict) and note.get("path")) and e.meta().get("predecessor"):
        try:
            holder = store.find(e.meta()["predecessor"], None)
            note = holder.meta().get("handoff_note")
        except store.EnsembleError:
            note = None
    if not (isinstance(note, dict) and note.get("path")):
        return agent_msg("refresh_note_none")
    when = time.strftime("%m-%d %H:%M", time.localtime(note.get("time") or 0))
    after = max(0, holder.last_seq() - int(note.get("seq") or 0))
    return agent_msg("refresh_note_given", note["path"], ago(now - (note.get("time") or 0), english=True), when, after)


def record_note(e: Ensemble, text: str) -> Path:
    """把 ens new --fresh --note 给的交接说明存进这场的状态目录，并记进 handoff_note 字段。"""
    from . import pace

    path = e.path / "handoff-note.md"
    path.write_text(text.rstrip() + "\n")
    pace.record_note(e, str(path))  # 和 ens handoff-note 写同一个字段
    return path


def summary(e: Ensemble) -> str:
    """这场合奏的接续摘要，不超过 MAX_LINES 行。"""
    meta, posts = e.meta(), e.posts()
    out = [msg("carry_head", e.id, meta.get("title", ""))]
    scope = meta.get("scope")
    if scope:
        goal = rules.scope_goal(scope)
        out.append(msg("carry_goal", _line(goal)))
        if scope["request"].strip() != goal.strip():
            out.append(msg("carry_request", _line(scope["request"])))
        out.append(msg("carry_done_when", _line(scope["done_when"])))
        out.append(msg("carry_left_out", _line(scope["left_out"]), left_out_state(scope)))
        if scope.get("left_out_declined"):
            out.append(msg("carry_left_out_declined", _line(scope["left_out_declined"])))
    else:
        out.append(msg("scope_missing"))
    # 用户说过的话（ens said）和成果条目（ens deliverable）：在效条目只列 ens said 记下的，用户答过的问题在下面另列
    from . import memory

    state = memory.carry_over(e)
    said = [x for x in memory.in_force(e, posts) if "q" not in x and x["kind"] != memory.REQUEST]
    if said:
        out += [msg("carry_said", len(said)), *_capped([f"- {memory.human_line(x, 160)}" for x in said], keep_last=True)]
    out.append(memory.deliverable_text(state["deliverable"]))
    if state["predecessor"]:
        out.append(msg("carry_predecessor", state["predecessor"]))
    asked = ops.questions(posts, include_answered=True)
    waiting = [f"- {q} {_line(p['text'])}" for q, p in asked.items() if "answer" not in p]
    # 已答的问题只列条数和最近三条，每条截成 100 字的一行：多数是推送一类的确认，新指挥用不上
    answered = [_line(f"- {q} {p['text']} → {p['answer']}", ANSWERED_WIDTH)
                for q, p in asked.items() if "answer" in p and not p.get("withdrawn")]
    if waiting:
        out += [msg("carry_waiting", len(waiting)), *_capped(waiting)]
    if answered:
        out += [msg("carry_answered", len(answered)), *answered[-ANSWERED_SHOWN:]]
        if len(answered) > ANSWERED_SHOWN:
            out.append(msg("carry_answered_more", len(answered) - ANSWERED_SHOWN))
    members = e.members()
    open_tasks = [t for t in e.tasks()["tasks"] if t["state"] not in DONE_STATES]
    if open_tasks:
        rows = []
        for t in open_tasks:
            owner = t.get("owner") or "-"
            gone = owner in members and members[owner]["dismissed"]
            rows.append(f"- {t['id']} {t['state']} {owner}{msg('carry_owner_left') if gone else ''} {_line(t['title'], 100)}")
        out += [msg("carry_tasks", len(open_tasks)), *_capped(rows)]
    present = [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]
    if present:
        out.append(msg("carry_present", msg("separator").join(present)))
    out.append(msg("carry_board", e.board_path))
    if note := note_of(e):
        path, lines = note
        out += [msg("carry_note", path), *(f"  {ln}" for ln in lines)]
        out.append(note_age(e))
    else:  # 换班不等交接说明（上一班的对话可能满得写不动了）：缺了要说出来，新指挥才知道只有这份摘要
        out.append(msg("carry_no_note"))
    if len(out) > MAX_LINES:
        out = out[:MAX_LINES - 1] + [msg("carry_more", len(out) - MAX_LINES + 1)]
    from . import tickets

    # 工单系统的做法说明不算在行数上限里：截掉一半的说明比没有更糟
    section = tickets.guidance_for(e)
    return "\n".join(out) + ("\n\n" + section.rstrip("\n") if section else "")


def post(new: Ensemble, old: Ensemble) -> dict:
    """把旧合奏的摘要写成新合奏的帖子，并在新合奏里记下前一场。"""
    text = summary(old)
    with new.lock():
        meta = new.meta()
        meta["predecessor"] = old.id
        new.save_meta(meta)
        return ops._append(new, new.members(), msg("scribe"), msg("carry_post_lead", old.id) + "\n" + text,
                           kind="carryover", notify=[], predecessor=old.id)


def latest_post(e: Ensemble) -> dict | None:
    return next((p for p in reversed(e.posts()) if p.get("kind") == "carryover"), None)
