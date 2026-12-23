"""Things a member's [done] post says it did not verify, and what the conductor decided about each.

A [done] post carries them in a form ens can read: `ens post --unverified "item"` (repeatable) or
`--all-verified`. They are stored on the post as `unverified` (a list; an empty list means "declared
nothing") and written at the end of the post text as a marked block. A post without the field is
"undeclared": ens then looks for phrases such as 未验证 or "not verified" in the text (the fallback).

`ens accept` refuses until each item has a decision: verified by the conductor now, sent to a task
(an existing one, or a new one the same command creates), or left for the user with the action the user
takes. Items sent to a task and items left for the user are kept in deliverable.json under
`open_unverified`, each with an owner ("user" or the task id), so the board, `ens deliverable` and a shift
handover show them until `ens unverified` closes them. The same item reported again for a later release is
merged into the open one instead of becoming a new U-n. Items close themselves when their follow-up task or
the task that fixes their defect is accepted, and the newest item left for the user of a kind of check (a real
iPhone, listening by a person...) replaces the older ones of that kind (settle, below). A note for the user
that only tells them something ("请用户知悉") is not an action and is refused like a note that names no one.

A defect someone saw (an error, a failure, a wrong behaviour) is not an unverified item. Members mark it
with `ens post --defect "..."`; a post without that field is searched for phrases such as "is not
defined", 报错 or FAIL (DEFECT below). `ens accept` refuses until each defect goes to a fix task (a new one
or an existing one) or the conductor writes why it is not a defect, and an unverified item that reads like
a defect cannot be left for the user.

What the user sees (E-165). An item left for the user is a check of what is delivered now, written as
"what to do; pass: what a pass looks like" (optionally "open: <URL or build>" first; without it the
deliverable's way to open is shown), so the board can show what to open, what to do and what a pass is.
Optional follow-ups and suggestions (buy data, run ads, after the user picks a design, once something is
built) are not checks: `--item-later` keeps them in deliverable.json under `suggestions`, which never count as
waiting for the user, and an --item-left note that reads like one (LATER) is refused. Items kept before this
rule are sorted the same way by settle. The user closes a check on the board: "looked, fine", "something is
wrong" (the words go to the conductor as a mention) or "none of these need checking" (all, recorded as the
user's decision); the board runs `ens unverified ... --user` for that (close_by_user).
"""

from __future__ import annotations

import difflib
import re

from .messages import msg
from .store import Ensemble, EnsembleError

# Phrases that say something was not checked. A line that also says nothing was left out
# ("未验证项：无", "not verified: none") is not a hit.
PHRASES = re.compile(
    r"未验证|未核实|未实测|未实看|未测试|未复核|未能验证|没能验证|无法验证|没有验证|没验证|尚未验证|仍未验证|"
    r"未独立|暂不声称|无法证明|不能证明|未能证明|"
    r"未做[^。；;\n]{0,24}(?:真机|真人|浏览器|真窗口|真实|验收|试玩|测试)|没做[^。；;\n]{0,24}(?:真机|真人|真窗口|真实|验收)|"
    r"未(?:开|运行|启动)[^，。；,;\n]{0,8}(?:真机|真终端|真窗口|真实|浏览器)|没(?:有)?在真窗口|待真机|"
    r"没有在真机|没在真机|未在[^，。；,.;\n]{0,10}(?:真机|实看|浏览器|线上|真实)|"
    r"\bnot\s+(?:verified|tested|checked|confirmed)\b|\bunverified\b|\buntested\b|\bunchecked\b|"
    r"\b(?:could\s*n[o']t|can[no']{1,2}t|did\s*n[o']t|have\s*n[o']t|was\s+not\s+able\s+to)\s+"
    r"(?:\w+\s+){0,2}?(?:verify|verified|check|checked|test|tested|confirm|confirmed)\b",
    re.I)
NOTHING = re.compile(r"(?:[:：]|\bis\b|\bare\b|为)\s*(?:无|没有|none|nothing|n/a|no\b)|^\W*(?:无|没有|none|nothing)\W*$|"
                     r"\b(?:nothing|none)\b[^.\n]{0,20}\b(?:un\w+|not\s+\w+)\b|(?:没有|无)[^，。；\n]{0,6}未验证", re.I)
SENTENCE = re.compile(r"(?<=[。；;！？!?])|(?<=\.)\s+")
MAX_ITEMS = 8
LINE_CAP = 240

# Phrases that say something was seen to go wrong. Tuned on 319 member posts of a real ensemble
# (tests/data/defect_posts.json): a hit right after a word such as 无, 零, "no" or "0", or right before
# "0" or "[]", is a count of none, and a clause that says it was fixed is not a defect either.
DEFECT = re.compile(
    r"\bis\s+not\s+defined\b|\b(?:Type|Reference|Syntax|Range)Error\b|\bUncaught\b|\bcrash(?:es|ed|ing)?\b|"
    r"(?-i:\bFAIL(?:ED|S)?\b)|\bnot\s+working\b|\bdoes\s*n[o']t\s+work\b|\bbroken\b|\bregress(?:ion|ed)\b|"
    r"\b(?:throws?|threw)\b|\berrors?\b|\bexceptions?\b|"
    r"报错|崩溃|闪退|白屏|黑屏|(?:页面|界面|浏览器|程序|进程)(?:卡死|无响应)|(?<!降级)(?<!防止)(?<!避免)阻断|错误屏|未生效|没生效|不生效|"
    r"不通过(?=$|[，。；,;:：）)!！]|\s*$)|未通过|没通过|有缺陷|缺陷[:：]|\bbug\b|"
    r"(?:发现|复现|新增|另有|有)[^，。；,;\n]{0,6}(?:缺陷|P0|P1|bug)|P0\s*(?:已复现|缺陷|问题|反例)|"
    r"(?:(?:测试|用例|构建|加载|请求|部署|编译|安装|启动|断言|上线|校验)|(?<![\w.])[1-9]\d*\s*(?:项|处|个|条|例)?[^，。；,;\n\d]{0,2}|"
    r"已|首开|唯一)失败(?!时|后|的话|分支|弹窗|结算|重发|重试|兜底|面板|提示|降级|回退|即停|立即)|(?<![\d.])[1-9]\d*\s*(?:项|处|个|条|例)?报错|"
    r"(?:一致性|检查|校验|核对)未过", re.I)
_NEG = re.compile(r"(?:无|零|没有|未见|未发现|没发现|不再|不会|未出现|没出现|免|避免|防止|不能断言|不能排除|"
                  r"不是|并非|不算|不属于|非|\bnot\s+(?:a|an|the)\b|\bisn['’]?t\b|\bnon-?|"
                  r"\bno\b|\bzero\b|\bwithout\b|\bnever\b)(?!声|法|需)", re.I)
# A hit inside the description of a check ("the transcript's last entry is an API error", "场记检测报错") or of what a
# command does on bad input ("N 太小会报错", "报错里写明…") says what a signal looks like or how a command is built;
# nothing was seen to go wrong. Detection verbs followed by 到 or 出 ("检测到报错") report something found, so they stay.
_DESCRIBES = re.compile(
    r"信号|判据|(?:识别|检测|监测|探测|扫描|判断)(?![到出了])|视为|当作|算作|最后一[条行个次]|"
    r"\b(?:detect(?:s|ing|ion)?|signals?|whose|ending\s+in|ends?\s+with|last\s+(?:entry|line|event|request)|"
    r"flags?|looks?\s+for|checks?\s+for|watch(?:es)?)\b", re.I)
_DESIGNED_BEFORE = re.compile(r"(?:会|应|应当|须|必须|就会?|则|提前|否则|才|将|得|该|需要?|太小|太大|不存在的?[^，。；,;\s]{0,8})\s*[`*]*\s*$")
_DESIGNED_AFTER = re.compile(r"^\s*[`*]*\s*(?:退出|并|带上|里(?:写明|也会|会)|说明|但继续|给出|告知|提示|写明|列出|只说)")
# "0 console.error / error / unhandledrejection": a zero, then a list of names, then the hit. "0 控制台报错": the
# Chinese nouns are only the ones that say where an error would show, so "0 号槽报错" stays a defect.
_ZERO_BEFORE = re.compile(r"(?<![\d./-])(?<!第)(?<!第 )(?:0|零)\s*(?:个|项|次|条|处)?\s*[`*]*\s*"
                          r"(?:(?:(?:浏览器)?控制台|页面|运行时|网络|脚本|资源|构建|编译|类型)级?\s*[/、,，|和与及]?\s*[`*]*\s*){0,6}"
                          r"(?:[A-Za-z_.][\w.]*[`*'\"]*\s*(?:[/、,，|]\s*[`*'\"]*)?\s*){0,6}$")
# a word right before the hit that says it did not happen: 无报错, 零报错, 未报错, 不报错, 非阻断
_NOT_RIGHT_BEFORE = re.compile(r"(?:无|零|未|不|没|没有|非|免)\s*[`*]*\s*$")
# a hit that names a condition, not an event: 报错、中断或对局结束时取消; "error-free"
_CONDITION_AFTER = re.compile(r"^(?:-free\b|[^，。；,;\n]{0,16}(?:时|后|的话)(?:(?:直接|会|就|也|都)?(?:打印|输出|显示|给出|列出|写明)|取消|重试|回退|降级|提示|弹窗|兜底|恢复|退避|停止|即停))", re.I)
# a file name or path: the words in e2-throw-1.png name a file, they do not report a throw. ASCII only, so
# Chinese text written right against the name is still read.
_FILE_NAME = re.compile(r"[A-Za-z0-9_./~@-]*[A-Za-z0-9_-]\.(?:png|jpe?g|gif|webp|svg|mp4|mov|pdf|zip|md|txt|log|jsonl?|py|sh|"
                   r"[cm]?js|jsx|tsx?|html?|css|toml|ya?ml)(?![A-Za-z0-9_])", re.I)
