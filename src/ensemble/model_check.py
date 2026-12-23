"""场记的巡查：agent 的模型请求连续失败，或一次请求没有任何进展。

起因（12-19，survey-2026-12-19-225927.md 第 1 条）：这台机器 11:09 到 22:29 的 DNS 解析不了，三位指挥和一位成员
停了 4.5 到 11.5 小时，场记只在 58 分钟后报过一次未读点名，没有任何一处告诉用户原因。只读不写：不往 agent
的终端里打字、不按键，只读它们自己留下的记录，发现后在看板上说一次。

三种信号，每位在场的 agent（指挥和成员）各查一遍：
1. Claude、Codex 的对话记录最后一条是 API 报错（Claude：isApiErrorMessage 为真的那条，文字是
   "API Error: Can't reach the API server ... (ENOTFOUND)"）。程序报错后就停下等人，记录不再增长。
2. agy 的日志 log/cli-<时间>.log 里最后一次模型请求的结果是失败（machine_generate.go 的 "attempt N failed"），
   后面没有成功的（streamGenerateContent 那一行带 ResponseID）。agy 失败后第一小时内重试 4 次，之后每小时一次，
   所以日志会安静很久，终端却一直显示 working。
3. 终端显示在工作，轮次数和对话文件都没变（没有错误可读时的兜底：12-19 成员 gates 一次请求 11 小时 35 分
   没有回来，终端上 turn 0）。

多久算：报错类 ERROR_AFTER = 300 秒。依据：agy 日志在第一次失败后约 30 秒写出 4 次失败，Claude 的报错记录就是
回合的最后一条，几分钟已经足够区分「刚好断了一下」和「没人管就不会好」；agy 失败后下一次重试在约一小时后，
等一小时才报就太晚。没有进展类 STUCK_AFTER = 1800 秒：这一类读不到错误，长时间的工具调用（构建、测试）也会让
对话文件不动，所以放宽到 30 分钟，措辞写成「没有进展」而不是「失败」。

状态记在 model-check.json：
    {"at": 时间, "failing": [{"name", "terminal", "kind", "cause", "cause_text": {"zh","en"}, "since"}],
     "track": {名字: {"terminal", "marker", "same_since", "clear": 连续没看到问题的次数}},
     "posted": [已经发过帖的名字], "logs": {终端: agy 日志路径}}
failing 只列已经超过时间的；看板读它，在「等你处理的事」里画一行（几位同时失败也只一行）。
failing 里出现新的名字时发一条帖子（不点名，只给用户看），全部恢复时再发一条。连续 CLEAR_CHECKS 次查不到问题才算恢复，
避免在失败和成功交替时一会儿出一会儿没。
"""
from __future__ import annotations

import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .messages import agent_msg, msg, using_language
from .store import CONDUCTOR, Ensemble

FILE = "model-check.json"
CHECK = 60.0          # 巡查间隔，环境变量 ENSEMBLE_MODEL_CHECK
ERROR_AFTER = 300.0   # 报错类信号持续多久才报，环境变量 ENSEMBLE_MODEL_CHECK_AFTER
STUCK_AFTER = 1800.0  # 没有进展类，环境变量 ENSEMBLE_MODEL_CHECK_STUCK_AFTER
CLEAR_CHECKS = 2
TAIL = 1_000_000      # 日志和对话记录只读最后这么多字节
IDLE_AFTER = 1800.0   # agy 最后一次请求失败但终端不在工作：失败过去这么久就不再算
# agy 最后一次失败离现在不到这么久时，它还在快速重试（间隔几秒到半分钟，一次请求最多卡 5 分钟才算失败），
# 下一次请求的结果马上就会写进日志，探测主机连得上也不撤那一行。12-21 08:55 令牌刷新成功、主机连得上，
# 请求却到 08:59:09 还在失败，08:59:52 才成功。超过这么久就是 agy 进了每小时一次的慢重试，靠探测撤。
AGY_QUICK_RETRY = 600.0


# 恢复探测：只查模型服务的主机名解析得了、TLS 握手握得上，不发任何带凭据的请求。主机按 agent 种类定；
# agy 的两台来自 12-21 的巡查（模型请求走 daily-cloudcode-pa，登录令牌刷新走 oauth2）。
PROBE_HOSTS = {
    "claude": ("api.anthropic.com",),
    "codex": ("api.openai.com",),
    "agy": ("daily-cloudcode-pa.googleapis.com", "oauth2.googleapis.com"),
}
PROBE_TIMEOUT = 5.0


