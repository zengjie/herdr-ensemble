#!/usr/bin/env python3
"""生成一场虚构的合奏的状态文件，用来测试和展示 Herdr 看板 mod。

虚构的项目：给一个叫 tl 的命令行待办小工具加功能。里面没有这台机器上的任何真实路径、用户名或项目名。

用法：
    python3 herdr-mod/demo/make_demo.py <状态根目录> [--scenario 档位] [--posts N] [--tasks N] [--context 方式] [--id 编号] [--lang zh|en] [--now "YYYY-MM-DD HH:MM:SS"]

在 <状态根目录>/<编号>/ 下写 ensemble.json、members.json、tasks.json、board.jsonl，格式和 src/ensemble/store.py 的一样；
需要时再写 context.json（每位成员的对话有多长），格式和 src/ensemble/context.py 的一样。
看板 mod 的 props 里给 state_dir 就能读它，不会碰 ~/.local/state/herdr-ensemble/：

    tab.new {mod: "ensemble", props: {ensemble: "<编号>", state_dir: "<状态根目录>"}}

档位（--scenario）：
    normal      正常进行中：五位成员各在做事，有已通过的、做完了等检查的、退回修改的、没人接的任务，一个已经回答过的问题
    needs-user  有事等用户：在 normal 的基础上，多一个没回答的问题（带选项）、一位成员的需要人决定、一条场记的提醒
    finished    全部做完已结束：任务都已通过，成员都已离场，合奏已结束
    fresh       刚开场几乎是空的：指挥和一位成员，三个任务，几条帖子
    showcase    给 README 截图用：五位成员用 claude、codex、agy、grok 四种程序，14 个任务各种状态都有（含作废），
                谱上有一串已奏过的、几位正在奏的、两个没人接的；一个等用户回答的问题（三个选项）；帖子里有交付、验收、
                退回、场记的对话偏长提醒和一次换人；codex 成员的对话越过了第一道提醒线。默认带 context.json
    handoff     换人：在 normal 的基础上，场记记下 codex 的提醒线变了（[limits]）、提醒 parser 的对话偏长
                （[context]，第一道线）、指挥请它写交接说明（kind 为 handoff_request）、parser 发交接说明（[handoff]）、
                换人记录（kind 为 rotate）、新的 parser 接着做，最后场记提醒 store 的对话越过了第二道线；
                默认带 context.json（--context mixed）

--context 方式：要不要写 context.json，写成什么样。handoff 档位默认 mixed，其他档位默认 none。
    none     不写（看板上成员卡不画对话长度那一行）
    mixed    每位成员有自己的两道提醒线（LINES）：store 越过第二道，cli 越过第一道，review（gemini）读不到，其余在线下
    over     读得到的成员都越过了自己的第一道线，review 仍读不到
    unknown  文件在，但每位成员都读不到（tokens 是 null）

--posts N：把帖子补到恰好 N 条（用来测性能，例如 500、2000）。补的是成员之间的进度闲聊，插在开场之后，
所以档位结尾的状态不变。N 比这个档位自带的帖子数少时报错。

成员的终端地址是虚构的（t100 起），在一个没有这些终端的 Herdr 里，成员会显示成「终端不在了」；
这是预期的，状态只来自 agents()，这个脚本默认不碰任何终端。

--stand-ins：截图用。给每位在场的成员（含指挥）用 `hc run --bg` 起一个替身终端，替身只用 OSC 7501 报一次状态
（STAND_IN_STATE 里定的 working 或 idle），然后什么也不做；再把 members.json 里的终端地址改成这些终端。替身的程序文件
按成员的程序命名（claude、codex、agy、grok），放在 <编号>/stand-ins/<成员>/ 下。看完运行它打印出来的那一行（逐个 hc kill、hc rm）收掉。
只在演示数据里有效，不影响真实的合奏；会在当前的 Herdr 里多出几个终端，所以只在要截图的那个窗口里用。

只用标准库。同样的参数得到同样的文件（时间以 --now 为准，默认是当前时间）。
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

SCENARIOS = ("normal", "needs-user", "finished", "fresh", "handoff", "showcase")
CONTEXT_MODES = ("none", "mixed", "over", "unknown")
CWD = "/work/tl"  # 虚构的工作目录
TITLE = "给 tl 加标签、截止日期和导出"
MENTION = re.compile(r"(?<![A-Za-z0-9_@/.])@([A-Za-z0-9][A-Za-z0-9_-]*)")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)

# 成员：名字 → (程序, 模型, 强度, 终端)
CAST = {
    "conductor": (None, None, None, "t100"),
    "parser": ("claude", "opus", "high", "t101"),
    "store": ("claude", "sonnet", "medium", "t102"),
    "cli": ("codex", None, "medium", "t103"),
    "docs": ("claude", "haiku", "low", "t104"),
    "review": ("gemini", "pro", "medium", "t105"),
}

# 任务：编号 → (标题, 负责人)
TASKS = {
    "E-1": ("解析 `tl add` 的参数，支持 --due 和 --tag", "parser"),
    "E-2": ("把待办存成 JSON 文件，原子写入，读到坏文件时给出清楚的错误", "store"),
    "E-3": ("`tl list` 按标签和截止日期筛选，输出对齐的表格", "cli"),
    "E-4": ("`tl export` 导出成 Markdown 和 CSV", "cli"),
    "E-5": ("过期的待办在 `tl list` 里标红，并在末尾给出过期条数", "parser"),
    "E-6": ("README 和 --help 的文案，附三个常用例子", "docs"),
    "E-7": ("给所有命令补测试，覆盖率到 90%", "review"),
    "E-8": ("发布前检查：版本号、打包、CHANGELOG", None),
}

# 各档位里每个任务的状态
STATES = {
    "normal": {"E-1": "accepted", "E-2": "accepted", "E-3": "reported", "E-4": "claimed", "E-5": "returned",
               "E-6": "claimed", "E-7": "claimed", "E-8": "open"},
    "needs-user": {"E-1": "accepted", "E-2": "accepted", "E-3": "reported", "E-4": "claimed", "E-5": "returned",
                   "E-6": "reported", "E-7": "claimed", "E-8": "open"},
    "finished": {k: "accepted" for k in TASKS},
    "fresh": {"E-1": "claimed", "E-2": "open", "E-3": "open"},
}
STATES["handoff"] = dict(STATES["normal"])

# 换人档位的几条帖子。[context] 提醒照抄 src/ensemble/messages.py 的 ctx_reminder（第一道线）和 ctx_reminder2（第二道线），
# 提醒线变了的记录照抄 limits_changed，交接请求照抄 handoff_request（总是英文），换人记录照抄 rotate_note。
# 看板 mod 按这些格式读出成员名、数字和新旧值。
BASIS_DEFAULT = "基础值是社区经验，不是实测：对话长不一定做得差，但越长越容易被旧内容干扰。想按自己的数据调整，看 `ens limits` 和 `ens stats`，再改状态目录下的 context-limits.json。"
EN_BASIS_DEFAULT = ("The base value comes from community experience, not from measurement: a long conversation does not always do worse, "
                    "but the longer it gets, the more old content can interfere. To tune it with your own data, "
                    "see `ens limits` and `ens stats`, then edit context-limits.json in the state directory.")
CTX1 = ("@conductor [context] parser 的对话已有约 412000 token（占窗口的 41%，148 次模型调用，压缩过 1 次），超过了 400000。"
        "现在是任务边界（parser 刚报告了任务 E-5）。两条出路：1. 验收这一项之后换人：`ens rotate parser`，它先写一份交接说明，新成员带着交接说明接手；"
        "2. 让它继续，什么都不用做，它的对话回到 400000 以下之前这条提醒不会再发。这条线是 400000，来源：基础值，来自社区经验。" + BASIS_DEFAULT)
EN_CTX1 = ("@conductor [context] parser’s conversation now holds about 412000 tokens (41% of its window, 148 model calls, compacted 1 times), over 400000. "
           "This is a task boundary (parser just reported task E-5). Two options: 1. After you settle this one, replace it with `ens rotate parser`. "
           "It writes a handoff note first, and the new member starts from that note. 2. Let it continue and do nothing. "
           "No further reminder is sent until its conversation drops back under 400000. This line is 400000. Source: base value, from community experience. "
           + EN_BASIS_DEFAULT)
CTX2 = ("@conductor [context] store 的对话已有约 345000 token（占窗口的 86%，97 次模型调用，压缩过 0 次），超过了第二道线 340000。"
        "窗口快用满时这个程序会自动压缩，压缩会丢细节。建议现在就让它写交接说明换人：`ens rotate store`（它现在的任务 E-2）。"
        "不换的话，它的对话回到 340000 以下之前这条提醒不会再发。这条线是 窗口的 85%，来源：基础值，来自社区经验。" + BASIS_DEFAULT)
EN_CTX2 = ("@conductor [context] store’s conversation now holds about 345000 tokens (86% of its window, 97 model calls, compacted 0 times), over the second line, 340000. "
           "When the window is nearly full the program compacts the conversation by itself, and compaction loses detail. "
           "Replace it now: `ens rotate store` makes it write a handoff note first (its current task: E-2). "
           "If you do not, no further reminder is sent until its conversation drops back under 340000. "
           "This line is 85% of the window. Source: base value, from community experience. " + EN_BASIS_DEFAULT)
LIMITS_NOTE = ("@conductor [limits] codex 的提醒线变了：第一道线 窗口的 60% → 150000，第二道线 窗口的 85% → 窗口的 85%。"
               "原因：context-limits.json 里这一项变了。ens 不会自己改线；请把这个变化告诉用户。")
EN_LIMITS_NOTE = ("@conductor [limits] The reminder lines for codex changed: first line 60% of the window → 150000, "
                  "second line 85% of the window → 85% of the window. Reason: the entry in context-limits.json changed. "
                  "ens never changes lines by itself; please tell the user about this change.")
HANDOFF_REQUEST = ("@{name} Please post a handoff note. A replacement will not get your conversation, only the brief and this note. "
                   "Post it with `ens post - <<'EOF'`, starting with `@conductor [handoff]`, in exactly these five sections. "
                   "Write only what the next member needs, with no command output or file contents:\n"
                   "## Where things stand\n## Files I own\n## Decisions and why\n## Pitfalls hit\n## Still to do\n"
                   "End your turn after posting and do not start new work.")
HANDOFF_NOTE = """@conductor [handoff] E-5 过期标红的交接说明

