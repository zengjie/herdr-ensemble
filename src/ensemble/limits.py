"""提醒线：每种程序、每个模型在对话多长时提醒指挥。

两道线，都是 token 数：

    第一道线  对话偏长。越过后不立刻发帖，等这位成员发 [done] 或 [checkpoint] 再提醒（delivery.py）。
    第二道线  再往上程序会自动压缩（压缩会丢细节）。越过就提醒。

线从哪来，按优先级：

    1. 环境变量 ENSEMBLE_CONTEXT_LIMIT      全局，对所有程序生效，只设第一道线
    2. 状态根目录下的 context-limits.json   用户自己设的，键是「程序」或「程序:模型」，后者优先
    3. 下面的 BASE                          内置基础值，来自社区经验

线的写法：整数是绝对 token 数，「40%」是窗口的比例，0 是关闭（两道线一起关）。
context-limits.json 的值也可以写成 {"first": ..., "second": ...}，分别设两道线，没写的那道用基础值。

BASE 里每个数的来源写在它旁边。这些来源都是社区经验之谈，指挥只看了搜索摘要、没有通读原文，
没有一个是官方给出的阈值，也没有一个经过我们自己的实测；所以它们是起点，不是结论。
ens stats 会用用户自己的交付和打回记录给出调整建议，但 ens 永远不自己改线（见 stats.py）。

生效的线和上次不一样时，投递进程在看板上发一条 kind 为 limits 的帖子（track），上次的值记在状态根目录的
context-limits-seen.json 里。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .messages import msg
from .store import state_root, table_lines

DISABLED = ["off"]
CAP_OTHER = 500_000  # 其他程序的第一道线最多到这个数


# 内置基础值 ---------------------------------------------------------------------------------------
#
# 线的写法：["abs", n] 绝对 token 数；["ratio", r] 窗口的比例；["ratio", r, 上限] 比例，但不超过上限；
# ["abs", n, r] 绝对数，但不超过窗口的比例 r（窗口读不到时就是 n）。
# 可靠程度都是「低到中」或更低：下面写的是依据，不是实测。


def base(program: str, window: int | None) -> tuple[list, list, str]:
    """（第一道线，第二道线，这一行叫什么）。"""
    if program == "claude":
        # 1M 窗口：400000 / 800000。
        #   依据（社区说法分三群）：Hacker News 上有人说 15 到 20 万就能感到质量下降（个人感受，
        #   news.ycombinator.com/item?id=47367129）；有文档站估计 1M 窗口的阈值约 40 万
        #   （nstarx.github.io/claude_internals/1m-context-window.html）；有二手总结说评测在约 512K 以内稳定、
        #   70 万以上开始下降（dotzlaw.com/insights/claude-code-14-context-lifecycle/）；Claude Code 约 96.7 万
        #   自动压缩（第三方说法，未经官方核实）。Anthropic 自己只说 1M 窗口下仍有 context rot、新任务开新会话
        #   （claude.com/resources/articles/using-claude-code-session-management-and-1m-context），没给数。
        #   本场合奏里一位成员在 70 万 token 时仍在正常交付（样本很少）。可靠程度：低到中。
        # 窗口小于 1M：窗口的 60% 和 85%，没有专门的依据，沿用 codex 的比例。
        # 窗口读不到（模型不在 Claude Code 的模型目录里）：不知道属于哪一种，按比例写，比例要窗口，所以不提醒。
        if window is None or window < 1_000_000:
            return ["ratio", 0.6], ["ratio", 0.85], "claude-small"
        return ["abs", 400_000], ["abs", 800_000], "claude"
    if program == "codex":
        # 窗口的 60% 和 85%。依据：多篇社区指南说在约 60% 时手动压缩或另开会话，比等自动压缩（约 90% 到 95%）
        # 效果好（codex.danielvaughan.com/2026/05/14/codex-cli-context-health-monitoring-compaction-telemetry-long-session-quality/）；
        # openai/codex issue #4106 有人报告约 22 万 token 时自动压缩后质量下降（github.com/openai/codex/issues/4106）。
        # 另有一篇读源码的文章称 codex 在窗口的 90% 自动压缩且不能关闭（针对 0.166.0，未核实当前版本）。可靠程度：低到中。
        return ["ratio", 0.6], ["ratio", 0.85], "codex"
    if program == "agy":
        # 120000 / 250000。依据：Google AI 开发者论坛 2026 年 11 月有帖子报告 Gemini 4 系列在 Antigravity 里超过约 12.8 万
        # token 后不加总结地丢掉最早的对话（自 11 月 17 日起），同一帖子说此前 30 万以上没问题
        # （discuss.ai.google.dev/t/gemini-4-family-silently-drops-context-beyond-128k-tokens-in-antigravity-since-nov-17/201849）；
        # 另有帖子抱怨自动压缩过于激进且不能调（wezzard.com/post/2026/11/making-antigravity-cli-usable-7276/）。
        # 只有一处报告，彼此还有出入。可靠程度：低。
        # 实测 agy 1.5.30 的窗口是 512000（/context 写 Auto-compact at 512.0k），两道线都低于它；线是绝对数，不随窗口变。
        # 但 agy 有时给一段对话报 256000 的窗口（会话库 gen_metadata 字段 4；本机约 2000 段对话里有 19 段），并在约 99%
        # 自己压缩：12-22 一位 agy 成员在 255732 token、窗口 256000 时收到第二道线提醒（「占窗口的 100%」），
        # 下一次调用就压缩到了 18517。所以第二道线最多到窗口的 85%：512000 时还是 250000，256000 时是 217600。
        return ["abs", 120_000], ["abs", 250_000, 0.85], "agy"
    if program == "grok":
        # 窗口的 50% 和 80%，窗口取自 grok 自己写在 signals.json 里的 contextWindowTokens（实测 grok 1.0.112 是 256000，
        # 即 128000 和 204800；不是写死的数）。没有找到社区给出的阈值；
        # Grok CLI 默认在窗口的 85% 自动压缩（第三方指南，aibusinessweekly.net/p/grok-context-window、
        # tokenade.net/en/articles/reduce-grok-cli-token-usage），第二道线定在它之前。可靠程度：很低，基本是按通用比例定的。
        return ["ratio", 0.5], ["ratio", 0.8], "grok"
    # pi 和其他程序：窗口的 50%（最多 500000）和 85%。没有任何社区数据，纯粹是通用比例。读不到窗口就不提醒。
    return ["ratio", 0.5, CAP_OTHER], ["ratio", 0.85], "other"


# 基础值表里的行，ens limits 和文档按这个顺序列出：（行的名字，程序，用来取基础值的窗口）
BASE_ROWS = [("claude", "claude", 1_000_000), ("claude-small", "claude", 200_000), ("codex", "codex", None),
             ("agy", "agy", None), ("grok", "grok", None), ("other", "pi", None)]


def program_of(agent: str | None) -> str:
    """成员的程序名：预设的名字，或者命令行第一个词去掉目录。"""
    first = (agent or "").split()
    return os.path.basename(first[0]) if first else "-"


# 用户自己设的 -----------------------------------------------------------------------------------


def parse_limit(raw) -> list | None:
    """一个提醒线的写法：整数是绝对 token 数，「40%」是比例，0 是关闭。写错的返回 None。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return ["abs", raw] if raw >= 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        try:
            if text.endswith("%"):
                value = float(text[:-1])
                return ["ratio", value / 100] if value >= 0 else None
            return ["abs", int(text)] if int(text) >= 0 else None
        except ValueError:
            return None
    return None