# how code treats a failed turn, not one that failed now: 最后一轮以模型报错结束的 agent, 同一次报错只发一次
_TURN_BEFORE = re.compile(r"(?:最后|上)一轮以[^，。；,;\s]{0,6}$")
_ONCE = (re.compile(r"同一(?:次|条|个)\s*$"), re.compile(r"^\s*(?:只|仅)"))
# The change list of a done post ("改动：" and the bullets under it) says what the code does now, so words such as
# 报错 there state a rule. A line of the list that says something was seen (发现, 仍然, "still fails") is still read.
_CHANGES = re.compile(r"[#\s*]*(?:(?:改动|变更)(?:清单|摘要|明细|说明|内容)?|改了(?:什么|哪些)?|做了什么|what(?:'s)?\s+changed|changes)"
                      r"\s*(?:[（(][^）)]*[）)])?[\s*]*(?:[:：]|$)", re.I)
_BULLET = re.compile(r"\s+\S|(?:[-*•]|\d+[.、)）])\s*(?!\*)")
_SEEN = re.compile(r"发现|复现|遗留|未解决|仍然|依然|\bknown\s+issue|\bfound\b|\bstill\s+(?:fail|break|broken|crash|throw)", re.I)
_NONE_AFTER = re.compile(r"^[\s`'\"*]*(?:[=:：为]|===?|均为|均|皆为|数)?[\s`'\"*]*(?:0|零|无|\[\]|none)(?![.\d])", re.I)
_FIXED = re.compile(r"修复|修好|修掉|已修|改好|已解决|消除|去掉|兜底|捕获|\bfix(?:ed|es)?\b|\bresolved\b|\bhandled?\b", re.I)
_LINE_FIXED = re.compile(r"\W*(?:随手|顺手|已经?|另外)?修复了?|\W*fixed\b", re.I)
_SUGGEST = re.compile(r"建议|请|需要|待|should|please", re.I)
_CLAUSE = re.compile(r"[，,；;。！？\n]|(?<=[.!?])\s")
_SENTENCE = re.compile(r"[；;。！？\n]|(?<=[.!?])\s")
# The usual proof that a new test catches the change: undo the fix and the test fails (E-206, #1711:
# 「把 watch.py 的改动临时撤掉，新测试失败」). That failure was made on purpose, so a sentence that undoes
# the fix or change and names a test is not a defect. "回退到旧版本后部署失败" names no fix and no test, so it stays.
_UNDO = r"(?:撤掉|撤销|撤回|去掉|拿掉|回退|还原|注释掉|删掉)"
_CHANGE = r"(?:修复|改动|修改|改法|补丁|新代码)"
_REVERTED = re.compile(
    rf"{_UNDO}[^。；;]{{0,12}}?{_CHANGE}|{_CHANGE}[^。；;]{{0,12}}?{_UNDO}|"
    r"\b(?:revert(?:ing|ed|s)?|remov(?:e|ed|es|ing)|undo(?:ing|ne|es)?|back(?:ed|ing)?\s+out|without)\b[^.;]{0,20}?"
    r"\b(?:fix|change|patch)(?:es)?\b|\b(?:fix|change|patch)(?:es)?\b[^.;]{0,12}?\b(?:reverted|removed|undone|backed\s+out)\b",
    re.I)
_TEST = re.compile(r"测试|用例|\btests?\b", re.I)


def _proves_test(sentence: str) -> bool:
    return bool(_REVERTED.search(sentence) and _TEST.search(sentence))
# who does what, for an item left for the user
USER = re.compile(r"用户|你|请|\buser\b|\byou\b", re.I)
# Words that only tell the user something; they are not an action. An --item-left note is checked for
# USER again once these are taken out, so "告知用户：请用户在手机上打开 2.3" passes and "请用户知悉" does not.
NOTICE = re.compile(
    r"(?:请|供|让|望)?(?:用户|你)?(?:知悉|知晓|了解即可|留意|注意)|(?:已|并|会|将)?(?:告知|通知|提醒|告诉|知会)(?:了)?(?:用户|你)|"
    r"(?:仅)?供(?:用户|你)?参考|"
    r"\bplease\s+(?:note|be\s+aware)\b|\bFYI\b|\bfor\s+(?:the\s+user'?s?|your)\s+(?:information|awareness|reference)\b|"
    r"\bfor\s+reference\b|\b(?:let|keep)\s+the\s+user\s+(?:know|informed|aware)\b|"
    r"\b(?:inform|notify|tell|remind)(?:s|ed|ing)?\s+(?:the\s+user|you)\b|"
    r"\b(?:the\s+)?user\s+(?:is|was|has\s+been|should\s+be)\s+(?:informed|notified|told|aware)\b|"
    r"\b(?:the\s+)?user\s+(?:should|must|needs?\s+to)\s+(?:know|note|be\s+aware)\b|\bnote\s+that\b|\bbe\s+aware\b",
    re.I)
MIN_DEFECT_NOT = 12
MIN_NEW_TASK = 8

# An --item-left note: "what to do; pass: what a pass looks like", optionally "open: ..." as one of the parts.
# Parts are split at ；, ; or a line break; a part starting with a label fills that field, the rest is "do".
_PART = re.compile(r"[；;\n]")
_LABELS = {"open": re.compile(r"^(?:打开|open)\s*[:：]\s*", re.I),
           "pass": re.compile(r"^(?:通过|算通过|pass(?:es)?(?:\s+if)?)\s*[:：]\s*", re.I)}
# something to open named in the steps themselves: a URL, a file path, a release number such as 2694-48, a version
_OPENABLE = re.compile(r"https?://|(?:^|[\s(（])[~./]?[\w.-]+/[\w./-]+|\b\w+\.(?:html?|apk|ipa|dmg|app|zip)\b|"
                       r"(?<![\d.-])\d{3,5}-\d{1,3}(?![\d-])|\bv?\d+\.\d+(?:\.\d+)?\b|\bbuild\b|版本|构建", re.I)
MIN_DO = 6
MIN_PASS = 2
# Words that make an item a suggestion or an optional follow-up rather than a check of what is delivered now:
# it waits for a decision or for work not done yet, it is a business experiment (paid data, ads, retention, other
# markets), or it means finding other people. Tuned on the 119 items left for the user in two real ensembles
# (tests/test_unverified.py LATER_SAMPLES).
LATER = re.compile(
    r"选定|拍板|确定立项|立项后|决定是否|若用户|如用户|用户如|如需|如有需要|如拥有|如仍|若后续|若采用|若需|按需|可选|顺手|"
    r"(?:落地|实装|接入|迁移|建成|实现)(?:[^，。；,;]|(?<=\d),(?=\d)){0,30}(?:后|时)|进入[^，。；,;]{0,12}阶段|后续|将来|日后|新项目|"
    r"买量|投放|吸量|\bCTR\b|\bCPI\b|\bIPM\b|留存|付费(?:后台|账号)|Sensor Tower|AppMagic|分市场|双市场|跨市场|区域偏好|发行市场|"
    r"盲测|陌生|真人玩家|受众|访谈|招募|"
    r"\bif (?:you|the user) (?:wants?|needs?|decides?|picks?|chooses?)\b|\bif needed\b|\boptional(?:ly)?\b|"
    r"\b(?:later|future|someday|eventually)\b(?! (?:levels?|stages?|screens?|rounds?))|"
    r"\bonce [^.;]{0,40}\b(?:built|lands|landed|implemented|ships|chosen|picked)\b|"
    r"\b(?:ad|ads|paid) (?:tests?|campaigns?|spend|data|accounts?)\b|\bretention\b|\bblind[- ]tests?\b|\bstrangers?\b",
    re.I)


# --item-later is for optional ideas only. An item that is a check of the delivered work (a real device, a real
# person, the live site) or names what the conductor does next is not "later". Words that only say "afterwards"
# do not make an item optional; words that say the user decides, or that it is a business experiment, do.
_WEAK_LATER = re.compile(r"后续|将来|日后|later|future|someday|eventually", re.I)
_PEOPLE = re.compile(r"陌生|真人|玩家|受众|招募|岁|\bstrangers?\b|(?<![-\w])players?(?![-\w])|\brecruit", re.I)
_DEFERRED = re.compile(r"有需要|需要时|留作|留给后续|后续(?:迭代|版本|里程碑|体验迭代)|\bbacklog\b|\bnext (?:release|milestone)\b", re.I)
DELIVERED_CHECK = re.compile(
    r"真机|真实(?:的)?(?:手机|移动设备|设备|浏览器|iPhone|安卓|硬件)|实体机|物理(?:机|设备|手机)|iOS Safari|Android Chrome|"
    r"\biPhone\b|安卓|实听|听感|线上|上线(?:后|时|之后)|部署后|已部署|真入口|无头 ?Chrome|"
    r"\breal (?:iPhone|Android|phones?|devices?)\b|\bphysical (?:phones?|devices?)\b|\blive (?:site|url|page)\b|"
    r"\bafter (?:it is |the |it |we )?(?:deploy(?:ed|ment)?|goes? live)\b", re.I)
NEXT_STEP = re.compile(
    r"下一步|下一棒|接下来|紧接着|随后|立即|马上|合流(?:后|完成)|联调|由独立审阅|审阅员验证|"
    r"将在|待[^，。；;\n]{0,30}(?:启动|实施|获批|落地|合入|合流)后|由[^，。；;\n]{0,16}实跑|"
    r"\bnext step\b|\bnext,? (?:I|we)\b|\b(?:I|we)(?:'ll| will)\b|\bwill (?:be )?(?:deploy|run|verify|check)", re.I)
