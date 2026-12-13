"""用用户自己的交付记录看「对话多长时开始被打回得多」。

每次指挥验收（ens accept）或打回（ens return）一个任务，往状态根目录的 context-stats.jsonl 追加一行，跨合奏累积：

    {"time": "...", "agent": "claude", "model": "claude-opus-5-5", "effort": "high",
     "tokens": 312000, "window": 1000000, "ratio": 0.312, "result": "accepted" 或 "returned"}

tokens 是成员发 [done] 那一刻它的对话长度（读不到会话文件的成员没有这一行）。不含任务标题、帖子或任何正文。

ens stats 按程序和模型分组、按对话长度分档，列出交付次数和打回率。打回率受任务难易、说明写得清不清楚、
审阅标准等很多因素影响，只是参考，不能当成因果。

ens 永远不根据这些数据自己改提醒线：看到某一档打回率明显偏高、样本也够时，只在输出里给出建议值，
由指挥用 ens ask 去问用户，用户同意后自己改 context-limits.json。「明显偏高」的判断办法（故意保守）：

    这一档至少 5 次交付，比它短的各档合起来至少 10 次交付，
    并且这一档的打回率比短的各档高出 30 个百分点以上、同时至少是它们的 2 倍。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import context, limits
from .messages import msg
from .store import Ensemble, state_root, table_lines

MIN_SAMPLE = 5  # 一档少于这么多次交付，不算打回率
MIN_BASELINE = 10  # 拿来比较的、比它短的各档合起来至少这么多次
MIN_GAP = 0.30  # 打回率至少高出这么多
MIN_FACTOR = 2.0  # 并且至少是比较对象的这么多倍
BIN = 100_000


def path() -> Path:
    return state_root() / "context-stats.jsonl"


def delivery(e: Ensemble, who: str) -> dict | None:
    """成员发 [done] 这一刻的（程序、模型、强度、对话长度、窗口）；量不到返回 None。"""
    m = e.members().get(who)
    got = context.measure(e, who, m) if m else None
    if not got:
        return None
    return {"agent": limits.program_of(m["agent"]), "model": m.get("model") or got.get("model") or "-",
            "effort": m.get("effort") or "-", "tokens": got["tokens"], "window": got.get("window")}


def record(task: dict, result: str) -> None:
    """验收或打回时追加一行。任务没有交付时的记录（旧任务、读不到会话文件）就不记。写不进去不影响验收。"""
    d = task.get("delivered")
    if not d or d.get("tokens") is None:
        return
    row = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), **{k: d[k] for k in ("agent", "model", "effort", "tokens", "window")},
           "ratio": round(d["tokens"] / d["window"], 3) if d.get("window") else None, "result": result}
    try:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode())
        finally:
            os.close(fd)
    except OSError:
        pass


def load() -> list[dict]:
    rows = []
    try:
        with open(path(), encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("tokens"), int) and row.get("result") in ("accepted", "returned"):
                    rows.append(row)
    except OSError:
        pass
    return rows


def _rate(rows: list[dict]) -> float:
    return sum(r["result"] == "returned" for r in rows) / len(rows)


def suggestion(rows: list[dict], size: int) -> tuple[int, list[dict], list[dict]] | None:
    """这个程序和模型的记录里，第一个「打回率明显偏高」的档：（档的下界，这一档的记录，比它短的记录）。没有就是 None。"""
    bins: dict[int, list[dict]] = {}
    for r in rows:
        bins.setdefault(r["tokens"] // size, []).append(r)
    for b in sorted(bins):
        here = bins[b]
        shorter = [r for r in rows if r["tokens"] // size < b]
        if len(here) < MIN_SAMPLE or len(shorter) < MIN_BASELINE:
            continue
        mine, base = _rate(here), _rate(shorter)
        if mine - base >= MIN_GAP and mine >= MIN_FACTOR * base:
            return b * size, here, shorter
    return None


def report(size: int = BIN) -> str:
    rows = load()
    if not rows:
        return msg("stats_empty", path())
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        groups.setdefault((r["agent"], r["model"]), []).append(r)
    out = [msg("stats_intro", len(rows), path()), msg("stats_caveat")]
    advice = []
    for (agent, model), rs in sorted(groups.items()):
        out += ["", f"{agent} {model}"]
        bins: dict[int, list[dict]] = {}
        for r in rs:
            bins.setdefault(r["tokens"] // size, []).append(r)
        table = [(msg("stats_col_len"), msg("stats_col_n"), msg("stats_col_returned"), msg("stats_col_rate"))]
        for b in sorted(bins):
            here = bins[b]
            back = sum(r["result"] == "returned" for r in here)
            rate = f"{back * 100 // len(here)}%" if len(here) >= MIN_SAMPLE else msg("stats_too_few", MIN_SAMPLE)
            table.append((f"{context.kilo(b * size)}–{context.kilo((b + 1) * size)}", str(len(here)), str(back), rate))
        out += ["  " + line for line in table_lines(table)]
        found = suggestion(rs, size)
        if found:
            low, here, shorter = found
            window = next((r["window"] for r in reversed(rs) if r.get("window")), None)
            current = limits.resolve(agent, [model], window)["first"]
            if current is None or low < current:
                advice.append(msg("stats_advice", agent, model, context.kilo(low), f"{_rate(here) * 100:.0f}", len(here),
                                  f"{_rate(shorter) * 100:.0f}", len(shorter),
                                  msg("stats_advice_now", current) if current else msg("stats_advice_unknown"),
                                  f"{agent}:{model}", low))
    if advice:
        out += ["", msg("stats_advice_head"), *advice]
    return "\n".join(out)
