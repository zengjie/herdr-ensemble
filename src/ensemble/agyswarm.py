"""agy 指挥对话里的 swarm（用户在 agy 里输入 /swarm 开的）：只读它的文件，判断它是否在跑。

agy 把 swarm 放在 ~/.gemini/antigravity-cli/brain/<指挥对话编号>/.system_generated/swarm/：
  swarm.json    版本、swarm 编号、创建时间
  members.json  标题和每个成员（conversation_id、role、phase、killed、workspace_mode）
  board.jsonl   swarm 自己的看板，一行一帖
每个成员是一段自己的 agy 对话，库文件 conversations/<conversation_id>.db。
格式是 agy 的预览功能，没有版本保证：读不到、字段不对都当作没有 swarm，不报错。

「在跑」：swarm.json 在，协调者和至少一位成员没被 kill 且 phase 是 RUNNING，
并且 members.json、board.jsonl 或某位成员的对话库在最近 RECENT 秒内动过
（监视成员每几分钟会醒一次，members.json 随之更新，所以空闲的 swarm 也不会很快被当成停了）。
「在干活」的成员：对话库（含 -wal）在最近 WORKING 秒内写过。
场记把结果写进 <状态目录>/agy-swarm.json，看板读它（看板不去读 agy 的目录）。
依据和实测见 notes/E-179-agyswarm-1541.md。
"""
from __future__ import annotations

import json
import os
import time
from contextlib import suppress
from pathlib import Path

from . import context
from .store import CONDUCTOR, Ensemble

FILE = "agy-swarm.json"
RECENT = 300
WORKING = 120
# 监视和解说成员不改文件；其余成员用 inherit 就直接改指挥主目录里的文件
READ_ONLY = ("monitor", "narrator")
LAST_POSTS = 3       # 换班时交给新一班的 swarm 看板帖数
POST_WIDTH = 240
ORPHAN_QUIET = 1800  # 协调者换掉之后这么久没有任何写入，才算没人协调（看板给用户一行）


def _home() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def _mtime(path: Path) -> float:
    with suppress(OSError):
        return path.stat().st_mtime
    return 0.0


def _conversation(e: Ensemble) -> str | None:
    """指挥现在这段 agy 对话的编号；指挥不是 agy 或还没测到时返回 None。"""
    conductor = e.members().get(CONDUCTOR) or {}
    entry = context.load(e).get("conductor") or {}
    if entry.get("agent") != "agy" or not entry.get("path") or entry.get("terminal") != conductor.get("terminal"):
        return None
    return Path(entry["path"]).stem or None


def scan(e: Ensemble, now: float | None = None) -> dict | None:
    """这位指挥对话里正在跑的 swarm 的概况；没有 swarm、已经停了、读不懂都返回 None。"""
    now = time.time() if now is None else now
    conversation = _conversation(e)
    if not conversation:
        return None
    folder = _home() / "brain" / conversation / ".system_generated" / "swarm"
    try:
        swarm = json.loads((folder / "swarm.json").read_text())
        data = json.loads((folder / "members.json").read_text())
        roster = data["members"]
        if not isinstance(roster, dict):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    live = {n: m for n, m in roster.items()
            if isinstance(m, dict) and not m.get("killed") and m.get("phase") == "RUNNING"}
    workers = {n: m for n, m in live.items() if m.get("role") != "coordinator"}
    if not workers or not any(m.get("role") == "coordinator" for m in live.values()):
        return None
    stamps, working = [_mtime(folder / "members.json"), _mtime(folder / "board.jsonl")], 0
    for m in workers.values():
        db = _home() / "conversations" / f"{m.get('conversation_id')}.db"
        at = max(_mtime(db), _mtime(db.with_name(db.name + "-wal")))
        stamps.append(at)
        working += now - at <= WORKING
    if now - max(stamps) > RECENT:
        return None
    posts = 0
    with suppress(OSError):
        with (folder / "board.jsonl").open("rb") as f:
            posts = sum(1 for line in f if line.strip())
    inherit = sorted(n for n, m in workers.items() if m.get("workspace_mode") == "inherit" and n not in READ_ONLY)
    return {"id": swarm.get("swarm_id") if isinstance(swarm, dict) else None, "title": str(data.get("title") or ""),
            "members": len(workers), "working": working, "posts": posts, "inherit": inherit}


def running(e: Ensemble) -> bool:
    return scan(e) is not None


def _folder(conversation: str) -> Path:
    return _home() / "brain" / conversation / ".system_generated" / "swarm"


def _roster(folder: Path) -> tuple[dict, dict] | None:
    try:
        swarm = json.loads((folder / "swarm.json").read_text())
        data = json.loads((folder / "members.json").read_text())
        if not isinstance(data.get("members"), dict):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return (swarm if isinstance(swarm, dict) else {}), data