# an item that says it is optional may mention what happens next without being the conductor's own step
_OPTIONAL = re.compile(r"可选|按需|如需|如有需要|有需要|需要时|顺手|\bif needed\b|\boptional(?:ly)?\b", re.I)
# an item that waits for the user to decide: that decision is an `ens ask` question, and the item may name it
_USER_FIRST = re.compile(r"拍板|待用户|等用户|决定是否|选定|\bawait(?:s|ing)? (?:the )?user\b|\bwaits? for (?:the )?user\b", re.I)


def later_misuse(text: str) -> list[str]:
    """The words that show an item meant for --item-later is a check of the delivered work or the conductor's
    own next step. [] when the text says it is optional. A next step is refused whatever else the text says
    (it is --item-task); a check of the delivered work is allowed when the text says the user decides first."""
    if not _PEOPLE.search(text):  # a blind test with no people named is a program's run
        text = re.sub(r"盲测|blind[- ]tests?", " ", text, flags=re.I)
    if _OPTIONAL.search(text):
        return []
    exempt = any(not _WEAK_LATER.fullmatch(w) for w in later_words(text)) or bool(_DEFERRED.search(text))
    steps = [m.group(0) for m in NEXT_STEP.finditer(text)]
    checks = [] if exempt else [m.group(0) for m in DELIVERED_CHECK.finditer(text)]
    return list(dict.fromkeys([*steps, *checks]))


def cites_open_question(text: str, refs: list[str]) -> bool:
    """Whether the text names one of the open questions (Q-n on the board, or the id of a question waiting in
    the ticket system)."""
    return any(re.search(rf"(?<![\w-]){re.escape(r)}(?![\w-])", text, re.I) for r in refs)


def later_decision(text: str, refs: list[str]) -> list[str]:
    """Words that make a --item-later text a decision for the user, when it names no open question."""
    words = [m.group(0) for rx in (DECISION, _USER_FIRST) for m in rx.finditer(text)]
    if not words or cites_open_question(text, refs):
        return []
    return list(dict.fromkeys(words))


def open_question_refs(e: Ensemble) -> list[str]:
    """Q-n of the questions not answered on the board, and ids of those waiting in the ticket system."""
    from . import ops, tickets

    refs = list(ops.questions(e.posts()))
    try:
        refs += tickets.waiting_ids(e)
    except (OSError, ValueError):
        pass
    return refs


# A check that is really a question for the user. It goes to the conductor to ask, not to the user's check list.
DECISION = re.compile(
    r"请?用户(?:来)?(?:确认|决定|选择|拍板|批准|同意|回答)|需(?:要)?用户(?:确认|决定|拍板|批准)|"
    r"\b(?:asks?|needs?) the user to (?:confirm|decide|choose|approve|pick)\b|\bwhether (?:to|we should)\b", re.I)


def marker_line(items: list[str]) -> str:
    """The text block ens adds at the end of a [done] post."""
    if not items:
        return msg("unverified_none_line")
    return "\n".join([msg("unverified_head", len(items)), *[f"- {item}" for item in items]])


def parse_check(text: str) -> dict:
    """An --item-left note split into {"open", "do", "pass"}; a field not written is ""."""
    out = {"open": "", "do": "", "pass": ""}
    do = []
    for part in _PART.split(text):
        part = part.strip(" ，,")
        if not part:
            continue
        for field, rx in _LABELS.items():
            m = rx.match(part)
            if m:
                out[field] = (out[field] + "；" if out[field] else "") + part[m.end():].strip()
                break
        else:
            do.append(part)
    out["do"] = "；".join(do)
    return out


def later_words(text: str) -> list[str]:
    """The words that make a text read like a suggestion or a follow-up, not a check of what is delivered."""
    return list(dict.fromkeys(m.group(0) for m in LATER.finditer(text)))


def is_later(item: dict) -> bool:
    """An item kept for the user before checks were written as such: a suggestion or follow-up, or a note that
    only tells the user something."""
    reason = item.get("reason", "")
    return bool(LATER.search(f"{item.get('item', '')} {reason}") or
                (NOTICE.search(reason) and not USER.search(NOTICE.sub(" ", reason))))


def clean(items: list[str] | None) -> list[str]:
    out = []
    for raw in items or []:
        text = " ".join(raw.split())
        if not text:
            raise EnsembleError(msg("unverified_empty"))
        out.append(text)
    return out


def done_post(e: Ensemble, task: dict) -> dict | None:
    seq = task.get("result_seq")
    return next((p for p in e.posts(max(0, (seq or 1) - 1)) if p["seq"] == seq), None) if seq else None


def _short(line: str) -> str:
    if len(line) > LINE_CAP:
        at = PHRASES.search(line)
        start = max(0, (at.start() if at else 0) - 60)
        line = "…" + line[start:start + LINE_CAP - 60] + "…"
    return line


def scan(text: str) -> list[str]:
    """Lines of a free-text post that say something was not verified, shortened, in order, without repeats.

    A hit that is a heading (ends with a colon) stands for the bullet lines under it instead."""
    found: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw, i = lines[i], i + 1
        line = raw.strip(" \t-*•>")
        if not line or not PHRASES.search(line):
            continue
        if not NOTHING.search(line) and line.rstrip("* ").endswith(("：", ":")) or len(line.rstrip("* ：:")) <= 24 and not found_text_after(line):
            under = []
            indent = len(raw) - len(raw.lstrip())
            heading_is_bullet = raw.lstrip()[:1] in "-*•"
            while i < len(lines) and lines[i].strip() and len(under) < MAX_ITEMS:
                more = len(lines[i]) - len(lines[i].lstrip())
                bullet = lines[i].lstrip()[:1] in "-*•" or lines[i].lstrip()[:1].isdigit()
                if not (more > indent or (not heading_is_bullet and bullet)):
                    break
                under.append(lines[i].strip(" \t-*•"))
                i += 1
            line_items = [x for x in under if x] or [line.rstrip("* ：:")]
            under_heading = True
        else:
            line_items = [line]
            under_heading = False
        for item in line_items:
            # a one-line paragraph holds several sentences: keep the ones that say it
            parts = [x.strip() for x in SENTENCE.split(item) if x and x.strip()]
            hit = [item] if under_heading else [x for x in parts if PHRASES.search(x) and not NOTHING.search(x)]
            for x in hit:
                x = _short(x)
                if x not in found:
                    found.append(x)
    return found[:MAX_ITEMS]


def found_text_after(line: str) -> bool:
    """A short line such as 没验证 or 未验证的地方 says nothing by itself."""
    return bool(re.sub(r"[\W_]+|未验证|没验证|没有验证|的地方|的|项|边界|not verified|unverified", "", line, flags=re.I))


def _clause_is_defect(line: str, clause: str) -> bool:
    clause = _FILE_NAME.sub("FILE", clause)
    for m in DEFECT.finditer(clause):
        before, after = clause[:m.start()], clause[m.end():]
        if (_NEG.search(before[-18:]) or _NOT_RIGHT_BEFORE.search(before) or _ZERO_BEFORE.search(before)
                or _NONE_AFTER.search(after) or _CONDITION_AFTER.search(after) or _LINE_FIXED.match(line)
                or _TURN_BEFORE.search(before) or _ONCE[0].search(before) and _ONCE[1].search(after)
                or _DESCRIBES.search(before) or _DESIGNED_BEFORE.search(before) or _DESIGNED_AFTER.search(after)):
            continue
        fixed = _FIXED.search(clause)
        if fixed and not _SUGGEST.search(clause[:fixed.start()]):
            continue
        return True
    return False


def is_defect(text: str) -> bool:
    return bool(defect_lines(text))


def defect_lines(text: str) -> list[str]:
    """Lines of a post that report something seen to go wrong, shortened, in order, without repeats."""
    found: list[str] = []
    for raw in _outside_change_list(text):
        line = raw.strip(" \t-*•>")
        if line and any(_clause_is_defect(line, c) for s in _SENTENCE.split(line) if not _proves_test(s)
                        for c in _CLAUSE.split(s)):
            short = line if len(line) <= LINE_CAP else line[:LINE_CAP - 1] + "…"
            if short not in found:
                found.append(short)
    return found[:MAX_ITEMS]


def _outside_change_list(text: str):
    """The lines of a post, without its change list: the heading, then the bullets or indented lines under it."""
    listed = False
    for line in text.splitlines():
        heading = _CHANGES.match(line)
        listed = bool(heading) or listed and bool(_BULLET.match(line))
        if not listed or _SEEN.search(line):
            yield line


def defect_marker(items: list[str]) -> str:
    return "\n".join([msg("defect_head", len(items)), *[f"- {item}" for item in items]])


def _without_lists(post: dict) -> str:
    """The text of a post without the marked blocks ens added (their items are decided on their own)."""
    listed = {f"- {x}" for x in [*(post.get("unverified") or []), *(post.get("defects") or [])]}
    return "\n".join(line for line in post["text"].splitlines() if line.strip() not in listed)


def defects_of(e: Ensemble, task: dict, post: dict | None) -> list[dict]:
    """Defects reported on the task since it was last returned: the ones members declared with --defect on
    any post of the task, and, for posts that declared none, lines found in the done post and in posts by
    other members (a reviewer) after it. Each is {"text", "seq", "declared"}."""
    posts = [p for p in e.posts(0) if p.get("task") == task["id"]]
    since = max((p["seq"] for p in posts if p.get("kind") == "return"), default=0)
    out: list[dict] = []
    for p in posts:
        if p["seq"] <= since or p["agent"] == "conductor" or p.get("kind"):
            continue
        if p.get("defects") is not None:
            out += [{"text": x, "seq": p["seq"], "declared": True} for x in p["defects"]]
        elif post and (p["seq"] == post["seq"] or (p["seq"] > post["seq"] and p["agent"] != task.get("owner"))):
            out += [{"text": x, "seq": p["seq"], "declared": False} for x in defect_lines(_without_lists(p))]
    seen, unique = set(), []
    for d in out:
        if d["text"] not in seen:
            seen.add(d["text"])
            unique.append(d)
    return unique[:MAX_ITEMS]