## 现在做到哪
- `NO_COLOR` 优先、没有颜色时用 `!` 标记，已经改完，`uv run pytest -q` 44 项通过，还没交 [done]。
- 浅色底的终端只在测试里模拟过，没在真终端里看过。

## 我负责的文件
- `src/tl/color.py`：判断用不用颜色、用哪种颜色。
- `src/tl/list.py` 里的 `render_table`：过期的行怎么画。

## 定下的事和原因
- 不写死 ANSI 红色：用户的终端是浅色底，固定的红色看不清（这是 E-5 被退回的原因）。
- 没有颜色时用 `!`，不用 `*`：`*` 在 Markdown 导出里有别的意思。

## 踩过的坑
- `NO_COLOR` 设成空字符串也算设了，按约定要当成不用颜色。

## 还没做完
- 交 [done]，等指挥检查。"""
EN_HANDOFF_NOTE = """@conductor [handoff] Handoff note for E-5, marking overdue todos

## Where things stand
- `NO_COLOR` comes first and `!` marks overdue rows when there is no color. Done; `uv run pytest -q` 44 passed. [done] not posted yet.
- A light terminal background was only simulated in tests, not checked in a real terminal.

## Files I own
- `src/tl/color.py`: decides whether to use color and which one.
- `render_table` in `src/tl/list.py`: how overdue rows are drawn.

## Decisions and why
- No fixed ANSI red: the user's terminal has a light background and the red was unreadable (why E-5 was sent back).
- `!` rather than `*` without color: `*` means something else in the Markdown export.

## Pitfalls hit
- `NO_COLOR` set to an empty string still counts as set and means no color.

## Still to do
- Post [done] and wait for the conductor's check."""
ROTATE_NOTE = "parser 换人：claude opus/high → claude opus/high；交接说明 #{handoff1}"
EN_ROTATE_NOTE = "parser rotated: claude opus/high -> claude opus/high; handoff note #{handoff1}"
NEW_PARSER = "@conductor 我是接手的 parser，交接说明 #{handoff1} 读完了。先在自己的目录里跑一遍 `uv run pytest -q`，没问题就交 E-5。"
EN_NEW_PARSER = "@conductor I'm the new parser and I've read the handoff note #{handoff1}. I'll run `uv run pytest -q` in my folder first and post E-5 if it passes."


class Post:
    """一条帖子，序号和时间等整份帖子排好以后再填。"""

    def __init__(self, agent, text, gap=2, key=None, **extra):
        self.agent, self.text, self.gap, self.key, self.extra = agent, text, gap, key, extra


def P(agent, text, gap=2, key=None, **extra):
    return Post(agent, text, gap, key, **extra)


