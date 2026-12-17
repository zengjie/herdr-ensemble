"""在指挥自己的终端里给它换一段新对话：ens new --fresh 换合奏时，和 ens refresh 不换合奏时共用。

做法（2026-12-17 在真实终端里实测过）：等指挥这一回合结束，从不带
HC_TERMINAL_ID 的进程（Hc 本来就去掉它）往它的终端发 claude 的 /clear 或 codex 的 /new；codex 在
Git 工作区里会先问新对话在哪里运行，默认项就是当前工作区，按一次回车。随后发第一条消息，告诉新对话
它是哪场合奏的指挥、先运行 ens guide 和 ens status --carry-over。

请求记在 ensemble.json 的 conductor_reset 里，由这场合奏的投递进程执行：
{"terminal", "app", "turn", "working", "state": pending|sent|done|failed|cancelled, "requested", "sent_at", "reason",
"shift"}。shift 为真时换成功算下一班（ens.ops.next_shift）。
"""
from __future__ import annotations

import time

from . import ops
from .hc import CONDUCTOR_LABEL, Hc, HcError
from .messages import agent_msg, msg, using_language
from .store import CONDUCTOR, Ensemble

# status.app → 原地换新对话的斜杠命令。没有列出的程序不换，保留原对话。
RESET_COMMANDS = {"claude-code": "/clear", "claude": "/clear", "codex": "/new"}
CODEX_PICKER = "Where should the new conversation run?"
SETTLE_SECONDS = 2.0
CONFIRM_SECONDS = 90.0
NOTE_TEMPLATE = agent_msg("refresh_note_template")


def reset_command(app: str | None) -> str | None:
    return RESET_COMMANDS.get(app or "")


def request(e: Ensemble, terminal: str, hc: Hc, *, shift: bool = True) -> str | None:
    """排上一次换对话。排上返回 None；这个终端的程序不支持时返回程序名（或 unknown），什么都不记。

    shift: 换成功时算这场合奏的下一班（ens refresh）；ens new --fresh 开的新对话就是新合奏的第 1 班，传 False。"""
    info = hc.get(terminal) or {}
    status = info.get("status") or {}
    app = status.get("app")
    if not reset_command(app):
        return app or "unknown"
    with e.lock():
        meta = e.meta()
        meta["conductor_reset"] = {"terminal": terminal, "app": app, "turn": info.get("turn"),
                                   "working": status.get("state") == "working", "state": "pending",
                                   "requested": time.time(), "shift": shift}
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
    from . import tickets

    text = agent_msg("refresh_first_message", e.id, meta.get("title", ""))
    section = tickets.guidance_for(e)
    return text + "\n\n" + section if section else text


def _new_shift(e: Ensemble) -> None:
    """The new conversation started: it is the next conductor shift."""
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        meta = e.meta()
        ops.next_shift(e, e.members(), meta, "shift_refresh")
        e.save_meta(meta)


def _fail(e: Ensemble, record: dict, reason: str) -> None:
    if _update(e, record, state="failed", reason=reason) is None:
        return
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        ops._append(e, e.members(), msg("scribe"), msg("refresh_failed", record["terminal"], reason, e.id),
                    kind="conductor_reset_failed", notify=[])


def step(e: Ensemble, hc: Hc, conductor: str, info: dict | None, now: float | None = None,
         sleep=time.sleep) -> str | None:
    """投递进程每轮查指挥时调用一次。返回这一步做了什么（测试和日志用）。"""
    now = time.time() if now is None else now
    record = e.meta().get("conductor_reset")
    if not record or record.get("state") not in ("pending", "sent"):
        return None
    terminal = record["terminal"]
    # 只往这场合奏自己的指挥终端打字：名册、投递进程看着的终端、终端标签三者都得对上。
    if e.meta().get("ended") or e.members()[CONDUCTOR]["terminal"] != terminal or conductor != terminal:
        _update(e, record, state="cancelled", reason="conductor terminal changed")
        return "cancelled"
    if not info or info.get("state") != "live" or (info.get("labels") or {}).get(CONDUCTOR_LABEL) != e.id:
        return None  # 终端不在了由指挥离场的检查处理；标签对不上时先不打字，等标签修好
    status = (info.get("status") or {}).get("state")
    turn = info.get("turn")
    if record["state"] == "sent":
        if status == "working" or (turn is not None and record.get("sent_turn") is not None and turn > record["sent_turn"]):
            if _update(e, record, state="done", done_at=now) is not None and record.get("shift"):
                _new_shift(e)
            return "done"
        if now - record.get("sent_at", now) > CONFIRM_SECONDS:
            _fail(e, record, msg("refresh_no_start"))
            return "failed"
        return None
    # pending：等指挥这一回合结束。请求时它在工作，就要等到回合数变了；不在工作（用户从外面触发）就不用等。
    if status not in ("idle", "done"):
        return None
    if record.get("working") and turn == record.get("turn"):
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
        _fail(e, record, err.kind)
        return "failed"
    if result.get("started"):
        if _update(e, record, state="done", sent_at=now, done_at=now) is not None and record.get("shift"):
            _new_shift(e)
        return "done"
    _update(e, record, state="sent", sent_at=now, sent_turn=after.get("turn"))
    return "sent"


def status_line(e: Ensemble) -> str | None:
    record = e.meta().get("conductor_reset")
    if not record:
        return None
    state = record.get("state")
    if state in ("pending", "sent"):
        return msg("refresh_status_waiting", record["terminal"])
    if state == "failed":
        return msg("refresh_status_failed", record["terminal"], record.get("reason", "-"))
    return None
