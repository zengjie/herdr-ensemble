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


def _in_flight(e: Ensemble, posts: list[dict]) -> dict:
    """换班那一刻正在进行、新指挥不能漏掉的事：等验收的交付帖、指挥没读的点名、等用户回答的问题、巡查开着没有。"""
    from . import unread, watch

    by_seq = {p["seq"]: p for p in posts}
    done = []
    for t in e.tasks()["tasks"]:
        if t.get("state") == "reported" and t.get("result_seq"):
            p = by_seq.get(t["result_seq"]) or {}
            done.append((t["id"], t.get("owner") or "-", t["result_seq"], (p.get("time") or "")[11:16]))
    boss = e.members().get(CONDUCTOR)
    mentions = [p["seq"] for p in unread.unread_mentions(posts, boss)] if boss else []
    waiting = [q for q, p in ops.questions(posts, include_answered=True).items() if "answer" not in p]
    return {"done": done, "unread": mentions, "questions": waiting, "watch": bool(watch.state(e).get("enabled"))}


def _seqs(seqs: list[int]) -> str:
    shown = ", ".join(f"#{n}" for n in seqs[:LIST_CAP])
    return shown + (f" (+{len(seqs) - LIST_CAP})" if len(seqs) > LIST_CAP else "")


def in_flight_text(e: Ensemble) -> str:
    """换班第一条消息里「换班时正在进行的事」一段（英文，只给 agent 看）。什么都没有时返回空字符串。"""
    from .messages import agent_msg

    got = _in_flight(e, e.posts())
    lines = []
    if got["done"]:
        lines.append(agent_msg("flight_done", ", ".join(f"#{seq} ({task}, {owner}{' ' + hm if hm else ''})"
                                                         for task, owner, seq, hm in got["done"][:LIST_CAP])))
    if got["unread"]:
        lines.append(agent_msg("flight_unread", _seqs(got["unread"])))
    if got["questions"]:
        lines.append(agent_msg("flight_questions", ", ".join(got["questions"][:LIST_CAP])))
    if got["watch"]:
        lines.append(agent_msg("flight_watch"))
    return "\n".join([agent_msg("flight_head"), *lines]) if lines else ""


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
    # 先列交接说明之后用户做的决定：新指挥最先读到的必须是用户最新的话（见 decisions_since_note 上面的说明）
    decided = decisions_lines(e, agent=False, posts=posts)
    out = [*decided, *([""] if decided else []), msg("carry_head", e.id, meta.get("title", ""))]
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
    flight = _in_flight(e, posts)
    if flight["done"]:
        out += [msg("carry_awaiting", len(flight["done"])),
                *_capped([msg("carry_awaiting_row", task, owner, seq, hm) for task, owner, seq, hm in flight["done"]])]
    if flight["unread"]:
        out.append(msg("carry_unread", _seqs(flight["unread"])))
    if flight["watch"]:
        out.append(msg("carry_watch"))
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


# 交接说明之后用户做的决定 -----------------------------------------------------------
# 12-19 23:03 用户在工单系统的侧栏答了「选 C：暂不部署」，23:07 的自动换班第一条消息里只有交接说明的路径，接续摘要里这句
# 是十条在效原话里的最后一条，紧挨着更早的「继续」；交接说明自己的「接班指引」还写着验收后部署。新一班 23:21 部署了。
# 所以新一班的第一条消息和接续摘要都从这些决定开始，原话照引，带时间。

DECISIONS_CAP = 10