def items_of(post: dict | None) -> tuple[list[str], str]:
    """The unverified items of a done post and where they come from: "declared", "text" or "none"."""
    if not post:
        return [], "none"
    if post.get("unverified") is not None:
        return list(post["unverified"]), "declared"
    hits = scan(post["text"])
    return hits, ("text" if hits else "none")


def _pairs(items: list[str] | None, option: str) -> dict[str, str]:
    """N=text pairs; N may list several numbers, such as 1,3=text."""
    out = {}
    for item in items or []:
        ref, sep, value = item.partition("=")
        refs = [r.strip().lstrip("#") for r in ref.split(",")]
        if not sep or not all(r.isdigit() for r in refs) or not value.strip():
            raise EnsembleError(msg("unverified_pair", option, item))
        for r in refs:
            if r in out:
                raise EnsembleError(msg("unverified_twice", r))
            out[r] = " ".join(value.split())
    return out


def _check_refs(chosen: list[str], count: int, what: str) -> None:
    bad = sorted(set(chosen) - {str(i) for i in range(1, count + 1)}, key=int)
    if bad:
        raise EnsembleError(msg("unverified_no_such" if what == "item" else "defect_no_such", ", ".join(bad), count))
    twice = sorted({n for n in chosen if chosen.count(n) > 1}, key=int)
    if twice:
        raise EnsembleError(msg("unverified_twice" if what == "item" else "defect_twice", ", ".join(twice)))


def decide(e: Ensemble, task: dict, verified: list[str] | None, send: list[str] | None,
           left: list[str] | None, item_task: list[str] | None = None, defect_task: list[str] | None = None,
           defect_send: list[str] | None = None, defect_not: list[str] | None = None,
           make_task=None, later: list[str] | None = None) -> tuple[list[str], list[dict], list[dict]]:
    """Check that every unverified item and every defect reported on the task has exactly one decision.

    Returns the lines for the acceptance post, the items to keep open (each with its owner) and the tasks
    created. Without make_task nothing is created (a check run; new tasks show as placeholders); with it,
    make_task(title) creates a task and returns it. Raises with the choices, ready to copy, when an item
    or a defect has none."""
    post = done_post(e, task)
    items, source = items_of(post)
    defects = defects_of(e, task, post)
    v, s, l = _pairs(verified, "--item-verified"), _pairs(send, "--item-send"), _pairs(left, "--item-left")
    it = _pairs(item_task, "--item-task")
    lt = _pairs(later, "--item-later")
    dt, ds, dn = _pairs(defect_task, "--defect-task"), _pairs(defect_send, "--defect-send"), _pairs(defect_not, "--defect-not")
    chosen = [*v, *s, *l, *it, *lt]
    dchosen = [*dt, *ds, *dn]
    if not items and chosen:
        raise EnsembleError(msg("unverified_nothing_to_decide", task["id"]))
    if not defects and dchosen:
        raise EnsembleError(msg("defect_nothing_to_decide", task["id"]))
    if not items and not defects:
        return ([msg("unverified_undeclared")] if post and post.get("unverified") is None else []), [], []
    _check_refs(chosen, len(items), "item")
    _check_refs(dchosen, len(defects), "defect")
    undecided = [i for i in range(1, len(items) + 1) if str(i) not in chosen]
    dundecided = [i for i in range(1, len(defects) + 1) if str(i) not in dchosen]
    if undecided or dundecided:
        raise EnsembleError(choices(task, post, items, source, undecided, defects, dundecided),
                            kind=msg("unverified_head_refuse", "", "", ""))
    tasks = e.tasks()["tasks"]

    def existing(ref: str, option: str, fix: bool) -> str:
        target = next((t for t in tasks if t["id"].lower() == ref.lower()), None)
        if (not target or target["id"] == task["id"] or target["state"] == "dropped"
                or (fix and target["state"] == "accepted")):
            raise EnsembleError(msg("defect_bad_task" if fix else "unverified_bad_task", ref))
        if not fix and not target.get("brief_seq"):
            raise EnsembleError(msg("unverified_send_no_brief", target["id"]))
        return target["id"]

    # check every text before creating anything
    from . import memory

    where = memory.deliverable(e) or {}
    checks: dict[str, dict] = {}
    for n, reason in l.items():
        if len(reason) < 8:
            raise EnsembleError(msg("unverified_left_short"))
        if is_defect(items[int(n) - 1]) or is_defect(reason):
            raise EnsembleError(msg("unverified_left_defect", n, items[int(n) - 1]))
        notice = [m.group(0) for m in NOTICE.finditer(reason)]
        if notice and not USER.search(NOTICE.sub(" ", reason)):
            raise EnsembleError(msg("unverified_left_notice", n, "、".join(notice)))
        words = later_words(reason)
        if words:
            raise EnsembleError(msg("unverified_left_later", n, "、".join(words)))
        ask = DECISION.search(reason)
        if ask and not parse_check(reason)["pass"]:
            raise EnsembleError(msg("unverified_left_decision", n, ask.group(0)))
        check = parse_check(reason)
        if len(check["do"]) < MIN_DO or len(check["pass"]) < MIN_PASS:
            raise EnsembleError(msg("unverified_left_shape", n))
        if not (check["open"] or _OPENABLE.search(check["do"]) or where.get("open") or where.get("where")):
            raise EnsembleError(msg("unverified_left_open", n))
        checks[n] = check
    refs: list[str] | None = None
    for n, text in lt.items():
        if len(text) < MIN_NEW_TASK:
            raise EnsembleError(msg("unverified_later_short", MIN_NEW_TASK))
        # judge what the conductor wrote, not the member's item: an item that merely mentions the user, a real
        # device or the live site (the thing the member did not verify) does not make a follow-up kept for later
        # a decision, a check or the conductor's next step
        if DECISION.search(text) or _USER_FIRST.search(text):
            refs = open_question_refs(e) if refs is None else refs
            words = later_decision(text, refs)
            if words:
                raise EnsembleError(msg("unverified_later_decision", n, "、".join(words)))
        words = later_misuse(text)
        if words:
            raise EnsembleError(msg("unverified_later_misuse", n, "、".join(words)))
    for text in [*it.values(), *dt.values()]:
        if len(text) < MIN_NEW_TASK:
            raise EnsembleError(msg("new_task_short", MIN_NEW_TASK))
    for reason in dn.values():
        if len(reason) < MIN_DEFECT_NOT:
            raise EnsembleError(msg("defect_not_short", MIN_DEFECT_NOT))
    for ref in ds.values():
        existing(ref, "--defect-send", True)
    for n, ref in s.items():
        if not re.fullmatch(r"[Dd]\d+", ref):
            existing(ref, "--item-send", False)
        elif str(int(ref[1:])) not in [*dt, *ds]:
            raise EnsembleError(msg("unverified_send_defect", ref))

    created: list[dict] = []
    made: dict[str, str] = {}  # the text of a new task -> its id, so 1,2="..." makes one task

    def new(text: str) -> str:
        if text not in made:
            if make_task is None:
                made[text] = f"E-new{len(made) + 1}"
            else:
                t = make_task(text)
                created.append(t)
                made[text] = t["id"]
        return made[text]

    lines, opened = [], []
    fix_of: dict[str, str] = {}
    for i, d in enumerate(defects, 1):
        n = str(i)
        if n in dt:
            fix_of[n] = new(dt[n])
            lines.append(msg("defect_line_task", i, d["text"], fix_of[n]))
        elif n in ds:
            fix_of[n] = existing(ds[n], "--defect-send", True)
            lines.append(msg("defect_line_sent", i, d["text"], fix_of[n]))
        else:
            lines.append(msg("defect_line_not", i, d["text"], dn[n]))
    seq = post["seq"] if post else None
    for i, item in enumerate(items, 1):
        n = str(i)
        if n in v:
            lines.append(msg("unverified_line_verified", i, item, _evidence(task, v[n])))
            continue
        if n in s or n in it:
            if n in it:
                owner = new(it[n])
                lines.append(msg("unverified_line_task", i, item, owner))
            else:
                ref = s[n]
                owner = fix_of[str(int(ref[1:]))] if re.fullmatch(r"[Dd]\d+", ref) else existing(ref, "--item-send", False)
                lines.append(msg("unverified_line_sent", i, item, owner))
            opened.append({"task": task["id"], "item": item, "reason": msg("unverified_reason_task", owner),
                           "post": seq, "owner": owner})
        elif n in lt:
            lines.append(msg("unverified_line_later", i, item, lt[n]))
            opened.append({"task": task["id"], "item": item, "reason": lt[n], "post": seq, "owner": "later"})
        else:
            reason = l[n]
            lines.append(msg("unverified_line_left", i, item, reason))
            opened.append({"task": task["id"], "item": item, "reason": reason, "post": seq, "owner": "user",
                           "check": checks[n]})
    return lines, opened, created


def _evidence(task: dict, text: str) -> str:
    from . import ops

    return ops.check_opened(task["id"], text)


def choices(task: dict, post: dict | None, items: list[str], source: str, undecided: list[int],
            defects: list[dict] | None = None, dundecided: list[int] | None = None) -> str:
    """Why ens accept refused, and the options for each item and defect still without a decision, ready to copy."""
    tid = task["id"]
    lines = []
    if dundecided:
        lines.append(msg("defect_head_refuse", tid))
        for i in dundecided:
            d = defects[i - 1]
            how = msg("defect_source_declared") if d["declared"] else msg("defect_source_text")
            lines.append(msg("defect_row", i, d["text"], d["seq"], how))
            lines.append(f'    --defect-task {i}="{msg("defect_ph_task")}"')
            lines.append(f"    --defect-send {i}=E-n")
            lines.append(f'    --defect-not {i}="{msg("defect_ph_not")}"')
        lines.append(msg("defect_tail"))
    if undecided:
        if lines:
            lines.append("")
        lines.append(msg("unverified_head_refuse", tid, post["seq"] if post else "-",
                         msg("unverified_source_declared" if source == "declared" else "unverified_source_text")))
        for i in undecided:
            item = items[i - 1]
            defect = is_defect(item)
            lines.append(msg("unverified_row", i, item) + (msg("unverified_row_defect") if defect else ""))
            lines.append(f'    --item-verified {i}="{msg("unverified_ph_verified")}"')
            lines.append(f"    --item-send {i}=E-n")
            lines.append(f'    --item-task {i}="{msg("unverified_ph_task")}"')
            if not defect:
                lines.append(f'    --item-left {i}="{msg("unverified_ph_left")}"')
                lines.append(f'    --item-later {i}="{msg("unverified_ph_later")}"')
        lines.append(msg("unverified_tail", tid))
    return "\n".join(lines)


