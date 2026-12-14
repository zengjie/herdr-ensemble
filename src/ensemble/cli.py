"""命令行入口：ensemble，短别名 ens。"""
from __future__ import annotations

import argparse
import os
import sys

from . import agents, ops, roles, store, waits  # context、limits、setup、stats 只有少数命令用，在那几条命令里才导入（连带的 sqlite3、uuid、dataclasses 不便宜）
from .messages import agent_msg, environment_language, language, msg, using_language
from .hc import Hc, HcError
from .store import CONDUCTOR, EnsembleError


PLAY_INSTRUMENTS = ("harp", "piano", "celesta", "musicbox", "vibes", "marimba", "guitar", "flute")


def _terminal() -> str | None:
    return os.environ.get("HC_TERMINAL_ID") or None


def _ensemble(args) -> store.Ensemble:
    e = store.find(args.ensemble or os.environ.get("ENSEMBLE_ID"), _terminal())
    language.set(e.meta().get("lang", "zh"))
    return e


def _text(value: str | None) -> str:
    """命令行上的文字；省略或写成 - 时从标准输入读。"""
    return sys.stdin.read() if value in (None, "-") else value


# 各个命令 -------------------------------------------------------------------


def _conductor_label(e: store.Ensemble, *, clear: bool = False) -> None:
    hc = Hc()
    terminal = e.members()[CONDUCTOR]["terminal"]
    key = "ensemble.conductor"
    try:
        if clear:
            info = hc.get(terminal)
            if info is None:
                print(msg("label_missing", terminal, key), file=sys.stderr)
                return
            if (info.get("labels") or {}).get(key) != e.id:
                return  # 同一终端可能已经开始了另一场合奏
        hc.label(terminal, key, "" if clear else e.id)
    except HcError as err:
        print(msg("label_error", terminal, key, err.message), file=sys.stderr)


def cmd_mod(args) -> int:
    from . import modinstall

    try:
        return modinstall.run(install=args.action == "install", force=args.force)
    except OSError as err:
        raise EnsembleError(msg("mod_error", err)) from err


def cmd_setup(args) -> int:
    from . import setup

    return setup.run(remove=args.remove, force=args.force, claude_guard=args.claude_guard,
                     codex_guard=args.codex_guard)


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
        from importlib.resources import files
        sys.stdout.write((files("ensemble") / "prompts" / "conductor.md").read_text(encoding="utf-8"))
        with using_language("en"):  # 说明是给 agent 看的，只有英文；接在后面的问题清单也用英文
            _preflight(_terminal(), stop=False)  # 放在最后：指挥读完说明，最后看到的就是这台机器上要先解决的事
    return 0


def _preflight(terminal: str | None, *, stop: bool) -> None:
    from . import preflight

    found = preflight.problems(terminal)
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


def cmd_new(args) -> int:
    term = _terminal()
    if not term:
        raise EnsembleError(msg("new_terminal"))
    _preflight(term, stop=True)  # 先查完再建目录、起投递进程，查不过就什么都不留下
    e = ops.create(args.title, term, os.path.realpath(os.getcwd()), args.check, trust_workspace=args.trust_workspace)
    _conductor_label(e)
    pid = None if os.environ.get("ENSEMBLE_NO_DELIVERY") else spawn_delivery(e)
    print(msg("created", args.title, e.id))
    print(msg("conductor_terminal", term, e.meta()['cwd']))
    print(msg("state_dir", e.path))
    print(msg("delivery", msg("pid") + str(pid) if pid else msg("not_started")))
    return 0


def spawn_delivery(e: store.Ensemble) -> int:
    """起投递进程。它脱离当前会话，调用它的命令结束后继续运行。"""
    import subprocess

    env = dict(os.environ)
    env.pop("HC_TERMINAL_ID", None)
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
    if notice:
        print(notice)
    return 0


def cmd_trust(args) -> int:
    e = _ensemble(args)
    if not args.user:
        raise EnsembleError(msg("trust_user", args.name))
    hc = Hc()
    print(ops.trust(e, hc, args.name, decline=args.no))
    member = e.members().get(args.name, {})
    if member.get("model_role"):
        notice = ops.startup_notice(e, hc, dict(member, name=args.name),
                                    float(os.environ.get("ENSEMBLE_TRUST_WAIT", "5")))
        if notice:
            print(notice)
    return 0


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
    p = ops.ask(e, args.text, args.option, args.task)
    print(msg("asked", p['q'], p['seq']))
    return 0


def cmd_answer(args) -> int:
    e = _ensemble(args)
    via = ops.who_is(e, _terminal()) if args.user else ops.require_member(e, _terminal())
    p = ops.answer(e, args.q, args.text, via)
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


def cmd_status(args) -> int:
    from . import context

    e = _ensemble(args)
    meta, members = e.meta(), e.members()
    hc = Hc()
    last_post, pending, warning, questions = waits.summary(e, members, args.all)
    print(msg("status_header", meta['title'], e.id, msg("ended_suffix") if meta.get('ended') else '', e.last_seq()))
    print(msg("questions_pending", questions))
    print(msg("trust_enabled" if meta.get("trust_workspace") else "trust_disabled"))
    pid = ops.delivery_pid(e)
    if not meta.get("ended"):
        print(msg("delivery", msg("running") + str(pid) if pid else msg("delivery_missing")))
    rows = [(msg("name"), msg("program"), msg("terminal"), msg("state"), msg("task"), msg("read_to"), msg("last_post"),
             msg("pending_replies"), msg("context"))]
    infos, states = {}, {}
    for name, m in members.items():
        if m["dismissed"] and not args.all:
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
    if warning:
        print(warning)
    for name, m in members.items():
        prompt = m.get("startup_prompt") or {}
        if prompt.get("kind") == "trust" and not m["dismissed"]:
            print(msg("status_trust", name, prompt.get("cwd") or "-"))
        if not m["dismissed"] and (error := ops.role_model_error(hc, dict(m, name=name), infos.get(name) or {})):
            print(error)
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
    result = wait.run(e, who, timeout=args.timeout, follow=args.follow, done=args.done)
    _remind(e, who)
    return result