def _epoch(stamp: str) -> float:
    import time

    try:
        return time.mktime(time.strptime(str(stamp)[:19], "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return 0.0


def note_time(e: Ensemble) -> float | None:
    """交接说明登记的时刻（ens handoff-note）；没有说明返回 None。不看文件的修改时刻：12-19 那份说明 23:06 改过，
    写进了用户的「暂不部署」，接班指引却还是「验收后部署」；只有重新登记才算指挥对着最新的决定改完了。"""
    note = e.meta().get("handoff_note")
    if not isinstance(note, dict) or not note.get("path"):
        return None
    return float(note.get("time") or 0)


def decisions_since_note(e: Ensemble, posts: list[dict] | None = None) -> dict:
    """交接说明之后用户做的决定，按时间先后：看板上答过的问题（Q-n，包括在工单系统里答、场记读回来的）、场记读到的
    工单系统澄清回复、ens said 记下的在效原话。没有交接说明时从上一次换班算起（一次也没换过就不列）。
    返回 {"since": 起点 epoch 或 None, "basis": "note"|"shift"|None, "items": [...], "note_stale": bool}；
    每项 {"at": epoch, "when": "MM-DD HH:MM", "source", "kind", "quote", "question"}。"""
    from . import memory

    posts = e.posts() if posts is None else posts
    since, basis = note_time(e), "note"
    if since is None:
        shift = next((p for p in reversed(posts) if p.get("kind") == "conductor_shift"), None)
        since, basis = (_epoch(shift["time"]), "shift") if shift else (None, None)
    if since is None:
        return {"since": None, "basis": None, "items": [], "note_stale": False}
    asked = ops.questions(posts, include_answered=True)
    items, quotes = [], set()
    for x in memory.in_force(e, posts):
        at = _epoch(x["at"])
        if at <= since:
            continue
        if "q" in x:
            via_tickets = bool((asked.get(x["q"]) or {}).get("ticket_question"))
            items.append({"at": at, "source": x["q"], "kind": "tickets" if via_tickets else "board",
                          "quote": x["answer"], "question": x["question"]})
        else:
            if x["quote"].strip() in quotes:  # ens scope --request 和 ens said 常常记同一句
                continue
            quotes.add(x["quote"].strip())
            items.append({"at": at, "source": f"#{x['n']}", "kind": x["kind"], "quote": x["quote"], "question": ""})
    for p in posts:
        if p.get("kind") == "tickets_clarify" and _epoch(p["time"]) > since:
            items.append({"at": _epoch(p["time"]), "source": p.get("q") or "", "kind": "clarify",
                          "quote": p.get("reply") or p["text"].removeprefix(f"@{CONDUCTOR} "), "question": ""})
    items.sort(key=lambda x: x["at"])
    import time

    for x in items:
        x["when"] = time.strftime("%m-%d %H:%M", time.localtime(x["at"]))
    return {"since": since, "basis": basis, "items": items, "note_stale": basis == "note" and bool(items)}


def _decision_row(x: dict, agent: bool) -> str:
    from .messages import agent_msg

    say = agent_msg if agent else msg
    quote, question = _line(x["quote"], 200), _line(x["question"], 80)
    if x["kind"] in ("board", "tickets"):
        return say(f"decided_row_{x['kind']}", x["when"], x["source"], question, quote)
    if x["kind"] == "clarify":
        return say("decided_row_clarify", x["when"], x["source"], quote)
    kind = x["kind"] if agent else msg(f"said_kind_{x['kind']}")
    return say("decided_row_said", x["when"], x["source"], kind, quote)


def decisions_lines(e: Ensemble, agent: bool, posts: list[dict] | None = None) -> list[str]:
    """「交接说明之后用户做的决定」一段：给新一班的第一条消息（英文）和接续摘要（跟随合奏语言）。"""
    import time
    from .messages import agent_msg

    say = agent_msg if agent else msg
    got = decisions_since_note(e, posts)
    if got["basis"] is None:
        return []
    when = time.strftime("%m-%d %H:%M", time.localtime(got["since"]))
    head = say("decided_head_note" if got["basis"] == "note" else "decided_head_shift", when)
    if not got["items"]:
        return [head + " " + say("decided_none")]
    rows = [_decision_row(x, agent) for x in got["items"]]
    if len(rows) > DECISIONS_CAP:
        rows = [say("decided_older", len(rows) - DECISIONS_CAP)] + rows[-DECISIONS_CAP:]
    lines = [head, *rows]
    if got["note_stale"]:
        lines.append(say("decided_note_stale"))
    return lines