def settings_path() -> Path:
    return state_root() / "context-limits.json"


def read_settings() -> dict:
    """context-limits.json 的内容；没有、读不了、不是对象时是空的。"""
    try:
        data = json.loads(settings_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _setting(table: dict, program: str, names: list[str]):
    """表里这位成员适用的那一条：「程序:模型」优先（越长越优先），其次「程序」。返回（键，值）或 None。"""
    best = None
    for key, raw in table.items():
        prog, _, model = key.partition(":")
        if prog != program or not model or _pair(raw) is None:
            continue
        for name in names:
            # 整个名字相等，或者是名字里用 - 隔开的整段（opus 对得上 claude-opus-5-5）
            if name and (model == name or f"-{model}-" in f"-{name}-") and (best is None or len(model) > len(best[0])):
                best = (model, key, raw)
    if best:
        return best[1], best[2]
    if program in table and _pair(table[program]) is not None:
        return program, table[program]
    return None


def _pair(raw) -> tuple[list | None, list | None] | None:
    """一条设置的（第一道线，第二道线）；没写的那道是 None（用基础值）。写错的整条返回 None。"""
    if isinstance(raw, dict):
        first, second = parse_limit(raw["first"]) if "first" in raw else None, parse_limit(raw["second"]) if "second" in raw else None
        if ("first" in raw and first is None) or ("second" in raw and second is None) or not (first or second):
            return None
        return first, second
    one = parse_limit(raw)
    return (one, None) if one is not None else None


def environment_value() -> list | None:
    return parse_limit(os.environ.get("ENSEMBLE_CONTEXT_LIMIT", ""))


# 算出这位成员的线 ---------------------------------------------------------------------------------


def _tokens(spec: list | None, window: int | None) -> int | None:
    if not spec or spec == DISABLED:
        return None
    if spec[0] == "abs":
        return min(spec[1], int(window * spec[2])) if len(spec) > 2 and window else spec[1]
    if not window:
        return None
    n = int(window * spec[1])
    return min(n, spec[2]) if len(spec) > 2 else n


def resolve(agent: str | None, names: list[str], window: int | None) -> dict:
    """这位成员的提醒线。

    返回 {"first": token 数或 None, "second": token 数或 None, "source": "env"|"file"|"base",
          "specs": [第一道线的写法, 第二道线的写法], "key": 设置里命中的键或 None}。
    token 数是 None：线关了，或者线按比例定而窗口读不到。specs 是线的写法，换了窗口大小也不变，用来比较「线变了没有」。
    """
    program = program_of(agent)
    spec1, spec2, _ = base(program, window)
    source, key = "base", None
    user = None
    env = environment_value()
    if env is not None:
        source, user = "env", (env, None)
    else:
        found = _setting(read_settings(), program, names)
        if found:
            key, source, user = found[0], "file", _pair(found[1])
    if user:
        if any(spec and spec[1] == 0 for spec in user):  # 写了 0：两道线一起关
            spec1 = spec2 = DISABLED
        else:
            spec1, spec2 = user[0] or spec1, user[1] or spec2
    return {"first": _tokens(spec1, window), "second": _tokens(spec2, window), "source": source,
            "specs": [spec1, spec2], "key": key}


def spec_text(spec: list | None) -> str:
    if not spec:
        return "-"
    if spec == DISABLED:
        return msg("limit_off")
    if spec[0] == "abs":
        return str(spec[1]) + (msg("limit_abs_cap", f"{spec[2] * 100:g}") if len(spec) > 2 else "")
    text = msg("limit_ratio", f"{spec[1] * 100:g}")
    return text + (msg("limit_cap", spec[2]) if len(spec) > 2 else "")


def source_text(source: str) -> str:
    return msg({"env": "limit_src_env", "file": "limit_src_file", "base": "limit_src_base"}[source])


# 线变了要让用户知道 -----------------------------------------------------------------------------------


def seen_path() -> Path:
    return state_root() / "context-limits-seen.json"


def track(seen_now: dict[str, dict]) -> list[str]:
    """和上次记下的比，返回要发到看板上的变更说明；同时把这次的值记下。

    seen_now 是 {"程序:模型": {"specs": [...], "source": ...}}。第一次见到的键只记不发。
    不写文件的错误（状态目录只读）不影响提醒。
    """
    try:
        old = json.loads(seen_path().read_text())
        old = old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        old = {}
    notes, new = [], dict(old)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    for key, now in seen_now.items():
        before = old.get(key)
        if before is None:
            new[key] = {**now, "since": stamp}
        elif _same_lines(before, now):
            if (before.get("specs"), before.get("source")) != (now["specs"], now["source"]):
                new[key] = {**now, "since": before.get("since", stamp)}  # 只是写法变了（例如多了窗口上限的说明），不打扰
        else:
            notes.append(msg("limits_changed", key, spec_text(before["specs"][0]), spec_text(before["specs"][1]),
                             spec_text(now["specs"][0]), spec_text(now["specs"][1]), _reason(before.get("source"), now["source"])))
            new[key] = {**now, "since": stamp}
    if new != old:
        try:
            seen_path().parent.mkdir(parents=True, exist_ok=True)
            tmp = seen_path().with_suffix(".tmp")
            tmp.write_text(json.dumps(new, ensure_ascii=False, indent=1))
            os.replace(tmp, seen_path())
        except OSError:
            pass
    return notes


def _same_lines(before: dict, now: dict) -> bool:
    """两道线的数值和来源都没变；只有第三项（窗口上限的写法）不同时算没变。
    12-22 一场合奏里 [limits] 写「120000 → 120000，250000 → 250000」，用户无事可做。"""
    def core(entry):
        return [list(spec[:2]) if spec else spec for spec in entry.get("specs") or []], entry.get("source")
    try:
        return core(before) == core(now)
    except TypeError:
        return False


def _reason(before: str | None, now: str) -> str:
    if now == "env":
        return msg("limits_why_env")
    if now == "file":
        return msg("limits_why_file")
    return msg("limits_why_dropped") if before in ("env", "file") else msg("limits_why_upgrade")


def last_changed() -> dict[str, dict]:
    try:
        data = json.loads(seen_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def report() -> str:
    """ens limits 的输出：现在生效的线和最后一次变化的时间、用户自己设的、内置基础值。"""
    out = [msg("limits_intro")]
    seen = last_changed()
    out += ["", msg("limits_h_seen")]
    if seen:
        rows = [(msg("limits_col_key"), msg("limits_col_first"), msg("limits_col_second"), msg("limits_col_source"), msg("limits_col_since"))]
        for key in sorted(seen):
            v = seen[key]
            rows.append((key, spec_text(v["specs"][0]), spec_text(v["specs"][1]), source_text(v["source"]), v.get("since", "-")))
        out += table_lines(rows)
    else:
        out.append(msg("limits_none_seen"))
    out += ["", msg("limits_h_user", settings_path())]
    env = os.environ.get("ENSEMBLE_CONTEXT_LIMIT", "").strip()
    table = read_settings()
    if env:
        out.append(msg("limits_user_env", env) + ("" if environment_value() is not None else msg("limits_invalid")))
    for key, raw in table.items():
        out.append(f"{key}: {json.dumps(raw, ensure_ascii=False)}" + ("" if _pair(raw) is not None else msg("limits_invalid")))
    if not env and not table:
        out.append(msg("limits_none_user"))
    out += ["", msg("limits_h_base")]
    rows = [(msg("limits_col_row"), msg("limits_col_first"), msg("limits_col_second"), msg("limits_col_reliability"))]
    for name, program, window in BASE_ROWS:
        first, second, _ = base(program, window)
        rows.append((msg(f"limit_row_{name}"), spec_text(first), spec_text(second), msg(f"limit_rel_{name}")))
    out += table_lines(rows)
    out += ["", msg("limits_foot")]
    return "\n".join(out)