def probe_host(host: str, timeout: float = PROBE_TIMEOUT) -> bool:
    """这台主机现在解析得了、443 端口握得上 TLS。名字解析没有超时参数，所以放进线程里等 timeout 秒。"""
    result: list[bool] = []

    def run() -> None:
        try:
            with socket.create_connection((host, 443), timeout=timeout) as raw:
                with ssl.create_default_context().wrap_socket(raw, server_hostname=host):
                    result.append(True)
        except (OSError, ssl.SSLError, ValueError):
            result.append(False)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout + 1)
    return bool(result and result[0])


def reachable(agent: str | None) -> bool:
    """这种 agent 的模型主机现在都连得上。不认识的种类当作连不上（不去猜主机）。"""
    hosts = PROBE_HOSTS.get(agent or "")
    return bool(hosts) and all(probe_host(h) for h in hosts)


def _seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def interval() -> float:
    return _seconds("ENSEMBLE_MODEL_CHECK", CHECK)


def error_after() -> float:
    return _seconds("ENSEMBLE_MODEL_CHECK_AFTER", ERROR_AFTER)


def stuck_after() -> float:
    return _seconds("ENSEMBLE_MODEL_CHECK_STUCK_AFTER", STUCK_AFTER)


CAUSES = (
    ("dns", re.compile(r"no such host|ENOTFOUND|EAI_AGAIN|check your internet or DNS|Temporary failure in name resolution", re.I)),
    ("timeout", re.compile(r"timed out|timeout|TLS handshake|ETIMEDOUT|deadline exceeded", re.I)),
    ("reset", re.compile(r"connection (?:refused|reset)|ECONNREFUSED|ECONNRESET|unexpected EOF|broken pipe|stream disconnected", re.I)),
)


def cause_of(text: str) -> str:
    for code, pattern in CAUSES:
        if pattern.search(text):
            return code
    return "other"


def _tail(path: Path) -> str | None:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TAIL))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return None


def _iso(stamp: str) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (ValueError, AttributeError):
        return None


def _last_entry(text: str, kinds: tuple[str, ...]) -> dict | None:
    """记录最后一条类型在 kinds 里的 JSON 行。"""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") in kinds:
            return entry
    return None


def claude_error(path: Path) -> tuple[float, str] | None:
    """Claude 对话记录的最后一条是 API 报错：返回（报错时间，报错文字）。"""
    text = _tail(path)
    entry = _last_entry(text, ("assistant", "user")) if text else None
    if not entry or not entry.get("isApiErrorMessage"):
        return None
    content = (entry.get("message") or {}).get("content")
    words = " ".join(part.get("text", "") for part in content if isinstance(part, dict)) if isinstance(content, list) \
        else str(content or "")
    stamp = _iso(entry.get("timestamp") or "")
    return (stamp, words) if stamp is not None else None


def codex_error(path: Path) -> tuple[float, str] | None:
    """Codex 的会话记录最后一条是错误事件。事件名没有在真实报错里见过（本机 12-19 没有 Codex 报错），
    按 Codex 记录里的 event_msg 的 error、stream_error 写；见到真实记录后核对。"""
    text = _tail(path)
    entry = None
    for line in reversed((text or "").splitlines()):
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and candidate.get("type") in ("event_msg", "response_item", "error"):
            entry = candidate
            break
    payload = (entry or {}).get("payload") or {}
    if not entry or (payload.get("type") or entry.get("type")) not in ("error", "stream_error"):
        return None
    stamp = _iso(entry.get("timestamp") or "")
    return (stamp, str(payload.get("message") or entry.get("message") or "")) if stamp is not None else None


GLOG = re.compile(r"^([IWEF])(\d{2})(\d{2}) (\d{2}):(\d{2}):(\d{2})\.\d+\s+\d+\s+(\S+?)\]\s(.*)$")


def _glog_time(match: re.Match, now: float) -> float:
    month, day, hour, minute, second = (int(match.group(i)) for i in range(2, 7))
    year = time.localtime(now).tm_year
    stamp = time.mktime((year, month, day, hour, minute, second, 0, 0, -1))
    return stamp if stamp <= now + 86400 else time.mktime((year - 1, month, day, hour, minute, second, 0, 0, -1))