# 还没验证、留给用户的项 ---------------------------------------------------------


def open_items(e: Ensemble) -> list[dict]:
    return e._read("deliverable.json", {}).get("open_unverified", [])


def owner_of(item: dict) -> str | None:
    """"user", a task id, or None. Items kept before owners were recorded count as the user's when the
    reason names the user, and as a task's when it names one."""
    if item.get("owner"):
        return item["owner"]
    if USER.search(item.get("reason", "")):
        return "user"
    named = re.search(r"\bE-\d+\b", item.get("reason", ""))
    return named.group(0) if named and named.group(0) != item.get("task") else None


def _norm(text: str) -> str:
    """Text of an item without release numbers, ids, punctuation and filler words, to see the same item again."""
    t = re.sub(r"\b\d{3,5}-\d{1,3}\b|\b[ETU]-\d+\b|#\d+|\bspec\s*\d+|\bv\d+(?:\.\d+)*", " ", text, flags=re.I)
    return re.sub(r"[\W_]+|以及|和|与|及|或|的|物理|实测|实机|真实", "", t.lower())


def same_item(new: dict, current: list[dict]) -> dict | None:
    """The open item the new one repeats: named as U-n in its text or reason, or the same text or reason
    once release numbers and ids are left out."""
    named = set(re.findall(r"\bU-\d+\b", f"{new['item']} {new.get('reason', '')}", flags=re.I))
    for x in current:
        if x["id"].upper() in {n.upper() for n in named}:
            return x
    item, reason = _norm(new["item"]), _norm(new.get("reason", ""))
    for x in current:
        if (len(item) >= 4 and item == _norm(x["item"])) or (len(reason) >= 6 and reason == _norm(x.get("reason", ""))):
            return x
    return None


_NEAR = 0.9


def same_suggestion(new: dict, ideas: list[dict]) -> dict | None:
    """The kept suggestion the new one repeats: the same text or note once release numbers and ids are left
    out, or an almost identical text (a word or two apart)."""
    item, reason = _norm(new["item"]), _norm(new.get("reason", ""))
    for x in ideas:
        old, why = _norm(x["item"]), _norm(x.get("reason", ""))
        if len(item) >= 4 and item == old or len(reason) >= 6 and reason == why:
            return x
        if len(item) >= 8 and len(old) >= 8 and difflib.SequenceMatcher(None, item, old).ratio() >= _NEAR:
            return x
    return None


def suggestion_kind(item: dict) -> tuple[str, ...]:
    """The kinds a suggestion belongs to, () when it is none of the repeated ones. A phone, an iPhone and an
    Android device are one kind here: the suggestion is "check on a real phone" whatever the release."""
    text = f"{item.get('item', '')} {item.get('reason', '')}"
    found = [k for k, rx in _SUGGEST_KINDS if rx.search(text)]
    return tuple(sorted(found))


def merge_suggestions(ideas: list[dict]) -> list[tuple[dict, dict]]:
    """Merge suggestions that repeat an earlier one, in place: the repeat leaves the list and is noted on the
    earlier one under `also`. Returns (kept, merged-in) pairs."""
    kept: list[dict] = []
    merged = []
    by_kind: dict[tuple[str, ...], dict] = {}
    for x in ideas:
        earlier = same_suggestion(x, kept)
        kind = suggestion_kind(x)
        if earlier is None and kind:
            earlier = by_kind.get(kind)
        if earlier is None:
            kept.append(x)
            if kind:
                by_kind[kind] = x
            continue
        earlier.setdefault("also", []).append({"task": x["task"], "post": x.get("post"), "at": x.get("at"),
                                               "item": x["item"], "id": x["id"]})
        merged.append((earlier, x))
    ideas[:] = kept
    return merged


def add_open(e: Ensemble, items: list[dict]) -> list[tuple[dict, str, bool]]:
    """Keep the items open; an item that repeats an open one is merged into it, with the new task noted.

    Returns (item, U-n, merged) for each. Call with the ensemble lock held."""
    if not items:
        return []
    data = e._read("deliverable.json", {})
    current = data.get("open_unverified", [])
    ideas = data.get("suggestions", [])
    number = _last_number(data)
    out = []
    for item in items:
        if item.get("owner") == "later":
            earlier = same_suggestion(item, ideas)
            if earlier:
                earlier.setdefault("also", []).append({"task": item["task"], "post": item.get("post"), "at": _now(),
                                                       "item": item["item"]})
                out.append((item, earlier["id"], True))
                continue
            number += 1
            ideas.append({"id": f"U-{number}", "at": _now(), **item})
            out.append((item, f"U-{number}", False))
            continue
        earlier = same_item(item, current)
        if earlier and earlier.get("owner") not in (None, "user", "later") and earlier.get("owner") == item["task"]:
            # the follow-up task lists it again in its own done post: it is not done, so it takes the new owner
            # instead of closing with the task
            earlier.update(owner=item["owner"], reason=item["reason"], post=item.get("post"))
            if item.get("check"):
                earlier["check"] = item["check"]
            earlier.setdefault("also", []).append({"task": item["task"], "post": item.get("post"), "at": _now(),
                                                   "item": item["item"]})
            out.append((item, earlier["id"], True))
            continue
        if earlier:
            earlier.setdefault("also", []).append({"task": item["task"], "post": item.get("post"), "at": _now(),
                                                   "item": item["item"]})
            if item.get("check"):  # the steps of the latest release are the ones to show
                earlier.update(check=item["check"], reason=item["reason"])
            out.append((item, earlier["id"], True))
            continue
        number += 1
        current.append({"id": f"U-{number}", "at": _now(), **item})
        out.append((item, f"U-{number}", False))
    data["open_unverified"] = current
    if ideas:
        data["suggestions"] = ideas
    e._write("deliverable.json", data)
    return out


def _last_number(data: dict) -> int:
    every = [*data.get("open_unverified", []), *data.get("closed_unverified", []), *data.get("suggestions", [])]
    return max((int(x["id"][2:]) for x in every if str(x.get("id", ""))[2:].isdigit()), default=0)


def close_items(e: Ensemble, refs: list[str], from_task: str | None, evidence: str) -> list[dict]:
    """Close several open items with one piece of evidence: the ones named, and all of from_task's."""
    with e.lock():
        data = e._read("deliverable.json", {})
        current = data.get("open_unverified", [])
        chosen: list[dict] = []
        for ref in refs:
            found = next((x for x in current if x["id"].lower() == ref.lower()), None)
            if not found:
                raise EnsembleError(msg("unverified_close_unknown", ref, ", ".join(x["id"] for x in current) or "-"))
            if found not in chosen:
                chosen.append(found)
        if from_task:
            mine = [x for x in current if x["task"].lower() == from_task.lower()
                    or any(a["task"].lower() == from_task.lower() for a in x.get("also", []))]
            if not mine:
                raise EnsembleError(msg("unverified_close_no_task", from_task))
            chosen += [x for x in mine if x not in chosen]
        if not chosen:
            raise EnsembleError(msg("unverified_close_none"))
        text = _evidence({"id": chosen[0]["task"]}, evidence)
        data["open_unverified"] = [x for x in current if x not in chosen]
        closed = _now()
        data.setdefault("closed_unverified", []).extend({**x, "closed": closed, "evidence": text} for x in chosen)
        e._write("deliverable.json", data)
        from . import ops

        body = "\n".join(f"- {x['id']} {x['item']}" for x in chosen)
        ops._append(e, e.members(), ops.CONDUCTOR, msg("unverified_closed_many", len(chosen), body, text),
                    task=chosen[0]["task"] if len({x["task"] for x in chosen}) == 1 else None,
                    kind="unverified_closed", closed=[x["id"] for x in chosen], notify=[])
        return chosen


def close_item(e: Ensemble, ref: str, evidence: str) -> dict:
    return close_items(e, [ref], None, evidence)[0]


USER_HOW = ("user_ok", "user_problem", "user_none")
MIN_PROBLEM = 2


