"""命令行入口：ensemble，短别名 ens。"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

from . import agents, ops, roles, store, suggest, usage, waits  # context、limits、setup、stats 只有少数命令用，在那几条命令里才导入（连带的 sqlite3、uuid、dataclasses 不便宜）
from .messages import agent_msg, environment_language, language, msg, using_language
from .hc import CONDUCTOR_LABEL, Hc, HcError
from .store import CONDUCTOR, EnsembleError


PLAY_INSTRUMENTS = ("harp", "piano", "celesta", "musicbox", "vibes", "marimba", "guitar", "flute")


def _terminal() -> str | None:
    return os.environ.get("HC_TERMINAL_ID") or None


def _ensemble(args) -> store.Ensemble:
    e = store.find(args.ensemble or os.environ.get("ENSEMBLE_ID"), _terminal())
    if (invocation := usage.current.get()) is not None:
        invocation.identify(e)
    language.set(e.meta().get("lang", "zh"))
    return e


def _text(value: str | None) -> str:
    """命令行上的文字；省略或写成 - 时从标准输入读。"""
    return ops.read_piped() if value in (None, "-") else value


# 各个命令 -------------------------------------------------------------------


def _conductor_label(e: store.Ensemble, *, clear: bool = False, repair: bool = False,
                     terminal: str | None = None) -> None:
    hc = Hc()
    terminal = terminal or e.members()[CONDUCTOR]["terminal"]
    key = CONDUCTOR_LABEL
    value = e.id
    try:
        if clear or repair:
            info = hc.get(terminal)
            if info is None:
                if clear:
                    print(msg("label_missing", terminal, key), file=sys.stderr)
                return
            current = (info.get("labels") or {}).get(key)
            if repair:
                if current and current != e.id:
                    print(msg("label_conflict", terminal, key, current, e.id), file=sys.stderr)
                if current or info.get("state") != "live":
                    return
            else:
                if current != e.id:
                    return
                value = ""
                if info.get("state") == "live":
                    value = next((other.id for other in store.all_ensembles()
                                  if other.id != e.id and not other.meta().get("ended")
                                  and other.members().get(CONDUCTOR, {}).get("terminal") == terminal), "")
        hc.label(terminal, key, value)
    except HcError as err:
        print(msg("label_error", terminal, key, err.message), file=sys.stderr)


def cmd_mod(args) -> int:
    from . import modinstall

    try:
        return modinstall.run(install=args.action == "install", force=args.force, dry_run=args.dry_run)
    except OSError as err:
        raise EnsembleError(msg("mod_error", err)) from err


def cmd_setup(args) -> int:
    from . import setup

    return setup.run(remove=args.remove, force=args.force, claude_guard=args.claude_guard,
                     codex_guard=args.codex_guard, dry_run=args.dry_run)


def cmd_guard(args) -> int:
    from . import guard
    return guard.hook(_terminal())


def cmd_allow_edit(args) -> int:
    from . import guard
    guard.allow(_ensemble(args), _terminal(), args.file)
    return 0


def cmd_guide(args) -> int:
    if args.role == "member":
        print(agent_msg("guide_member_note"))
        print(agent_msg("member_rules"))
    else:
        from . import build

        text = build.guide_text()
        if args.changes:
            changed, removed = build.guide_changes(build.seen_guide(_terminal()), text)
            if changed is text:
                print(msg("guide_changes_all"))
            elif not changed and not removed:
                print(msg("guide_changes_none"))
            sys.stdout.write(changed)
            for heading in removed:
                print(msg("guide_changes_removed", heading))
            build.remember_guide(_terminal(), text)
            return 0
        sys.stdout.write(text)
        build.remember_guide(_terminal(), text)
        with using_language("en"):  # 说明是给 agent 看的，只有英文；接在后面的问题清单也用英文
            _preflight(_terminal(), stop=False)  # 放在最后：指挥读完说明，最后看到的就是这台机器上要先解决的事
    return 0


def _preflight(terminal: str | None, *, stop: bool) -> None:
    from . import preflight

    found = preflight.problems(terminal)
    if not stop:
        existing = ops.active_in_directory(os.path.realpath(os.getcwd()))
        if existing:
            ids = msg("separator").join(e.id for e in existing)
            found.append((False, msg("guide_active_ensembles", ids, existing[0].id)))
        try:
            own = ops.own_in_directory(os.path.realpath(os.getcwd()), terminal)
        except EnsembleError:
            own = None
        if own is not None:
            found.append((False, msg("guide_own_ensemble", terminal, own.id)))
    fatal = [text for blocks, text in found if blocks]
    # ens guide 把问题接在说明后面，写到同一个输出流：分两个流写，agent 看到的先后顺序就不一定了
    out = sys.stderr if stop else sys.stdout
    for text in (text for blocks, text in found if not blocks):
        print(f"ens: {msg('preflight_note')} {text}", file=out)
    if not fatal:
        return
    report = "\n".join([msg("preflight_blocked"), *(f"- {text}" for text in fatal)])
    if stop:
        raise EnsembleError(report)
    print(f"\nens: {report}", file=out)


def _scope(args) -> dict:
    if not all(value and value.strip() for value in (args.request, args.done_when, args.left_out)):
        raise EnsembleError(msg("scope_required"))
    request = _text(args.request)
    if not request.strip():
        raise EnsembleError(msg("scope_required"))
    return {"request": request, "done_when": args.done_when, "left_out": args.left_out}


def cmd_scope(args) -> int:
    e = _ensemble(args)
    has_fields = any(value is not None for value in (args.request, args.done_when, args.left_out))
    if args.left_out_user_said and not has_fields:
        raise EnsembleError(msg("scope_required"))
    if args.confirm and has_fields:
        raise EnsembleError(msg("scope_confirm_conflict"))
    if args.confirm or has_fields:
        ops.require_conductor(e, _terminal(), msg("scope_action"))
        ops.update_scope(e, None if args.confirm else _scope(args), left_out_user_said=args.left_out_user_said)
    print(ops.scope_text(e.meta().get("scope")))
    return 0


def _resume_conductor(e: store.Ensemble, terminal: str, old: str | None) -> int | None:
    from . import conductor_activity

    conductor_activity.record(terminal)
    if old and old != terminal:
        _conductor_label(e, clear=True, terminal=old)
    _conductor_label(e, terminal=terminal)
    if os.environ.get("ENSEMBLE_NO_DELIVERY"):
        return None
    from . import delivery

    _, pid, note = delivery.restart(e, spawn_delivery)
    if note:
        print(note, file=sys.stderr)
    return pid


def _reuse_ensemble(terminal: str, cwd: str, target: store.Ensemble | None = None) -> int | None:
    # 本终端自己指挥的合奏排在前面：其他终端还在指挥的合奏不挡住它
    candidates = [target] if target else sorted(ops.active_in_directory(cwd),
                                                key=lambda e: not ops.conducted_by(e, terminal))
    hc = Hc()
    for index, e in enumerate(candidates):
        with using_language(e.meta().get("lang", "zh")):
            others = msg("separator").join(other.id for other in candidates[index + 1:])
            try:
                result = ops.reuse_conductor(e, hc, terminal)
            except EnsembleError:
                if others:
                    print(msg("new_other_ensembles", others), file=sys.stderr)
                raise
            if result is None:
                continue
            action, old = result
            pid = None
            if action == "takeover":
                pid = _resume_conductor(e, terminal, old)
            else:
                _conductor_label(e, repair=True, terminal=terminal)
            print(msg(f"new_{action}", e.id, terminal))
            print(msg("new_arguments_ignored", e.id))
            if others:
                print(msg("new_other_ensembles", others))
            return _print_status(e, False, spawned_pid=pid)
    return None


def _reopen_ensemble(e: store.Ensemble, terminal: str, title: str, scope: dict, user_said: bool) -> int | None:
    meta = e.meta()
    with using_language(meta.get("lang", "zh")):
        result = ops.reuse_conductor(e, Hc(), terminal, scope=scope, left_out_user_said=user_said)
        if result is None:
            return None
        action, old = result
        pid = _resume_conductor(e, terminal, old)
        print(msg(f"new_{action}", e.id, terminal))
        if title != meta["title"]:
            print(msg("new_reopen_title_kept", meta["title"]))
        states = msg("separator").join(f"{t['id']} {t['state']}" for t in e.tasks()["tasks"])
        print(msg("new_reopen_tasks", states or msg("none"), e.id))
        return _print_status(e, False, spawned_pid=pid)


def _continue_target(args, term: str, cwd: str) -> store.Ensemble | None:
    """`ens new -e <编号>` 指定的合奏；否则是本终端在本目录指挥的合奏。"""
    if args.ensemble:
        return store.find(args.ensemble, term)
    return ops.own_in_directory(cwd, term)


def cmd_new(args) -> int:
    term = _terminal()
    if not term:
        raise EnsembleError(msg("new_terminal"))
    if args.separate and args.ensemble:
        raise EnsembleError(msg("new_separate_with_id"))
    cwd = os.path.realpath(os.getcwd())
    target = store.find(args.ensemble, term) if args.ensemble else None
    if not args.separate and store.state_root().is_dir():
        with store.creation_lock():
            own = _continue_target(args, term, cwd)
            if own is None or not own.meta().get("ended"):
                if (result := _reuse_ensemble(term, cwd, target)) is not None:
                    return result
    _preflight(term, stop=True)  # 先查完再建目录、起投递进程，查不过就什么都不留下
    scope = _scope(args)
    earlier = None
    with store.creation_lock():
        if not args.separate:
            own = _continue_target(args, term, cwd)
            if own is not None and own.meta().get("ended"):
                if (result := _reopen_ensemble(own, term, args.title, scope, args.left_out_user_said)) is not None:
                    return result
            elif (result := _reuse_ensemble(term, cwd, target)) is not None:
                return result
            if target is not None:
                raise EnsembleError(msg("new_target_unusable", target.id))
            if (ended := ops.recent_ended_in_directory(cwd)) is not None:
                if (result := _reopen_ensemble(ended, term, args.title, scope, args.left_out_user_said)) is not None:
                    return result
        elif store.state_root().is_dir():
            earlier = ops.own_in_directory(cwd, term)
        e = ops.create(args.title, term, cwd, args.check, scope=scope, trust_workspace=args.trust_workspace,
                       left_out_user_said=args.left_out_user_said)
        _conductor_label(e)
    pid = None if os.environ.get("ENSEMBLE_NO_DELIVERY") else spawn_delivery(e)
    print(msg("created", args.title, e.id))
    print(ops.scope_text(e.meta()["scope"]))
    print(msg("conductor_terminal", term, e.meta()['cwd']))
    print(msg("state_dir", e.path))
    print(msg("delivery", msg("pid") + str(pid) if pid else msg("not_started")))
    if earlier is not None:
        state = msg("new_earlier_ended") if earlier.meta().get("ended") else msg("new_earlier_open")
        print(msg("new_separate_earlier", term, earlier.id, state, e.id))
    return 0


def spawn_delivery(e: store.Ensemble, *, handover_from: int | None = None) -> int:
    """起投递进程。它脱离当前会话，调用它的命令结束后继续运行。

    handover_from：旧版本的投递进程自己交班时传自己的进程号，新进程等它退出再接手。
    """
    import subprocess

    env = dict(os.environ)
    env.pop("HC_TERMINAL_ID", None)
    env.pop("ENSEMBLE_HANDOVER_FROM", None)
    if handover_from:
        env["ENSEMBLE_HANDOVER_FROM"] = str(handover_from)
    with open(e.path / "delivery.log", "a") as logf:
        p = subprocess.Popen([sys.executable, "-m", "ensemble", "deliver", "-e", e.id], stdin=subprocess.DEVNULL,
                             stdout=logf, stderr=subprocess.STDOUT, start_new_session=True, env=env, cwd=str(e.path))
    return p.pid


def cmd_deliver(args) -> int:
    from . import delivery
    e = _ensemble(args)
    if not args.restart:
        return delivery.run(e)
    old, new, note = delivery.restart(e, spawn_delivery)
    if note:
        print(note)
    print(msg("restarted", old or msg("none"), new))
    return 0


def cmd_task(args) -> int:
    e = _ensemble(args)
    ops.require_member(e, _terminal())
    t = ops.add_task(e, args.title, args.blocked_by or [])
    print(msg("task_added", t['id'], t['title']))
    return 0


def _trust_command(e: store.Ensemble, name: str | None) -> str:
    return f"ens trust {name + ' ' if name else ''}--user -e {e.id}"


def _print_trust_hint(e: store.Ensemble, members: dict, get_info, key: str) -> None:
    try:
        waiting = list(ops.waiting_for_trust(e.id, members, get_info))
    except HcError as err:
        print(f"ens: {err}", file=sys.stderr)
        return
    if waiting:
        targets = msg("separator").join(f"{name} ({cwd})" for name, _, cwd in waiting)
        command = _trust_command(e, waiting[0][0] if len(waiting) == 1 else None)
        print(msg(key, targets, command))


def cmd_add(args) -> int:
    e = _ensemble(args)
    who = ops.require_member(e, _terminal())
    hc = Hc()
    m = ops.add_member(e, who, hc, name=args.name, agent=args.agent, brief=_text(args.brief), model=args.model,
                       effort=args.effort, workspace=args.workspace, task_id=args.task, role=args.role)
    if m.get("role_notice"):
        print(m["role_notice"], file=sys.stderr)
    notice = ops.startup_notice(e, hc, m, float(os.environ.get("ENSEMBLE_TRUST_WAIT", "5")))
    print(msg("joined", args.name, m['agent'], m['terminal'], m['task'], m['last_read_seq']))
    if m.get("branch"):
        print(msg("workspace", m['workspace'], m['branch'], m['base_branch']))
    if m.get("workspace_notice"):
        print(m["workspace_notice"])
    if notice:
        print(notice)
    _print_trust_hint(e, e.members(), hc.get, "trust_prompt")
    return 0


def cmd_trust(args) -> int:
    e = _ensemble(args)
    card = None
    if args.card is not None:
        try:
            card = json.loads(args.card)
        except ValueError:
            raise EnsembleError(msg("trust_card"))
        if not args.name or not isinstance(card, list):
            raise EnsembleError(msg("trust_card"))
    if args.no and args.name is None:
        raise EnsembleError(msg("trust_no_member"))
    if not args.user:
        command = _trust_command(e, args.name)
        if args.no:
            command += " --no"
        raise EnsembleError(msg("trust_user", command))
    hc = Hc()
    if args.name is not None:
        _confirm_trust(e, hc, args.name, decline=args.no, card=card)
        return 0
    waiting = list(ops.waiting_for_trust(e.id, e.members(), hc.get))
    if not waiting:
        print(msg("trust_none"))
    result = 0
    for name, member, cwd in waiting:
        try:
            _confirm_trust(e, hc, name, expected=member, expected_cwd=cwd)
        except (EnsembleError, HcError) as err:
            print(f"ens: {name}: {err}", file=sys.stderr)
            result = 1
    return result


def _confirm_trust(e: store.Ensemble, hc: Hc, name: str, *, decline: bool = False,
                   expected: dict | None = None, expected_cwd: str | None = None, card: list | None = None) -> None:
    print(ops.trust(e, hc, name, decline=decline, expected=expected, expected_cwd=expected_cwd, card=card))
    member = e.members().get(name, {})
    if member.get("model_role"):
        notice = ops.startup_notice(e, hc, dict(member, name=name),
                                    float(os.environ.get("ENSEMBLE_TRUST_WAIT", "5")), allow_automatic=False)
        if notice:
            print(notice)


def cmd_model(args) -> int:
    e = _ensemble(args)
    who = ops.require_member(e, _terminal())
    # 自己换模型时，关闭旧终端产生的挂断信号不能打断后续的恢复和登记。
    import signal

    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN) if who == args.name else None
    try:
        result = ops.switch_model(e, who, Hc(), args.name, args.model, args.effort, args.force, role=args.role)
    finally:
        if previous is not None:
            signal.signal(signal.SIGHUP, previous)
    print(result)
    return 0


def cmd_rotate(args) -> int:
    from . import handoff

    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("rotate_action"))
    hc = Hc()
    text, m = handoff.rotate(e, CONDUCTOR, hc, args.name, model=args.model, effort=args.effort, agent=args.agent,
                             note=not args.no_note, task_id=args.task, role=args.role,
                             brief=_text(args.brief) if args.brief is not None else None)
    print(text)
    if m:
        notice = ops.startup_notice(e, hc, m, float(os.environ.get("ENSEMBLE_TRUST_WAIT", "5")))
        if notice:
            print(notice)
        _print_trust_hint(e, e.members(), hc.get, "trust_prompt")
    return 0


def cmd_roles(args) -> int:
    effective = roles.table()
    rows = [(msg("program"), msg("role_column"), msg("role_model_column"), msg("role_effort_column"))]
    for agent in sorted(agents.PRESETS.keys() | effective.keys()):
        for role in roles.ROLES:
            defaults = effective.get(agent, {}).get(role, {})
            cells = []
            for field in roles.FIELDS:
                if field in defaults:
                    value, source = defaults[field]
                    cells.append(f"{value} ({msg(source)})")
                else:
                    cells.append(msg("role_program_default"))
            rows.append((agent, role, *cells))
    _table(rows)
    return 0


def cmd_quip(args) -> int:
    from . import quips
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("quip_action"))
    if args.done is not None:
        from . import share
        if args.key is not None or args.text is not None:
            raise EnsembleError(msg("quip_done_help"))
        return share.complete_request(e, args.done)
    return quips.save(e, args.key, args.text)


def cmd_share(args) -> int:
    from . import share
    if args.score_available:
        print(share.score_availability())
        return 0
    scored = args.score or (args.score_prompt or "").strip()
    if not scored and (args.take or args.score_refresh or args.score_prompt is not None):
        raise EnsembleError(msg("score_required"))
    return share.run(_ensemble(args), args.output, args.instrument, args.no_title, args.no_danmaku,
                     terminal=_terminal(), ask=args.ask, reveal=args.reveal, scoring=args if scored else None)


def cmd_play(args) -> int:
    from . import play
    return play.run(_ensemble(args), instrument=args.instrument, as_midi=args.midi, save=args.save)


def cmd_recap(args) -> int:
    from . import handoff

    print(handoff.recap(_ensemble(args)))
    return 0


def _remind(e: store.Ensemble, who: str | None) -> None:
    if who and who != CONDUCTOR and (hint := ops.unread_hint(e, who, e.members()[who])):
        print(hint)


def cmd_post(args) -> int:
    e = _ensemble(args)
    who = ops.require_member(e, _terminal())
    if e.meta().get("ended"):
        raise EnsembleError(msg("ensemble_ended", e.id))
    p = ops.post(e, who, _text(args.text), args.task, force=args.force, urgent=args.urgent)
    told = msg("mentioned", msg("separator").join(p['mentions'])) if p["mentions"] else msg("no_mentions")
    print(msg("posted", p['seq'], told) + (msg("reported", p['task']) if ops.leading_tag_is_done(p, who) else ""))
    if CONDUCTOR in p["mentions"]:
        terminal = e.members()[CONDUCTOR]["terminal"]
        try:
            info = Hc().get(terminal) if terminal else None
        except HcError:
            pass
        else:
            if not info or info.get("state") != "live":
                print(msg("post_conductor_gone"))
    if who == CONDUCTOR and args.task:
        task = ops._find_task(e.tasks(), args.task)
        if task["state"] == "accepted" and task.get("owner") in p["mentions"]:
            print(agent_msg("post_to_accepted", args.task))
    if args.urgent:
        members = e.members()
        for name in p["mentions"]:
            agent = members[name]["agent"]
            if agent not in ops.URGENT_AGENTS:
                print(msg("urgent_wait", name, agent))
    _remind(e, who)
    return 0


def cmd_ask(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("ask_action"))
    p = ops.ask(e, _text(args.text) if args.text == "-" else args.text, args.option, args.task)
    print(msg("asked", p['q'], p['seq']))
    print(agent_msg("ask_once", p['q']))
    return 0


def cmd_answer(args) -> int:
    e = _ensemble(args)
    via = ops.who_is(e, _terminal()) if args.user else ops.require_member(e, _terminal())
    p = ops.answer(e, args.q, args.text, via, previous=args.previous)
    print(msg("answered", p['q'], p['seq']))
    return 0


def cmd_questions(args) -> int:
    import time

    items = ops.questions(_ensemble(args).posts(), include_answered=args.all)
    if not items:
        print(msg("no_questions") if args.all else msg("no_pending"))
    for q, p in items.items():
        elapsed = max(0, int(time.time() - time.mktime(time.strptime(p["time"], "%Y-%m-%d %H:%M:%S"))))
        for unit, seconds in (("days", 86400), ("hours", 3600), ("minutes", 60), ("seconds", 1)):
            if elapsed >= seconds or seconds == 1:
                print(msg("question_row", q, p['agent'], elapsed // seconds, msg(unit), p['text']))
                break
        for i, option in enumerate(p.get("options", []), 1):
            print(f"  {i}. {option}")
        if "answer" in p:
            print(msg("user_answer", p['answer']))
    return 0


def _print_posts(shown) -> None:
    for p in shown:
        extra = "".join(f" [{p[k]}]" for k in ("task", "kind", "q") if p.get(k))
        print(f"#{p['seq']} {p['agent']} {p['time'][11:16]}{extra}")
        print(p["text"])
        print()


def _read_task(e, task_id: str, since: int, budget: int) -> int:
    """某个任务在看板上的全部经过。不动已读位置，所以换人后的新成员可以随时回头查。"""
    ops._find_task(e.tasks(), task_id)
    posts = [p for p in e.posts(since) if p.get("task") == task_id]
    if not posts:
        print(msg("no_task_posts", task_id))
        return 0
    shown, used = [], 0
    for p in posts:
        if shown and used + len(p["text"]) > budget:
            break
        shown.append(p)
        used += len(p["text"])
    _print_posts(shown)
    if len(shown) < len(posts):
        print(msg("read_more_task", len(posts) - len(shown), task_id, shown[-1]["seq"]))
    return 0


def cmd_read(args) -> int:
    e = _ensemble(args)
    who = ops.who_is(e, _terminal())
    budget = int(os.environ.get("ENSEMBLE_READ_BUDGET", "12000"))
    if args.task:
        result = _read_task(e, args.task, args.since or 0, budget)
        _remind(e, who)
        return result
    shown, left = ops.read(e, who, args.since, budget)
    if not shown:
        print(msg("no_unread"))
    _print_posts(shown)
    if who == CONDUCTOR:  # 读到成员交付的 [done]：提示接下来要做的验收命令
        tasks = {t["id"]: t["state"] for t in e.tasks()["tasks"]}
        for task in dict.fromkeys(p["task"] for p in shown if CONDUCTOR in p["mentions"]
                                  and ops.leading_tag_is_done(p, p["agent"])):
            if tasks.get(task) == "reported":
                print(msg("read_accept_hint", task))
    if left:
        print(msg("read_more", left))
    _remind(e, who)
    return 0


def cmd_show(args) -> int:
    e = _ensemble(args)
    tasks = e.tasks()
    shown = []
    for raw in args.targets:
        ref = raw.removeprefix("#")
        if re.fullmatch(r"[0-9]{1,9}", ref):
            number = int(ref)
            found = next((p for p in e.posts(number - 1) if p["seq"] == number), None)
            if found is None:
                last = e.posts(0)
                raise EnsembleError(msg("no_post", number, last[-1]["seq"] if last else 0))
            shown.append(("post", found))
        elif re.fullmatch(r"E-[0-9]{1,9}", ref):
            shown.append(("task", ops._find_task(tasks, ref)))
        else:
            raise EnsembleError(msg("show_bad_ref", raw))
    for kind, item in shown:
        if kind == "post":
            _print_posts([item])
            continue
        print(msg("show_task_head", item["id"], item["state"], item["owner"] or "-", item["title"]))
        brief = item.get("brief_seq") or 0
        if brief:
            _print_posts([p for p in e.posts(brief - 1) if p["seq"] == brief])
        later = [p for p in e.posts(brief) if p.get("task") == item["id"]]
        print(msg("show_task_later" if later else "show_task_no_later"))
        for p in later:
            print(f"  #{p['seq']} {p['agent']} {p['text'].partition(chr(10))[0][:100]}")
        print()
    _remind(e, ops.who_is(e, _terminal()))
    return 0


def cmd_status(args) -> int:
    return _print_status(_ensemble(args), args.all)


def cmd_watch(args) -> int:
    import time

    from . import watch

    e = _ensemble(args)
    if args.note is not None and args.action != "reviewed":
        raise EnsembleError(msg("watch_note_only"))
    watch.configure(e, args.action, _terminal(), note=args.note)
    if args.action == "brief":
        print(watch.brief(e, Hc(), time.time()))
    else:
        print(watch.status(e))
        if args.action in ("status", "reviewed"):
            print(watch.review_status(e, time.time()))
    return 0


def cmd_survey(args) -> int:
    import json
    import time

    from . import survey

    if args.pending:
        if args.ensemble or args.since:
            raise EnsembleError(msg("survey_pending_help"))
        print(json.dumps(survey.pending(hc=Hc(), now=time.time()), ensure_ascii=False))
        return 0
    selected = _ensemble(args) if args.ensemble else None
    report = survey.collect(selected, args.since, hc=Hc(), now=time.time())
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        survey.print_report(report)
    return 0


def _print_status(e: store.Ensemble, show_all: bool, *, spawned_pid: int | None = None) -> int:
    import time
    from . import build, context, delivery, stopped, survey, watch

    meta, members = e.meta(), e.members()
    hc = Hc()
    last_post, pending, warning, questions = waits.summary(e, members, show_all)
    print(msg("status_header", meta['title'], e.id, msg("ended_suffix") if meta.get('ended') else '', e.last_seq()))
    print(msg("questions_pending", questions))
    print(msg("trust_enabled" if meta.get("trust_workspace") else "trust_disabled"))
    if not meta.get("ended") and ops.shared_editors(members, meta["cwd"]) > 1:
        print(msg("workspace_parallel_editors"))
    pid = spawned_pid or ops.delivery_pid(e)
    if not meta.get("ended"):
        print(msg("delivery", msg("running") + str(pid) if pid else msg("delivery_missing")))
        if pid and not spawned_pid and (stale := build.stale_line(e, pid)):
            print(stale)
    rows = [(msg("name"), msg("program"), msg("terminal"), msg("state"), msg("task"), msg("read_to"), msg("last_post"),
             msg("pending_replies"), msg("context"))]
    infos, states = {}, {}
    for name, m in members.items():
        if m["dismissed"] and not show_all:
            continue
        if m["dismissed"]:
            states[name] = msg("dismissed")
        else:
            try:
                info = infos[name] = hc.get(m["terminal"]) if m["terminal"] else None
                states[name] = msg("terminal_gone") if info is None or info.get("state") != "live" else \
                    ((info.get("status") or {}).get("state") or msg("no_status"))
            except HcError:
                states[name] = msg("unavailable")
    now = time.time()
    open_tasks = {t["id"] for t in e.tasks()["tasks"] if t["state"] in ("claimed", "returned")}
    for name in list(states):
        task = stopped.stopped_for(members[name], infos.get(name), now, stopped.settings()[0])
        if task in open_tasks:
            states[name] = msg("stopped_status", task)
    conductor_info = infos.get(CONDUCTOR) or {}
    if (not meta.get("ended") and conductor_info.get("state") == "live"
            and not (conductor_info.get("labels") or {}).get(CONDUCTOR_LABEL)):
        print(msg("status_conductor_label_missing", members[CONDUCTOR]["terminal"], CONDUCTOR_LABEL))
    used = context.snapshot(e, members, infos)["members"]
    for name, state in states.items():
        m = members[name]
        program = m["agent"] or "-"
        if m.get("model") or m.get("effort"):
            program += f" {m.get('model') or '-'}/{m.get('effort') or '-'}"
        rows.append((name, program, m["terminal"] or "-", state, m["task"] or "-",
                     f"#{m['last_read_seq']}", f"#{last_post[name]}" if name in last_post else "-",
                     pending.get(name, "-"), context.cell(used.get(name))))
    _table(rows)
    if not meta.get("ended") and (CONDUCTOR not in members or states.get(CONDUCTOR) == msg("terminal_gone")):
        count = sum(n != CONDUCTOR and not m["dismissed"] for n, m in members.items())
        print(msg("status_conductor_gone", count))
        print(msg("conductor_recover", meta["cwd"], e.id))
    print(ops.scope_text(meta.get("scope")))
    print(watch.status(e))
    if warning:
        print(warning)
    for name, m in members.items():
        if not m["dismissed"] and (error := ops.role_model_error(hc, dict(m, name=name), infos.get(name) or {})):
            print(error)
    if not meta.get("ended"):
        for name, m in members.items():
            if dialog := ops.startup_dialog(e.id, name, m, infos.get(name) or {}):
                print(survey.dialog_line(name, dialog["kind"], dialog["terminal"], survey._age(time.time(), dialog["at"])))
            if attempt := delivery.pending_send(m):
                print(msg("send_unconfirmed", name, attempt["terminal"], attempt["seq"]))
        by_terminal = {members[name]["terminal"]: info for name, info in infos.items()}
        _print_trust_hint(e, members, by_terminal.get, "status_trust")
    return 0


def cmd_tasks(args) -> int:
    e = _ensemble(args)
    tasks = e.tasks()["tasks"]
    if not tasks:
        print(msg("no_tasks"))
        _remind(e, ops.who_is(e, _terminal()))
        return 0
    rows = [(msg("id"), msg("state"), msg("owner"), msg("brief"), msg("result"), msg("dependencies"), msg("title"))]
    for t in tasks:
        rows.append((t["id"], t["state"], t["owner"] or "-", f"#{t['brief_seq']}" if t["brief_seq"] else "-",
                     f"#{t['result_seq']}" if t["result_seq"] else "-", ",".join(t["blocked_by"]) or "-", t["title"]))
    _table(rows)
    _remind(e, ops.who_is(e, _terminal()))
    return 0


def cmd_wait(args) -> int:
    from . import wait
    e = _ensemble(args)
    who = ops.who_is(e, _terminal())
    if who is None and not args.done:
        raise EnsembleError(msg("wait_member"))
    invocation = usage.current.get()
    try:
        result = wait.run(e, who, timeout=args.timeout, follow=args.follow, done=args.done)
    except (SystemExit, KeyboardInterrupt) as err:
        if args.follow and invocation is not None and (
            isinstance(err, KeyboardInterrupt) or err.code in wait.SIGNAL_EXITS
        ):
            invocation.outcome = "wait_signal"
        raise
    _remind(e, who)
    if result == wait.EXIT_TIMEOUT and invocation is not None:
        invocation.outcome = "wait_timeout"
    return result


def cmd_board(args) -> int:
    from . import board
    return board.run(_ensemble(args), Hc(), args.once)


def cmd_accept(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("accept_action"))
    t = ops.accept(e, args.task)
    print(msg("accepted", t['id']))
    if (seconds := ops.fast_accept_seconds(e, args.task)) is not None:
        print(agent_msg("fast_accept", seconds))
        if (invocation := usage.current.get()) is not None:
            invocation.fast_accept = True
    return 0


def cmd_return(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("return_action"))
    earlier = ops.recently_told(e, args.task)
    p = ops.return_task(e, args.task, _text(args.reason))
    told = msg("return_notified", p['seq'], p['mentions'][0]) if p["mentions"] else msg("return_absent", p['seq'])
    print(msg("returned", args.task, told))
    if earlier and p["mentions"]:
        print(agent_msg("return_after_post", earlier))
    return 0


def cmd_drop(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("drop_action"))
    p = ops.drop_task(e, args.task, "" if args.reason is None else _text(args.reason))
    told = msg("drop_notified", p['seq'], p['mentions'][0]) if p["mentions"] else msg("drop_recorded", p['seq'])
    print(msg("dropped", args.task, told))
    return 0


def cmd_stats(args) -> int:
    from . import stats

    print(stats.report(stats.BIN if args.bin is None else args.bin))
    return 0


def cmd_limits(args) -> int:
    from . import limits

    print(limits.report())
    return 0


def cmd_land(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("land_action"))
    print(ops.land(e, args.name, args.check))
    return 0


def cmd_dismiss(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("dismiss_action"))
    r = ops.dismiss(e, Hc(), args.name, args.force)
    print(msg("dismissed_terminal", r['name'], r['terminal']) +
          (msg("reopened", msg("separator").join(r['reopened'])) if r["reopened"] else ""))
    return 0


def cmd_end(args) -> int:
    if args.user and not args.ensemble:
        raise EnsembleError(msg("end_user_target"))
    e = _ensemble(args)
    with store.creation_lock():  # 重开要等收场清完标签和投递进程
        members = e.members()
        if args.user:
            if ops.who_is(e, _terminal()) is not None:
                raise EnsembleError(msg("end_user_member"))
        else:
            ops.require_conductor(e, _terminal(), msg("end_action"))
        present = [n for n, m in members.items() if n != CONDUCTOR and not m["dismissed"]]
        if present and not args.dismiss_all:
            raise EnsembleError(msg("end_members", msg("separator").join(present)))
        hc = Hc()
        for name in present:  # 任何一位离场失败就停下，不结束合奏
            ops.dismiss(e, hc, name)
        ops.end(e, user=args.user)
        _conductor_label(e, clear=True)
        pid = ops.delivery_pid(e)
        if pid:
            import signal

            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    print(msg("ended", e.id, e.path))
    return 0


def _table(rows: list[tuple]) -> None:
    for line in store.table_lines(rows):
        print(line)


# 参数 ---------------------------------------------------------------------


class _Version(argparse._VersionAction):
    """--version：用到时才查版本号。importlib.metadata 要导入一串模块，原来每条命令建参数表时都查一次，多花约 8 毫秒。"""

    def __call__(self, parser, namespace, values, option_string=None):
        from importlib.metadata import version

        self.version = f"ens {version('herdr-ensemble')}"
        super().__call__(parser, namespace, values, option_string)


class _UsageParser(argparse.ArgumentParser):
    def parse_known_args(self, args=None, namespace=None):
        if self.prog == "ens":
            self._attempted_args = list(sys.argv[1:] if args is None else args)
        if (invocation := usage.current.get()) is not None and self.prog.startswith("ens "):
            invocation.command = self.prog.removeprefix("ens ")
        return super().parse_known_args(args, namespace)

    def _parse_optional(self, arg_string):
        parsed = super()._parse_optional(arg_string)
        if parsed and (invocation := usage.current.get()) is not None:
            # Python 3.11 returns one tuple. Newer argparse returns a list.
            candidates = parsed if isinstance(parsed, list) else [parsed]
            if len(candidates) == 1 and candidates[0][0] is not None:
                invocation.options.add(candidates[0][1])
        return parsed

    def _get_values(self, action, arg_strings):
        value = super()._get_values(action, arg_strings)
        if action.dest == "ensemble" and (invocation := usage.current.get()) is not None:
            invocation.ensemble_hint = value
        return value

    def error(self, message):
        hint = ""
        if (invocation := usage.current.get()) is not None:
            # argparse can quote the rejected argument, including free text.
            invocation.parse_error = msg("usage_argument_error")
        if self.prog == "ens":
            hint = self._hint(invocation, message)
        super().error(message + hint)

    def _hint(self, invocation, message) -> str:
        """Record what was tried (plain words and option names only) and name the right command."""
        sub = next((a for a in self._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is None:
            return ""
        match = re.search(r"invalid choice: '([^']*)'", message)
        if match:
            word = usage.attempted_word(match[1])
            if invocation is not None:
                invocation.attempted = word
            return "\n" + suggest.command_hint(word or "", sub.choices)
        if message.startswith("unrecognized arguments"):
            unknown = usage.unknown_option_names(getattr(self, "_attempted_args", ()), message)
            if invocation is not None:
                invocation.unknown_options = unknown
            command = invocation.command if invocation is not None else None
            parser = sub.choices.get(command)
            options = [o for a in parser._actions for o in a.option_strings] if parser is not None else []
            text = suggest.option_hint(command, unknown, options)
            return "\n" + text if text else ""
        return ""


def build_parser() -> argparse.ArgumentParser:
    p = _UsageParser(prog="ens", description=msg("description"))
    p.add_argument("--version", action=_Version)
    sub = p.add_subparsers(dest="command", required=True, metavar=msg("command"))

    def command(name, func, help_):
        s = sub.add_parser(name, help=help_, description=help_)
        s.add_argument("-e", "--ensemble", metavar=msg("id"), help=msg("ensemble_help"))
        s.set_defaults(func=func)
        return s

    s = sub.add_parser("guide", help=msg("guide_help"))
    s.add_argument("role", nargs="?", choices=["conductor", "member"], default="conductor")
    s.add_argument("--changes", action="store_true", help=msg("guide_changes_help"))
    s.set_defaults(func=cmd_guide)

    s = sub.add_parser("setup", help=msg("setup_help"), description=msg("setup_help"))
    s.add_argument("--remove", action="store_true", help=msg("setup_remove_help"))
    s.add_argument("--force", action="store_true", help=msg("setup_force_help"))
    s.add_argument("--dry-run", action="store_true", help=msg("install_dry_run_help"))
    s.add_argument("--claude-guard", action="store_true", help=msg("guard_setup", "Claude Code"))
    s.add_argument("--codex-guard", action="store_true", help=msg("guard_setup", "Codex"))
    s.set_defaults(func=cmd_setup)

    sub.add_parser("guard", help=msg("guard_help")).set_defaults(func=cmd_guard)
    command("allow-edit", cmd_allow_edit, msg("allow_help")).add_argument("file")

    s = sub.add_parser("mod", help=msg("mod_help"))
    s.set_defaults(func=cmd_mod, force=False, dry_run=False)
    actions = s.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help=msg("mod_status_help"))
    install = actions.add_parser("install", help=msg("mod_install_help"))
    install.add_argument("--force", action="store_true", help=msg("mod_force_help"))
    install.add_argument("--dry-run", action="store_true", help=msg("install_dry_run_help"))

    s = command("new", cmd_new, msg("new_help"))
    s.add_argument("title")
    s.add_argument("--separate", action="store_true", help=msg("new_separate_help"))
    trust = s.add_mutually_exclusive_group()
    trust.add_argument("--trust-workspace", action="store_true", help=msg("trust_workspace_help"))
    trust.add_argument("--ask-trust", dest="trust_workspace", action="store_false", help=msg("ask_trust_help"))
    s.set_defaults(trust_workspace=True)
    s.add_argument("--lang", choices=("zh", "en"), help=msg("lang_help"))
    s.add_argument("--check", help=msg("check_help"))

    scope = command("scope", cmd_scope, msg("scope_help"))
    scope.add_argument("--confirm", action="store_true", help=msg("scope_confirm_help"))
    for parser in (s, scope):
        parser.add_argument("--request", help=msg("request_help"))
        parser.add_argument("--done-when", help=msg("done_when_help"))
        parser.add_argument("--left-out", help=msg("left_out_help"))
        parser.add_argument("--left-out-user-said", action="store_true", help=msg("left_out_user_said_help"))

    s = command("task", cmd_task, msg("task_help"))
    s.add_argument("title")
    s.add_argument("--blocked-by", action="append", metavar="E-n")

    s = command("add", cmd_add, msg("add_help"))
    s.add_argument("name")
    s.add_argument("--agent", required=True, metavar=msg("agent"), help=msg("agent_help"))
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("model_help"))
    s.add_argument("--effort", help=msg("effort_help"))
    s.add_argument("--workspace", help=msg("workspace_help"))
    s.add_argument("--task", metavar="E-n", help=msg("existing_task"))
    s.add_argument("brief", nargs="?", help=msg("brief_help"))

    s = command("trust", cmd_trust, msg("trust_help"))
    s.add_argument("name", nargs="?", help=msg("trust_name_help"))
    s.add_argument("--user", action="store_true", help=msg("trust_user_help"))
    s.add_argument("--no", action="store_true", help=msg("trust_no_help"))
    s.add_argument("--card", default=None, help=argparse.SUPPRESS)

    s = command("model", cmd_model, msg("switch_help"))
    s.add_argument("name")
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("new_model"))
    s.add_argument("--effort", help=msg("new_effort"))
    s.add_argument("--force", action="store_true", help=msg("force_switch"))

    s = command("rotate", cmd_rotate, msg("rotate_help"))
    s.add_argument("name")
    s.add_argument("--task", metavar="E-n", help=msg("rotate_task"))
    s.add_argument("brief", nargs="?", help=msg("rotate_brief"))
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("rotate_model"))
    s.add_argument("--effort", help=msg("rotate_effort"))
    s.add_argument("--agent", metavar=msg("agent"), help=msg("rotate_agent"))
    s.add_argument("--no-note", action="store_true", help=msg("rotate_no_note"))

    s = sub.add_parser("roles", help=msg("roles_help"), description=msg("roles_help"))
    s.set_defaults(func=cmd_roles)

    command("recap", cmd_recap, msg("recap_help"))

    s = command("quip", cmd_quip, msg("quip_help"))
    s.add_argument("--done", metavar="REQUEST", help=msg("quip_done_help"))
    s.add_argument("key", nargs="?", help=msg("quip_usage"))
    s.add_argument("text", nargs="?")

    s = command("share", cmd_share, msg("share_help"))
    s.add_argument("--score-available", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("-o", "--output", help=msg("share_output"))
    s.add_argument("--instrument", choices=PLAY_INSTRUMENTS, help=msg("play_instrument"))
    style = s.add_mutually_exclusive_group()
    style.add_argument("--score", nargs="?", const="chamber", choices=("chamber", "lofi"), help=msg("score_help"))
    style.add_argument("--score-prompt", help=msg("score_custom"))
    s.add_argument("--take", type=int, choices=(1, 2), help=msg("score_take"))
    s.add_argument("--score-refresh", action="store_true", help=msg("score_refresh"))
    s.add_argument("--yes", action="store_true", help=msg("score_yes"))
    s.add_argument("--ask", action="store_true", help=msg("share_ask"))
    s.add_argument("--reveal", action="store_true", help=msg("share_reveal"))
    s.add_argument("--no-danmaku", action="store_true", help=msg("share_no_danmaku"))
    s.add_argument("--no-title", action="store_true", help=msg("share_no_title"))

    s = command("play", cmd_play, msg("play_help"))
    # 音色名在这里写一遍，建参数表时不必导入 play.py；测试保证它和 play.INSTRUMENTS 一致
    s.add_argument("--instrument", choices=PLAY_INSTRUMENTS, help=msg("play_instrument"))
    s.add_argument("--midi", action="store_true", help=msg("play_midi"))
    s.add_argument("--save", action="store_true", help=msg("play_save"))

    s = command("post", cmd_post, msg("post_help"))
    s.add_argument("text", nargs="?", help=msg("text_help"))
    s.add_argument("--force", action="store_true", help=msg("post_force"))
    s.add_argument("--urgent", action="store_true", help=msg("post_urgent"))
    s.add_argument("--task", metavar="E-n", help=msg("post_task"))

    s = command("ask", cmd_ask, msg("ask_help"))
    s.add_argument("text", metavar=msg("question"))
    s.add_argument("--option", action="append", default=[], metavar=msg("option"))
    s.add_argument("--task", metavar="E-n")

    s = command("answer", cmd_answer, msg("answer_help"))
    s.add_argument("q", metavar="Q-n")
    s.add_argument("text", metavar=msg("answer"))
    s.add_argument("--previous", type=int, help=argparse.SUPPRESS)
    s.add_argument("--user", action="store_true", help=msg("user_help"))

    s = command("questions", cmd_questions, msg("questions_help"))
    s.add_argument("--all", action="store_true", help=msg("all_questions"))

    s = command("read", cmd_read, msg("read_help"))
    s.add_argument("--since", type=int, metavar="N", help=msg("since_help"))
    s.add_argument("--task", metavar="E-n", help=msg("read_task_help"))

    s = command("show", cmd_show, msg("show_help"))
    s.add_argument("targets", nargs="+", metavar="N|E-n", help=msg("show_targets_help"))

    s = command("status", cmd_status, msg("status_help"))
    s.add_argument("--all", action="store_true", help=msg("all_members"))
    s.add_argument("--read-only", action="store_true", help=msg("status_read_only"))

    s = command("watch", cmd_watch, msg("watch_help"))
    s.add_argument("action", choices=("on", "off", "status", "reviewed", "brief"))
    s.add_argument("--note", help=msg("watch_note_help"))

    from .survey import duration

    s = command("survey", cmd_survey, msg("survey_help"))
    s.add_argument("--pending", action="store_true", help=msg("survey_pending_help"))
    s.add_argument("--since", type=duration, metavar=msg("survey_duration_arg"), help=msg("survey_since_help"))
    s.add_argument("--json", action="store_true", help=msg("survey_json_help"))

    command("tasks", cmd_tasks, msg("tasks"))

    s = command("wait", cmd_wait, msg("wait_help"))
    s.add_argument("--timeout", type=float, metavar=msg("seconds_arg"), help=msg("timeout_help"))
    s.add_argument("--follow", action="store_true", help=msg("follow_help"))
    s.add_argument("--done", action="store_true", help=msg("done_help"))

    s = command("board", cmd_board, msg("board_help"))
    s.add_argument("--once", action="store_true", help=msg("once_help"))

    s = command("accept", cmd_accept, msg("accept_help"))
    s.add_argument("task")

    s = command("return", cmd_return, msg("return_help"))
    s.add_argument("task")
    s.add_argument("reason", nargs="?", help=msg("reason_help"))

    s = command("drop", cmd_drop, msg("drop_help"))
    s.add_argument("task", metavar="E-n")
    s.add_argument("reason", nargs="?", help=msg("drop_reason_help"))

    s = sub.add_parser("stats", help=msg("stats_help"), description=msg("stats_help"))
    s.add_argument("--bin", type=int, metavar=msg("tokens_arg"), help=msg("stats_bin_help"))
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("limits", help=msg("limits_help"), description=msg("limits_help"))
    s.set_defaults(func=cmd_limits)

    s = command("land", cmd_land, msg("land_help"))
    s.add_argument("name")
    s.add_argument("--check", help=msg("land_check_help"))

    s = command("dismiss", cmd_dismiss, msg("dismiss_help"))
    s.add_argument("name")
    s.add_argument("--force", action="store_true", help=msg("dismiss_force_help"))

    s = command("end", cmd_end, msg("end_help"))
    s.add_argument("--user", action="store_true", help=msg("end_user_help"))
    s.add_argument("--dismiss-all", action="store_true", help=msg("dismiss_all_help"))
    s = command("deliver", cmd_deliver, msg("deliver_help"))
    s.add_argument("--restart", action="store_true", help=msg("deliver_restart_help"))
    return p


# 这些命令不加提示行：状态本身会打印；deliver 就是重启；guard 是钩子，它的输出另有含义。
_NO_BUILD_NOTICE = ("cmd_status", "cmd_deliver", "cmd_guard", "cmd_guide", "cmd_setup", "cmd_mod")


def _build_notice(invocation, args) -> None:
    """指挥跑的命令结束时：投递进程比已装的 ens 旧，就在标准错误打印一行，每场合奏每小时最多一次。"""
    if invocation.role != "conductor" or invocation.ensemble is None or args.func.__name__ in _NO_BUILD_NOTICE:
        return
    from . import build

    try:
        line = build.maybe_notice(invocation.ensemble)
    except (OSError, ValueError, EnsembleError):
        return
    if line:
        print(f"ens: {line}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    from . import conductor_activity

    invocation = usage.Invocation(_terminal())
    token = usage.current.set(invocation)
    code, error = 1, None
    dry_run = False
    try:
        try:
            args = build_parser().parse_args(argv)
        except SystemExit:
            conductor_activity.record(_terminal())
            raise
        dry_run = (getattr(args, "dry_run", False) or (args.func is cmd_survey and args.pending)
                   or (args.func is cmd_status and args.read_only))
        activity = [] if dry_run else conductor_activity.record(_terminal())
        with using_language(getattr(args, "lang", None) or environment_language()):
            try:
                if args.func is cmd_wait:
                    with conductor_activity.hold_wait(activity, follow=args.follow):
                        code = args.func(args)
                else:
                    code = args.func(args)
                _build_notice(invocation, args)
            except PermissionError as err:
                # 常见原因：agent 的沙箱不让写 ens 的状态目录。
                raise EnsembleError(msg("state_not_writable", err.filename or err, store.state_root())) from err
        return code
    except (EnsembleError, HcError) as err:
        error = err
        print(f"ens: {err}", file=sys.stderr)
        return 1
    except SystemExit as err:
        code = err.code if isinstance(err.code, int) else (1 if err.code is not None else 0)
        raise
    except KeyboardInterrupt as err:
        code, error = 130, err
        raise
    except BaseException as err:
        error = err
        raise
    finally:
        usage.current.reset(token)
        if not dry_run:
            invocation.finish(code, error)


if __name__ == "__main__":
    sys.exit(main())