# 英文版 --------------------------------------------------------------------
# English version of the demo texts. Keys are prefixes (first 24 characters) of the Chinese post text.
EN_TITLE = "Add tags, due dates and export to tl"
EN_TASKS = {
    "E-1": "Parse the arguments of `tl add`, with --due and --tag",
    "E-2": "Store todos in a JSON file with atomic writes and a clear error for a corrupt file",
    "E-3": "`tl list` filters by tag and due date and prints an aligned table",
    "E-4": "`tl export` writes Markdown and CSV",
    "E-5": "Mark overdue todos red in `tl list` and print the overdue count at the end",
    "E-6": "README and --help text, with three common examples",
    "E-7": "Add tests for every command, reaching 90% coverage",
    "E-8": "Pre-release checks: version number, packaging, CHANGELOG",
}
EN_LONG_REPORT = """@conductor [done] E-3: the filters and the table in `tl list` are finished. Nothing is staged or committed.

What changed:
- `tl list --tag work` lists only todos with that tag. You can repeat `--tag`; it then means "has all of these tags".
- `tl list --due today|week|overdue` filters by due date. `overdue` lists only todos that are past due and not done.
- Every table column is aligned by display width (a wide character takes two cells). A title that is too wide for the terminal is cut with `…` instead of wrapping.

Usage:

```sh
tl list --tag work --due week
#  ID  Title               Tag    Due
#  3   Write weekly note   work   Fri
#  7   Sync schedule w/ Lin work  Thu
```

Checks: `uv run pytest -q` 38 passed; `ruff check` is clean. I also tried an empty list, a thousand todos, and titles with emoji and full-width spaces by hand. Alignment is right in all of them.

Not verified: what it looks like when the terminal is narrower than 40 columns. I only checked by reading the code.

The design basis is in #{brief3}, and the field names match what store said in #{store_note}."""
EN_LONG_CODE = """@cli Here is how my `load()` handles a corrupt file now. Call it from `list` directly, no need to wrap it again:

```python
def load(path: Path) -> list[Todo]:
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as e:
        raise StoreError(f"{path} is not valid JSON (line {e.lineno}). A backup is at {path}.bak") from e
    return [Todo.from_dict(d) for d in raw["todos"]]
```

Two things to note: a missing file returns an empty list, not an error; a corrupt file is copied to `.bak` first and then reported, never overwritten. Details in #{brief2}."""
EN = {
 "@parser 先做 E-1：解析 `tl add`": "@parser Start with E-1: parse the arguments of `tl add`, with --due and --tag.\n\nRequirements: `--due` accepts `2026-12-20`, `friday` and `+3d`; `--tag` can be repeated. Write the tests first, then the code.",
 "@store E-2：把待办存成 JSON 文件。": "@store E-2: store the todos in a JSON file.\n\n- Write to a temp file, then rename, so a crash never leaves half a file.\n- Don't swallow a corrupt file: copy it to `.bak`, then report an error people can understand.\n- Agree on the field names with parser first, don't each invent your own.",
 "@parser 字段我打算叫 `due`": "@parser I plan to call the fields `due` (an ISO date string) and `tags` (a list of strings). Can you give me that shape after parsing?",
 "@store 行。`due` 我统一转成": "@store Yes. I turn `due` into `YYYY-MM-DD` and use null when there is no due date, never an empty string.",
 "@cli E-3：`tl list` 按标签和截止日期筛选": "@cli E-3: `tl list` filters by tag and due date and prints an aligned table. Wait until the interfaces of E-1 and E-2 are settled, and read `src/tl/list.py` first.",
 "@conductor [checkpoint] E-1：`add` 的三种日期": "@conductor [checkpoint] E-1: all three date formats work in `add`, and `--tag` can be repeated. Still to do: `+3d` at the end of a month.\n\nChecks: `uv run pytest tests/test_add.py -q` 14 passed.",
 "@cli 我这边的 `load()` 现在是这样处理坏文件的": EN_LONG_CODE,
 "@conductor [done] E-1：`tl add` 的参数解析做完了": "@conductor [done] E-1: argument parsing for `tl add` is finished.\n\nAll three `--due` formats and repeated `--tag` have tests. The end-of-month case (January 31 plus one month) now lands on the last day of that month.\n\nChecks: `uv run pytest -q` 31 passed.",
 "@conductor [done] E-2：存储做完了": "@conductor [done] E-2: storage is finished. A corrupt file is first backed up to `.bak`.\n\nChecks: `uv run pytest -q` 36 passed. I also cut the file in half by hand and read it again, and the error message is right.",
 "@parser E-5：过期的待办在 `tl list` 里标红": "@parser E-5: mark overdue todos red in `tl list` and print the overdue count at the end. It depends on the table from E-3, so read `render_table` in `src/tl/list.py` first.",
 "@docs E-6：README 和 `--help` 的文案": "@docs E-6: README and --help text, with three common examples. Don't write export yet, it isn't decided.",
 "@review E-7：给所有命令补测试": "@review E-7: add tests for every command, reaching 90% coverage. First run `uv run pytest --cov` to see where it is now.",
 "@cli E-4：`tl export` 导出成 Markdown": "@cli E-4: `tl export` writes Markdown and CSV. Do Markdown first.",
 "导出格式两个都做还是先做一个？": "Do both export formats, or start with one? Asking the user first.",
 "两个都做": "Both",
 "@cli 用户定了：Markdown 和 CSV": "@cli The user decided: do both Markdown and CSV, Markdown first.",
 "@conductor 现在覆盖率是 71%": "@conductor Coverage is 71% now. What's missing is mostly the corrupt-file path in `store` and the bad-argument path in `add`. I'll cover those two first.",
 "@conductor [checkpoint] E-6：README 的「安装」": "@conductor [checkpoint] E-6: the \"Install\" and \"First use\" parts of the README are written. The three --help examples still lack `list`.\n\nChecks: I ran every command in the README in a temp directory.",
 "@conductor [done] E-3：`tl list` 的筛选和表格": EN_LONG_REPORT,
 "@conductor [done] E-5：过期标红做完了。": "@conductor [done] E-5: overdue marking is finished.\n\nChanged `render_table`: overdue rows are red, and the end says \"2 overdue\". If nothing is overdue the line is left out.\n\nChecks: `uv run pytest -q` 42 passed.",
 "@parser [returned] E-5 不是你做得不好": "@parser [returned] E-5 isn't you doing it badly: the red is a fixed ANSI red, and the user's terminal has a light background, so it can't be read. Please read `NO_COLOR` and the terminal foreground color instead, and use a `!` marker when there is no color.",
 "@conductor 收到，改成 `NO_COLOR` 优先": "@conductor Got it: `NO_COLOR` first, and a `!` when there is no color. This time I put the color logic into its own `color.py` so it is easy to test.",
 "@conductor [checkpoint] E-4：Markdown 导出做完了": "@conductor [checkpoint] E-4: Markdown export is done, the header and the alignment line are right, CSV isn't started.\n\nChecks: `uv run pytest tests/test_export.py -q` 9 passed.",
 "@conductor [blocked] 有件事要人来决定": "@conductor [blocked] Something needs a person to decide: should the `.bak` backup keep only the latest copy?\n\nIf we keep many, every corrupt read adds a file, and on a failing disk they pile up. If we keep one, the second failure loses the original content of the first. I lean towards keeping one, but this is a trade-off about user data and not mine to decide.",
 "@store 先只留一份，加一个": "@store Keep one for now, and leave a `--keep-backups N` switch for later. Go with that.",
 "@conductor 好，我先按只留一份做": "@conductor OK, I'll keep one for now. I won't implement the switch yet, only leave one line about it in `--help`.",
 "@conductor [stall] 距离上一条帖子已经 9 分钟": "@conductor [stall] It has been 9 minutes since the last post and nobody is posting. review is working, parser and cli are both waiting. Is someone waiting on the conductor?",
 "@parser @cli 没人卡在我这里": "@parser @cli Nobody is stuck on me. parser keeps working on E-5 and cli keeps on CSV. If you have a problem, call me directly.",
 "@conductor [done] E-6：README 和 `--help` 都写完了": "@conductor [done] E-6: README and `--help` are both written, and the three examples all ran in a temp directory.\n\nChecks: `markdown-link-check README.md` found no dead links.",
 "@conductor [checkpoint] E-7：覆盖率到了 84%": "@conductor [checkpoint] E-7: coverage is at 84%. What's left is the CSV branch of `export`; I'll add it after cli finishes.",
 "@conductor [stall] 距离上一条帖子已经 18 分钟": "@conductor [stall] It has been 18 minutes since the last post, and nobody answered after a member (store) posted [blocked].",
 "发布前有个问题要用户定，先问。": "There is a pre-release question for the user. Asking first.",
 "E-8：发布前检查。版本号改成 0.1.0": "E-8: pre-release checks. The version is now 0.1.0, I looked at the package `uv build` produced, and the CHANGELOG is updated.",
 "全部任务都通过了，这场合奏结束。": "All tasks passed, so this ensemble ends here. The 0.1.0 tag is in place.",
 "E-2 和 E-3 先放在任务清单里": "E-2 and E-3 stay in the task list for now. I'll split them once the argument format of E-1 is settled.",
 "@conductor 收到。我先看现在的 `add`": "@conductor Got it. I'll first look at how `add` parses arguments now and post the first progress in ten minutes.",
}
EN_OPTIONS = {"只做 Markdown": "Markdown only", "只做 CSV": "CSV only", "两个都做": "Both", "先发 0.1.0 预览版": "Release 0.1.0 as a preview", "再多测一轮": "Test one more round"}
EN_FILLER = [
    ("parser", "@conductor [checkpoint] {task}: {what}.\n\nChecks: `uv run pytest tests/ -q` {n} passed."),
    ("store", "@conductor [checkpoint] {task}: {what}. Checks: `uv run pytest -q` {n} passed."),
    ("cli", "@conductor [checkpoint] {task}: {what}. I tried it by hand on a list of {rows} todos and the alignment is fine."),
    ("review", "@conductor [checkpoint] E-7: added {n} tests, coverage {cov}%.\n\nStill missing: the error paths of `export`."),
    ("docs", "@conductor [checkpoint] E-6: {what}."),
]
EN_WHAT = ["merged the repeated date parsing into one function", "added cases for empty input and very long titles",
           "made every error message say what was done, what went wrong and what to do",
           "moved the table width calculation into `display_width()`", "fixed a typo that only showed up with Windows paths",
           "marked slow tests as `slow` so they don't run by default"]
EN_QUESTIONS = ["@{who} Did the signature of your `{fn}` change? I'm still calling the old one.", "@{who} Could you paste the interface of {task} first? I'll write the tests against it."]
EN_LOG = """@conductor The output of `uv run pytest -q` has a warning. I'm pasting it here, it doesn't change the result:

```text
tests/test_export.py::test_csv_quotes
  /work/tl/src/tl/export.py:41: DeprecationWarning: the default of csv.writer(lineterminator) will change in a future version
    w = csv.writer(f)
tests/test_list.py::test_wide_chars
  /work/tl/src/tl/list.py:88: UserWarning: could not read the terminal width, assuming 80 columns
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
38 passed, 2 warnings in 1.9s
```"""
EN_LONGTEXT = "This is a very long note used to test folding and rendering speed. " + "Every line is plain text, with no tags and no code. " * 14


# 帖子 ----------------------------------------------------------------------

LONG_REPORT = """@conductor [done] E-3：`tl list` 的筛选和表格已经做完，没有 git add / commit。

改了什么：
- `tl list --tag 工作` 只列带这个标签的；可以重复写 `--tag`，意思是「同时带这些标签」。
- `tl list --due today|week|overdue` 按截止日期筛选；`overdue` 只列已经过期而且没做完的。
- 表格每列按显示宽度对齐（中文占两格），超出终端宽度的标题用 `…` 截断，不会折行。

这样用：

```sh
tl list --tag 工作 --due week
#  ID  标题            标签   截止
#  3   写周报          工作   周五
#  7   和 Lin 对一下排期 工作   周四
```

检查：`uv run pytest -q` 38 项通过；`ruff check` 没有问题。另外手工试了空列表、一千条待办、标题里有 emoji 和全角空格，对齐都对。

没验证的：终端宽度小于 40 时的样子，只靠读代码判断。

设计依据在 #{brief3}，和 #{store_note} 里 store 说的字段名一致。"""

