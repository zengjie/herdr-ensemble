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

from . import agents, memory, ops, roles, rules, workspace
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
           brief: "str | Callable[[], str] | None" = None, role: str | None = None) -> tuple[str, dict | None]:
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
        brief = task["title"] if brief is None else (brief() if callable(brief) else brief).strip()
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
    if role:
        new["member_role"] = role
    elif "member_role" not in new and m.get("model_role"):
        new["member_role"] = m["model_role"]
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
                                      brief=agent_msg("accepted_wait") if accepted else brief,
                                      shared_editor=ops.shares_workspace_for_editing(new, meta["cwd"]),
                                      carried=memory.member_lines(e))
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
        current.update({k: new[k] for k in ("agent", "model", "effort", "parent", "session_id", "started", "member_role")
                        if k in new})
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


def _evidence(post: dict) -> str:
    task = f" [{post['task']}]" if post.get("task") else ""
    return f"#{post['seq']} {post['agent']}{task}: “{_line(post['text'], 500)}”"


def recap(e: Ensemble) -> str:
    meta, members, posts = e.meta(), e.members(), e.posts()
    tasks = e.tasks()["tasks"]
    active = {name: m for name, m in members.items() if not m.get("dismissed")}
    present = {name: m for name, m in active.items() if name != CONDUCTOR}
    briefs = {t["id"]: t.get("brief_seq") for t in tasks}
    brief_seqs = set(briefs.values())
    latest = {}
    current = {}
    mentions = {}
    landings = {}
    legacy_land = None
    # Like ens status, count ordinary mentions since the recipient last posted.
    for p in posts:
        name, seq, task = p["agent"], p["seq"], p.get("task")
        mentions.pop(name, None)
        if not p.get("kind") and seq not in brief_seqs:
            for recipient in p.get("mentions", ()):
                if recipient in active:
                    mentions.setdefault(recipient, []).append(p)
        if name in present and leading_tag(p["text"]) in ("checkpoint", "handoff", "done"):
            latest[name] = p
            assignment = present[name].get("task")
            brief_seq = briefs.get(assignment)
            if task == assignment or (task is None and brief_seq is not None and seq > brief_seq):
                current[name] = p
        if p.get("kind") == "land":
            if "target_sha" in p:
                landings[p["member"], task] = p
            else:
                legacy_land = p

    scope = meta.get("scope")
    out = [msg("recap_title", meta["title"], e.id, msg("ended_suffix") if meta.get("ended") else "", meta["cwd"],
               meta.get("created", "-"))]
    if scope and all(field in scope for field in ("request", "done_when", "left_out")):
        seq = scope.get("updated_seq")
        source = msg("recap_scope_post", seq) if seq else msg("recap_scope_initial" if seq == 0 else "recap_scope")
        out += [source, ops.scope_text(scope)]
    else:
        out.append(msg("recap_scope_missing"))

    out += memory.recap_lines(e, posts)

    asked = ops.questions(posts, include_answered=True)
    pending = {q: p for q, p in asked.items() if "answer" not in p}
    out += ["", msg("recap_pending", len(pending))]
    for q, p in pending.items():
        out.append(f"  {q} {_evidence(p)}")
        if p.get("options"):
            out.append(msg("recap_options", msg("separator").join(p["options"])))
    if not pending:
        out.append(msg("recap_none"))

    reported = [t for t in tasks if t["state"] == "reported"]
    out += ["", msg("recap_reported", len(reported))]
    for t in reported:
        ref = f"#{t['result_seq']}" if t.get("result_seq") else "-"
        out.append(msg("recap_reported_task", t["id"], t.get("owner") or "-", ref, t["title"]))
    if not reported:
        out.append(msg("recap_none"))

    out += ["", msg("recap_mentions")]
    for name, pending_posts in mentions.items():
        for p in pending_posts:
            out.append(f"  {name} ← {_evidence(p)}")
    if not mentions:
        out.append(msg("recap_none"))

    out += ["", msg("recap_members")]
    for name, m in present.items():
        post = current.get(name)
        last = _evidence(post) if post else msg("recap_no_report")
        if post is None and name in latest:
            last = msg("recap_historical", _evidence(latest[name]))
        program = m.get("agent") or "-"
        if m.get("model") or m.get("effort"):
            program += f" {m.get('model') or '-'}/{m.get('effort') or '-'}"
        out.append(msg("recap_member", name, program, m.get("task") or "-", last))
    if not present:
        out.append(msg("recap_none"))

    if landings or legacy_land:
        out += ["", msg("recap_landings")]
        for p in sorted(landings.values(), key=lambda p: p["seq"]):
            out.append(msg("recap_land", p["seq"], p["member"], p.get("task") or "-", p["target_sha"],
                           msg("recap_land_merged" if p["merged"] else "recap_land_stopped"),
                           workspace.check_text(p["before_check"]), workspace.check_text(p["after_check"])))
        if legacy_land:
            out.append(msg("recap_land_legacy", legacy_land["seq"]))

    answered = {q: p for q, p in asked.items() if "answer" in p and not p.get("withdrawn")}
    out += ["", msg("recap_answered", len(answered))]
    for q, p in answered.items():
        out.append(f"  {q} {_evidence(p)}")
        if p.get("options"):
            out.append(msg("recap_options", msg("separator").join(p["options"])))
        out.append(msg("recap_answer", _line(p["answer"], 500)))
    if not answered:
        out.append(msg("recap_none"))

    out += ["", msg("recap_tasks", len(tasks))]
    for t in tasks:
        out.append(msg("recap_task", t["id"], t["state"], t.get("owner") or "-", t["title"]))
    if not tasks:
        out.append(msg("recap_none"))

    conductor_read = members.get(CONDUCTOR, {}).get("last_read_seq")
    if conductor_read is not None:
        out += ["", msg("recap_cursor", posts[-1]["seq"] if posts else 0, conductor_read)]
    out += ["", msg("recap_next")]
    return "\n".join(out)
