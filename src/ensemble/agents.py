"""成员用什么程序。

`ens add --agent` 的值就是一条命令行，首条消息作为最后一个参数接在后面：

    --agent claude                         自带的简写（claude、codex、agy、pi、grok 五个）
    --agent "aider --yes"                  其他任何程序，直接写命令和参数
    --agent "claude --model opus"          也可以把参数直接写进命令

所以用一种新程序不需要改代码或配置。自带的简写只是替人记住实测得到的必要参数，
并让 --model、--effort、换模型、信任对话框的代答能用同一种写法；别的程序把模型和思考强度直接写进命令行。

预设里每个键都是一项实测过的能力，某个键没有，就是那一项没有实测通过，用到它时命令会直接报错：
    command   启动命令（首条消息作为最后一个参数接在后面）
    dirs      开新会话时额外放行的目录（恢复旧会话时不加）
    prompt    首条消息前面要带的参数（agy 的首条消息是 -i 的值）
    session   新会话指定编号的参数；没有这个键的程序，编号要等启动后再去找
    resume    接着旧会话的参数（ens model 换模型用）
    model、effort   选模型、选思考强度的参数
    trust     信任对话框怎么识别、怎么答
    context   会话文件在哪、怎么读出当前对话长度（只是记录，读取代码在 context.py）

一种程序能当成员的前提是它向 hc 上报状态（OSC 7501）。不上报的程序在 hc 看来永远不空闲，
投递进程就永远不会给它送通知。用新程序前先起一个、跑一个回合，看 hc get 的 status 字段。
"""
from __future__ import annotations

from .messages import msg
from .store import EnsembleError