LONG_CODE = """@cli 我这边的 `load()` 现在是这样处理坏文件的，你在 `list` 里直接调用就行，不用再包一层：

```python
def load(path: Path) -> list[Todo]:
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as e:
        raise StoreError(f"{path} 不是有效的 JSON（第 {e.lineno} 行）。备份在 {path}.bak") from e
    return [Todo.from_dict(d) for d in raw["todos"]]
```

注意两点：文件不存在返回空列表，不是错误；坏文件会先复制成 `.bak` 再报错，不会覆盖。详见 #{brief2}。"""


def tr_text(text: str, lang: str) -> str:
    """lang 是 en 时把一条中文帖子换成英文版（按开头 24 个字匹配）；已经是纯英文的（例如 [accepted] E-1）不动。"""
    if lang != "en":
        return text
    for k, v in EN.items():
        if text.startswith(k):
            return v
    for zh, en in ((HANDOFF_NOTE, EN_HANDOFF_NOTE), (ROTATE_NOTE, EN_ROTATE_NOTE), (NEW_PARSER, EN_NEW_PARSER),
                   (CTX1, EN_CTX1), (CTX2, EN_CTX2), (LIMITS_NOTE, EN_LIMITS_NOTE)):
        if text == zh:
            return en
    m = re.fullmatch(r"(\w+) 已离场", text)
    if m:
        return f"{m.group(1)} left"
    m = re.match(r"@conductor \[done\] (E-\d+)：做完了。", text)
    if m:
        return f"@conductor [done] {m.group(1)}: finished.\n\nChecks: `uv run pytest -q` all passed."
    if re.search(r"[一-龥]", text):
        raise SystemExit(f"没有英文版的帖子：{text[:40]!r}")
    return text


def build(scenario: str) -> dict:
    """某个档位自带的帖子、各成员读到的位置、是否已结束。"""
    posts: list[Post] = []
    add = posts.append
    t = STATES[scenario]
    ended = scenario == "finished"

    if scenario == "handoff":  # normal 加上换人的几条
        spec = build("normal")
        add = spec["posts"].append
        add(P("场记", LIMITS_NOTE, 4, kind="limits"))
        add(P("场记", CTX1, 2, "ctx1"))
        add(P("conductor", HANDOFF_REQUEST.format(name="parser"), 2, "ask1", kind="handoff_request", member="parser", task="E-5"))
        add(P("parser", HANDOFF_NOTE, 4, "handoff1", task="E-5"))
        add(P("conductor", ROTATE_NOTE, 2, kind="rotate", member="parser", task="E-5"))
        add(P("parser", NEW_PARSER, 3))
        add(P("场记", CTX2, 5, "ctx2"))
        spec["read"] = {"cli": 1, "conductor": 1}
        return spec

    if scenario == "fresh":
        add(P("conductor", "@parser 先做 E-1：解析 `tl add` 的参数，支持 --due 和 --tag。\n\n要求：`--due` 接受 `2026-12-20`、`friday`、`+3d` 三种写法；`--tag` 可以重复。先写测试再实现。",
              0, "brief1", kind="brief", task="E-1"))
        add(P("conductor", "E-2 和 E-3 先放在任务清单里，等 E-1 的参数格式定下来再分。", 1))
        add(P("parser", "@conductor 收到。我先看现在的 `add` 是怎么解析参数的，十分钟后发第一个进展。", 1))
        return {"posts": posts, "read": {}, "ended": False}

    # 开场 ---------------------------------------------------------------
    add(P("conductor", "@parser 先做 E-1：解析 `tl add` 的参数，支持 --due 和 --tag。\n\n要求：`--due` 接受 `2026-12-20`、`friday`、`+3d` 三种写法；`--tag` 可以重复。先写测试再实现。",
          0, "brief1", kind="brief", task="E-1"))
    add(P("conductor", "@store E-2：把待办存成 JSON 文件。\n\n- 写文件用「先写临时文件再改名」，中途崩溃不会留下半个文件。\n- 读到坏文件时不要吞掉：复制成 `.bak`，再报一个能看懂的错误。\n- 字段名先和 parser 对一下，别各写各的。",
          1, "brief2", kind="brief", task="E-2"))
    add(P("store", "@parser 字段我打算叫 `due`（ISO 日期字符串）和 `tags`（字符串列表），你解析出来就给这个形状，行不行？", 3, "store_note"))
    add(P("parser", "@store 行。`due` 我统一转成 `YYYY-MM-DD`，没写截止日期就是 null，不是空字符串。", 2))
    add(P("conductor", "@cli E-3：`tl list` 按标签和截止日期筛选，输出对齐的表格。等 E-1 和 E-2 的接口定了再动手，先读 `src/tl/list.py`。",
          4, "brief3", kind="brief", task="E-3"))
    add(P("parser", "@conductor [checkpoint] E-1：`add` 的三种日期写法都通了，`--tag` 可以重复。还差：`+3d` 遇到月底的边界情况。\n\n检查：`uv run pytest tests/test_add.py -q` 14 项通过。",
          12, "parser_cp1"))
    add(P("store", LONG_CODE, 6, "code_note"))
    add(P("parser", "@conductor [done] E-1：`tl add` 的参数解析做完了。\n\n`--due` 的三种写法和 `--tag` 重复都有测试；月底的边界情况（1 月 31 日加一个月）改成落在当月最后一天。\n\n检查：`uv run pytest -q` 31 项通过。",
          9, "parser_done1", task="E-1"))
    add(P("conductor", "[accepted] E-1", 3, kind="accept", task="E-1"))
    add(P("store", "@conductor [done] E-2：存储做完了，坏文件会先备份成 `.bak`。\n\n检查：`uv run pytest -q` 36 项通过，另外手工把文件截断一半再读，报错信息是对的。",
          8, "store_done2", task="E-2"))
    add(P("conductor", "[accepted] E-2", 2, kind="accept", task="E-2"))
    add(P("conductor", "@parser E-5：过期的待办在 `tl list` 里标红，并在末尾给出过期条数。依赖 E-3 的表格，先读 `src/tl/list.py` 里 `render_table`。",
          1, "brief5", kind="brief", task="E-5"))
    add(P("conductor", "@docs E-6：README 和 `--help` 的文案，附三个常用例子。先别写 export，那个还没定。", 1, "brief6", kind="brief", task="E-6"))
    add(P("conductor", "@review E-7：给所有命令补测试，覆盖率到 90%。先跑一遍 `uv run pytest --cov` 看现在是多少。", 1, "brief7", kind="brief", task="E-7"))
    add(P("conductor", "@cli E-4：`tl export` 导出成 Markdown 和 CSV。先做 Markdown。", 1, "brief4", kind="brief", task="E-4"))
    add(P("conductor", "导出格式两个都做还是先做一个？先问用户。", 1,
          q="Q-1", options=["只做 Markdown", "只做 CSV", "两个都做"], kind="question"))
    add(P("user", "两个都做", 3, q="Q-1", kind="answer"))
    add(P("conductor", "@cli 用户定了：Markdown 和 CSV 两个都做，先 Markdown。", 1))
    add(P("review", "@conductor 现在覆盖率是 71%，缺的主要是 `store` 的坏文件路径和 `add` 的错误参数。我先补这两块。", 5))
    add(P("docs", "@conductor [checkpoint] E-6：README 的「安装」和「第一次使用」写完了，`--help` 的三个例子还差 `list`。\n\n检查：README 里每条命令我都在临时目录里跑过一遍。", 7))
    add(P("cli", LONG_REPORT, 15, "cli_done3", task="E-3"))
    add(P("parser", "@conductor [done] E-5：过期标红做完了。\n\n改了 `render_table`：过期的行标红，末尾写「2 条已过期」。没有过期的就不写这一行。\n\n检查：`uv run pytest -q` 42 项通过。", 6, "parser_done5", task="E-5"))
    add(P("conductor", "@parser [returned] E-5 不是你做得不好：标红用了固定的 ANSI 红色，用户的终端是浅色底，看不清。请改成读 `NO_COLOR` 和终端的前景色，没有颜色时用 `!` 标记。",
          5, kind="return", task="E-5"))
    add(P("parser", "@conductor 收到，改成 `NO_COLOR` 优先、没有颜色就用 `!`。这一版我把颜色逻辑单独放进 `color.py`，方便测。", 3))
    if t["E-6"] == "reported":  # needs-user 里 docs 已经交了
        add(P("docs", "@conductor [done] E-6：README 和 `--help` 都写完了，三个例子都在临时目录里跑通。\n\n检查：`markdown-link-check README.md` 没有死链。", 5, "docs_done6", task="E-6"))
    add(P("cli", "@conductor [checkpoint] E-4：Markdown 导出做完了，表头和对齐线都对，CSV 还没动。\n\n检查：`uv run pytest tests/test_export.py -q` 9 项通过。", 8))

    if scenario in ("normal", "needs-user"):
        add(P("store", "@conductor [blocked] 有件事要人来决定：`.bak` 备份要不要只留最近一份？\n\n留多份的话每次读到坏文件都会多一个文件，一个坏掉的磁盘上会越攒越多；只留一份，则第二次出错时第一次的原始内容就没了。我倾向于只留一份，但这是用户数据的取舍，不该我定。",
              4, "store_blocked"))
        if scenario == "normal":
            add(P("conductor", "@store 先只留一份，加一个 `--keep-backups N` 的开关留给以后。你照这个做。", 3))
            add(P("store", "@conductor 好，我先按只留一份做，开关的接口先不实现，只在 `--help` 里留一行说明。", 2))
            add(P("场记", "@conductor [stall] 距离上一条帖子已经 9 分钟，没有人在发帖；review 在工作，parser 和 cli 都停在等待状态。是不是有谁在等指挥？", 9, "stall1", kind="stall"))
            add(P("conductor", "@parser @cli 没人卡在我这里。parser 继续改 E-5，cli 继续 CSV；有问题直接点我。", 2))
        else:
            add(P("review", "@conductor [checkpoint] E-7：覆盖率到了 84%，剩下的是 `export` 的 CSV 分支，等 cli 做完再补。", 4))
            add(P("场记", "@conductor [stall] 距离上一条帖子已经 18 分钟，有一位成员（store）发了 [blocked] 之后没有人回应。", 14, "stall1", kind="stall"))
            add(P("conductor", "发布前有个问题要用户定，先问。", 1,
                  q="Q-2", options=["先发 0.1.0 预览版", "再多测一轮"], kind="question"))

    if ended:
        add(P("conductor", "[accepted] E-3", 2, kind="accept", task="E-3"))
        for who, last in (("parser", "E-5"), ("store", "E-2"), ("cli", "E-4"), ("docs", "E-6"), ("review", "E-7")):
            add(P(who, f"@conductor [done] {last}：做完了。\n\n检查：`uv run pytest -q` 全部通过。", 3, task=last))
            add(P("conductor", f"[accepted] {last}", 1, kind="accept", task=last))
        add(P("conductor", "E-8：发布前检查。版本号改成 0.1.0，`uv build` 打出来的包我看过，CHANGELOG 补了。", 4, task="E-8"))
        add(P("conductor", "[accepted] E-8", 1, kind="accept", task="E-8"))
        for who in ("parser", "store", "cli", "docs", "review"):
            add(P("conductor", f"{who} 已离场", 1, kind="dismiss"))
        add(P("conductor", "全部任务都通过了，这场合奏结束。0.1.0 的标签已经打上。", 2))

    # 各成员读到的位置：默认读完；点名里最后几条没读（按档位）
    unread = {"normal": {"cli": 1, "parser": 1}, "needs-user": {"conductor": 3, "cli": 1}, "finished": {}}[scenario]
    return {"posts": posts, "read": unread, "ended": ended}


