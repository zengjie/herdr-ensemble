"""场记。每次判断只用传入的看板、名册、任务和上次的记录。"""
import re
from dataclasses import dataclass, field, replace

from .messages import msg
from .ops import questions
from .store import CONDUCTOR, parse_mentions

INTERVAL = 180
REPEAT_TICKS = 3
MAX_ALERTS = 3
DORMANT_TICKS = 5
MAX_ENTRIES = 10  # 一条场记帖里最多列这么多任务或成员，其余只给个数
MAX_CHARS = 1200  # 整条场记帖的字数上限（含 @指挥 和 [stall]）
_TASK_RANK = {"returned": 0, "claimed": 1, "reported": 2, "open": 3}  # 其他状态（accepted 等）排在后面


def _capped(items: list[str], sep: str) -> str:
    """最多列 MAX_ENTRIES 项，其余写成「另有 N 项」。"""
    shown = sep.join(items[:MAX_ENTRIES])
    return shown + msg("more_entries", sep, len(items) - MAX_ENTRIES) if len(items) > MAX_ENTRIES else shown


def _cap_text(text: str) -> str:
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS - 1].rstrip() + "…"


@dataclass(frozen=True)
class History:
    tick: int = 0
    alerts: dict = field(default_factory=dict)  # 卡点 -> (累计提醒次数，上一次提醒的轮次)
    snapshot: tuple = ()
    unchanged: int = 0
    dormant: bool = False


def _since(post):
    return msg("waiting_since", post['seq'], post['time'][-8:-3])


def _chain(posts, members, tasks):
    """只追踪最新帖明确说在等谁的成员，或任务清单中尚未解除的依赖。"""
    edges = {}
    latest = {p["agent"]: p for p in posts if p["agent"] in members}
    for name, p in latest.items():
        match = re.search(r"(?:等(?:待)?|waiting for)\s*@?([a-z0-9_-]+)", p["text"])
        if match and match[1] in members and match[1] != name:
            edges[name] = match[1], p
    owners = {t["id"]: t["owner"] for t in tasks if t["state"] in ("claimed", "returned")}
    briefs = {p["seq"]: p for p in posts if p.get("task")}
    for task in tasks:
        name = owners.get(task["id"])
        brief = briefs.get(task["brief_seq"])
        if name not in members or not brief or name in edges:
            continue
        for dep in task["blocked_by"]:
            if owners.get(dep) in members and owners[dep] != name:
                edges[name] = owners[dep], brief
                break
    if not edges:
        return None
    # 从没人等的成员往下追；遇到环时列出整圈，不指定一个虚假的源头。
    targets = {target for target, _ in edges.values()}
    name = next((n for n in edges if n not in targets), next(iter(edges)))
    path = {}
    while name in edges and name not in path:
        target, post = edges[name]
        path[name] = msg("wait_link", _since(post), name, target)
        name = target
    end = msg("cycle", name) if name in path else msg("source", name)
    links = [*path.values()]
    if len(links) > MAX_ENTRIES:
        links = [*links[:MAX_ENTRIES], msg("more_entries", "", len(links) - MAX_ENTRIES).strip()]
    return ("chain", tuple(path.values())), CONDUCTOR, msg("chain_sep").join([*links, end]) + msg("period")


def _reason(posts, members, tasks, states, history):
    unread = [p for p in posts if p["agent"] != CONDUCTOR
              and p["seq"] > members[CONDUCTOR]["last_read_seq"]]
    if unread:
        missed = [p for p in unread if CONDUCTOR not in p["mentions"]]
        pending = missed or unread
        refs = _capped([msg("post_ref", p["seq"], p["agent"]) for p in pending], msg("separator"))
        why = msg("missed") if missed else msg("unseen")
        return ("unread", pending[0]["seq"]), CONDUCTOR, msg("pending_posts", refs, why, pending[0]['time'][-8:-3])

    replied = {p["agent"]: p["seq"] for p in posts}
    for p in posts:
        for name in p["mentions"]:
            if name == CONDUCTOR or name not in members or p["seq"] <= replied.get(name, 0):
                continue
            key = ("mention", name, p["seq"])
            if key in history.alerts:
                return key, CONDUCTOR, (
                    msg("escalate", _since(p), name, states[name]))
            return key, name, msg("reminder", _since(p))

    chain = _chain(posts, members, tasks)
    if chain:
        return chain
    # 读得最少的成员排在前面；任务先列还没验收的，其余只给个数
    lagging = sorted(members.items(), key=lambda item: item[1]["last_read_seq"])
    progress = _capped([msg("progress", n, m['last_read_seq'], replied.get(n, 0)) for n, m in lagging], msg("separator"))
    task_states = tuple((t["id"], t["state"]) for t in tasks)
    ranked = sorted(task_states, key=lambda item: _TASK_RANK.get(item[1], len(_TASK_RANK)))
    summary = _capped([f"{tid} {state}" for tid, state in ranked], msg("separator")) or msg("none")
    since = _since(posts[-1])
    return ("summary", tuple(members), task_states), CONDUCTOR, msg("stalled", since, progress, summary)


def check(history: History, posts, members, tasks, states) -> tuple[History, str | None]:
    """每次调用算一轮。场记自己的提醒不算新进展，也不制造新的未读或点名。"""
    if questions(posts):
        return History(dormant=True), None
    posts = [p for p in posts if p["agent"] != msg("scribe")]
    for i in reversed(range(len(posts))):
        p = posts[i]
        if p["agent"] == CONDUCTOR and p["text"].startswith("[done]") and not parse_mentions(p["text"]):
            posts = posts[i + 1:]
            break
    if len(members) <= 1 or not posts:
        return History(dormant=True), None

    snapshot = (posts[-1]["seq"], states)
    same = history.snapshot == snapshot
    working = "working" in states.values()
    history = replace(history, tick=history.tick + 1, snapshot=snapshot, dormant=False,
                      unchanged=history.unchanged + 1 if same and not working else 0)
    if working:
        return history, None

    key, target, message = _reason(posts, members, tasks, states, history)
    count, last = history.alerts.get(key, (0, 0))
    if count >= MAX_ALERTS:
        return replace(history, dormant=history.unchanged >= DORMANT_TICKS), None
    # 第一次催本人，下一轮转告指挥，合计也不超过三次。
    escalate = key[0] == "mention" and count == 1
    if count and same and not escalate and history.tick - last < REPEAT_TICKS:
        return history, None
    alerts = {**history.alerts, key: (count + 1, history.tick)}
    return replace(history, alerts=alerts), _cap_text(f"@{target} [stall] {message}")
