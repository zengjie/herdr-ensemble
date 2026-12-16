"""Only explicitly supplied, checked captions or built-in lines may leave the ensemble."""
from collections import Counter
from datetime import date
import re
import sys
import unicodedata
from pathlib import Path

from . import play, usage
from .messages import language, msg
from .store import EnsembleError


SPEED = 180  # pixels per second
MAX_WIDTH = 520
_VISIBLE = (1080 + MAX_WIDTH) / SPEED


def check(text, names, cover=False):
    if not isinstance(text, str):
        return "line"
    normalized = unicodedata.normalize("NFKC", text).casefold()
    if not text.strip() or any(unicodedata.category(c).startswith("C") for c in text):
        return "line"
    if re.search(r"[^\s@]+@[^\s@]+", normalized):
        return "email"
    if re.search(r"(?:https?:|www\.|[a-z0-9-]+\.[a-z]{2,}|\d+\.\d+\.\d+\.\d+)", normalized):
        return "url"
    if "/" in normalized or "\\" in normalized:
        return "path"
    if re.search(r"(?<![a-z0-9])t\d+|terminal[-: ]*\d+", normalized):
        return "terminal"
    # Exempt standalone cheers, never numeric fragments of IDs like E-666666.
    for_ids = re.sub(r"(?<![a-z0-9_#-])(?:23{2,}|6{3,}|8{3,})(?![a-z0-9_-])", " ", normalized)
    if re.search(r"[0-9a-f]{8,}|\d{6,}|[a-z]+-\d+|#\d+|[a-z0-9_-]{20,}", for_ids):
        return "id"
    for name in names:
        if name and name in normalized:
            return "name", name
    if sum(5 if unicodedata.east_asian_width(c) in ("W", "F") else 2 for c in text) > (400 if cover else 120):
        if cover:
            return "cover_length"
        return "length"
    return None


def private_names(e):
    meta = e.meta()
    members = [name for name in e.members() if name == "conductor" or not re.fullmatch("[a-z]+", name)]
    names = [*members, Path(meta.get("cwd", "")).name, e.path.name, meta.get("title", "")]
    return sorted({unicodedata.normalize("NFKC", s).casefold() for s in names}, key=len, reverse=True)


def motif(e, data):
    if data.get("cover_date") == date.today().isoformat() and not check(data.get("cover"), private_names(e), True):
        return data["cover"]
    return ""


def missing(e, data):
    names = private_names(e)
    if check(data.get("share_title"), names):
        yield "title"
    for task in data["tasks"]:
        if task["state"] == "accepted" and check(task.get("quip"), names):
            yield task["id"]


def save(e, key, text):
    if key is None:
        for field in missing(e, e.tasks()):
            print(field)
        return 0
    batch = key == "-" and text is None
    if batch:
        from . import ops
        pairs = [line.partition("\t")[::2] for line in ops.read_piped().splitlines()]
    elif key != "-" and text is not None:
        pairs = [(key, text)]
    else:
        raise EnsembleError(msg("quip_usage"))
    rejected = []
    with e.lock():
        names = private_names(e)
        data = e.tasks()
        tasks = {task["id"]: task for task in data["tasks"]}
        for row, (key, value) in enumerate(pairs, 1):
            if not key or (batch and not value):
                rejected.append(msg("quip_bad_row", row, key if key in tasks or key in ("title", "cover") else ""))
                continue
            if key not in ("title", "cover") and key not in tasks:
                rejected.append(msg("no_task", key))
                continue
            rule = check(value, names, key == "cover")
            if rule:
                rule_name, detail = rule if isinstance(rule, tuple) else (rule, None)
                if (invocation := usage.current.get()) is not None:
                    invocation.refusal_rules.add(rule_name)
                reason = msg("quip_" + rule_name) + (f" {detail}" if detail else "")
                rejected.append(msg("quip_refused", key, reason))
                continue
            if key == "cover":
                data.update(cover=value.strip(), cover_date=date.today().isoformat())
            elif key == "title":
                data["share_title"] = value.strip()
            else:
                tasks[key]["quip"] = value.strip()
        saved = len(pairs) - len(rejected)
        if saved:
            e.save_tasks(data)
    for reason in rejected:
        print(reason, file=sys.stderr)
    if batch:
        print(msg("quip_summary", saved, len(rejected)), file=sys.stderr if rejected else sys.stdout)
    return int(bool(rejected))