FILLER = [
    ("parser", "@conductor [checkpoint] {task}：{what}。\n\n检查：`uv run pytest tests/ -q` {n} 项通过。"),
    ("store", "@conductor [checkpoint] {task}：{what}。检查：`uv run pytest -q` {n} 项通过。"),
    ("cli", "@conductor [checkpoint] {task}：{what}，手工在 {rows} 行的待办上试过，对齐没问题。"),
    ("review", "@conductor [checkpoint] E-7：补了 {n} 个测试，覆盖率 {cov}%。\n\n还缺：`export` 的错误路径。"),
    ("docs", "@conductor [checkpoint] E-6：{what}。"),
]
WHAT = ["把重复的日期解析合成一个函数", "补了空输入和超长标题的用例", "把错误信息统一成「做了什么、哪里错了、怎么办」三段",
        "把表格宽度的计算抽成 `display_width()`", "修了一个只在 Windows 路径下出现的拼写", "把慢的测试标成 `slow`，默认不跑"]
QUESTIONS = ["@{who} 你那边的 `{fn}` 签名改了吗？我这边还按旧的在调。", "@{who} 能不能先把 {task} 的接口贴一下，我对着写测试。"]
LOG = """@conductor 跑 `uv run pytest -q` 的输出里有一个警告，贴在这里，不影响结果：

```text
tests/test_export.py::test_csv_quotes
  /work/tl/src/tl/export.py:41: DeprecationWarning: csv.writer(lineterminator) 默认值将在未来版本改变
    w = csv.writer(f)
tests/test_list.py::test_wide_chars
  /work/tl/src/tl/list.py:88: UserWarning: 终端宽度读不到，按 80 列处理
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
38 passed, 2 warnings in 1.9s
```"""


def filler(n: int, rng: random.Random, lang: str = "zh") -> list[Post]:
    out = []
    fills, whats, questions, log, longtext = (EN_FILLER, EN_WHAT, EN_QUESTIONS, EN_LOG, EN_LONGTEXT) if lang == "en" else (FILLER, WHAT, QUESTIONS, LOG, "这是一条很长的说明，用来测折叠和渲染的速度。" + "每一行都是一段普通的文字，没有标记，也没有代码。" * 14)
    ack = "@{m} Got it, keep going. If {t} changes, say so on the board." if lang == "en" else "@{m} 收到，继续。{t} 有变化直接在看板上说。"
    members = ["parser", "store", "cli", "docs", "review"]
    for i in range(n):
        r = rng.random()
        task = rng.choice(list(TASKS))
        if r < 0.55:
            who, tpl = rng.choice(fills)
            text = tpl.format(task=task, what=rng.choice(whats), n=rng.randint(12, 90), rows=rng.choice([40, 1000, 5000]), cov=rng.randint(71, 93))
            out.append(P(who, text, rng.randint(1, 6)))
        elif r < 0.75:
            who, other = rng.sample(members, 2)
            out.append(P(who, rng.choice(questions).format(who=other, fn=rng.choice(["load", "render_table", "parse_due"]), task=task), rng.randint(1, 4)))
        elif r < 0.9:
            out.append(P("conductor", ack.format(m=rng.choice(members), t=task), rng.randint(1, 3)))
        elif r < 0.95:
            out.append(P(rng.choice(members), log, rng.randint(2, 6)))
        else:
            out.append(P(rng.choice(members), longtext, rng.randint(2, 6)))
    return out


