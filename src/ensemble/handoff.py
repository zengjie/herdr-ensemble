"""换人和摘要。

ens rotate 用一份写在看板上的交接说明，把一位成员换成同名的新成员：旧成员的对话随它的终端结束，
对后面有用的那一小部分（现在做到哪、定下的事和原因、踩过的坑、没做完的事）留在交接说明里。
状态目录里不另存新文件：请求是一条 kind 为 handoff_request 的帖子，交接说明是成员发的、开头为 [handoff] 的帖子，
换完人后留一条 kind 为 rotate 的帖子，下一次换同一个名字时从这条之后重新算。

ens recap 只读状态目录，打印一份让新开的或被压缩过的指挥对话能接着干的摘要。
"""
from __future__ import annotations

import re
import time
import uuid

from . import agents, ops, roles, rules
from .hc import Hc, HcError
from .messages import agent_msg, msg
from .store import CONDUCTOR, Ensemble, EnsembleError, leading_tag


def handoff_state(posts: list[dict], name: str) -> tuple[dict | None, dict | None]:
    """(最近一次给 name 的交接请求, 请求之后 name 发的最后一份交接说明)。换人之后重新算。"""
    request = handoff = None
    for p in posts:
        if p.get("member") == name and p.get("kind") == "rotate":
            request = handoff = None
        elif p.get("member") == name and p.get("kind") == "handoff_request":
            request, handoff = p, None
        elif request and p["agent"] == name and leading_tag(p["text"]) == "handoff":
            handoff = p
    return request, handoff


def _original_brief(name: str, task: dict, posts: list[dict]) -> str:
    post = next((p for p in posts if p["seq"] == task["brief_seq"]), None)
    return re.sub(rf"^@{re.escape(name)}\s+", "", post["text"]).strip() if post else task["title"]


def rotate(e: Ensemble, who: str, hc: Hc, name: str, *, model: str | None = None, effort: str | None = None,
           agent: str | None = None, note: bool = True, task_id: str | None = None,
           brief: str | None = None, role: str | None = None) -> tuple[str, dict | None]:
    """返回 (要打印的话, 新成员的名册记录)。第一次运行只请求交接说明，记录是 None。"""
    if name == CONDUCTOR:
        raise EnsembleError(msg("rotate_conductor"))
    members = e.members()
    m = members.get(name)
    if not m:
        raise EnsembleError(msg("unknown_member", name, ops._present(members)))
    if m["dismissed"]:
        raise EnsembleError(msg("already_left", name))
    old_task = m.get("task")
    if not old_task:
        raise EnsembleError(msg("rotate_no_task", name))
    if brief is not None and not task_id:
        raise EnsembleError(msg("brief_needs_task"))
    if task_id:
        task = ops._open_task(e.tasks(), task_id)
        brief = task["title"] if brief is None else brief.strip()
        if not brief:
            raise EnsembleError(msg("empty_brief"))
    posts = e.posts()
    request, handoff = handoff_state(posts, name)
    if note and request is None:
        with e.lock():
            p = ops._append(e, e.members(), who, agent_msg("handoff_request", name), task=old_task,
                            kind="handoff_request", member=name)
        return msg("handoff_asked", name, p["seq"]) + (msg("repeat_task", task_id) if task_id else ""), None
    if note and handoff is None:
        return msg("handoff_waiting", name, request["seq"]), None

    meta = e.meta()
    terminal = m["terminal"]
    info = hc.get(terminal) if terminal else None
    parent = m.get("parent") or (info or {}).get("parent")
    if not isinstance(parent, str) or not parent:
        raise EnsembleError(msg("no_parent", name))
    new_agent = agent or m["agent"]
    changed = new_agent != m["agent"]
    notice = ""
    if role:
        model, effort, defaults = roles.select(new_agent, role, model, effort)
        role_options = bool(defaults) and new_agent not in agents.PRESETS
        if not defaults:
            notice = msg("role_missing", new_agent, role) + "\n"
    else:
        model = model or (None if changed else m["model"])
        effort = effort or (None if changed else m.get("effort"))
        role_options = not changed and m.get("role_options", False)
    new = dict(m, agent=new_agent, parent=parent, model=model, effort=effort, role_options=role_options)
    new.pop("session_id", None)
    new.pop("started", None)
    if new_agent == "claude":
        new["session_id"] = str(uuid.uuid4())
    elif new_agent == "codex":
        new["started"] = time.time()
    command = ops._member_command(e, new)  # 先确认命令能生成，再动旧成员
    # ens wait 收到退出信号后也要拿锁注销，结束旧终端时不能持锁。
    if terminal:
        ops._end_terminal(hc, terminal)
    with e.lock():
        members = e.members()
        current = members[name]
        if current["terminal"] != terminal or current["dismissed"]:
            raise EnsembleError(msg("terminal_changed", name))
        current.update(terminal=None)
        current.pop("waiter", None)
        current.pop("startup_prompt", None)
        current.pop("model_role", None)
        current.pop("role_options", None)
        tasks = e.tasks()
        if task_id:
            try:
                task = ops._open_task(tasks, task_id)
            except EnsembleError:
                e.save_members(members)  # 等旧终端退出时，任务可能已被别人领取
                raise
            seq = e.last_seq() + 1
        else:
            task = ops._find_task(tasks, old_task)
            seq = task["brief_seq"] or 0
            brief = _original_brief(name, task, posts)
        accepted = task["state"] == "accepted"
        message = rules.first_message(title=meta["title"], name=name, task=task["id"],
                                      seq=None if accepted else seq, branch=m.get("branch"), scope=meta.get("scope"),
                                      brief=agent_msg("accepted_wait") if accepted else brief)
        if note:
            message += agent_msg("handoff_intro", handoff["seq"], handoff["text"].strip(), old_task)
            if accepted:
                message += "\n\n" + agent_msg("accepted_wait")
        elif not accepted:
            message += agent_msg("nonote_intro", task["id"])
        if new_agent == "codex":
            message = ops._marker(e, name) + message
        try:
            address = ops._run_member(e, hc, name, new, command, message)
        except HcError as err:
            e.save_members(members)
            raise EnsembleError(msg("rotate_failed", name, err.message))
        if task_id:
            p = ops._append(e, members, who, f"@{name} {brief}", task=task_id, kind="brief", notify=[])
            task.update(owner=name, state="claimed", brief_seq=p["seq"])
            current["task"] = task_id
            e.save_tasks(tasks)
        for key in ("session_id", "started"):
            current.pop(key, None)
        current.update({k: new[k] for k in ("agent", "model", "effort", "parent", "session_id", "started") if k in new})
        current.update(terminal=address, launched=True, last_nudged_seq=current["last_read_seq"])
        if role_options:
            current["role_options"] = True
        e.save_members(members)
        old = f"{m['agent']} {m['model'] or msg('default')}/{m.get('effort') or msg('default')}"
        now = f"{new_agent} {new['model'] or msg('default')}/{new.get('effort') or msg('default')}"
        ops._append(e, members, who, msg("rotate_note", name, old, now, f"#{handoff['seq']}" if note else msg("none")),
                    kind="rotate", notify=[], member=name, task=task["id"])
        return notice + msg("rotated", name, address, now), dict(current, name=name)


