"""在指挥自己的终端里给它换一段新对话：ens new --fresh 换合奏时，和 ens refresh 不换合奏时共用。

两种办法（record 的 method）：
- clear：程序有已知的原地换对话命令（RESET_COMMANDS）时，往终端里打这条命令。下面「做法」一段。
- relaunch：结束终端里的程序，在同一个终端里起一个新的（ens.relaunch）。没有原地命令、原地命令没成功、
  或下一班换成别的程序时用。只有终端是新版 ens conduct 开的（它留在终端里当程序的父进程）才做得到。

做法（2026-12-17 在真实终端里实测过）：等指挥这一回合结束，从不带
HC_TERMINAL_ID 的进程（Hc 本来就去掉它）往它的终端发 claude 的 /clear 或 codex 的 /new；codex 在
Git 工作区里会先问新对话在哪里运行，默认项就是当前工作区，按一次回车。随后发第一条消息，告诉新对话
它是哪场合奏的指挥、先运行 ens guide 和 ens status --carry-over。

请求记在 ensemble.json 的 conductor_reset 里，由这场合奏的投递进程执行：
{"terminal", "app", "turn", "working", "method": clear|relaunch, "agent", "model", "effort",
"state": pending|sent|go|stopping|launched|done|failed|cancelled, "requested", "sent_at", "reason", "shift"}。
clear 走 pending → sent → done；relaunch 走 pending → go → stopping → launched → done，stopping 和 launched
由 ens conduct 写。shift 为真时换成功算下一班（ens.ops.next_shift）。没换成时班数、名册里的指挥程序都不动。
"""
from __future__ import annotations

import re
import time

from . import ops
from .hc import CONDUCTOR_LABEL, Hc, HcError
from .messages import agent_msg, msg, using_language
from .store import CONDUCTOR, Ensemble

# status.app → 原地换新对话的斜杠命令。agy、pi、grok 是 2026-12-17 在真实终端里实测的。
# 没有列出的程序只能 relaunch。
RESET_COMMANDS = {"claude-code": "/clear", "claude": "/clear", "codex": "/new", "antigravity": "/clear",
                  "pi": "/new", "grok": "/new"}
CODEX_PICKER = "Where should the new conversation run?"
SETTLE_SECONDS = 2.0
CONFIRM_SECONDS = 90.0
PICKUP_SECONDS = 30.0  # ens conduct 每秒看一次请求；这么久没接手就算没换成，什么都没动
NOTE_TEMPLATE = agent_msg("refresh_note_template")


def reset_command(app: str | None) -> str | None:
    return RESET_COMMANDS.get(app or "")


def request(e: Ensemble, terminal: str, hc: Hc, *, shift: bool = True, agent: str | None = None,
            model: str | None = None, effort: str | None = None, can_relaunch: bool = True,
            auto: dict | None = None) -> str | None:
    """排上一次换对话。排上返回 None；换不了时返回一句话（为什么、用户可以怎么做），什么都不记。

    shift: 换成功时算这场合奏的下一班（ens refresh）；ens new --fresh 开的新对话就是新合奏的第 1 班，传 False。
    agent、model、effort：下一班换成这个程序（或同一程序的别的模型、强度），只能 relaunch。
    can_relaunch：ens new --fresh 传 False。终端里的 ens conduct 看着的是旧合奏，新合奏的请求它看不到。
    auto：场记的自动换班（autoshift.py）记下的到线比例和交接说明的情况；带着它时，换班帖写成自动换班的那一句，
    没换成时这里不发帖，由 autoshift 决定重试还是告诉用户。"""
    from . import context, relaunch

    info = hc.get(terminal) or {}
    status = info.get("status") or {}
    app = status.get("app")
    current = context.conductor_program(info)
    wrapper = relaunch.alive(e, terminal) if can_relaunch else None
    switch = bool(agent and (agent != current or model or effort)) or bool(not agent and (model or effort))
    if switch:
        if not wrapper:
            return msg("refresh_switch_old", terminal)
        if not agent:
            agent = wrapper.get("agent") or current
        # 程序没装、模型和强度不能一起给等，在这里就报错，什么都不记
        from . import agents

        agents.command_line(agent, model=model, effort=effort, state_dir=str(e.path))
        method = "relaunch"
    elif reset_command(app):
        method, agent = "clear", None
    elif wrapper:
        method, agent = "relaunch", None
    else:
        return msg("refresh_unsupported", terminal, app or "unknown")
    from . import agyswarm

    # 旧对话是 agy swarm 的协调者时，换掉它 swarm 就没人协调了：先记下 swarm 的样子，第一条消息里交给新一班
    swarm = agyswarm.snapshot(e)
    with e.lock():
        meta = e.meta()
        meta["conductor_reset"] = {"terminal": terminal, "app": app, "turn": info.get("turn"),
                                   "working": not turn_over(status), "state": "pending",
                                   "requested": time.time(), "shift": shift, "method": method,
                                   "agent": agent, "model": model if agent else None, "effort": effort if agent else None,
                                   **({"auto": auto} if auto else {}), **({"swarm": swarm} if swarm else {})}
        e.save_meta(meta)
    return None