# 截图用的一场（showcase） ------------------------------------------------------------
# 成员：名字 → (程序, 模型, 强度, 终端)。codex 和 grok 不写模型，成员卡上就写程序名，四种程序在图上都看得出来。
SHOW_CAST = {
    "conductor": (None, None, None, "t100"),
    "parser": ("claude", "opus", "high", "t101"),
    "store": ("codex", None, None, "t102"),
    "cli": ("agy", "gemini-4-neon", "medium", "t103"),
    "docs": ("grok", None, None, "t104"),
    "review": ("claude", "sonnet", "medium", "t105"),
}
# 替身终端报的状态：做完等检查的 cli 是空闲，其余在工作；指挥在和用户说话之外是空闲
STAND_IN_STATE = {"conductor": "idle", "parser": "working", "store": "working", "cli": "idle", "docs": "working", "review": "working"}
# 任务：编号 → (中文标题, 英文标题, 负责人, 状态)
SHOW_TASKS = {
    "E-1": ("解析 `tl add` 的参数，支持 --due 和 --tag", "Parse the arguments of `tl add`, with --due and --tag", "parser", "accepted"),
    "E-2": ("把待办存成 JSON 文件，原子写入", "Store todos in a JSON file with atomic writes", "store", "accepted"),
    "E-3": ("`tl list` 按标签和截止日期筛选，输出对齐的表格", "`tl list` filters by tag and due date and prints an aligned table", "cli", "accepted"),
    "E-4": ("过期的待办在 `tl list` 里标出来", "Mark overdue todos in `tl list`", "parser", "accepted"),
    "E-5": ("读到坏文件时备份成 `.bak`，给出能看懂的错误", "Back up a corrupt file to `.bak` and report a readable error", "store", "accepted"),
    "E-6": ("README 的「安装」和「第一次使用」", "README: Install and First use", "docs", "accepted"),
    "E-7": ("`tl export` 导出成 Markdown", "`tl export` writes Markdown", "cli", "reported"),
    "E-8": ("`tl export` 导出成 CSV", "`tl export` writes CSV", "store", "returned"),
    "E-9": ("`tl edit` 改标题、截止日期和标签", "`tl edit` changes the title, due date and tags", "parser", "claimed"),
    "E-10": ("`--help` 的文案，附三个常用例子", "`--help` text with three common examples", "docs", "claimed"),
    "E-11": ("给所有命令补测试，覆盖率到 90%", "Tests for every command, reaching 90% coverage", "review", "claimed"),
    "E-12": ("导入 todo.txt 格式", "Import the todo.txt format", None, "open"),
    "E-13": ("发布前检查：版本号、打包、CHANGELOG", "Pre-release checks: version, packaging, CHANGELOG", None, "open"),
    "E-14": ("同步到系统日历", "Sync with the system calendar", None, "dropped"),
}
SHOW_TITLE = ("给 tl 加标签、截止日期和导出", "Add tags, due dates and export to tl")
SHOW_HANDOFF = ("""@conductor [handoff] parser 的交接说明

## 现在做到哪
- E-1 参数解析和 E-4 过期标记都已验收，手上没有做到一半的事。

## 我负责的文件
- `src/tl/parse.py`：`tl add` 的参数和日期解析。
- `src/tl/color.py`：判断用不用颜色。

## 定下的事和原因
- `due` 统一是 `YYYY-MM-DD`，没有截止日期是 null：store 按这个形状存（#{store_note}）。
- 过期用 `!` 标记，不用固定的红色：浅色底的终端看不清。

## 踩过的坑
- `NO_COLOR` 设成空字符串也算设了。

## 还没做完
- 没有。下一件 E-9 `tl edit` 可以直接用 `parse_due()`。""", """@conductor [handoff] Handoff note from parser

## Where things stand
- E-1 (argument parsing) and E-4 (overdue marking) are both accepted. Nothing is half done.

## Files I own
- `src/tl/parse.py`: arguments and dates of `tl add`.
- `src/tl/color.py`: decides whether to use color.

## Decisions and why
- `due` is always `YYYY-MM-DD`, and null when there is none: store saves that shape (#{store_note}).
- Overdue rows get a `!`, not a fixed red: red is unreadable on a light terminal.

## Pitfalls hit
- `NO_COLOR` set to an empty string still counts as set.

## Still to do
- Nothing. The next task, E-9 `tl edit`, can reuse `parse_due()`.""")
SHOW_EXPORT = ("""@conductor [done] E-7：`tl export --format md` 做完了。

```sh
tl export --format md --tag 工作
# | 标题      | 标签 | 截止       |
# |-----------|------|------------|
# | 写周报    | 工作 | 2026-12-19 |
```

标题里的 `|` 会转义，空表格只输出表头。检查：`uv run pytest tests/test_export.py -q` 12 项通过。""", """@conductor [done] E-7: `tl export --format md` is finished.

```sh
tl export --format md --tag work
# | Title             | Tag  | Due        |
# |-------------------|------|------------|
# | Write weekly note | work | 2026-12-19 |
```

A `|` in a title is escaped, and an empty list prints only the header. Checks: `uv run pytest tests/test_export.py -q` 12 passed.""")


def build_showcase(lang: str) -> dict:
    """showcase 档位的帖子，直接按 lang 写出（不经过 tr_text）。"""
    en = lang == "en"
    L = lambda zh, e: e if en else zh  # noqa: E731
    scribe = "Scribe" if en else "场记"
    title = {k: (v[1] if en else v[0]) for k, v in SHOW_TASKS.items()}
    posts: list[Post] = []
    add = posts.append

    def brief(who, tid, extra_zh="", extra_en="", gap=1):
        add(P("conductor", f"@{who} {tid}：{title[tid]}。{extra_zh}" if not en else f"@{who} {tid}: {title[tid]}. {extra_en}".rstrip(),
              gap, f"brief_{tid}", kind="brief", task=tid))

    def done(who, tid, zh, e, gap):
        add(P(who, f"@conductor [done] {tid}：{zh}" if not en else f"@conductor [done] {tid}: {e}", gap, f"done_{tid}", task=tid))

    def accept(tid, gap=2):
        add(P("conductor", f"[accepted] {tid}", gap, kind="accept", task=tid))

    brief("parser", "E-1", "`--due` 接受 `2026-12-20`、`friday`、`+3d`，先写测试。", "`--due` takes `2026-12-20`, `friday` and `+3d`. Tests first.", 0)
    brief("store", "E-2", "先写临时文件再改名，崩溃不留半个文件。", "Write a temp file, then rename it, so a crash never leaves half a file.")
    brief("cli", "E-3", "等 E-1 和 E-2 的字段定了再动手。", "Start once the fields of E-1 and E-2 are settled.")
    brief("docs", "E-6")
    add(P("store", L("@parser 字段我打算叫 `due`（ISO 日期）和 `tags`（字符串列表），你解析出来就给这个形状，行不行？",
                     "@parser I plan to call the fields `due` (an ISO date) and `tags` (a list of strings). Can you hand me that shape?"), 3, "store_note"))
    add(P("parser", L("@store 行。没写截止日期就是 null，不是空字符串。", "@store Yes. No due date means null, never an empty string."), 2))
    done("parser", "E-1", "参数解析做完了，三种日期写法和重复的 `--tag` 都有测试。\n\n检查：`uv run pytest -q` 31 项通过。",
         "argument parsing is finished; all three date formats and repeated `--tag` have tests.\n\nChecks: `uv run pytest -q` 31 passed.", 9)
    accept("E-1")
    done("store", "E-2", "存储做完了。\n\n检查：`uv run pytest -q` 36 项通过，另外手工在写到一半时杀掉进程，文件完好。",
         "storage is finished.\n\nChecks: `uv run pytest -q` 36 passed. I also killed the process halfway through a write by hand; the file was intact.", 6)
    accept("E-2")
    brief("parser", "E-4")
    brief("store", "E-5")
    done("cli", "E-3", "筛选和表格做完了，按显示宽度对齐，宽字符占两格。\n\n检查：`uv run pytest -q` 38 项通过。",
         "filters and the table are finished, aligned by display width (a wide character takes two cells).\n\nChecks: `uv run pytest -q` 38 passed.", 8)
    accept("E-3")
    done("docs", "E-6", "README 写完了，里面每条命令都在临时目录里跑过。", "the README is written, and every command in it ran in a temp directory.", 5)
    accept("E-6")
    brief("review", "E-11", "先跑 `uv run pytest --cov` 看现在是多少。", "Run `uv run pytest --cov` first to see where it is now.")
    add(P("conductor", L("[dropped] E-14 用户说这一版不做日历同步。", "[dropped] E-14 The user says calendar sync is not in this release."), 2, kind="drop", task="E-14"))
    done("store", "E-5", "坏文件先备份成 `.bak` 再报错，不会覆盖。\n\n检查：`uv run pytest -q` 41 项通过。",
         "a corrupt file is copied to `.bak` before the error, never overwritten.\n\nChecks: `uv run pytest -q` 41 passed.", 7)
    accept("E-5")
    brief("cli", "E-7")
    brief("store", "E-8")
    brief("docs", "E-10")
    done("parser", "E-4", "过期的待办用 `!` 标出来，末尾写过期条数。\n\n检查：`uv run pytest -q` 44 项通过。",
         "overdue todos are marked with `!` and the count is printed at the end.\n\nChecks: `uv run pytest -q` 44 passed.", 9)
    add(P(scribe, (CTX1 if not en else EN_CTX1).replace("E-5", "E-4"), 1, "ctx1"))
    accept("E-4", 2)
    add(P("conductor", HANDOFF_REQUEST.format(name="parser"), 1, "ask1", kind="handoff_request", member="parser", task="E-4"))
    add(P("parser", SHOW_HANDOFF[1 if en else 0], 3, "handoff1", task="E-4"))
    add(P("conductor", (EN_ROTATE_NOTE if en else ROTATE_NOTE), 2, kind="rotate", member="parser", task="E-9"))
    brief("parser", "E-9", "交接说明见上面，`parse_due()` 可以直接用。", "See the handoff note above; `parse_due()` can be reused.")
    add(P("parser", L("@conductor 我是接手的 parser，交接说明 #{handoff1} 读完了，开始做 E-9。",
                      "@conductor I'm the new parser. I've read the handoff note #{handoff1} and I'm starting E-9."), 2))
    done("store", "E-8", "CSV 导出做完了。\n\n检查：`uv run pytest -q` 47 项通过。", "CSV export is finished.\n\nChecks: `uv run pytest -q` 47 passed.", 6)
    add(P("conductor", L("@store [returned] E-8 标题里有逗号时整行错位：要按 RFC 4180 加引号。请补一个带逗号和引号的用例。",
                         "@store [returned] E-8 A comma in a title shifts the whole row: quote fields as RFC 4180 says, and add a case with commas and quotes."),
          4, kind="return", task="E-8"))
    add(P("cli", SHOW_EXPORT[1 if en else 0], 5, "done_E-7", task="E-7"))
    add(P("conductor", L("导出的日期用哪种格式？", "Which date format should export use?"), 2, q="Q-1", kind="question",
          options=([L("ISO（2026-12-20）", "ISO (2026-12-20)"), L("跟随系统的区域设置", "Follow the system locale"), L("两种都给，加一个开关", "Both, with a switch")])))
    add(P("review", L("@conductor [checkpoint] E-11：覆盖率到了 84%，剩下 `export` 的错误路径。",
                      "@conductor [checkpoint] E-11: coverage is at 84%. What's left is the error paths of `export`."), 4))
    return {"posts": posts, "read": {"conductor": 2}, "ended": False}