def close_by_user(e: Ensemble, refs: list[str], how: str, words: str = "") -> list[dict]:
    """The user's buttons on the board: "looked, fine" (user_ok) and "something is wrong" (user_problem, with
    the user's words, which go to the conductor as a mention) close the items named; "none of these need
    checking" (user_none) closes every check left for the user and is recorded as the user's decision.

    An item the user already closed is not an error (the board may send twice), so this returns [] then."""
    assert how in USER_HOW
    words = " ".join(words.split())
    if how == "user_problem" and len(words) < MIN_PROBLEM:
        raise EnsembleError(msg("unverified_user_problem_empty"))
    with e.lock():
        if e.meta().get("ended"):
            raise EnsembleError(msg("ensemble_ended", e.id))
        data = e._read("deliverable.json", {})
        current = data.get("open_unverified", [])
        mine = [x for x in current if owner_of(x) == "user"]
        if how == "user_none":
            chosen = mine
        else:
            if not refs:
                raise EnsembleError(msg("unverified_close_none"))
            chosen = []
            done = {x["id"].lower() for x in data.get("closed_unverified", []) if x.get("how") in USER_HOW}
            for ref in refs:
                found = next((x for x in mine if x["id"].lower() == ref.lower()), None)
                if found is None and ref.lower() in done:
                    continue
                if found is None:
                    raise EnsembleError(msg("unverified_user_unknown", ref, ", ".join(x["id"] for x in mine) or "-"))
                if found not in chosen:
                    chosen.append(found)
        if not chosen:
            return []
        stamp = _now()
        note = {"user_ok": msg("unverified_user_ok_note"), "user_problem": msg("unverified_user_problem_note", words),
                "user_none": msg("unverified_user_none_note")}[how]
        data["open_unverified"] = [x for x in current if x not in chosen]
        data.setdefault("closed_unverified", []).extend(
            {**x, "closed": stamp, "how": how, "by": "user", "evidence": note, **({"words": words} if words else {})}
            for x in chosen)
        e._write("deliverable.json", data)
        from . import ops

        body = "\n".join(f"- {x['id']} {x['item']}" for x in chosen)
        key = {"user_ok": "unverified_user_ok_post", "user_problem": "unverified_user_problem_post",
               "user_none": "unverified_user_none_post"}[how]
        text = msg(key, len(chosen), body, words, ops.CONDUCTOR)
        members = e.members()
        boss = members.get(ops.CONDUCTOR)
        notify = [ops.CONDUCTOR] if how == "user_problem" and boss and not boss.get("dismissed") else []
        ops._append(e, members, "user", text, task=chosen[0]["task"] if len({x["task"] for x in chosen}) == 1 else None,
                    kind="unverified_user", how=how, closed=[x["id"] for x in chosen], notify=notify,
                    **({"words": words} if words else {}))
    if how == "user_none":
        from . import memory

        memory.add_said(e, msg("unverified_user_none_said", len(chosen), ", ".join(x["id"] for x in chosen)),
                        "decision", "user")
    return chosen


def suggestions(e: Ensemble) -> list[dict]:
    """Suggestions and optional follow-ups kept at accept (--item-later) or moved there by settle."""
    return e._read("deliverable.json", {}).get("suggestions", [])


def _owner_label(x: dict) -> str:
    owner = owner_of(x)
    if owner == "conductor":
        return msg("unverified_owner_conductor", x.get("returned_from") or "-")
    return msg("unverified_owner_user") if owner == "user" else (owner or msg("unverified_owner_nobody"))


def check_of(item: dict, deliverable: dict | None) -> dict:
    """What the user is shown for a check: what to open, what to do, what a pass looks like. An item kept
    before checks were written has its note as the steps and no pass; the deliverable says what to open."""
    check = dict(item.get("check") or {"open": "", "do": item.get("reason", ""), "pass": ""})
    if not check.get("open") and deliverable:
        check["open"] = deliverable.get("open") or deliverable.get("where") or ""
    return check


def list_text(e: Ensemble) -> str:
    from . import memory

    items = open_items(e)
    ideas = suggestions(e)
    if not items and not ideas:
        return msg("unverified_list_none")
    rows = []
    checks = [x for x in items if owner_of(x) == "user"]
    if checks:
        d = memory.deliverable(e)
        rows.append(msg("unverified_checks_head", len(checks)))
        for x in checks:
            c = check_of(x, d)
            kinds = msg("separator").join(kind_label(k) for k in x.get("kinds") or [])
            rows.append(msg("unverified_check_row", x["id"], x["task"], c["do"], x["item"]) +
                        (msg("unverified_check_kinds", kinds) if kinds else ""))
            rows.append(msg("unverified_check_open", c["open"] or msg("unverified_check_open_none")))
            rows.append(msg("unverified_check_pass", c["pass"] or msg("unverified_check_pass_none")))
            if x.get("also"):
                rows.append(msg("unverified_list_also", ", ".join(f"{a['task']}" for a in x["also"])))
    rest = [x for x in items if owner_of(x) != "user"]
    if rest:
        rows.append(msg("unverified_list_head", len(rest)))
        for x in rest:
            rows.append(msg("unverified_list_row", x["id"], x["task"], x["item"], x["reason"], _owner_label(x)))
            if x.get("also"):
                rows.append(msg("unverified_list_also", ", ".join(f"{a['task']}" for a in x["also"])))
    if ideas:
        rows.append(msg("unverified_ideas_head", len(ideas)))
        rows += [msg("unverified_idea_row", x["id"], x["task"], x["reason"]) for x in ideas]
    return "\n".join(rows)


def user_items(e: Ensemble) -> list[dict]:
    return [x for x in open_items(e) if owner_of(x) == "user"]


# 同类的项：只有用户能做的检查，自己的设备上或找人 -----------------------------------
# A kept item for the user is often the same kind of check reported again for every release in new words
# (a real iPhone, a real Android phone, listening by a person, a side-by-side with the original game). The
# newest item of a kind stands for the kind: older items of that kind are closed as replaced by it, so the
# user sees one line per kind with the latest release. An item that also needs a decision first ("after the
# user picks a design") has no kind and stays as it is, and so does any item of no kind.

RELEASE = re.compile(r"(?<![\d.-])(\d{3,5})-(\d{1,3})(?![\d-])")
KINDS: list[tuple[str, re.Pattern]] = [
    ("iphone", re.compile(r"iPhone|\biOS\b|(?<!macOS )(?<!Mac )(?<!desktop )Safari", re.I)),
    ("android", re.compile(r"Android|安卓|Adreno|\bMali\b", re.I)),
    ("listen", re.compile(r"听感|视听|实听|试听|外放|耳机|扬声器|真耳|人耳|听音|\blisten(?:s|ing)?\b|\bspeakers?\b|\bheadphones?\b", re.I)),
    ("original", re.compile(r"原作[^，。；,;]{0,12}(?:同|原速|实录|对照)|(?:与|和|对照)原作|\boriginal game\b|"
                            r"\bside[- ]by[- ]side\b[^.;\n]{0,30}\boriginal\b|\bagainst the original\b", re.I)),
    # "playtest" alone is a test of play on some device, not a person; a simulated blind test is run by a program
    ("people", re.compile(r"(?<!模拟)盲测|陌生|真人玩家|访谈|(?<!simulated )(?<!automated )\bblind[- ]tests?\b|"
                          r"\breal (?:players?|people|users?)\b|\bstrangers?\b|\busability (?:test|session)s?\b|"
                          r"\bpeople who (?:have )?never\b", re.I)),
    ("longplay", re.compile(r"长程|长局|日常(?:游玩|实玩|观察)|逐关|全通关|\blong[- ](?:play|session|run)s?\b|\bfull playthrough\b", re.I)),
    ("latest", re.compile(r"刷新(?:体验|查看|升级)|同步(?:体验|实玩)|\brefresh(?:es|ing)?\b[^.;\n]{0,20}\b(?:play|try|look)", re.I)),
]
# a phone without a platform counts for both
_PHONE = re.compile(r"真机|手机|物理(?:设备|手机)|\bPWA\b|\b(?:real|physical) (?:phone|device)s?\b|\bon (?:a|the|your) phone\b", re.I)
_DECIDE_FIRST = re.compile(r"拍板|选定|若用户|如用户|决定|落地后|落地时|实装后|立项|"
                           r"\b(?:once|after|if) the user (?:picks|chooses|decides)\b", re.I)
# Kinds of suggestion that are the same idea however each release words it: a check on a real phone, by ear, on a
# narrow screen, a paid ad test. A kind folds the repeats into the earliest suggestion of that kind.
_SUGGEST_KINDS: list[tuple[str, re.Pattern]] = [
    ("phone", re.compile("|".join(rx.pattern for k, rx in KINDS if k in ("iphone", "android")) + "|" + _PHONE.pattern +
                         r"|真实(?:移动)?设备", re.I)),
    *[(k, rx) for k, rx in KINDS if k == "listen"],
    ("narrow", re.compile(r"\b\d{3}\s*[x×]\s*\d{3}\b|极窄屏|窄屏", re.I)),
    ("ads", re.compile(r"买量|投放|\bCTR\b|\bCPI\b|\bIPM\b|A/B|\b(?:ad|ads|paid) (?:tests?|campaigns?)\b", re.I)),
]


SHOW_IDS = 12


def kinds_of(item: dict) -> list[str]:
    """The kinds of check an item left for the user is, in KINDS order; [] for any other item."""
    if owner_of(item) != "user":
        return []
    text = f"{item.get('item', '')} {item.get('reason', '')}"
    if _DECIDE_FIRST.search(text):
        return []
    found = [k for k, rx in KINDS if rx.search(text)]
    if _PHONE.search(text) and "iphone" not in found and "android" not in found:
        found = ["iphone", "android", *found]
    return found


def release_of(item: dict) -> str | None:
    """The latest release number such as 3105-45 that an item names, or None."""
    found = RELEASE.findall(f"{item.get('item', '')} {item.get('reason', '')}")
    return "-".join(max(found, key=lambda r: (int(r[0]), int(r[1])))) if found else None


def _rel(release: str) -> tuple[int, int]:
    a, b = release.split("-")
    return int(a), int(b)


def _num(item: dict) -> int:
    return int(item["id"][2:]) if str(item.get("id", ""))[2:].isdigit() else 0


def kind_label(kind: str) -> str:
    return msg(f"unverified_kind_{kind}")


def kind_groups(items: list[dict]) -> list[dict]:
    """One row per kind for the user's items: the kind, its newest item, its latest release and how many
    items, open and replaced, stand behind it. In KINDS order; kinds with no open item are left out."""
    rows = []
    for kind, _ in KINDS:
        mine = [x for x in items if kind in (x.get("kinds") or kinds_of(x))]
        if not mine:
            continue
        newest = max(mine, key=lambda x: (str(x.get("at") or ""), _num(x)))
        behind = {x["id"] for x in mine} | {r for x in mine for r in x.get("replaces", [])}
        rows.append({"kind": kind, "item": newest, "release": newest.get("release") or release_of(newest),
                     "count": len(behind)})
    return rows