def _last_posts(folder: Path, count: int = LAST_POSTS) -> list[dict]:
    """swarm 自己看板的最后几帖：{"seq", "agent", "text"}（text 截成一行）。"""
    try:
        lines = [ln for ln in (folder / "board.jsonl").read_text().splitlines() if ln.strip()][-count:]
    except OSError:
        return []
    out = []
    for ln in lines:
        with suppress(ValueError, TypeError, AttributeError):
            p = json.loads(ln)
            text = " ".join(str(p.get("text") or "").split())
            out.append({"seq": p.get("seq"), "agent": str(p.get("agent") or ""),
                        "text": text if len(text) <= POST_WIDTH else text[:POST_WIDTH - 1] + "…"})
    return out


def snapshot(e: Ensemble, now: float | None = None) -> dict | None:
    """换班前记下指挥对话里正在跑的 swarm：编号、标题、目录、成员（名字、角色）和它看板的最后几帖。
    换掉指挥的对话，这个 swarm 就没有协调者了；新一班的第一条消息靠这份记录说清楚（handover_text）。"""
    found = scan(e, now)
    conversation = _conversation(e)
    if not found or not conversation:
        return None
    folder = _folder(conversation)
    got = _roster(folder)
    if not got:
        return None
    roster = got[1]["members"]
    members = [{"name": n, "role": str(m.get("role") or ""), "phase": str(m.get("phase") or "")}
               for n, m in roster.items() if isinstance(m, dict) and m.get("role") != "coordinator"
               and not m.get("killed") and m.get("phase") == "RUNNING"]
    return {**found, "folder": str(folder), "coordinator": conversation, "roster": members,
            "last_posts": _last_posts(folder)}


def handover_text(snap: dict | None) -> str:
    """新一班第一条消息里关于没人协调的 swarm 的一段（英文，只给 agent 看）。"""
    from .messages import agent_msg

    if not snap:
        return ""
    names = ", ".join(f"{m['name']} ({m['role']})" if m.get("role") and m["role"] != "worker" else m["name"]
                      for m in snap.get("roster") or []) or "-"
    title = f" “{snap['title']}”" if snap.get("title") else ""
    lines = [agent_msg("swarm_orphan_head", title, snap.get("id") or "-", len(snap.get("roster") or []), names,
                       snap.get("folder") or "-")]
    for p in snap.get("last_posts") or []:
        lines.append(f"  - #{p.get('seq')} {p.get('agent')}: {p.get('text')}")
    lines.append(agent_msg("swarm_orphan_tail"))
    return "\n".join(lines)


def orphans(e: Ensemble, now: float | None = None) -> list[dict]:
    """这场指挥换下来的 agy 对话里没人协调的 swarm：成员还有 RUNNING 的，协调者是那段旧对话（不是指挥现在的），
    swarm 的文件和成员对话 ORPHAN_QUIET 秒没动过。旧对话来自 ensemble.json 的 past_conversations（每次换班记下）
    和自动换班记录里换下来的那段。每个 {"id", "title", "members", "names", "last", "folder"}。"""
    now = time.time() if now is None else now
    meta = e.meta()
    current = _conversation(e)
    paths = list(meta.get("past_conversations") or [])
    auto = meta.get("auto_shift") or {}
    if auto.get("state") == "done" and auto.get("path"):
        paths.append(auto["path"])
    out, seen = [], set()
    for path in paths:
        conversation = Path(str(path)).stem
        if not conversation or conversation == current or conversation in seen:
            continue
        seen.add(conversation)
        folder = _folder(conversation)
        got = _roster(folder)
        if not got:
            continue
        swarm, data = got
        roster = data["members"]
        coordinator = next((m for m in roster.values() if isinstance(m, dict) and m.get("role") == "coordinator"), None)
        if not coordinator or coordinator.get("conversation_id") != conversation:
            continue
        live = {n: m for n, m in roster.items() if isinstance(m, dict) and m.get("role") != "coordinator"
                and not m.get("killed") and m.get("phase") == "RUNNING"}
        if not live:
            continue
        stamps = [_mtime(folder / "members.json"), _mtime(folder / "board.jsonl")]
        for m in live.values():
            db = _home() / "conversations" / f"{m.get('conversation_id')}.db"
            stamps.append(max(_mtime(db), _mtime(db.with_name(db.name + "-wal"))))
        last = max(stamps)
        if now - last < ORPHAN_QUIET:
            continue
        out.append({"id": swarm.get("swarm_id"), "title": str(data.get("title") or ""), "members": len(live),
                    "names": sorted(live), "last": last, "folder": str(folder)})
    return out


def refresh(e: Ensemble, now: float | None = None) -> dict | None:
    """把 scan 的结果和没人协调的 swarm（orphans）写进 agy-swarm.json（两样都没有就删掉它）；内容没变时不重写。"""
    now = time.time() if now is None else now
    found = scan(e, now)
    path = e.path / FILE
    try:
        lost = orphans(e, now)
        if found is None and not lost:
            path.unlink(missing_ok=True)
            return None
        try:
            before = e._read(FILE, {})
        except ValueError:
            before = {}
        if before.get("swarm") != found or before.get("orphans", []) != lost or now - float(before.get("at") or 0) > 30:
            e._write(FILE, {"swarm": found, **({"orphans": lost} if lost else {}), "at": now})
    except (OSError, ValueError, TypeError):
        pass
    return found