def agy_failure(text: str, now: float) -> tuple[float, float, str] | None:
    """agy 日志里最后一次模型请求的结果是失败：返回（这一串失败的第一次时间，最后一次时间，最后一次的原因）。
    成功的标志只有一种：streamGenerateContent 那一行带 ResponseID（一次模型请求成功）。
    browser.go 的 "token refreshed" 不算：12-21 08:55:28 令牌刷新成功，08:59:09 请求还在失败（第 6 次），
    08:59:52 才第一次成功。令牌刷新只说明登录主机连得上；网络回来但 agy 在慢重试时，靠 reachable() 探测撤。"""
    first = last = reason = None
    for line in text.splitlines():
        match = GLOG.match(line)
        if not match:
            continue
        source, body = match.group(7), match.group(8)
        if source.startswith("http_helpers.go") and "streamGenerateContent" in body and "ResponseID" in body:
            first = last = reason = None
        elif source.startswith("machine_generate.go") and re.search(r"attempt \d+ failed", body):
            stamp = _glog_time(match, now)
            first = stamp if first is None else first
            last, reason = stamp, body
    return (first, last, reason) if first is not None else None


_LOG_RE = re.compile(r"^n(.*/antigravity-cli/log/cli-[^/]+\.log)$", re.M)


def agy_log(pid) -> Path | None:
    """这个 agy 进程自己打开着的日志（lsof 看；/clear 换对话不换日志）。找不到返回 None。"""
    from . import agents

    root = agents.agent_pid(pid, "agy") or pid
    try:
        out = subprocess.run(["lsof", "-p", str(int(root)), "-Fn"], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL).stdout
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    logs = [Path(p) for p in _LOG_RE.findall(out) if os.path.isfile(p)]
    return max(logs, key=lambda p: p.stat().st_mtime, default=None)


def _marker(path: Path | None, info: dict | None) -> list | None:
    """终端有没有动静：轮次数加对话文件的大小和修改时间（agy 的 .db 还要看 -wal）。"""
    if path is None:
        return None
    try:
        files = [path, Path(f"{path}-wal")] if path.suffix == ".db" else [path]
        stats = [os.stat(p) for p in files if os.path.exists(p)]
    except OSError:
        return None
    if not stats:
        return None
    return [(info or {}).get("turn"), sum(s.st_size for s in stats), int(max(s.st_mtime for s in stats))]


def cause_text(code: str, minutes: int | None = None, prefix: str = "model_cause_") -> dict:
    texts = {}
    for lang in ("zh", "en"):
        with using_language(lang):
            texts[lang] = str(msg(f"{prefix}{code}", minutes))
    return texts


def _inspect(e: Ensemble, name: str, m: dict, agent: str | None, info: dict | None, session: str | None,
             logs: dict, now: float, waiting: bool) -> dict | None:
    """这位 agent 现在有没有问题。返回 {"kind", "cause", "since", "marker"} 或 None。"""
    status = ((info or {}).get("status") or {}).get("state")
    path = Path(session) if session and os.path.isfile(session) else None
    if agent == "claude" and path and (found := claude_error(path)):
        return {"kind": "error", "cause": cause_of(found[1]), "since": found[0]}
    if agent == "codex" and path and (found := codex_error(path)):
        return {"kind": "error", "cause": cause_of(found[1]), "since": found[0]}
    if agent == "agy":
        terminal = m.get("terminal")
        log = Path(logs[terminal]) if logs.get(terminal) and os.path.isfile(logs[terminal]) else None
        if log is None and (pid := ((info or {}).get("foreground") or {}).get("pid")):
            log = agy_log(pid)
            if log:
                logs[terminal] = str(log)
        text = _tail(log) if log else None
        found = agy_failure(text, now) if text else None
        if found and (status == "working" or now - found[1] < IDLE_AFTER):
            return {"kind": "error", "cause": cause_of(found[2]), "since": found[0], "last": found[1]}
    if status == "working" and not waiting:
        return {"kind": "stuck", "cause": "stuck", "since": None, "marker": _marker(path, info)}
    return None


