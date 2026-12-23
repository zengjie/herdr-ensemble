"""每位成员的对话有多长。只读会话文件，不调模型。

量的是「下一次请求会带上多少内容」：

    claude  会话文件里最后一条 assistant 消息的 usage：
            input_tokens + cache_read_input_tokens + cache_creation_input_tokens
    codex   rollout 文件里最后一个 token_count 事件的 last_token_usage.input_tokens
            （codex 的 input_tokens 已经包含缓存命中的部分）

    agy     conversations/<编号>.db（SQLite）里 gen_metadata 表最后一行的 protobuf：
            字段 1 里的字段 9 里的字段 10，它的字段 1 是已用 token 数，字段 4 是窗口大小
    pi      会话 jsonl 里最后一条带 usage 的 assistant 消息的 usage.totalTokens（总数为 0 的出错回复不算）
    grok    会话目录里 signals.json 的 contextTokensUsed

claude 刚压缩完、还没有新的 assistant 消息时，用压缩记录里的 postTokens。
别的程序（任意命令行启动的 agent）读不到，一律显示「-」，不报错。

上下文窗口（提醒线按它的比例算）从这里读：

    codex   最后一个 token_count 事件的 model_context_window
    agy     和已用 token 数在同一处（字段 4）
    grok    signals.json 的 contextWindowTokens
    pi      会话文件里没有窗口大小。窗口取自 pi 的 models.json（~/.pi/agent，或环境变量 PI_CODING_AGENT_DIR）里
            这个模型的 contextWindow；模型不在里面（pi 自带的服务商）时读不到，按默认规则就不提醒
    claude  会话文件里没有窗口大小，只有模型名（最后一条 assistant 消息的 model）。窗口大小取自
            Claude Code 自己缓存的模型目录 ~/.claude/cache/model-catalog/*-cc.json 里这个模型的
            runtime.max_input_tokens。这是 Claude Code 的内部缓存，不是公开接口；文件没有、
            模型不在目录里时窗口读不到，按默认规则就不提醒（不猜一个数字）。

提醒线怎么定、基础值是多少、来源是什么，都在 limits.py。这里只管量，以及「越过哪道线、该不该发」。

context.json（状态目录里，投递进程每个场记周期写一次，看板 mod 读它）：

    {"limit": 200000, "measured_at": "...",
     "members": {名字: {"tokens": 数字或 null, "calls": ..., "compactions": ..., "measured_at": "...",
                        "window": 窗口大小或 null, "limit": 这位成员的第一道线或 null, "limit2": 第二道线或 null,
                        "limit_source": "env"、"file" 或 "base"（线是谁定的）, "limit_specs": 两道线的写法,
                        以及内部用的 path、terminal、offset、recent、model、reminded、reminded2}},
     "conductor": {同上，多 agent、conductor_first 和 limit_hard（指挥自己的两道线，见 conductor_lines），
                   reminded、reminded_hard 是指挥自己那两条提醒发过没有}}

顶层的 limit 只是给不认识成员自己的 limit 的旧读者：取各成员第一道线里最小的一个，没有就是 0。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from uuid import UUID

from . import limits as lines
from .messages import msg
from .store import CONDUCTOR, Ensemble

READERS = ("claude", "codex", "agy", "pi", "grok")
CHUNK = 8 << 20
RECENT = 64  # 记住最近这么多个消息 id，用来把同一次调用写成的几行算成一次
HEAD = 600  # 判断一行是什么只看开头这么多字节，不解析整行

# 真正的 assistant 消息才有这一段；api-request-blob 之类的调试记录里也带 "role":"assistant"，不能算
_MESSAGE_ID = re.compile(rb'"id":"([^"]{1,100})","type":"message","role":"assistant"')
_MODEL = re.compile(rb'"model":"([^"]{1,100})"')
_WINDOW = re.compile(rb'"model_context_window":(\d+)')
_POST_TOKENS = re.compile(rb'"postTokens":(\d+)')
_USAGE = re.compile(rb'"usage":\{"input_tokens":(\d+),"cache_creation_input_tokens":(\d+),"cache_read_input_tokens":(\d+)')


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


# 找会话文件 ---------------------------------------------------------------


def _uuid(value) -> str | None:
    try:
        return str(UUID(str(value)))
    except ValueError:
        return None


def claude_file(sid: str, cwd: str) -> Path | None:
    base = Path.home() / ".claude" / "projects"
    guess = base / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{sid}.jsonl"
    if guess.is_file():
        return guess
    return next(base.glob(f"*/{sid}.jsonl"), None)


def codex_file(sid: str) -> Path | None:
    return next((Path.home() / ".codex" / "sessions").glob(f"*/*/*/rollout-*-{sid}.jsonl"), None)


def _open_rollouts(pid: int) -> list[str]:
    import subprocess

    try:
        out = subprocess.run(["lsof", "-p", str(pid), "-Fn"], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line[1:] for line in out.splitlines() if line.startswith("n") and "/rollout-" in line
            and line.endswith(".jsonl")]


def _main_thread(path: str) -> bool:
    """codex 会同时打开子线程的 rollout；成员自己的那份没有 parent_thread_id，source 也不是字典。"""
    try:
        with open(path, "rb") as f:
            header = json.loads(f.readline())
    except (OSError, ValueError):
        return False
    meta = header.get("payload") or {}
    return (header.get("type") == "session_meta" and not meta.get("parent_thread_id")
            and not isinstance(meta.get("source"), dict))


def pi_home() -> Path:
    return Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi" / "agent")


def session_file(m: dict, info: dict | None, *, deep: bool = False) -> Path | None:
    """这位成员现在这段对话的会话文件；不认识的程序、找不到时返回 None。

    deep 允许用 lsof 看 codex 进程打开了哪个文件（约 100 毫秒），只在投递进程里用，结果记进 context.json。
    """
    fg = dict((info or {}).get("foreground") or {})
    agent = m.get("agent")
    if deep and fg.get("pid"):
        # 看板开的指挥终端里，hc 报的前台进程是外层的 sh，程序本身在它下面（agents.agent_pid）
        from . import agents

        fg["pid"] = agents.agent_pid(fg["pid"], agent) or fg["pid"]
    if agent == "claude":
        sid = _uuid(m.get("session_id"))
        if not sid and fg.get("pid"):
            try:
                path = Path.home() / ".claude" / "sessions" / f"{int(fg['pid'])}.json"
                sid = _uuid(json.loads(path.read_text())["sessionId"])
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return claude_file(sid, m["workspace"]) if sid else None
    if agent == "codex":
        sid = _uuid(m.get("session_id"))
        argv = fg.get("argv") or []
        if not sid and "resume" in argv[:-1]:
            sid = _uuid(argv[argv.index("resume") + 1])
        if sid:
            return codex_file(sid)
        if deep and fg.get("pid"):
            mine = [p for p in _open_rollouts(int(fg["pid"])) if _main_thread(p)]
            return Path(mine[0]) if len(mine) == 1 else None
    sid = _uuid(m.get("session_id"))
    if agent == "pi" and sid:
        return next((pi_home() / "sessions").glob(f"*/*_{sid}.jsonl"), None)
    if agent == "grok" and sid:
        return next((Path.home() / ".grok" / "sessions").glob(f"*/{sid}/signals.json"), None)
    if agent == "agy":
        if not sid and deep and fg.get("pid"):  # agy 不能指定会话编号，只能从运行中的进程找
            from . import agents

            sid = _uuid(agents._agy_conversation(fg["pid"]))
        path = Path.home() / ".gemini" / "antigravity-cli" / "conversations" / f"{sid}.db" if sid else None
        return path if path and path.is_file() else None
    return None


# 读会话文件 ---------------------------------------------------------------


def _tokens_claude(line: bytes) -> int | None:
    try:
        u = json.loads(line)["message"]["usage"]
        return (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (
            u.get("cache_creation_input_tokens") or 0)
    except (ValueError, KeyError, TypeError):
        found = _USAGE.search(line)
        return sum(map(int, found.groups())) if found else None


def _tokens_codex(line: bytes) -> int | None:
    try:
        return json.loads(line)["payload"]["info"]["last_token_usage"]["input_tokens"]
    except (ValueError, KeyError, TypeError):
        return None


def _lines(f, start: int, end: int, state: dict):
    """按行产出 [start, end) 里完整的行；最后没写完的半行不产出。读完后 state["consumed"] 是已处理到的位置。"""
    f.seek(start)
    pos, carry = start, b""
    while pos < end:
        chunk = f.read(min(CHUNK, end - pos))
        if not chunk:
            break
        pos += len(chunk)
        data = carry + chunk
        cut = data.rfind(b"\n")
        if cut < 0:
            carry = data
            continue
        carry = data[cut + 1:]
        yield from data[:cut].split(b"\n")
    state["consumed"] = pos - len(carry)


def _varint(data: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        byte = data[i]
        i += 1
        n |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return n, i


def _proto(data: bytes):
    """protobuf 一层里的 (字段号, 线型, 值)；值是整数或字节串。碰到读不了的线型就停。"""
    i = 0
    while i < len(data):
        key, i = _varint(data, i)
        number, kind = key >> 3, key & 7
        if kind == 0:
            value, i = _varint(data, i)
        elif kind == 2:
            size, i = _varint(data, i)
            value, i = data[i:i + size], i + size
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            value, i = data[i:i + size], i + size
        else:
            return
        yield number, kind, value


def agy_usage(blob: bytes) -> tuple[int, int | None] | None:
    """gen_metadata 一行里的（已用 token，窗口大小）：字段 1 里的字段 9 里的字段 10。没有这一段返回 None。"""
    try:
        for n1, k1, v1 in _proto(blob):
            if n1 == 1 and k1 == 2:
                for n2, k2, v2 in _proto(v1):
                    if n2 == 9 and k2 == 2:
                        for n3, k3, v3 in _proto(v2):
                            if n3 == 10 and k3 == 2:
                                nums = {n: v for n, k, v in _proto(v3) if k == 0}
                                if 1 in nums:
                                    return nums[1], nums.get(4)
    except (IndexError, ValueError):
        pass
    return None


def _scan_agy(path: Path, prev: dict) -> dict:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    try:
        calls = db.execute("SELECT count(*) FROM gen_metadata").fetchone()[0]
        got = None
        for (blob,) in db.execute("SELECT data FROM gen_metadata ORDER BY idx DESC LIMIT 5"):
            got = agy_usage(blob or b"")
            if got:
                break
    finally:
        db.close()
    return {"tokens": got[0] if got else prev.get("tokens"), "calls": calls, "compactions": prev.get("compactions") or 0,
            "offset": 0, "recent": [], "model": None, "window": (got[1] if got else None) or prev.get("window")}


def _scan_grok(path: Path, prev: dict) -> dict:
    data = json.loads(path.read_text())
    used = data.get("contextTokensUsed")
    window = data.get("contextWindowTokens")
    return {"tokens": used if isinstance(used, int) else prev.get("tokens"), "calls": data.get("assistantMessageCount") or 0,
            "compactions": data.get("compactionCount") or 0, "offset": 0, "recent": [], "model": None,
            "window": window if isinstance(window, int) and window > 0 else prev.get("window")}


def pi_window(provider: str | None, model: str | None) -> int | None:
    """pi 的 models.json 里这个模型的 contextWindow；pi 自带服务商的模型不在里面，读不到。"""
    try:
        models = json.loads((pi_home() / "models.json").read_text())["providers"][provider]["models"]
        size = next(x["contextWindow"] for x in models if x.get("id") == model)
        return size if isinstance(size, int) and size > 0 else None
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None


def scan(agent: str, path: Path, prev: dict | None) -> dict:
    """读新增的部分，返回 tokens、calls、compactions，以及下次从哪里接着读。"""
    if agent in ("agy", "grok"):  # 不是按行追加的文件，每次整份读（都很小，或者只取最后几行）
        prev = prev if prev and prev.get("path") == str(path) else {}
        try:
            return (_scan_agy if agent == "agy" else _scan_grok)(path, prev)
        except (ValueError, sqlite3.Error) as err:  # 文件正在写、格式不认识：当作读不到，沿用上次的数
            raise OSError(str(err)) from err
    size = os.stat(path).st_size
    prev = prev if prev and prev.get("path") == str(path) and 0 <= (prev.get("offset") or 0) <= size else {}
    tokens, calls, comps = prev.get("tokens"), prev.get("calls") or 0, prev.get("compactions") or 0
    model, window = prev.get("model"), prev.get("window")
    provider = prev.get("provider")
    recent, newest, state = list(prev.get("recent") or []), None, {"consumed": prev.get("offset") or 0}
    with open(path, "rb") as f:
        for line in _lines(f, state["consumed"], size, state):
            head = line[:HEAD]
            if agent == "claude":
                found = _MESSAGE_ID.search(head)
                if found:
                    if b'"isSidechain":true' in head or b'"<synthetic>"' in head:
                        continue
                    named = _MODEL.search(head)
                    if named:
                        model = named.group(1).decode()
                    mid = found.group(1).decode()
                    if mid not in recent:  # 一次调用的几块内容分成几行写，id 相同，中间可能夹着工具结果
                        calls += 1
                        recent = (recent + [mid])[-RECENT:]
                    newest = ("usage", line)
                elif b'"subtype":"compact_boundary"' in head:
                    comps += 1
                    post = _POST_TOKENS.search(line[:4000])
                    newest = ("post", int(post.group(1))) if post else None
            elif agent == "pi":
                if b'"role":"assistant"' in head:
                    try:
                        message = json.loads(line)["message"]
                        total = message["usage"]["totalTokens"]
                    except (ValueError, KeyError, TypeError):
                        continue
                    if isinstance(total, int) and total > 0:  # 出错的回复（stopReason 为 error）没有用量，总数是 0，不是测量值
                        calls += 1
                        newest = ("post", total)
                        model, provider = message.get("model"), message.get("provider")
            else:
                if b'"type":"token_count"' in head:
                    if b'"last_token_usage"' in line:
                        calls += 1
                        newest = ("usage", line)
                    sized = _WINDOW.search(line)
                    if sized:
                        window = int(sized.group(1))
                elif b'"type":"compacted"' in head:
                    comps += 1
    if newest:
        kind, value = newest
        got = (_tokens_claude if agent == "claude" else _tokens_codex)(value) if kind == "usage" else value
        if got is not None:
            tokens = got
    if agent == "pi":
        window = pi_window(provider, model) or window
    return {"tokens": tokens, "calls": calls, "compactions": comps, "offset": state["consumed"], "recent": recent,
            "model": model, "window": window, "provider": provider}


def claude_windows() -> dict[str, int]:
    """Claude Code 缓存的模型目录里每个模型的输入窗口：{模型名: runtime.max_input_tokens}。读不到就是空的。"""
    found: dict[str, int] = {}
    for path in sorted((Path.home() / ".claude" / "cache" / "model-catalog").glob("*-cc.json")):
        try:
            models = json.loads(path.read_text())["catalog"]["config"]["models"]
            for m in models:
                size = m["runtime"]["max_input_tokens"]
                if isinstance(size, int) and size > 0:
                    found[m["id"]] = size
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


# context.json -------------------------------------------------------------


def load(e: Ensemble) -> dict:
    try:
        data = json.loads((e.path / "context.json").read_text())
        return data if isinstance(data.get("members"), dict) else {"members": {}}
    except (OSError, ValueError, AttributeError):
        return {"members": {}}


def save(e: Ensemble, data: dict) -> None:
    e._write("context.json", data)


def snapshot(e: Ensemble, members: dict, infos: dict, *, deep: bool = False) -> dict:
    """现在每位在场成员的对话有多长。不写文件。

    infos 是 {名字: hc get 的结果}，有就用，没有也行（只是 claude 找不到会话编号、codex 找不到文件）。
    读不到的成员也留一条，数字是 null。
    """
    old = load(e)["members"]
    catalog = claude_windows()
    out = {}
    conductor = None
    for name, m in members.items():
        if m["dismissed"]:
            continue
        if name == CONDUCTOR:
            conductor = _conductor_entry(e, m, infos.get(CONDUCTOR), catalog, deep=deep)
            continue
        before = old.get(name) or {}
        path = None
        if before.get("terminal") == m["terminal"] and before.get("path") and os.path.isfile(before["path"]):
            path = Path(before["path"])
        else:
            path = session_file(m, infos.get(name), deep=deep)
        entry = {"tokens": None, "calls": None, "compactions": None, "measured_at": _now()}
        if path is not None and m.get("agent") in READERS:
            try:
                entry.update(scan(m["agent"], path, before))
            except OSError:
                path = None
        if path is None:
            if before.get("terminal") == m["terminal"]:  # 这次没找到，沿用上次的数字，时间也保持上次的
                entry = dict(before)
        else:
            reuse = before.get("path") == str(path)
            entry.update(path=str(path), terminal=m["terminal"], reminded=bool(reuse and before.get("reminded")),
                         reminded2=bool(reuse and before.get("reminded2")))
        window = catalog.get(entry.get("model") or "") if m.get("agent") == "claude" else entry.get("window")
        entry["window"] = window
        got = lines.resolve(m.get("agent"), [m.get("model"), entry.get("model")], window)
        entry["limit"], entry["limit2"] = got["first"], got["second"]
        entry["limit_source"], entry["limit_specs"] = got["source"], got["specs"]
        out[name] = entry
    firsts = [x["limit"] for x in out.values() if x.get("limit")]
    result = {"limit": min(firsts, default=0), "measured_at": _now(), "members": out}
    if conductor:
        result["conductor"] = conductor
    return result


def conductor_program(info: dict | None) -> str | None:
    """指挥终端里跑的是哪种程序（claude、codex……）；认不出来返回 None。指挥不是 ens 启动的，成员记录里没写程序。"""
    from .hc import _PRESET_APPS

    info = info or {}
    fg = info.get("foreground") or {}
    argv = fg.get("argv") or []
    for app in ((info.get("status") or {}).get("app"), os.path.basename(argv[0]) if argv else None, fg.get("name")):
        if app in _PRESET_APPS:
            return _PRESET_APPS[app]
    return None


def _conductor_entry(e: Ensemble, m: dict, info: dict | None, catalog: dict, *, deep: bool) -> dict | None:
    """指挥这一刻的对话长度，读法和成员一样；读不到返回 None。

    结果放在 context.json 顶层的 conductor 下，不放进 members：成员的越线提醒（due_reminders）只看 members。
    指挥自己的线另算（conductor_due），多记一个 limit_hard（看板用它决定要不要请用户换班）。
    """
    before = load(e).get("conductor") or {}
    if before.get("terminal") != m["terminal"]:  # 换过指挥或换过终端：上次的记录不是这位的
        before = {}
    agent = conductor_program(info)
    if agent is None:
        return before or None
    path = Path(before["path"]) if before.get("path") and before.get("agent") == agent and os.path.isfile(before["path"]) \
        else session_file({**m, "agent": agent, "session_id": None}, info, deep=deep)
    if path is None:
        return before or None
    try:
        entry = {"tokens": None, "calls": None, "compactions": None, "measured_at": _now(),
                 **scan(agent, path, before if before.get("path") == str(path) else None)}
    except OSError:
        return before or None
    same = before.get("path") == str(path)  # 同一段对话：提醒过的记号接着用；换了对话（换班、/clear）从头算
    entry.update(path=str(path), terminal=m["terminal"], agent=agent,
                 reminded=bool(same and before.get("reminded")), reminded_hard=bool(same and before.get("reminded_hard")))
    entry["window"] = catalog.get(entry.get("model") or "") if agent == "claude" else entry.get("window")
    got = lines.resolve(agent, [entry.get("model")], entry["window"])
    entry["limit"], entry["limit2"] = got["first"], got["second"]
    entry["limit_source"], entry["limit_specs"] = got["source"], got["specs"]
    entry["conductor_first"], entry["limit_hard"] = conductor_lines(entry, e)
    return entry


# 指挥自己的两道线 ------------------------------------------------------------
#
# 成员越线时场记提醒指挥换人；指挥越线时没人能替它换：自动换班开着时场记到硬线自己安排换班（autoshift.py），
# 关着时只有用户能点「换班」。
# 指挥的线不用成员的 limit、limit2，按窗口的比例另算（依据：长度研究 length-study.md 第 8 节建议 60% 检查点、
# 85% 硬线，Claude 因为约在 735k 自动压缩取 70%；用成员的线回放历史，agy 指挥在 49% 就会请用户换班，
# Claude 1M 的 800k 永远到不了，因为 Claude Code 约在 735k 自动压缩）：
#   第一道线（conductor_first） 窗口的 60%：场记给指挥发一条：现在就更新并登记交接说明，告诉用户该换班了
#   硬线（limit_hard）          窗口的 85%（claude 70%）：自动换班开着时场记请指挥登记交接说明，在安全的时刻
#                              自己换班（autoshift.py）；关着时看板「等你处理的事」出一行给用户（看板读
#                              context.json 自己判断），场记再提醒指挥，之后隔 15、30、60… 分钟重复
# 窗口读不到时退回成员的 limit 和 limit2。每道线每段对话只发一次；对话回到线以下（压缩）或换了对话（换班）后重新算。

FIRST_SHARE = 0.6
HARD_SHARE = {"claude": 0.7}
HARD_DEFAULT = 0.85


def _share(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        return default
    value = value / 100 if value > 1 else value
    return value if 0 < value <= 1 else default


def conductor_lines(entry: dict, e: Ensemble | None = None) -> tuple[int | None, int | None]:
    """指挥的（第一道线, 硬线），token 数。

    先看环境变量 ENSEMBLE_CONDUCTOR_FIRST_SHARE、ENSEMBLE_CONDUCTOR_HARD_SHARE（0.9 或 90），再看设置
    option.shift_line、option.shift_hard_line（用户在这一场或默认里改过时才用；没改过时按程序取内置值，
    claude 的硬线是 70%，其余 85%）。"""
    window = entry.get("window")
    if not window:
        return entry.get("limit"), entry.get("limit2")
    hard_default = HARD_SHARE.get(entry.get("agent") or "", HARD_DEFAULT)
    first_default = FIRST_SHARE
    if e is not None:
        from . import settings

        for name, attr in (("shift_hard_line", "hard"), ("shift_line", "first")):
            try:
                value, source = settings.option_source(e, name)
            except Exception:  # 设置文件坏了不该让量对话长度停下
                continue
            if source in ("ensemble", "default", "env"):
                if attr == "hard":
                    hard_default = float(value) / 100
                else:
                    first_default = float(value) / 100
    hard = _share("ENSEMBLE_CONDUCTOR_HARD_SHARE", hard_default)
    first = min(_share("ENSEMBLE_CONDUCTOR_FIRST_SHARE", first_default), hard)
    return round(window * first), round(window * hard)


def conductor_due(entry: dict | None) -> int | None:
    """指挥这次该收到哪条提醒：1（第一道线）、2（硬线）或 None。顺手更新 entry 里的 reminded、reminded_hard。

    越过硬线时第一道线算一起提醒过了，只发硬线那一条。"""
    if not entry or entry.get("tokens") is None:
        return None
    tokens, first, hard = entry["tokens"], entry.get("conductor_first"), entry.get("limit_hard")
    due = None
    if hard and tokens >= hard:
        if not entry.get("reminded_hard"):
            entry["reminded_hard"] = entry["reminded"] = True
            due = 2
    else:
        entry["reminded_hard"] = False
    if first and tokens > first:
        if not entry.get("reminded"):
            entry["reminded"] = True
            due = due or 1
    else:
        entry["reminded"] = False
    return due


def conductor_text(entry: dict, which: int, note: dict | None, last_seq: int, auto: bool = False) -> str:
    """给指挥的提醒，英文（只给 agent 看）。note 是 ensemble.json 的 handoff_note。"""
    from .messages import agent_msg

    tokens, window = entry["tokens"], entry.get("window")
    share = f", {percent(tokens, window)}% of its {kilo(window)} window" if window else ""
    if not note or not note.get("path"):
        state = agent_msg("conductor_ctx_no_note")
    else:
        state = agent_msg("conductor_ctx_note", note["path"], time.strftime("%H:%M", time.localtime(note.get("time") or 0)),
                          max(0, last_seq - int(note.get("seq") or 0)))
    if which == 2:
        return agent_msg("conductor_ctx_hard", kilo(tokens), share, kilo(entry["limit_hard"]), state)
    hard = entry.get("limit_hard")
    if auto and hard:
        return agent_msg("conductor_ctx_first_auto", kilo(tokens), share, kilo(entry["conductor_first"]), state, kilo(hard))
    later = agent_msg("conductor_ctx_next", kilo(hard)) if hard else ""
    return agent_msg("conductor_ctx_first", kilo(tokens), share, kilo(entry["conductor_first"]), state, later)


def measure(e: Ensemble, name: str, m: dict) -> dict | None:
    """这位成员此刻的对话长度，不写文件；读不到返回 None。交付任务那一刻用它记数。"""
    try:
        before = load(e)["members"].get(name) or {}
        path = Path(before["path"]) if before.get("terminal") == m["terminal"] and os.path.isfile(before.get("path") or "") \
            else session_file(m, None)
        if path is None or m.get("agent") not in READERS:
            return None
        got = scan(m["agent"], path, before)
        if got["tokens"] is None:
            return None
        window = claude_windows().get(got.get("model") or "") if m["agent"] == "claude" else got.get("window")
        return {"tokens": got["tokens"], "window": window, "model": got.get("model")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def finished_single_task(tasks: list[dict]) -> set[str]:
    """只领过一项任务、这项已经交了（reported、accepted 或 dropped）的成员。

    这样的成员交完就离场，换人已经改变不了什么：12-22 一场 agy 指挥的合奏在 6.5 小时里，场记给指挥发了 28 条
    成员的 [context] 提醒，成员都只有一项任务、验收后立刻离场，指挥一次也没运行 ens rotate；其中 16 条第一道线
    提醒发在成员刚交 [done] 之后，下一两条帖子就是验收和离场。这样的成员领到第二项任务时不再算在里面，提醒照发。"""
    owned: dict[str, list[dict]] = {}
    for task in tasks:
        if task.get("owner"):
            owned.setdefault(task["owner"], []).append(task)
    return {name for name, mine in owned.items()
            if len(mine) == 1 and mine[0]["state"] in ("reported", "accepted", "dropped")}


def due_reminders(data: dict, boundary=frozenset(), quiet=frozenset(), only_task=frozenset()) -> list[tuple[str, dict, int]]:
    """该发的提醒：（名字，这位成员的记录，第几道线）。顺手更新 data 里的 reminded、reminded2。

    第二道线一越过就发。第一道线越过后要等任务边界：只有这位成员在 boundary 里（刚发过 [done] 或
    [checkpoint]，或刚领到新任务）才发。每道线每次越过只发一次，对话回到线以下后清掉标记，下次越线可以再发。
    第二道线发过之后，第一道线的提醒就不用再发了。quiet 里的成员（finished_single_task）这次什么都不发，
    标记也不动：它领到下一项任务时，越过的线照常提醒。
    only_task 里的成员只有一项任务、还在做：[checkpoint] 不算它的边界，第一道线不发（换人要重读一遍背景，
    12-22 两条这样的提醒发出 8 分钟后成员就交了 [done]）；第二道线照发。
    """
    due = []
    for name, entry in data["members"].items():
        tokens, first, second = entry.get("tokens"), entry.get("limit"), entry.get("limit2")
        if tokens is None or name in quiet:
            continue
        if second and tokens > second:
            if not entry.get("reminded2"):
                entry["reminded2"] = entry["reminded"] = True
                due.append((name, entry, 2))
        else:
            entry["reminded2"] = False
        if first and tokens > first:
            if not entry.get("reminded") and name in boundary and name not in only_task:
                entry["reminded"] = True
                due.append((name, entry, 1))
        else:
            entry["reminded"] = False
    return due


def kilo(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    return f"{n / 1000:.0f}k" if n >= 1000 else str(n)


def percent(tokens: int, window: int) -> int:
    """对话占窗口的百分比，四舍五入。看板（main.js）按同样的算法算。"""
    return round(tokens * 100 / window)


def cell(entry: dict | None) -> str:
    """ens status 里「上下文」一列的内容。越过第一道线加 !，越过第二道线加 !!。"""
    if not entry or entry.get("tokens") is None:
        return "-"
    window = entry.get("window")
    if window:  # 窗口读不到就不写百分比，不猜
        text = msg("ctx_cell_pct", kilo(entry["tokens"]), percent(entry["tokens"], window), entry.get("calls") or 0)
    else:
        text = msg("ctx_cell", kilo(entry["tokens"]), entry.get("calls") or 0)
    if entry.get("compactions"):
        text += msg("ctx_compacted", entry["compactions"])
    if entry.get("limit2") and entry["tokens"] > entry["limit2"]:
        return text + " !!"
    return text + (" !" if entry.get("limit") and entry["tokens"] > entry["limit"] else "")


def _basis(entry: dict, which: int) -> str:
    """提醒里写明这条线的数值、写法和来源。"""
    specs = entry.get("limit_specs") or [None, None]
    source = entry.get("limit_source") or "base"
    return msg("ctx_basis", spec_line(specs[which - 1]), lines.source_text(source),
               msg("ctx_basis_default") if source == "base" else "")


def spec_line(spec) -> str:
    return lines.spec_text(spec)


def reminder_text(name: str, entry: dict, task: str | None, which: int = 1, new_task: bool = False) -> str:
    """new_task：第一道线的边界是这位成员刚领到新任务，而不是刚交了任务。"""
    tokens, window = entry["tokens"], entry.get("window")
    line = entry["limit2"] if which == 2 else entry["limit"]
    share = msg("ctx_share", round(tokens * 100 / window)) if window else ""
    if which == 2:
        return msg("ctx_reminder2", name, tokens, share, entry.get("calls") or 0, entry.get("compactions") or 0, line,
                   task or "-", _basis(entry, 2))
    return msg("ctx_reminder_task" if new_task else "ctx_reminder", name, tokens, share, entry.get("calls") or 0,
               entry.get("compactions") or 0, line, task or "-", _basis(entry, 1))