def cmd_board(args) -> int:
    from . import board
    return board.run(_ensemble(args), Hc(), args.once)


def cmd_accept(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("accept_action"))
    t = ops.accept(e, args.task)
    print(msg("accepted", t['id']))
    return 0


def cmd_return(args) -> int:
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("return_action"))
    p = ops.return_task(e, args.task, _text(args.reason))
    told = msg("return_notified", p['seq'], p['mentions'][0]) if p["mentions"] else msg("return_absent", p['seq'])
    print(msg("returned", args.task, told))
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
    e = _ensemble(args)
    ops.require_conductor(e, _terminal(), msg("end_action"))
    present = [n for n, m in e.members().items() if n != CONDUCTOR and not m["dismissed"]]
    if present and not args.dismiss_all:
        raise EnsembleError(msg("end_members", msg("separator").join(present)))
    hc = Hc()
    for name in present:  # 带 --dismiss-all 时：逐位离场，任何一位失败（例如工作区里有没合入的改动）就停下，不结束合奏
        ops.dismiss(e, hc, name)
    ops.end(e)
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ens", description=msg("description"))
    p.add_argument("--version", action=_Version)
    sub = p.add_subparsers(dest="command", required=True, metavar=msg("command"))

    def command(name, func, help_):
        s = sub.add_parser(name, help=help_, description=help_)
        s.add_argument("-e", "--ensemble", metavar=msg("id"), help=msg("ensemble_help"))
        s.set_defaults(func=func)
        return s

    s = sub.add_parser("guide", help=msg("guide_help"))
    s.add_argument("role", nargs="?", choices=["conductor", "member"], default="conductor")
    s.set_defaults(func=cmd_guide)

    s = sub.add_parser("setup", help=msg("setup_help"), description=msg("setup_help"))
    s.add_argument("--remove", action="store_true", help=msg("setup_remove_help"))
    s.add_argument("--force", action="store_true", help=msg("setup_force_help"))
    s.add_argument("--claude-guard", action="store_true", help=msg("guard_setup", "Claude Code"))
    s.add_argument("--codex-guard", action="store_true", help=msg("guard_setup", "Codex"))
    s.set_defaults(func=cmd_setup)

    sub.add_parser("guard", help=msg("guard_help")).set_defaults(func=cmd_guard)
    command("allow-edit", cmd_allow_edit, msg("allow_help")).add_argument("file")

    s = sub.add_parser("mod", help=msg("mod_help"))
    s.set_defaults(func=cmd_mod, force=False)
    actions = s.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help=msg("mod_status_help"))
    install = actions.add_parser("install", help=msg("mod_install_help"))
    install.add_argument("--force", action="store_true", help=msg("mod_force_help"))

    s = command("new", cmd_new, msg("new_help"))
    s.add_argument("title")
    s.add_argument("--trust-workspace", action="store_true", help=msg("trust_workspace_help"))
    s.add_argument("--lang", choices=("zh", "en"), help=msg("lang_help"))
    s.add_argument("--check", help=msg("check_help"))

    s = command("task", cmd_task, msg("task_help"))
    s.add_argument("title")
    s.add_argument("--blocked-by", action="append", metavar="E-n")

    s = command("add", cmd_add, msg("add_help"))
    s.add_argument("name")
    s.add_argument("--agent", required=True, metavar=msg("agent"), help=msg("agent_help"))
    s.add_argument("--role", choices=roles.ROLES, help=msg("role_help"))
    s.add_argument("--model", help=msg("model_help"))
    s.add_argument("--effort", help=msg("effort_help"))
    s.add_argument("--workspace", default="inherit", help=msg("workspace_help"))
    s.add_argument("--task", metavar="E-n", help=msg("existing_task"))
    s.add_argument("brief", nargs="?", help=msg("brief_help"))

    s = command("trust", cmd_trust, msg("trust_help"))
    s.add_argument("name")
    s.add_argument("--user", action="store_true", help=msg("trust_user_help"))
    s.add_argument("--no", action="store_true", help=msg("trust_no_help"))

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
    s.add_argument("--user", action="store_true", help=msg("user_help"))

    s = command("questions", cmd_questions, msg("questions_help"))
    s.add_argument("--all", action="store_true", help=msg("all_questions"))

    s = command("read", cmd_read, msg("read_help"))
    s.add_argument("--since", type=int, metavar="N", help=msg("since_help"))
    s.add_argument("--task", metavar="E-n", help=msg("read_task_help"))

    s = command("status", cmd_status, msg("status_help"))
    s.add_argument("--all", action="store_true", help=msg("all_members"))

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
    s.add_argument("--dismiss-all", action="store_true", help=msg("dismiss_all_help"))
    s = command("deliver", cmd_deliver, msg("deliver_help"))
    s.add_argument("--restart", action="store_true", help=msg("deliver_restart_help"))
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        with using_language(getattr(args, "lang", None) or environment_language()):
            try:
                return args.func(args)
            except PermissionError as err:
                # 常见原因：agent 的沙箱（例如 codex 的 workspace-write）不让写 ens 的状态目录。
                raise EnsembleError(msg("state_not_writable", err.filename or err, store.state_root())) from err
    except (EnsembleError, HcError) as err:
        print(f"ens: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