def _update(e: Ensemble, record: dict, **fields) -> dict | None:
    """只在记录还是同一次请求时改它，返回改后的记录。"""
    with e.lock():
        meta = e.meta()
        current = meta.get("conductor_reset")
        if not current or current.get("requested") != record.get("requested"):
            return None
        current.update(fields)
        e.save_meta(meta)
        return current


def first_message(e: Ensemble) -> str:
    meta = e.meta()
    from . import carryover, tickets

    from . import agyswarm

    # 先是交接说明之后用户做的决定（12-19 那次换班丢了用户的「暂不部署」），再是你是谁、交接说明在哪
    decided = carryover.decisions_lines(e, agent=True)
    text = ("\n".join(decided) + "\n\n" if decided else "") + agent_msg(
        "refresh_first_message", e.id, meta.get("title", ""), agent_msg("conductor_quick_rule")) + " " + carryover.handover_text(e)
    reset = meta.get("conductor_reset") or {}
    auto = reset.get("auto")
    if auto:
        text += " " + agent_msg("refresh_auto_why", auto.get("share") or "?")
    if swarm := agyswarm.handover_text(reset.get("swarm")):
        text += "\n\n" + swarm
    if flight := carryover.in_flight_text(e):
        text += "\n\n" + flight
    section = tickets.guidance_for(e)
    return text + "\n\n" + section if section else text


def _new_shift(e: Ensemble, record: dict) -> None:
    """The new conversation started: it is the next conductor shift, maybe on another program."""
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        meta = e.meta()
        members = e.members()
        why = "shift_refresh"
        if record.get("agent") and CONDUCTOR in members:
            members[CONDUCTOR].update(conductor_program=record["agent"], model=record.get("model"),
                                      effort=record.get("effort"))
            e.save_members(members)
            why = "shift_relaunch"
        if record.get("shift"):
            from . import autoshift

            ops.next_shift(e, members, meta, why, autoshift.shift_detail(record))
            e.save_meta(meta)


def _done(e: Ensemble, record: dict, now: float, **fields) -> bool:
    """Mark the request done, forget the old conversation's context numbers, count the shift."""
    from . import context

    if _update(e, record, state="done", done_at=now, **fields) is None:
        return False
    with e.lock():
        data = context.load(e)
        old = data.pop("conductor", None)
        if old is not None:  # 旧对话的会话文件还在，不清掉就一直读它
            context.save(e, data)
        if (old or {}).get("path"):  # 记下换下来的对话：它若带着 agy swarm，场记要能找到没人协调的成员
            meta = e.meta()
            past = [p for p in meta.get("past_conversations", []) if p != old["path"]]
            meta["past_conversations"] = [*past, old["path"]][-20:]
            e.save_meta(meta)
    _new_shift(e, record)
    return True