# 组装并写出 --------------------------------------------------------------------


def assemble(scenario: str, total: int | None, now: datetime, ens_id: str, seed: int = 1, lang: str = "zh", n_tasks: int | None = None,
             n_dropped: int = 0) -> dict:
    show = scenario == "showcase"
    spec = build_showcase(lang) if show else build(scenario)
    for p in spec["posts"]:
        if show:
            continue
        p.text = tr_text(p.text, lang)
        if lang == "en":
            if p.agent == "场记":
                p.agent = "Scribe"
            if "options" in p.extra:
                p.extra["options"] = [EN_OPTIONS[o] for o in p.extra["options"]]
    posts: list[Post] = spec["posts"]
    if total is not None:
        if total < len(posts):
            raise SystemExit(f"档位 {scenario} 自带 {len(posts)} 条帖子，--posts 不能比它少")
        if total > len(posts):
            extra = filler(total - len(posts), random.Random(seed), lang)
            cut = min(3, len(posts))  # 插在开场的几条之后
            posts = posts[:cut] + extra + posts[cut:]
    # 序号和时间：最后一条在 now 前 1 分钟（已结束的是 20 分钟），往前按各条的间隔推
    end_gap = 20 if spec["ended"] else 1
    when = now - timedelta(minutes=end_gap)
    times = []
    for p in reversed(posts):
        times.append(when)
        when -= timedelta(minutes=p.gap)
    times.reverse()
    seq_of = {p.key: i + 1 for i, p in enumerate(posts) if p.key}

    def resolve(s: str) -> str:
        return re.sub(r"#\{(\w+)\}", lambda m: f"#{seq_of[m.group(1)]}", s)

    rows = []
    for i, (p, ts) in enumerate(zip(posts, times), start=1):
        text = resolve(p.text)
        row = {"seq": i, "agent": p.agent, "text": text, "time": ts.strftime("%Y-%m-%d %H:%M:%S"),
               "mentions": list(dict.fromkeys(MENTION.findall(CODE.sub(" ", text))))}
        row.update(p.extra)
        rows.append(row)

    if show:
        task_rows = [(tid, zh if lang != "en" else en, owner, st) for tid, (zh, en, owner, st) in SHOW_TASKS.items()]
    else:
        task_rows = [(tid, EN_TASKS[tid] if lang == "en" else TASKS[tid][0], TASKS[tid][1], st) for tid, st in STATES[scenario].items()]
    tasks = []
    for tid, title, owner, st in task_rows:
        brief = next((r["seq"] for r in rows if r.get("kind") == "brief" and r.get("task") == tid), None)
        done = [r["seq"] for r in rows if r["agent"] == owner and r.get("task") == tid and not r.get("kind")]
        result = done[-1] if st in ("reported", "accepted") and done else None
        if st == "returned":
            result = next((r["seq"] for r in rows if r["agent"] == owner and r.get("task") == tid and not r.get("kind")), None)
        tasks.append({"id": tid, "title": title, "owner": owner if st not in ("open", "dropped") else None, "state": st,
                      "brief_seq": brief, "result_seq": result, "blocked_by": []})
    if n_tasks and n_tasks > len(tasks):
        # 补到 N 个任务：约 85% 已通过，其余按固定的节奏分给其他状态；只用来看谱线放不放得下，不关联帖子
        owners = ["parser", "store", "cli", "docs", "review"]
        cycle = ["reported", "claimed", "claimed", "returned", "open", "open", "open"]
        base = len(tasks)
        for n in range(base + 1, n_tasks + 1):
            k = n - base
            st = "accepted" if k % 7 else cycle[(k // 7) % len(cycle)]
            tasks.append({"id": f"E-{n}", "title": (f"Extra task {n}" if lang == "en" else f"补充任务 {n}"),
                          "owner": owners[n % len(owners)] if st != "open" else None, "state": st,
                          "brief_seq": None, "result_seq": None, "blocked_by": []})
    if n_dropped:
        # 作废 N 个任务（ens drop 写成 state 为 dropped）：从后往前挑还没通过的，负责人留着；另让一个任务等其中一个，看「要等」里会不会去掉它
        live = [t for t in tasks if t["state"] != "accepted"]
        if n_dropped > len(live):
            raise SystemExit(f"--dropped {n_dropped} 太多：只有 {len(live)} 个任务还没通过")
        gone = live[-n_dropped:]
        for t in gone:
            t["state"] = "dropped"
        waiter = next((t for t in tasks if t["state"] in ("claimed", "open")), None)
        if waiter:
            waiter["blocked_by"] = [gone[0]["id"]]
    last = rows[-1]["seq"]
    cast = SHOW_CAST if show else CAST
    in_play = {m for m in cast if m == "conductor" or any(r["agent"] == m for r in rows)}
    members = {}
    for name in cast:
        if name not in in_play:
            continue
        agent, model, effort, terminal = cast[name]
        mine = [r["seq"] for r in rows if name in r["mentions"]]
        k = spec["read"].get(name, 0)
        read = (mine[-k] - 1) if k and len(mine) >= k else last
        owned = [t["id"] for t in tasks if t["owner"] == name and t["state"] in ("claimed", "returned", "reported")]
        members[name] = {
            "role": "conductor" if name == "conductor" else "member", "terminal": terminal, "agent": agent, "model": model,
            "effort": effort, "workspace": CWD, "task": owned[0] if owned else None, "last_read_seq": read,
            "last_nudged_seq": read, "launched": name != "conductor",
            "dismissed": spec["ended"] and name != "conductor",
        }
    created = (times[0] - timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S")
    title = SHOW_TITLE[1 if lang == "en" else 0] if show else (EN_TITLE if lang == "en" else TITLE)
    meta = {"id": ens_id, "title": title, "lang": lang, "created": created, "cwd": CWD, "check": None, "track": "none", "ended": spec["ended"]}
    if spec["ended"]:
        meta["ended_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
    return {"meta": meta, "members": {"members": members}, "tasks": {"next": len(tasks) + 1, "tasks": tasks}, "posts": rows}


# 每位成员的对话长度（mixed 档）：store 越过第二道线，cli 越过第一道线，review 是 gemini 读不到；parser 刚换过人，对话很短
LENGTHS = {"parser": (21500, 6, 0), "store": (345000, 97, 0), "cli": (180000, 41, 0), "docs": (54000, 23, 0), "review": None}
# 每位成员的窗口和两道提醒线，照 src/ensemble/limits.py 的基础值：claude 1M 窗口 400000/800000，小窗口 60%/85%；
# cli 的第一道线是用户在 context-limits.json 里改的（看板上那条 [limits] 记录）；gemini 读不到窗口，没有线
LINES = {
    "parser": (1000000, 400000, 800000, "base", [["abs", 400000], ["abs", 800000]]),
    "store": (400000, 240000, 340000, "base", [["ratio", 0.6], ["ratio", 0.85]]),
    "cli": (272000, 150000, 231200, "file", [["abs", 150000], ["ratio", 0.85]]),
    "docs": (200000, 120000, 170000, "base", [["ratio", 0.6], ["ratio", 0.85]]),
    "review": (None, None, None, "base", [["ratio", 0.5, 500000], ["ratio", 0.85]]),
}


# showcase：parser 刚换过人，对话很短；store（codex）越过了第一道线，成员卡上是黄色的「偏长」；其余在线下
SHOW_LENGTHS = {"parser": (18500, 5, 0), "store": (171000, 63, 0), "cli": (64000, 30, 0), "docs": (88000, 35, 0), "review": (52000, 22, 0)}
# 窗口和两道线照 src/ensemble/limits.py 的基础值：claude 1M 窗口 400000/800000，小窗口 60%/85%；codex 60%/85%；
# agy 120000/250000（窗口 512000）；grok 50%/80%（窗口 256000）
SHOW_LINES = {
    "parser": (1000000, 400000, 800000, "base", [["abs", 400000], ["abs", 800000]]),
    "store": (272000, 163200, 231200, "base", [["ratio", 0.6], ["ratio", 0.85]]),
    "cli": (512000, 120000, 250000, "base", [["abs", 120000], ["abs", 250000]]),
    "docs": (256000, 128000, 204800, "base", [["ratio", 0.5], ["ratio", 0.8]]),
    "review": (200000, 120000, 170000, "base", [["ratio", 0.6], ["ratio", 0.85]]),
}


def context_file(members: dict, mode: str, now: datetime, lengths: dict = LENGTHS, lines: dict = LINES) -> dict | None:
    """context.json 的内容；mode 是 none 时返回 None（不写文件）。指挥和已离场的成员不在里面，和 src/ensemble/context.py 一样。
    顶层的 limit 照 context.py 的写法：各成员第一道线里最小的一个，没有就是 0。"""
    if mode == "none":
        return None
    at = (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    out = {}
    for name, m in members.items():
        if name == "conductor" or m["dismissed"]:
            continue
        window, first, second, source, specs = lines.get(name, (200000, 120000, 170000, "base", [["ratio", 0.6], ["ratio", 0.85]]))
        got = None if mode == "unknown" else lengths.get(name, (30000, 10, 0))
        if got and mode == "over":
            got = (first + 40000, got[1] * 3, got[2] + 1)
        tokens, calls, comps = got if got else (None, None, None)
        # path、terminal、offset、recent、model 是投递进程内部用的，看板 mod 不读；照样写上，确认 mod 不依赖它们
        out[name] = {"tokens": tokens, "calls": calls, "compactions": comps, "measured_at": at,
                     "window": window, "limit": first, "limit2": second, "limit_source": source, "limit_specs": specs,
                     "reminded": bool(tokens and first and tokens > first), "reminded2": bool(tokens and second and tokens > second),
                     "path": None, "terminal": m["terminal"], "offset": 0, "recent": [], "model": None}
    firsts = [x["limit"] for x in out.values() if x["limit"]]
    return {"limit": min(firsts, default=0), "measured_at": at, "members": out}


def write(root: Path, ens_id: str, data: dict) -> Path:
    d = Path(root) / ens_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "ensemble.json").write_text(json.dumps(data["meta"], ensure_ascii=False, indent=1) + "\n")
    (d / "members.json").write_text(json.dumps(data["members"], ensure_ascii=False, indent=1) + "\n")
    (d / "tasks.json").write_text(json.dumps(data["tasks"], ensure_ascii=False, indent=1) + "\n")
    (d / "board.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in data["posts"]))
    ctx = d / "context.json"
    if data.get("context") is None:
        ctx.unlink(missing_ok=True)  # 同一个目录重新生成成 none 时，不留上一次的
    else:
        ctx.write_text(json.dumps(data["context"], ensure_ascii=False, indent=1) + "\n")
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成一场虚构的合奏的状态文件")
    ap.add_argument("root", help="状态根目录（里面会建 <编号>/）")
    ap.add_argument("--scenario", choices=SCENARIOS, default="normal")
    ap.add_argument("--posts", type=int, help="把帖子补到恰好 N 条")
    ap.add_argument("--tasks", type=int, help="把任务补到 N 个（约 85% 已通过），用来看任务谱线放不放得下")
    ap.add_argument("--dropped", type=int, default=0, help="把最后 N 个还没通过的任务记成作废（dropped），用来看看板怎么画")
    ap.add_argument("--context", choices=CONTEXT_MODES, help="写不写 context.json、写成什么样（handoff 档位默认 mixed，其他默认 none）")
    ap.add_argument("--id", dest="ens_id", help="合奏编号（默认 demo-<档位>）")
    ap.add_argument("--lang", choices=("zh", "en"), default="zh", help="内容和 ensemble.json 里 lang 的语言，默认 zh")
    ap.add_argument("--now", help='"YYYY-MM-DD HH:MM:SS"，默认当前时间；固定它可以得到完全相同的文件')
    ap.add_argument("--stand-ins", action="store_true", help="给每位在场的成员起一个报状态的替身终端（hc run --bg），截图用")
    a = ap.parse_args(argv)
    now = datetime.strptime(a.now, "%Y-%m-%d %H:%M:%S") if a.now else datetime.fromtimestamp(time.time()).replace(microsecond=0)
    ens_id = a.ens_id or f"demo-{a.scenario}"
    data = assemble(a.scenario, a.posts, now, ens_id, lang=a.lang, n_tasks=a.tasks, n_dropped=a.dropped)
    mode = a.context or ("mixed" if a.scenario in ("handoff", "showcase") else "none")
    tables = (SHOW_LENGTHS, SHOW_LINES) if a.scenario == "showcase" else (LENGTHS, LINES)
    data["context"] = context_file(data["members"]["members"], mode, now, *tables)
    d = write(Path(a.root), ens_id, data)
    if a.stand_ins:
        started = stand_ins(d, data)
        write(Path(a.root), ens_id, data)
        print("替身终端（看完收掉）：")
        for name, addr in started.items():
            print(f"  {name}: {addr}")
        print("  for t in " + " ".join(started.values()) + "; do hc kill $t; hc rm $t; done")
    print(d)
    return 0


def _hc(argv: list[str]) -> str:
    """运行一条 hc 命令，返回标准输出；测试里换掉它。"""
    import subprocess
    r = subprocess.run(["hc", *argv], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise SystemExit(f"hc {' '.join(argv)} 失败：{(r.stderr or r.stdout).strip()}")
    return r.stdout


def stand_ins(d: Path, data: dict) -> dict[str, str]:
    """给每位在场的成员起一个替身终端：只报一次状态（OSC 7501），然后 sleep。改 data 里成员的终端地址，返回 名字 → 地址。"""
    started = {}
    for name, m in data["members"]["members"].items():
        if m["dismissed"]:
            continue
        program = m["agent"] or "claude"  # 指挥没有记程序，按 claude 起
        state = STAND_IN_STATE.get(name, "idle")
        folder = d / "stand-ins" / name
        folder.mkdir(parents=True, exist_ok=True)
        script = folder / program  # 文件名就是 Herdr 显示的程序名
        script.write_text("#!/bin/sh\n"
                          f"printf '\\033]7501;state={state}\\007'\n"
                          f"echo 'Stand-in for {name} in an Ensemble demo. It does nothing.'\n"
                          "exec sleep 86400\n")
        script.chmod(0o755)
        out = _hc(["run", "--bg", "--no-notify", "--no-parent", "--name", f"{d.name}-{name}", str(script)])
        addr = json.loads(out.splitlines()[0])["address"]
        m["terminal"] = addr
        started[name] = addr
    return started


if __name__ == "__main__":
    sys.exit(main())
