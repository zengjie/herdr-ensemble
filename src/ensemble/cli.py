"""命令行入口：ensemble，短别名 ens。"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

from . import agents, ops, roles, settings, store, suggest, usage, waits  # context、limits、setup、stats 只有少数命令用，在那几条命令里才导入（连带的 sqlite3、uuid、dataclasses 不便宜）
from .messages import agent_msg, environment_language, language, msg, using_language
from .hc import CONDUCTOR_LABEL, Hc, HcError
from .reference import reference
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


def _text(value: str | None, what: str = "text") -> str:
    """命令行上的文字；省略或写成 - 时从标准输入读（终端立刻拒绝，管道和文件有时限，见 ops.read_stdin）。"""
    return ops.read_piped(what) if value in (None, "-") else value


def _brief(value: str | None) -> str:
    """A brief: from stdin as given; on the command line, refused when the shell seems to have run backticked words."""
    if value in (None, "-"):
        return ops.read_piped("brief")
    return ops.check_shell_traces(value)


def _task_arg(command: str):
    """argparse 的 type：--task 只收任务号 E-n；把任务说明误写在 --task 后面时，在读 stdin 之前就报错。"""
    def check(value: str) -> str:
        if re.fullmatch(r"E-\d+", value):
            return value
        shown = value if len(value) <= 40 else value[:37] + "..."
        key = "task_arg_brief" if len(value) > 24 or re.search(r"\s", value) else "task_arg_bad"
        raise argparse.ArgumentTypeError(msg(key, shown, command))
    return check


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
        if _member_has_tickets():
            print(agent_msg("tickets_member_rule"))
    else:
        from . import build, tickets

        text = build.guide_text() + _tickets_guide(tickets)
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


def _member_has_tickets() -> bool:
    """Whether the ensemble the caller belongs to works in a project with a ticket system."""
    from . import tickets

    try:
        e = store.find(os.environ.get("ENSEMBLE_ID"), _terminal())
        return tickets.system(e) is not None
    except EnsembleError:
        return False


def _tickets_guide(tickets) -> str:
    """The guide's ticket-system section for the current directory, recorded in the caller's ensemble there."""
    cwd = os.path.realpath(os.getcwd())
    try:
        own = ops.own_in_directory(cwd, _terminal()) if store.state_root().is_dir() else None
    except EnsembleError:
        own = None
    if own is not None and not own.meta().get("ended"):
        found = tickets.refresh(own)
        return "\n" + tickets.guidance(found) if found else ""
    result = tickets.detect(cwd)
    return "\n" + tickets.guidance(result[1], result[0]) if result else ""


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
    scope = {"request": request, "done_when": args.done_when, "left_out": args.left_out}
    if getattr(args, "goal", None) is not None:
        goal = _text(args.goal)
        if not goal.strip():
            raise EnsembleError(msg("scope_required"))
        scope["goal"] = goal
    else:
        # ens new 的第一句话就是目标；ens scope 不带 --goal 时由 ops 沿用原来的目标
        scope["goal"] = request if args.command == "new" else None
    return scope


def _said_refs(args) -> list | None:
    """--left-out-user-said 的值：ens said 条目号（逗号隔开）或 request。没给返回 None。"""
    value = args.left_out_user_said
    if value is None:
        return None
    refs: list = []
    for part in str(value).replace(" ", "").split(","):
        if part == "request":
            refs.append("request")
        elif part.isdigit() and int(part) > 0:
            refs.append(int(part))
        else:
            raise EnsembleError(msg("left_out_said_refs", value))
    return refs


def _report_refused(e) -> None:
    scope = e.meta().get("scope") or {}
    if scope.get("left_out_said_refused"):
        print(msg("left_out_said_refused_out", scope["left_out_said_refused"], scope.get("left_out_q", "")))


def cmd_scope(args) -> int:
    e = _ensemble(args)
    said_refs = _said_refs(args)
    has_fields = any(value is not None for value in (args.request, args.done_when, args.left_out))
    if said_refs and not has_fields:
        raise EnsembleError(msg("scope_required"))
    if args.goal is not None and not has_fields:
        raise EnsembleError(msg("scope_required"))
    if args.confirm and (has_fields or args.title is not None):
        raise EnsembleError(msg("scope_confirm_conflict"))
    if args.confirm or has_fields or args.title is not None:
        ops.require_conductor(e, _terminal(), msg("scope_action"))
    if args.title is not None:
        if not args.title.strip():
            raise EnsembleError(msg("scope_required"))
        ops.set_title(e, args.title.strip())
        print(msg("title_set", args.title.strip()))
    if args.confirm or has_fields:
        ops.update_scope(e, None if args.confirm else _scope(args), left_out_user_said=said_refs)
    print(ops.scope_text(e.meta().get("scope")))
    _report_refused(e)
    if args.request is not None:
        print(agent_msg("scope_said_hint"))
    return 0


def cmd_said(args) -> int:
    from . import memory, unverified

    e = _ensemble(args)
    if args.retire is not None:
        if args.user:
            raise EnsembleError(msg("said_user_retire"))
        ops.require_conductor(e, _terminal(), msg("said_action"))
        memory.retire(e, args.retire, _text(args.quote[0]) if args.quote else "", CONDUCTOR)
        print(msg("said_retired", args.retire))
        return 0
    if args.quote:
        if args.user:
            if ops.who_is(e, _terminal()) is not None:  # 指挥不能把自己记的话署成用户
                raise EnsembleError(msg("said_user_member"))
            by = "user"
        else:
            ops.require_conductor(e, _terminal(), msg("said_action"))
            by = CONDUCTOR
        # Several quotes in one call; `-` reads one entry per line, each optionally starting with "<kind>:".
        items = []
        for quote in args.quote:
            if quote == "-":
                for line in _text("-").splitlines():
                    if line.strip():
                        kind, sep, rest = line.partition(":")
                        items.append((rest, kind.strip()) if sep and kind.strip() in memory.KINDS else (line, args.kind))
            else:
                items.append((quote, args.kind))
        later = []
        for quote, kind in items:
            entry, post, notified = memory.add_said(e, quote, kind, by, quiet=args.quiet)
            later = notified or later
            print(msg("said_recorded", entry["n"], msg(f"said_kind_{entry['kind']}")) + " "
                  + msg("said_recorded_post", post["seq"], msg("no_mentions")))
        if args.quiet:
            print(msg("said_quiet"))
        elif later:
            print(msg("said_batched", msg("separator").join(later)))
        return 0
    entries = memory.in_force(e)
    retired = [x for x in memory.said_entries(e) if x.get("retired")]
    if not entries and not retired:
        print(msg("said_none"))
    else:
        print(msg("said_in_force", len(entries)))
        for x in entries:
            print(memory.human_line(x))
        if retired:
            print(msg("said_history", len(retired)))
            for x in retired:
                print(memory.human_line(x))
                print(msg("said_row_retired", x["retired"]["at"][5:16], x["retired"]["by"], x["retired"]["why"]))
    print(memory.deliverable_text(memory.deliverable(e)))
    return 0


def cmd_deliverable(args) -> int:
    from . import memory, unverified

    e = _ensemble(args)
    if args.where is None:
        if args.open is not None or args.state is not None:
            raise EnsembleError(msg("deliverable_required"))
        print(memory.deliverable_text(memory.deliverable(e), unverified.open_items(e)))
        history = memory.deliverable_history(e)
        if args.history and history:
            print(msg("deliverable_history", len(history)))
            for d in reversed(history):
                print("  " + memory.deliverable_text(d))
        return 0
    ops.require_conductor(e, _terminal(), msg("deliverable_action"))
    if args.open is None or args.state is None:
        raise EnsembleError(msg("deliverable_required"))
    memory.set_deliverable(e, _text(args.where), args.open, args.state, CONDUCTOR)
    print(memory.deliverable_text(memory.deliverable(e), unverified.open_items(e)))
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


def _print_carry_over(e: store.Ensemble, *, full: bool) -> None:
    """接任和重开时把这场的接续摘要打印给新的指挥对话；同一终端复用时只给一行指引。"""
    from . import carryover

    if full:
        print(carryover.summary(e))
        print("\n" + agent_msg("conductor_quick_rule"))
        print()
    elif e.meta().get("predecessor"):
        print(msg("carry_predecessor", e.meta()["predecessor"]))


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
            _handoff_note_line(e)
            print(msg("new_arguments_ignored", e.id))
            _print_carry_over(e, full=action == "takeover")
            if others:
                print(msg("new_other_ensembles", others))
            return _print_status(e, False, spawned_pid=pid)
    return None


def _reopen_ensemble(e: store.Ensemble, terminal: str, title: str, scope: dict, user_said: list | None) -> int | None:
    meta = e.meta()
    with using_language(meta.get("lang", "zh")):
        result = ops.reuse_conductor(e, Hc(), terminal, scope=scope, left_out_user_said=user_said)
        if result is None:
            return None
        action, old = result
        pid = _resume_conductor(e, terminal, old)
        print(msg(f"new_{action}", e.id, terminal))
        _handoff_note_line(e)
        if title != meta["title"]:
            print(msg("new_reopen_title_kept", meta["title"]))
        states = msg("separator").join(f"{t['id']} {t['state']}" for t in e.tasks()["tasks"])
        print(msg("new_reopen_tasks", states or msg("none"), e.id))
        _print_carry_over(e, full=True)
        return _print_status(e, False, spawned_pid=pid)


def _continue_target(args, term: str, cwd: str) -> store.Ensemble | None:
    """`ens new -e <编号>` 指定的合奏；否则是本终端在本目录指挥的合奏。"""
    if args.ensemble:
        return store.find(args.ensemble, term)
    return ops.own_in_directory(cwd, term)


_SHELLS = {"zsh", "bash", "sh", "fish", "dash", "ksh", "tcsh", "csh", "nu", "elvish", "xonsh"}


def shell_without_agent(info: dict | None) -> str | None:
    """终端启动的是交互 shell、命令行里没有 agent、也从没上报过 agent 状态时，返回它的命令行。"""
    from .hc import _PRESET_APPS

    if not info or (info.get("status") or {}).get("app"):
        return None
    argv = [str(a) for a in info.get("argv") or []]
    if not argv or os.path.basename(argv[0]).lstrip("-") not in _SHELLS:
        return None
    words = {os.path.basename(w) for a in argv for w in a.split()}
    if words & set(_PRESET_APPS):
        return None
    return " ".join(argv)


def _warn_shell_conductor(term: str) -> None:
    try:
        shell = shell_without_agent(Hc().get(term))
    except HcError:
        return
    if shell:
        print(msg("new_shell_conductor", term, shell), file=sys.stderr)


def _close_for_fresh(term: str, cwd: str, keep: bool) -> list[str]:
    """ens new --fresh：本终端在本目录指挥的未结束合奏，结束并让成员离场，或留着但不再有指挥。返回要打印的说明。"""
    lines = []
    hc = Hc()
    for old in ops.active_in_directory(cwd):
        if not ops.conducted_by(old, term):
            continue
        with using_language(old.meta().get("lang", "zh")):
            present = [n for n, m in old.members().items() if n != CONDUCTOR and not m["dismissed"]]
            names = msg("separator").join(present) or msg("none")
            if keep:
                ops.leave_conductorless(old)
                lines.append(msg("new_fresh_kept", old.id, names))
                continue
            for name in present:  # 任何一位离场失败就停下，不建新合奏
                ops.dismiss(old, hc, name)
            ops.end(old)
            pid = ops.delivery_pid(old)
            if pid:
                import signal

                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            lines.append(msg("new_fresh_ended", old.id, names))
    return lines or [msg("new_fresh_none")]


def _schedule_refresh(e: store.Ensemble, terminal: str, *, keep: bool, shift: bool = True, agent: str | None = None,
                      model: str | None = None, effort: str | None = None) -> str | None:
    """排上一次换指挥对话，打印结果；换不了时返回原因（一句话），什么都不记。--fresh 和 ens refresh 共用。

    shift: 换成功时算这场合奏的下一班。--fresh 时新对话是新合奏的第 1 班，不加，也不重启程序（见 refresh.request）。"""
    from . import refresh, relaunch

    if keep:
        print(msg("refresh_kept"))
        return None
    try:
        unsupported = refresh.request(e, terminal, Hc(), shift=shift, agent=agent, model=model, effort=effort,
                                      can_relaunch=shift)
    except HcError as err:
        unsupported = msg("refresh_unsupported", terminal, err.kind)
    if unsupported:
        print(unsupported)
        return unsupported
    record = e.meta()["conductor_reset"]
    if record["method"] == "relaunch":
        program = record.get("agent") or (relaunch.alive(e, terminal) or {}).get("agent") or record.get("app") or "?"
        print(msg("refresh_scheduled_relaunch", terminal, program, e.id))
    else:
        print(msg("refresh_scheduled", terminal, refresh.reset_command(record["app"]), e.id))
    return None


def cmd_refresh(args) -> int:
    from . import carryover, refresh

    if args.user and not args.ensemble:
        raise EnsembleError(msg("refresh_user_target"))
    if args.note is not None and args.no_note:
        raise EnsembleError(msg("note_conflict"))
    if (args.model or args.effort) and not args.agent:
        raise EnsembleError(msg("refresh_options_need_agent"))
    e = _ensemble(args)
    term = _terminal()
    if args.user:
        if ops.who_is(e, term) is not None:
            raise EnsembleError(msg("refresh_user_member"))
    else:
        ops.require_conductor(e, term, msg("refresh_action"))
        if args.note is None and not args.no_note:
            raise EnsembleError(msg("refresh_note_needed") + "\n" + refresh.NOTE_TEMPLATE)
    conductor = e.members()[CONDUCTOR]["terminal"]
    if e.meta().get("ended") or not conductor:
        raise EnsembleError(msg("refresh_no_conductor", e.id))
    note = ops.read_stdin() if args.note == "-" else args.note
    if note and note.strip():
        carryover.record_note(e, note)
    reason = _schedule_refresh(e, conductor, keep=False, agent=args.agent, model=args.model, effort=args.effort)
    if reason is None:
        return 0
    if args.user:  # 看板上的「换班」：看板上也留一句，不只在面板里一闪
        with e.lock(), using_language(e.meta().get("lang", "zh")):
            ops._append(e, e.members(), msg("scribe"), reason, kind="conductor_reset_failed", notify=[])
    return 1


def cmd_new(args) -> int:
    term = _terminal()
    if not term:
        raise EnsembleError(msg("new_terminal"))
    if args.separate and args.ensemble:
        raise EnsembleError(msg("new_separate_with_id"))
    if args.fresh and (args.separate or args.ensemble):
        raise EnsembleError(msg("new_fresh_conflict"))
    if args.keep_old and not args.fresh:
        raise EnsembleError(msg("new_keep_old_without_fresh"))
    if args.note is not None and not args.fresh:
        raise EnsembleError(msg("new_note_without_fresh"))
    _said_refs(args)  # 值不对就在建任何东西之前报错
    for flag, used in (("--keep-conversation", args.keep_conversation), ("--no-note", args.no_note)):
        if used and not args.fresh:
            raise EnsembleError(msg("new_fresh_only", flag))
    if args.note is not None and args.no_note:
        raise EnsembleError(msg("note_conflict"))
    reset_app = None
    if args.fresh and not args.keep_conversation:
        from . import refresh

        try:
            app = ((Hc().get(term) or {}).get("status") or {}).get("app")
        except HcError:
            app = None
        reset_app = app if refresh.reset_command(app) else None
        if reset_app and args.note is None and not args.no_note:
            raise EnsembleError(msg("refresh_note_needed") + "\n" + refresh.NOTE_TEMPLATE)
    note = ops.read_stdin() if args.note == "-" else args.note
    _warn_shell_conductor(term)
    cwd = os.path.realpath(os.getcwd())
    target = store.find(args.ensemble, term) if args.ensemble else None
    if not (args.separate or args.fresh) and store.state_root().is_dir():
        with store.creation_lock():
            own = _continue_target(args, term, cwd)
            if own is None or not own.meta().get("ended"):
                if (result := _reuse_ensemble(term, cwd, target)) is not None:
                    return result
    _preflight(term, stop=True)  # 先查完再建目录、起投递进程，查不过就什么都不留下
    scope = _scope(args)
    earlier = None
    closed: list[str] = []
    source = None
    with store.creation_lock():
        if args.fresh:
            if store.state_root().is_dir():
                source = ops.own_in_directory(cwd, term)
                if source is not None and note and note.strip():
                    from . import carryover

                    carryover.record_note(source, note)
                closed = _close_for_fresh(term, cwd, args.keep_old)
        elif not args.separate:
            own = _continue_target(args, term, cwd)
            if own is not None and own.meta().get("ended"):
                if (result := _reopen_ensemble(own, term, args.title, scope, _said_refs(args))) is not None:
                    return result
            elif (result := _reuse_ensemble(term, cwd, target)) is not None:
                return result
            if target is not None:
                raise EnsembleError(msg("new_target_unusable", target.id))
            if (ended := ops.recent_ended_in_directory(cwd)) is not None:
                if (result := _reopen_ensemble(ended, term, args.title, scope, _said_refs(args))) is not None:
                    return result
        elif store.state_root().is_dir():
            earlier = ops.own_in_directory(cwd, term)
        # 没给 --trust-workspace / --ask-trust、--check 时，用新合奏的默认设置（ens settings --default）
        trust = args.trust_workspace if args.trust_workspace is not None else settings.option(None, "trust_workspace")
        check = args.check if args.check is not None else settings.option(None, "check")
        e = ops.create(args.title, term, cwd, check, scope=scope, trust_workspace=trust,
                       left_out_user_said=_said_refs(args))
        _conductor_label(e)
        carried = None
        if source is not None:
            from . import carryover

            with using_language(e.meta().get("lang", "zh")):
                carried = carryover.post(e, source)
    pid = None if os.environ.get("ENSEMBLE_NO_DELIVERY") else spawn_delivery(e)
    print(msg("created", args.title, e.id))
    print(ops.scope_text(e.meta()["scope"]))
    _report_refused(e)
    print(msg("conductor_terminal", term, e.meta()['cwd']))
    print(msg("state_dir", e.path))
    print(msg("delivery", msg("pid") + str(pid) if pid else msg("not_started")))
    for line in closed:
        print(line)
    if carried is not None:
        print(msg("new_carried", source.id, carried["seq"]))
    if args.fresh:
        _schedule_refresh(e, term, keep=args.keep_conversation, shift=False)
    if earlier is not None:
        state = msg("new_earlier_ended") if earlier.meta().get("ended") else msg("new_earlier_open")
        print(msg("new_separate_earlier", term, earlier.id, state, e.id))
    return 0


def _start_title(goal: str) -> str:
    """The title of an ensemble started from the board: the goal's first line, cut at 40 characters."""
    first = next((line.strip() for line in goal.splitlines() if line.strip()), goal.strip())
    return first if len(first) <= 40 else first[:39].rstrip() + "…"


def _conduct_language(args, goal: str) -> str:
    """The language of an ensemble started from the board: --lang, else ENSEMBLE_LANG or the language set for
    new ensembles, else the goal's language (Chinese when it contains Chinese characters), else the system's."""
    if args.lang:
        return args.lang
    if os.environ.get("ENSEMBLE_LANG", "").strip() or settings.option(None, "lang"):
        return _default_language()
    return "zh" if re.search(r"[\u3400-\u9fff]", goal) else environment_language()