# No interpolation of task titles, names, posts or free-form state.
_LINES = {
    "accepted": [
        ("妙啊", "Nailed it. Applaud in time, please."),
        ("这波我给满分", "Passed! Pretend that was take one."),
        ("过了过了过了！", "The eraser can finally retire."),
        ("我就眨了下眼", "This note just clocked out."),
        ("泪目，居然真过了", "Done. Time for a victory chair spin."),
        ("这一拍封神", "Stamp this bar with a big gold star."),
        ("耳机党狂喜", "Even the metronome nodded."),
        ("爷青回", "Stuck the landing. Coffee still in cup."),
        ("手速跟上了吗", "One fresh bar, packed to go."),
        ("一键三连安排上", "Pinned the full stop to the score."),
        ("卡点狂魔实锤", "Half a ding still counts as a bell."),
        ("这段建议反复观看", "That bow nearly threw my back out."),
        ("舒服了", "Two ears, two votes in favor."),
        ("awsl", "That note tucked its tail in neatly."),
        ("听懂掌声", "Put the last sour note to bed."),
        ("这谁顶得住啊", "This beat made the photo album."),
        ("课代表出来划重点", "Last stop at the bar line."),
        ("节拍器直呼内行", "A perfect score while nobody looked."),
        ("233333", "Right on the beat with both feet."),
        ("有内味儿了", "Good enough for an alarm clock."),
        ("这个过场我能看十遍", "Applause break. Palms need a rest."),
        ("太丝滑了吧", "The last note found a seat."),
        ("不懂就问，能单曲循环吗", "That bar sounds like payday."),
        ("恭喜解锁下一拍", "Passed! Have a rest. A musical one."),
    ],
    "claimed": [
        ("进度条动了！", "Tightening the last note."),
        ("在做了在做了", "Inspiration is tying its shoes."),
        ("这蓄力有点东西", "Let it simmer for two more beats."),
        ("蹲一个后续", "Sleeves up. Looking for the beat."),
        ("别眨眼，还在读条", "Still playing. Leave the stand up."),
        ("加载中，弹幕护体", "Long note. Taking a breath."),
    ],
    "reported": [
        ("交卷了！蹲分", "Handed in. Hoping for a check mark."),
        ("前排出售小板凳", "Ready for review. Listen while hot."),
        ("等一个全票通过", "Hands off the keys. Awaiting scores."),
        ("审核中，呼吸暂停", "Score submitted. Puppy eyes on."),
        ("阅卷老师请就位", "All ears for the verdict."),
        ("这题我押过", "Fresh from the oven. Mind your fingers."),
        ("盯住那个对勾", "Peeking over the pass mark."),
        ("坐等开奖", "Ticket ready. Can I pass?"),
        ("紧张得我把音量调小了", "Pen capped. Fingers crossed."),
        ("快让我康康结果", "Homework is in. Take your time."),
        ("交卷区打卡", "One demo with a smile on the side."),
    ],
    "returned": [
        ("好家伙，又返场", "Encore! Up a semitone this time."),
        ("弹幕护体", "Again! That was the warm-up."),
        ("再来亿遍", "Back to the practice room we go."),
        ("这不就有二周目了", "The ears demand another take."),
        ("谁按的回放", "The eraser is back on duty."),
        ("升号一出就知道要重来", "Hold the applause. Turn back a page."),
    ],
}


def captions(e, data, staff, no_title, no_danmaku):
    names = private_names(e)
    title = data.get("share_title", "")
    if check(title, names):
        title = msg("share_default_title")
    stored = {t["id"]: t.get("quip", "") for t in data["tasks"]}
    lines = []
    recent = {}
    now = next_start = 0.0
    if not no_danmaku:
        zh = language.get() == "zh"
        # Only count return events. Never interpolate the post text.
        returns = Counter(p.get("task") for p in e.posts() if p.get("kind") == "return") if zh else {}
        dropped = sum(t["state"] == "dropped" for t in data["tasks"])
        for i, ((_, state, key, *_), (_, beats, _, _, rest)) in enumerate(zip(staff, play.score(staff))):
            now += rest * 60 / play.TEMPO
            start = now
            now += beats * 60 / play.TEMPO
            # Avoid crowding the six lanes. In fast runs, show every other eighth note.
            finale = zh and i == len(staff) - 1
            if not finale and (state not in _LINES or start < next_start):
                continue
            recent = {line: end for line, end in recent.items() if end > start}
            line = stored[key]
            if check(line, names) or line in recent or (zh and line == "完结撒花！"):
                line = ""
            if finale:
                if lines and start < next_start:
                    lines.pop()
                line = "完结撒花！"
            elif zh and not line:
                count = returns.get(key, 0)
                if count >= 2:
                    line = f"好家伙，退回{count}次的名场面"
                elif i == 0:
                    line = "前排！火钳刘明"
                elif any(returns.get(n.id) for n in staff[i+1:i+3]) and "前方高能" not in recent:
                    line = "前方高能"
                elif dropped:
                    line = f"跳过的{dropped}个？下次一定"
                    dropped = 0
                elif i % 10 == 0:
                    line = f"第{i+1}个音符打卡"
                else:
                    line = ""
            if not line or line in recent:
                choices = _LINES[state]
                number = int(key.split("-")[-1])
                for offset in range(len(choices)):
                    line = choices[(number + offset) % len(choices)][0 if zh else 1]
                    if line not in recent:
                        break
                else:
                    # A long run of a single state can exhaust its pool.
                    continue
            lines.append((i, line))
            recent[line] = start + _VISIBLE
            next_start = start + 0.55
    return "" if no_title else title, lines