# 摘要 ---------------------------------------------------------------------


def _line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _first_line(text: str, limit: int = 200) -> str:
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    return _line(first, limit)


def recap(e: Ensemble) -> str:
    meta, members, posts = e.meta(), e.members(), e.posts()
    tasks = e.tasks()["tasks"]
    out = [msg("recap_title", meta["title"], e.id, msg("ended_suffix") if meta.get("ended") else "", meta["cwd"],
               meta.get("created", "-")),
           msg("recap_cursor", e.last_seq(), members[CONDUCTOR]["last_read_seq"]), ""]

    asked = ops.questions(posts, include_answered=True)
    answered = {q: p for q, p in asked.items() if "answer" in p}
    out.append(msg("recap_answered", len(answered)))
    for q, p in answered.items():
        task = f" [{p['task']}]" if p.get("task") else ""
        out.append(f"  {q}{task} {_line(p['text'], 500)}")
        if p.get("options"):
            out.append(msg("recap_options", msg("separator").join(p["options"])))
        out.append(msg("recap_answer", _line(p["answer"], 500)))
    if not answered:
        out.append(msg("recap_none"))

    out += ["", msg("recap_tasks", len(tasks))]
    for t in tasks:
        out.append(msg("recap_task", t["id"], t["state"], t["owner"] or "-", t["title"]))
    if not tasks:
        out.append(msg("recap_none"))

    out += ["", msg("recap_members")]
    present = [(n, m) for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]
    for name, m in present:
        mine = [p for p in posts if p["agent"] == name and leading_tag(p["text"]) in ("done", "handoff")]
        last = msg("recap_last", mine[-1]["seq"], _first_line(mine[-1]["text"])) if mine else msg("recap_no_report")
        program = m["agent"] + (f" {m.get('model') or '-'}/{m.get('effort') or '-'}" if m.get("model") or m.get("effort") else "")
        out.append(msg("recap_member", name, program, m["task"] or "-", last))
    if not present:
        out.append(msg("recap_none"))

    pending = ops.questions(posts)
    out += ["", msg("recap_pending", len(pending))]
    for q, p in pending.items():
        out.append(f"  {q} {_line(p['text'], 500)}")
        if p.get("options"):
            out.append(msg("recap_options", msg("separator").join(p["options"])))
    if not pending:
        out.append(msg("recap_none"))
    out += ["", msg("recap_next")]
    return "\n".join(out)