def cmd_conduct(args) -> int:
    """The start screen's command: run in the terminal the board opened beside itself. It starts the
    ensemble with this terminal as its conductor, then runs the conductor's agent as its child and stays
    (ens.relaunch), so a shift change can restart the agent in this terminal. The agent's first message
    says which ensemble it conducts and what the user wants done."""
    term = _terminal()
    if not term:
        raise EnsembleError(msg("conduct_terminal"))
    goal = _text(args.goal).strip()
    if not goal:
        raise EnsembleError(msg("conduct_goal"))
    if args.cwd:
        os.chdir(args.cwd)
    cwd = os.path.realpath(os.getcwd())
    choice = settings.last_start()
    if args.agent:
        choice = {"agent": args.agent, "model": args.model, "effort": args.effort, "team": choice["team"]}
    else:
        choice.update({k: v for k, v in (("model", args.model), ("effort", args.effort)) if v})
    if args.team:
        choice["team"] = args.team
    agent, model, effort = choice["agent"], choice.get("model"), choice.get("effort")
    agents.command_line(agent, model=model, effort=effort, state_dir=str(store.state_root()))  # 程序和选项不对时先报错，什么都不建
    _preflight(term, stop=True)
    lang = _conduct_language(args, goal)
    language.set(lang)
    # 完成标准先写占位，由指挥和用户商定；不做的部分先写 nothing：写占位会开一个问用户同不同意「不做占位」的问题
    scope = {"request": goal, "goal": goal, "done_when": msg("conduct_pending"), "left_out": "nothing"}
    with store.creation_lock():
        trust = settings.option(None, "trust_workspace")
        check = settings.option(None, "check")
        e = ops.create(args.title or _start_title(goal), term, cwd, check, scope=scope, trust_workspace=trust)
        with e.lock():
            members = e.members()
            members[CONDUCTOR]["conductor_program"] = agent  # 这个终端马上换成这个程序
            members[CONDUCTOR]["model"] = model  # 看板的指挥一行写出模型和思考强度
            members[CONDUCTOR]["effort"] = effort
            e.save_members(members)
        _conductor_label(e)
    if choice["team"] == "conductor":
        settings.use_conductor_program(e, agent, model, effort)
    settings.remember_start(choice)
    pid = None if os.environ.get("ENSEMBLE_NO_DELIVERY") else spawn_delivery(e)
    print(msg("created", e.meta()["title"], e.id))
    print(msg("conductor_terminal", term, cwd))
    print(msg("delivery", msg("pid") + str(pid) if pid else msg("not_started")))
    command = agents.command_line(agent, model=model, effort=effort, state_dir=str(e.path))
    from . import tickets

    first = agent_msg("conduct_first_message", e.id, goal, agent_msg("conductor_quick_rule"))
    if section := tickets.guidance_for(e):
        first += "\n\n" + section
    sys.stdout.flush()
    argv = ["sh", "-c", command, "sh", first]
    if os.environ.get("ENSEMBLE_CONDUCT_DRY_RUN"):  # 测试用：打印要启动的命令（一行 JSON），不真的启动 agent
        print(json.dumps(argv, ensure_ascii=False))
        return 0
    # 不再 exec 成 agent：留在终端里当它的父进程，换班时才能在同一个终端里结束它、起一个新的（ens.relaunch）
    from . import relaunch

    return relaunch.run(e, term, {"agent": agent, "model": model, "effort": effort}, first)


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
    from . import tickets

    linked = tickets.resolve(e, args.ticket or [])
    t = ops.add_task(e, args.title, args.blocked_by or [], [x["id"] for x in linked])
    print(msg("task_added", t['id'], t['title']))
    if linked:
        print(msg("tickets_linked", ", ".join(x["id"] for x in linked)))
    return 0


def _despite(args) -> dict[str, str]:
    from . import tickets

    return tickets.parse_pairs(args.ticket_despite, "--ticket-despite")


def cmd_assign(args) -> int:
    e = _ensemble(args)
    who = ops.require_member(e, _terminal())
    t = ops.assign(e, who, args.name, lambda: _brief(args.brief), args.task, args.ticket, _despite(args))
    print(msg("assigned", t["id"], args.name, t["seq"]))
    for line in t.get("ticket_lines") or []:
        print(line)
    return 0


def cmd_handoff_note(args) -> int:
    from . import pace

    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("handoff_note_action"))
    path = os.path.realpath(args.path)
    if not os.path.isfile(path):
        raise EnsembleError(msg("handoff_note_missing", path))
    pace.record_note(e, path)
    ops.post(e, CONDUCTOR, msg("handoff_note_post", path))
    print(msg("handoff_note_recorded", path))
    return 0


def _handoff_note_line(e: store.Ensemble) -> None:
    import time

    note = e.meta().get("handoff_note")
    if isinstance(note, dict) and note.get("path"):
        written = time.strftime("%Y-%m-%d %H:%M", time.localtime(note.get("time") or 0))
        print(msg("handoff_note_takeover", note["path"], written))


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
    from . import pace

    before = pace.numbers(e)
    hc = Hc()
    choice = settings.member_choice(e, args.role, args.agent, args.model, args.effort)
    m = ops.add_member(e, who, hc, name=args.name, agent=choice["agent"], brief=lambda: _brief(args.brief),
                       model=choice["model"], effort=choice["effort"], workspace=args.workspace, task_id=args.task,
                       role=args.role, exact_name=args.exact_name, differs=choice["differs"],
                       ticket_refs=args.ticket,
                       ticket_despite=_despite(args))
    if m.get("renamed_from"):
        print(msg("name_renamed", m["renamed_from"], m["name"]))
    if m.get("role_notice"):
        print(m["role_notice"], file=sys.stderr)
    notice = ops.startup_notice(e, hc, m, float(os.environ.get("ENSEMBLE_TRUST_WAIT", "5")))
    print(msg("joined", m["name"], m['agent'], m['terminal'], m['task'], m['last_read_seq']))
    if m.get("branch"):
        print(msg("workspace", m['workspace'], m['branch'], m['base_branch']))
    if m.get("workspace_notice"):
        print(m["workspace_notice"])
    if m.get("codex_commit_notice"):
        print(m["codex_commit_notice"])
    for line in m.get("ticket_lines") or []:
        print(line)
    if notice:
        print(notice)
    _print_trust_hint(e, e.members(), hc.get, "trust_prompt")
    if pace.too_fine(before):
        print(agent_msg("add_too_fine", before["recent"], pace.minutes_text(before["median_minutes"]),
                        before["single_task"]))
        print(agent_msg("add_too_fine_advice"))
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
                             brief=(lambda: _brief(args.brief)) if args.brief is not None else None)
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


def _settings_target(args) -> tuple[store.Ensemble | None, str]:
    """Which ensemble and which layer a settings command acts on."""
    if args.default and not args.ensemble:
        try:
            e = _ensemble(args)
        except EnsembleError:
            e = None
        return e, settings.DEFAULT
    return _ensemble(args), settings.DEFAULT if args.default else settings.ENSEMBLE


def _settings_writer(e: store.Ensemble | None, args) -> str:
    """Who changes a setting: the conductor, or a person through --user."""
    if args.user:
        return "user"
    if e is None:
        raise EnsembleError(msg("settings_who"))
    ops.require_conductor(e, _terminal(), msg("settings_action"))
    return CONDUCTOR


def _settings_note(e: store.Ensemble | None, layer: str, writer: str, text: str) -> None:
    """A person changed what the conductor should use: the scribe tells the conductor in one line."""
    if e is None or layer != settings.ENSEMBLE or writer != "user" or e.meta().get("ended"):
        return
    with e.lock():
        ops._append(e, e.members(), msg("scribe"), msg("settings_scribe_note", text), kind="settings",
                    notify=[CONDUCTOR])


def _settings_json(e: store.Ensemble | None, layer: str) -> dict:
    """What the board's settings panel shows: every value, where it comes from, and the environment
    variable that overrides it, for the layer asked."""
    target = None if layer == settings.DEFAULT else e
    team = {role: {field: {"value": value, "from": source} for field, (value, source) in row.items()}
            for role, row in settings.team(target).items()}
    defaults = settings.team(None)
    options = {}
    for name in [*settings.OPTIONS, *settings.META]:
        value, source = settings.option_source(target, name)
        env = settings.OPTIONS.get(name, (None,))[0]
        options[name] = {"value": value, "from": source, "env": env if source == "env" else None,
                         "builtin": settings.OPTIONS[name][1] if name in settings.OPTIONS else None,
                         "default": settings.option_source(None, name)[0]}
    return {"layer": layer, "ensemble": e.id if e is not None else None, "file": str(settings.layer_path(e, layer)),
            "team": team, "default_team": {r: {f: v for f, (v, _s) in row.items()} for r, row in defaults.items()},
            "options": options, "conductor_facing": sorted(settings.CONDUCTOR_FACING),
            "choices": _settings_choices(), "start": settings.last_start()}


def _settings_choices() -> dict:
    """What the settings panel's pickers offer: the built-in programs, and for each the models and
    efforts named in the role table (ens roles, including roles.json)."""
    models: dict[str, list[str]] = {}
    efforts: dict[str, list[str]] = {}
    for agent, entries in roles.table().items():
        for row in entries.values():
            if "model" in row and row["model"][0] not in models.setdefault(agent, []):
                models[agent].append(row["model"][0])
            if "effort" in row and row["effort"][0] not in efforts.setdefault(agent, []):
                efforts[agent].append(row["effort"][0])
    import shlex
    import shutil

    # installed: the built-in programs whose command is on PATH; the board's shift change offers only these
    installed = [a for a in sorted(agents.PRESETS) if shutil.which(shlex.split(agents.PRESETS[a]["command"])[0])]
    # listed: the full model lists the programs report themselves (modellist.py, read from a cache, never by running the program here);
    # stale: installed programs whose list is missing or old, which the board refreshes with ens model-list --refresh;
    # effort_in_model: programs whose model names end in a thinking level, so an effort cannot go with them
    from . import modellist

    listed = {a: [m["id"] for m in c["models"]] for a in modellist.COMMANDS if (c := modellist.cached(a))}
    return {"agents": sorted(agents.PRESETS), "installed": installed, "models": models,
            "listed": listed,
            "listed_at": {a: modellist.cached(a)["read_at"] for a in listed},
            "stale": [a for a in modellist.COMMANDS if modellist.stale(a)],
            "effort_in_model": {a: p for a in agents.PRESETS if (p := modellist.effort_in_name(a))},
            "efforts": {a: sorted(set(v) | {"low", "medium", "high"}, key=["low", "medium", "high", "xhigh", "max"].index)
                        if all(x in ("low", "medium", "high", "xhigh", "max") for x in v) else v
                        for a, v in efforts.items()}}


def cmd_model_list(args) -> int:
    from . import modellist
    names = [args.agent] if args.agent else list(modellist.COMMANDS)
    out: dict = {}
    for agent in names:
        error = None
        if args.refresh and (args.agent or modellist.available(agent)):
            _entry, error = modellist.refresh(agent)
        entry = modellist.cached(agent)
        out[agent] = {"read_at": entry["read_at"] if entry else None, "models": entry["models"] if entry else [], "error": error}
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
        return 0
    for agent, got in out.items():
        if not got["models"]:
            print(msg("model_list_none", agent, got["error"] or msg("settings_unset")))
            continue
        print(msg("model_list_head", agent, len(got["models"]), got["read_at"]))
        if got["error"]:
            print(msg("model_list_failed", agent, got["error"]))
        _table([(m["id"] + (msg("model_list_default") if m["default"] else ""), m["label"]) for m in got["models"]])
    return 0


def cmd_settings(args) -> int:
    e, layer = _settings_target(args)
    option = args.key[len("option."):] if args.key and args.key.startswith("option.") else None
    if args.action == "show":
        if args.key or args.value:
            raise EnsembleError(msg("settings_usage"))
        if args.json:
            print(json.dumps(_settings_json(e, layer), ensure_ascii=False))
            return 0
        rows = [(msg("role_column"), msg("program"), msg("role_model_column"), msg("role_effort_column"),
                 msg("settings_source_column"))]
        current = settings.team(None if layer == settings.DEFAULT else e)
        for role in settings.TEAM_ROLES:
            row = current.get(role, {})
            cells = [row[field][0] if field in row else "-" for field in settings.TEAM_FIELDS]
            sources = {source for _value, source in row.values()}
            rows.append((role, *cells, msg(f"settings_source_{sources.pop()}") if sources else msg("settings_unset")))
        print(msg("settings_layer_" + layer, e.id if e is not None else "", settings.layer_path(e, layer)))
        _table(rows)
        print(msg("settings_rule"))
        rows = [(msg("settings_option_column"), msg("settings_value_column"), msg("settings_source_column"))]
        target = None if layer == settings.DEFAULT else e
        for name in [*settings.OPTIONS, *settings.META]:
            value, source = settings.option_source(target, name)
            where = (msg("settings_source_env", settings.OPTIONS[name][0]) if source == "env"
                     else msg(f"settings_source_{source}"))
            rows.append((f"option.{name}", "-" if value is None else str(value).lower() if isinstance(value, bool) else str(value), where))
        _table(rows)
        return 0
    writer = _settings_writer(e, args)
    if args.action == "set":
        if not args.key or args.value is None:
            raise EnsembleError(msg("settings_usage"))
        if option:
            old, new = settings.set_option(e, layer, option, args.value)
        else:
            old, new = settings.set_value(e, layer, args.key, args.value)
        where = e.path / "ensemble.json" if option in settings.META and layer == settings.ENSEMBLE else settings.layer_path(e, layer)
        print(msg("settings_changed", args.key, "-" if old is None else old, new, where))
        if option and settings.option_source(None if layer == settings.DEFAULT else e, option)[1] == "env":
            print(msg("settings_env_wins", settings.OPTIONS[option][0]))
        if not option or option in settings.CONDUCTOR_FACING:
            _settings_note(e, layer, writer, f"{args.key} = {new}")
    elif args.action == "reset":
        if not args.key or args.value is not None:
            raise EnsembleError(msg("settings_usage"))
        changed = settings.reset_option(e, layer, option) if option else settings.reset(e, layer, args.key)
        print(msg("settings_reset_done" if changed else "settings_reset_same", args.key, settings.layer_path(e, layer)))
        if changed and (not option or option in settings.CONDUCTOR_FACING):
            _settings_note(e, layer, writer, msg("settings_reset_note", args.key))
    else:  # save-default
        if args.key or args.value or e is None:
            raise EnsembleError(msg("settings_usage"))
        settings.save_as_default(e)
        print(msg("settings_saved", e.id, settings.defaults_path()))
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
    from . import play, tune
    if args.write_score:
        e = _ensemble(args)
        with e.lock():
            tune.write(e)
        print(e.path / tune.FILE)
        return 0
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
    text = _text(args.text).strip()
    p = ops.post(e, who, text, args.task, force=args.force, urgent=args.urgent, attach=args.attach,
                 unverified=args.unverified, all_verified=args.all_verified, defects=args.defect)
    told = msg("mentioned", msg("separator").join(p['mentions'])) if p["mentions"] else msg("no_mentions")
    print(msg("posted", p['seq'], told) + (msg("reported", p['task']) if ops.leading_tag_is_done(p, who) else ""))
    _after_post(p, text)
    if ops.leading_tag_is_done(p, who) and p.get("unverified") is None:
        print(agent_msg("done_undeclared", p["task"]))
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


def _after_post(p: dict, text: str) -> None:
    """Print where the attachments went and the length nudge; record the post in the usage journal."""
    from . import notes

    for item in p.get("attachments") or []:
        print(msg("attached_line", item["path"], notes.size_text(item["size"])))
    nudge = notes.nudge(text)
    for line in nudge:
        print(line)
    if (invocation := usage.current.get()) is not None:
        invocation.post = {"seq": p["seq"], "kind": p.get("kind") or notes.kind_of(text), "length": len(text),
                           "attachments": len(p.get("attachments") or []), "nudged": bool(nudge)}