# 五条都在 2026-12-13 的真实终端里实测过（版本见 README 的 Requirements 一节）。
PRESETS = {
    "claude": {
        "command": "claude", "session": "--session-id {}", "resume": "--resume {}",
        "model": "--model {}", "effort": "--effort {}",
        "trust": {
            "status": {"app": "claude-code", "kind": "permission", "msg": "trust this folder", "state": "blocked"},
            "yes": ["down", "enter"], "no": ["enter"], "focus": ["❯ No, exit", "❯ Yes, I trust this folder"],
        },
    },
    "codex": {
        # --no-daemon：不带它时 codex 的命令不在 hc 终端里执行。
        # --add-dir：codex 默认的沙箱不让写状态目录，不放行的话成员发不了帖。
        # --sandbox workspace-write：从没信任过的目录里 codex 默认是只读沙箱，会忽略 --add-dir 并在
        # 信任对话框出现之前退出；明写 workspace-write 后对话框正常出现（2026-12-13 实测）。
        "command": "codex --no-daemon --sandbox workspace-write",
        "dirs": "--add-dir {state_dir}",
        "resume": "resume {}",
        "trust": {"record": "startup/trust", "yes": ["enter"], "focus": ["› 1. Trust and continue"]},
        "worktree": "--add-dir {common_dir} --add-dir {git_dir}",
        # 恢复旧会话时不能再给 --add-dir：codex 0.178.0 打印「Cannot confirm --add-dir in the current
        # workspace before resuming.」后 exit 1。不给时它沿用旧会话记下的可写目录，状态目录照样能写，
        # 没加过的目录照样写不了（2026-12-17 实测）。dirs 和 worktree 两项都只在开新会话时加。
        "model": "--model {}",
        # codex 没有专门的命令行参数，思考强度通过覆盖配置项传
        "effort": "-c model_reasoning_effort={}",
    },
    "agy": {
        # 首条消息是 -i 的值，所以 -i 必须紧挨着它，放在 --model、--effort 之后（prompt 键）。
        # 默认的 auto 模式不会因为运行 ens 或写状态目录停下来问，不需要额外放行参数。
        "command": "agy", "prompt": "-i",
        # agy 不能指定新会话的编号，编号要在启动后从它打开的 conversations/<编号>.db 找（find_session）。
        "resume": "--conversation {}",
        "model": "--model {}", "effort": "--effort {}",
        # 模型名带 low/medium/high/xhigh 后缀时再给 --effort，agy 会警告「conflicts」并改用默认模型。
        "model_has_effort": r"-(none|low|medium|high|xhigh|max)$",
        "trust": {
            "status": {"app": "antigravity", "kind": "permission", "msg": "Trust this folder?", "state": "blocked"},
            "yes": ["enter"], "no": ["down", "enter"], "focus": ["> Yes, I trust this folder", "> No, exit"],
        },
        "context": {
            "file": "~/.gemini/antigravity-cli/conversations/{session_id}.db", "format": "sqlite",
            "used": "gen_metadata 表里 idx 最大的一行，data 是 protobuf：字段 1 里的字段 9 里的字段 10 的字段 1",
            "limit": "同一处的字段 4",
        },
    },
    "pi": {
        "command": "pi", "session": "--session-id {}", "resume": "--session-id {}",
        "model": "--model {}", "effort": "--thinking {}",
        # 没有 no：选「不信任」后 pi 不退出，照样干活，只是不加载 .pi 里的配置，不符合「拒绝就退出」的语义。
        "trust": {
            "status": {"app": "pi", "kind": "permission", "msg": "Trust project folder?", "state": "blocked"},
            "yes": ["enter"], "focus": ["→ Trust"],
        },
        "context": {  # 读取代码在 context.py
            "file": "~/.pi/agent/sessions/--{cwd 去掉开头的 / 后把 / 换成 -}--/<时间>_{session_id}.jsonl",
            "format": "jsonl",
            "used": "最后一条 message.role 为 assistant 的行：message.usage.totalTokens",
            "limit": "文件里没有；要查模型的 contextWindow（pi --list-models 的 context 列）",
        },
    },
    "grok": {
        # --allow：grok 默认的 auto-review 会把「运行一个脚本」拦下来等人批准，放行 ens 开头的命令
        # 成员才能发帖读帖。其他命令仍按 grok 自己的规则处理。
        "command": "grok --allow 'Bash(ens *)'", "session": "--session-id {}", "resume": "--resume {}",
        "model": "--model {}", "effort": "--effort {}",
        "trust": {
            "status": {"app": "grok", "kind": "permission", "msg": "Trust this folder?", "state": "blocked"},
            "yes": ["y"], "no": ["n"],
        },
        "context": {
            "file": "~/.grok/sessions/{cwd 整串百分号编码}/{session_id}/signals.json", "format": "json",
            "used": "contextTokensUsed", "limit": "contextWindowTokens",
        },
    },
}


def trust_selected(screen: str, expected: str) -> bool:
    """Compare the focused option, allowing terminal wrapping even inside a word."""
    lines = screen.splitlines()
    markers = [i for i, line in enumerate(lines) if line.lstrip().startswith(expected[0])]
    if len(markers) != 1:
        return False
    target = "".join(expected.split())
    label = ""
    for i, line in enumerate(lines[markers[0]:], markers[0]):
        label += "".join(line.split())
        if label == target:
            # A narrow pi menu can wrap “Trust parent folder” immediately after “Trust”.
            if expected == "→ Trust":
                following = "".join("".join(lines[i + 1:]).split())
                return following.startswith("Trustparentfolder")
            return True
        if not target.startswith(label):
            break
    return False


def trust_prompt(info: dict) -> str | None:
    """只识别已核实的启动时信任提示，不处理工作中的权限请求或软件更新。"""
    if info.get("state") != "live" or info.get("turn"):
        return None
    status = info.get("status") or {}
    records = info.get("records") or {}
    for agent, preset in PRESETS.items():
        trust = preset["trust"]
        if "status" in trust:
            if not records and all(status.get(k) == v for k, v in trust["status"].items()):
                return agent
        elif not status:
            record = records.get(trust["record"]) or {}
            if (record.get("state") == "blocked" and record.get("app", agent) == agent
                    and not any(r.get("state") == "blocked" for k, r in records.items() if k != trust["record"])):
                return agent
    return None