def _when(item: dict) -> tuple[str, int]:
    """When an item was kept: its time, then the done post it came from (one acceptance keeps several)."""
    return str(item.get("at") or ""), int(item.get("post") or 0)


def _fold(current: list[dict]) -> list[tuple[dict, list[str]]]:
    """Mark the user's items with their kinds and return the older ones that items of the same kind from a
    later acceptance replace, as (item, ids of the items replacing it). Items kept by the same acceptance
    never replace each other: they are different checks of one release."""
    kinded = [(x, kinds_of(x)) for x in current]
    kinded = [(x, ks) for x, ks in kinded if ks]
    latest: dict[str, tuple[str, int]] = {}
    for x, ks in kinded:
        x["kinds"] = ks
        if release_of(x):
            x["release"] = release_of(x)
        for k in ks:
            latest[k] = max(latest.get(k, ("", 0)), _when(x))
    newest: dict[str, tuple[int, int]] = {}  # the newest release a check of each kind is about
    for x, ks in kinded:
        for k in ks:
            if release_of(x):
                newest[k] = max(newest.get(k, (0, 0)), _rel(release_of(x)))
    gone = []
    for x, ks in kinded:
        by: list[str] = []
        if all(latest[k] > _when(x) for k in ks):
            by = sorted({y["id"] for y, ys in kinded for k in ks if k in ys and _when(y) == latest[k]},
                        key=lambda r: int(r[2:]))
        elif release_of(x) and all(newest.get(k, (0, 0)) > _rel(release_of(x)) for k in ks):
            # a check of an older release, though kept later or by the same acceptance
            by = sorted({y["id"] for y, ys in kinded if release_of(y) and set(ks) & set(ys)
                         and _rel(release_of(y)) > _rel(release_of(x))}, key=lambda r: int(r[2:]))
        if by:
            gone.append((x, by))
    ids = {x["id"]: x for x in current}
    for x, by in gone:
        for ref in by:
            target = ids[ref]
            target["replaces"] = list(dict.fromkeys([*target.get("replaces", []), x["id"], *x.get("replaces", [])]))
    return gone


# 自己关掉的项：跟进任务已验收，或修它的任务已验收 ------------------------------------

_SIGNATURE = re.compile(r"[A-Za-z_$][\w$.]*\s+is\s+not\s+defined|\b[A-Z]\w*Error\b(?::\s*[^\s，。,;）)]+)?|`[^`\n]{6,}`")


def _signatures(item: dict) -> list[str]:
    """What a fix task's brief would quote from a defect item: an error such as `choose is not defined`."""
    text = f"{item.get('item', '')} {item.get('reason', '')}"
    if not (is_defect(item.get("item", "")) or is_defect(item.get("reason", ""))):
        return []
    return list(dict.fromkeys(m.group(0).strip("`").lower() for m in _SIGNATURE.finditer(text)))


def _closing(e: Ensemble, current: list[dict], accepted_now: str | None) -> list[tuple[dict, str, str]]:
    """Open items that close themselves, as (item, how, note): their follow-up task is accepted ("followup"),
    or an accepted task whose brief came after the item names its U-n or quotes its error ("fixed")."""
    tasks = e.tasks()["tasks"]
    state = {t["id"]: ("accepted" if t["id"] == accepted_now else t["state"]) for t in tasks}
    done = [t for t in tasks if state[t["id"]] == "accepted"]
    if not done:
        return []
    posts: list[dict] | None = None

    def board() -> list[dict]:
        nonlocal posts
        if posts is None:
            posts = e.posts(0)
        return posts

    out = []
    briefs: dict[str, str] | None = None
    for x in current:
        owner = owner_of(x)
        if owner and owner != "user" and state.get(owner) == "accepted":
            when = None if owner == accepted_now else max(
                (p["seq"] for p in board() if p.get("kind") == "accept" and p.get("task") == owner), default=None)
            if when is None or x.get("post") is None or when > x["post"]:
                out.append((x, "followup", msg("unverified_auto_followup", owner)))
                continue
        if briefs is None:
            by_seq = {p["seq"]: p for p in board()}
            briefs = {t["id"]: f"{t.get('title', '')}\n{by_seq.get(t.get('brief_seq'), {}).get('text', '')}" for t in done}
        signs = _signatures(x)
        for t in done:
            if t["id"] == x.get("task") or (x.get("post") and (t.get("brief_seq") or 0) <= x["post"]):
                continue
            text = briefs[t["id"]]
            if re.search(rf"\b{re.escape(x['id'])}\b", text):
                out.append((x, "fixed", msg("unverified_auto_named", t["id"], t.get("brief_seq") or "-")))
                break
            hit = next((sig for sig in signs if sig in text.lower()), None)
            if hit:
                out.append((x, "fixed", msg("unverified_auto_fixed", t["id"], t.get("brief_seq") or "-", hit)))
                break
    return out


def current_releases(deliverable: dict) -> tuple[str, tuple[int, int] | None, str]:
    """What the result is at now, as a label, the release number before it (None when the records name no
    release), and when the previous record was made ("" when there is none). The release of a record is the
    first one its state names; a result whose records name no release counts each record as one."""
    def head(entry: dict) -> tuple[int, int] | None:
        m = RELEASE.search(entry.get("state", "")) or RELEASE.search(entry.get("open", ""))
        return (int(m.group(1)), int(m.group(2))) if m else None

    current = deliverable.get("current")
    if not current:
        return "", None, ""
    history = deliverable.get("history", [])
    now = head(current)
    if not now:
        return msg("unverified_record_label", str(current.get("at", ""))[5:16]), None, str(history[-1].get("at") or "") if history else ""
    seen: dict[tuple[int, int], str] = {}
    for entry in [*history, current]:
        r = head(entry)
        if r and r not in seen:
            seen[r] = str(entry.get("at") or "")
    before = max((r for r in seen if r < now), default=None)
    return msg("unverified_release_label", "{}-{}".format(*now)), before, seen.get(before, "") if before else ""


def retire_steps(e: Ensemble, ideas: list[dict]) -> list[tuple[dict, str]]:
    """Suggestions that are really the conductor's own next step ("will be run when V1 starts") and that a later
    accepted task has passed: the step was to happen then. Returns (suggestion, the task accepted after it).
    Written before --item-later refused next steps, so older lists hold some. A suggestion that says it is
    optional, waits for the user to decide, or is a step on the live site or a real device stays."""
    def retires(x: dict) -> bool:
        text = f"{x.get('item', '')} {x.get('reason', '')}"
        # a step on the live site or a real device is not done because some other task was accepted
        return bool(x.get("post") and NEXT_STEP.search(text) and not _OPTIONAL.search(text)
                    and not _USER_FIRST.search(text) and not DELIVERED_CHECK.search(text) and not _PHONE.search(text))

    cands = [x for x in ideas if retires(x)]
    if not cands:
        return []
    accepts = [p for p in e.posts(0) if p.get("kind") == "accept" and p.get("task")]
    out = []
    for x in cands:
        later = next((p for p in accepts if p["seq"] > x["post"] and p["task"] != x.get("task")), None)
        if later:
            out.append((x, later["task"]))
    return out


def retire_old(current: list[dict], deliverable: dict) -> list[tuple[dict, str]]:
    """Checks left for the user with no pass condition that are about a release older than the latest two, or
    (naming no release) were kept before the previous release or record came out. Returns (item, the label of
    what replaces it)."""
    label, before, since = current_releases(deliverable)
    if not label or not since and not before:
        return []
    out = []
    for x in current:
        if owner_of(x) != "user" or x.get("check"):
            continue
        rel = release_of(x)
        if (rel and before and _rel(rel) < before) or (not rel and since and str(x.get("at") or "") < since):
            out.append((x, label))
    return out


# 过时的检查（survey-2026-12-20-051441 第 3 条：一场 5 条里 4 条、另一场 6 条里 2 条已经没意义） --------------
# 一条留给用户的检查，用户已经在看板上答了它问的事（审阅这张稿子、拍板这一版）；一条交给任务的项，任务被放弃了；
# 一条写的是比现在成果更老的版本，同类的新检查已经有了。

# 要用户看过拍板的检查（审阅设计稿、确认方案），不是在设备上试的那种
_REVIEW = re.compile(r"审阅|审核|评审|拍板|过目|定稿|\breview(?:s|ed)?\b|\bapprov(?:e|es|al)\b|\bsign[- ]off\b", re.I)
_FILE = re.compile(r"[\w.-]+\.(?:png|jpe?g|webp|gif|svg|pdf|html?|mp4|mov|md)\b", re.I)
_CJK = re.compile(r"[\u4e00-\u9fff]+")
MIN_SHARED = 3  # 审阅类检查和问答至少共用这么多个三字词，才算问的是同一件事


def _grams(text: str) -> set[str]:
    return {run[i:i + 3] for run in _CJK.findall(text) for i in range(len(run) - 2)}


def _about(x: dict, question: dict, answer: str) -> bool:
    """问题（和用户的回答）说的是这条检查：写了它的 U-n、出自同一个任务、点了它要打开的同一个文件，
    或者这是一条审阅类检查，和问答共用至少 MIN_SHARED 个三字词。"""
    text = f"{question.get('text', '')}\n{' '.join(question.get('options') or [])}\n{answer}"
    mine = f"{x.get('item', '')} {x.get('reason', '')} {(x.get('check') or {}).get('open', '')}"
    if re.search(rf"(?<![\w-]){re.escape(x['id'])}(?![\w-])", text):
        return True
    if x.get("task") and question.get("task") == x["task"]:
        return True
    if {f.lower() for f in _FILE.findall(mine)} & {f.lower() for f in _FILE.findall(text)}:
        return True
    return bool(_REVIEW.search(mine)) and len(_grams(mine) & _grams(text)) >= MIN_SHARED