def cmd_ask(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("ask_action"))
    from . import tickets

    text = _text(args.text) if args.text == "-" else args.text
    if args.task:
        ops._find_task(e.tasks(), args.task)
    if not text.strip() or any(not option.strip() for option in args.option):
        raise EnsembleError(msg("empty_question"))
    fields, line = tickets.publish_question(e, args.ticket, args.task, text, args.option)
    p = ops.ask(e, text, args.option, args.task, **fields)
    print(msg("asked", p['q'], p['seq']))
    if line:
        print(line)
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
    if who and who != CONDUCTOR and args.since is None:
        from . import pace

        empties = pace.note_read(e, who, not shown)
        if not shown and (invocation := usage.current.get()) is not None:
            invocation.empty_read = True
        if empties >= pace.empty_read_limit():
            print(agent_msg("read_polling", empties, int(pace.empty_read_window() // 60)))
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
    attached = []
    for kind, item in shown:
        if kind == "post":
            _print_posts([item])
            attached.append(item)
            continue
        print(msg("show_task_head", item["id"], item["state"], item["owner"] or "-", item["title"]))
        if item.get("tickets"):
            from . import tickets

            print(msg("tickets_linked", ", ".join(f"{t['id']} {t['state']}" for t in tickets.linked(e, item))))
        brief = item.get("brief_seq") or 0
        if brief:
            _print_posts([p for p in e.posts(brief - 1) if p["seq"] == brief])
        later = [p for p in e.posts(brief) if p.get("task") == item["id"]]
        attached += [p for p in e.posts(brief - 1 if brief else 0) if p["seq"] == brief] + later
        print(msg("show_task_later" if later else "show_task_no_later"))
        for p in later:
            print(f"  #{p['seq']} {p['agent']} {p['text'].partition(chr(10))[0][:100]}")
            if p.get("opened"):
                print(f"      Opened: {p['opened']}")
            for a in p.get("attachments") or []:
                print(f"      {msg('attached_line', a['path'], _size_text(a['size']))}")
        print()
    who = ops.who_is(e, _terminal())
    if who:  # a post shown in full that mentions the caller counts as read (#1031)
        ops.mark_shown(e, who, [p["seq"] for kind, p in shown if kind == "post" and who in p.get("mentions", [])])
    if args.attach:
        from . import notes

        read = notes.show([p for p in attached if p.get("attachments")])
        if (invocation := usage.current.get()) is not None:
            invocation.attach_read = read
    _remind(e, ops.who_is(e, _terminal()))
    return 0


def _size_text(size: int) -> str:
    from . import notes

    return notes.size_text(size)


def cmd_status(args) -> int:
    e = _ensemble(args)
    if args.carry_over:
        from . import carryover

        with using_language(e.meta().get("lang", "zh")):
            if post := carryover.latest_post(e):
                print(post["text"])
                print()
            print(carryover.summary(e))
            print("\n" + agent_msg("conductor_quick_rule"))
        return 0
    return _print_status(e, args.all)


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
    if meta.get("predecessor"):
        print(msg("carry_predecessor", meta["predecessor"]))
    print(msg("status_space", meta["space"]) if meta.get("space") else msg("status_space_unknown"))
    from . import refresh

    if line := refresh.status_line(e):
        print(line)
    from . import tickets

    if line := tickets.status_line(e):
        print(line)
    print(msg("questions_pending", questions))
    if line := tickets.waiting_line(e):
        print(line)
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
                if (since := stopped.error_since(info)) is not None:
                    states[name] = msg("error_for", max(0, int((time.time() - since) // 60)))
            except HcError:
                states[name] = msg("unavailable")
    now = time.time()
    open_tasks = {t["id"] for t in e.tasks()["tasks"] if t["state"] in ("claimed", "returned")}
    for name in list(states):
        task = stopped.stopped_for(members[name], infos.get(name), now, stopped.settings(e)[0])
        if task in open_tasks:
            # 停在 error 的保留「error N 分钟」，后面接上没交付的任务。
            states[name] = (states[name] + msg("separator") if stopped.error_since(infos.get(name)) is not None
                            else "") + msg("stopped_status", task)
        # 场记告诉过指挥这位成员收不到通知（终端没了、程序退出或送出多次都没开始干活），恢复前一直这样显示。
        flag = members[name].get("unreachable")
        if flag and not members[name]["dismissed"] and flag.get("terminal") == members[name]["terminal"]:
            states[name] = msg("unreachable_status", time.strftime("%H:%M", time.localtime(flag["since"])))
    conductor_info = infos.get(CONDUCTOR) or {}
    if (not meta.get("ended") and conductor_info.get("state") == "live"
            and not (conductor_info.get("labels") or {}).get(CONDUCTOR_LABEL)):
        print(msg("status_conductor_label_missing", members[CONDUCTOR]["terminal"], CONDUCTOR_LABEL))
    snap = context.snapshot(e, members, infos)
    used = {**snap["members"], **({CONDUCTOR: snap["conductor"]} if snap.get("conductor") else {})}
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
    _print_pace(e, meta)
    from . import memory

    for line in memory.status_lines(e):
        print(line)
    print(watch.status(e))
    if warning:
        print(warning)
    for name, m in members.items():
        if not m["dismissed"] and (error := ops.role_model_error(hc, dict(m, name=name), infos.get(name) or {})):
            print(error)
    for name, m in members.items():
        if line := ops.landed_line(name, m):
            print(line)
    if not meta.get("ended"):
        from . import pace

        for name, m in members.items():
            if not m["dismissed"] and name != CONDUCTOR and (n := pace.polling_count(m)):
                print(msg("status_polling", name, n, int(pace.empty_read_window() // 60)))
    if not meta.get("ended"):
        for name, m in members.items():
            if dialog := ops.startup_dialog(e.id, name, m, infos.get(name) or {}):
                print(survey.dialog_line(name, dialog["kind"], dialog["terminal"], survey._age(time.time(), dialog["at"])))
            if attempt := delivery.pending_send(m):
                print(msg("send_unconfirmed", name, attempt["terminal"], attempt["seq"]))
        by_terminal = {members[name]["terminal"]: info for name, info in infos.items()}
        _print_trust_hint(e, members, by_terminal.get, "status_trust")
    return 0


def _print_pace(e: store.Ensemble, meta: dict) -> None:
    import time
    from . import pace

    n = pace.numbers(e)
    print(msg("status_pace", n["accepted"], n["members"], n["recent"], pace.minutes_text(n["median_minutes"]),
              pace.minutes_text(n["p75_minutes"]), n["single_task"], pace.roles_text(n["roles"])))
    started = pace._stamp(meta.get("created"))
    if started is not None:
        span_start, accepted = pace.conductor_span(e, e.posts())
        now = time.time()
        print(msg("status_run", pace.hours_text(now - started), pace.hours_text(now - (span_start or started)),
                  accepted))


def cmd_tasks(args) -> int:
    e = _ensemble(args)
    tasks = e.tasks()["tasks"]
    if not tasks:
        print(msg("no_tasks"))
        _remind(e, ops.who_is(e, _terminal()))
        return 0
    from . import tickets

    linked = any(t.get("tickets") for t in tasks)
    rows = [(msg("id"), msg("state"), msg("owner"), msg("brief"), msg("result"), msg("dependencies"),
             *((msg("tickets_column"),) if linked else ()), msg("title"))]
    for t in tasks:
        rows.append((t["id"], t["state"], t["owner"] or "-", f"#{t['brief_seq']}" if t["brief_seq"] else "-",
                     f"#{t['result_seq']}" if t["result_seq"] else "-", ",".join(t["blocked_by"]) or "-",
                     *((tickets.task_label(t),) if linked else ()), t["title"]))
    _table(rows)
    _remind(e, ops.who_is(e, _terminal()))
    return 0


def cmd_tickets(args) -> int:
    from . import tickets

    e = _ensemble(args)
    found = tickets.refresh(e)
    if found is None:
        print(msg("tickets_none", e.meta().get("cwd", "")))
        return 0
    print(msg("tickets_status", found["label"]))
    rows = tickets.rows(e, args.all)
    if not rows:
        print(msg("tickets_empty"))
        return 0
    _table([(msg("tickets_column"), msg("state"), msg("tickets_tasks"), msg("tickets_notes"), msg("tickets_title")),
            *rows])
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
    opened = ops.check_opened(args.task, args.opened) if args.opened is not None else None
    seconds = ops.fast_accept_seconds(e, args.task)
    if seconds is not None and opened is None:
        raise EnsembleError(agent_msg("fast_accept_refused", seconds))
    from . import unverified

    task = ops._find_task(e.tasks(), args.task)
    ops._require_reported(task)
    choices = (args.item_verified, args.item_send, args.item_left, args.item_task, args.defect_task,
               args.defect_send, args.defect_not)
    try:
        unverified.decide(e, task, *choices, later=args.item_later)  # a check run: refuses before anything is created
    except EnsembleError as refusal:
        if refusal.key != "unverified_head_refuse":
            raise
        try:  # the ticket decisions are asked for in the same refusal, so one run settles both
            _ticket_moves(e, args, "deliver")
        except EnsembleError as tickets_refusal:
            if tickets_refusal.key == "tickets_decide_head":
                raise EnsembleError(f"{refusal}\n\n{tickets_refusal}", kind=msg("unverified_head_refuse", "", "", "")) from None
        raise
    lines, keeps = _ticket_moves(e, args, "deliver")
    unverified_lines, left_open, created = unverified.decide(
        e, task, *choices, make_task=lambda title: ops.add_task(e, title, []), later=args.item_later)
    t = ops.accept(e, args.task, opened, ticket_lines=lines, keeps=keeps, unverified_lines=unverified_lines,
                   left_open=left_open)
    print(msg("accepted", t['id']))
    for line in unverified_lines:
        print(line)
    for new in created:
        print(msg("defect_task_created", new["id"], new["title"]))
    for line in lines:
        print(line)
    if t.get("watch_reviewed"):
        print(t["watch_reviewed"])
    if seconds is not None and (invocation := usage.current.get()) is not None:
        invocation.fast_accept = True
        invocation.opened = True
    from . import memory

    if memory.deliverable_stale(e):
        why = "deliverable_accept_old" if memory.deliverable(e) else "deliverable_accept_missing"
        print(agent_msg("deliverable_accept_hint", agent_msg(why, memory.STALE_ACCEPTS)))
    return 0


def _ticket_moves(e: store.Ensemble, args, event: str) -> tuple[list[str], dict]:
    """Check and write the states of the task's tickets before ens accept, return or drop records it.

    Returns the lines for the board post and the output, and the tickets kept with a reason."""
    from . import tickets

    task = ops._find_task(e.tasks(), args.task)
    if event in ("deliver", "return"):
        ops._require_reported(task)
    elif task["state"] in ("accepted", "dropped"):
        return [], {}  # ops.drop_task says why
    states = tickets.parse_pairs(args.ticket_state, "--ticket-state")
    keeps = tickets.parse_pairs(args.ticket_keep, "--ticket-keep")
    from . import acceptance

    words = acceptance.resolve(e, getattr(args, "user_accepted", None))
    writes, notes, keeps = tickets.plan(e, task, event, states, keeps, words)
    before = tickets.branch_changes(e, task) if event == "deliver" else []
    if event == "return":  # a working state a merge or an edit took back; accept decides every ticket itself
        before += tickets.restore(e, task, skip={t["id"] for t, _ in writes} | set(keeps))
    lines = before + tickets.apply(e, writes, user_words=words, task_id=task["id"]) + notes
    if words and writes:
        lines.append(msg("tickets_user_words_line", words))
    return lines, keeps


def cmd_ticket(args) -> int:
    from . import tickets

    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("ticket_set_action"))
    if (fixed := tickets.two_word_form(args.words or [], None if args.reason is None else _text(args.reason).strip(), e)):
        raise EnsembleError(msg("tickets_two_words", fixed))
    if args.reason is not None:  # --reason TEXT: every positional argument is a TICKET=STATE pair
        items, reason = args.words, _text(args.reason).strip()
    elif args.words:
        *items, last = args.words
        reason = _text(last).strip()
    else:
        items, reason = [], ""
    if not items or not reason:
        raise EnsembleError(msg("tickets_set_reason"))
    from . import acceptance

    pairs = tickets.parse_pairs(items, "ens ticket")
    lines, _ = tickets.set_states(e, pairs, reason, acceptance.resolve(e, args.user_accepted), args.assignee)
    with e.lock():
        p = ops._append(e, e.members(), CONDUCTOR, "[ticket] " + "\n".join(lines), kind="ticket_set", notify=[])
    for line in lines:
        print(line)
    print(msg("posted", p["seq"], ""))
    return 0


def cmd_return(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("return_action"))
    earlier = ops.recently_told(e, args.task)
    lines, keeps = _ticket_moves(e, args, "return")
    p = ops.return_task(e, args.task, _text(args.reason), attach=args.attach, ticket_lines=lines, keeps=keeps)
    told = msg("return_notified", p['seq'], p['mentions'][0]) if p["mentions"] else msg("return_absent", p['seq'])
    print(msg("returned", args.task, told))
    for line in lines:
        print(line)
    if (invocation := usage.current.get()) is not None:
        invocation.post = {"seq": p["seq"], "kind": "return", "length": len(p["text"]),
                           "attachments": len(p.get("attachments") or []), "nudged": False}
    from . import notes

    for item in p.get("attachments") or []:
        print(msg("attached_line", item["path"], notes.size_text(item["size"])))
    if earlier and p["mentions"]:
        print(agent_msg("return_after_post", earlier))
    return 0


def cmd_drop(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("drop_action"))
    lines, keeps = _ticket_moves(e, args, "drop")
    p = ops.drop_task(e, args.task, "" if args.reason is None else _text(args.reason), ticket_lines=lines, keeps=keeps)
    told = msg("drop_notified", p['seq'], p['mentions'][0]) if p["mentions"] else msg("drop_recorded", p['seq'])
    print(msg("dropped", args.task, told))
    for line in lines:
        print(line)
    return 0


def cmd_unverified(args) -> int:
    from . import unverified

    e = _ensemble(args)
    words = list(args.items or [])
    if args.user or args.problem is not None or args.all:
        return _unverified_by_user(e, args, words)
    if not words and not args.task:
        print(unverified.list_text(e))
        return 0
    ops.require_conductor(e, _terminal(), msg("unverified_help"))
    refs = []
    while words and re.fullmatch(r"(?:U-\d+,?)+", words[0], flags=re.I):
        refs += [r for r in words.pop(0).split(",") if r]
    if len(words) != 1:
        raise EnsembleError(msg("unverified_close_usage"))
    closed = unverified.close_items(e, refs, args.task, _text(words[0]))
    print(msg("unverified_closed_many", len(closed), "\n".join(f"- {x['id']} {x['item']}" for x in closed), ""))
    return 0


def _unverified_by_user(e, args, words: list[str]) -> int:
    """The board's buttons on a check left for the user: looked, fine / something is wrong / none need checking."""
    from . import unverified

    if ops.who_is(e, _terminal()) is not None:
        raise EnsembleError(msg("unverified_user_terminal"))
    refs = [r for w in words for r in w.split(",") if r]
    if (not args.user or args.task or (args.all and (refs or args.problem is not None)) or (not args.all and not refs)
            or not all(re.fullmatch(r"U-\d+", r, flags=re.I) for r in refs)):
        raise EnsembleError(msg("unverified_user_usage"))
    how = "user_none" if args.all else "user_problem" if args.problem is not None else "user_ok"
    closed = unverified.close_by_user(e, refs, how, args.problem or "")
    print("\n".join(f"- {x['id']} {x['item']}" for x in closed))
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
    if len(args.name) == 1:
        print(ops.land(e, args.name[0], args.check, args.at, twice=args.check_twice))
        return 0
    if args.at:
        raise EnsembleError(msg("land_queue_at"))
    summary, ok = ops.land_queue(e, args.name, args.check, twice=args.check_twice)
    print(summary)
    return 0 if ok else 1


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
            # argparse can quote the rejected argument, including free text: the log gets the parser's own
            # sentence without values (option names only).
            invocation.parse_error = usage.parse_error_line(message, getattr(self, "_attempted_args", ()))
        if self.prog == "ens":
            hint = self._hint(invocation, message)
        elif (match := re.fullmatch(r"argument (-[\w-]+(?:/-[\w-]+)*): invalid choice: .*", message)) and (
                text := suggest.CHOICE_HINTS.get((self.prog.removeprefix("ens "), match[1].split("/")[0]))):
            hint = "\n" + text
        elif match := re.fullmatch(r"argument (-[\w-]+(?:/-[\w-]+)*): expected .*", message):
            hint = "\n" + self._missing_value(match[1].split("/")[0])
        super().error(message + hint)

    def _missing_value(self, option: str) -> str:
        """Which option lacks its value, what follows it, and what values it takes."""
        args = getattr(self, "_attempted_args", [])
        at = args.index(option) if option in args else None
        following = args[at + 1] if at is not None and at + 1 < len(args) else None
        action = next((a for a in self._actions if option in a.option_strings), None)
        values = " or ".join(map(str, action.choices)) if action is not None and action.choices else None
        return suggest.missing_value_hint(self.prog.removeprefix("ens ") or None, option, following, values)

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
            if command in ("add", "assign", "rotate") and {"--brief", "--text", "--prompt", "--message"} & set(unknown):
                # agy wrote --brief, then retried with the brief after --task, and that retry waited on stdin
                text = msg("brief_not_option", command) + ("\n" + text if text else "")
            if command == "ticket" and {"--note", "--why"} & set(unknown):
                text = msg("ticket_reason_not_option") + ("\n" + text if text else "")
            return "\n" + text if text else ""
        return ""


def _ticket_state_options(s, *, user: bool = False) -> None:
    s.add_argument("--ticket-state", action="append", metavar=msg("ticket_pair_arg"), help=msg("ticket_state_help"))
    s.add_argument("--ticket-keep", action="append", metavar=msg("ticket_keep_arg"), help=msg("ticket_keep_help"))
    if user:
        s.add_argument("--user-accepted", metavar=msg("user_words_arg"), help=msg("user_accepted_help"))


def build_parser() -> argparse.ArgumentParser:
    p = _UsageParser(prog="ens", description=msg("description"))
    p.add_argument("--version", action=_Version)
    reference(p, 'everyday', 310,
              en=('`ens --version`',
                  'Print the version.'),
              zh=('`ens --version`',
                  '打印版本号。'))
    sub = p.add_subparsers(dest="command", required=True, metavar=msg("command"))

    def command(name, func, help_):
        s = sub.add_parser(name, help=help_, description=help_)
        s.add_argument("-e", "--ensemble", metavar=msg("id"), help=msg("ensemble_help"))
        s.set_defaults(func=func)
        return s

    s = sub.add_parser("guide", help=msg("guide_help"))
    reference(s, 'everyday', 250,
              en=('`ens guide [conductor\\|member] [--changes]`',
                  "Print the conductor's instructions (default), or the members' rules. `ens` remembers, per terminal, which conductor guide it last showed there. With `--changes`: print only the sections whose text differs from that copy and the headings of removed sections, or the whole guide when there is no earlier copy."),
              zh=('`ens guide [conductor\\|member] [--changes]`',
                  '打印指挥的行事说明（默认），或成员的规矩。`ens` 按终端记下上一次给它看的指挥说明。加 `--changes`：只打印和那一份不同的段落，以及删掉的段落标题；没有上一份时打印全文。'))
    s.add_argument("role", nargs="?", choices=["conductor", "member"], default="conductor")
    s.add_argument("--changes", action="store_true", help=msg("guide_changes_help"))
    s.set_defaults(func=cmd_guide)

    s = sub.add_parser("setup", help=msg("setup_help"), description=msg("setup_help"))
    reference(s, 'everyday', 260,
              en=('`ens setup [--dry-run] [--force] [--claude-guard] [--codex-guard]`',
                  'Install the board and add the `ensemble` command to the supported agents on this machine. Use `--dry-run` to preview changes to the board, commands and selected edit checks.'),
              zh=('`ens setup [--dry-run] [--force] [--claude-guard] [--codex-guard]`',
                  '安装看板，把 `ensemble` 命令装进本机已有的受支持 agent。加 `--dry-run` 可预览看板、命令和所选编辑检查的改动。'))
    reference(s, 'advanced', 530,
              en=('`ens setup --remove [--dry-run]`',
                  'Remove installed commands that still match their recorded or packaged content, and remove optional Claude Code and Codex edit checks. Keep other settings and the board.'),
              zh=('`ens setup --remove [--dry-run]`',
                  '删除仍与安装记录或安装包一致的命令，以及可选的 Claude Code 和 Codex 编辑检查。保留其他设置和看板。'))
    s.add_argument("--remove", action="store_true", help=msg("setup_remove_help"))
    s.add_argument("--force", action="store_true", help=msg("setup_force_help"))
    s.add_argument("--dry-run", action="store_true", help=msg("install_dry_run_help"))
    s.add_argument("--claude-guard", action="store_true", help=msg("guard_setup", "Claude Code"))
    s.add_argument("--codex-guard", action="store_true", help=msg("guard_setup", "Codex"))
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("guard", help=msg("guard_help"))
    reference(s, 'everyday', 270,
              en=('`ens guard`',
                  'Read pre-edit JSON from Claude Code or Codex from stdin. Exit with code 2 to block an edit.'),
              zh=('`ens guard`',
                  '供 Claude Code 和 Codex 编辑前调用，从标准输入读 JSON，拒绝时退出码为 2。'))
    s.set_defaults(func=cmd_guard)
    s = command("allow-edit", cmd_allow_edit, msg("allow_help"))
    reference(s, 'everyday', 280,
              en=('`ens allow-edit -e ID FILE`',
                  'Allow one conductor edit to one file within ten minutes.'),
              zh=('`ens allow-edit -e ID FILE`',
                  '用户允许指挥在十分钟内改一个文件一次。'))
    s.add_argument("file")

    s = sub.add_parser("mod", help=msg("mod_help"))
    s.set_defaults(func=cmd_mod, force=False, dry_run=False)
    actions = s.add_subparsers(dest="action", required=True)
    status = actions.add_parser("status", help=msg("mod_status_help"))
    reference(status, 'everyday', 300,
              en=('`ens mod status`',
                  'Whether the mod is installed and matches the packaged one.'),
              zh=('`ens mod status`',
                  'mod 装没装、和安装包里带的是否一致。'))
    install = actions.add_parser("install", help=msg("mod_install_help"))
    reference(install, 'everyday', 290,
              en=('`ens mod install [--dry-run]`',
                  "Copy the board mod into Herdr's mods folder and run `herdr-app check`. Use `--dry-run` to preview changes."),
              zh=('`ens mod install [--dry-run]`',
                  '把看板 mod 复制到 Herdr 的 mods 目录，并运行 `herdr-app check`。加 `--dry-run` 可预览改动。'))
    reference(install, 'advanced', 540,
              en=('`ens mod install --force`',
                  'Replace an installed copy that differs; the old folder is first moved aside as a backup.'),
              zh=('`ens mod install --force`',
                  '替换已安装的、内容不同的旧版；旧目录会先改名留作备份。'))
    install.add_argument("--force", action="store_true", help=msg("mod_force_help"))
    install.add_argument("--dry-run", action="store_true", help=msg("install_dry_run_help"))

    s = command("new", cmd_new, msg("new_help"))
    reference(s, 'everyday', 10,
              en=('`ens new [--request "…" --done-when "…" --left-out "…" [--left-out-user-said N[,N]\\|request]] [--lang en\\|zh] [--ask-trust] [--separate \\| --fresh [--keep-old] [--note "…" \\| --no-note] [--keep-conversation]] [--check "cmd"] title`',
                  "Create, reuse, or reopen an ensemble in this directory. The ensemble the current terminal conducts here comes first. Supply all three scope fields when creating or reopening an ensemble. A new Left out line waits for your agreement unless `--left-out-user-said` cites the `ens said` entries (or `request`) that state it and they match the line; the scope post quotes them and says who recorded them and when. `-e <ID>` continues the named ensemble. Use `--separate` to start an independent one for a different piece of work. `--fresh` switches the current terminal to a new ensemble and ends its old one with the members dismissed, or with `--keep-old` leaves the old one open without a conductor; when the conductor's turn ends, the scribe also replaces the conductor's conversation unless `--keep-conversation` is given, and asks for `--note` or `--no-note` first. `--lang` sets the ensemble's language. `--ask-trust` asks you to confirm every startup trust prompt in this ensemble. The default is automatic for the ensemble directory and its worktrees. Existing `--trust-workspace` invocations still work. `--check` is the default command that `ens land` runs before and after merging."),
              zh=('`ens new [--request "…" --done-when "…" --left-out "…" [--left-out-user-said N[,N]\\|request]] [--lang en\\|zh] [--ask-trust] [--separate \\| --fresh [--keep-old] [--note "…" \\| --no-note] [--keep-conversation]] [--check "命令"] title`',
                  '在当前目录新建、复用或重开合奏。当前终端在这里指挥的合奏优先。新建和重开时须填写三项范围。新写的「不做的部分」要等你同意，除非用 `--left-out-user-said` 引了说明这条排除的 `ens said` 条目（或 `request`）且对得上；范围帖会引出原话，写明是谁、什么时候记的。`-e <编号>` 接着指定的合奏。另一项工作要分开时，用 `--separate` 另开一场独立合奏。`--fresh` 让当前终端换成一场新合奏，旧的一场结束、成员离场；加 `--keep-old` 则旧的一场留着，但没有指挥；指挥这一回合结束后，场记还会给指挥换一段新对话（加 `--keep-conversation` 则不换），换之前要求先给 `--note` 或 `--no-note`。`--lang` 指定这场合奏的语言。默认自动确认本场目录及本场创建的独立工作区。`--ask-trust` 让本场的启动信任提示都由你确认。原有的 `--trust-workspace` 写法仍可使用。`--check` 是 `ens land` 合入前后默认要运行的命令。'))
    s.add_argument("title")
    s.add_argument("--separate", action="store_true", help=msg("new_separate_help"))
    s.add_argument("--fresh", action="store_true", help=msg("new_fresh_help"))
    s.add_argument("--keep-old", action="store_true", help=msg("new_keep_old_help"))
    s.add_argument("--note", help=msg("new_note_help"))
    s.add_argument("--no-note", action="store_true", help=msg("no_note_help"))
    s.add_argument("--keep-conversation", action="store_true", help=msg("keep_conversation_help"))
    trust = s.add_mutually_exclusive_group()
    trust.add_argument("--trust-workspace", action="store_true", help=msg("trust_workspace_help"))
    trust.add_argument("--ask-trust", dest="trust_workspace", action="store_false", help=msg("ask_trust_help"))
    s.set_defaults(trust_workspace=None)
    s.add_argument("--lang", choices=("zh", "en"), help=msg("lang_help"))
    s.add_argument("--check", help=msg("check_help"))

    c = command("conduct", cmd_conduct, msg("conduct_help"))
    reference(c, 'advanced', 535,
              en=('`ens conduct [--agent A [--model M] [--effort E]] [--team default\\|conductor] [--cwd DIR] [--title "…"] [--lang en\\|zh] "<goal>"`',
                  "What the board's start screen runs in the terminal it opens beside itself; you do not normally type it. It starts an ensemble in this terminal's Herdr space with this terminal as the conductor and the goal as the first request, then starts the conductor's program in the same terminal and stays there as its parent, so a shift change can end the program and start a fresh one (also another program) without a new terminal. The done-when line starts as a placeholder and the left-out line as nothing; the first message tells the new conversation which ensemble it conducts and to agree both with you. The language is `--lang`, else `ENSEMBLE_LANG` or the language set for new ensembles, else Chinese when the goal contains Chinese characters, else the system language. Without `--agent` it uses the choice from the last start, else the conductor row of the default settings. The choice is kept as the next start's default. `--team conductor` puts every member role of this ensemble on the conductor's program."),
              zh=('`ens conduct [--agent A [--model M] [--effort E]] [--team default\\|conductor] [--cwd 目录] [--title "…"] [--lang en\\|zh] "<目标>"`',
                  '看板开始页在自己旁边开的终端里运行的命令，平时不用手打。它在这个终端所在的 Herdr Space 开一场合奏，这个终端当指挥，目标就是第一句要求；然后在同一个终端里启动指挥的程序，自己留在终端里当它的父进程，这样换班时能结束这个程序、在同一个终端里起一个新的（也可以是别的程序），不用开新终端。完成标准先写占位，不做的部分先写 nothing；第一条消息告诉新对话它指挥哪一场，并让它先和你商定这两项。语言按 `--lang`，再看 `ENSEMBLE_LANG` 或新合奏默认设置里的语言，都没有时目标里有汉字就用中文，否则用系统语言。不给 `--agent` 时用上次开场的选择，没有就用默认设置里指挥那一行。这次的选择记下来，作为下次开场的默认。`--team conductor` 让这一场的所有成员角色都用指挥的程序。'))
    c.add_argument("goal", nargs="?", help=msg("conduct_goal_help"))
    c.add_argument("--agent", choices=sorted(agents.PRESETS), help=msg("conduct_agent_help"))
    c.add_argument("--model", help=msg("conduct_model_help"))
    c.add_argument("--effort", help=msg("conduct_effort_help"))
    c.add_argument("--team", choices=settings.START_TEAMS, help=msg("conduct_team_help"))
    c.add_argument("--cwd", help=msg("conduct_cwd_help"))
    c.add_argument("--title", help=msg("conduct_title_help"))
    c.add_argument("--lang", choices=("zh", "en"), help=msg("lang_help"))

    scope = command("scope", cmd_scope, msg("scope_help"))
    reference(scope, 'everyday', 20,
              en=('`ens scope [--confirm\\|--request "…" --done-when "…" --left-out "…" [--goal "…"] [--left-out-user-said N[,N]\\|request]] [--title "…"]`',
                  'Show the scope and when it was last set. `--request` records what the user said most recently and leaves the goal alone; `--goal` (together with the three fields) replaces the goal, for when the user changes the overall aim. `--title` renames the ensemble in the board title and `ens status`, and can be used on its own. A new or changed Left out line opens a question for you and is not in force until you agree; `--left-out-user-said N[,N]` (entry numbers from `ens said`, or `request` for the `--request` of this command) skips the question only when each entry exists, is not retired, is not an automatic request record, and at least half of the content words of the line appear in the quoted words, otherwise the line is a proposal and the output says why. The conductor can update all three fields together or run `ens scope --confirm` to keep them and refresh the timestamp. Either action creates a board post. Older ensembles need a scope before `ens add`. With `--request`, the text is also added to `ens said`, and the output reminds the conductor to record standing instructions and corrections there.'),
              zh=('`ens scope [--confirm\\|--request "…" --done-when "…" --left-out "…" [--goal "…"] [--left-out-user-said N[,N]\\|request]] [--title "…"]`',
                  '查看当前范围和上次设置时间。`--request` 记下用户最近说的话，不动目标；`--goal`（和三项一起填）替换目标，用在用户改变整件事的方向时。`--title` 给合奏改名（看板标题和 `ens status`），可以单独使用。新写或改过的「不做的部分」会开一个问你的问题，你同意之前不生效；`--left-out-user-said N[,N]`（`ens said` 的条目号，或用 `request` 指这条命令的 `--request`）只在每个条目都存在、没撤下、不是 ens 自动记的要求、而且这一行至少一半的内容词出现在所引原话里时才免问，否则这一行按提议处理，输出会说明原因。指挥可以同时更新三项，也可以运行 `ens scope --confirm` 保留原内容并刷新更新时间。两种操作都会发帖。旧合奏须先补录才能运行 `ens add`。带 `--request` 时这句话也记进 `ens said`，输出还会提醒指挥把一直有效的指示和纠正记在那里。'))
    scope.add_argument("--confirm", action="store_true", help=msg("scope_confirm_help"))
    scope.add_argument("--goal", help=msg("goal_help"))
    scope.add_argument("--title", help=msg("title_help"))
    for parser in (s, scope):
        parser.add_argument("--request", help=msg("request_help"))
        parser.add_argument("--done-when", help=msg("done_when_help"))
        parser.add_argument("--left-out", help=msg("left_out_help"))
        parser.add_argument("--left-out-user-said", nargs="?", const="", metavar="N[,N]|request", help=msg("left_out_user_said_help"))

    s = command("said", cmd_said, msg("said_help"))
    reference(s, 'everyday', 30,
              en=('`ens said ["<quote>" ...\\|- [--kind instruction\\|correction\\|preference\\|decision] [--quiet] [--user]] [--retire N "<why>"]`',
                  'The list of what the user said, kept in the ensemble so that a new conductor or member does not depend on the conductor\'s memory. With a quote (conductor only), append it verbatim with the time and who recorded it; the kind defaults to `instruction`. Several quotes can be given at once; `-` reads one entry per line from standard input, each optionally starting with a kind such as `correction:`. The Scribe posts one line on the board for each new entry, mentioning nobody. Instructions and corrections recorded within 60 seconds of each other then reach the present members in one post that lists them, sent once 60 seconds pass without another entry (`ENSEMBLE_SAID_BATCH_SECONDS`). `--quiet`, for backfilling what the user said earlier, records the entries and notifies nobody. `--user` records the entry as said by the user and is what the board uses. `--retire N "<why>"` (conductor only) marks entry N as no longer in force; it stays in the history. Without arguments, list the entries in force, then the retired ones, then the deliverable. The list also shows each request recorded by `ens new` or `ens scope --request` (only the latest counts as in force) and, as decisions, your answers to board questions, read from the questions themselves. Ensembles started before this have an empty list. A conductor cannot record a bare continuation or agreement word (\"continue\", \"ok\") as a `decision`: it says nothing about what the user decided, so ens refuses it; `--user-accepted said:N` also refuses an entry that is one. Write which question the user answered and what they chose, or ask with `ens ask`.'),
              zh=('`ens said ["<原话>" ...\\|- [--kind instruction\\|correction\\|preference\\|decision] [--quiet] [--user]] [--retire N "<原因>"]`',
                  '用户说过的话的清单，存在合奏里，新来的指挥和成员不靠指挥的记性也能看到。带原话时（只有指挥能用）照抄追加一条，记下时间和由谁记录；类别默认 `instruction`（一直有效的指示），另有 correction（纠正）、preference（偏好）、decision（决定）。可以一次写多条；写 `-` 时从标准输入每行读一条，行首可写 `correction:` 这样的类别。场记在看板上为每条发一行说明，不点名；60 秒内连着记下的指示和纠正，等 60 秒没有新条目后合成一条帖子通知在场成员（`ENSEMBLE_SAID_BATCH_SECONDS` 可改）。`--quiet` 用于补记以前说过的话：只记下，不通知任何人。`--user` 以用户身份记录，供看板使用。`--retire N "<原因>"`（只有指挥能用）把第 N 条标为不再适用，条目留在历史里。不带参数时先列在效的条目，再列撤下的，最后是成果条目。清单里还有 `ens new` 和 `ens scope --request` 记下的每句要求（只有最新一句算在效），以及你在看板上答过的问题，作为决定列出，直接从问答里读。之前开的合奏清单是空的。指挥不能把单个「继续」「好」「ok」这类词记成 `decision`：它没说用户决定了什么，ens 拒绝；`--user-accepted said:N` 遇到这样的条目也拒绝。请写清用户回答的是哪个问题、选了什么，或用 `ens ask` 问。'))
    s.add_argument("quote", nargs="*", help=msg("said_quote"))
    s.add_argument("--quiet", action="store_true", help=msg("said_quiet_help"))
    s.add_argument("--kind", choices=("instruction", "correction", "preference", "decision"), default="instruction",
                   help=msg("said_kind_help"))
    s.add_argument("--retire", type=int, metavar="N", help=msg("said_retire_help"))
    s.add_argument("--user", action="store_true", help=msg("said_user_help"))

    s = command("deliverable", cmd_deliverable, msg("deliverable_help"))
    reference(s, 'everyday', 40,
              en=('`ens deliverable ["<where>" --open "<how>" --state "<one sentence>"] [--history]`',
                  'Where the result is now (path, URL, branch or build id), how to open it the way you would, and its state in one sentence. Recording (conductor only) replaces the current entry and keeps the earlier ones, which `--history` lists. Without arguments, print the current entry.'),
              zh=('`ens deliverable ["<在哪>" --open "<怎么打开>" --state "<一句话>"] [--history]`',
                  '成果现在在哪（路径、网址、分支或构建编号）、按你的方式怎么打开、现在什么状态（一句话）。记录（只有指挥能用）会替换当前条目，旧的留着，用 `--history` 列出。不带参数时显示当前条目。'))
    s.add_argument("where", nargs="?", help=msg("deliverable_where"))
    s.add_argument("--open", help=msg("deliverable_open_help"))
    s.add_argument("--state", "--status", dest="state", help=msg("deliverable_state_help"))
    s.add_argument("--history", action="store_true", help=msg("deliverable_history_help"))

    s = command("task", cmd_task, msg("task_help"))
    reference(s, 'everyday', 60,
              en=('`ens task [--blocked-by E-n] [--ticket ID] title`',
                  'Add a task nobody has taken yet. `--blocked-by` can be repeated. `--ticket` (repeatable) links the task to tickets of the project\'s ticket system (see "Ticket systems").'),
              zh=('`ens task [--blocked-by E-n] [--ticket 工单号] title`',
                  '往任务清单加一条还没人接的任务。`--blocked-by` 可以重复写。`--ticket`（可重复）把任务关联到项目工单系统里的工单（见「工单系统」）。'))
    s.add_argument("title")
    s.add_argument("--blocked-by", action="append", metavar="E-n")
    s.add_argument("--ticket", action="append", metavar=msg("ticket_arg"), help=msg("ticket_option_help"))

    s = command("add", cmd_add, msg("add_help"))
    reference(s, 'everyday', 50,
              en=('`ens add [--agent PROGRAM] [--role ROLE] [--model M] [--effort E] [--workspace inherit\\|worktree] [--task E-n] [--exact-name] [--ticket ID] [--ticket-despite ID=REASON] name [brief]`',
                  "Start a member and send its brief. Without `--agent`, the member uses the program set for its role in `ens settings`, with that row's model and effort; with no program set, it uses the conductor's own program. A member for which the conductor passed a different `--agent`, `--model` or `--effort` than its role's setting is marked as differing (`differs_from_setting` in `members.json`). With a Git commit checked out, `build`, `hard`, and `chore` default to a worktree. `review`, `look`, and members without a role default to sharing the conductor's directory. An explicit `--workspace` overrides the default. When the name was used before in this ensemble (by a present or dismissed member), the member joins under the first free variant (`name2`, `name3`, …) with the same brief, and the first line of the output says so. `--exact-name` refuses a used name instead and suggests the free variant. When the median of the last 20 accepted tasks is under 10 minutes and at least 15 of them were done by members on their first and only task, the member still starts, and two more lines show those numbers and suggest merging small steps or using `ens assign`. In a project with a ticket system, only `--ticket ID` (repeatable) links the task to tickets; ticket ids written in the brief are not linked, and one line names them with the option that would. Starting writes the ticket's in-progress state and the member's name into it, and is refused for a finished or left ticket, and for a blocked one unless `--ticket-despite ID=REASON` links it without starting it (see \"Ticket systems\"). In such a project every member's first message tells it not to edit or commit the record files, linked ticket or not; when the brief looks like it asks a member in its own worktree to change ticket states or files under the records directory, the output adds one warning with the right way (`ens ticket`, or a member added with `--workspace inherit`), and the member still starts. A Codex member that shares a Git directory with the conductor (`--workspace inherit`, or a default that shares) cannot write `.git` in the Codex sandbox, so each of its commits there needs the user's approval: `ens add` prints one line saying so and that `--workspace worktree` avoids it, and the member still starts. A name has at most 23 characters, so that the terminal name `ens-<4 characters>-<name>` stays within the 32 that hc accepts; a longer name is refused before anything is created, with the limit and a shortened name. A brief given on the command line (not `-` with a heredoc) is refused when it shows traces of the shell running backticked words inside double quotes: an empty pair of backticks, two spaces where a name seems to be missing, or a shell error such as `zsh: command not found`. Nothing is created, and the message says to pass the brief again with `- <<'EOF'`; ens cannot see what the shell removed."),
              zh=('`ens add [--agent 程序] [--role 角色] [--model M] [--effort E] [--workspace inherit\\|worktree] [--task E-n] [--exact-name] [--ticket 工单号] [--ticket-despite 工单号=原因] name [brief]`',
                  '请一位成员入场并发送任务说明。省略 `--agent` 时，用 `ens settings` 里给这个角色设的程序，连同那一行的模型和思考强度；没有设程序时，用指挥自己的程序。指挥为一位成员另写了和角色设置不同的 `--agent`、`--model` 或 `--effort` 时，这位成员会被标为「和设置不同」（`members.json` 里的 `differs_from_setting`）。当前目录有 Git 提交时，`build`、`hard`、`chore` 默认使用独立工作区。`review`、`look` 和未指定角色的成员默认与指挥共用目录。显式指定 `--workspace` 时以该参数为准。名字在这场合奏里用过时（在场或已离场的成员），成员改用第一个没用过的变体（`name2`、`name3`……）入场，任务说明不变，输出第一行说明改成了哪个名字。加 `--exact-name` 时改为拒绝，报错里给出那个变体。最近 20 个验收的任务从说明到验收中位不到 10 分钟、且至少 15 个由只做过这一个任务的成员完成时，成员照常入场，输出多两行：这些数字，以及建议把小步骤合成一个任务或改用 `ens assign`。项目有工单系统时，只有 `--ticket 工单号`（可重复）把任务关联到工单；任务说明里写到的工单号不关联，输出用一行列出它们和关联要加的参数。开工时把票的进行中状态和成员名字写进票里，票已完成或已退出时拒绝；被前置挡住时也拒绝，除非加 `--ticket-despite 工单号=原因`：只关联、不开工（见「工单系统」）。这样的项目里，每位成员的第一条消息都会说明不要改或提交记录文件，不论有没有关联工单；任务说明像是要独立工作区里的成员改工单状态或记录目录下的文件时，输出多一条警告，写明正确做法（`ens ticket`，或加一位 `--workspace inherit` 的成员），成员照常入场。Codex 成员和指挥共用一个 Git 目录时（`--workspace inherit`，或默认共用），Codex 的沙箱不让它写 `.git`，它在这里的每次提交都要用户批准一次：`ens add` 输出一行说明，并说明 `--workspace worktree` 可以避免，成员照常入场。名字最多 23 个字符，这样终端名 `ens-<4 位>-<名字>` 不超过 hc 接受的 32 个字符；更长的名字在创建任何东西之前就被拒绝，报错里给出上限和缩短后的名字。任务说明写在命令行上（不是 `-` 加 heredoc）、又带着 shell 把双引号里的反引号当命令运行留下的痕迹时，命令拒绝：一对空的反引号、词中间有两个空格像是少了一个名字、或 `zsh: command not found` 这类 shell 报错。什么都不建，提示用 `- <<\'EOF\'` 重新传；shell 删掉了什么，ens 看不到。'))
    s.add_argument("name")
    s.add_argument("--agent", metavar=msg("agent"), help=msg("agent_help"))
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("model_help"))
    s.add_argument("--effort", help=msg("effort_help"))
    s.add_argument("--workspace", help=msg("workspace_help"))
    s.add_argument("--task", metavar="E-n", type=_task_arg("add"), help=msg("existing_task"))
    s.add_argument("--exact-name", action="store_true", help=msg("exact_name_help"))
    s.add_argument("--ticket", action="append", metavar=msg("ticket_arg"), help=msg("ticket_option_help"))
    s.add_argument("--ticket-despite", action="append", metavar=msg("ticket_keep_arg"), help=msg("ticket_despite_help"))
    s.add_argument("brief", nargs="?", help=msg("brief_help"))

    s = command("assign", cmd_assign, msg("assign_help"))
    reference(s, 'everyday', 70,
              en=('`ens assign name [--task E-n] [--ticket ID] [--ticket-despite ID=REASON] [brief]`',
                  "Conductor only: give a new task to a member who is already present. It creates the task (or takes the open task `--task E-n`), posts the brief mentioning the member (followed by the entries of `ens said` in force and the deliverable), and keeps the member's terminal and conversation. Refused while the member's current task is still claimed or returned. `--ticket` and `--ticket-despite` work as in `ens add`; the brief post then lists the tickets' files and states. A brief on the command line is checked for shell traces as in `ens add`."),
              zh=('`ens assign name [--task E-n] [--ticket 工单号] [--ticket-despite 工单号=原因] [brief]`',
                  '只有指挥能用：把新任务交给已经在场的成员。它新建任务（或用 `--task E-n` 交出一个 open 任务），发任务说明并点这位成员的名（说明后面附上 `ens said` 里在效的条目和成果条目），成员的终端和对话都保留。成员手上的任务还是 claimed 或 returned 时拒绝。`--ticket` 和 `--ticket-despite` 同 `ens add`，任务说明帖会列出工单的文件和状态。写在命令行上的任务说明同 `ens add` 一样检查 shell 痕迹。'))
    s.add_argument("name")
    s.add_argument("--task", metavar="E-n", type=_task_arg("assign"), help=msg("assign_task_help"))
    s.add_argument("--ticket", action="append", metavar=msg("ticket_arg"), help=msg("ticket_option_help"))
    s.add_argument("--ticket-despite", action="append", metavar=msg("ticket_keep_arg"), help=msg("ticket_despite_help"))
    s.add_argument("brief", nargs="?", help=msg("brief_help"))

    s = command("handoff-note", cmd_handoff_note, msg("handoff_note_help"))
    reference(s, 'advanced', 380,
              en=('`ens handoff-note path`',
                  'Conductor only: record a handoff note file the conductor wrote. The next conductor sees its path in `ens status --carry-over`, and `ens new` that takes over or reopens the ensemble prints it. The scribe asks for such a note when one conductor has run the ensemble for more than 12 hours or accepted more than 300 tasks, at most once every 12 hours.'),
              zh=('`ens handoff-note path`',
                  '只有指挥能用：记下指挥写好的交接说明文件。下一位指挥在 `ens status --carry-over` 里看到它的路径；用 `ens new` 接手或重开这场合奏时，输出里也会打出它。同一位指挥连续指挥超过 12 小时或验收超过 300 个任务时，场记会请指挥写这样一份说明，每 12 小时最多一次。'))
    s.add_argument("path", help=msg("handoff_note_path_help"))

    s = command("trust", cmd_trust, msg("trust_help"))
    reference(s, 'everyday', 180,
              en=('`ens trust [name] --user -e <ID>`',
                  'Confirm a startup “trust this folder?” dialog. Omit the name to confirm all members currently waiting for startup trust. To decline for one named member, add `--no` (Claude, agy, or grok). Run the command yourself or use the Herdr board.'),
              zh=('`ens trust [name] --user -e <ID>`',
                  '确认成员启动时的「是否信任这个目录」对话框。省略名字会确认所有正在等待的成员。要拒绝一位成员的信任请求，指定名字并加 `--no`（适用于 Claude、agy、grok）。请本人运行命令，或在 Herdr 合奏看板上点按钮。'))
    s.add_argument("name", nargs="?", help=msg("trust_name_help"))
    s.add_argument("--user", action="store_true", help=msg("trust_user_help"))
    s.add_argument("--no", action="store_true", help=msg("trust_no_help"))
    s.add_argument("--card", default=None, help=argparse.SUPPRESS)

    s = command("model", cmd_model, msg("switch_help"))
    reference(s, 'advanced', 340,
              en=('`ens model name [--role ROLE] [--model M] [--effort E] [--force]`',
                  "Switch a member's model or effort and resume its conversation. It then watches the new terminal for a few seconds (`ENSEMBLE_MODEL_WAIT`, default 8). If the program exits in that time, the command fails with the exit code and the last line of the terminal, records this on the board, and names the next steps: retry `ens model`, `ens rotate name --no-note` to hand the work to a new member, or `ens dismiss name`."),
              zh=('`ens model name [--role 角色] [--model M] [--effort E] [--force]`',
                  '给成员换模型或思考强度，并接上原来的对话。之后再看新终端几秒（`ENSEMBLE_MODEL_WAIT`，默认 8 秒）；程序在这段时间里退出时，命令报错，给出退出码和终端最后一行，在看板上记一笔，并写出接下来能做什么：再试 `ens model`、用 `ens rotate name --no-note` 换一位新成员接手，或 `ens dismiss name`。'))
    s.add_argument("name")
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("new_model"))
    s.add_argument("--effort", help=msg("new_effort"))
    s.add_argument("--force", action="store_true", help=msg("force_switch"))

    s = command("rotate", cmd_rotate, msg("rotate_help"))
    reference(s, 'advanced', 350,
              en=('`ens rotate name [--task E-n [brief]] [--role ROLE] [--model M] [--effort E] [--agent A] [--no-note]`',
                  'Conductor only: replace a member whose conversation has grown too long with a fresh member of the same name, which takes over from a handoff note the old member writes (see "Long conversations").'),
              zh=('`ens rotate name [--task E-n [说明]] [--role 角色] [--model M] [--effort E] [--agent A] [--no-note]`',
                  '只有指挥能用：成员的对话太长时，换成一位同名的新成员，新成员靠旧成员写的交接说明接手（见「对话太长怎么办」）。'))
    s.add_argument("name")
    s.add_argument("--task", metavar="E-n", type=_task_arg("rotate"), help=msg("rotate_task"))
    s.add_argument("brief", nargs="?", help=msg("rotate_brief"))
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("rotate_model"))
    s.add_argument("--effort", help=msg("rotate_effort"))
    s.add_argument("--agent", metavar=msg("agent"), help=msg("rotate_agent"))
    s.add_argument("--no-note", action="store_true", help=msg("rotate_no_note"))

    s = command("settings", cmd_settings, msg("settings_help"))
    reference(s, 'advanced', 320,
              en=('`ens settings [show\\|set KEY VALUE\\|reset KEY\\|save-default] [--default] [--user] [--json]`',
                  "Show or change the settings: which program, model and effort each role (`conductor`, `hard`, `build`, `chore`, `review`, `look`) uses by default, and the scribe's thresholds and a few switches. Team keys are `team.<role>.agent`, `team.<role>.model` and `team.<role>.effort`; `reset` also takes `team.<role>`. Option keys are `option.<name>`: `stall_after`, `stopped_after`, `stopped_report_after`, `conductor_work_after`, `user_question_after` (seconds), `user_question_posts`, `user_question_tasks`, `member_limit`, `conductor_research_reads` (counts; the last is how many reads or searches of project files the conductor may make between two `ens` commands before the scribe tells it to give the question to a member), `fast_accept_seconds` (seconds; 0 turns the fast-acceptance check off), `fast_accept_statement` (true or false), `trust_workspace` (true or false), `lang` (`zh` or `en`), `check` (the check command), `shift_line`, `shift_hard_line` (percent: the conductor's first and hard context lines; unset, the hard line is 85%, 70% for claude) and `auto_shift` (true or false, on by default: at the hard line the scribe changes the conductor's shift by itself). Two layers: this ensemble (`<state folder>/<id>/settings.json`, copied from the defaults when the ensemble starts; `trust_workspace`, `lang` and `check` live in its `ensemble.json`) and, with `--default`, the defaults for new ensembles (`<state folder>/settings.json`, which `ens new` also uses for `trust_workspace`, `lang` and `check` when its own options do not say). An option's value comes from its environment variable first (for example `ENSEMBLE_STALL_AFTER`; `show` says when one is set), then this ensemble, then the defaults, then the built-in value; the scribe reads the values each time, so a change needs no restart. `save-default` copies this ensemble's settings into the defaults. Changing the program of a role drops that row's model and effort. Only the conductor, or a person with `--user`, can change settings; when a person changes the team, the switches or the member limit of this ensemble, the scribe tells the conductor in one post. `--json` prints every value with its source, for the board's settings panel. A team change affects members added later."),
              zh=('`ens settings [show\\|set 键 值\\|reset 键\\|save-default] [--default] [--user] [--json]`',
                  '查看或修改设置：每个角色（`conductor`、`hard`、`build`、`chore`、`review`、`look`）默认用哪个程序、模型和思考强度，以及场记的各项阈值和几个开关。团队的键写成 `team.<角色>.agent`、`team.<角色>.model`、`team.<角色>.effort`，`reset` 也可以写 `team.<角色>`。选项的键写成 `option.<名字>`：`stall_after`、`stopped_after`、`stopped_report_after`、`conductor_work_after`、`user_question_after`（秒数），`user_question_posts`、`user_question_tasks`、`member_limit`、`conductor_research_reads`（个数；最后一个是指挥两次 `ens` 命令之间读或搜项目文件多少次，场记就提醒它把问题交给成员），`fast_accept_seconds`（秒数，设成 0 就不再检查快速验收），`fast_accept_statement`（true 或 false），`trust_workspace`（true 或 false），`lang`（`zh` 或 `en`），`check`（检查命令），`shift_line`、`shift_hard_line`（百分数：指挥对话的第一道线和硬线；没设时硬线 85%，claude 70%），以及 `auto_shift`（true 或 false，默认开：到硬线时场记自己给指挥换班）。分两层：这一场（`<状态目录>/<编号>/settings.json`，开场时从默认复制一份；`trust_workspace`、`lang`、`check` 存在它的 `ensemble.json` 里）和加 `--default` 时的新合奏默认（`<状态目录>/settings.json`；`ens new` 自己没给 `trust_workspace`、`lang`、`check` 时也用这里的）。选项的值先看对应的环境变量（例如 `ENSEMBLE_STALL_AFTER`，设了时 `show` 会写明），再看这一场、默认，最后是内置值；场记每次用到时重新读，改了不用重启。`save-default` 把这一场的设置存为默认。改了某个角色的程序，这一行原来的模型和思考强度会清掉。只有指挥，或加 `--user` 的人能改；人改了这一场的团队、开关或成员上限时，场记发一条帖子告诉指挥。`--json` 输出每一项的值和来源，看板的设置面板用它。团队的改动只影响之后加入的成员。'))
    s.add_argument("action", nargs="?", default="show", choices=["show", "set", "reset", "save-default"],
                   help=msg("settings_action_help"))
    s.add_argument("key", nargs="?", help=msg("settings_key_help"))
    s.add_argument("value", nargs="?", help=msg("settings_value_help"))
    s.add_argument("--default", action="store_true", help=msg("settings_default_help"))
    s.add_argument("--user", action="store_true", help=msg("settings_user_help"))
    s.add_argument("--json", action="store_true", help=msg("settings_json_help"))

    s = sub.add_parser("roles", help=msg("roles_help"), description=msg("roles_help"))
    reference(s, 'advanced', 330,
              en=('`ens roles`',
                  'Show each program’s model and reasoning effort by role, with the source of each setting.'),
              zh=('`ens roles`',
                  '显示当前各程序按角色使用的模型和思考强度，以及每项设置的来源。'))
    s.set_defaults(func=cmd_roles)

    s = sub.add_parser("model-list", help=msg("model_list_help"), description=msg("model_list_help"))
    reference(s, 'advanced', 335,
              en=('`ens model-list [agy\\|grok\\|pi] [--refresh] [--json]`',
                  'Show the models agy, grok and pi report about themselves (`agy models`, `grok models`, `pi --list-models`), read from a cache with the time it was read. `--refresh` runs the program\'s list command now (up to 20 seconds) and updates the cache; a failed read keeps the old list. The settings panel and the start screen offer these models next to the few in `ens roles`.'),
              zh=('`ens model-list [agy\\|grok\\|pi] [--refresh] [--json]`',
                  '显示 agy、grok、pi 自己报的可用模型（`agy models`、`grok models`、`pi --list-models`），读的是缓存，并写明读取时间。`--refresh` 现在就运行程序的列表命令（最多等 20 秒）并更新缓存；读失败时旧列表保留。设置面板和开始页在 `ens roles` 里的几个模型之外，也列这些。'))
    s.add_argument("agent", nargs="?", choices=["agy", "grok", "pi"], help=msg("model_list_agent_help"))
    s.add_argument("--refresh", action="store_true", help=msg("model_list_refresh_help"))
    s.add_argument("--json", action="store_true", help=msg("model_list_json_help"))
    s.set_defaults(func=cmd_model_list)

    s = command("recap", cmd_recap, msg("recap_help"))
    reference(s, 'advanced', 390,
              en=('`ens recap`',
                  'Recover the current scope, open questions, reports awaiting review, unanswered mentions, and work saved by members. The summary also includes landing records by commit, earlier answers, and the task list. After the scope it lists what the user said that is in force (the 12 most recent) and the deliverable. It uses saved state, calls no model, and leaves read positions alone.'),
              zh=('`ens recap`',
                  '恢复当前范围、还没答的问题、待验收的报告、待回的点名和成员留下的工作记录。摘要还列出合入记录及其提交号、以往问答和任务清单；范围之后列出在效的用户原话（最近 12 条）和成果条目。它使用已有状态，不调用模型，也不推进已读位置。'))

    s = command("quip", cmd_quip, msg("quip_help"))
    reference(s, 'advanced', 440,
              en=('`ens quip cover "An open door and a brass bell"`',
                  'The conductor can turn today’s accepted tasks from `ens tasks` into two or three visual metaphors such as objects, places or light. Write up to 200 Latin or 80 Chinese characters in English or the ensemble language. No people, lettering, names, companies, products, repositories, files, IDs or user data. Check before sending. The same automatic checks as captions cannot catch every private detail. A scored export uses only today’s checked motif. If missing, `--ask` requests it alongside captions. Without a valid response the command reports that it used the style alone.'),
              zh=('`ens quip cover "半开的门和一只铜铃"`',
                  '指挥根据 `ens tasks` 中今天通过的任务写两三个意象，如物件、地点或光影。可用英文或合奏语言，限 80 个汉字或 200 个拉丁字符。画面无人无字，不得包含人名、公司、产品、仓库、文件、编号或用户数据。沿用弹幕检查，可能漏掉隐私细节，发送前请核对。配图只用当天通过检查的意象，缺少时 `--ask` 会连同其他文案一起请指挥补写。未收到有效意象时会提示只按风格配图。'))
    reference(s, 'advanced', 450,
              en=('`ens quip [title or task ID] [text]` or `ens quip --done REQUEST`',
                  'The conductor can set a separate share title with `ens quip title "A midnight encore"` and a caption with `ens quip E-1 "One less bug in the orchestra"`. Run `ens quip` to list missing title and accepted task keys. Pipe one key, a tab and one line of text per row to `ens quip -` to save a batch. Valid rows are saved even if others fail. The command reports each rejection and totals, and exits with code 1 if any row failed. Retry only those rows. For a share request, the conductor runs the supplied `ens quip --done REQUEST` command to tell the caller to start rendering. Standalone cheers such as 233333, 666666 and 888888 are allowed. Keep each line within 24 Chinese or 60 Latin characters. The exporter never copies the real title, task descriptions or posts. Missing or rejected text gets a neutral title or a joke based on task state and number. Both saving and exporting check for paths, URLs, emails, long IDs, terminal IDs, directory names, the ensemble title and member names. A rejection names the matching term. Member names made entirely of lowercase English letters, such as `stage` and `note`, are allowed unless they are `conductor` or match another protected value. These checks may flag harmless words and miss people, companies, products, private facts or disguised identifiers. Review the video before sending it.'),
              zh=('`ens quip [title 或任务编号] [文案]` 或 `ens quip --done 请求编号`',
                  '指挥用 `ens quip title "深夜返场"` 单独写分享标题，用 `ens quip E-1 "乐队里又少了一只虫"` 写弹幕。`ens quip` 列出缺文案的标题和已通过任务编号。批量写入用 `ens quip -`，从标准输入逐行读入 title 或任务编号、一个制表符和文案。合格行会保存，拒绝的行逐条说明原因，最后汇总数量。有拒绝时退出码为 1，只需重交被拒的行。收到分享请求后，指挥运行请求里给出的 `ens quip --done 请求编号`，通知发起方开始生成文件。独立的 233333、666666、888888 等弹幕用语可以通过。每条限 24 个汉字或 60 个拉丁字符。导出时不复制真实标题、任务说明或帖子。缺少文案或检查未通过时，改用中性标题，按任务状态和编号挑一句玩笑。保存和导出时都会检查路径、网址、邮箱、长编号、终端编号、目录名、合奏标题和成员名。拒绝时会指出匹配的词。仅由小写英文字母组成的成员名（如 `stage` 和 `note`）可以使用，但 `conductor` 和同时触发其他检查的词除外。检查可能误判普通词，也可能漏掉人名、公司名、产品名、隐私细节或变形的标识符，发送前请先看一遍。'))
    s.add_argument("--done", metavar="REQUEST", help=msg("quip_done_help"))
    s.add_argument("key", nargs="?", help=msg("quip_usage"))
    s.add_argument("text", nargs="?")

    s = command("share", cmd_share, msg("share_help"))
    reference(s, 'advanced', 410,
              en=('`ens share [-o path] [--instrument name] [--no-title] [--no-danmaku] [--ask] [--reveal]`',
                  'Save the dark staff and music to `./<id>.mp4`. Each note lights up as it plays. Short captions scroll above and below the music at 60 fps. Fast passages show fewer captions to leave time to read. Chinese captions use Bilibili-style reactions with occasional highlights at the bottom. English captions use light, plain language. Click Share beside Play to save to Downloads. If a scoring provider is configured, the click approves a chamber score. Otherwise it exports the danmaku video with `--ask`. If the title or any accepted task captions are missing, `--ask` requests them from the current conductor on the board. Once the conductor marks them ready, the process that started the request renders and saves the export. The result reports how many captions appeared in the video and how many used built-in text. If the ensemble ends, the conductor goes offline or two minutes pass, it uses the available captions and built-in text. Hold or right-click to choose Chamber score, Lo-fi score or Danmaku (no score). That last option exports immediately with the available captions. The terminal command exports immediately by default and uses the instrument saved for `ens play`. The conductor never waits on itself. `--reveal` selects the result in Finder. Try `ens share -o tune.mp4 --instrument piano --no-title --no-danmaku` for music without a title or captions. The ID, instrument and note count remain visible. Without scoring, the export stays local. With `-o`, each existing output stays available until its replacement is complete. The default filename must be free. Video needs macOS and Swift. If rendering is unavailable, or you specify `-o tune.svg`, you get a static SVG and MIDI file. If the Codex sandbox blocks video rendering, use Share on the board or run the command from your own terminal.'),
              zh=('`ens share [-o 路径] [--instrument 名字] [--no-title] [--no-danmaku] [--ask] [--reveal]`',
                  '把深色五线谱和演奏存为当前目录的 `合奏编号.mp4`。奏到哪个音，哪个音就亮起来，弹幕在谱线上下以每秒 60 帧滚动。音符密集时会少显示几条，留出阅读时间。中文弹幕像 B 站观众一样接梗，「前方高能」等提示会在底部短暂停留。英文弹幕用轻松的日常表达。点击看板演奏按钮旁的分享图标，文件会保存到「下载」文件夹。配置了配乐程序时，点击即确认导出室内乐配乐版。否则用 `--ask` 导出弹幕版。缺分享标题或已通过任务的弹幕时，`--ask` 在看板上请当前指挥补写。指挥标记文案已就绪后，由发起请求的进程生成并保存文件。导出后显示视频实际出现的弹幕总数和内置文案条数。合奏结束、指挥离线或超过两分钟，就用已有文案和内置弹幕。右键或长按可选「室内乐配乐」「Lo-fi 配乐」或「弹幕（无配乐）」。选择弹幕版会立即用已有文案导出。终端命令默认立即导出，沿用 `ens play` 的音色，指挥自己运行时不会等待。`--reveal` 在 Finder 中选中文件。例如 `ens share -o tune.mp4 --instrument piano --no-title --no-danmaku` 用钢琴演奏，隐藏标题和弹幕，保留合奏编号、乐器名和音符数。无配乐导出只存本地，不上传。指定 `-o` 时，同名文件会保留到替换文件写完。使用默认文件名时，请确保该文件名未被占用。视频需要 macOS 和 Swift。无法生成视频时，或指定 `-o tune.svg` 时，会得到静态 SVG 谱图和 MIDI 文件。如果 Codex 沙箱阻止视频生成，请点击看板的分享按钮，或在自己的终端运行这条命令。'))
    reference(s, 'advanced', 420,
              en=('`ens share --score [chamber or lofi] [--take 1 or 2] [--score-refresh] [--yes]`',
                  '**Scoring is opt-in on the command line and may cost money.** Try `ens share --score -o tune.mp4` for chamber music or `ens share --score lofi`. Your provider sends the melody audio (metadata removed, named `melody.wav`) and style to the music service. The image service gets the style and any checked cover motif for today. Titles, task text, captions and IDs stay local. To supply a style, replace `--score` with `--score-prompt "warm jazz"`. Keep private details out of it. The command adds instrumental instructions and shows the provider’s price and wait estimate before submission. `--yes` approves upload and charges and is required outside a terminal. The Share tooltip displays the provider’s estimate when available. Clicking Share with a provider configured, or choosing Chamber score or Lo-fi score from the menu, approves the upload and any charges. A scored share asks the current conductor for a missing title or today’s cover motif and waits up to two minutes. Missing task captions alone require no request. The board saves both takes and reveals the first in Finder. If scoring fails, the board saves the danmaku version and shows the reason in the Share tooltip.'),
              zh=('`ens share --score [chamber 或 lofi] [--take 1 或 2] [--score-refresh] [--yes]`',
                  '**命令行配乐需主动选择，可能收费。** `ens share --score -o tune.mp4` 默认选室内乐，也可用 `ens share --score lofi`。配乐程序把去掉元数据的旋律音频 `melody.wav` 和风格发送给音乐服务，只把风格和今天通过检查的封面意象发送给配图服务。标题、任务原文、弹幕和编号留在本机。可把 `--score` 换成 `--score-prompt "轻柔爵士乐"` 自定风格，别写隐私信息。命令会补上纯音乐要求，在提交前显示服务报价和预计等待时间。`--yes` 表示同意上传和付费，非交互调用时必填。分享图标的悬停提示会显示配乐程序提供的报价（如有）。配置了配乐程序时，点击分享图标或从菜单选择「室内乐配乐」或「Lo-fi 配乐」，即同意上传及可能产生的费用。缺分享标题或当天的封面意象时，配乐导出会请当前指挥补写，最多等待两分钟。如果只缺任务弹幕，就直接导出。看板会保存两首配乐视频，并在 Finder 中选中第一首。配乐失败时，看板会改为保存弹幕版，并在分享图标的悬停提示中显示原因。'))
    reference(s, 'advanced', 430,
              en=('`ens share --score --take 2`',
                  'Save only the second video. By default the example above produces `tune-1.mp4` and `tune-2.mp4`. Each track plays in full. At 30 fps, the staff dissolves after one pass into a visualizer driven by the audio. The picture moves locally. No scrolling captions. `--no-title` hides both title lines. The same ensemble, melody, instrument and style reuse the tracks for free; when the tune changes (new tasks, a return, a scope change) the next scored share makes new tracks, including after moving the provider executable. For a cache created by an older version, export once with the provider at its original path to migrate that score. A different motif needs only new artwork. To resume a pending task repeat the command without `--score-refresh`, which would pay again. If the provider is missing, fails, times out, runs out of budget or returns a short take, you get the ordinary export and a message.'),
              zh=('`ens share --score --take 2`',
                  '只导出第 2 首。上例默认生成 `tune-1.mp4` 和 `tune-2.mp4`，每首完整播放到自然结束。画面在本机以每秒 30 帧生成，单行谱依次点亮一遍，淡出后音柱跟随音乐起伏，没有弹幕。`--no-title` 隐藏标题和副标题。同一场合奏的旋律、音色和风格不变时，改文案或移动配乐程序都可免费复用缓存；曲调变了（多了任务、有退回、范围变了），下一次配乐导出会重新生成。旧版本生成的配乐缓存可在程序仍位于原路径时通过一次导出迁移。换意象只需重新配图。中断后用原命令继续，记得去掉 `--score-refresh`，加上它会重新付费生成。未配置服务、登录或生成失败、预算不足、超时或曲子太短时会提示原因，改为普通导出。'))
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
    reference(s, 'advanced', 400,
              en=('`ens play [--instrument name] [--save] [--midi] [--write-score]`',
                  "Play the staff shown on the board. Every task is one note at the pitch drawn on the staff: a passed task is an eighth, quarter or half note by how long it took from brief to acceptance (under 15 minutes, under an hour, longer), with a rest before it when work had paused for half an hour or more, and the last note of a phrase held longer, a task in progress is a half note, one waiting for review a quarter note, one returned for changes is raised by a semitone (the sharp on the staff), and up to four unassigned tasks are whole notes. Sound needs macOS: `ens` hands the notes to the built-in `osascript` and the system's instrument bank, and writes no file. `--instrument` is one of harp (default), piano, celesta, musicbox, vibes, marimba, guitar, flute. To change the default, which the board's button also uses, write one of these names into `~/.local/state/herdr-ensemble/instrument`, for example `echo piano > ~/.local/state/herdr-ensemble/instrument`; `ens play --instrument piano --save` writes that file for you and then plays. These eight are also the instruments the board gives to members: each member card shows one of them. `--midi` makes no sound and writes a standard MIDI file to standard output. `--write-score` makes no sound and only rewrites `score.json`, the pitches the board draws. The triangle button beside the board's Tasks title runs this command."),
              zh=('`ens play [--instrument 名字] [--save] [--midi] [--write-score]`',
                  '把看板上那行五线谱演奏出来。每个任务一个音，高低和谱上画的一样：已通过的任务按从派活到验收用了多久，是八分、四分或二分音符（不到 15 分钟、不到一小时、更久），工作停过半小时以上的地方先休止一下，一句的最后一个音拖长，正在做的是二分音符，做完等检查的是四分音符，退回修改的升高半音（就是谱上的升号），还没人接的演奏成全音符（最多四个）。发声需要 macOS：`ens` 把音符交给系统自带的 `osascript` 和乐器音色库，不写任何文件。`--instrument` 可选 harp（默认）、piano、celesta、musicbox、vibes、marimba、guitar、flute。想换默认音色（看板上的按钮也用它），把其中一个名字写进 `~/.local/state/herdr-ensemble/instrument`，例如 `echo piano > ~/.local/state/herdr-ensemble/instrument`；`ens play --instrument piano --save` 会替你写好这个文件再演奏。这八种也是看板分给成员的乐器：每张成员卡上的图标是其中一种。`--midi` 不发声，把标准 MIDI 文件写到标准输出。`--write-score` 不发声，只重写看板画音高用的 `score.json`。看板上任务标题旁边的三角形按钮运行的就是这条命令。'))
    # 音色名在这里写一遍，建参数表时不必导入 play.py；测试保证它和 play.INSTRUMENTS 一致
    s.add_argument("--instrument", choices=PLAY_INSTRUMENTS, help=msg("play_instrument"))
    s.add_argument("--midi", action="store_true", help=msg("play_midi"))
    s.add_argument("--save", action="store_true", help=msg("play_save"))
    s.add_argument("--write-score", action="store_true", help=msg("play_write_score"))

    s = command("post", cmd_post, msg("post_help"))
    reference(s, 'everyday', 80,
              en=('`ens post [--task E-n] [--urgent] [--force] [--attach FILE] [--unverified ITEM]... [--all-verified] [--defect ITEM]... [text]`',
                  "Post to the board. Use `ens post - <<'EOF'` for long text. Text read from standard input by `ens post`, `ens add`, `ens ask`, `ens return` and `ens quip -` is refused, and nothing is published, when its last line is a heredoc terminator (`EOF`, `EOT` or `END`) followed by a shell operator, such as `EOF; ens read`, or the terminator alone; the terminator must stand alone on its own line. A mention to a conductor whose terminal has ended is saved for the next conductor, and the command tells you the terminal is gone. When the conductor posts to the owner of an already accepted task, the post is published and the command adds a line saying new work needs a new task. `--attach FILE` (repeatable) copies a file of up to 40 MB (all attachments of the ensemble together up to 500 MB; nothing removes them) from your workspace, the state directory, a system temporary directory or the scratch folder agy gives each conversation (`~/.gemini/antigravity-cli/brain/<id>/scratch/`) into `notes/` in the ensemble's state directory, named from the task, the author and the post number, and adds one line per file naming the stored path and size; other files are refused and nothing is posted. A `[done]` or `[checkpoint]` post longer than 1200 characters, or any other post longer than 800, is published and the output adds a reminder: the order a delivery post should follow (can it be merged; commit IDs; checks and results; what was not done or needs attention; what changed) and to move long evidence into an attachment. On a member's `[done]` post, `--unverified \"item\"` (repeatable) lists one thing the member did not verify (a real device or browser not used, a check not run, a path not exercised) and `--all-verified` says there is none; ens stores the list on the post and adds it at the end of the text as a marked block (`Unverified, n item(s):` and one line per item, or `Unverified: none`). Both on one post, or either on any other post, is refused. A `[done]` post with neither is still published, and the output tells the member how to post a one-line correction: the conductor cannot tell \"nothing\" from \"forgot to say\". `--defect \"item\"` (repeatable, members only) reports a defect the member saw (an error, a failure, a wrong behaviour), on a `[done]` post or on any post with `--task E-n` (a reviewer names the task it reviewed); ens stores the list on the post and adds a marked block (`Defects found, n:`), and `ens accept` of that task then needs a fix task for each (see `ens accept`)."),
              zh=('`ens post [--task E-n] [--urgent] [--force] [--attach 文件] [--unverified 事项]... [--all-verified] [--defect 事项]... [text]`',
                  "往看板发帖。文字较长时用 `ens post - <<'EOF'`。`ens post`、`ens add`、`ens ask`、`ens return` 和 `ens quip -` 从标准输入读到的文字，如果最后一行是 heredoc 结束词（`EOF`、`EOT` 或 `END`）后面接了 shell 操作符（如 `EOF; ens read`），或只有结束词本身，命令会拒绝且不发布；结束词必须单独占一行。如果点了指挥的名而指挥终端已离场，命令会给一行提示，帖子留给接任的指挥。指挥给已接受任务的负责人发帖时，帖子照常发出，命令多给一行，说明新活要建新任务。 `--attach 文件`（可写多次）把你工作区、状态目录、系统临时目录或 agy 给每段对话的草稿目录（`~/.gemini/antigravity-cli/brain/<对话号>/scratch/`）里不超过 40 MB 的文件复制进这场合奏状态目录的 `notes/`（这场合奏的全部附件合计不超过 500 MB，附件不会被自动删除），按任务、发帖人和帖子编号命名，帖子末尾每个文件加一行写明存放位置和大小；其他文件会被拒绝，帖子也不发。`[done]`、`[checkpoint]` 帖超过 1200 字，或其他帖子超过 800 字时，帖子照发，输出多一段提醒：交付帖的顺序（能否合入；提交号；检查和结果；没做到或要注意的；改了什么），以及把长证据放进附件。成员的 `[done]` 帖上，`--unverified \"事项\"`（可写多次）列出一件没验证的事（没用真机或真实浏览器、没跑的检查、没走到的路径），`--all-verified` 表示没有；ens 把清单存在帖子里，并在正文末尾加一个固定格式的块（「未验证 n 项：」加每项一行，或「未验证：无」）。两个一起写、或写在别的帖子上，命令拒绝。`[done]` 帖两个都没写时照常发出，输出告诉成员怎么补发一行更正：指挥分不出「没有」和「忘了写」。`--defect \"事项\"`（可写多次，只有成员能用）报告成员看到的缺陷（报错、失败、不对的行为），写在 `[done]` 帖上，或任何带 `--task E-n` 的帖子上（审阅写它审阅的那个任务）；ens 把清单存在帖子里并加一个固定格式的块（「发现缺陷 n 项：」），验收这个任务时每个缺陷都要有修复任务（见 `ens accept`）。"))
    s.add_argument("text", nargs="?", help=msg("text_help"))
    s.add_argument("--force", action="store_true", help=msg("post_force"))
    s.add_argument("--urgent", action="store_true", help=msg("post_urgent"))
    s.add_argument("--task", metavar="E-n", help=msg("post_task"))
    s.add_argument("--attach", action="append", metavar=msg("file_arg"), help=msg("attach_help"))
    s.add_argument("--unverified", action="append", metavar=msg("item_arg"), help=msg("unverified_post_help"))
    s.add_argument("--all-verified", action="store_true", help=msg("all_verified_help"))
    s.add_argument("--defect", action="append", metavar=msg("item_arg"), help=msg("defect_post_help"))

    s = command("ask", cmd_ask, msg("ask_help"))
    reference(s, 'advanced', 470,
              en=('`ens ask "question" [--option "choice"]... [--task E-n] [--ticket ID]`',
                  'Conductor only: record a question for the user. The question is answered on the board. With `--ticket ID` in a project with a ticket system, it is a question about that ticket\'s content: it is also put where the system keeps questions for the user and is answered only there, and the board records the answer. A ticket linked to the task but not named with `--ticket` does not send the question there; the output says where it went and how to send it the other way.'),
              zh=('`ens ask "问题" [--option "选项"]... [--task E-n] [--ticket 工单号]`',
                  '只有指挥能用：把需要用户决定的问题记到看板上。问题在看板上回答。项目有工单系统时，写了 `--ticket 工单号` 的问题是关于那张票内容的问题：它同时放进工单系统里等用户回答的地方，只在那里回答，看板自动记下答案。任务关联了工单但没写 `--ticket`，问题不会进工单系统；输出一行说明它去了哪里、怎么改成另一边。'))
    s.add_argument("text", metavar=msg("question"))
    s.add_argument("--option", action="append", default=[], metavar=msg("option"))
    s.add_argument("--task", metavar="E-n")
    s.add_argument("--ticket", metavar=msg("ticket_arg"), help=msg("ask_ticket_help"))

    s = command("answer", cmd_answer, msg("answer_help"))
    reference(s, 'advanced', 490,
              en=('`ens answer Q-n "answer" [--user]`',
                  'Record a new or corrected answer. Repeating the latest answer has no effect. `--user` is what the board mod uses.'),
              zh=('`ens answer Q-n "回答" [--user]`',
                  '记录或修改回答。重复提交最新的回答不会再发帖。`--user` 是看板 mod 用的。'))
    s.add_argument("q", metavar="Q-n")
    s.add_argument("text", metavar=msg("answer"))
    s.add_argument("--previous", type=int, help=argparse.SUPPRESS)
    s.add_argument("--user", action="store_true", help=msg("user_help"))

    s = command("questions", cmd_questions, msg("questions_help"))
    reference(s, 'advanced', 480,
              en=('`ens questions [--all]`',
                  'List questions that still wait for the user (`--all` also shows answered ones).'),
              zh=('`ens questions [--all]`',
                  '列出还在等用户的问题（加 `--all` 连已回答的也列出）。'))
    s.add_argument("--all", action="store_true", help=msg("all_questions"))

    s = command("read", cmd_read, msg("read_help"))
    reference(s, 'everyday', 90,
              en=('`ens read [--since N] [--task E-n]`',
                  "Print the posts you have not read and remember where you stopped. With `--task E-n` it prints only the posts of that task and does not move your read position; a member that takes over a task uses it to look up what happened earlier. When a member's third read within 5 minutes finds nothing new, the output adds a note: nobody has written to it, a mention reaches it as a notice when its turn ends, it should keep working and read again when a notice says it is mentioned or before `[done]`, it should not add `ens read` to other commands, and it should take `ens read` out of any helper that adds it to every command. `ens status` lists a member in that state as polling."),
              zh=('`ens read [--since N] [--task E-n]`',
                  '打印自己还没读的帖子，并记下读到哪里。加 `--task E-n` 则只打印这个任务的帖子，并且不改读到哪里；接手一个任务的成员用它查更早发生了什么。成员 5 分钟内第三次读帖仍然没有新东西时，输出多一段话：没人找它，点名会在它这一回合结束时以通知送到，让它继续干活、收到点名通知或发 `[done]` 前再读，不要把 `ens read` 接在别的命令后面，并把它从自己给每条命令加的封装里去掉。`ens status` 会把处在这种状态的成员标为在轮询。'))
    s.add_argument("--since", type=int, metavar="N", help=msg("since_help"))
    s.add_argument("--task", metavar="E-n", help=msg("read_task_help"))

    s = command("show", cmd_show, msg("show_help"))
    reference(s, 'everyday', 100,
              en=('`ens show [--attach] N\\|E-n ...`',
                  "Print board post `N` (or `#N`) in full; with `E-n`, print that task's state, owner and brief, then the numbers and first lines of its later posts. Several allowed. It does not move your read position, and an unknown post or task is an error. Attachments are listed with their stored paths. `--attach` also prints their text, up to 12000 characters in all, then says how to read the rest; binary files are named, not printed. Showing a post that mentions you counts that mention as read, so it is no longer listed as unread or resent; your read position for other posts does not move."),
              zh=('`ens show [--attach] N\\|E-n ...`',
                  '按编号打印帖子全文（`N` 或 `#N`）；写 `E-n` 则打印这个任务的状态、负责人、任务说明，再列出之后帖子的编号和首行。可一次写多个，不改已读位置；编号或任务不存在会报错。 附件会列出存放位置。`--attach` 同时打印附件内容，合计最多 12000 字，超过时说明怎么读剩下的；二进制文件只给路径，不打印。 看的帖子点了你的名时，这条点名就算读过，不再列为未读、也不再重发；你看其他帖子的已读位置不动。'))
    s.add_argument("targets", nargs="+", metavar="N|E-n", help=msg("show_targets_help"))
    s.add_argument("--attach", action="store_true", help=msg("show_attach_help"))

    s = command("status", cmd_status, msg("status_help"))
    reference(s, 'everyday', 190,
              en=('`ens status [--all] [--read-only] [--carry-over]`',
                  'The first lines name the Herdr space the ensemble belongs to (recorded from the conductor terminal when the ensemble starts; an ensemble from before this was recorded takes the space of the conductor that next runs `ens new` in it, and a takeover never moves an ensemble to another space). `--carry-over` prints the carry-over summary that came from the previous ensemble, if any, and the summary of this ensemble now. Otherwise: the scope and when it was last set, then members with program, model, state, task, read position, last post, the mentions each member has not answered yet ("Awaiting reply": how many, and how long the oldest has waited, excluding briefs and system records), and the length of each member\'s conversation, with its share of the context window ("Context", the conductor too; see "Long conversations"). A Pace line shows accepted tasks, members so far, the median and 75th percentile minutes from brief to acceptance over the last 20 accepted tasks, how many of those were done by a member on its first and only task, and members by role. A Run line shows how long the ensemble and the current conductor have run and how many tasks were accepted since the conductor last changed. The last line lists the waiting members and folders with one command to confirm their startup trust prompts. After the scope it shows how many entries of `ens said` are in force, the three most recent, and the deliverable. Use `--read-only` to skip writing the command journal and conductor activity records.'),
              zh=('`ens status [--all] [--read-only] [--carry-over]`',
                  '开头几行写出这场合奏属于哪个 Herdr Space（开场时从指挥终端记下；记这一项之前开的合奏，在下一次有指挥在里面运行 `ens new` 时补上那个指挥的 Space；接任不会把合奏挪到别的 Space）。`--carry-over` 打印从前一场带过来的接续摘要（如果有）和这场现在的接续摘要。不加时：先显示范围和上次设置时间，再列出成员的程序、模型、状态、任务、读到第几条、最后发帖是第几条、还没回复的点名（「待回」：有几条、最早的等了多久，任务说明和系统记录不计入），以及对话有多长和占窗口的百分比（「上下文」，指挥也有，见「对话太长怎么办」）。「节奏」一行列出已验收的任务数、先后来过的成员数、最近 20 个验收的任务从说明到验收的中位数和 75 分位分钟数、其中多少个由只做过这一个任务的成员完成，以及各角色的成员数。「运行」一行列出合奏和现任指挥各运行了多久，以及换指挥以来验收了多少个任务。最后一行列出正在询问信任的成员和目录，并给出一条确认命令。范围之后显示 `ens said` 里在效的条数、最近三条和成果条目。使用 `--read-only` 时不写命令日志和指挥活动记录。'))
    s.add_argument("--all", action="store_true", help=msg("all_members"))
    s.add_argument("--read-only", action="store_true", help=msg("status_read_only"))
    s.add_argument("--carry-over", action="store_true", help=msg("status_carry_over_help"))

    s = command("watch", cmd_watch, msg("watch_help"))
    reference(s, 'everyday', 220,
              en=('`ens watch [-e ID] on\\|off\\|status\\|brief\\|reviewed [--note "<text>"]`',
                  "Conductor only. The Scribe's local watch is off by default. `status` shows its setting, last run, last accepted review and the activity awaiting review. `brief` prints an English brief for a read-only reviewer. `reviewed` records an accepted review, resets the activity counts and can save a note; `ens accept` of the task whose brief came from `brief` does the same, counting again from the time of that brief. `ens status` also shows the watch setting and last run."),
              zh=('`ens watch [-e ID] on\\|off\\|status\\|brief\\|reviewed [--note "<text>"]`',
                  '仅指挥可用。场记巡查默认关闭。`status` 显示开关、上次运行和接受审阅的时间，以及待审阅的活动。`brief` 输出可交给成员的英文只读审阅说明。`reviewed` 记录审阅已被接受，重新开始统计，也可附备注；用 `ens accept` 验收拿 `brief` 说明的那项任务时也一样，从生成说明的时间起重新统计。`ens status` 也显示开关和上次运行时间。'))
    s.add_argument("action", choices=("on", "off", "status", "reviewed", "brief"))
    s.add_argument("--note", help=msg("watch_note_help"))

    from .survey import duration

    s = command("survey", cmd_survey, msg("survey_help"))
    reference(s, 'everyday', 200,
              en=('`ens survey [-e ID] [--since 2h] [--json]`',
                  'Review friction across all ensembles or for one ID. Open ensembles without a conductor appear first, with the number of members still present and the time since the conductor left, when known. The report omits their unread conductor mentions. It also shows command failures and repeated failures by caller, current startup dialogs, tasks returned at least twice, mentions and deliveries pending at least 30 minutes, open ensembles missing scope, and ensembles whose conductor the scribe reminded to hand research to a member (counted separately for many project file reads and for long work without an `ens` command). It also prints the number of tasks accepted under two minutes after the done post with no reviewer or look member in between. A Pace and reads section repeats the Pace line of `ens status` for each open ensemble (or the one given with `-e`) and lists how many times each member ran `ens read` and how many of those reads found nothing new. The report follows `ENSEMBLE_LANG`, then `LC_ALL` or `LANG`. With `-e`, it follows that ensemble’s language. JSON keys are the same in both languages. Routine wait timeouts and signal-stopped `wait --follow` runs are omitted. Caption refusals appear under failed commands with the rule names. Each directory gets one row for distinct ensembles that started within an hour of another start, with the count, first and last start times, and IDs. Reusing or reopening an ensemble keeps its original start time and ID. `--since` limits events to the specified period. Current issues can still appear for older open ensembles. Without hc, the report skips startup dialogs and says so. A Post length and attachments section shows, for each ensemble, the number of delivery posts, their median and 90th percentile length, the share over the 1200-character limit, how often the reminder fired, the attachments written, and how many of them someone other than the author read with `ens show --attach`.'),
              zh=('`ens survey [-e ID] [--since 2h] [--json]`',
                  '查看全部合奏或指定一场的卡点。没有指挥的开放合奏列在最前面，显示还有几位成员在场，以及指挥已离场多久（如果能查到）。这些合奏的未读指挥点名会略过。报告还列出命令失败、同一调用者的反复失败、当前启动对话框、退回至少两次的任务、至少 30 分钟未读的点名和未处理的交付、仍在进行但缺少范围记录的合奏，以及场记提醒过指挥把调查交给成员的合奏（读了很多项目文件、很久没跑 `ens` 命令，分开计数）。报告还会列出完成帖发出后不满两分钟就验收、其间没有审阅成员或只读成员看过的任务个数。「节奏和读帖」一节对每场进行中的合奏（或 `-e` 指定的那场）给出和 `ens status` 相同的节奏一行，并列出每位成员运行 `ens read` 的次数和其中没读到新东西的次数。报告语言依次参考 `ENSEMBLE_LANG`、`LC_ALL` 和 `LANG`。指定 `-e` 时使用该场合奏的语言。两种语言的 JSON 键相同。正常等待超时和因信号结束的 `wait --follow` 会略过。文案被拒会在命令失败中列出检查规则名称。同一目录下，与另一场开场相隔一小时以内的合奏合并为一行，列出场数、最早和最晚的开场时间及合奏 ID。复用或重开沿用原来的开场时间和 ID。`--since` 只统计指定时段内发生的事件。更早开始且仍在进行的合奏也可能列出当前的卡点。hc 不可用时会跳过启动对话框并说明。 「帖子长度和附件」一节按合奏列出：交付帖条数、长度中位数和 90% 分位、超过 1200 字的比例、提醒了几次、写了几个附件，以及其中几个被发帖人以外的人用 `ens show --attach` 读过。'))
    reference(s, 'everyday', 210,
              en=('`ens survey --pending`',
                  'List the same pending items as All ensembles in JSON, across all open local ensembles. Use without `-e` or `--since`.'),
              zh=('`ens survey --pending`',
                  '以 JSON 列出本机所有进行中合奏的待处理项，和「全部合奏」一致。不可与 `-e` 或 `--since` 同用。'))
    s.add_argument("--pending", action="store_true", help=msg("survey_pending_help"))
    s.add_argument("--since", type=duration, metavar=msg("survey_duration_arg"), help=msg("survey_since_help"))
    s.add_argument("--json", action="store_true", help=msg("survey_json_help"))

    s = command("tasks", cmd_tasks, msg("tasks"))
    reference(s, 'everyday', 230,
              en=('`ens tasks`',
                  'The task list.'),
              zh=('`ens tasks`',
                  '任务清单。'))

    s = command("tickets", cmd_tickets, msg("tickets_help"))
    reference(s, 'everyday', 235,
              en=('`ens tickets [--all]`',
                  "Read-only. When the ensemble's directory uses a ticket system that ens has an adapter for, list the tickets that tasks are linked to: each ticket's state, the tasks working on it and where the two disagree: a disagreement is listed only where it contradicts a decision ens has on record (what it wrote, or what you kept or set); where nothing is on record, a neutral note says so and names the `ens ticket` command that records one, and the scribe does not remind. `--all` also lists unfinished tickets no task is linked to. The first line names the system; without one it says none was detected. See \"Ticket systems\"."),
              zh=('`ens tickets [--all]`',
                  '只读。合奏目录用的是 ens 有适配器的工单系统时，列出任务关联的工单：每张票的状态、在做它的任务，以及两边不一致的地方：只有和 ens 记下的决定（ens 写过的，或指挥保持、改过的）矛盾才算不一致；没有记下任何决定时，只在说明里写一条中性提示和能记下决定的 `ens ticket` 命令，场记不提醒。`--all` 也列出没有任务关联、还没结的票。第一行写是哪个系统；没检测到就说没有。见「工单系统」。'))
    s.add_argument("--all", action="store_true", help=msg("tickets_all_help"))

    s = command("ticket", cmd_ticket, msg("ticket_set_help"))
    reference(s, 'everyday', 237,
              en=('`ens ticket ID=STATE [ID=STATE ...] ["reason" \\| --reason TEXT] [--assignee NAME] [--user-accepted SOURCE]`',
                  "Conductor only, in a project with a ticket system: set the state of one or more tickets with one reason, outside `ens accept`, `ens return` and `ens drop`, for example to correct a wrong write, to reopen a ticket, or to close tickets the user approved. A ticket no task is linked to may be set too. Every pair is checked before any file is written; `--user-accepted SOURCE` (`said:N`, `Q-N` or `reply:ID`: where the user said it; ens quotes the words, typed words and a bare \"continue\" or \"ok\" are refused) is recorded only when a state needs it; when none does, the command says so and records nothing. ens writes in the ensemble's directory, where the project's own board reads the files, so it shows at once. A state the ticket already has is accepted too: ens writes nothing and records the decision (\"open is right\"). `--assignee NAME` also sets the ticket's Assignee, where its record type has one; `--assignee \"\"` removes it. The state must be one the ticket's record type allows (a state that needs the user's acceptance, such as done, also needs `--user-accepted SOURCE`). ens writes it into the ticket file, updates its record of what it wrote on every linked task so no later repair puts the old state back, keeps the reason so the scribe does not flag the ticket, and posts one line on the board. Wherever a command takes a ticket (`--ticket`, `--ticket-despite`, `--ticket-state`, `--ticket-keep`, `ens ticket`, `ens ask --ticket`), the full id, a unique file name (`014-scale`), a unique leading number (`014`, only when no other record has it) or a path is accepted; a name that matches several records is refused with their full ids to copy, and one that matches none with the records whose names are similar (the same leading number and a similar name, or a small typo), or with \"no record named X\" when none is. Output and board lines always print the full id. A ticket and its state are one word (`T-1=done`); `ens ticket T-1 done` is refused with the corrected command. When the project's system also keeps Specs and Maps as records, `ens ticket` can set those too, by folder name (`03-main`) or path, with their own states; it refuses `done` while a child record still advances or cannot be read, and needs `--user-accepted SOURCE` for it; a task cannot be linked to a Spec or Map. See \"Ticket systems\"."),
              zh=('`ens ticket 工单=状态 [工单=状态 ...] ["原因" \\| --reason 原因] [--assignee 名字] [--user-accepted 出处]`',
                  '只有指挥能用，项目有工单系统时：在 `ens accept`、`ens return`、`ens drop` 之外改一张或几张工单的状态（共用一个原因），例如改正写错的状态、重新打开一张票、关掉用户批准关闭的票。没有任务关联的票也能改。每一对都先检查，通过了才写文件；`--user-accepted 出处`（`said:N`、`Q-N` 或 `reply:ID`：用户在哪里说的；原话由 ens 引用，直接打的字和「继续」「好」这类单个词会被拒绝）只在有一对状态需要它时记下；都不需要时，命令会说明，不记原话。ens 写在合奏所在的目录里，项目的看板读的就是这里，所以马上显示。票已经是这个状态时也接受：不写文件，只记下这个决定（「open 就是对的」）。`--assignee 名字` 同时设这张票的 Assignee（这类记录有这个字段时）；`--assignee ""` 删掉它。状态必须是这类记录允许的（done 这类要用户验收的状态还要带 `--user-accepted 出处`）。ens 把它写进票文件，同步更新每个关联任务上「ens 写过什么」的记录，免得之后的修复把旧状态写回去；原因记下来，场记不再为这张票提醒；看板上发一行。凡是命令里要写工单的地方（`--ticket`、`--ticket-despite`、`--ticket-state`、`--ticket-keep`、`ens ticket`、`ens ask --ticket`），都可以写完整工单号、唯一的文件名（`014-scale`）、唯一的开头编号（`014`，没有别的记录也用这个编号时才行）或路径；名字对上好几条记录时拒绝并列出它们的完整工单号供复制；一条也对不上时，列出名字相近的记录（开头编号相同且名字相近，或只差个别字母），没有相近的就直接说「没有名为 X 的记录」。输出和看板上写的永远是完整工单号。工单和状态连着写成 `T-1=done`；写成两个词（`ens ticket T-1 done`）会被拒绝，并给出改好的命令。工单系统也把 Spec、Map 当记录时，`ens ticket` 也能改它们，写文件夹名（`03-main`）或路径即可，状态用它们自己的那一套；还有子记录在推进或读不出状态时拒绝写 `done`，写 `done` 要带 `--user-accepted 出处`；任务不能关联 Spec 或 Map。见「工单系统」。'))
    s.add_argument("words", nargs="*", metavar=msg("ticket_words_arg"), help=msg("ticket_set_words_help"))
    s.add_argument("--reason", metavar=msg("ticket_reason_arg"), help=msg("ticket_reason_help"))
    s.add_argument("--assignee", metavar=msg("name"), help=msg("ticket_assignee_help"))
    s.add_argument("--user-accepted", metavar=msg("user_words_arg"), help=msg("user_accepted_help"))
    s.formatter_class = argparse.RawDescriptionHelpFormatter  # keeps the example lines apart
    s.epilog = msg("ticket_examples")

    s = command("wait", cmd_wait, msg("wait_help"))
    reference(s, 'everyday', 110,
              en=('`ens wait [--timeout SEC]`',
                  'Block until someone mentions you, print a notice, exit. Costs no tokens.'),
              zh=('`ens wait [--timeout 秒]`',
                  '阻塞到有人点了自己的名，打印通知后退出。不耗 token。'))
    reference(s, 'advanced', 500,
              en=('`ens wait --follow`',
                  'Keep running and print one line per batch of mentions (for agents that can run a background task).'),
              zh=('`ens wait --follow`',
                  '持续运行，每来一批点名打印一行（给能运行后台任务的 agent 用）。'))
    reference(s, 'advanced', 510,
              en=('`ens wait --done -e <id>`',
                  'For an onlooker: wait until the conductor posts the closing `[done]`.'),
              zh=('`ens wait --done -e <编号>`',
                  '给旁观者：等到指挥发出收尾的 `[done]`。'))
    s.add_argument("--timeout", type=float, metavar=msg("seconds_arg"), help=msg("timeout_help"))
    s.add_argument("--follow", action="store_true", help=msg("follow_help"))
    s.add_argument("--done", action="store_true", help=msg("done_help"))

    s = command("board", cmd_board, msg("board_help"))
    reference(s, 'everyday', 240,
              en=('`ens board [--once]`',
                  'Live read-only board in this terminal; `q` or Ctrl-C quits.'),
              zh=('`ens board [--once]`',
                  '在当前终端显示实时的只读看板；按 `q` 或 Ctrl-C 退出。'))
    s.add_argument("--once", action="store_true", help=msg("once_help"))

    s = command("accept", cmd_accept, msg("accept_help"))
    reference(s, 'everyday', 120,
              en=('`ens accept E-n`',
                  'Conductor only: accept a reported task. `--opened "<what you ran or looked at, and what you saw>"` is recorded in the acceptance post, so the user can read it on the board and in `ens show E-n`; it is accepted for any acceptance and must be at least 12 characters and more than a repeat of the task id or `done`. If the task\'s done post is under 120 seconds old (`ENSEMBLE_FAST_ACCEPT_SECONDS` changes this) and no reviewer or look member has posted on the task since, `--opened` is required: without it the command refuses, accepts nothing and says so. For a task with nothing to see, hear or use, write `--opened "nothing to open: <why>"`. The usage journal records `fast_accept` and `opened`, and `ens survey` prints how many such acceptances it found, with and without `--opened`. When no deliverable is recorded, or 10 or more tasks were accepted since it was, the output adds a line asking the conductor to record where the result is now with `ens deliverable`. If the task\'s latest `[done]` post lists unverified items (`ens post --unverified`), or has no list but its text says something was not verified (phrases such as 未验证, 未核实, 没有在真机, "not verified", "untested", "could not check"; the command prints the sentences it found), every item needs one decision or the command refuses, accepts nothing and prints the items with the lines to copy: `--item-verified N="what you opened or ran now, and what you saw"` (at least 12 characters, as for `--opened`), `--item-send N=E-n` (a task that will verify it; it must exist and not be this one), `--item-task N="who verifies what"` (creates that task in the same command, with this text as its title; at least 8 characters), `--item-left N="what to do; pass: what a pass looks like"` (a check of what is delivered now that only the user can do; a part starting `open:` says what to open, needed when no way to open the result is recorded with `ens deliverable` and the steps name no URL, file or build; without steps and a pass the command refuses with an example), or `--item-later N="..."` (a suggestion or follow-up, at least 8 characters: kept under `suggestions` in the deliverable state, shown as one folded line in the board\'s result block and in `ens unverified`, never counted as waiting for the user). An `--item-left` note that reads like a suggestion (paid data, ads, retention, other markets, finding other people, "after the user picks", "once it is built", "if needed" and the like) is refused and pointed to `--item-later`, and so is a note that only tells the user something, such as 请用户知悉, 告知用户, 仅供参考, "please note", "for the user\'s information" or "the user has been informed". Items sent to a task and items left for the user are written in the acceptance post and kept in the deliverable state with their owner (the task, or the user): the board shows the user\'s as one line, "N items for you to check yourself", under "Waiting for you", with the checks behind it (what to open, what to do, what a pass looks like, and the buttons described under `ens unverified`), and the result block and `ens deliverable` show all of them until they are closed. An item that repeats one still open (the same text or the same note once release numbers such as 1203-14 and ids such as E-12 are left out, or naming its U-n) is merged into that one, the new task noted, instead of getting a new number; the acceptance post says so. Kept items close themselves, with a note in the acceptance post: an item sent to a task, once that task is accepted; an item about a defect, once a task is accepted whose brief came later and names its U-n or quotes its error (such as `x is not defined`). `--item-later` is for optional ideas only: a note that is a check of the delivered work (a real device, a real person, the live site) or names what the conductor does next is refused with the words found, and pointed to `--item-left` (steps and a pass) or `--item-task` and `--item-send`; an `--item-left` note that only asks the user to confirm or decide something is refused and pointed to `ens ask`. `--item-later` that waits for the user to decide (拍板, "waits for the user", asks the user to confirm) is refused as a decision unless it names an open question (a board `Q-n`, or the id of a question waiting in the ticket system), so ask with `ens ask` first; a note that names the conductor\'s own next step is refused even then. `--item-send` refuses a task no member has taken, which has no brief. When the task an item was sent to is accepted and its done post lists the item again, the item takes the owner chosen for the new listing instead of closing with the task; items its done post does not list close as before. A suggestion that repeats a kept one, or differs by a word or two, is merged into it; suggestions of one kind (a check on a real phone, by ear, on a narrow screen, a paid ad test) are folded into the earliest, and a suggestion that is the conductor\'s own next step, not on the live site or a real device, leaves the list once a later task is accepted. A check left for the user with no pass condition that is about a release older than the latest two, and one that asks the user to decide, leave the user\'s list (kept in history, closed "replaced by release X"; decisions are posted to the conductor to ask). Items left for the user that are one kind of check (a real iPhone, a real Android phone, a person listening, a side-by-side with the original game, other players, long play, refreshing to the latest release; found from words in the item and its note, and not for an item that waits for a decision first) are folded: items of that kind from a later acceptance replace the older ones, which move to the closed list marked `replaced`, so the board and `ens unverified` show the steps of the latest release only. A defect someone saw is not an unverified item: when the done post, or a post by another member on the task after it, reports one (declared with `ens post --defect`, or, for a post without that list, a line with phrases such as "is not defined", "TypeError", FAIL, 报错, 白屏, 阻断, 不通过 or "3 项失败", not right after a word that says none such as "0", "no" or 无, not right after 不是, \"not a\" or \"isn\'t a\", not in the description of a check or of what a command does on bad input, and not in a clause that says it was fixed), every defect needs one decision or the command refuses and prints them as D1, D2...: `--defect-task N="what to fix and how to re-test"` (creates the fix task in the same command; `1,2=` makes one task for several), `--defect-send N=E-n` (an existing task that is not accepted or dropped), or `--defect-not N="why this is not a defect"` (at least 12 characters, for a line found by mistake). An unverified item that reads like a defect cannot be left for the user: `--item-send N=D1` sends it to the task made or named for defect 1. Created tasks are open; the output names them so you can `ens assign` them. A post that declared `--all-verified` needs nothing; a done post that declared nothing and has no such phrase is accepted with a note saying so. This works together with `--opened` and the ticket decisions, and one refusal lists both kinds of missing decisions. For a task linked to tickets, every linked ticket needs a decision: `--ticket-state ID=STATE` writes a state the ticket\'s record type allows (one that needs the user\'s acceptance, such as done, also needs `--user-accepted SOURCE`), and `--ticket-keep ID=REASON` leaves it as it is. Without a decision for each, the command refuses, accepts nothing and prints each ticket\'s current state with the lines to copy (see "Ticket systems").'),
              zh=('`ens accept E-n`',
                  '只有指挥能用：验收一个已报告完成的任务。`--opened "<你运行或打开了什么，看到了什么>"` 会写进验收帖，用户在看板和 `ens show E-n` 里都能读到；任何验收都可以带，至少 12 个字符，且不能只是任务编号或 `done`。如果完成帖发出不到 120 秒（可用 `ENSEMBLE_FAST_ACCEPT_SECONDS` 调整），且之后没有审阅成员或只读成员在该任务下发过帖，就必须带 `--opened`：不带则命令拒绝、不验收，并说明原因。任务没有什么要给用户看、听或使用的，就写 `--opened "nothing to open: <原因>"`。使用记录里会写 `fast_accept` 和 `opened`，`ens survey` 会列出这类验收的个数，并分开写了和没写 `--opened` 的。还没有成果条目，或记下之后又验收了 10 个以上的任务时，输出多一行，请指挥用 `ens deliverable` 说明成果现在在哪。任务最新的 `[done]` 帖列了未验证项（`ens post --unverified`），或者没有清单但正文里写了没验证的话（如「未验证」「未核实」「没有在真机」「not verified」「untested」「could not check」；命令会打印它找到的句子）时，每一项都要有一个决定，否则命令拒绝、不验收，并列出各项和可以直接复制的写法：`--item-verified N="我现在打开或运行了什么、看到了什么"`（至少 12 个字符，要求同 `--opened`）、`--item-send N=E-n`（交给一个会去验证它的任务，该任务要存在且不是本任务）、`--item-task N="谁去验证什么"`（在同一条命令里新建这个任务，这段话就是标题；至少 8 个字符）、`--item-left N="做什么；通过：看到什么算通过"`（对现在交付的东西、只有用户能做的检查；以「打开：」开头的一段写打开什么，成果没用 `ens deliverable` 记打开方式、步骤里也没有网址、文件或版本时必须写；没写步骤和通过标准时命令拒绝并给一个例子），或 `--item-later N="…"`（建议或以后的事，至少 8 个字符：记在成果状态的 `suggestions` 里，看板成果块里收成一行，`ens unverified` 里也列出，不算等用户处理）。读起来是建议的 `--item-left`（买数据、投广告、留存、别的市场、找别人试、「用户选定后」「做出来后」「如需」这类）会被拒绝并请你改用 `--item-later`；只是告诉用户一声的说明，如「请用户知悉」「告知用户」「仅供参考」「please note」「for the user\'s information」「the user has been informed」，同样拒绝。交给任务的项和留给用户的项都写进验收帖，连同负责的一方（任务或用户）记在成果状态里：看板在「等你处理的事」里把用户的项显示成一行「N 项要你亲自验证」，点开是每项的检查（打开什么、做什么、看到什么算通过，以及 `ens unverified` 里说的按钮）；成果块和 `ens deliverable` 显示全部，直到关掉。和一项还开着的项重复（去掉 1203-14 这类版本号和 E-12 这类编号后文字或说明相同，或写了它的 U-n）时，并进那一项、记下这次的任务，不另编号，验收帖里写明。留着的项会自己关掉，验收帖里写明原因：交给任务的项，在那个任务验收时；关于缺陷的项，在之后有任务验收、且它的任务说明写了这一项的 U-n 或引用了它的报错（如 `x is not defined`）时。`--item-later` 只给可选的想法：写的是对现在交付的东西的检查（真机、真人、线上站点）或指挥自己接下来要做的事，会被拒绝并列出找到的词，请改用 `--item-left`（写步骤和通过标准）或 `--item-task`、`--item-send`；`--item-left` 里只是请用户确认或决定某件事的，也被拒绝并请改用 `ens ask`。等用户拍板的 `--item-later`（拍板、「等用户」、请用户确认）除非写明一个还没答的问题（看板的 `Q-n`，或工单系统里等回答的问题编号）就会被当成决定拒绝，请先用 `ens ask` 问；写的是指挥自己接下来要做的事，即使这样也拒绝。`--item-send` 不接收没有成员领走、没有任务说明的任务。交给某个任务的项，那个任务验收时它的完成帖又列了这一项，这一项改成新列时选的负责方，不随任务关掉；完成帖没再列的项照旧关掉。和已记的建议重复、或只差一两个字的建议，并进那一条；同一类的建议（真机检查、用耳朵听、窄屏、买量测试）并进最早的那条，指挥自己接下来要做的步骤（不是线上站点或真机上的）在之后又有任务验收后，离开建议列表。留给用户、没有通过标准、写的是比最新两个版本更老版本的检查，以及要用户做决定的项，会离开用户的清单（记入历史，标「已由版本 X 取代」；决定会点名转给指挥去问用户）。留给用户、属于同一类检查的项（真机 iPhone、真机 Android、真人听声音、和原作对照、别的玩家试玩、长时间游玩、刷新到最新版本；按项和说明里的词判断，要等用户先做决定的项不算）会合并：之后验收留下的同类项取代较旧的，旧项移进已关闭的清单、标为 `replaced`，所以看板和 `ens unverified` 每类只显示最新版本的步骤。发现的缺陷不是未验证项：完成帖，或之后别的成员在这个任务下的帖子报了缺陷（用 `ens post --defect` 声明的；没有这个清单的帖子，看正文里有没有「is not defined」「TypeError」「FAIL」「报错」「白屏」「阻断」「不通过」「3 项失败」这类话，紧跟在「0」「无」「no」这类表示没有的词后面的不算，「不是」「并非」这类词后面的不算，描述检查怎么判断或命令遇到错误输入怎么办的话也不算，说已修复的那一句也不算）时，每个缺陷都要有一个决定，否则命令拒绝，并把它们列成 D1、D2……：`--defect-task N="修什么、怎么复测"`（在同一条命令里新建修复任务；`1,2=` 一个任务修几个）、`--defect-send N=E-n`（交给一个没验收、没作废的已有任务）、`--defect-not N="为什么不是缺陷"`（至少 12 个字符，给找错了的句子）。读起来是缺陷的未验证项也不能留给用户：`--item-send N=D1` 交给为缺陷 1 建或指定的任务。新建的任务是 open 状态，输出会写出编号，方便你 `ens assign`。帖子声明了 `--all-verified` 就什么都不用做；完成帖没声明、正文也没有这类话时照常验收，并多一行说明没声明。这些和 `--opened`、工单决定可以一起写，一次拒绝同时列出两类缺的决定。任务关联了工单时，每张关联的票都要指挥决定：`--ticket-state 工单=状态` 写这类记录允许的状态（done 这类要用户验收的状态还要带 `--user-accepted 出处`），`--ticket-keep 工单=原因` 保持原状。有一张没决定，命令就拒绝、不验收，并列出每张票现在的状态和可以直接复制的写法（见「工单系统」）。'))
    s.add_argument("task")
    s.add_argument("--opened", help=msg("opened_help"))
    s.add_argument("--item-verified", action="append", metavar=msg("item_pair_arg"), help=msg("item_verified_help"))
    s.add_argument("--item-send", action="append", metavar=msg("item_pair_arg"), help=msg("item_send_help"))
    s.add_argument("--item-left", action="append", metavar=msg("item_pair_arg"), help=msg("item_left_help"))
    s.add_argument("--item-later", action="append", metavar=msg("item_pair_arg"), help=msg("item_later_help"))
    s.add_argument("--item-task", action="append", metavar=msg("item_pair_arg"), help=msg("item_task_help"))
    s.add_argument("--defect-task", action="append", metavar=msg("item_pair_arg"), help=msg("defect_task_help"))
    s.add_argument("--defect-send", action="append", metavar=msg("item_pair_arg"), help=msg("defect_send_help"))
    s.add_argument("--defect-not", action="append", metavar=msg("item_pair_arg"), help=msg("defect_not_help"))
    _ticket_state_options(s, user=True)

    s = command("unverified", cmd_unverified, msg("unverified_help"))
    reference(s, 'everyday', 125,
              en=('`ens unverified [U-n]... [--task E-n] ["evidence"] [--user [--problem TEXT] [--all]]`',
                  'List the unverified items kept open when accepting (see `ens accept`): the checks left for the user with what to open, what to do and what a pass looks like, then the others, each with who it waits for (the user, a task, or nobody for items kept before owners were recorded) and the later tasks that reported it again; or, as the conductor, close items with what you opened or ran and saw (at least 12 characters, written last): name one or several (`U-1 U-4` or `U-1,U-4`), or add `--task E-n` for every open item that task left. One post records them all. The open items show in the board\'s result block, in `ens deliverable` and in a shift handover until they are closed. Every 10 minutes the scribe does the same closing and folding as `ens accept` for items kept before (an older ens, or a task accepted without it) and posts what changed, mentioning no one. The suggestions kept with `--item-later` (or moved there because they read like one) are listed last. `--user` is for the board\'s buttons, run by the user: `ens unverified U-n --user` closes a check as checked by the user ("Looked, fine"), `--user --problem "<what the user saw>"` closes it too and posts the words to the conductor as a mention so it makes a fix task ("Something is wrong"), and `ens unverified --all --user` closes every check left for the user and records "none of these need checking" as the user\'s decision in `ens said`. A second click on an item already closed by the user does nothing; `--user` from a member\'s or the conductor\'s terminal is refused.'),
              zh=('`ens unverified [U-n]... [--task E-n] ["证据"] [--user [--problem 文字] [--all]]`',
                  '列出验收时留着的未验证项：先是留给用户的检查，写打开什么、做什么、看到什么算通过，再是其他项，每项写明在等谁（用户、某个任务；记录负责方之前留下的旧项写「没人负责」），以及之后又报了它的任务；指挥也可以关掉项，写明打开或运行了什么、看到了什么（至少 12 个字符，放在最后）：写一项或几项（`U-1 U-4` 或 `U-1,U-4`），或加 `--task E-n` 关掉这个任务留下的全部项，一条帖子记下全部。留着的项显示在看板的成果里、`ens deliverable` 里和换班交接里，直到关掉。场记每 10 分钟对之前留下的项（旧版 ens 留下的，或验收时没处理到的）做和 `ens accept` 一样的自动关闭与合并，有变化就发一帖说明，不点任何人的名。用 `--item-later` 记下的建议（以及读起来像建议、被挪过去的旧项）列在最后。`--user` 是看板上的按钮用的，由用户点：`ens unverified U-n --user` 把一项记成用户验证过并关掉（「看过，没问题」），`--user --problem "<用户看到了什么>"` 同样关掉，并把这段话点名转给指挥，由它建修复任务（「有问题」），`ens unverified --all --user` 关掉全部留给用户的检查，把「这些都不用验证了」记成用户的决定，`ens said` 里能看到。用户已经关掉的项再点一次什么都不做；从成员或指挥的终端用 `--user` 会被拒绝。'))
    s.add_argument("items", nargs="*", metavar=msg("unverified_close_arg"))
    s.add_argument("--task", metavar="E-n", help=msg("unverified_task_help"))
    s.add_argument("--user", action="store_true", help=msg("unverified_user_help"))
    s.add_argument("--problem", metavar=msg("item_arg"), help=msg("unverified_problem_help"))
    s.add_argument("--all", action="store_true", help=msg("unverified_all_help"))

    s = command("return", cmd_return, msg("return_help"))
    reference(s, 'everyday', 130,
              en=('`ens return E-n [--attach FILE] [reason]`',
                  'Conductor only: send a reported task back, mentioning its owner. If the conductor already posted to that owner on the task in the last 60 seconds, the command still works and adds a line saying a return right after a post costs the member an extra turn. `--attach` works as in `ens post`. A linked ticket in review moves back to in progress; one already finished makes the command refuse unless `--ticket-state` or `--ticket-keep` says what to do (see "Ticket systems").'),
              zh=('`ens return E-n [--attach 文件] [reason]`',
                  '只有指挥能用：打回一个已报告完成的任务，并点负责人的名。如果指挥 60 秒内刚在该任务上给负责人发过帖，命令照常执行，并多给一行，说明发帖后马上打回会让成员白多跑一轮。 `--attach` 用法同 `ens post`。关联的票在等验收时改回进行中；已经完成时拒绝，除非用 `--ticket-state` 或 `--ticket-keep` 说明怎么处理（见「工单系统」）。'))
    s.add_argument("task")
    s.add_argument("reason", nargs="?", help=msg("reason_help"))
    s.add_argument("--attach", action="append", metavar=msg("file_arg"), help=msg("attach_help"))
    _ticket_state_options(s)

    s = command("drop", cmd_drop, msg("drop_help"))
    reference(s, 'everyday', 140,
              en=('`ens drop E-n [reason]`',
                  'Conductor only: cancel a task that is no longer needed. Its state becomes `dropped`; the board does not count it in the progress total and it does not show as "not started". Its owner, if still present, is mentioned and told to stop. A task that is already accepted cannot be dropped. While a linked ticket is in progress and no other task works on it, the command refuses unless `--ticket-state` or `--ticket-keep` says what to do (see "Ticket systems").'),
              zh=('`ens drop E-n [reason]`',
                  '只有指挥能用：作废一个不再需要的任务。它的状态变成 `dropped`，看板的进度总数不算它，也不算在「还没人接」里；负责人还在场时会被点名，让它停手。已经接受的任务不能作废。关联的票还在进行中、又没有别的任务在做它时拒绝，除非用 `--ticket-state` 或 `--ticket-keep` 说明怎么处理（见「工单系统」）。'))
    s.add_argument("task", metavar="E-n")
    s.add_argument("reason", nargs="?", help=msg("drop_reason_help"))
    _ticket_state_options(s)

    s = sub.add_parser("stats", help=msg("stats_help"), description=msg("stats_help"))
    reference(s, 'advanced', 370,
              en=('`ens stats [--bin TOKENS]`',
                  'Show, from the delivery records in the state folder, how many deliveries and how many returns each program and model had at each conversation length (bucket width `--bin`, default 100000), and suggest a first line when returns clearly pile up. A reference only; `ens` never changes a line by itself. Works without an ensemble (see "Long conversations").'),
              zh=('`ens stats [--bin TOKEN数]`',
                  '按状态目录里的交付记录，列出每种程序和模型在每个对话长度档上的交付次数和打回次数（档宽 `--bin`，默认 100000），打回明显集中在某一档时给出第一道线的建议值。只是参考，`ens` 永远不自己改线。不需要有合奏（见「对话太长怎么办」）。'))
    s.add_argument("--bin", type=int, metavar=msg("tokens_arg"), help=msg("stats_bin_help"))
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("limits", help=msg("limits_help"), description=msg("limits_help"))
    reference(s, 'advanced', 360,
              en=('`ens limits`',
                  'Show the two conversation-length reminder lines for each program and model, where each comes from (built-in base value, your `context-limits.json`, or `ENSEMBLE_CONTEXT_LIMIT`) and when it last changed. Works without an ensemble (see "Long conversations").'),
              zh=('`ens limits`',
                  '列出每种程序和模型现在的两道对话长度提醒线、每条线从哪来（内置基础值、你的 `context-limits.json`、`ENSEMBLE_CONTEXT_LIMIT`）和最后一次变化的时间。不需要有合奏（见「对话太长怎么办」）。'))
    s.set_defaults(func=cmd_limits)

    s = command("land", cmd_land, msg("land_help"))
    reference(s, 'advanced', 460,
              en=('`ens land name... [--at commit] [--check "cmd"] [--check-twice]`',
                  "Conductor only: rebase a worktree member's branch if needed, check, fast-forward it in, and check again when the base moved during the check. Several names land in order, each on top of the previous one; a member that conflicts or fails the check is skipped and told to rebase. With `--at`, or when the member has uncommitted changes or committed past its latest checkpoint, it lands up to that commit from a temporary worktree while the member keeps working."),
              zh=('`ens land name... [--at 提交] [--check "命令"] [--check-twice]`',
                  '只有指挥能用：必要时先变基，在成员工作区检查，快进合入；检查期间基准分支前进过时合入后再检查一次。写几个名字时按顺序合入，每位都在前一位之上；冲突或检查失败的那位跳过，并点名让它变基。给了 `--at`，或成员有未提交的改动、在最近一次 checkpoint 之后又提交过时，在临时工作区里合入到那个提交为止，成员可以接着干活。'))
    s.add_argument("name", nargs="+")
    s.add_argument("--check", help=msg("land_check_help"))
    s.add_argument("--at", metavar=msg("commit_arg"), help=msg("land_at_help"))
    s.add_argument("--check-twice", action="store_true", help=msg("land_twice_help"))

    s = command("dismiss", cmd_dismiss, msg("dismiss_help"))
    reference(s, 'everyday', 150,
              en=('`ens dismiss name [--force]`',
                  "End a member's terminal."),
              zh=('`ens dismiss name [--force]`',
                  '结束一位成员的终端。'))
    s.add_argument("name")
    s.add_argument("--force", action="store_true", help=msg("dismiss_force_help"))

    s = command("refresh", cmd_refresh, msg("refresh_help"))
    reference(s, 'everyday', 160,
              en=('`ens refresh [--note "…" \\| --no-note] [--agent A [--model M] [--effort E]] [--user -e <ID>]`',
                  "Replace the conductor's conversation in its own terminal without changing ensemble, for example when it has grown long. The conductor passes `--note` (or `--no-note`) as with `ens new --fresh`. You can trigger it from a terminal outside the ensemble with `--user -e <ID>`. When the conductor's turn has ended, the scribe sends `/clear` (Claude Code, agy) or `/new` (Codex, pi, grok) and a first message that tells the new conversation to run `ens guide` and `ens status --carry-over`. That message also hands over the handoff note the conductor registered, with how long before the shift it was written, or says that none was recorded; `--no-note` only means the shift does not wait for a new note. In a conductor terminal opened from the board's start screen, `ens conduct` stays in the terminal as the program's parent: there `--agent` switches the next shift to another program, and a program without such a command, or one where the command did not work, is ended and started again in the same terminal. If the new program exits right away, the old one comes back, on its old conversation when its id is known. When nothing can be done, nothing changes and the board says what you can do instead."),
              zh=('`ens refresh [--note "…" \\| --no-note] [--agent A [--model M] [--effort E]] [--user -e <编号>]`',
                  '不换合奏，在指挥自己的终端里给它换一段新对话，比如对话已经太长时。指挥要像 `ens new --fresh` 一样给 `--note`（或 `--no-note`）。你也可以在合奏外的终端用 `--user -e <编号>` 触发。指挥这一回合结束后，场记发 `/clear`（Claude Code、agy）或 `/new`（Codex、pi、grok），再发第一条消息，让新对话运行 `ens guide` 和 `ens status --carry-over`；这条消息还会交出指挥已登记的交接说明和它是换班前多久写的，没有登记过就明说没有（`--no-note` 只表示不等新的说明）。从看板开始页开的指挥终端里，`ens conduct` 留在终端里当指挥程序的父进程：这时 `--agent` 能让下一班换成别的程序；没有这类命令的程序、或命令没生效时，ens 结束它，在同一个终端里重新启动。新程序一启动就退出时，ens 把原来的程序接回来，知道原对话编号时接回原对话。换不了时什么都不改，看板上写明你可以怎么做。'))
    s.add_argument("--user", action="store_true", help=msg("refresh_user_help"))
    s.add_argument("--note", help=msg("new_note_help"))
    s.add_argument("--no-note", action="store_true", help=msg("no_note_help"))
    s.add_argument("--agent", choices=sorted(agents.PRESETS), help=msg("refresh_agent_help"))
    s.add_argument("--model", help=msg("refresh_model_help"))
    s.add_argument("--effort", help=msg("refresh_effort_help"))
    s = command("end", cmd_end, msg("end_help"))
    reference(s, 'everyday', 170,
              en=('`ens end [--dismiss-all] [--user -e <ID>]`',
                  'End the ensemble and stop delivery. Use `--dismiss-all` to dismiss every member first. If a member cannot be dismissed, for example because their worktree has uncommitted work, the command stops and the ensemble stays open. Run `--user -e <ID>` yourself from a terminal outside the ensemble to record that you ended it.'),
              zh=('`ens end [--dismiss-all] [--user -e <编号>]`',
                  '结束这场合奏，停止投递。加 `--dismiss-all` 会先让全部成员离场。如果有成员无法离场，例如独立工作区里有没提交的改动，命令会停下，合奏保持开放。要亲自结束，请在合奏之外的终端运行带 `--user -e <编号>` 的命令，看板会记录是用户结束的。'))
    s.add_argument("--user", action="store_true", help=msg("end_user_help"))
    s.add_argument("--dismiss-all", action="store_true", help=msg("dismiss_all_help"))
    s = command("deliver", cmd_deliver, msg("deliver_help"))
    reference(s, 'advanced', 520,
              en=('`ens deliver [--restart]`',
                  'Run the delivery process in the foreground. `ens new` already starts it. With `--restart`: stop this ensemble\'s running delivery process and start a new one in the background, then print the old and the new process ID. It only looks at the process ID in `delivery.pid`, and only stops it after checking that the process really is `ens deliver`. A running delivery process keeps the code it started with; it hands over to a newly installed build by itself within a few minutes (see "Update and remove"). Use `--restart` when `ens status` says the delivery process runs an older build, or when it is stuck.'),
              zh=('`ens deliver [--restart]`',
                  '在前台运行投递进程。`ens new` 已经会启动它。加 `--restart` 则：结束这场合奏正在运行的投递进程，在后台起一个新的，并打印旧、新进程号。它只看 `delivery.pid` 里的进程号，并且先核对那个进程确实是 `ens deliver` 才会结束它。正在运行的投递进程用的是它启动时的代码；装了新版本后，它会在几分钟内自己交给新版本（见「更新和卸载」）。`ens status` 说投递进程跑的是旧版本，或者它卡住时，用 `--restart`。'))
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


def _default_language() -> str:
    """Output language when the command names none: ENSEMBLE_LANG, then the language set for new
    ensembles (ens settings --default), then the system language."""
    if os.environ.get("ENSEMBLE_LANG", "").strip():
        return environment_language()
    try:
        return settings.option(None, "lang") or environment_language()
    except EnsembleError:
        return environment_language()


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
        with using_language(getattr(args, "lang", None) or _default_language()):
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