def _fail(e: Ensemble, record: dict, reason: str) -> None:
    if _update(e, record, state="failed", reason=reason) is None or record.get("auto"):
        return
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        ops._append(e, e.members(), msg("scribe"), msg("refresh_failed", record["terminal"], reason, e.id),
                    kind="conductor_reset_failed", notify=[])


def step(e: Ensemble, hc: Hc, conductor: str, info: dict | None, now: float | None = None,
         sleep=time.sleep) -> str | None:
    """投递进程每轮查指挥时调用一次。返回这一步做了什么（测试和日志用）。"""
    now = time.time() if now is None else now
    record = e.meta().get("conductor_reset")
    if not record or record.get("state") not in ("pending", "sent", "go", "stopping", "launched"):
        return None
    terminal = record["terminal"]
    # 只往这场合奏自己的指挥终端打字：名册、投递进程看着的终端、终端标签三者都得对上。
    if e.meta().get("ended") or e.members()[CONDUCTOR]["terminal"] != terminal or conductor != terminal:
        if record["state"] in ("pending", "sent", "go"):
            _update(e, record, state="cancelled", reason="conductor terminal changed")
            return "cancelled"
        return None
    if not info or info.get("state") != "live" or (info.get("labels") or {}).get(CONDUCTOR_LABEL) != e.id:
        return None  # 终端不在了由指挥离场的检查处理；标签对不上时先不打字，等标签修好
    if record.get("method") == "relaunch":
        return _step_relaunch(e, record, info, now)
    status = (info.get("status") or {}).get("state")
    turn = info.get("turn")
    if record["state"] == "sent":
        if status == "working" or (turn is not None and record.get("sent_turn") is not None and turn > record["sent_turn"]):
            _done(e, record, now)
            return "done"
        if now - record.get("sent_at", now) > CONFIRM_SECONDS:
            return _fail_or_relaunch(e, record, msg("refresh_no_start"), now)
        return None
    if not _turn_over(record, info):
        return None
    command = reset_command(record["app"])
    try:
        hc.send(terminal, command)
        if record["app"] == "codex":
            sleep(SETTLE_SECONDS)
            if CODEX_PICKER in hc.screen(terminal):
                hc.keys(terminal, ["enter"])
        sleep(SETTLE_SECONDS)
        after = hc.get(terminal) or {}
        result = hc.send(terminal, first_message(e)) or {}
    except HcError as err:
        return _fail_or_relaunch(e, record, err.kind, now)
    if result.get("started"):
        _done(e, record, now, sent_at=now)
        return "done"
    _update(e, record, state="sent", sent_at=now, sent_turn=after.get("turn"))
    return "sent"


# Claude Code 回合结束、只剩后台任务时，hc 报 working，msg 是后台任务的汇总。12-21 实测：
# 「1 shell still running」「1 monitor still running」
# 「1 shell, 1 monitor still running」。回合进行中 msg 是 claude 正在做的事，例如「Waiting 30 seconds in the foreground」。
BACKGROUND_ONLY = re.compile(r"^\d+ [a-z]+(?:, \d+ [a-z]+)* still running$")


def background_only(msg: object) -> bool:
    """msg 是 Claude Code 回合结束后的后台任务汇总（只剩后台 shell、Monitor 等在跑）。"""
    return bool(BACKGROUND_ONLY.match(str(msg or "").strip()))


def turn_over(status: dict | None) -> bool:
    """这一回合结束了：idle、done，或者 claude 回合已经结束、只是后台还有 shell 或 Monitor 在跑（hc 报 working，
    msg「1 shell still running」「1 monitor still running」）。指挥常把 ens wait 放在后台，12-18 真实终端里
    新一班一接手就这样；12-21 一个指挥的 Monitor 让自动换班多等了 15 分钟。"""
    status = status or {}
    if status.get("state") in ("idle", "done"):
        return True
    return status.get("state") == "working" and background_only(status.get("msg"))