def step(previous: dict, seen: dict, now: float, recovered: frozenset | set = frozenset()) -> tuple[dict, list[dict]]:
    """把这一轮每位 agent 的观察并进记录。seen 是 {名字: {"terminal", "problem": _inspect 的结果或 None}}。
    返回（新的 track，现在该报的 failing 列表）。已经报过的 agent，要连续 CLEAR_CHECKS 次查不到问题才撤掉；
    recovered 里的名字是探测已经确认网络通了的，直接撤掉，不等下一轮。"""
    track, failing = {}, []
    for name, one in seen.items():
        if name in recovered:
            continue
        old = previous.get(name) or {}
        if old.get("terminal") != one["terminal"]:
            old = {}
        problem = one["problem"]
        base = {"terminal": one["terminal"], "kind": None, "cause": None, "since": None, "marker": None,
                "same_since": None, "clear": 0, "reported": False}
        if problem and problem["kind"] == "stuck":
            marker = problem.get("marker")
            same = marker is not None and marker == old.get("marker") and old.get("same_since") is not None
            since = old["same_since"] if same else now
            entry = {**base, "kind": "stuck", "cause": "stuck", "since": since, "marker": marker, "same_since": since}
            due = marker is not None and now - since >= stuck_after()
        elif problem:
            entry = {**base, "kind": "error", "cause": problem["cause"], "since": problem["since"]}
            due = now - problem["since"] >= error_after()
        else:
            entry, due = None, False
        if not due and old.get("reported") and int(old.get("clear") or 0) + 1 < CLEAR_CHECKS:
            # 报过的问题这一轮没有了（或只剩还没到时间的「没有进展」）：再看一轮才撤，免得时有时无
            entry = {**base, **{k: old.get(k) for k in ("kind", "cause", "since", "marker", "same_since")},
                     "clear": int(old.get("clear") or 0) + 1}
            due = True
        elif entry is None:
            continue
        entry["reported"] = due
        if due:
            failing.append({"name": name, "terminal": one["terminal"], "kind": entry["kind"], "cause": entry["cause"],
                            "since": entry["since"]})
        track[name] = entry
    return track, failing


def _clock(stamp: float) -> str:
    return time.strftime("%H:%M", time.localtime(stamp))


def post_text(failing: list[dict]) -> str:
    names = msg("separator").join(f["name"] for f in failing)
    since = _clock(min(f["since"] for f in failing))
    causes = {f["cause"] for f in failing}
    code = next(iter(causes)) if len(causes) == 1 else "mixed"
    return str(msg("model_failing_post", len(failing), names, since, msg(f"model_cause_{code}", None)))


def _recovered(seen: dict, failing: list[dict], now: float) -> set[str]:
    """正在报的「报错类」agent 里，模型主机现在连得上的。同一种 agent 只探测一次。
    agy 还在快速重试（最后一次失败不到 AGY_QUICK_RETRY 秒）时不探测：等它下一次请求的结果。"""
    answers: dict[str, bool] = {}
    out = set()
    for f in failing:
        agent = seen[f["name"]].get("agent")
        if f["kind"] != "error" or not agent:
            continue
        last = (seen[f["name"]].get("problem") or {}).get("last")
        if agent == "agy" and last is not None and now - last < AGY_QUICK_RETRY:
            continue
        if agent not in answers:
            answers[agent] = reachable(agent)
        if answers[agent]:
            out.add(f["name"])
    return out


def load(e: Ensemble) -> dict:
    data = e._read(FILE, {})
    return data if isinstance(data, dict) else {}


def failing_now(e: Ensemble, name: str, terminal: str | None) -> bool:
    """上一轮巡查看到这位 agent 的模型请求在失败（报错类，还没到报的时间也算）。
    delivery.check_conductor_work 用它：12-21 08:55 指挥的请求从 08:51 起一直失败，场记却提醒它「10 分钟没跑 ens 命令」。"""
    entry = (load(e).get("track") or {}).get(name) or {}
    return entry.get("kind") == "error" and entry.get("terminal") == terminal