def command_line(agent: str, *, model: str | None, effort: str | None, state_dir: str, git_dirs: tuple[str, str] | None = None,
                 session_id: str | None = None, resume: bool = False, role_options: bool = False) -> str:
    """这位成员的启动命令，一行 shell 文字；首条消息的位置是 "$1"。"""
    import re
    import shlex
    import shutil

    preset = PRESETS.get(agent)
    try:
        args = shlex.split(preset["command"] if preset else agent)
    except ValueError as err:
        raise EnsembleError(msg("agent_parse", err))
    if not args:
        raise EnsembleError(msg("agent_empty"))
    if preset:
        if not resume and "dirs" in preset:
            args += shlex.split(preset["dirs"])
        if not resume and git_dirs and "worktree" in preset:
            args += [arg.format(common_dir=git_dirs[0], git_dir=git_dirs[1])
                     for arg in shlex.split(preset["worktree"])]
        for key, value in (("model", model), ("effort", effort)):
            if value:
                if key not in preset:
                    raise EnsembleError(msg(f"agent_no_{key}", agent))
                args += [a.format(value) for a in shlex.split(preset[key])]
        if model and effort and re.search(preset.get("model_has_effort", "(?!)"), model):
            raise EnsembleError(msg("agent_model_effort", agent, model))
        if resume:
            if "resume" not in preset:
                raise EnsembleError(msg("agent_no_resume", agent))
            args += shlex.split(preset["resume"].format(session_id))
        elif session_id and "session" in preset:
            args += shlex.split(preset["session"].format(session_id))
        if not resume and "prompt" in preset:
            args += shlex.split(preset["prompt"])
    else:
        if model or effort:
            if not role_options:
                raise EnsembleError(msg("agent_options", msg("separator").join(PRESETS)))
            for flag, value in (("--model", model), ("--effort", effort)):
                if value:
                    args += [flag, value]
        if not shutil.which(args[0]):
            raise EnsembleError(msg("agent_missing", args[0], msg("separator").join(PRESETS)))
    command = " ".join(shlex.quote(a.replace("{state_dir}", state_dir)) for a in args)
    return command if resume else command + ' "$1"'


def find_session(member: dict, info: dict, marker: str) -> str:
    """先用已记录的编号。老成员可能只有前台进程信息。"""
    import json
    from pathlib import Path
    from uuid import UUID

    sid = member.get("session_id")
    fg = info.get("foreground") or {}
    if not sid and member["agent"] == "claude":
        try:
            path = Path.home() / ".claude" / "sessions" / f"{int(fg['pid'])}.json"
            sid = json.loads(path.read_text())["sessionId"]
        except (OSError, ValueError, TypeError, KeyError):
            pass
    elif not sid and member["agent"] == "agy":
        pid = fg.get("pid") or info.get("pid")
        sid = _agy_conversation(agent_pid(pid, "agy") or pid)
    elif not sid:
        argv = fg.get("argv") or []
        if "resume" in argv[:-1]:
            sid = argv[argv.index("resume") + 1]
        elif "started" in member:
            sid = _codex_session(member["workspace"], marker, member["started"])
        elif argv and argv[-1].startswith("你是合奏「"):
            # 旧成员的首条消息没有合奏编号，用前台命令里的完整任务核对。
            sid = _codex_session(member["workspace"], argv[-1], 0)
    try:
        return str(UUID(str(sid)))
    except ValueError:
        raise EnsembleError(msg("session_unknown"))