def answered_checks(current: list[dict], posts: list[dict]) -> list[tuple[dict, str, str]]:
    """留给用户的检查里，用户在它留下之后已经在看板上答了同一件事的：(检查, Q-n, 回答时刻)。"""
    from . import ops

    asked = ops.questions(posts, include_answered=True)
    answers = [p for p in posts if p.get("kind") == "answer" and p.get("q") in asked
               and not asked[p["q"]].get("withdrawn")]
    out = []
    for x in current:
        if owner_of(x) != "user":
            continue
        kept_at = int(x.get("post") or 0)
        for a in answers:
            if a["seq"] <= kept_at or (not kept_at and str(a.get("time", "")) <= str(x.get("at") or "")):
                continue
            if _about(x, asked[a["q"]], a.get("text", "")):
                out.append((x, a["q"], str(a.get("time", ""))[5:16]))
                break
    return out


def dropped_owner(e: Ensemble, current: list[dict]) -> list[tuple[dict, str]]:
    """交给某个任务的项，那个任务已经放弃了：(项, 任务)。它们回到指挥手里，归属写成 conductor。"""
    state = {t["id"]: t["state"] for t in e.tasks()["tasks"]}
    return [(x, owner_of(x)) for x in current
            if owner_of(x) not in (None, "user", "later", "conductor") and state.get(owner_of(x)) == "dropped"]


def superseded(current: list[dict], deliverable: dict) -> list[tuple[dict, list[str]]]:
    """留给用户、写的版本比现在的成果老、而同类（真 iPhone、真人听……）已经有更新一条的检查：(检查, 取代它的项)。
    同类的项要全部被取代才合并的规则在 _fold；这里只要求有一类重叠，因为版本已经过去了。"""
    entry = (deliverable or {}).get("current") or {}
    m = RELEASE.search(entry.get("state", "")) or RELEASE.search(entry.get("open", ""))
    if not m:
        return []
    now = (int(m.group(1)), int(m.group(2)))
    users = [(x, x.get("kinds") or kinds_of(x)) for x in current if owner_of(x) == "user"]
    out = []
    for x, ks in users:
        rel = release_of(x)
        if not rel or not ks or _rel(rel) >= now:
            continue
        newer = [y["id"] for y, ys in users if y is not x and set(ks) & set(ys)
                 and ((release_of(y) and _rel(release_of(y)) > _rel(rel)) or (not release_of(y) and _when(y) > _when(x)))]
        if newer:
            out.append((x, newer))
    return out


def settle(e: Ensemble, accepted_now: str | None = None) -> list[str]:
    """Close the items whose follow-up or fix task is accepted, and let the newest item of each kind replace
    the older ones. Writes deliverable.json when anything changed and returns one line per change, for a post.
    Call with the ensemble lock held; accepted_now is a task being accepted whose state is not saved yet."""
    return settle_all(e, accepted_now)[0]


def settle_all(e: Ensemble, accepted_now: str | None = None) -> tuple[list[str], list[dict]]:
    """settle, and the checks that were really questions for the user (they are closed, and the conductor is
    to ask)."""
    data = e._read("deliverable.json", {})
    current = data.get("open_unverified", [])
    ideas = data.setdefault("suggestions", [])
    merged = merge_suggestions(ideas)
    stepped = retire_steps(e, ideas)
    ideas[:] = [x for x in ideas if x not in [y for y, _ in stepped]]
    if not current and not merged and not stepped:
        return [], []
    closing = _closing(e, current, accepted_now)
    gone_ids = {x["id"] for x, _, _ in closing}
    rest = [x for x in current if x["id"] not in gone_ids]
    answered = answered_checks(rest, e.posts(0))
    rest = [x for x in rest if x not in [a for a, _, _ in answered]]
    returned = dropped_owner(e, rest)
    for x, task in returned:  # 留在清单里，归指挥：指挥再决定交给哪个任务、留给用户，或关掉
        x["owner"], x["returned_from"] = "conductor", task
    later_rel = superseded(rest, data)
    rest = [x for x in rest if x not in [o for o, _ in later_rel]]
    # items kept for the user before checks were written as such: suggestions and follow-ups move out, and so
    # do items nobody waits for (no owner, no task, the user not named)
    moved = [x for x in rest if (owner_of(x) == "user" and not x.get("check") and is_later(x))
             or owner_of(x) in (None, "later")]
    rest = [x for x in rest if x not in moved]
    asked = [x for x in rest if owner_of(x) == "user" and not x.get("check") and DECISION.search(x.get("reason", ""))]
    rest = [x for x in rest if x not in asked]
    old = retire_old(rest, data)
    rest = [x for x in rest if x not in [o for o, _ in old]]
    before = [dict(x) for x in rest]
    replaced = _fold(rest)
    if not (closing or replaced or moved or asked or old or merged or stepped or answered or returned or later_rel) \
            and before == rest:
        return [], []
    stamp = _now()
    closed = data.setdefault("closed_unverified", [])
    lines = []
    if moved:
        ideas.extend({**x, "owner": "later", "moved": stamp} for x in moved)
        shown = ", ".join(x["id"] for x in moved[:SHOW_IDS]) + ("…" if len(moved) > SHOW_IDS else "")
        lines.append(msg("unverified_moved_line", len(moved), shown))
        again = merge_suggestions(ideas)
        if again:
            merged += again
    if merged:
        shown = ", ".join(f"{x['id']}→{k['id']}" for k, x in merged[:SHOW_IDS]) + ("…" if len(merged) > SHOW_IDS else "")
        lines.append(msg("unverified_merged_line", len(merged), shown))
    if stepped:
        for x, task in stepped:
            closed.append({**x, "closed": stamp, "how": "step_passed",
                           "evidence": msg("unverified_step_passed_note", task)})
        shown = ", ".join(x["id"] for x, _ in stepped[:SHOW_IDS]) + ("…" if len(stepped) > SHOW_IDS else "")
        lines.append(msg("unverified_step_passed_line", len(stepped), shown))
    for x, how, note in closing:
        closed.append({**x, "closed": stamp, "how": how, "evidence": note})
        lines.append(msg("unverified_auto_line", x["id"], x["item"], note))
    for x in asked:
        note = msg("unverified_asked_note")
        closed.append({**x, "closed": stamp, "how": "decision", "evidence": note})
        lines.append(msg("unverified_asked_line", x["id"], x["item"]))
    if old:
        for x, label in old:
            closed.append({**x, "closed": stamp, "how": "replaced", "replaced_by": [], "replaced_by_release": label,
                           "evidence": msg("unverified_retired_note", label)})
        shown = ", ".join(x["id"] for x, _ in old[:SHOW_IDS]) + ("…" if len(old) > SHOW_IDS else "")
        lines.append(msg("unverified_retired_line", len(old), old[0][1], shown))
    for x, q, when in answered:
        closed.append({**x, "closed": stamp, "how": "answered", "answered_by": q,
                       "evidence": msg("unverified_answered_note", q, when)})
        lines.append(msg("unverified_answered_line", x["id"], x["item"], q, when))
    for x, task in returned:
        lines.append(msg("unverified_returned_line", x["id"], x["item"], task))
    for x, by in later_rel:
        closed.append({**x, "closed": stamp, "how": "replaced", "replaced_by": by,
                       "evidence": msg("unverified_superseded_note", x.get("release") or release_of(x) or "-", ", ".join(by))})
        lines.append(msg("unverified_superseded_line", x["id"], release_of(x) or "-", ", ".join(by)))
    out_ids = {x["id"] for x, _ in replaced}
    for x, by in replaced:
        closed.append({**x, "closed": stamp, "how": "replaced", "replaced_by": by,
                       "evidence": msg("unverified_replaced_note", ", ".join(by))})
    by_new: dict[str, list[str]] = {}
    for x, by in replaced:
        for ref in by:
            by_new.setdefault(ref, []).append(x["id"])
    kept = [x for x in rest if x["id"] not in out_ids]
    for ref, olds in sorted(by_new.items(), key=lambda p: int(p[0][2:])):
        target = next(x for x in kept if x["id"] == ref)
        shown = ", ".join(olds[:SHOW_IDS]) + ("…" if len(olds) > SHOW_IDS else "")
        labels = msg("separator").join(kind_label(k) for k in target["kinds"])
        lines.append(msg("unverified_replaced_line", ref, labels, len(olds), shown))
    data["open_unverified"] = kept
    e._write("deliverable.json", data)
    return lines, asked + [{**x, "returned": True} for x, _ in returned]


def check_followups(e: Ensemble, now: float) -> bool:
    """The scribe's check, every few minutes: settle the kept items, and post what changed. Posted: True."""
    from . import ops

    with e.lock():
        if e.meta().get("ended"):
            return False
        lines, asked = settle_all(e)
        if not lines:
            return False
        text = msg("unverified_settled_post", "\n".join(f"- {x}" for x in lines))
        boss = e.members().get(ops.CONDUCTOR)
        returned = [x for x in asked if x.get("returned")]
        asked = [x for x in asked if not x.get("returned")]
        ask = bool(asked or returned) and boss and not boss.get("dismissed")
        if ask and returned:
            text = msg("unverified_returned_post", ops.CONDUCTOR, "\n".join(
                f"- {x['id']} {x['item']}（{x.get('returned_from')}）" for x in returned)) + "\n" + text
        if ask and asked:
            text = msg("unverified_asked_post", ops.CONDUCTOR, "\n".join(f"- {x['id']} {x['item']}: {x.get('reason', '')}" for x in asked)) + "\n" + text
        ops._append(e, e.members(), msg("scribe"), text, kind="unverified_settled", notify=[ops.CONDUCTOR] if ask else [])
    return True


def _now() -> str:
    from . import ops

    return ops.now()