def check(e: Ensemble, hc, now: float, conductor_info: dict | None = None, waiting: bool = False) -> dict | None:
    """投递进程每 interval() 秒调用一次。返回这次写下的记录（测试用）。

    waiting 为真时指挥正在前台 ens wait（它在等成员，终端一直显示 working，不算没有进展）。"""
    from . import context
    from .hc import HcError, matches_member

    if e.meta().get("ended"):
        return None
    members = e.members()
    entries = context.load(e)
    seen, logs = {}, dict(load(e).get("logs") or {})
    notified = {n: v for n, v in (load(e).get("notified") or {}).items() if n in members}
    # 探测确认网络通了而撤掉的失败：{名字: {"since", "last"}}。同一串失败没有新的失败行之前不再报，
    # 免得在工作中的 agy（日志停在旧的失败上，等下一次慢重试）每分钟撤一次、报一次。
    probed = {n: v for n, v in (load(e).get("probed") or {}).items() if n in members}
    for name, m in members.items():
        if m.get("dismissed") or not m.get("terminal"):
            continue
        try:
            info = conductor_info if name == CONDUCTOR and conductor_info is not None else hc.get(m["terminal"])
        except HcError:
            continue
        if not info or info.get("state") != "live":
            continue
        if name != CONDUCTOR and not matches_member(info, e.id, name, m):
            continue
        entry = entries.get("conductor") if name == CONDUCTOR else (entries.get("members") or {}).get(name)
        entry = entry if entry and entry.get("terminal") == m["terminal"] else {}
        agent = entry.get("agent") if name == CONDUCTOR else m.get("agent")
        if name == CONDUCTOR and not agent:
            agent = context.conductor_program(info)
        problem = _inspect(e, name, m, agent, info, entry.get("path"), logs, now, waiting and name == CONDUCTOR)
        if problem and problem["kind"] == "error" and (notified.get(name) or {}).get("since") == problem["since"]:
            problem = None  # 这次报错已经通知过它网络回来了，它还没动：不再报
        elif problem and problem["kind"] == "error" and (old := probed.get(name)) \
                and old.get("since") == problem["since"] and old.get("last") == problem.get("last"):
            problem = None  # 探测说网络通了，之后没有新的失败
        seen[name] = {"terminal": m["terminal"], "problem": problem, "agent": agent,
                      "idle": ((info or {}).get("status") or {}).get("state") != "working"}
    previous = load(e)
    # 网络探测放在锁外面：它最多等几秒
    track, failing = step(previous.get("track") or {}, seen, now)
    recovered = _recovered(seen, failing, now) if failing else set()
    with e.lock(), using_language(e.meta().get("lang", "zh")):
        current = load(e)
        track, failing = step(current.get("track") or {}, seen, now, recovered)
        for name in recovered:
            problem = seen[name]["problem"]
            if problem:
                probed[name] = {"since": problem["since"], "last": problem.get("last")}
            if problem and seen[name]["idle"] and name in members and not members[name].get("dismissed"):
                # 最后一轮以模型报错结束、之后一直没动：走正常投递（点名帖）告诉它网络回来了，每次恢复一条
                from . import ops

                ops._append(e, e.members(), msg("scribe"), agent_msg("model_back_notice", name, _clock(now)),
                            kind="model_back", notify=[name], agents=[name])
                notified[name] = {"since": problem["since"], "at": now}
        posted = [n for n in current.get("posted") or [] if n in {f["name"] for f in failing}]
        new = [f for f in failing if f["name"] not in posted]
        if failing and new:
            from . import ops

            ops._append(e, e.members(), msg("scribe"), post_text(failing), kind="model_failing", notify=[],
                        agents=[f["name"] for f in failing])
            posted = [f["name"] for f in failing]
        elif not failing and current.get("posted"):
            from . import ops

            key = "model_network_back_post" if recovered else "model_recovered_post"
            ops._append(e, e.members(), msg("scribe"), str(msg(key, _clock(now))), kind="model_recovered", notify=[])
            posted = []
        rows = [{**f, "cause_text": cause_text(f["cause"], (minutes := round(stuck_after() / 60) if f["kind"] == "stuck" else None)),
                 "short": cause_text(f["cause"], minutes, "model_short_")} for f in failing]
        data = {"at": now, "failing": rows, "track": track, "posted": posted, "logs": logs, "notified": notified,
                "probed": probed}
        if {k: v for k, v in current.items() if k != "at"} != {k: v for k, v in data.items() if k != "at"} \
                or now - float(current.get("at") or 0) > 3600:
            e._write(FILE, data)
        return data