def _agy_conversation(pid) -> str | None:
    """agy 不能指定会话编号，只能从它自己身上找（2026-12-13 实测）。

    它一直打开着自己的日志 log/cli-<时间>.log，里面每发一条用户消息写一行
    "Sending user message to conversation <编号>"，/clear 换新对话时写 "Streaming conversation <新编号>"
    （2026-12-17 实测）。所以取这个进程的日志里最后出现的编号：/clear 之后就是新对话。日志里没有编号时，
    再看它是否只打开着一个 conversations/<编号>.db；都不唯一就返回 None，不猜。
    """
    import re
    import subprocess
    from pathlib import Path

    try:
        out = subprocess.run(["lsof", "-p", str(int(pid)), "-Fn"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    latest = agy_latest_conversation(re.findall(r"^n(.*/antigravity-cli/log/cli-[^/]+\.log)$", out, re.M))
    if latest:
        return latest
    found = set(re.findall(r"^n.*/conversations/([0-9a-f-]{36})\.db$", out, re.M))
    return found.pop() if len(found) == 1 else None


def agy_latest_conversation(logs) -> str | None:
    """agy 日志里最后出现的对话编号（发消息或 /clear 后换到的那段）；没有返回 None。"""
    import re
    from pathlib import Path

    latest: tuple[str, str] | None = None
    for log in set(logs):
        try:
            text = Path(log).read_text(errors="replace")
        except OSError:
            continue
        # 行首是 glog 的时间 "I1217 10:40:46.449332"，同一年里按字符串比较就是先后
        for stamp, sid in re.findall(r"^\w(\d{4} [\d:.]+)\s.*?(?:Sending user message to conversation|Streaming conversation) "
                                     r"([0-9a-f-]{36})", text, re.M):
            if latest is None or stamp >= latest[0]:
                latest = (stamp, sid)
    return latest[1] if latest else None


# 预设程序的可执行文件名，用来在指挥终端的进程树里找到程序本身
_EXECUTABLES = {"claude": ("claude",), "codex": ("codex",), "agy": ("agy", "antigravity"), "pi": ("pi",), "grok": ("grok",)}


def agent_pid(pid, agent: str | None) -> int | None:
    """pid 本身或它的子孙里，第一个是这种程序的进程。

    hc 报的前台进程是终端里最外层的进程；看板开的指挥终端里那是 sh，sh 下面是 ens conduct，再下面才是
    agy（2026-12-17 在一场真实合奏的指挥终端上看到）。在 sh 身上用 lsof 找不到 agy 的会话文件。"""
    import os
    import subprocess

    names = _EXECUTABLES.get(agent or "")
    try:
        root = int(pid)
    except (TypeError, ValueError):
        return None
    if not names:
        return None
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    children: dict[int, list[tuple[int, str]]] = {}
    own = None
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        p, parent, comm = int(parts[0]), int(parts[1]), os.path.basename(parts[2].strip())
        children.setdefault(parent, []).append((p, comm))
        if p == root:
            own = comm
    if own in names:
        return root
    queue = [root]
    while queue:
        for p, comm in children.get(queue.pop(0), []):
            if comm in names:
                return p
            queue.append(p)
    return None


def _codex_session(cwd: str, marker: str, started: float) -> str | None:
    """同目录可能有多位成员。只认首条任务带本场编号和成员名的主会话。"""
    import json
    from pathlib import Path

    found = set()
    for path in (Path.home() / ".codex/sessions").rglob("rollout-*.jsonl"):
        try:
            if path.stat().st_mtime < started:
                continue
            with path.open() as f:
                header = json.loads(f.readline())
                meta = header.get("payload") or {}
                if (header.get("type") != "session_meta" or meta.get("cwd") != cwd
                        or meta.get("parent_thread_id") or isinstance(meta.get("source"), dict)):
                    continue
                for line in f:
                    item = json.loads(line)
                    payload = item.get("payload") or {}
                    if item.get("type") != "response_item" or payload.get("role") != "user":
                        continue
                    if any(part.get("text", "").startswith(marker) for part in payload.get("content", [])):
                        found.add(meta.get("id") or meta.get("session_id"))
                        break
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return found.pop() if len(found) == 1 else None