def _turn_over(record: dict, info: dict) -> bool:
    """pending：等指挥这一回合结束。请求时它在工作，就要等到回合数变了；不在工作（用户从外面触发）就不用等。"""
    status = info.get("status") or {}
    if not turn_over(status):
        return False
    if status.get("state") == "working":  # 只剩后台 shell 或 Monitor：回合已经结束，但 hc 的回合数要等 shell 退出才变
        return True
    return not (record.get("working") and info.get("turn") == record.get("turn"))


def _fail_or_relaunch(e: Ensemble, record: dict, reason: str, now: float) -> str:
    """原地命令没成功：终端是新版 ens conduct 开的就改成重启程序，否则报告没换成。"""
    from . import relaunch

    if relaunch.alive(e, record["terminal"]):
        if _update(e, record, method="relaunch", state="go", go_at=now, fallback=reason, agent=None) is not None:
            return "go"
    _fail(e, record, reason)
    return "failed"


def _expected_app(record: dict) -> str | None:
    from .hc import _PRESET_APPS

    agent = record.get("agent")
    if agent is None:
        return _PRESET_APPS.get(record.get("app") or "")
    return agent if agent in _PRESET_APPS.values() else None


def _started(record: dict, info: dict) -> bool:
    """新程序起来了：hc 收到的状态是启动之后的，程序对得上，而且在干活（或停下来等用户点信任）。"""
    from .hc import _PRESET_APPS

    status = info.get("status") or {}
    if (info.get("status_ms") or 0) < record.get("launched_at", 0) * 1000:
        return False
    expected = _expected_app(record)
    if expected and _PRESET_APPS.get(status.get("app") or "") != expected:
        return False
    return status.get("state") in ("working", "blocked") or (
        status.get("state") == "done" and (info.get("turn") or 0) > (record.get("turn") or 0))


def _step_relaunch(e: Ensemble, record: dict, info: dict, now: float) -> str | None:
    from . import relaunch

    state = record["state"]
    if state == "pending":
        if not _turn_over(record, info):
            return None
        if not relaunch.alive(e, record["terminal"]):
            if _update(e, record, state="failed", reason=msg("relaunch_no_wrapper")) is not None:
                _report_failed(e, record, msg("relaunch_no_wrapper"))
            return "failed"
        _update(e, record, state="go", go_at=now, turn=info.get("turn"))
        return "go"
    if state == "go":
        if now - record.get("go_at", now) > PICKUP_SECONDS:
            if relaunch._transition(e, record.get("requested"), "go", state="failed",
                                    reason=msg("relaunch_no_wrapper")) is not None:
                _report_failed(e, record, msg("relaunch_no_wrapper"))
            return "failed"
        return None
    if state == "launched":
        if _started(record, info):
            _done(e, record, now)
            return "done"
        if now - record.get("launched_at", now) > CONFIRM_SECONDS:
            if relaunch._transition(e, record.get("requested"), "launched", state="failed",
                                    reason=msg("relaunch_no_status")) is not None and not record.get("auto"):
                with e.lock(), using_language(e.meta().get("lang", "zh")):
                    ops._append(e, e.members(), msg("scribe"),
                                msg("relaunch_unconfirmed", record["terminal"], e.id),
                                kind="conductor_reset_failed", notify=[])
            return "failed"
    return None


def _report_failed(e: Ensemble, record: dict, reason: str) -> None:
    if record.get("auto"):
        return  # autoshift 重试一次，再不成才告诉用户
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        ops._append(e, e.members(), msg("scribe"), msg("relaunch_failed_kept", record["terminal"], reason, e.id),
                    kind="conductor_reset_failed", notify=[])


def status_line(e: Ensemble) -> str | None:
    record = e.meta().get("conductor_reset")
    if not record:
        return None
    state = record.get("state")
    if state in ("pending", "sent", "go", "stopping", "launched"):
        return msg("refresh_status_waiting", record["terminal"])
    if state == "failed":
        return msg("refresh_status_failed", record["terminal"], record.get("reason", "-"))
    return None
