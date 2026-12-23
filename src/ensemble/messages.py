"""一场合奏共用一种语言。命令入口选定语言，退出时恢复调用方的设置。"""
from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar

language = ContextVar("language", default=None)


def environment_language() -> str:
    choice = os.environ.get("ENSEMBLE_LANG", "").lower()
    if choice in ("zh", "en"):
        return choice
    locale = os.environ.get("LC_ALL") or os.environ.get("LANG", "")
    return "zh" if locale.lower().startswith("zh") else "en"


@contextmanager
def using_language(lang: str):
    token = language.set(lang)
    try:
        yield
    finally:
        language.reset(token)


class LocalizedMessage(str):
    key: str
    lang: str


def msg(key: str, *args) -> LocalizedMessage:
    lang = language.get() or environment_language()
    template = MESSAGES[key][lang]
    message = LocalizedMessage(template.format(*args) if args else template)
    message.key = key
    message.lang = lang
    return message


def agent_msg(key: str, *args) -> str:
    """只给 agent 看的文字（成员规矩、首条消息、点名通知）：只有英文一份。

    人会看到的文字（命令行输出、帮助、看板上 ens 自己发的帖子）才中英两份，放在 MESSAGES 里。
    """
    template = AGENT_MESSAGES[key]
    return template.format(*args) if args else template


def language_rule() -> str:
    """成员规矩里那一行：发看板帖子和对用户说话用哪种语言。"""
    return AGENT_MESSAGES["language_zh" if (language.get() or environment_language()) == "zh" else "language_en"]


MESSAGES = {
    "survey_help": {"zh": "查看合奏中反复失败、积压和启动受阻的迹象", "en": "Find repeated failures, backlogs and startup dialogs across ensembles"},
    "status_read_only": {"zh": "查看状态，不写入命令日志或指挥活动记录",
                         "en": "Show status without writing command or conductor activity logs"},
    "watch_help": {"zh": "管理场记巡查和定期审阅（仅指挥）",
                   "en": "Manage the Scribe's watch and periodic reviews (conductor only)"},
    "watch_status": {"zh": "场记巡查 {}，上次运行 {}", "en": "Scribe watch {} (last run {})"},
    "watch_on": {"zh": "已开启", "en": "on"},
    "watch_off": {"zh": "已关闭", "en": "off"},
    "watch_never": {"zh": "尚未运行", "en": "never"},
    "watch_note_help": {"zh": "随 reviewed 记录一条审阅备注", "en": "Record a review note with reviewed"},
    "watch_note_only": {"zh": "--note 只能与 watch reviewed 同用。", "en": "Use --note with watch reviewed."},
    "watch_last_review": {"zh": "上次审阅 {}", "en": "Last review {}"},
    "watch_not_reviewed": {"zh": "尚未审阅", "en": "none recorded"},
    "watch_review_note": {"zh": "审阅备注 {}", "en": "Review note {}"},
    "watch_review_since": {"zh": "从 {} 开始统计待审阅活动。", "en": "Counting unreviewed activity since {}."},
    "watch_review_total": {"zh": "待审阅活动共 {} 条新帖，{} 场在统计期间开场并结束。",
                           "en": "Unreviewed activity includes {} new posts and {} ensembles started and ended in the window."},
    "watch_review_count": {"zh": "- {} 有 {} 条新帖", "en": "- {} has {} new posts"},
    "watch_reviewed_on_accept": {"zh": "巡查：这是 ens watch brief 给的审阅任务，已记为审阅过（同 ens watch reviewed），待审阅的活动从 {} 起重新统计。",
                                 "en": "Watch: this review task came from ens watch brief and is recorded as reviewed (as ens watch reviewed does); unreviewed activity is counted again from {}."},
    "watch_review_due": {"zh": "到了安排审阅的时候。请安排一位成员只读审阅以下合奏。",
                         "en": "Review due. Ask a member to review these ensembles read-only."},
    "watch_review_row": {"zh": "- {} | 目录 {} | 指挥程序 {} | {} 条新帖",
                         "en": "- {} | directory {} | conductor program {} | {} new posts"},
    "watch_program_unknown": {"zh": "未知", "en": "unknown"},
    "survey_duration": {"zh": "请输入带单位的时长，例如 30m 或 2h。单位可用 s、m、h、d。", "en": "Enter a positive duration such as 30m or 2h. Units are s, m, h and d."},
    "survey_duration_arg": {"zh": "时长", "en": "DURATION"},
    "survey_since_help": {"zh": "只统计这段时间内发生的事件", "en": "Only include events from this period"},
    "survey_pending_help": {"zh": "以 JSON 列出本机全部开放合奏的待处理项，不可与 -e 或 --since 同用",
                            "en": "List pending items across open local ensembles as JSON. Omit -e and --since."},
    "survey_json_help": {"zh": "输出 JSON", "en": "Output JSON"},
    "survey_failures": {"zh": "失败的命令", "en": "Failed commands"},
    "survey_repeated_failures": {"zh": "同一人反复遇到的命令错误", "en": "Repeated failures by caller"},
    "survey_without_conductor": {"zh": "仍在进行但没有指挥的合奏", "en": "Open ensembles without a conductor"},
    "survey_conductor_loss": {"zh": "{0} | {1} 位成员仍在场 | 指挥离场时间：{2}",
                              "en": "{0} | Members still present: {1} | Conductor left: {2}"},
    "survey_conductor_loss_ago": {"zh": "{0}前", "en": "{0} ago"},
    "survey_conductor_loss_unknown": {"zh": "未知", "en": "unknown"},
    "survey_startup_dialogs": {"zh": "仍在等待处理的启动对话框", "en": "Startup dialogs still waiting"},
    "survey_fast_accepts": {"zh": "完成帖发出后不满两分钟就验收，且其间没有审阅成员或只读成员看过的任务：{0} 个，其中写了 --opened 的 {1} 个，没写的 {2} 个",
                            "en": "Tasks accepted under two minutes after the done post with no reviewer or look member in between: {0}, {1} with --opened and {2} without"},
    "survey_returned_tasks": {"zh": "退回至少两次的任务", "en": "Tasks returned at least twice"},
    "survey_unread_mentions": {"zh": "至少 30 分钟未读的点名", "en": "Mentions unread for at least 30 minutes"},
    "survey_unacted_done": {"zh": "指挥至少 30 分钟未处理的交付", "en": "Deliveries awaiting conductor action for at least 30 minutes"},
    "survey_nearby_openings": {"zh": "一小时内在同一目录开的合奏", "en": "Ensembles opened in the same directory within an hour"},
    "survey_missing_scope": {"zh": "仍在进行且没有范围记录的合奏", "en": "Open ensembles with no scope record"},
    "survey_conductor_hands_on": {"zh": "场记提醒过指挥把调查交给成员的合奏（读了很多项目文件、或很久没跑 ens）",
                                  "en": "Ensembles whose conductor was reminded to hand research to a member (many project file reads, or long work without ens)"},
    "survey_unknown_age": {"zh": "等待时长未知", "en": "wait duration unknown"},
    "survey_secs": {"zh": "{0} 秒", "en": "{0}s"},
    "survey_mins": {"zh": "{0} 分钟", "en": "{0}m"},
    "survey_hours": {"zh": "{0} 小时 {1} 分钟", "en": "{0}h {1}m"},
    "survey_empty": {"zh": "没有发现卡点。", "en": "No friction signals found."},
    "survey_no_hc": {"zh": "hc 不可用，已跳过启动对话框检查。", "en": "hc unavailable. Startup dialog checks skipped."},
    "survey_conductor": {"zh": "指挥", "en": "conductor"},
    "survey_outside": {"zh": "外部调用者", "en": "outside caller"},
    "usage_argument_error": {"zh": "命令行参数有误", "en": "Invalid command-line arguments"},
    "scope_help": {"zh": "查看范围，指挥可同时提供三项来更新", "en": "Show scope. The conductor can supply all three fields to update it."},
    "scope_action": {"zh": "更新范围", "en": "update the scope"},
    "scope_confirm_help": {"zh": "确认当前范围并刷新更新时间", "en": "Confirm the current scope and refresh its timestamp."},
    "scope_confirm_conflict": {"zh": "请单独使用 --confirm，或同时填写三项范围。",
                               "en": "Use --confirm on its own or supply all three scope fields."},
    "request_help": {"zh": "用户刚说的话，原样记下，写 - 从标准输入读取。目标不会被它替换",
                     "en": "What the user just said, verbatim. Use - to read stdin. It does not replace the goal."},
    "done_when_help": {"zh": "用一两句话说明怎样才算完成", "en": "What counts as done, in one or two sentences."},
    "left_out_help": {"zh": "不做的部分及原因，没有则填「无」。新的或改过的一条要等用户同意才生效",
                      "en": "What is left out and why. Enter “nothing” if all is included. A new or changed line takes effect only after the user agrees."},
    "left_out_user_said_help": {
        "zh": "--left-out 是用户亲口说的：给出说明这一点的 ens said 条目号（多个用逗号隔开，如 3,5），或 request（同一条命令的 --request）。条目要存在、没撤下，内容要对得上；对不上就当提议问用户",
        "en": "The --left-out text is what the user said: give the number(s) of the ens said entries that state it (comma-separated, such as 3,5), or `request` for this command's --request. The entries must exist, not be retired and match the line; otherwise the line is a proposal and the user is asked."},
    "left_out_said_refs": {
        "zh": "--left-out-user-said 要写说明这条排除的 ens said 条目号（多个用逗号隔开，如 3,5），或 request（同一条命令的 --request）；收到的是 {0!r}。先用 ens said 看条目号，没有就先把用户的话记进去，或者不加这个选项让用户在看板上答。",
        "en": "--left-out-user-said takes the number(s) of the ens said entries that state this exclusion (comma-separated, such as 3,5), or `request` for this command's --request; got {0!r}. Run ens said to see the numbers; if the user's words are not there yet, record them first, or leave the option out and let the user answer on the board."},
    "said_user_member": {"zh": "--user 只能在合奏外的终端用：成员记的话署成员自己的名字，不能署成用户。", "en": "--user only works from a terminal outside the ensemble: a member's entry carries the member's own name, not the user's."},
    "left_out_said_missing": {"zh": "ens said 里没有 #{0}", "en": "There is no ens said entry #{0}"},
    "left_out_said_retired": {"zh": "ens said #{0} 已经撤下，不算数", "en": "ens said #{0} is retired and does not count"},
    "left_out_said_kind": {"zh": "ens said #{0} 是 ens scope 自动记下的要求，不是用户说的排除；要引同一条命令的 --request，写 request", "en": "ens said #{0} is a request that ens scope recorded; to cite this command's --request, write `request`"},
    "left_out_said_no_request": {"zh": "这条命令没有 --request，没有可引的原话", "en": "This command has no --request to cite"},
    "left_out_said_mismatch": {
        "zh": "这一行的内容只有 {0}% 出现在所引的原话里（至少要 {1}%）",
        "en": "Only {0}% of this line's content appears in the quoted words (at least {1}% is required)"},
    "left_out_said_refused_note": {
        "zh": "指挥说这是你亲口说的，但 ens 对不上：{0}。所以按提议处理，请你决定。",
        "en": "The conductor said you stated this yourself, but ens could not match it: {0}. It is treated as a proposal; please decide."},
    "left_out_said_refused_out": {
        "zh": "没有记成用户亲口说的：{0}。这一行按提议处理，已经在看板上问用户（{1}）。",
        "en": "Not recorded as the user's words: {0}. The line is a proposal and the user has been asked on the board ({1})."},
    "left_out_said_by_conductor": {"zh": "指挥", "en": "the conductor"},
    "left_out_said_request": {"zh": "本次 --request", "en": "this command's --request"},
    "left_out_said_line": {
        "zh": "依据 {0}：「{1}」（{2} 于 {3} 记下，比这次设置早 {4} 分钟）",
        "en": "Evidence {0}: “{1}” (recorded by {2} at {3}, {4} min before this scope was set)"},
    "left_out_pending_note": {"zh": "（提议，未生效：等用户在 {0} 同意；在此之前成员按用户原话做）",
                              "en": " (proposed, not in force: waiting for the user to agree on {0}; until then members follow the user's request)"},
    "left_out_agreed_note": {"zh": "（用户已在 {0} 同意）", "en": " (the user agreed on {0})"},
    "left_out_user_said_note": {"zh": "（用户亲口说的）", "en": " (stated by the user)"},
    "left_out_question": {
        "zh": "指挥提议这次不做：{1}\n你的原话：{0}\n你同意不做这部分吗？你同意之前它不生效，成员按你的原话做；不同意就从范围里去掉。",
        "en": "The conductor proposes to leave this out: {1}\nYour request: {0}\nDo you agree to leave it out? Until you agree it is not in force and members follow your request as written. If you decline, it is removed from the scope.",
    },
    "left_out_agree": {"zh": "同意", "en": "Agree"},
    "left_out_decline": {"zh": "不同意", "en": "Decline"},
    "left_out_none": {"zh": "无", "en": "nothing"},
    "left_out_withdrawn": {"zh": "{0} 已撤回：不做的部分改了，这个问题不用再回答。",
                           "en": "{0} withdrawn: the Left out line changed, so it needs no answer."},
    "question_withdrawn": {"zh": "{0} 已撤回，不用回答。", "en": "{0} was withdrawn and needs no answer."},
    "left_out_answer_refused": {
        "zh": "{0} 问的是用户同不同意不做某部分，只能由用户回答：在看板上，或在不是成员的终端里运行 ens answer --user。用户已经在对话里说过不做这部分时，用 ens scope 加 --left-out-user-said 照用户的话记下。",
        "en": "{0} asks whether the user agrees to a Left out line. Only the user can answer it: on the board, or with ens answer --user from a terminal that is not a member's. If the user already said in the conversation to leave it out, record their words with ens scope and --left-out-user-said.",
    },
    "left_out_agreed_lead": {"zh": "用户在 {0} 同意了不做的部分，现在生效，请按它办。",
                             "en": "The user agreed on {0}. The Left out line is now in force; follow it."},
    "left_out_declined_lead": {
        "zh": "用户在 {0} 不同意不做「{1}」，这一条已从范围里去掉。请按用户原话做，包括这部分。",
        "en": "The user declined on {0} to leave out “{1}”, so it is removed from the scope. Follow the user's request as written, including this part.",
    },
    "left_out_free_answer": {
        "zh": "用户在 {0} 用自己的话回答，没有选同意或不同意。不做的部分仍是提议、未生效。请指挥按回答用 ens scope 改写这一条。",
        "en": "The user answered {0} in their own words instead of agreeing or declining. The Left out line stays proposed and not in force. The conductor should rewrite it with ens scope to match the answer.",
    },
    "conduct_help": {"zh": "看板开始页用：在这个终端开一场合奏并启动指挥", "en": "Used by the board's start screen: start an ensemble in this terminal and start its conductor"},
    "conduct_goal_help": {"zh": "用户想做成的事，成为目标；写成 - 时从标准输入读", "en": "What the user wants done, which becomes the goal; - reads it from standard input"},
    "conduct_agent_help": {"zh": "指挥用的程序；不给时用上次开场的选择", "en": "The conductor's program; without it, the last start's choice"},
    "conduct_model_help": {"zh": "指挥用的模型", "en": "The conductor's model"},
    "conduct_effort_help": {"zh": "指挥的思考强度", "en": "The conductor's effort"},
    "conduct_team_help": {"zh": "default：按设置里的团队；conductor：所有成员都用指挥的程序", "en": "default: the team in the settings; conductor: every member on the conductor's program"},
    "conduct_cwd_help": {"zh": "合奏的工作目录（看板传 Space 的目录）", "en": "The ensemble's working directory (the board passes the space's folder)"},
    "conduct_title_help": {"zh": "合奏的标题；不给时取目标的第一行", "en": "The ensemble's title; without it, the goal's first line"},
    "conduct_terminal": {"zh": "ens conduct 要在 Herdr 终端里运行（环境里没有 HC_TERMINAL_ID）。", "en": "Run ens conduct in a Herdr terminal (HC_TERMINAL_ID is not set)."},
    "conduct_goal": {"zh": "请写下想做成什么，它会成为这场合奏的目标。", "en": "Write what should get done: it becomes the ensemble's goal."},
    "conduct_pending": {"zh": "待指挥和用户商定", "en": "To be agreed between the conductor and the user"},
    "scope_required": {"zh": "请同时填写 --request、--done-when 和 --left-out，三项都不能为空。",
                       "en": "Provide --request, --done-when and --left-out together. None can be blank."},
    "scope_missing": {"zh": "尚未记录范围。请指挥先运行 ens scope --request … --done-when … --left-out …",
                      "en": "Scope missing. The conductor must run ens scope --request … --done-when … --left-out … first."},
    "scope_text": {"zh": "用户原话：{0}\n完成标准：{1}\n不做的部分：{2}",
                   "en": "User request: {0}\nDone when: {1}\nLeft out: {2}"},
    "scope_text_goal": {"zh": "用户的目标：{0}\n最近的要求：{1}\n完成标准：{2}\n不做的部分：{3}",
                        "en": "User goal: {0}\nLatest request: {1}\nDone when: {2}\nLeft out: {3}"},
    "request_both": {"zh": "{0}（最近的要求：{1}）", "en": "{0} (latest request: {1})"},
    "goal_help": {"zh": "用户要做的整件事。只有用户改了整件事的目标时才用；平时只改 --request",
                  "en": "What the whole piece of work is. Use it only when the user changes the overall aim; otherwise change --request alone."},
    "title_help": {"zh": "给合奏改名（看板标题、ens status）。工作进入另一个阶段时更新",
                   "en": "Rename the ensemble (board title, ens status). Update it when the work moves to a different phase."},
    "title_set": {"zh": "合奏名已改为：{0}", "en": "Ensemble title set to: {0}"},
    "scope_previous": {"zh": "上一次的范围", "en": "Previous scope"},
    "scope_updated": {"zh": "范围更新时间：{0}", "en": "Scope last set: {0}"},
    "role_help": {"zh": '按成员的工作选模型和思考强度', "en": 'Select model and reasoning effort for the member’s role.'},
    "roles_help": {"zh": '显示按角色选模型和思考强度的设置', "en": 'Show model and reasoning effort settings by role.'},
    "role_column": {"zh": '角色', "en": 'Role'},
    "role_model_column": {"zh": '模型', "en": 'Model'},
    "role_effort_column": {"zh": '思考强度', "en": 'Reasoning effort'},
    "role_builtin": {"zh": '内置', "en": 'built-in'},
    "role_custom": {"zh": 'roles.json', "en": 'roles.json'},
    "role_program_default": {"zh": '程序默认', "en": 'program default'},
    "status_space": {"zh": 'Herdr Space：{0}（看板 tab 按它找）', "en": 'Herdr space: {0} (the board tab is found by it)'},
    "status_space_unknown": {
        "zh": 'Herdr Space：没有记录（开场时指挥终端不在任何 tab 里）。看板按工作目录找',
        "en": 'Herdr space: not recorded (the conductor terminal was in no tab when the ensemble started). The board finds it by folder.',
    },
    "settings_help": {"zh": '查看或修改团队设置：每个角色默认用哪个程序、模型和思考强度',
                      "en": 'Show or change the team settings: which program, model and effort each role uses.'},
    "settings_action_help": {"zh": 'show（默认）、set、reset 或 save-default',
                             "en": 'show (default), set, reset or save-default.'},
    "settings_key_help": {"zh": 'team.<角色>.<agent|model|effort>（reset 也可以写 team.<角色>），或 option.<名字>（见 ens settings）',
                          "en": 'team.<role>.<agent|model|effort> (reset also takes team.<role>), or option.<name> (see ens settings).'},
    "settings_value_help": {"zh": '新值（只用于 set）', "en": 'The new value (set only).'},
    "settings_default_help": {"zh": '改「新合奏的默认」，而不是这一场', "en": 'Change the defaults for new ensembles, not this ensemble.'},
    "settings_user_help": {"zh": '由人（看板或用户自己）来改；不是指挥时必须加',
                           "en": 'A person makes the change (the board or the user). Required unless you are the conductor.'},
    "settings_usage": {
        "zh": '用法：ens settings [show]；ens settings set team.<角色>.<agent|model|effort> <值>；'
              'ens settings reset team.<角色>[.<字段>]；ens settings save-default。加 --default 改新合奏的默认',
        "en": 'Usage: ens settings [show]; ens settings set team.<role>.<agent|model|effort> <value>; '
              'ens settings reset team.<role>[.<field>]; ens settings save-default. Add --default for the defaults for new ensembles.',
    },
    "settings_who": {
        "zh": '不在合奏里时只有人能改默认：加 --user',
        "en": 'Outside an ensemble only a person can change the defaults: add --user.',
    },
    "settings_action": {"zh": '修改设置', "en": 'change settings'},
    "settings_key": {
        "zh": '不认识的设置项 {0}。写成 team.<角色>.<字段>，角色是 {1}，字段是 {2}',
        "en": 'Unknown setting {0}. Write team.<role>.<field>; roles: {1}; fields: {2}.',
    },
    "settings_model_effort": {
        "zh": '{0} 的模型名 {1} 已经带了思考强度，不能再同时设思考强度 {2}（ens add 会拒绝这样的组合）。先 ens settings reset team.{3}.effort，或换一个不带强度后缀的模型',
        "en": '{0} model name {1} already includes a thinking level, so it cannot be combined with effort {2} (ens add refuses that). Run ens settings reset team.{3}.effort first, or pick a model name without the level suffix.',
    },
    "model_list_help": {"zh": '列出 agy、grok、pi 自己报的可用模型（读缓存，--refresh 重读）',
                        "en": 'List the models agy, grok and pi report themselves (from a cache; --refresh reads them again).'},
    "model_list_agent_help": {"zh": '只看这个程序（agy、grok、pi）', "en": 'Only this program (agy, grok, pi).'},
    "model_list_refresh_help": {"zh": '现在运行程序的列表命令重读，写进缓存', "en": 'Run the program\'s list command now and update the cache.'},
    "model_list_json_help": {"zh": '输出 JSON', "en": 'Print JSON.'},
    "model_list_none": {"zh": '{0}：没有缓存，也没有读到（{1}）', "en": '{0}: no cache and nothing read ({1}).'},
    "model_list_head": {"zh": '{0}：{1} 个模型，读于 {2}', "en": '{0}: {1} models, read {2}'},
    "model_list_failed": {"zh": '{0}：这次没读到（{1}），显示的是旧缓存', "en": '{0}: could not read this time ({1}); showing the old cache.'},
    "model_list_default": {"zh": '（程序默认）', "en": ' (program default)'},
    "model_list_no_command": {"zh": '{0} 没有列表命令；claude 和 codex 的模型来自 ens roles',
                              "en": '{0} has no list command; claude and codex models come from ens roles.'},
    "settings_empty_value": {"zh": '{0} 的值不能为空；要恢复默认用 ens settings reset {0}',
                             "en": '{0} cannot be empty. To go back to the default, run ens settings reset {0}.'},
    "settings_shape": {
        "zh": '{0} 的格式不对：应为 {{"version": 1, "team": {{角色: {{agent, model, effort}}}}}}',
        "en": '{0} has the wrong shape. Expected {{"version": 1, "team": {{role: {{agent, model, effort}}}}}}.',
    },
    "settings_entry": {"zh": '{0} 里 {1} 这一行不对：角色要是已知角色，字段只能是 agent、model、effort，值是非空文字',
                       "en": 'The {1} row in {0} is wrong: use a known role, only agent, model and effort, and non-empty text.'},
    "settings_read": {"zh": '无法读取设置 {0}：{1}', "en": 'Cannot read the settings {0} ({1}).'},
    "settings_no_ensemble": {"zh": '不知道是哪一场合奏的设置：用 -e <编号>，或加 --default 改新合奏的默认',
                             "en": 'No ensemble given for this setting. Use -e <ID>, or --default for the defaults for new ensembles.'},
    "settings_nothing_to_save": {"zh": '这一场没有自己的设置可存（它开场早于设置功能）。先用 ens settings set 改一项',
                                 "en": 'This ensemble has no settings of its own to save (it started before settings existed). Change one with ens settings set first.'},
    "settings_no_agent": {
        "zh": '{0} 这个角色没有设置程序，也不知道指挥用的是什么程序。加 --agent，或运行 ens settings set team.{0}.agent <程序>',
        "en": 'No program is set for the {0} role and the conductor\'s program is unknown. Pass --agent, or run ens settings set team.{0}.agent <program>.',
    },
    "settings_no_role": {
        "zh": '要指定 --agent，或用 --role 让设置来选程序',
        "en": 'Pass --agent, or pass --role so the settings choose the program.',
    },
    "settings_bad_value": {"zh": '{0} 的值 {1} 不对：要{2}', "en": 'The value {1} for {0} is wrong: it must be {2}.'},
    "settings_kind_seconds": {"zh": '不小于 0 的秒数', "en": 'a number of seconds, 0 or more'},
    "settings_kind_count": {"zh": '大于 0 的整数', "en": 'a whole number above 0'},
    "settings_kind_percent": {"zh": '1 到 99 之间的百分数', "en": 'a percentage between 1 and 99'},
    "settings_kind_bool": {"zh": ' true 或 false', "en": 'true or false'},
    "settings_kind_lang": {"zh": ' zh 或 en', "en": 'zh or en'},
    "settings_kind_text": {"zh": '一段文字', "en": 'text'},
    "settings_option_column": {"zh": '选项', "en": 'Option'},
    "settings_value_column": {"zh": '值', "en": 'Value'},
    "settings_source_builtin": {"zh": '内置', "en": 'built-in'},
    "settings_source_env": {"zh": '环境变量 {0}', "en": 'environment variable {0}'},
    "settings_env_wins": {"zh": '注意：环境变量 {0} 设了值，它优先，改的这一项暂时不起作用', "en": 'Note: the environment variable {0} is set and wins; this change has no effect while it is set.'},
    "settings_json_help": {"zh": '用 JSON 输出（看板的设置面板用）', "en": 'Print JSON (used by the board\'s settings panel).'},
    "settings_layer_ensemble": {"zh": '这一场（{0}）的团队设置，文件 {1}：', "en": 'Team settings of this ensemble ({0}), file {1}:'},
    "settings_layer_default": {"zh": '新合奏的默认团队设置，文件 {1}：', "en": 'Default team settings for new ensembles, file {1}:'},
    "settings_source_column": {"zh": '来自', "en": 'From'},
    "settings_source_ensemble": {"zh": '这一场', "en": 'this ensemble'},
    "settings_source_default": {"zh": '默认', "en": 'defaults'},
    "settings_unset": {"zh": '未设置', "en": 'not set'},
    "settings_rule": {
        "zh": '没有设置程序的角色用指挥自己的程序；没有设置模型时按 ens roles 的表选。指挥可以用 --agent、--model 为一位成员另选，看板会标出。改设置只影响之后加入的成员。',
        "en": 'A role without a program uses the conductor\'s own program; without a model, the table in ens roles applies. The conductor can choose differently for one member with --agent or --model; the board marks it. A change affects members added later.',
    },
    "settings_changed": {"zh": '{0}：{1} → {2}（{3}）。之后加入的成员照新设置', "en": '{0}: {1} -> {2} ({3}). Members added from now on use it.'},
    "settings_reset_done": {"zh": '{0} 已恢复默认（{1}）', "en": '{0} is back to the default ({1}).'},
    "settings_reset_same": {"zh": '{0} 本来就是默认，没有改动（{1}）', "en": '{0} was already the default; nothing changed ({1}).'},
    "settings_reset_note": {"zh": '{0} 恢复默认', "en": '{0} back to the default'},
    "settings_saved": {"zh": '已把 {0} 的团队设置存为新合奏的默认（{1}）', "en": 'Saved the team settings of {0} as the defaults for new ensembles ({1}).'},
    "settings_scribe_note": {
        "zh": '@conductor 用户改了团队设置：{0}。之后加成员时照这个来，不用再写 --agent。',
        "en": '@conductor The user changed the team settings: {0}. Members you add from now on follow it; no need to pass --agent.',
    },
    "role_missing": {
        "zh": '{0} 的 {1} 角色还没有默认设置。未指定的选项使用程序默认值，可以在 roles.json 里加。',
        "en": '{0} has no defaults for the {1} role. Omitted options use the program defaults. You can add them in roles.json.',
    },
    "role_file_error": {"zh": '无法读取 {0}：{1}', "en": 'Cannot read {0} ({1}).'},
    "role_file_shape": {
        "zh": '{0} 应为按程序和角色分组的 JSON 对象。',
        "en": '{0} must be a JSON object organized by program and role.',
    },
    "role_file_entry": {
        "zh": '{0} 里的 {1}/{2} 设置无效。请使用已知角色，model 和 effort 必须是非空字符串。',
        "en": 'Invalid settings for {1}/{2} in {0}. Use a known role and non-empty strings for model and effort.',
    },
    "role_model_unavailable": {
        "zh": '成员 {0} 启动失败。Codex 拒绝了 {1} 角色查到的模型 {2}。请修改 roles.json 或加 --model。',
        "en": 'Member {0} failed to start. Codex rejected model {2}, selected for the {1} role. Edit roles.json or pass --model.',
    },
    "agent_parse": {"zh": '--agent 的命令行解析不了：{0}', "en": 'Cannot parse --agent ({0})'},
    "agent_empty": {"zh": '--agent 是空的', "en": '--agent cannot be empty.'},
    "agent_options": {
        "zh": '--model 和 --effort 只对自带的简写（{0}）有效；用别的程序时把它们直接写进 --agent 的命令行里',
        "en": '--model and --effort require a built-in preset ({0}). For other agents, include these options in the --agent command.',
    },
    "agent_no_model": {
        "zh": '{0} 不支持用 --model 选模型。它的预设里没有这一项；要用的话把它直接写进 --agent 的命令行',
        "en": '{0} does not support --model. Its preset has no such option; write it into the --agent command line instead.',
    },
    "agent_no_effort": {
        "zh": '{0} 不支持用 --effort 选思考强度。它的预设里没有这一项；要用的话把它直接写进 --agent 的命令行',
        "en": '{0} does not support --effort. Its preset has no such option; write it into the --agent command line instead.',
    },
    "agent_model_effort": {
        "zh": 'agy 的模型名 {1} 已经带了思考强度，再加 --effort，agy 会警告冲突并改用默认模型。只写 --model {1}，或者用不带强度后缀的模型名再加 --effort',
        "en": 'The agy model name {1} already includes a thinking level. With --effort agy reports a conflict and falls back to the default model. Use --model {1} alone, or a model name without the level suffix plus --effort.',
    },
    "agent_no_resume": {
        "zh": '{0} 没有实测过接着旧对话的办法，不能用 ens model 换模型',
        "en": '{0} has no verified way to continue a previous conversation, so ens model cannot switch it.',
    },
    "separator": {"zh": '、', "en": ', '},
    "agent_missing": {
        "zh": '找不到程序 {0}。--agent 可以是自带的简写（{1}），或者一条完整的命令行，例如 --agent "agy -i"',
        "en": 'Could not find {0}. Use a preset ({1}) or a full command such as --agent "agy -i".',
    },
    "session_unknown": {
        "zh": '无法唯一确定这位成员的会话编号，未结束原终端。',
        "en": 'Could not identify a unique session. The original terminal is still running.',
    },
    "unread": {"zh": ' 未读', "en": ' unread'},
    "read": {"zh": ' 已读', "en": ' read'},
    "more_lines": {"zh": '…（还有 {0} 行）', "en": '… ({0} more lines)'},
    "board_title": {"zh": '合奏「{0}」{1}', "en": 'Ensemble “{0}” {1}'},
    "ended_suffix": {"zh": '（已结束）', "en": ' (ended)'},
    "delivery_pid": {"zh": '投递进程 {0}', "en": 'Delivery PID {0}'},
    "delivery_off": {"zh": '投递进程没有运行', "en": 'Delivery is off'},
    "board_header": {"zh": '{0}  看板 #{1}  {2}', "en": '{0}  Board #{1}  {2}'},
    "questions_pending": {"zh": '等用户决定：{0} 件', "en": 'Awaiting your decision ({0})'},
    "roster": {"zh": '名册', "en": 'Members'},
    "name": {"zh": '名字', "en": 'Name'},
    "program": {"zh": '程序 模型/强度', "en": 'Agent model/effort'},
    "state": {"zh": '状态', "en": 'Status'},
    "task": {"zh": '任务', "en": 'Task'},
    "read_to": {"zh": '读到', "en": 'Read to'},
    "mentions": {"zh": '未读点名', "en": 'Unread mentions'},
    "approval": {"zh": '!! blocked 等人批准', "en": '!! blocked awaiting approval'},
    "count": {"zh": '{0} 条', "en": '{0}'},
    "empty_roster": {"zh": '  （没有在场的成员）', "en": '  (No members)'},
    "tasks": {"zh": '任务清单', "en": 'Tasks'},
    "id": {"zh": '编号', "en": 'ID'},
    "owner": {"zh": '负责人', "en": 'Owner'},
    "brief": {"zh": '说明', "en": 'Brief'},
    "result": {"zh": '结果', "en": 'Result'},
    "dependencies": {"zh": '依赖', "en": 'Depends on'},
    "title": {"zh": '标题', "en": 'Title'},
    "empty_task_list": {"zh": '  （任务清单是空的）', "en": '  (No tasks)'},
    "recent": {"zh": '最近的帖子', "en": 'Recent posts'},
    "empty_board": {"zh": '  （看板上还没有帖子）', "en": '  (No posts yet)'},
    "unavailable": {"zh": '查不到', "en": 'Unknown'},
    "terminal_gone": {"zh": '终端不在了', "en": 'Terminal gone'},
    "no_status": {"zh": '没有上报', "en": 'No status'},
    "quit": {"zh": '{0}q 退出{1}\x1b[K', "en": '{0}q to quit{1}\x1b[K'},
    "label_missing": {
        "zh": '注意：指挥终端 {0} 已不在，跳过清除标签 {1}。',
        "en": 'Warning: conductor terminal {0} is gone. Skipping removal of label {1}.',
    },
    "label_error": {
        "zh": '注意：指挥终端 {0} 的标签 {1} 未能更新：{2}',
        "en": 'Warning: could not update label {1} on conductor terminal {0} ({2}).',
    },
    "label_conflict": {
        "zh": "终端 {0} 的标签 {1} 指向合奏 {2}，已保留该值（本场合奏为 {3}）。",
        "en": "Terminal {0} label {1} points to ensemble {2}. Keeping that value (this ensemble is {3}).",
    },
    "label_check_error": {
        "zh": "未能检查或恢复终端 {0} 的标签 {1}：{2}",
        "en": "Could not check or restore label {1} on terminal {0}: {2}",
    },
    "status_conductor_label_missing": {
        "zh": "指挥终端 {0} 缺少标签 {1}。",
        "en": "Conductor terminal {0} is missing label {1}.",
    },
    "mod_error": {"zh": '处理合奏看板失败：{0}', "en": 'Could not manage the Ensemble board ({0}).'},
    "new_terminal": {
        "zh": ('ens new 要在 hc 终端里运行：它把当前终端登记为指挥，但环境里没有 HC_TERMINAL_ID。'
               '如果你是 agent 而且开在 Herdr 终端里，说明你的命令不在那个终端里执行：codex 不带 --no-daemon 启动时，'
               '命令由它共用的后台服务执行。请用户退出 codex，在同一终端用 codex resume --no-daemon 接着这段对话（新开对话用 codex --no-daemon），'
               '再运行 ens new。不要用 hc run 另起一个 shell 终端来运行 ens new：那个 shell 会被登记成指挥，场记的通知会打进 shell 而不是你。'),
        "en": ('Run ens new in an hc terminal. It needs HC_TERMINAL_ID to register the conductor. '
               'If you are an agent in a Herdr terminal, your commands do not run in that terminal: codex started without '
               '--no-daemon runs them in its shared background server. Ask the user to quit codex and continue this conversation '
               'in the same terminal with codex resume --no-daemon (codex --no-daemon for a new one), then run ens new. '
               'Do not start a shell terminal with hc run to run ens new there: that shell would be registered as the conductor, '
               'and the scribe would type its notices into the shell instead of into you.'),
    },
    "new_shell_conductor": {
        "zh": ('注意：终端 {0} 运行的是没有 agent 的交互 shell（{1}）。ens new 会把它登记为指挥，场记的通知会打进这个 shell。'
               '应由 agent 在它自己的终端里运行 ens new。'),
        "en": ('Warning: terminal {0} runs an interactive shell with no agent ({1}). ens new registers it as the conductor, '
               'and the scribe will type its notices into this shell. An agent should run ens new from its own terminal.'),
    },
    "new_fresh_help": {
        "zh": "本终端改开一场新合奏：本终端在本目录指挥的未结束合奏先结束并让成员离场（加 --keep-old 则留着、不再有指挥），新合奏接过本终端的看板入口和场记通知",
        "en": "Start a new ensemble from this terminal. Ensembles this terminal conducts in this directory end first, with their members dismissed (with --keep-old they stay open without a conductor); the new one gets this terminal's board icon and scribe notices.",
    },
    "new_keep_old_help": {
        "zh": "和 --fresh 一起用：旧合奏不结束、成员不离场，只是不再有指挥；以后可用 ens new -e <编号> 接任",
        "en": "With --fresh: leave the old ensemble open with its members and no conductor. Take it over later with ens new -e <ID>.",
    },
    "new_fresh_conflict": {
        "zh": "--fresh 不能和 --separate 或 -e 同时使用：--fresh 换成一场新合奏，--separate 另开一场并留着本终端的旧合奏，-e 接着指定的合奏。",
        "en": "Use --fresh without --separate or -e. --fresh switches to a new ensemble, --separate starts another one beside this terminal's ensemble, and -e continues the given one.",
    },
    "new_keep_old_without_fresh": {
        "zh": "--keep-old 只能和 --fresh 一起用。",
        "en": "--keep-old only works together with --fresh.",
    },
    "new_fresh_ended": {
        "zh": "旧合奏 {0} 已结束，离场的成员：{1}。",
        "en": "Ended the old ensemble {0}. Dismissed members: {1}.",
    },
    "new_fresh_kept": {
        "zh": "旧合奏 {0} 留着没有结束，但已没有指挥；在场成员 {1} 收到了先存好进度再等待的通知。以后要接着它，在 agent 的终端里运行 ens new -e {0}。",
        "en": "Left the old ensemble {0} open without a conductor. Members still present: {1}; they were told to save their work and wait. To continue it later, run ens new -e {0} from an agent's terminal.",
    },
    "new_fresh_none": {
        "zh": "本终端在本目录没有未结束的合奏，直接新建。",
        "en": "This terminal conducts no open ensemble in this directory, so a new one was created directly.",
    },
    "new_separate_help": {
        "zh": "在同一目录另开一场独立合奏，只用于必须和其他指挥的合奏分开的另一项工作",
        "en": "Start an independent ensemble in the same directory, only for a different piece of work that must stay apart from another conductor's ensemble.",
    },
    "new_reused": {"zh": "正在复用合奏 {0}。", "en": "Reusing ensemble {0}."},
    "new_takeover": {
        "zh": "终端 {1} 已接任合奏 {0} 的指挥。正在复用这场未结束的合奏。",
        "en": "Terminal {1} took over as conductor of ensemble {0}. Reusing this open ensemble.",
    },
    "new_reopened": {
        "zh": "已重开结束的合奏 {0}，当前指挥终端为 {1}。",
        "en": "Reopened ended ensemble {0} with terminal {1} as conductor.",
    },
    "new_reopen_title_kept": {
        "zh": "沿用原有标题「{0}」。",
        "en": "Kept the original title “{0}”.",
    },
    "new_reopen_tasks": {
        "zh": "之前的任务状态：{0}。详情见 ens tasks -e {1} 和 ens recap -e {1}。",
        "en": "Previous task states: {0}. See ens tasks -e {1} and ens recap -e {1} for details.",
    },
    "new_reopen_window_invalid": {
        "zh": "ENSEMBLE_REOPEN_WINDOW 必须是有限的非负秒数。",
        "en": "ENSEMBLE_REOPEN_WINDOW must be a finite, nonnegative number of seconds.",
    },
    "reopen_note": {"zh": "这场合奏已重开。", "en": "This ensemble has reopened."},
    "new_active_conductor": {
        "zh": "合奏 {0} 仍由终端 {1} 指挥。如果这是另一项必须和它分开的工作，请使用 ens new --separate；之后同一用户在本终端的请求用 ens new 接着这场新合奏。如果你就是 {1} 里的指挥，却看到这条，说明命令没有在你自己的终端里执行，不要另起终端绕开。",
        "en": "Ensemble {0} still has a conductor in terminal {1}. If this is a different piece of work that must stay apart from it, use ens new --separate. Later requests from the same user in this terminal then continue that new ensemble with plain ens new. If you are the conductor in {1} and still see this, your commands are not running in your own terminal; do not work around it with another terminal.",
    },
    "new_separate_with_id": {
        "zh": "--separate 和 -e 不能同时使用：-e 接着指定的合奏，--separate 另开一场。",
        "en": "Use either --separate or -e. -e continues the given ensemble; --separate starts a new one.",
    },
    "new_target_unusable": {
        "zh": "无法接着合奏 {0}：它没有可接任的指挥记录。",
        "en": "Cannot continue ensemble {0}: it has no conductor record to take over.",
    },
    "new_earlier_open": {"zh": "仍未结束", "en": "still open"},
    "new_earlier_ended": {"zh": "最近已结束", "en": "ended recently"},
    "new_separate_earlier": {
        "zh": "注意：终端 {0} 已在本目录指挥合奏 {1}（{2}），--separate 又开了第二场 {3}。如果这次请求是同一用户工作的延续，请改为接着 {1}：先运行 ens end -e {3}，再运行 ens new -e {1} 并带上新的三项范围。如果用户要的是换一场新合奏，应该用 ens new --fresh：它会处理旧的一场，看板入口和通知只跟新的一场。",
        "en": "Note: terminal {0} already conducts ensemble {1} in this directory ({2}), and --separate started a second one, {3}. If this request continues the same user's work, continue {1} instead: run ens end -e {3}, then ens new -e {1} with the new scope fields. If the user asked to switch to a new ensemble, use ens new --fresh: it closes the old one, and the board icon and notices follow only the new one.",
    },
    "new_takeover_member": {
        "zh": "终端 {1} 已是合奏 {0} 的成员。请从新的终端接任指挥，以保留成员的身份和任务。",
        "en": "Terminal {1} already belongs to a member of ensemble {0}. Take over from a new terminal to preserve the member’s identity and tasks.",
    },
    "new_other_ensembles": {
        "zh": "同一目录里其他未结束的合奏：{0}",
        "en": "Other open ensembles in this directory: {0}",
    },
    "new_arguments_ignored": {
        "zh": "本次开场参数未应用，沿用原有标题、范围和设置。后续命令请带 -e {0}。要更新范围，可用 ens scope -e {0}。",
        "en": "The existing title, scope, and settings were kept. The new arguments were not applied. Use -e {0} on follow-up commands. Update the scope with ens scope -e {0}.",
    },
    "guide_own_ensemble": {
        "zh": "终端 {0} 在本目录指挥合奏 {1}。同一用户之后的请求用 ens new 接着这场，不要加 --separate。用户要求换一场新合奏时，用 ens new --fresh。",
        "en": "Terminal {0} conducts ensemble {1} in this directory. ens new continues it for later requests from the same user; do not pass --separate. When the user asks to switch to a new ensemble, use ens new --fresh.",
    },
    "guide_active_ensembles": {
        "zh": "当前目录已有未结束的合奏：{0}。开始计划前先运行 ens status -e {1} 和 ens read -e {1}。",
        "en": "This directory already has open ensembles: {0}. Before planning, run ens status -e {1} and ens read -e {1}.",
    },
    "created": {"zh": '合奏「{0}」已建立，编号 {1}', "en": 'Created ensemble “{0}” with ID {1}.'},
    "conductor_terminal": {
        "zh": '指挥：当前终端 {0}；成员的工作目录：{1}',
        "en": 'Conductor terminal {0}. Members will work in {1}.',
    },
    "state_dir": {"zh": '状态目录：{0}', "en": 'State directory: {0}'},
    "delivery": {"zh": '投递进程：{0}', "en": 'Delivery: {0}'},
    "pid": {"zh": '进程号 ', "en": 'PID '},
    "not_started": {"zh": '没有启动', "en": 'not started'},
    "task_added": {"zh": '{0} 已加入任务清单（open，还没人接）：{1}', "en": 'Added {0} (open, unassigned) — {1}'},
    "joined": {
        "zh": '{0} 已入场：{1}，终端 {2}，任务 {3}，任务说明在看板 #{4}',
        "en": '{0} joined with {1} in terminal {2}. Task {3}, brief in post #{4}.',
    },
    "workspace": {"zh": '工作区：{0}，分支 {1}，基准 {2}', "en": 'Workspace: {0}, branch {1}, base {2}'},
    "task_outside": {
        "zh": '--task 是命令参数，请写在引号外，例如 ens post --task E-2 "@conductor [done] 完成"。',
        "en": 'Put --task outside the quotes, for example ens post --task E-2 "@conductor [done] Finished".',
    },
    "answer_changed": {
        "zh": "{0} 已有新回答，请核对第 {1} 帖后再决定是否修改。",
        "en": "The answer to {0} changed. Review post #{1} before editing.",
    },
    "trust_card": {
        "zh": "信任提示已变化或无法核实，请查看成员终端。",
        "en": "The trust prompt changed or could not be verified. Check the member’s terminal.",
    },
    "trust_pending": {
        "zh": "按键可能已经发出，请运行 hc attach {0} 到终端里核实并完成选择。",
        "en": "Keys may already have been sent. Run hc attach {0} to check and finish in the terminal.",
    },
    "trust_manual_decline": {
        "zh": "请运行 hc attach {0}，到终端里手动拒绝。",
        "en": "Run hc attach {0} and decline in the terminal.",
    },
    "trust_unverified": {
        "zh": "无法核实当前选项，已停止操作。请运行 hc attach {0} 到终端里选择。",
        "en": "Could not verify the selection. Stopped. Run hc attach {0} to choose in the terminal.",
    },
    "trust_workspace_help": {
        "zh": "自动确认本场目录及 ens 创建的独立工作区（默认）",
        "en": "Automatically trust this directory and worktrees created for this ensemble (default).",
    },
    "ask_trust_help": {
        "zh": "本场合奏的所有启动信任提示都由用户确认",
        "en": "Ask the user to confirm all startup trust prompts in this ensemble.",
    },
    "trust_help": {
        "zh": "由用户确认成员启动时的信任目录提示（仅支持自带的简写）",
        "en": "Respond to a member’s startup folder trust prompt (built-in presets only)",
    },
    "trust_user_help": {
        "zh": "仅限用户本人或看板调用，指挥不能代为决定",
        "en": "Required for a direct user decision in the terminal or on the board",
    },
    "trust_name_help": {
        "zh": "成员名字，省略时确认所有正在等待启动信任的成员",
        "en": "Member name. Omit to confirm all pending startup trust prompts.",
    },
    "trust_no_help": {
        "zh": "拒绝一位成员的信任请求并退回任务（仅 Claude、agy、grok）",
        "en": "Decline one member's trust prompt and reopen its task (Claude, agy, and grok only).",
    },
    "trust_no_member": {"zh": "使用 --no 时，请指定一位成员。", "en": "Specify one member when using --no."},
    "trust_none": {"zh": "没有成员在等待启动信任。", "en": "No members are waiting for startup trust."},
    "trust_enabled": {"zh": "信任工作目录：本场目录及本场创建的独立工作区自动确认", "en": "Workspace trust: automatic for the ensemble folder and its worktrees"},
    "trust_disabled": {"zh": "信任工作目录：由用户逐次确认", "en": "Workspace trust: ask the user each time"},
    "trust_user": {
        "zh": "只有用户能决定是否信任目录。请用户在 Herdr 合奏看板上选择，或从另一终端亲自运行 `{0}`",
        "en": "Only the user can decide whether to trust a folder. Ask them to choose on the Herdr Ensemble board or run `{0}` themselves from another terminal.",
    },
    "trust_target": {"zh": "{0} 不是在场的普通成员", "en": "{0} is not an active worker."},
    "trust_custom": {
        "zh": "{0} 用完整命令行入场，请用户运行 hc attach {1} 到终端手动处理。",
        "en": "{0} joined with a custom command. Ask the user to run hc attach {1} and respond in the terminal.",
    },
    "trust_prompt": {
        "zh": "正在等待启动信任（成员和目录）：{0}。请用户在 Herdr 合奏看板上点「信任并继续」，或从另一终端运行 `{1}`",
        "en": "Waiting for startup folder trust (members and folders): {0}. Ask the user to click “Trust and continue” on the Herdr Ensemble board or run `{1}` from another terminal.",
    },
    "status_trust": {
        "zh": "停在「是否信任目录」的对话框上（成员和目录）：{0}。请用户从另一终端运行 `{1}`",
        "en": "Stopped at the “trust this folder?” dialog (members and folders): {0}. Ask the user to run `{1}` from another terminal.",
    },
    "trust_wrong": {
        "zh": "{0} 当前没有可确认的启动信任目录提示。当前状态为 {1}。未发送按键。",
        "en": "{0} has no matching startup folder trust prompt. Current state: {1}. No keys sent.",
    },
    "trust_mismatch": {
        "zh": "无法核实 {0} 的工作目录。预期目录为 {1}，终端目录为 {2}。未发送按键。",
        "en": "Cannot verify the workspace for {0}. Expected folder: {1}. Terminal folder: {2}. No keys sent.",
    },
    "trust_unchanged": {
        "zh": "{0} 的信任目录提示仍未关闭，请用 hc attach {1} 查看。",
        "en": "The folder trust prompt for {0} is still open. Inspect it with hc attach {1}.",
    },
    "trust_exit": {
        "zh": "未确认 {0} 已退出。当前状态为 {1}，任务归属未改。",
        "en": "Could not confirm that {0} exited. Current state: {1}. Task ownership is unchanged.",
    },
    "trust_gone": {
        "zh": "{0} 的终端已经退出，无法确认信任操作成功。",
        "en": "The terminal for {0} exited. Could not confirm that trust was granted.",
    },
    "trust_yes": {
        "zh": "用户已为 {0} 确认信任目录 {1}。",
        "en": "The user confirmed trust in {1} for {0}.",
    },
    "trust_auto": {
        "zh": "ens 已为 {0} 自动确认信任本场工作目录 {1}。",
        "en": "Ensemble automatically trusted the ensemble workspace {1} for {0}.",
    },
    "trust_no": {
        "zh": "用户拒绝信任目录 {1}，{0} 入场失败并已退出。任务 {2} 退回 open。",
        "en": "The user declined trust in {1}. {0} exited without joining. Task {2} is open again.",
    },
    "dialog_trust": {"zh": "确认是否信任目录", "en": "folder trust decision"},
    "dialog_update": {"zh": "选择是否更新程序（startup/update）", "en": "software update decision (startup/update)"},
    "dialog_permission": {"zh": "确认权限", "en": "permission request"},
    "dialog_question": {"zh": "回答问题", "en": "question"},
    "dialog_unknown": {"zh": "需要输入（类型未识别）", "en": "unclassified input"},
    "terminal_dialog": {
        "zh": "{0} 等待处理对话框（{1}，已等 {2}）。运行 hc attach {3} 处理。",
        "en": "{0} is waiting for a response ({1}, waiting {2}). Run hc attach {3} to respond.",
    },
    "mentioned": {"zh": '，点了 {0} 的名', "en": '. Mentioned {0}'},
    "no_mentions": {"zh": '，没有点任何人的名（不会有人因此被通知）', "en": '. No mentions, so nobody will be notified'},
    "posted": {"zh": '已发到看板 #{0}{1}', "en": 'Posted #{0}{1}'},
    "reported": {"zh": '；{0} 已记为 reported', "en": '. Marked {0} as reported'},
    "ask_action": {"zh": '向用户提问', "en": 'ask the user a question'},
    "asked": {"zh": '问题 {0} 已发到看板 #{1}', "en": 'Posted question {0} in #{1}.'},
    "answered": {"zh": '{0} 的回答已发到看板 #{1}', "en": 'Posted the answer to {0} in #{1}.'},
    "no_questions": {"zh": '没有问题。', "en": 'No questions.'},
    "no_pending": {"zh": '没有等用户决定的问题。', "en": 'No questions awaiting your decision.'},
    "days": {"zh": '天', "en": 'd'},
    "hours": {"zh": '小时', "en": 'h'},
    "minutes": {"zh": '分钟', "en": 'min'},
    "seconds": {"zh": '秒', "en": 's'},
    "question_row": {"zh": '{0}  {1}  {2} {3}前  {4}', "en": '{0}  {1}  {2}{3} ago  {4}'},
    "user_answer": {"zh": '  用户回答：{0}', "en": '  User answer: {0}'},
    "no_unread": {"zh": '没有未读的帖子。', "en": 'No unread posts.'},
    "read_more": {
        "zh": '还有 {0} 条没打印，再运行一次 ens read 接着读。',
        "en": 'Remaining posts: {0}. Run ens read again to continue.',
    },
    "status_header": {"zh": '合奏「{0}」{1}{2}，看板最新 #{3}', "en": 'Ensemble “{0}” {1}{2}, latest post #{3}'},
    "running": {"zh": '运行中，进程号 ', "en": 'running with PID '},
    "delivery_missing": {
        "zh": '没有运行（点名通知不会送出；用 ens deliver 重新启动）',
        "en": 'stopped. Mentions will not arrive until you restart ens deliver.',
    },
    "terminal": {"zh": '终端', "en": 'Terminal'},
    "pending_replies": {"zh": '待回', "en": 'Awaiting reply'},
    "wait_count": {"zh": '{0} 条，最早 {1}', "en": '{0}, oldest {1}'},
    "wait_minutes": {"zh": '{0} 分钟前', "en": '{0} min ago'},
    "wait_seconds": {"zh": '{0} 秒前', "en": '{0} sec ago'},
    "wait_one": {
        "zh": '{0} 有 {1} 条点名没回，最早的是 #{2}（来自 {3}，{4}）',
        "en": '{0} has {1} unanswered mention (#{2} from {3}, {4}).',
    },
    "wait_many": {
        "zh": '{0} 有 {1} 条点名没回，最早的是 #{2}（来自 {3}，{4}）',
        "en": '{0} has {1} unanswered mentions. The oldest is #{2} from {3}, {4}.',
    },
    "last_post": {"zh": '最后发帖', "en": 'Last post'},
    "dismissed": {"zh": '已离场', "en": 'Dismissed'},
    "no_tasks": {"zh": '任务清单是空的。', "en": 'No tasks.'},
    "wait_member": {
        "zh": 'ens wait 要在合奏成员的终端里运行；旁观者用 ens wait --done -e <编号>',
        "en": 'Run ens wait in a member terminal. Observers can use ens wait --done -e <ID>.',
    },
    "accept_action": {"zh": '接受任务', "en": 'accept tasks'},
    "accepted": {"zh": '{0} 已接受（accepted）。', "en": 'Accepted {0}.'},
    "return_action": {"zh": '打回任务', "en": 'return tasks'},
    "return_notified": {"zh": '并在看板 #{0} 点了 {1} 的名', "en": 'mentioned {1} in #{0}'},
    "return_absent": {
        "zh": '原因记在看板 #{0}（负责人已不在场，没有通知到谁）',
        "en": 'recorded the reason in #{0}. The owner has left, so nobody was notified',
    },
    "returned": {"zh": '{0} 已打回（returned），{1}。', "en": 'Returned {0} and {1}.'},
    "drop_action": {"zh": '作废任务', "en": 'drop tasks'},
    "drop_help": {"zh": '指挥作废一个任务（状态记为 dropped，不再计入进度）', "en": 'Drop a task as conductor (state dropped, no longer counted in progress)'},
    "drop_reason_help": {"zh": '作废的原因，写在看板上', "en": 'Why it is dropped; written on the board'},
    "drop_accepted": {"zh": '{0} 已经接受（accepted），不能作废', "en": '{0} is already accepted and cannot be dropped.'},
    "drop_again": {"zh": '{0} 已经作废了', "en": '{0} is already dropped.'},
    "drop_notified": {"zh": '并在看板 #{0} 点了 {1} 的名，让它停手', "en": 'mentioned {1} in #{0} so it stops'},
    "drop_recorded": {"zh": '记在看板 #{0}（没有在场的负责人，没有通知到谁）', "en": 'recorded in #{0}. No owner is present, so nobody was notified'},
    "dropped": {"zh": '{0} 已作废（dropped），{1}。', "en": 'Dropped {0} and {1}.'},
    "land_action": {"zh": '合入成员分支', "en": 'merge a member’s branch'},
    "dismiss_action": {"zh": '让成员离场', "en": 'dismiss members'},
    "dismissed_terminal": {"zh": '{0} 已离场，终端 {1} 已结束并删除。', "en": 'Dismissed {0} and removed terminal {1}. '},
    "reopened": {"zh": '它没做完的 {0} 退回 open。', "en": 'Reopened unfinished tasks: {0}.'},
    "end_action": {"zh": '结束合奏', "en": 'end an ensemble'},
    "ended": {
        "zh": '合奏 {0} 已结束，投递进程已停止。看板和任务清单留在 {1}',
        "en": 'Ended ensemble {0} and stopped delivery. The board and task list remain in {1}.',
    },
    "description": {
        "zh": 'Ensemble：一位指挥加若干成员，通过一块共享看板协作。',
        "en": 'Ensemble coordinates a conductor and a team of agents through a shared board.',
    },
    "command": {"zh": '<命令>', "en": '<command>'},
    "ensemble_help": {
        "zh": '针对哪一场合奏（默认：当前终端所在的那一场）',
        "en": 'Ensemble ID (defaults to the current terminal’s ensemble)',
    },
    "guide_help": {
        "zh": '打印指挥提示词，或用 guide member 查看成员规则',
        "en": 'Print conductor instructions or use guide member for member rules',
    },
    "mod_help": {"zh": '安装或检查 Herdr 的合奏看板', "en": 'Install or inspect the Ensemble board for Herdr'},
    "mod_status_help": {"zh": '查看是否安装、文件与包里是否一致', "en": 'Check whether the installed files match this package'},
    "mod_install_help": {"zh": '安装合奏看板并运行 herdr-app check', "en": 'Install the board and run herdr-app check'},
    "mod_force_help": {"zh": '先备份再覆盖内容不同的旧目录', "en": 'Back up the old directory before replacing different files'},
    "new_help": {
        "zh": '在当前目录新建、复用或重开合奏。本终端指挥过的合奏优先接着用；-e 指定要接着的合奏。新建和重开时必须填写 --request、--done-when 和 --left-out。',
        "en": 'Create, reuse, or reopen an ensemble in this directory. An ensemble this terminal conducts comes first; -e names the one to continue. Creating or reopening requires --request, --done-when and --left-out.',
    },
    "check_help": {"zh": '合入前后默认运行的检查命令', "en": 'Default command to run before and after merging'},
    "task_help": {"zh": '往任务清单加一条还没人接的任务', "en": 'Add an unassigned task'},
    "add_help": {
        "zh": '请一位成员入场：任务说明写上看板，并作为它的第一条消息',
        "en": 'Add a member and post its brief on the board and in its first message',
    },
    "agent": {"zh": '程序', "en": 'AGENT'},
    "agent_help": {
        "zh": 'claude、codex、agy、pi、grok，或任何一条命令行，例如 "aider --yes"；首条消息接在最后。'
              '省略时用设置里这个角色的程序（ens settings），没有设置时用指挥自己的程序',
        "en": 'claude, codex, agy, pi, grok, or a full command such as "aider --yes". The first message is appended. '
              'Omitted: the program set for the role (ens settings), else the conductor\'s own program.',
    },
    "model_help": {"zh": '模型（只对自带的简写有效）', "en": 'Model for the built-in presets'},
    "effort_help": {
        "zh": '思考强度，例如 low、medium、high（只对自带的简写有效）',
        "en": 'Reasoning effort such as low, medium, or high (built-in presets only)',
    },
    "workspace_help": {
        "zh": 'inherit 共用指挥目录，worktree 使用独立 Git 工作区（有 Git 提交时 build、hard、chore 默认选用）',
        "en": 'inherit shares the conductor’s directory. worktree creates a separate Git worktree (default for build, hard, and chore when a Git commit is checked out).',
    },
    "workspace_shared_no_commit": {
        "zh": '{0} 与指挥共用目录，因为当前目录没有可用的 Git 提交。',
        "en": '{0} shares the conductor’s directory because there is no Git commit checked out there.',
    },
    "codex_shared_commit": {
        "zh": '提醒：{0} 是 Codex，和指挥共用这个 Git 目录；Codex 的沙箱不让它写这里的 .git（建不了 index.lock），每次提交都要用户批准一次。用 --workspace worktree 就不用批准。',
        "en": 'Warning: {0} is Codex and shares this Git directory; the Codex sandbox does not let it write .git here (it cannot create index.lock), so every commit needs the user’s approval. --workspace worktree avoids it.',
    },
    "workspace_parallel_editors": {
        "zh": "多个会改文件的成员共用指挥目录。构建和测试会读到彼此未完成的改动，提交须由指挥协调，成员的 agent 可能拒绝执行提交。省略 --workspace inherit 可使用独立工作区。",
        "en": "Multiple file-changing members share the conductor’s directory. Builds and tests will see each other’s unfinished edits. The conductor must coordinate commits, and a member’s agent may refuse to commit. Omit --workspace inherit to use separate worktrees.",
    },
    "exact_name_help": {
        "zh": '只用给出的名字；名字在这场合奏里用过时报错，不自动改成 name2',
        "en": 'Use exactly this name. Refuse a name used before in this ensemble instead of switching to name2.',
    },
    "existing_task": {"zh": '交给它的现有任务；不写就新建一条', "en": 'Assign an existing task (defaults to creating one)'},
    "brief_help": {"zh": '任务说明；省略或写 - 时从标准输入读', "en": 'Task brief. Omit or use - to read from stdin.'},
    "switch_help": {
        "zh": '重启成员并恢复对话，切换模型或思考强度（只支持自带的简写）',
        "en": 'Restart a member started with a built-in preset with a new model or effort and resume its conversation',
    },
    "new_model": {"zh": '新模型，省略则不变', "en": 'New model (default: unchanged)'},
    "new_effort": {"zh": '新思考强度，省略则不变', "en": 'New effort (default: unchanged)'},
    "force_switch": {"zh": '允许中断正在工作的成员', "en": 'Interrupt a member that is still working'},
    "post_help": {"zh": '往看板发一条帖子', "en": 'Post a message to the board'},
    "text_help": {"zh": '帖子文字；省略或写 - 时从标准输入读', "en": 'Message. Omit or use - to read from stdin.'},
    "post_force": {"zh": "还有未读点名时也允许发 [done]", "en": "Allow [done] with unread mentions"},
    "post_urgent": {"zh": "仅指挥可用。claude、codex 工作时也送通知", "en": "Conductor only. Notify claude and codex even while working"},
    "urgent_conductor": {"zh": "只有指挥能用 --urgent", "en": "Only the conductor can use --urgent"},
    "urgent_wait": {
        "zh": "{} 使用的程序 {} 不支持紧急点名，等成员空闲后再通知。",
        "en": "{} uses {}, which does not support urgent mentions. Delivery will wait until the member is idle.",
    },
    "done_unread": {
        "zh": "发 [done] 前先读完点名。可用 --force 跳过检查。",
        "en": "Read all mentions before posting [done]. Use --force to skip this check.",
    },
    "done_unread_retry": {
        "zh": "以上是未读点名；如果它们会改变你的结果，请先修正；否则重新发 [done]。",
        "en": "These were unread mentions. If they change your result, fix it first; otherwise post [done] again.",
    },
    "unread_hint": {
        "zh": "你有 {} 条未读点名：{}，运行 ens read",
        "en": "Unread mentions ({}): {}. Run ens read.",
    },
    "post_task": {"zh": '这条帖子属于哪个任务', "en": 'Task this post belongs to'},
    "ask_help": {"zh": '指挥把需要用户决定的问题写到看板上', "en": 'Ask the user to make a decision on the board'},
    "question": {"zh": '问题', "en": 'QUESTION'},
    "option": {"zh": '选项', "en": 'OPTION'},
    "answer_help": {
        "zh": '记录用户的回答，重复回答以最后一次为准',
        "en": 'Record the user’s answer. The latest answer takes precedence.',
    },
    "answer": {"zh": '回答', "en": 'ANSWER'},
    "user_help": {"zh": '用户从看板直接回答，无需成员身份', "en": 'Answer directly from the board without a member identity'},
    "questions_help": {"zh": '列出等用户决定的问题', "en": 'List questions awaiting the user’s decision'},
    "all_questions": {"zh": '同时列出已回答的问题和最新答案', "en": 'Include answered questions and their latest answers'},
    "read_help": {"zh": '打印自己未读的帖子，并记下读到了第几条', "en": 'Print unread posts and remember where you stopped'},
    "since_help": {"zh": '从 #N 之后读起', "en": 'Read posts after #N'},
    "status_help": {
        "zh": '每位成员的状态、读到第几条、最后发帖是第几条和待回点名',
        "en": 'Show each member’s status, reading progress, latest post, and unanswered mentions',
    },
    "all_members": {"zh": '也列出已离场的成员', "en": 'Include dismissed members'},
    "wait_help": {
        "zh": '等到看板上有人点了自己的名，打印通知后退出（不花 token，不调 hc）',
        "en": 'Wait for a mention, print a notice, and exit without using tokens or calling hc',
    },
    "timeout_help": {
        "zh": '到时间还没有就打印「没有新的点名」，退出码 2；默认一直等',
        "en": 'Stop after this many seconds and exit with code 2 if no mention arrives (default: wait indefinitely)',
    },
    "follow_help": {"zh": '不退出，每来一批点名打印一行，直到合奏结束', "en": 'Print each batch of mentions until the ensemble ends'},
    "done_help": {
        "zh": '给旁观者（配合 -e）：等到指挥发收尾帖或合奏结束，打印它的开头后退出',
        "en": 'For observers using -e. Wait for a closing post or the end of the ensemble and show the opening line.',
    },
    "board_help": {
        "zh": '合奏看板的终端备用入口。显示实时看板、名册和任务清单（只读，按 q 或 Ctrl-C 退出）。',
        "en": 'Terminal fallback for the Ensemble board. Shows the live board, members, and tasks (read-only, q or Ctrl-C to quit).',
    },
    "once_help": {
        "zh": '只打印一帧就退出；输出不是终端时自动如此',
        "en": 'Print one frame and exit (automatic when output is redirected)',
    },
    "opened_help": {"zh": '写明你打开了什么、看到了什么；完成帖发出不满 120 秒且没有审阅成员看过时必须写，其余时候写了也会记进验收帖',
                    "en": 'What you opened and saw. Required when the done post is under 120 seconds old and no reviewer has looked; otherwise recorded in the acceptance post if given.'},
    "opened_too_short": {"zh": '--opened 的说明至少 {0} 个字符，且不能只是任务编号或 done；写明你打开了什么、看到了什么',
                         "en": '--opened needs at least {0} characters and cannot just repeat the task id or "done"; say what you opened and saw'},
    "accept_help": {"zh": '指挥接受一个已报告完成的任务', "en": 'Accept a reported task as conductor'},
    "return_help": {"zh": '指挥打回一个已报告完成的任务，并告诉负责人原因', "en": 'Return a reported task and tell its owner why'},
    "reason_help": {"zh": '原因；省略或写 - 时从标准输入读', "en": 'Reason. Omit or use - to read from stdin.'},
    "land_help": {
        "zh": '必要时变基，检查后快进合入成员分支；基准分支在检查期间前进过时再检查一次。写几个名字时按顺序合入，每位都在前一位之上',
        "en": 'Rebase if needed, check, fast-forward the member’s branch into the base, and check again when the base moved. Several names land in order, each on top of the previous one',
    },
    "land_check_help": {
        "zh": '合入前后运行的检查命令，覆盖 ens new 的默认值',
        "en": 'Override the default check from ens new before and after merging',
    },
    "dismiss_help": {"zh": '让一位成员离场：结束并删除它的终端', "en": 'End and remove a member’s terminal'},
    "dismiss_force_help": {
        "zh": '丢弃独立工作区未提交、未合入的改动',
        "en": 'Discard uncommitted or unmerged work in the member’s worktree',
    },
    "end_help": {"zh": '结束这场合奏，停止投递进程', "en": 'End this ensemble and stop delivery'},
    "end_user_help": {
        "zh": "由用户亲自结束合奏，须用 -e 指定编号。Agent 不得自行使用此选项。",
        "en": "For the user to end the ensemble directly. Specify the ID with -e. Agents must never use this on their own initiative.",
    },
    "end_user_target": {"zh": "用 ens end --user 时，请用 -e 指定合奏编号。",
                        "en": "Specify the ensemble ID with -e when using ens end --user."},
    "end_user_member": {"zh": "请在这场合奏之外的终端运行 ens end --user。",
                        "en": "Run ens end --user from a terminal outside this ensemble."},
    "end_user_note": {"zh": "用户结束了这场合奏。", "en": "The user ended this ensemble."},
    "deliver_help": {
        "zh": '在前台运行投递进程（ens new 会自动在后台启动它）',
        "en": 'Run delivery in the foreground (ens new starts it in the background)',
    },
    "deliver_restart_help": {
        "zh": '结束正在运行的投递进程，再起一个新的，打印新旧进程号（改了代码或它卡住时用）',
        "en": 'Stop the running delivery process and start a new one; prints both process IDs (use after updating ens or when it is stuck)',
    },
    "restarted": {"zh": '投递进程已重启：旧进程号 {0}，新进程号 {1}', "en": 'Delivery restarted. Old process ID: {0}. New process ID: {1}.'},
    "restart_ended": {"zh": '合奏 {0} 已结束，没有投递进程可重启', "en": 'Ensemble {0} has ended, so there is no delivery process to restart.'},
    "restart_foreign": {
        "zh": 'delivery.pid 里的进程号 {0} 现在是别的程序（{1}），没有动它；已清掉过期的 delivery.pid',
        "en": 'Process {0} from delivery.pid is now a different program ({1}). Left it alone and removed the stale delivery.pid.',
    },
    "restart_killed": {
        "zh": '旧投递进程 {0} 收到结束信号后 10 秒还没退出，已强行结束',
        "en": 'The old delivery process {0} did not exit within 10 seconds of the stop signal. Killed it.',
    },
    "missing_terminal": {"zh": '终端不存在', "en": 'Missing terminal'},
    "silent": {"zh": '未上报', "en": 'No status'},
    "delivery_lookup": {"zh": '查不到 {0}（{1}）的状态：{2}', "en": 'Could not check {0} ({1}): {2}'},
    "delivery_failed": {
        "zh": '给 {0}（{1}）送通知失败，稍后再试：{2}',
        "en": 'Could not notify {0} ({1}). Will retry. {2}',
    },
    "send_unconfirmed": {
        "zh": '尚未确认 {0}（{1}）收到截至 #{2} 的点名通知。投递进程会复查。',
        "en": 'Delivery of the notice through #{2} to {0} ({1}) is unconfirmed. Delivery will recheck.',
    },
    "notified": {"zh": '已通知 {0}（{1}）：{2}', "en": 'Notified {0} ({1}) about {2}'},
    "notice_unstarted": {
        "zh": '已送出给 {0}（{1}）：{2}，但它几秒内没开始干活，尚未确认收到；{3} 秒后它还没读就重发',
        "en": 'Sent {0} ({1}) {2}, but it did not start working, so delivery is unconfirmed. '
              'Will resend in {3}s if it has not read them.',
    },
    "notice_confirmed": {
        "zh": '{0}（{1}）已读到 #{2}，之前未确认的通知已确认',
        "en": '{0} ({1}) has read through #{2}. The unconfirmed notice is confirmed.',
    },
    "unreachable_report": {
        "zh": '成员 {0} 从 {1} 起收不到通知（{2}），有 {3} 条帖子在等它。常用的两条出路：'
              '`ens rotate {0}` 换一位新成员接手并交接（它写不了交接时加 `--no-note`），或 `ens dismiss {0}` 让它离场。'
              '场记会按最长间隔继续重试，送到后在 delivery.log 记一行，ens status 里的「收不到通知」随之消失。',
        "en": 'Member {0} has not been receiving notices since {1} ({2}); {3} posts are waiting for it. '
              'The usual ways out: `ens rotate {0}` to replace it with a handoff (add `--no-note` if it cannot '
              'write one), or `ens dismiss {0}`. The scribe keeps retrying at the longest interval, logs a line in '
              'delivery.log once a notice gets through, and the "unreachable" state in ens status then clears.',
    },
    "unreachable_silent": {"zh": 'agent 不响应：送出 {0} 次都没开始干活', "en": 'agent not responding: {0} sends started no turn'},
    "unreachable_exited": {"zh": 'agent 已退出，退出码 {0}', "en": 'agent exited with code {0}'},
    "unreachable_logged": {
        "zh": '{0}（{1}）收不到通知，已在 #{2} 告诉指挥',
        "en": '{0} ({1}) is not receiving notices. Told the conductor in #{2}.',
    },
    "reachable_again": {
        "zh": '{0}（{1}）又收到通知了，已读到或确认到 #{2}，「收不到通知」已清除',
        "en": '{0} ({1}) is receiving notices again (through #{2}). Cleared the unreachable state.',
    },
    "status_polling": {
        "zh": '{0} 在 {2} 分钟内空读 ens read {1} 次：它在轮询看板，不是在等你的答复。它每次空读都会看到不要轮询的提醒；常见原因是它把 ens read 写进了自己每条命令的封装里。',
        "en": '{0} ran ens read {1} times in {2} minutes and found nothing each time: it is polling the board, not waiting for an answer. Each empty read already shows it the do-not-poll notice; a common cause is that it put ens read into the wrapper of every shell command.',
    },
    "unreachable_status": {"zh": '收不到通知（从 {0} 起）', "en": 'unreachable since {0}'},
    "already_running": {
        "zh": '合奏 {0} 已经有投递进程在运行（进程号 {1}），不再起第二个',
        "en": 'Delivery is already running for {0} (PID {1}).',
    },
    "delivery_started": {"zh": '投递进程启动：合奏 {0}，指挥在 {1}', "en": 'Delivery started for {0} with conductor at {1}.'},
    "delivery_ended": {"zh": '合奏已结束，投递进程退出', "en": 'Ensemble ended. Stopping delivery.'},
    "build_running": {"zh": '投递进程运行的 ens 版本：{0}（上一个投递进程：{1}）',
                      "en": 'Delivery runs ens build {0} (previous delivery process: {1}).'},
    "build_unknown": {"zh": '未记录', "en": 'not recorded'},
    "build_handover": {"zh": '已装的 ens 换了版本：{0} → {1}。交给新版本的投递进程（进程号 {2}），本进程退出',
                       "en": 'Installed ens changed from build {0} to {1}. Handing over to the new delivery process (PID {2}) and exiting.'},
    "build_probe_failed": {
        "zh": '已装的 ens 换了版本（{0} → {1}），但新版本运行 --version 失败：{2}。继续用旧版本投递',
        "en": 'Installed ens changed from build {0} to {1}, but the new build failed to run --version: {2}. Delivery continues on the old build.',
    },
    "build_stale": {
        "zh": '投递进程（进程号 {0}）跑的是旧版 ens（{1}，已装的是 {2}），新的场记规则要重启后才生效：ens deliver --restart -e {3}',
        "en": 'The delivery process (PID {0}) runs an older ens build ({1}; installed: {2}), so newer Scribe rules are not active. Restart it: ens deliver --restart -e {3}',
    },
    "build_stale_unknown": {
        "zh": '投递进程（进程号 {0}）启动时 ens 还不记录版本，跑的是旧代码，新的场记规则要重启后才生效：ens deliver --restart -e {1}',
        "en": 'The delivery process (PID {0}) started before ens recorded its build and runs old code, so newer Scribe rules are not active. Restart it: ens deliver --restart -e {1}',
    },
    "guide_changed": {
        "zh": '@conductor ens 已更新（{0} → {1}），指挥说明也改了。下一次写任务说明或验收之前，先运行 ens guide --changes，读改过的部分。',
        "en": '@conductor ens was updated (build {0} to {1}) and the conductor guidance changed. Before your next brief or acceptance, run ens guide --changes to read the sections that changed.',
    },
    "guide_changed_tickets": {
        "zh": '这个项目有工单系统，说明里「Ticket system」一节是新的或改过了，要点：1. 工单状态只有你写：用 ens add/assign 的 --ticket 关联工单（开工时 ens 写状态），成员不改工单文件；别的时候用 ens ticket 工单=状态 "原因"（可以几张一起，也可以是没关联任务的票），它直接写在你的目录里，项目的看板立刻看到。2. ens accept 要给每张关联的票一个决定（--ticket-state 或 --ticket-keep）。3. 要问用户的事一律 ens ask，不要在对话里问：问的是某张工单的内容时加 --ticket 工单号，问题就放进工单系统里等用户回答；其余的问题（合奏怎么运作、批准、推送等）不加 --ticket，在合奏看板上回答。4. 用独立工作区的成员改的工单文件，看板要合入后才看得到：不要让这样的成员去改工单状态或记录文档。',
        "en": 'This project has a ticket system and the "Ticket system" section of the guide is new or changed. What matters: 1. Only you write ticket state: link tickets with --ticket on ens add/assign (ens writes the state when work starts); members do not edit ticket files; at any other time use ens ticket TICKET=STATE "reason" (several tickets at once, or tickets no task is linked to, are fine): it writes in your directory and the project\'s board shows it at once. 2. ens accept needs a decision for every linked ticket (--ticket-state or --ticket-keep). 3. Every question for the user goes through ens ask; do not ask in the conversation. A question about a ticket\'s content takes --ticket ID and then waits where the ticket system keeps questions for the user; every other question (how the ensemble works, approvals, pushes) takes no --ticket and is answered on the ensemble board. 4. A member in its own worktree changes ticket files the board shows only after a merge: do not ask such a member to change ticket states or record documents.',
    },
    "guide_notice_log": {"zh": '指挥说明和指挥上次读的不同，已提醒指挥（版本 {0}）',
                         "en": 'Conductor guidance differs from what the conductor last read; notified the conductor (build {0}).'},
    "guide_changes_help": {
        "zh": '只打印和你上次读的不同的段落；没有上次的记录时打印全文',
        "en": 'Print only the sections that differ from what you last read, or the whole guide if there is no earlier copy',
    },
    "guide_changes_all": {"zh": '没有你上次读的记录，下面是全文。', "en": 'No earlier copy of what you read. The whole guide follows.'},
    "guide_changes_none": {"zh": '和你上次读的一样，没有改动。', "en": 'No changes since you last read the guide.'},
    "guide_changes_removed": {"zh": '已删掉的段落：{0}', "en": 'Removed section: {0}'},
    "decided_head_note": {"zh": "交接说明（{0}）之后用户做的决定，按时间先后：", "en": "User decisions since the handoff note ({0}), oldest first:"},
    "decided_head_shift": {"zh": "没有交接说明；上一次换班（{0}）之后用户做的决定，按时间先后：",
                           "en": "No handoff note; user decisions since the last shift change ({0}), oldest first:"},
    "decided_none": {"zh": "没有。", "en": "none."},
    "decided_row_board": {"zh": "- {0} {1}（看板上答）问「{2}」，用户答：「{3}」", "en": "- {0} {1} (answered on the board) “{2}”, the user answered: “{3}”"},
    "decided_row_tickets": {"zh": "- {0} {1}（在工单系统里答）问「{2}」，用户答：「{3}」",
                            "en": "- {0} {1} (answered in the ticket system) “{2}”, the user answered: “{3}”"},
    "decided_row_clarify": {"zh": "- {0} 工单系统里对 {1} 的澄清回复：「{2}」", "en": "- {0} a clarifying reply to {1} in the ticket system: “{2}”"},
    "decided_row_said": {"zh": "- {0} 用户原话 {1}（{2}）：「{3}」", "en": "- {0} the user’s words {1} ({2}): “{3}”"},
    "decided_older": {"zh": "- ……更早的 {0} 条，ens said 和 ens status --carry-over 里有", "en": "- … {0} earlier ones, see ens said"},
    "decided_note_stale": {"zh": "交接说明写在这些决定之前：两者不一致时，以这些决定为准。",
                           "en": "The handoff note was written before these decisions: where they disagree, the decisions win."},
    "carry_head": {"zh": "接续摘要：合奏 {0}「{1}」", "en": "Carry-over summary: ensemble {0} “{1}”"},
    "carry_goal": {"zh": "目标：{0}", "en": "Goal: {0}"},
    "carry_request": {"zh": "最近的要求：{0}", "en": "Latest request: {0}"},
    "carry_done_when": {"zh": "完成标准：{0}", "en": "Done when: {0}"},
    "carry_left_out": {"zh": "不做的部分：{0}（{1}）", "en": "Left out: {0} ({1})"},
    "carry_left_out_declined": {"zh": "用户不同意不做的部分：{0}", "en": "Left out that the user declined: {0}"},
    "carry_left_out_proposed": {"zh": "提议，用户还没同意", "en": "proposed, the user has not agreed"},
    "carry_left_out_agreed": {"zh": "用户已同意", "en": "the user agreed"},
    "carry_left_out_user_said": {"zh": "用户亲口说的", "en": "stated by the user"},
    "carry_left_out_in_force": {"zh": "已生效", "en": "in force"},
    "carry_said": {"zh": "用户说过、仍然有效的（{0} 条，ens said 看全部）：",
                   "en": "What the user said, still in force ({0}; ens said lists all):"},
    "carry_waiting": {"zh": "还在等用户回答的问题（{0}）：", "en": "Questions still waiting for the user ({0}):"},
    "carry_answered": {"zh": "用户回答过的问题（{0}，最近的在后）：", "en": "Questions the user answered ({0}, latest last):"},
    "carry_answered_more": {"zh": "……更早的 {0} 个，运行 ens questions --all 查看", "en": "… {0} earlier: run ens questions --all"},
    "carry_tasks": {"zh": "没有验收的任务（{0}）：", "en": "Tasks not accepted ({0}):"},
    "carry_awaiting": {"zh": "交付了、等指挥验收的（{0}）：", "en": "Delivered and waiting for the conductor's acceptance ({0}):"},
    "carry_awaiting_row": {"zh": "- {0} {1} 交付帖 #{2} {3}", "en": "- {0} {1} done post #{2} {3}"},
    "carry_unread": {"zh": "点了指挥、指挥还没读的帖子：{0}（ens read 能看到）", "en": "Posts mentioning the conductor that it has not read: {0} (ens read shows them)"},
    "carry_watch": {"zh": "这一场的巡查（ens watch）开着，接着跟它的报告", "en": "The survey watch (ens watch) of this ensemble is on; keep following its reports"},
    "carry_owner_left": {"zh": "（已离场）", "en": " (left)"},
    "carry_present": {"zh": "在场成员：{0}", "en": "Members present: {0}"},
    "carry_board": {"zh": "看板全文（这是文件路径，不是命令；要读最近的帖子用 `ens read --since N`）：{0}", "en": "Full board file (a file path, not an ens command; to read recent posts run `ens read --since N`): {0}"},
    "carry_note": {"zh": "指挥的交接说明：{0}", "en": "Conductor's handoff note: {0}"},
    "carry_note_age": {"zh": "  （{0} 记的，距现在 {1}，之后看板上又有 {2} 条帖子；那之后的事以看板为准）",
                       "en": "  (recorded {0}, {1} before now; {2} posts came after it, so the board is the record of anything later)"},
    "ago_under": {"zh": "不到 1 分钟", "en": "under a minute"},
    "ago_minutes": {"zh": "{0} 分钟", "en": "{0} minutes"},
    "ago_hours": {"zh": "{0} 小时 {1} 分钟", "en": "{0} h {1} min"},
    "ago_days": {"zh": "{0} 天", "en": "{0} days"},
    "ago_en_under": {"zh": "under a minute", "en": "under a minute"},
    "ago_en_minutes": {"zh": "{0} minutes", "en": "{0} minutes"},
    "ago_en_hours": {"zh": "{0} h {1} min", "en": "{0} h {1} min"},
    "ago_en_days": {"zh": "{0} days", "en": "{0} days"},
    "carry_no_note": {"zh": "指挥的交接说明：没有登记过。上一班没写（或对话太满写不了）时换班照样进行，这份摘要就是 ens 能给的全部",
                      "en": "Conductor's handoff note: none recorded. A shift change goes ahead without one (for example when the previous conversation was too full to write it); this summary is all ens has"},
    "carry_note_unreadable": {"zh": "（读不到这个文件）", "en": "(the file cannot be read)"},
    "carry_more": {"zh": "……另有 {0} 条", "en": "… and {0} more"},
    "carry_post_lead": {"zh": "这场合奏接着 {0}。", "en": "This ensemble continues from {0}."},
    "carry_predecessor": {"zh": "前一场：{0}（ens status --carry-over 看接续摘要）",
                          "en": "Previous ensemble: {0} (ens status --carry-over shows the carry-over summary)"},
    "carry_none": {"zh": "这场合奏没有接续摘要。", "en": "This ensemble has no carry-over summary."},
    "status_carry_over_help": {"zh": "打印接续摘要：从前一场带过来的，以及这场现在的",
                               "en": "Print the carry-over summary from the previous ensemble and the summary of this one now"},
    "new_note_help": {
        "zh": "和 --fresh 一起用：交接说明（ens 不知道的事：用户还没写进范围的纠正、悬而未决的决定、成果的状态和打开方式）。用 - 从标准输入读",
        "en": "With --fresh: the handoff note, for what ens cannot know (user corrections not yet in the scope, open decisions, the state of the deliverable and how to open it). Use - to read stdin.",
    },
    "new_note_without_fresh": {"zh": "--note 只能和 --fresh 一起用。", "en": "--note only works together with --fresh."},
    "new_carried": {"zh": "{0} 的接续摘要已写在新看板 #{1}。", "en": "The carry-over summary from {0} is post #{1} on the new board."},
    "shift_note": {"zh": '指挥换班：第 {0} 班交给第 {1} 班（{2}）', "en": 'Conductor shift change: shift {0} handed over to shift {1} ({2})'},
    "shift_refresh": {"zh": '同一终端换了新对话', "en": 'new conversation in the same terminal'},
    "shift_takeover": {"zh": '另一个终端接任', "en": 'another terminal took over'},
    "refresh_failed": {
        "zh": "没能确认指挥终端 {0} 换上了新对话（{1}）。它可能还是原来的对话。请到终端 {0} 看一眼；要再试，指挥运行 ens refresh，或你在别的终端运行 ens refresh --user -e {2}。",
        "en": "Could not confirm that conductor terminal {0} started a new conversation ({1}). It may still have the old one. Look at terminal {0}; to retry, the conductor runs ens refresh, or you run ens refresh --user -e {2} from another terminal.",
    },
    "refresh_no_start": {"zh": "发出第一条消息后它没有开始干活", "en": "it did not start working after the first message"},
    "refresh_status_waiting": {"zh": "指挥对话：等终端 {0} 这一回合结束后换新对话", "en": "Conductor conversation: a new one starts in terminal {0} after this turn"},
    "refresh_status_failed": {"zh": "指挥对话：没能确认终端 {0} 换上了新对话（{1}）", "en": "Conductor conversation: could not confirm a new one in terminal {0} ({1})"},
    "refresh_scheduled": {
        "zh": "这一回合结束后，场记会在终端 {0} 里用 {1} 给指挥换一段新对话，再告诉它接着做合奏 {2}。在那之前不要再开始别的事。",
        "en": "When this turn ends, the scribe starts a new conductor conversation in terminal {0} with {1} and tells it to continue ensemble {2}. Start nothing else before then.",
    },
    "refresh_unsupported": {
        "zh": "终端 {0} 里的程序（{1}）没有已知的原地换对话办法，这个终端也不是新版 ens conduct 开的，ens 没法替它重启，指挥保留原对话；要换，请在终端 {0} 里自己退出它、重新启动，再让新对话运行 ens status --carry-over。",
        "en": "The program in terminal {0} ({1}) has no known way to start a new conversation in place, and the terminal was not opened by a current ens conduct, so ens cannot restart it and the conductor keeps its conversation; to change it, quit and restart the program in terminal {0} yourself, then have the new conversation run ens status --carry-over.",
    },
    "refresh_switch_old": {
        "zh": "终端 {0} 的指挥是旧版 ens 开的（ens conduct 没有留在终端里），ens 没法在里面换程序，什么都没改；可以选「和现在一样」换一段新对话，或从开始页用想要的程序开一场新合奏接着做。",
        "en": "The conductor in terminal {0} was started by an older ens (ens conduct did not stay in the terminal), so ens cannot change its program there and nothing was changed; choose the same program for a new conversation, or start a new ensemble with the program you want from the start screen.",
    },
    "refresh_scheduled_relaunch": {
        "zh": "这一回合结束后，ens 会结束终端 {0} 里的指挥程序，在同一个终端里启动 {1}，再告诉新对话接着做合奏 {2}。在那之前不要再开始别的事。",
        "en": "When this turn ends, ens ends the conductor's program in terminal {0}, starts {1} in the same terminal and tells the new conversation to continue ensemble {2}. Start nothing else before then.",
    },
    "shift_relaunch": {"zh": "同一终端换了程序", "en": "another program in the same terminal"},
    "relaunch_terminal_note": {"zh": "ens 换班：结束了 {0}，在这里启动 {1}。上一班的对话可以这样接回：{2}",
                               "en": "ens shift change: ended {0}, starting {1} here. The previous shift's conversation can be resumed with: {2}"},
    "relaunch_exited": {"zh": "退出码 {0}", "en": "exit code {0}"},
    "relaunch_no_wrapper": {"zh": "终端里的 ens conduct 没有接手", "en": "ens conduct in the terminal did not take it up"},
    "relaunch_no_status": {"zh": "新程序启动后没看到它开始干活", "en": "the new program did not start working"},
    "relaunch_unconfirmed": {
        "zh": "终端 {0} 里已经换上了新的指挥程序，但没看到它开始干活，班数没有变；请到终端 {0} 看一眼，它若停在提问或报错上，照屏幕提示处理，要再试就在看板上点「换班」或运行 ens refresh --user -e {1}。",
        "en": "Terminal {0} now runs the new conductor program, but it was not seen working, so the shift count did not change; look at terminal {0}, answer or fix what it shows, and to retry use Shift change on the board or run ens refresh --user -e {1}.",
    },
    "autoshift_log": {"zh": "指挥终端 {0} 的自动换班：{1}", "en": "Automatic shift change for conductor terminal {0}: {1}"},
    "autoshift_impossible": {
        "zh": "终端 {0} 里的程序（{1}）没有已知的原地换对话办法，终端里也没有 ens conduct 能重启它",
        "en": "the program in terminal {0} ({1}) has no known way to start a new conversation in place, and no ens conduct runs in the terminal to restart it",
    },
    "autoshift_impossible_post": {
        "zh": "指挥的对话到了硬线，自动换班做不到：{0}。看板「等你处理的事」里有一行手动换班；也可以在别的终端运行 ens refresh --user -e {1}。",
        "en": "The conductor's conversation reached the hard line, but an automatic shift change is not possible: {0}. Needs you on the board has a line to change the shift by hand; or run ens refresh --user -e {1} from another terminal.",
    },
    "autoshift_failed": {
        "zh": "自动换班试了两次都没换成（{0}），指挥还在原来的对话里。请用「等你处理的事」里那一行的「换班」手动换，或在别的终端运行 ens refresh --user -e {1}。",
        "en": "The automatic shift change failed twice ({0}); the conductor still has its old conversation. Use Shift change on the line in Needs you, or run ens refresh --user -e {1} from another terminal.",
    },
    "autoshift_too_soon": {
        "zh": "指挥的对话又到了硬线，离上一次自动换班才 {0} 分钟：新对话一开始就在线上，再换也一样，所以这次不自动换。请看看设置里的换班硬线是不是太低；要换就用「等你处理的事」里那一行的「换班」，或运行 ens refresh --user -e {1}。",
        "en": "The conductor's conversation reached the hard line again only {0} min after the last automatic shift change: the new conversation starts above the line, so another change would not help and none is made. Check whether the hard line in the settings is too low; to change anyway, use Shift change in Needs you or run ens refresh --user -e {1}.",
    },
    "autoshift_lost": {"zh": "换班请求被另一个请求替换了", "en": "the shift request was replaced by another one"},
    "autoshift_detail": {"zh": "自动换班：对话到了窗口的 {0}%，{1}", "en": "automatic: the conversation was at {0}% of its window; {1}"},
    "autoshift_detail_noshare": {"zh": "自动换班：对话过了硬线，{0}", "en": "automatic: the conversation was past the hard line; {0}"},
    "autoshift_note_fresh": {"zh": "交接说明是换班前 {0} 分钟写的", "en": "handoff note written {0} min before"},
    "autoshift_note_stale": {"zh": "交接说明是 {0} 分钟前写的，早于用户最新的决定；新一班的第一条消息先列出这些决定",
                             "en": "handoff note written {0} min before, older than the user's latest decisions; the next shift's first message lists them first"},
    "autoshift_swarm_hold": {
        "zh": "指挥的对话过了硬线，但它正在协调一个 agy swarm：换掉这段对话，swarm 就没有协调者了。自动换班先等 swarm 结束，最晚等到对话占窗口的 {0}%，到时照样换班，并把 swarm 交代给新一班。",
        "en": "The conductor's conversation is past the hard line, but it is coordinating an agy swarm, and changing the conversation would leave the swarm without a coordinator. The automatic shift change waits for the swarm to end, at most until the conversation reaches {0}% of its window; then it changes the shift anyway and hands the swarm over to the next shift.",
    },
    "autoshift_note_old": {"zh": "没有新写交接说明，交出的是 {0} 分钟前登记的那份", "en": "no new handoff note, handed over the one recorded {0} min before"},
    "autoshift_note_none": {"zh": "没有登记过交接说明，新一班从看板摘要接着做", "en": "no handoff note recorded, the next shift starts from the board summary"},
    "relaunch_failed_kept": {
        "zh": "没在终端 {0} 换上新的指挥程序（{1}），原来的程序和对话都没动；要再试，在看板上点「换班」，或在别的终端运行 ens refresh --user -e {2}。",
        "en": "Could not start the new conductor program in terminal {0} ({1}); the old program and conversation are untouched. To retry, use Shift change on the board or run ens refresh --user -e {2} from another terminal.",
    },
    "relaunch_failed_resumed": {
        "zh": "终端 {0} 里新启动的指挥程序马上退出了（{1}），ens 已经用原来的程序接回原来的对话，班数没有变；先看终端 {0} 里的报错，再在看板上点「换班」或运行 ens refresh --user -e {2} 重试。",
        "en": "The new conductor program in terminal {0} exited right away ({1}); ens resumed the old conversation with the old program and the shift count did not change. Read the error in terminal {0}, then retry with Shift change on the board or ens refresh --user -e {2}.",
    },
    "relaunch_failed_restarted": {
        "zh": "终端 {0} 里新启动的指挥程序马上退出了（{1}），原来对话的编号找不到，ens 用原来的程序开了一段新对话、让它从看板接着做，班数没有变；先看终端 {0} 里的报错，再在看板上点「换班」或运行 ens refresh --user -e {2} 重试。",
        "en": "The new conductor program in terminal {0} exited right away ({1}); the old conversation's id was unknown, so ens started the old program in a new conversation that continues from the board, and the shift count did not change. Read the error in terminal {0}, then retry with Shift change on the board or ens refresh --user -e {2}.",
    },
    "refresh_options_need_agent": {"zh": "--model 和 --effort 要和 --agent 一起给。", "en": "--model and --effort need --agent."},
    "refresh_agent_help": {"zh": "下一班换成这个程序（要求指挥终端是新版 ens conduct 开的）", "en": "The next shift uses this program (the conductor terminal must have been opened by a current ens conduct)"},
    "refresh_model_help": {"zh": "下一班用的模型", "en": "The next shift's model"},
    "refresh_effort_help": {"zh": "下一班的思考强度", "en": "The next shift's effort"},
    "refresh_kept": {"zh": "按 --keep-conversation 保留原对话。", "en": "Kept the current conversation (--keep-conversation)."},
    "refresh_note_needed": {
        "zh": "换新对话之前，先把 ens 不知道的事写下来，用 --note 传入，没有要补的就加 --no-note。本次什么都没改。",
        "en": "Before the conversation is replaced, write down what ens cannot know and pass it with --note, or pass --no-note if there is nothing to add. Nothing was changed.",
    },
    "refresh_help": {
        "zh": "不换合奏，在指挥自己的终端里给它换一段新对话：这一回合结束后场记发 /clear 或 /new，或重新启动程序（也可以换成别的程序），再让新对话从看板接着做",
        "en": "Start a new conductor conversation in the conductor's own terminal without changing ensemble: after this turn the scribe sends /clear or /new, or restarts the program (also another program), and has the new conversation continue from the board",
    },
    "refresh_user_help": {"zh": "你在合奏外的终端替指挥触发，须带 -e", "en": "You trigger it from a terminal outside the ensemble; needs -e"},
    "refresh_user_target": {"zh": "ens refresh --user 要用 -e 指定合奏。", "en": "ens refresh --user needs -e to name the ensemble."},
    "refresh_user_member": {"zh": "--user 只能在合奏外的终端用。", "en": "--user only works from a terminal outside the ensemble."},
    "refresh_no_conductor": {"zh": "合奏 {0} 现在没有指挥终端，换不了对话。", "en": "Ensemble {0} has no conductor terminal now, so there is no conversation to replace."},
    "keep_conversation_help": {"zh": "和 --fresh 一起用：不换指挥对话", "en": "With --fresh: keep the conductor's current conversation"},
    "no_note_help": {"zh": "没有要补充的交接说明，直接换对话", "en": "There is no handoff note to add; replace the conversation without one"},
    "note_conflict": {"zh": "--note 和 --no-note 只能选一个。", "en": "Use either --note or --no-note."},
    "refresh_action": {"zh": "给指挥换新对话", "en": "start a new conductor conversation"},
    "new_fresh_only": {"zh": "{0} 只能和 --fresh 一起用。", "en": "{0} only works together with --fresh."},
    "refresh_log": {"zh": "给指挥终端 {0} 换新对话：{1}", "en": "New conductor conversation in terminal {0}: {1}"},
    "conductor_moved": {
        "zh": "指挥不再是终端 {0}，投递进程退出",
        "en": "The conductor is no longer terminal {0}; delivery stops.",
    },
    "conductor_gone": {"zh": '指挥的终端 {0} 已经不在，投递进程退出', "en": 'Conductor terminal {0} is gone. Stopping delivery.'},
    "status_conductor_gone": {"zh": "这场合奏没有指挥，{0} 位成员仍在场。",
                              "en": "This ensemble has no conductor. Members still present: {0}."},
    "conductor_recover": {
        "zh": "接任：在 {0} 启动一个 agent 并运行合奏命令（ens new）。\n用户可运行 ens end --user --dismiss-all -e {1} 结束这场合奏。",
        "en": "Take over by starting an agent in {0} and running the Ensemble command (ens new).\nThe user can end it with ens end --user --dismiss-all -e {1}",
    },
    "post_conductor_gone": {"zh": "指挥的终端已离场。帖子已保存，接任的指挥可以读到。",
                            "en": "The conductor's terminal is gone. Your post is saved for the next conductor."},
    "conductor_error": {"zh": '查不到指挥终端的状态：{0}', "en": 'Could not check the conductor’s terminal ({0}).'},
    "delivery_error": {"zh": '这一轮投递出错：{0}: {1}', "en": 'Delivery failed this round ({0}: {1}).'},
    "hc_missing": {"zh": '找不到 hc 命令（{0}）', "en": 'Cannot find hc ({0}).'},
    "hc_timeout": {"zh": 'hc {0} 在 {1:.0f} 秒内没有返回', "en": 'hc {0} did not respond within {1:.0f} seconds.'},
    "home_missing": {
        "zh": '配置目录 {0} 不存在。合奏看板需要 Herdr app，请先安装并打开它。',
        "en": 'Configuration directory {0} does not exist. Install and open Herdr app before installing the board.',
    },
    "mod_incomplete": {
        "zh": '包里的合奏看板文件不完整，请重新安装 ens。',
        "en": 'Board files are missing from the package. Reinstall ens.',
    },
    "mod_missing": {"zh": '未安装合奏看板：{0}', "en": 'Board not installed at {0}'},
    "mod_changed": {"zh": '已安装的合奏看板与包里不一致：{0}\n', "en": 'The installed board differs from the package at {0}\n'},
    "mod_matches": {"zh": '已安装合奏看板，内容与包里一致：{0}', "en": 'Installed board matches the package at {0}'},
    "mod_force": {
        "zh": '{0}\n旧目录有修改，或没有安装记录可以核对。如需备份并覆盖，请运行 ens mod install --force。',
        "en": '{0}\nThe old directory has local changes or no matching installation record. Run ens mod install --force to back up and replace it.',
    },
    "mod_backup": {"zh": '旧目录已备份到 {0}', "en": 'Moved the old directory to {0}'},
    "mod_installed": {"zh": '合奏看板已安装到 {0}', "en": 'Installed the board at {0}'},
    "mod_preview_check": {"zh": '安装时将运行 herdr-app check，检查 {0}', "en": 'Installation will run herdr-app check on {0}'},
    "mod_check_left_installed": {"zh": '看板检查失败，已写入的文件保留在原处。看板目录为 {0}。', "en": 'Board check failed. Files written by the installer remain in place. The board is at {0}.'},
    "install_dry_run_help": {"zh": '预览操作和冲突，不写文件，也不运行 herdr-app check', "en": 'Preview changes and conflicts without writing files or running herdr-app check'},
    "install_path_conflict": {"zh": '安装路径有符号链接或文件类型不符：{0}', "en": 'Installation path is a symlink or has the wrong file type: {0}'},
    "install_receipt_conflict": {"zh": '无法读取安装记录，请检查文件：{0}', "en": 'Could not read the installation record. Check {0}.'},
    "install_plan_changed": {"zh": '生成安装计划后路径发生了变化，请重试：{0}', "en": 'Path changed after planning. Retry the operation for {0}.'},
    "install_preview_write": {"zh": '将写入 {0}', "en": 'Would write {0}'},
    "install_preview_remove": {"zh": '将删除 {0}', "en": 'Would remove {0}'},
    "install_preview_backup": {"zh": '将把 {0} 备份到 {1}', "en": 'Would back up {0} to {1}'},
    "failed": {"zh": '失败', "en": 'failed'},
    "passed": {"zh": '通过', "en": 'passed'},
    "mod_unchecked": {
        "zh": '找不到 herdr-app 命令，未检查合奏看板。',
        "en": 'Could not find herdr-app. Skipped the board check.',
    },
    "mod_open": {
        "zh": '在 Herdr 的命令面板里搜「合奏看板」打开。',
        "en": 'Open the Herdr command palette and search for “Ensemble”.',
    },
    "invalid_member": {
        "zh": '当前终端 {0} 不是合奏 {1} 的在场成员，不能做这个操作',
        "en": 'Terminal {0} is not an active member of ensemble {1}.',
    },
    "outside_hc": {"zh": '（不在 hc 终端里）', "en": '(outside hc)'},
    "only_conductor": {"zh": '只有指挥能{0}', "en": 'Only the conductor can {0}.'},
    "no_task": {"zh": '任务清单里没有 {0}', "en": 'Task {0} does not exist.'},
    "not_reported": {
        "zh": '{0} 现在是 {1}，只有 reported（成员已发 [done]）的任务才能接受或打回',
        "en": '{0} is {1}. Only tasks marked reported by a [done] post can be accepted or returned.',
    },
    "unknown_mention": {
        "zh": '帖子点了 @{0}，名册里没有这个名字；在场的有：{1}。如果这不是要通知某人的内容（如代码、包名、CSS 规则或占位符），请去掉 at 号或用反引号括起来；如果要通知某人，请从在场名单里选名字。',
        "en": 'Unknown member @{0}; active members: {1}. If this is not meant to notify anyone (such as code, a package name, a CSS rule, or a placeholder), remove the at-sign or wrap it in backticks; if it is, choose a name from the active list.',
    },
    "left_mention": {"zh": '帖子点了 @{0}，它已经离场。在场的有：{1}', "en": '@{0} has left. Active members: {1}.'},
    "brief_shell_traces": {
        "zh": '任务说明像是被 shell 改过（{0}：「{1}」），没有发出。写在双引号里的反引号会被 shell 当命令运行，反引号里的文件名、命令名就丢了；ens 看不到丢了什么。请用带引号的 heredoc 重新传：ens add 名字 --role 角色 - <<\'EOF\'（或 ens assign 名字 - <<\'EOF\'），下一行起写任务说明，最后单独一行 EOF。',
        "en": 'The brief looks changed by the shell ({0}: "{1}"); nothing was sent. Backticks inside double quotes make the shell run the words in them as commands, so file and command names are lost, and ens cannot see what was lost. Pass the brief again with a quoted heredoc: ens add NAME --role ROLE - <<\'EOF\' (or ens assign NAME - <<\'EOF\'), the brief on the following lines, then EOF alone on the last line.',
    },
    "brief_trace_empty": {"zh": '有一对空的反引号', "en": 'an empty pair of backticks'},
    "brief_trace_gap": {"zh": '词中间有两个空格，像是少了一个名字', "en": 'two spaces where a name seems to be missing'},
    "brief_trace_error": {"zh": '里面有 shell 的报错', "en": 'a shell error message in it'},
    "heredoc_residue": {
        "zh": '文字的最后一行是 {0}，像是 heredoc 的结束词后面接了别的命令，没有发布。结束词必须单独占一行，下一条命令另起一行。',
        "en": 'The last line is "{0}", a heredoc terminator followed by something else, or alone because the heredoc did not close. Nothing was published or saved. The terminator must stand alone on its own line; put the next command on a new line.'},
    "stdin_tty_brief": {
        "zh": '没有收到任务说明：它要写成位置参数（`ens add 名字 --role 角色 "任务说明"`，`ens assign 名字 "任务说明"`），或用 `-` 加 heredoc 从标准输入读；现在标准输入是终端，没有东西可读。注意 --task 后面只能跟已有任务的编号 E-n。',
        "en": 'No brief arrived. Pass it as the positional argument (`ens add NAME --role ROLE "the brief"`, `ens assign NAME "the brief"`), or as `-` with a heredoc on stdin. Stdin is a terminal here, so there is nothing to read. --task takes only the ID of an existing task, E-n.'},
    "stdin_tty_text": {
        "zh": '没有收到文字：把它写在命令行上，或用 `-` 加 heredoc 从标准输入读（`ens post - <<\'EOF\'`、正文、单独一行的 `EOF`）。现在标准输入是终端，没有东西可读。',
        "en": 'No text arrived. Put it on the command line, or pass `-` and a heredoc on stdin (`ens post - <<\'EOF\'`, the text, then `EOF` alone on a line). Stdin is a terminal here, so there is nothing to read.'},
    "stdin_none_brief": {
        "zh": '等了 {0} 秒，标准输入没有任何内容，所以没有收到任务说明，什么都没有创建。把说明写成位置参数（`ens add 名字 --role 角色 "任务说明"`），或用 `-` 加 heredoc。注意 --task 后面只能跟已有任务的编号 E-n。',
        "en": 'Waited {0} s and nothing arrived on stdin, so no brief was received and nothing was created. Pass the brief as the positional argument (`ens add NAME --role ROLE "the brief"`), or as `-` with a heredoc. --task takes only the ID of an existing task, E-n.'},
    "stdin_none_text": {
        "zh": '等了 {0} 秒，标准输入没有任何内容，所以没有收到文字，什么都没有发布或保存。把文字写在命令行上，或用 `-` 加 heredoc 从标准输入读。',
        "en": 'Waited {0} s and nothing arrived on stdin, so no text was received and nothing was published or saved. Put the text on the command line, or pass `-` and a heredoc.'},
    "stdin_open": {
        "zh": '标准输入读到一部分内容后，{0} 秒没有新数据，也没有结束，所以没有使用它（可能不完整）。管道的写入方写完后要关闭管道（heredoc 会自动关闭）。',
        "en": 'Stdin delivered some data and then stayed open and silent for {0} s without ending, so it was not used (it may be incomplete). The writer must close the pipe when it is done; a heredoc does this itself.'},
    "task_arg_bad": {
        "zh": '--task 要的是已有任务的编号，形如 E-12，不是 "{0}"。任务说明写成位置参数：`ens {1} 名字 "任务说明"`；要交出已有的 open 任务才用 `--task E-12`。',
        "en": '--task takes the ID of an existing task, like E-12, not "{0}". Pass the brief as the positional argument: `ens {1} NAME "the brief"`. Use `--task E-12` only to hand out an existing open task.'},
    "task_arg_brief": {
        "zh": '--task 后面的 "{0}" 像是任务说明，不是任务编号（E-12 这样的）。任务说明是位置参数，不用 --task：`ens {1} 名字 "任务说明"`。要交出已有的 open 任务才用 `--task E-12`。',
        "en": 'The value after --task, "{0}", looks like a brief, not a task ID (like E-12). The brief is the positional argument and needs no option: `ens {1} NAME "the brief"`. Use `--task E-12` only to hand out an existing open task.'},
    "brief_not_option": {
        "zh": '任务说明不是选项，没有 --brief：把它写成位置参数，`ens {0} 名字 "任务说明"`，长说明用 `-` 加 heredoc。--task 只收已有任务的编号 E-n。',
        "en": 'The brief is not an option; there is no --brief. Pass it as the positional argument, `ens {0} NAME "the brief"`, or `-` with a heredoc for a long one. --task takes only the ID of an existing task, E-n.'},
    "empty_post": {"zh": '帖子是空的', "en": 'A post cannot be empty.'},
    "not_owner": {"zh": '{0} 的负责人是 {1}，不是你', "en": 'You do not own {0}. Current owner: {1}.'},
    "nobody": {"zh": '（没人）', "en": '(unassigned)'},
    "many_tasks": {
        "zh": '你名下有多个任务（{0}），用 --task <编号> 说明这条 [done] 是哪一个的',
        "en": 'You own several tasks ({0}). Specify which one this [done] post reports with --task <ID>.',
    },
    "empty_question": {"zh": '问题和选项不能为空', "en": 'Questions and options cannot be blank.'},
    "empty_answer": {"zh": '回答不能为空', "en": 'An answer cannot be blank.'},
    "no_question": {"zh": '看板上没有问题 {0}', "en": 'Question {0} does not exist.'},
    "bad_workspace": {"zh": '工作区只支持 inherit 和 worktree', "en": 'Choose inherit or worktree for --workspace.'},
    "reserved": {"zh": '{0} 是保留的名字，不能用作成员名', "en": '{0} is a reserved name.'},
    "invalid_name": {
        "zh": '成员名字 {0!r} 不合规：只能用小写字母、数字、- 和 _，以字母或数字开头，最多 {1} 个字符',
        "en": 'Invalid member name {0!r}. Use up to {1} lowercase letters, digits, hyphens or underscores. Start with a letter or digit.',
    },
    "name_too_long": {
        "zh": '成员名字 {0!r} 有 {1} 个字符，上限是 {2}（终端名 ens-xxxx-名字 最长 32 个字符，hc 会拒绝更长的）。什么都没有创建；换成 {3!r} 之类更短的名字。',
        "en": 'Member name {0!r} has {1} characters; the limit is {2} (the terminal is named ens-xxxx-<name> and hc accepts at most 32 characters). Nothing was created. Use a shorter name such as {3!r}.',
    },
    "empty_brief": {"zh": '任务说明是空的', "en": 'The task brief cannot be empty.'},
    "name_taken": {
        "zh": '名字 {0} 在这场合奏里已经用过，换一个，比如 {1}',
        "en": 'This ensemble has already used the name {0}. Choose another name, such as {1}.',
    },
    "file_arg": {"zh": '文件', "en": 'FILE'},
    "attached_line": {"zh": '附件：{0}（{1}）', "en": 'Attachment: {0} ({1})'},
    "attach_missing": {"zh": '要附上的文件 {0} 不存在或不是普通文件', "en": 'The file to attach, {0}, does not exist or is not a regular file.'},
    "attach_too_big": {
        "zh": '{0} 有 {1}，超过单个附件上限 {2}，帖子没有发出。缩小文件（只留能说明结果的文件，或拆成几份）后再附上，每份都不超过 {2}',
        "en": '{0} is {1}, over the limit of {2} for one attachment, so nothing was posted. Cut the file down (keep the files that show the result, or split it into parts) and attach each part, none over {2}.',
    },
    "attach_total_too_big": {
        "zh": '本场合奏的 notes/ 里已有 {0}，再附 {1} 会超过全部附件的上限 {2}，帖子没有发出。附件不会自动删除；请先让指挥人工清理 notes/ 里不再需要的文件，或附更小的文件',
        "en": 'The notes folder of this ensemble already holds {0}; attaching {1} more would pass the limit of {2} for all attachments, so nothing was posted. Attachments are never deleted automatically: ask the conductor to clear files in notes/ that are no longer needed by hand, or attach smaller files.',
    },
    "attach_outside": {
        "zh": '{0} 不在可以附上的位置。只能附上这些目录里的文件：{1}。家目录里的配置、钥匙串、SSH、浏览器资料、别的程序的设置属于私人内容，不会被附上；要附别处的普通文件，先把它复制到工作区或系统临时目录',
        "en": '{0} is not in a place attachments may come from. Attach files from these folders only: {1}. Home dotfiles, keychains, SSH, browser profiles and other programs\' settings are private and are never attached; to attach an ordinary file from elsewhere, copy it into your workspace or a system temporary directory first.',
    },
    "attach_show_head": {"zh": '== #{0} 的附件 {1}（{2}）', "en": '== Attachment of #{0}: {1} ({2})'},
    "attach_show_missing": {"zh": '这个附件文件已经不在了：{0}', "en": 'This attachment file is gone: {0}'},
    "attach_show_binary": {"zh": '这是二进制文件，不打印。用别的程序打开：{0}', "en": 'This is a binary file and is not printed. Open it with another program: {0}'},
    "attach_help": {
        "zh": '附上一个文件（可以写多次）：复制到状态目录的 notes/ 里，帖子末尾加一行写明存放位置和大小；每个文件不超过 40 MB，notes/ 全部附件合计不超过 500 MB，只能来自你的工作区、状态目录、系统临时目录，或 agy 给每段对话的草稿目录（~/.gemini/antigravity-cli/brain/<对话号>/scratch/）',
        "en": 'Attach a file (repeatable): it is copied into notes/ in the state directory, and the post gets a line naming the stored path and size. Each file up to 40 MB; all attachments of the ensemble together up to 500 MB. Files come from your workspace, the state directory, a system temporary directory, or the scratch folder agy gives each conversation (~/.gemini/antigravity-cli/brain/<id>/scratch/).',
    },
    "show_attach_help": {
        "zh": '同时打印这些帖子附件的内容（超过 12000 字时只打印开头，并说明怎么读剩下的）',
        "en": 'Also print the text of these posts\' attachments (at most 12000 characters, then how to read the rest).',
    },
    "survey_posts": {"zh": '帖子长度和附件：', "en": 'Post length and attachments:'},
    "survey_posts_row": {
        "zh": '交付帖 {0} 条，长度中位 {1}、90% 在 {2} 以内，超过 {3} 的占 {4}%，提醒了 {5} 次；附件写了 {6} 个，其中 {7} 个被别人用 ens show --attach 读过（{8}）',
        "en": '{0} delivery posts, median length {1}, 90% within {2}, {4}% over {3}, nudged {5} times; {6} attachments written, {7} read by someone else with ens show --attach ({8})',
    },
    "name_renamed": {
        "zh": '名字 {0} 在这场合奏里用过了，这位成员以 {1} 入场',
        "en": 'The name {0} was already used in this ensemble, so the member joined as {1}.',
    },
    "member_limit": {
        "zh": '在场成员已经有 {0} 位，上限是 {1} 位。先让做完的成员离场{2}',
        "en": 'There are {0} active members (limit {1}). Dismiss a member who has finished{2}',
    },
    "not_open": {
        "zh": '{0} 现在是 {1}，负责人是 {2}；只有 open 的任务能交给新成员',
        "en": '{0} is {1} and belongs to {2}. Only open tasks can be assigned to new members.',
    },
    "add_error": {
        "zh": '[error] 请 {0} 入场失败，{1} 退回 open：{2}',
        "en": '[error] Could not start {0}. Reopened {1}. {2}',
    },
    "launch_failed": {"zh": '请 {0} 入场失败：{1}', "en": 'Could not start {0}: {1}'},
    "switch_conductor": {"zh": '不能用 ens model 切换指挥自己的模型', "en": 'ens model cannot switch the conductor’s model.'},
    "switch_self": {
        "zh": '只有指挥能给其他成员换模型，成员只能给自己换',
        "en": 'Only the conductor can switch other members. Members can switch themselves.',
    },
    "switch_required": {"zh": '请指定 --model 或 --effort', "en": 'Specify --model or --effort.'},
    "already_left": {"zh": '{0} 已经离场', "en": '{0} has already left.'},
    "not_found": {"zh": '名册里没有 {0}', "en": 'No member named {0}.'},
    "switch_preset": {
        "zh": '完整命令行入场的成员不能切换，只支持自带的简写（{0}）',
        "en": 'Only members started with a built-in preset ({0}) can switch models.',
    },
    "not_running": {"zh": '{0} 还没启动', "en": '{0} has not started yet.'},
    "working": {
        "zh": '{0} 正在工作，等它停下来再切换，或加 --force 打断当前回合',
        "en": '{0} is working. Wait until it stops or use --force to interrupt it.',
    },
    "no_parent": {"zh": '无法确定 {0} 的父终端', "en": 'Cannot identify the parent terminal for {0}.'},
    "terminal_changed": {
        "zh": '{0} 的终端已变化，请重新检查 ens status',
        "en": 'The terminal for {0} changed. Check ens status again.',
    },
    "restart_failed": {
        "zh": '原终端已结束，会话编号已保存，可重试 ens model：{0}',
        "en": 'The original terminal has closed. The session ID is saved. Retry ens model. {0}',
    },
    "model_restart_exited": {
        "zh": '{0} 的新终端 {1} 刚起来就退出了（退出码 {2}），没有接上原对话。终端最后一行：{3}\n'
              '原对话的编号已保存，可以再试 ens model {0}；要换一位新成员接手，用 ens rotate {0} --no-note；'
              '不再需要它就 ens dismiss {0}。',
        "en": "{0}'s new terminal {1} exited right after starting (exit code {2}) and did not resume the conversation. "
              "Last line on its screen: {3}\nThe session ID is saved, so you can retry ens model {0}. To hand the work "
              "to a new member, run ens rotate {0} --no-note; if it is no longer needed, run ens dismiss {0}.",
    },
    "model_changed": {"zh": '{0} 模型/强度：{1}/{2} → {3}/{4}', "en": '{0} model/effort: {1}/{2} → {3}/{4}'},
    "default": {"zh": '默认', "en": 'default'},
    "new_terminal_address": {"zh": '{0}，终端 {1}', "en": '{0}, terminal {1}'},
    "no_worktree": {"zh": '{0} 没有在场的独立工作区', "en": '{0} has no active worktree.'},
    "no_dismiss_conductor": {
        "zh": '指挥不能离场。要结束整场合奏用 ens end',
        "en": 'The conductor cannot leave. Use ens end to end the ensemble.',
    },
    "unknown_member": {"zh": '名册里没有 {0}。在场的有：{1}', "en": 'No member named {0}. Active members: {1}.'},
    "member_left": {"zh": '{0} 已离场', "en": '{0} left the ensemble'},
    "back_open": {"zh": '，{0} 退回 open', "en": '. Reopened {0}'},
    "kill_error": {"zh": '结束终端 {0} 失败：{1}', "en": 'Could not end terminal {0}: {1}'},
    "rm_error": {
        "zh": '终端 {0} 已结束，但删除它的记录失败：{1}',
        "en": 'Terminal {0} ended but its record could not be removed: {1}',
    },
    "stopped_nudged": {"zh": "已提醒 {0}（{1}）：它结束回合却没有交付 {2}", "en": "Nudged {0} ({1}): it ended its turn without delivering {2}"},
    "stopped_report": {"zh": "成员 {0} 停下了，没有交付 {1}；{2} 已提醒过它，它没有恢复。",
                       "en": "Member {0} stopped without delivering {1}; it was nudged at {2} and did not resume."},
    "stopped_status": {"zh": "停了没交付 {0}", "en": "stopped, {0} undelivered"},
    "stopped_error_nudged": {"zh": "已提醒 {0}（{1}）：它的回合报错结束，{2} 还没交付", "en": "Nudged {0} ({1}): its turn ended with an error and {2} is undelivered"},
    "stopped_error_report": {"zh": "成员 {0} 的回合报错结束，没有交付 {1}；{2} 已提醒过它，它仍停在 error。终端最后一行：「{3}」",
                             "en": "Member {0}'s turn ended with an error and {1} is undelivered; it was nudged at {2} and is still in error. Last terminal line: \"{3}\""},
    "error_for": {"zh": "error {0} 分钟", "en": "error {0} min"},
    "scribe": {"zh": '场记', "en": 'Scribe'},
    "waiting_since": {"zh": '从 #{0}（{1}）起', "en": 'Since #{0} ({1})'},
    "wait_link": {"zh": '{0}，{1} 等 {2}', "en": '{0}, {1} has been waiting for {2}'},
    "cycle": {"zh": '回到 {0}，形成循环', "en": 'Back to {0}, forming a cycle'},
    "source": {"zh": '源头是 {0}', "en": 'The chain starts with {0}'},
    "chain_sep": {"zh": '；', "en": '. '},
    "period": {"zh": '。', "en": '.'},
    "missed": {"zh": '没点你的名', "en": 'did not mention you'},
    "unseen": {"zh": '你还未读', "en": 'remain unread'},
    "pending_posts": {
        "zh": '{0} {1}。从 {2} 起仍在等你处理。',
        "en": 'Posts {0} {1}. They have needed your attention since {2}.',
    },
    "unread_wake": {
        "zh": '@conductor 有 {0} 条点名你的帖子（{1}）从 {2} 起没读，你的终端状态是 {3}，期间没有运行过 ens 命令。请先运行 ens read。',
        "en": '@conductor {0} posts that mention you ({1}) have gone unread since {2}. Your terminal is {3} and you have run no ens command in that time. Run ens read now.',
    },
    "unread_wake_swarm": {
        "zh": '@conductor 有 {0} 条点名你的帖子（{1}）从 {2} 起没读。你在带 agy swarm，终端状态是 {3}，期间没有运行过 ens 命令。请在这一轮结束后先运行 ens read。',
        "en": '@conductor {0} posts that mention you ({1}) have gone unread since {2}. You are coordinating an agy swarm, your terminal is {3} and you have run no ens command in that time. Run ens read when this round ends.',
    },
    "unread_user": {
        "zh": '指挥有 {0} 条点名没读，最早从 {1} 起（{2}）。{3} 已经唤醒过一次，指挥还是没有动静。',
        "en": 'The conductor has not read {0} mentions, the oldest since {1} ({2}). It was woken at {3} and still shows no activity.',
    },
    "escalate": {
        "zh": '{0}，{1} 经提醒仍未回复，hc 状态为 {2}。请检查配额或权限对话框。',
        "en": '{0}, {1} has not responded, even after a reminder. Its hc status is {2}. Check for quota limits or a permission prompt.',
    },
    "reminder": {"zh": '{0}一直在等你回复，请看这条点名。', "en": '{0}, your reply has been pending. Please check the mention.'},
    "progress": {"zh": '{0} 读到 #{1}，最后发帖 #{2}', "en": '{0} read through #{1}, last posted at #{2}'},
    "none": {"zh": '无', "en": 'none'},
    "more_entries": {"zh": '{0}另有 {1} 项', "en": '{0}and {1} more'},
    "stalled": {"zh": '{0}无人继续。{1}。任务：{2}。', "en": '{0}, nobody has continued. {1}. Tasks: {2}.'},
    "ensemble_missing": {"zh": '没有编号为 {0} 的合奏（在 {1} 下没找到）', "en": 'No ensemble with ID {0} in {1}.'},
    "not_attached": {
        "zh": '当前终端 {0} 不在任何进行中的合奏里。先运行 ens new "<标题>"，或用 -e <编号> 指定',
        "en": 'Terminal {0} has no active ensemble. Run ens new "<title>" or specify -e <ID>.',
    },
    "need_id": {
        "zh": '不知道是哪一场合奏：当前不在 hc 终端里（没有 HC_TERMINAL_ID）。用 -e <编号> 指定',
        "en": 'No hc terminal detected (HC_TERMINAL_ID is missing). Specify -e <ID>.',
    },
    "wait_outside": {
        "zh": 'ens wait 要在合奏成员的终端里运行（旁观者用 --done）',
        "en": 'Run ens wait in a member terminal. Observers can use --done.',
    },
    "no_more": {"zh": '合奏已结束，没有新的点名', "en": 'The ensemble has ended. No new mentions.'},
    "no_new": {"zh": '没有新的点名', "en": 'No new mentions.'},
    "closing": {"zh": '#{0} conductor：{1}', "en": '#{0} conductor: {1}'},
    "wait_ended": {"zh": '合奏已结束', "en": 'Ensemble ended'},
    "no_closing": {"zh": '指挥还没有发收尾帖', "en": 'The conductor has not posted a closing message yet.'},
    "git_unavailable": {"zh": '无法在 {0} 运行 git：{1}', "en": 'Cannot run git in {0}: {1}'},
    "git_failed": {"zh": 'git {0} 失败：{1}', "en": 'git {0} failed: {1}'},
    "detached": {
        "zh": '指挥处于 detached HEAD，先切换到要合入的基准分支',
        "en": 'The conductor has a detached HEAD. Check out the target branch first.',
    },
    "workspace_failure": {"zh": '操作工作区失败：{0}', "en": 'Worktree operation failed: {0}'},
    "wrong_branch": {"zh": '{0} 没有检出 {1}，请先切回该分支', "en": '{0} is not on {1}. Check out that branch first.'},
    "protected": {
        "zh": '{0} 有未提交的改动。请先提交，再用 ens land 合入；确定要丢弃才用 --force',
        "en": '{0} has uncommitted changes. Commit them, then run ens land. Use --force only to discard the changes.',
    },
    "unmerged_commits": {
        "zh": '{0} 上有没合入 {1} 的提交：{2}。请先用 ens land 合入；确定要丢弃才用 --force',
        "en": '{0} has commits not merged into {1}: {2}. Run ens land first. Use --force only to discard them.',
    },
    "check_failed": {"zh": '检查失败（退出码 {0}）：{1}', "en": 'Check exited with code {0}: {1}'},
    "git_state": {"zh": '{0}（{1} {2}，{3}）', "en": '{0} ({1} {2}, {3})'},
    "dirty": {"zh": '有未提交改动', "en": 'uncommitted changes'},
    "clean": {"zh": '干净', "en": 'clean'},
    "preflight": {"zh": '合入前确认', "en": 'pre-merge checks'},
    "verify_advice": {
        "zh": '请确认指挥检出 {0}，成员在自己的分支提交后重试 ens land',
        "en": 'Check out {0} in the conductor’s directory, commit the member’s changes, and retry ens land.',
    },
    "base_wrong": {"zh": '指挥当前没有检出基准分支 {0}', "en": 'The conductor does not have the base branch {0} checked out.'},
    "member_dirty": {"zh": '成员有未提交的改动', "en": 'The member has uncommitted changes.'},
    "nothing_to_merge": {"zh": '成员没有尚未合入的新提交', "en": 'The member has no new commits to merge.'},
    "rebase": {"zh": '变基', "en": 'rebase'},
    "conflict_advice": {
        "zh": '请在成员工作区处理冲突并完成变基，再重试 ens land',
        "en": 'Resolve conflicts in the member’s worktree, finish the rebase, then retry ens land.',
    },
    "rebasing": {"zh": '已有变基正在进行，请先处理', "en": 'A rebase is already in progress. Finish it first.'},
    "aborted": {
        "zh": '变基冲突或中断，已中止并恢复原状。{0}',
        "en": 'Rebase interrupted or conflicted. Aborted and restored the original state. {0}',
    },
    "no_commits": {
        "zh": '变基后没有新提交，改动已在基准分支上',
        "en": 'Nothing left after rebasing. The changes are already on the base branch.',
    },
    "before_check": {"zh": '合入前检查', "en": 'checks before merging'},
    "fix_advice": {
        "zh": '请在成员工作区修复并提交后重试 ens land',
        "en": 'Fix and commit the changes in the member’s worktree, then retry ens land.',
    },
    "member_changed": {"zh": '检查期间成员工作区有变化', "en": 'The member’s worktree changed during checks.'},
    "merge": {"zh": '快进合入', "en": 'fast-forward merge'},
    "base_advice": {
        "zh": '请检查指挥的 {0} 分支和工作目录，处理本地改动后重试 ens land',
        "en": 'Check the conductor’s {0} branch and working directory. Resolve local changes before retrying ens land.',
    },
    "base_changed": {"zh": '检查期间基准分支发生变化', "en": 'The base branch changed during checks.'},
    "after_check": {"zh": '合入后检查', "en": 'checks after merging'},
    "merged_advice": {
        "zh": '{0} 已快进到 {1}，未回退。请在指挥目录修复后重新运行检查',
        "en": '{0} advanced to {1}. The merge remains in place. Fix the issue and rerun checks in the conductor’s directory.',
    },
    "skipped": {"zh": '没有跑检查', "en": 'skipped'},
    "land_merged": {
        "zh": '{0} 已合入 `{1}`，提交 {2}。合入前：{3}。合入后：{4}。',
        "en": 'Merged {0} into `{1}` at {2}. Before merging: {3}. After merging: {4}.',
    },
    "land_stopped": {
        "zh": '{0} 未合入 `{1}`，目标提交 {2}。合入前：{3}。合入后：{4}。',
        "en": 'Merge of {0} into `{1}` stopped at target {2}. Before merging: {3}. After merging: {4}.',
    },
    "land_merged_at": {
        "zh": '{0} 到 {3} 为止的提交已合入 `{1}`，提交 {2}；成员接着做剩下的。在临时工作区里变基和检查，成员工作区没动。合入前：{4}。合入后：{5}。',
        "en": 'Merged {0} up to {3} into `{1}` at {2}; the member continues with the rest. Rebased and checked in a temporary worktree; the member’s worktree was not touched. Before merging: {4}. After merging: {5}.',
    },
    "land_stopped_at": {
        "zh": '{0} 到 {3} 为止的提交未合入 `{1}`，目标提交 {2}。在临时工作区里变基和检查，成员工作区没动。合入前：{4}。合入后：{5}。',
        "en": 'Merge of {0} up to {3} into `{1}` stopped at target {2}. Rebased and checked in a temporary worktree; the member’s worktree was not touched. Before merging: {4}. After merging: {5}.',
    },
    "land_retried": {
        "zh": '（成员工作区在第一次检查期间有变化，所以改在临时工作区合入第一次检查过的提交，检查跑了两遍。）',
        "en": ' (The member’s worktree changed during the first check, so the commit from that check was landed from a temporary worktree and the check ran again.)',
    },
    "land_at_unknown": {
        "zh": '{0} 不是 {1} 分支上的提交。用 git log 看成员分支上的提交号。',
        "en": '{0} is not a commit on branch {1}. Use git log to see the commits on the member’s branch.',
    },
    "scratch_changed": {"zh": '检查期间临时工作区有变化：检查命令改了被检查的提交', "en": 'The temporary worktree changed during checks: the check command changed the commit under test.'},
    "commit_arg": {"zh": '提交', "en": 'COMMIT'},
    "land_queue_summary": {"zh": '排队合入：{1} 位里合入了 {0} 位', "en": 'Landing queue: {0} of {1} landed'},
    "land_queue_landed": {"zh": '  {0}：已合入，提交 {1}', "en": '  {0}: landed at {1}'},
    "land_queue_skipped": {"zh": '  {0}：跳过，{1}；已点名让它变基', "en": '  {0}: skipped, {1}; told to rebase'},
    "land_queue_after_failed": {
        "zh": '  {0}：已合入（{1}），但合入后的检查失败；基准分支已前进，后面的不再合入',
        "en": '  {0}: merged ({1}) but the check after merging failed; the base moved, so the rest were not landed',
    },
    "land_queue_not_tried": {"zh": '  {0}：没有合入（前面有一位合入后检查失败）', "en": '  {0}: not landed (an earlier check after merging failed)'},
    "land_queue_repeat": {"zh": '同一位成员写了两次', "en": 'A member is named twice.'},
    "land_queue_at": {"zh": '--at 只能和一位成员一起用', "en": '--at works with one member only.'},
    "land_at_help": {
        "zh": '合入成员分支上到这个提交为止的部分，在临时工作区里做，成员可以接着干活。默认取成员最近一条 checkpoint 或 done 帖里写的提交',
        "en": 'Land the member’s branch up to this commit, working in a temporary worktree so the member can keep working. Default: the commit named in the member’s latest checkpoint or done post',
    },
    "status_landed_at": {
        "zh": '{0} 到 {1} 为止的提交已合入 {2}（#{3}），它接着做剩下的；它的分支还没变基到这次合入之后',
        "en": '{0}: commits up to {1} are in {2} (#{3}) and it continues with the rest; its branch has not been rebased onto that landing yet',
    },
    "land_check_exit": {"zh": '检查命令退出码 {0}', "en": 'check command exit code {0}'},
    "land_check_failed_exit": {"zh": '检查命令失败，退出码 {0}', "en": 'check command failed with exit code {0}'},
    "land_check_not_run": {"zh": '尚未运行', "en": 'did not run'},
    "land_check_identical": {"zh": '没有再跑，合入后的树和检查过的树相同（{0}）', "en": 'not rerun, the merged tree is the tree that was checked ({0})'},
    "land_twice_help": {
        "zh": '合入后一定再跑一次检查。默认只在检查期间基准分支前进过时才跑，因为否则合入后的树和检查过的相同',
        "en": 'Always run the check again after merging. By default it runs only when the base branch moved during the check, because otherwise the merged tree is the tree that was checked',
    },
    "land_check_start_failed": {"zh": '未能启动检查命令', "en": 'could not start the check command'},
    "land_check_interrupted": {"zh": '检查命令中断', "en": 'check command interrupted'},
    "land_failed": {
        "zh": '停在{0}：{1}\n成员：{2}\n指挥：{3}\n{4}',
        "en": 'Stopped during {0}: {1}\nMember: {2}\nConductor: {3}\n{4}',
    },
    "lang_help": {
        "zh": '本场合奏使用的语言，默认按 ENSEMBLE_LANG、LC_ALL、LANG 依次选择',
        "en": 'Language for this ensemble (default: ENSEMBLE_LANG, then LC_ALL, then LANG)',
    },
    "post_ref": {"zh": '#{0}（{1}）', "en": '#{0} ({1})'},
    "git_error": {"zh": '{0}（{1}）', "en": '{0} ({1})'},
    "seconds_arg": {"zh": '秒', "en": 'SECONDS'},
    # 上下文用量、换人、摘要（context.py、handoff.py）
    "context": {"zh": '上下文', "en": 'Context'},
    "ctx_cell": {"zh": '{0} {1}次', "en": '{0} {1} calls'},
    "ctx_cell_pct": {"zh": '{0} {1}% {2}次', "en": '{0} {1}% {2} calls'},
    "ctx_compacted": {"zh": ' 压缩{0}次', "en": ' {0} compactions'},
    "tokens_arg": {"zh": 'TOKEN数', "en": 'TOKENS'},
    "stats_help": {
        "zh": '按程序和模型、按对话长度分档，列出交付次数和打回率（读状态根目录下的 context-stats.jsonl，只是参考）',
        "en": 'List deliveries and return rates by program, model and conversation length (reads context-stats.jsonl in the state root; for reference only)',
    },
    "stats_bin_help": {"zh": '每一档的宽度，默认 100000', "en": 'Width of each length bucket (default 100000)'},
    "limits_help": {
        "zh": '列出每种程序和模型现在的两道提醒线、来源和最后一次变化的时间',
        "en": 'List the two reminder lines for each program and model, where they come from, and when each last changed',
    },
    "stats_empty": {
        "zh": '还没有交付记录。指挥每次 ens accept 或 ens return 一个成员交付的任务时会记一条到 {0}；有了一些记录再来看。',
        "en": 'No delivery records yet. Each time the conductor runs ens accept or ens return on a task a member delivered, one line is added to {0}. Check again after a few.',
    },
    "stats_intro": {
        "zh": '共 {0} 条交付记录（{1}）。只记程序、模型、强度、成员交付那一刻的对话长度和结果，不含任务标题或任何正文。',
        "en": '{0} delivery records ({1}). Each holds only the program, model, effort, the conversation length when the member delivered, and the outcome; no task titles or text.',
    },
    "stats_caveat": {
        "zh": '打回率受任务难易、说明写得清不清楚、验收标准宽严等很多因素影响，只是参考，不能当成「对话长了所以做得差」的证据。',
        "en": 'The return rate depends on how hard the task was, how clear the brief was, how strict the acceptance was and much else. It is for reference only and is not evidence that a long conversation caused the returns.',
    },
    "stats_col_len": {"zh": '对话长度', "en": 'Length'},
    "stats_col_n": {"zh": '交付', "en": 'Deliveries'},
    "stats_col_returned": {"zh": '打回', "en": 'Returned'},
    "stats_col_rate": {"zh": '打回率', "en": 'Return rate'},
    "stats_too_few": {"zh": '样本太少（不足 {0} 次）', "en": 'too few samples (under {0})'},
    "stats_advice_head": {"zh": '建议（ens 不会自己改线）：', "en": 'Suggestions (ens never changes a line by itself):'},
    "stats_advice_now": {"zh": '现在的第一道线是 {0}', "en": 'the first line is now {0}'},
    "stats_advice_unknown": {"zh": '现在读不到窗口，没有第一道线', "en": 'the window is unknown, so there is no first line now'},
    "stats_advice": {
        "zh": '- {0} {1}：{2} 以上一档的打回率是 {3}%（{4} 次），比它短的各档合起来是 {5}%（{6} 次）；{7}。可以考虑把第一道线设到 {2}。'
              '这只是建议：请指挥先用 ens ask 问用户，用户同意后再在 context-limits.json 里加 "{8}": {9}。',
        "en": '- {0} {1}: the bucket starting at {2} was returned {3}% of the time ({4} deliveries), against {5}% ({6}) for all shorter buckets together; {7}. '
              'Consider setting the first line to {2}. This is only a suggestion: the conductor should first ask the user with ens ask, '
              'and only with their agreement add "{8}": {9} to context-limits.json.',
    },
    "limits_intro": {
        "zh": '对话长到哪里，ens 提醒指挥换人：两道线。第一道线越过后，等成员发 [done] 或 [checkpoint] 再提醒；第二道线（再往上程序会自动压缩）越过就提醒。'
              '查找顺序：环境变量 ENSEMBLE_CONTEXT_LIMIT > 状态目录下的 context-limits.json（你自己设的）> 内置基础值。ens 不会自己改线。',
        "en": 'Where ens reminds the conductor to replace a member as the conversation grows: two lines. After the first line is crossed the reminder waits for the member\'s '
              '[done] or [checkpoint]; the second line (beyond it the program compacts by itself) reminds at once. '
              'Lookup order: environment variable ENSEMBLE_CONTEXT_LIMIT > context-limits.json in the state directory (yours) > built-in base values. ens never changes a line by itself.',
    },
    "limits_h_seen": {"zh": '现在生效的线（投递进程量过的程序和模型）：', "en": 'Lines in effect (programs and models the delivery process has measured):'},
    "limits_none_seen": {"zh": '  还没有记录：投递进程第一次量成员的对话长度时记下。', "en": '  Nothing yet: recorded the first time the delivery process measures a member.'},
    "limits_h_user": {"zh": '你自己设的（{0}）：', "en": 'Set by you ({0}):'},
    "limits_none_user": {"zh": '  没有。', "en": '  None.'},
    "limits_user_env": {"zh": '环境变量 ENSEMBLE_CONTEXT_LIMIT={0}（所有程序，只设第一道线）', "en": 'environment variable ENSEMBLE_CONTEXT_LIMIT={0} (all programs, first line only)'},
    "limits_invalid": {"zh": '  （写法不对，被忽略）', "en": '  (invalid, ignored)'},
    "limits_h_base": {"zh": '内置基础值（都来自社区经验，没有官方阈值，也没经过我们自己实测）：', "en": 'Built-in base values (all from community experience; no official threshold, none measured by us):'},
    "limits_col_key": {"zh": '程序:模型', "en": 'Program:model'},
    "limits_col_row": {"zh": '程序', "en": 'Program'},
    "limits_col_first": {"zh": '第一道线', "en": 'First line'},
    "limits_col_second": {"zh": '第二道线', "en": 'Second line'},
    "limits_col_source": {"zh": '来源', "en": 'Source'},
    "limits_col_since": {"zh": '最后一次变化', "en": 'Last changed'},
    "limits_col_reliability": {"zh": '可靠程度', "en": 'Reliability'},
    "limit_row_claude": {"zh": 'claude，窗口 1M 的模型', "en": 'claude, 1M-window models'},
    "limit_row_claude-small": {"zh": 'claude，窗口小于 1M 的模型', "en": 'claude, smaller windows'},
    "limit_row_codex": {"zh": 'codex', "en": 'codex'},
    "limit_row_agy": {"zh": 'agy', "en": 'agy'},
    "limit_row_grok": {"zh": 'grok', "en": 'grok'},
    "limit_row_other": {"zh": 'pi 和其他程序', "en": 'pi and other programs'},
    "limit_rel_claude": {"zh": '低到中', "en": 'low to medium'},
    "limit_rel_claude-small": {"zh": '低（没有专门依据）', "en": 'low (no specific basis)'},
    "limit_rel_codex": {"zh": '低到中', "en": 'low to medium'},
    "limit_rel_agy": {"zh": '低（只有一处报告）', "en": 'low (one report)'},
    "limit_rel_grok": {"zh": '很低（通用比例）', "en": 'very low (generic ratio)'},
    "limit_rel_other": {"zh": '没有数据（通用比例）', "en": 'no data (generic ratio)'},
    "limits_foot": {
        "zh": '依据和来源链接见 docs/design.zh-CN.md。想按自己的交付记录调整：ens stats。',
        "en": 'Sources and links are in docs/design.md. To tune the lines with your own delivery records: ens stats.',
    },
    "ctx_share": {"zh": '占窗口的 {0}%，', "en": '{0}% of its window, '},
    "ctx_basis": {
        "zh": '这条线是 {0}，来源：{1}。{2}',
        "en": 'This line is {0}. Source: {1}. {2}',
    },
    "ctx_basis_default": {
        "zh": '基础值是社区经验，不是实测：对话长不一定做得差，但越长越容易被旧内容干扰。'
              '想按自己的数据调整，看 `ens limits` 和 `ens stats`，再改状态目录下的 context-limits.json。',
        "en": 'The base value comes from community experience, not from measurement: a long conversation does not always do worse, '
              'but the longer it gets, the more old content can interfere. To tune it with your own data, '
              'see `ens limits` and `ens stats`, then edit context-limits.json in the state directory.',
    },
    "limit_off": {"zh": '关闭', "en": 'off'},
    "limit_ratio": {"zh": '窗口的 {0}%', "en": '{0}% of the window'},
    "limit_cap": {"zh": '（最多 {0}）', "en": ' (at most {0})'},
    "limit_abs_cap": {"zh": '（最多到窗口的 {0}%）', "en": ' (at most {0}% of the window)'},
    "limit_src_base": {"zh": '基础值，来自社区经验', "en": 'base value, from community experience'},
    "limit_src_file": {"zh": '你在 context-limits.json 里设的', "en": 'set by you in context-limits.json'},
    "limit_src_env": {"zh": '环境变量 ENSEMBLE_CONTEXT_LIMIT', "en": 'environment variable ENSEMBLE_CONTEXT_LIMIT'},
    "limits_changed": {
        "zh": '{0} 的提醒线变了：第一道线 {1} → {3}，第二道线 {2} → {4}。原因：{5}。ens 不会自己改线；请把这个变化告诉用户。',
        "en": 'The reminder lines for {0} changed: first line {1} → {3}, second line {2} → {4}. Reason: {5}. ens never changes lines by itself; '
              'please tell the user about this change.',
    },
    "limits_why_env": {"zh": '环境变量 ENSEMBLE_CONTEXT_LIMIT 的设置变了', "en": 'the environment variable ENSEMBLE_CONTEXT_LIMIT changed'},
    "limits_why_file": {"zh": 'context-limits.json 里这一项变了', "en": 'the entry in context-limits.json changed'},
    "limits_why_dropped": {"zh": '自己设的值取消了，回到内置基础值', "en": 'your own setting was removed, so the built-in base value applies again'},
    "limits_why_upgrade": {"zh": 'ens 升级后内置基础值变了', "en": 'the built-in base value changed after an ens upgrade'},
    "ctx_reminder": {
        "zh": '{0} 的对话已有约 {1} token（{2}{3} 次模型调用，压缩过 {4} 次），超过了 {5}。现在是任务边界（{0} 刚报告了任务 {6}）。两条出路：'
              '1. 验收这一项之后换人：`ens rotate {0}`，它先写一份交接说明，新成员带着交接说明接手；'
              '2. 让它继续，什么都不用做，它的对话回到 {5} 以下之前这条提醒不会再发。{7}',
        "en": '{0}’s conversation now holds about {1} tokens ({2}{3} model calls, compacted {4} times), over {5}. '
              'This is a task boundary ({0} just reported task {6}). Two options: '
              '1. After you settle this one, replace it with `ens rotate {0}`. It writes a handoff note first, '
              'and the new member starts from that note. '
              '2. Let it continue and do nothing. No further reminder is sent until its conversation drops back under {5}. {7}',
    },
    "ctx_reminder_task": {
        "zh": '{0} 的对话已有约 {1} token（{2}{3} 次模型调用，压缩过 {4} 次），超过了 {5}。现在是任务边界（{0} 刚领到新任务 {6}，'
              '前面任务的内容都还在它的对话里）。两条出路：'
              '1. 让新任务从干净的对话开始：`ens rotate {0}`，它先写一份交接说明，新成员带着交接说明接手 {6}；'
              '2. 让它继续，什么都不用做，它的对话回到 {5} 以下之前这条提醒不会再发。{7}',
        "en": '{0}’s conversation now holds about {1} tokens ({2}{3} model calls, compacted {4} times), over {5}. '
              'This is a task boundary ({0} was just given task {6}; its earlier tasks are all still in its conversation). '
              'Two options: 1. Start the new task from a fresh conversation with `ens rotate {0}`. It writes a handoff '
              'note first, and the new member takes over {6} from that note. '
              '2. Let it continue and do nothing. No further reminder is sent until its conversation drops back under {5}. {7}',
    },
    "ctx_reminder2": {
        "zh": '{0} 的对话已有约 {1} token（{2}{3} 次模型调用，压缩过 {4} 次），超过了第二道线 {5}。'
              '窗口快用满时这个程序会自动压缩，压缩会丢细节。建议现在就让它写交接说明换人：`ens rotate {0}`（它现在的任务 {6}）。'
              '不换的话，它的对话回到 {5} 以下之前这条提醒不会再发。{7}',
        "en": '{0}’s conversation now holds about {1} tokens ({2}{3} model calls, compacted {4} times), over the second line, {5}. '
              'When the window is nearly full the program compacts the conversation by itself, and compaction loses detail. '
              'Replace it now: `ens rotate {0}` makes it write a handoff note first (its current task: {6}). '
              'If you do not, no further reminder is sent until its conversation drops back under {5}. {7}',
    },
    "rotate_help": {
        "zh": '用一份交接说明把一位成员换成同名的新成员（第一次运行请它写交接说明，收到后再运行一次）',
        "en": 'Replace a member with a fresh one of the same name using a handoff note (the first run asks for the note, the second run swaps)',
    },
    "repeat_task": {"zh": "。请再次带上 --task {0} 和新任务说明。", "en": " Include --task {0} and any new brief again."},
    "rotate_task": {"zh": "在启动新成员时指定一项 open 任务，省略则沿用原任务", "en": "Assign an open task on the run that starts the replacement (default: keep the current task)"},
    "rotate_brief": {"zh": "新任务说明，默认用任务标题，写 - 从标准输入读", "en": "New task brief (defaults to its title). Use - to read from stdin."},
    "brief_needs_task": {"zh": "请用 --task E-n 指定新任务再给说明", "en": "Specify --task E-n when giving a new brief."},
    "rotate_agent": {"zh": '新成员用的程序，省略则沿用', "en": 'Program for the new member (default: unchanged)'},
    "rotate_model": {"zh": '新成员的模型，省略则沿用（换程序时不沿用）', "en": 'Model for the new member (default: unchanged, except when the program changes)'},
    "rotate_effort": {"zh": '新成员的思考强度，省略则沿用（换程序时不沿用）', "en": 'Effort for the new member (default: unchanged, except when the program changes)'},
    "rotate_no_note": {
        "zh": '不等交接说明，用在旧成员已经卡死的时候；新成员只拿任务说明和看板',
        "en": 'Do not wait for a handoff note, for a member that is stuck; the new member gets only the brief and the board',
    },
    "recap_help": {
        "zh": '打印一份摘要，让新开的或被压缩过的指挥对话能接着干（只读状态目录，不调模型）',
        "en": 'Print a summary that lets a new or compacted conductor conversation carry on (reads the state directory only, no model call)',
    },
    "show_help": {
        "zh": '按编号打印看板上的帖子全文，或一个任务的状态、负责人、任务说明和之后的帖子；不改已读位置',
        "en": 'Print board posts in full by number, or a task\u2019s state, owner, brief and later posts, without moving the read position',
    },
    "show_targets_help": {
        "zh": '帖子编号（可带 #）或任务编号 E-n，可写多个',
        "en": 'Post number (a leading # is fine) or task E-n; several allowed',
    },
    "show_bad_ref": {
        "zh": '{0} 不是帖子编号或任务编号。写 12、#12 或 E-3。',
        "en": '{0} is not a post number or task ID. Use 12, #12 or E-3.',
    },
    "no_post": {"zh": '看板上没有 #{0}（最新是 #{1}）', "en": 'There is no post #{0} (the board is at #{1}).'},
    "show_task_head": {"zh": '{0} | 状态 {1} | 负责人 {2} | {3}', "en": '{0} | state {1} | owner {2} | {3}'},
    "show_task_later": {"zh": '之后的帖子：', "en": 'Later posts:'},
    "show_task_no_later": {"zh": '之后没有帖子。', "en": 'No later posts.'},
    "read_task_help": {
        "zh": '只打印属于这个任务的帖子，不改已读位置',
        "en": 'Print only the posts of this task, without moving the read position',
    },
    "read_accept_hint": {
        "zh": '{0} 已交付。验收：ens accept {0}；打回：ens return {0} "原因"',
        "en": '{0} was delivered. To accept: ens accept {0}. To send it back: ens return {0} "reason".',
    },
    "end_members": {
        "zh": '还有成员在场：{0}。先用 ens dismiss 让它们离场，或用 ens end --dismiss-all 一步让全部成员离场再结束',
        "en": 'Members are still present: {0}. Dismiss them with ens dismiss first, or use ens end --dismiss-all to dismiss all of them and end.',
    },
    "dismiss_all_help": {
        "zh": '让全部在场成员离场，再结束合奏',
        "en": 'Dismiss every member that is still present, then end the ensemble',
    },
    "ensemble_ended": {
        "zh": '合奏 {0} 已结束，不能再发帖',
        "en": 'Ensemble {0} has ended. Posting is closed.',
    },
    "rotate_action": {"zh": '给成员换人', "en": 'rotate members'},
    "read_more_task": {
        "zh": '还有 {0} 条没打印，接着读用 ens read --task {1} --since {2}。',
        "en": 'Remaining posts: {0}. Continue with ens read --task {1} --since {2}.',
    },
    "no_task_posts": {"zh": '看板上没有属于 {0} 的帖子', "en": 'No posts on the board belong to {0}.'},
    "rotate_conductor": {"zh": '指挥不能换人', "en": 'The conductor cannot be rotated.'},
    "rotate_no_task": {
        "zh": '{0} 名下没有任务，没有可交接的内容；想让它离场请用 ens dismiss',
        "en": '{0} has no task to hand over. Use ens dismiss to remove it.',
    },
    "rotate_failed": {
        "zh": '旧成员 {0} 已结束，但新成员没启动起来：{1}。交接说明还在看板上，排除原因后再运行一次 ens rotate',
        "en": 'The old {0} has ended but the new member did not start: {1}. The handoff note is still on the board. Fix the cause and run ens rotate again.',
    },
    "handoff_asked": {
        "zh": '已请 {0} 写交接说明（看板 #{1}），收到后再运行一次 ens rotate {0}',
        "en": 'Asked {0} for a handoff note (board #{1}). Run ens rotate {0} again once it arrives.',
    },
    "handoff_waiting": {
        "zh": '还没收到 {0} 的交接说明（请求在看板 #{1}）。收到后再运行一次 ens rotate {0}；它卡死了就加 --no-note',
        "en": 'No handoff note from {0} yet (requested in board #{1}). Run ens rotate {0} again once it arrives, or add --no-note if it is stuck.',
    },
    "rotate_note": {"zh": '{0} 换人：{1} → {2}；交接说明 {3}', "en": '{0} rotated: {1} -> {2}; handoff note {3}'},
    "rotated": {
        "zh": '{0} 已换成新成员（{2}），终端 {1}。旧成员的对话随它的终端一起结束，工作目录原样交给了新成员。',
        "en": '{0} is now a new member ({2}) in terminal {1}. The old conversation ended with its terminal and the working directory was passed on as is.',
    },
    "recap_title": {
        "zh": '合奏「{0}」{2}，编号 {1}，目录 {3}，开始于 {4}',
        "en": 'Ensemble “{0}”{2}, ID {1}, directory {3}, started {4}',
    },
    "recap_cursor": {
        "zh": '看板最新 #{0}，指挥读到 #{1}（之后的帖子用 ens read 读）',
        "en": 'Board is at #{0}; the conductor has read up to #{1} (use ens read for the rest).',
    },
    "recap_answered": {"zh": '用户答过的问题（{0} 个）：', "en": 'Questions the user has answered ({0}):'},
    "recap_options": {"zh": '      选项：{0}', "en": '      Options: {0}'},
    "recap_answer": {"zh": '      用户答：“{0}”', "en": '      User’s answer: “{0}”'},
    "recap_none": {"zh": '  （没有）', "en": '  (none)'},
    "recap_tasks": {"zh": '任务（{0} 个）：', "en": 'Tasks ({0}):'},
    "recap_task": {"zh": '  {0}  {1}  负责人 {2}  {3}', "en": '  {0}  {1}  owner {2}  {3}'},
    "recap_scope_post": {"zh": '当前范围（看板 #{0}）', "en": 'Current scope (board post #{0})'},
    "recap_scope_initial": {"zh": '当前范围（开场时记录）', "en": 'Current scope (recorded at creation)'},
    "recap_scope": {"zh": '当前范围', "en": 'Current scope'},
    "recap_scope_missing": {"zh": '尚无完整的范围记录。', "en": 'No complete scope was recorded.'},
    "recap_reported": {"zh": '等指挥验收的任务（{0} 个）', "en": 'Tasks awaiting conductor review ({0})'},
    "recap_reported_task": {"zh": '  {0}  负责人 {1}  报告 {2}  {3}', "en": '  {0}  owner {1}  report {2}  {3}'},
    "recap_mentions": {
        "zh": '各人在上次发帖后收到的点名',
        "en": 'Mentions received since each person last posted',
    },
    "recap_members": {
        "zh": '在场成员最近留下的工作记录（来自成员帖子）',
        "en": 'Latest work saved by present members (from member posts)',
    },
    "recap_historical": {"zh": '过往工作记录 {0}', "en": 'Historical work record {0}'},
    "recap_landings": {"zh": 'ens land 记录的最近一次合入尝试（按成员和任务）',
                      "en": 'Latest attempts recorded by ens land (per member and task)'},
    "recap_land": {
        "zh": '  #{0} {1}  任务 {2}  {3}  {4}。合入前：{5}。合入后：{6}。',
        "en": '  #{0} {1}  task {2}  {3}  {4}. Before merging: {5}. After merging: {6}.',
    },
    "recap_land_merged": {"zh": '已合入', "en": 'merged'},
    "recap_land_stopped": {"zh": '未合入', "en": 'merge stopped'},
    "recap_land_legacy": {"zh": '  旧记录 #{0} 只有帖子正文。', "en": '  Legacy record #{0} has only the board post text.'},
    "recap_member": {"zh": '  {0}（{1}）任务 {2}  {3}', "en": '  {0} ({1}) task {2}  {3}'},
    "recap_no_report": {"zh": '还没有工作记录', "en": 'no work record yet'},
    "recap_pending": {"zh": '还没答的问题（{0} 个）：', "en": 'Questions still waiting for an answer ({0}):'},
    "recap_next": {
        "zh": '细节：ens status 看成员，ens tasks 看任务，ens read --since N 读看板，ens questions --all 看全部问答。',
        "en": 'For details: ens status for members, ens tasks for tasks, ens read --since N for the board, ens questions --all for every question and answer.',
    },
    # 用户说过的话和成果条目（memory.py）
    "said_help": {"zh": "记下或列出用户说过的话（记录、撤下仅指挥；--user 供看板使用）",
                  "en": "Record or list what the user said (recording and retiring are conductor only; --user is for the board)"},
    "said_quote": {"zh": "用户原话，照抄，可以写多条；写 - 时从标准输入每行读一条，行首可写 correction: 这样的类别；省略时列出全部条目",
                   "en": "The user's words, verbatim; several allowed. With -, read one entry per line from standard input, each optionally starting with a kind such as correction:. Omit to list every entry"},
    "said_kind_help": {"zh": "类别：instruction（一直有效的指示，默认）、correction（纠正）、preference（偏好）、decision（决定）",
                       "en": "Kind: instruction (stays in force, default), correction, preference or decision"},
    "said_retire_help": {"zh": "把第 N 条标为不再适用，原因写在引号里；条目留在历史中",
                         "en": "Mark entry N as no longer in force, with the reason in quotes; the entry stays in the history"},
    "said_user_help": {"zh": "以用户身份记录（看板用）", "en": "Record as the user (used by the board)"},
    "said_action": {"zh": "记录用户说过的话", "en": "record what the user said"},
    "said_empty": {"zh": "原话不能为空。", "en": "The quote cannot be empty."},
    "said_bad_kind": {"zh": "没有 {0} 这个类别，可选：{1}。", "en": "Unknown kind {0}. Choose one of: {1}."},
    "said_retire_why": {"zh": "请写明为什么不再适用：ens said --retire N \"<原因>\"",
                        "en": "Say why it no longer applies: ens said --retire N \"<why>\""},
    "said_missing": {"zh": "没有第 {0} 条。", "en": "There is no entry {0}."},
    "said_already_retired": {"zh": "第 {0} 条已经撤下。", "en": "Entry {0} is already retired."},
    "said_kind_instruction": {"zh": "指示", "en": "instruction"},
    "said_kind_correction": {"zh": "纠正", "en": "correction"},
    "said_kind_preference": {"zh": "偏好", "en": "preference"},
    "said_kind_decision": {"zh": "决定", "en": "decision"},
    "said_kind_request": {"zh": "要求", "en": "request"},
    "said_post": {"zh": "用户原话 #{0}（{1}）：「{2}」", "en": 'User said #{0} ({1}): "{2}"'},
    "said_retired_post": {"zh": "用户原话 #{0} 不再适用：「{1}」。原因：{2}", "en": 'User said #{0} no longer applies: "{1}". Why: {2}'},
    "said_recorded": {"zh": "已记下用户原话 #{0}（{1}）。", "en": "Recorded user said #{0} ({1})."},
    "said_recorded_post": {"zh": "场记已发到看板 #{0}{1}。", "en": "The scribe posted it as board post #{0}{1}."},
    "said_batched": {
        "zh": "{0} 会收到一条合并通知：60 秒内没有再记新条目时，场记把这段时间记下的指示和纠正合成一条发出。",
        "en": "{0} will get one combined notice: when no new entry comes for 60 seconds, the scribe sends the instructions and corrections recorded until then in one post.",
    },
    "said_quiet": {"zh": "按 --quiet 只记下，不通知任何人。", "en": "Recorded with --quiet: nobody is notified."},
    "said_notice_post": {"zh": "用户说过的话，新记下 {0} 条，请照做：\n{1}", "en": "What the user said, {0} new entries; follow them:\n{1}"},
    "said_notice_line": {"zh": "- #{0}（{1}）：「{2}」", "en": '- #{0} ({1}): "{2}"'},
    "said_quiet_help": {"zh": "只记下，不通知任何人（补记以前说过的话时用）", "en": "Record only and notify nobody (for backfilling what the user said earlier)"},
    "deliverable_history_help": {"zh": "同时列出之前的成果记录", "en": "Also list the earlier deliverable entries"},
    "said_user_retire": {"zh": "--user 只能用于记录，不能撤下条目。", "en": "Use --user only to record an entry, not to retire one."},
    "said_retired": {"zh": "第 {0} 条已撤下，留在历史中。", "en": "Retired entry {0}; it stays in the history."},
    "said_none": {"zh": "还没有记下用户说过的话。", "en": "Nothing the user said has been recorded yet."},
    "said_row": {"zh": "#{0} {1} {2}（{3}）：「{4}」", "en": '#{0} {1} {2} ({3}): "{4}"'},
    "said_row_answer": {"zh": "{0} 决定 {1}：{2} → 用户答：「{3}」", "en": '{0} decision {1}: {2} -> user answered: "{3}"'},
    "said_row_retired": {"zh": "  已撤下 {0}（{1}）：{2}", "en": "  retired {0} ({1}): {2}"},
    "said_in_force": {"zh": "在效（{0} 条）：", "en": "In force ({0}):"},
    "said_history": {"zh": "不再适用的（{0} 条）：", "en": "No longer in force ({0}):"},
    "said_status": {"zh": "用户原话在效 {0} 条（ens said 查看全部）：", "en": "User said, {0} in force (ens said lists all):"},
    "said_more_human": {"zh": "  还有 {0} 条更早的在效条目，运行 ens said 查看。", "en": "  {0} older entries in force: run ens said."},
    "deliverable_help": {"zh": "记下或显示成果在哪、怎么打开、现在什么状态（记录仅指挥）",
                         "en": "Record or show where the result is, how to open it and its state (recording is conductor only)"},
    "deliverable_where": {"zh": "成果在哪：路径、网址、分支或构建编号", "en": "Where the result is: path, URL, branch or build id"},
    "deliverable_open_help": {"zh": "用户怎么打开它", "en": "How the user opens it"},
    "deliverable_state_help": {"zh": "现在的状态，一句话", "en": "Its state, in one sentence"},
    "deliverable_action": {"zh": "记录成果", "en": "record the deliverable"},
    "deliverable_required": {"zh": "请同时给出位置、--open 和 --state，三项都不能为空。",
                             "en": "Give the location, --open and --state; none of them can be empty."},
    "deliverable_post": {"zh": "成果：{0}\n打开方式：{1}\n状态：{2}", "en": "Deliverable: {0}\nOpen: {1}\nState: {2}"},
    "deliverable_none": {"zh": "成果：还没有记录（指挥用 ens deliverable 记下）。",
                         "en": "Deliverable: not recorded yet (the conductor records it with ens deliverable)."},
    "deliverable_text": {"zh": "成果：{0}｜打开：{1}｜状态：{2}（{3} 由 {4} 记录）",
                         "en": "Deliverable: {0} | open: {1} | state: {2} (recorded {3} by {4})"},
    "deliverable_history": {"zh": "之前的记录（{0} 条），最近的在前：", "en": "Earlier entries ({0}), newest first:"},
}


# 只给 agent 看的文字，只写英文一份。其中随合奏语言变化的只有 language_rule 那一行。
AGENT_MESSAGES = {
    "model_back_notice": ("@{0} The connection to the model service has worked again since {1}. Your last turn ended in a model error and you have not done anything since. "
                          "Run ens read first, then continue with what you were doing."),
    "refresh_note_template": (
        "Write what ens cannot know, in a few lines, and pass it with --note \"...\" (or --note - and stdin), "
        "or pass --no-note if there is nothing to add:\n"
        "- Corrections or wishes the user stated that are not in the scope yet\n"
        "- Decisions still open, and who decides them\n"
        "- State of the deliverable: where it is, how to open or run it, what was last verified"
    ),
    # 指挥只做快速回答（用户 2026-12-18：「之后要让指挥只出快速回答，不要做深度研究，深度研究都交给成员做」）。
    # 同一句话放在指挥说明开头、两种第一条消息和接续摘要后面，场记的读文件提醒（conductor_reads.py）也照它写。
    "conductor_quick_rule": (
        "Answer quickly from what you already have: the board, ens commands, the user's words and members' posts. "
        "When an answer needs reading code or files, tracing behavior, comparing options or working out "
        "implementation details, give it to a member (`--role look` for read-only research) and tell the user who "
        "is finding out."
    ),
    "conduct_first_message": (
        "You are the conductor of ensemble {0}, which the user just started from its board. The user's goal, in their words:\n\n{1}\n\n"
        "Run `ens guide` and follow it. The done-when line is a placeholder and the left-out line says nothing: "
        "agree both with the user, then record them with `ens scope -e {0} --request … --done-when … --left-out …`. "
        "{2} The user sees this pane beside the board of {0}."
    ),
    "refresh_first_message": (
        "You are the conductor of ensemble {0} “{1}”, taking over from the previous conversation in this terminal. "
        "Run `ens guide`, then `ens status --carry-over -e {0}`, and continue the user's work from there. "
        "{2} The user sees this same pane and the board of {0}."
    ),
    "refresh_note_given": (
        "The previous conductor left a handoff note: {0}, written {1} before this shift ({2}); {3} board posts "
        "came after it. Read the whole file first: the carry-over summary shows only its first lines."
    ),
    "refresh_note_none": (
        "No handoff note was recorded by the previous conductor, so the carry-over summary and the board are all "
        "you have."
    ),
    "conductor_ctx_first": (
        "@conductor [context] Your own conversation holds about {0} tokens{1}, over your first line ({2}). "
        "Update your handoff note now, while there is still room to write it: the user's goal, each correction "
        "the user made, open decisions, the state of the deliverable. Write it as a file and record it with "
        "`ens handoff-note <path>`. {3} Then tell the user, in a sentence of its own, that a conductor shift change "
        "is due: they start it with the Shift change control on the board. Keep working meanwhile; ens does not "
        "change shifts by itself.{4}"
    ),
    "conductor_ctx_first_auto": (
        "@conductor [context] Your own conversation holds about {0} tokens{1}, over your first line ({2}). "
        "Update your handoff note now, while there is still room to write it: the user's goal, each correction "
        "the user made, open decisions, the state of the deliverable. Write it as a file and record it with "
        "`ens handoff-note <path>`. {3} Keep working meanwhile. Automatic shift change is on: at the hard line "
        "({4}) ens asks you once more for the note and then starts the next conductor conversation in this "
        "terminal by itself, at a moment when your turn is over."
    ),
    "conductor_ctx_hard": (
        "@conductor [context] Your own conversation holds about {0} tokens{1}, past the hard line ({2}). "
        "The board now shows the user a line asking for a shift change, with the control next to it. {3} "
        "If decisions or corrections came after your note, add them and run `ens handoff-note <path>` again now. "
        "A shift change does not wait for the note: without one, the next conversation starts from the summary "
        "ens builds from the board (`ens status --carry-over`). This is the last notice for this conversation."
    ),
    "conductor_ctx_auto": (
        "@conductor [context] Your own conversation holds about {0} tokens{1}, past the hard line ({2}). "
        "Automatic shift change is on: ens starts the next conductor conversation in this terminal by itself. {3} "
        "Within {4} minutes, update your handoff note (the user's goal, corrections, open decisions, what you were "
        "in the middle of) and run `ens handoff-note <path>`. Then start no new round: do not dispatch members or "
        "land work; bring what you are doing to a stopping point and end your turn. ens changes the shift when your "
        "turn is over and no ens command of yours is running, at the latest {5} minutes from now or at {6} tokens, "
        "and then without waiting for ens commands. Done posts, open questions and unread mentions carry over to "
        "the next shift. You need not tell the user: the board reports the shift change."
    ),
    "conductor_ctx_hard_again": (
        "@conductor [context] Your own conversation still holds about {0} tokens{1}, past the hard line for {2} "
        "minutes, and automatic shift change is off in this ensemble. Keep your handoff note current "
        "(`ens handoff-note <path>`) and tell the user again, in a sentence of its own, that a shift change is due "
        "(the Shift change control on the board). Next reminder in {3} minutes if nothing changes."
    ),
    "refresh_auto_why": (
        "This shift change was automatic: the previous conversation had reached {0}% of its window. Nobody asked "
        "the user; tell them in one sentence that you took over, then go on."
    ),
    "decided_head_note": "User decisions since the handoff note ({0}), oldest first, quoted:",
    "decided_head_shift": "There is no handoff note. User decisions since the last shift change ({0}), oldest first, quoted:",
    "decided_none": "none.",
    "decided_row_board": "- {0} {1} (answered on the board) “{2}”, the user answered: “{3}”",
    "decided_row_tickets": "- {0} {1} (answered in the ticket system) “{2}”, the user answered: “{3}”",
    "decided_row_clarify": "- {0} a clarifying reply to {1} in the ticket system: “{2}”",
    "decided_row_said": "- {0} the user's words {1} ({2}): “{3}”",
    "decided_older": "- … {0} earlier ones: `ens said` lists them.",
    "decided_note_stale": (
        "The handoff note was written before these decisions, so it may tell you to do what the user has since "
        "refused. Where the note and these decisions disagree, the decisions win; correct the note."
    ),
    "swarm_orphan_head": (
        "An agy swarm{0} (id {1}) was running in the previous conversation when this shift started, and that "
        "conversation was its coordinator. The coordinator is gone: its {2} members ({3}) are still RUNNING and "
        "wait for a coordinator that no longer exists, and this conversation cannot take that role. Its files are "
        "in {4}. Its last posts:"
    ),
    "swarm_orphan_tail": (
        "Tell the user in one sentence that the swarm lost its coordinator with the shift change, then carry its "
        "work on with ens members or ask the user with ens ask. Read board.jsonl in that folder for what it did."
    ),
    "autoshift_note_stale": (
        "@conductor [context] Your handoff note (last updated {0}) is older than these user decisions:\n{1}\n"
        "Update the note now so it agrees with them (in particular its next steps), then register it again with "
        "`ens handoff-note <path>`. The automatic shift change waits up to {2} minutes for that, never past its deadline."
    ),
    "flight_head": "In flight when the shift changed (also in the carry-over summary):",
    "flight_done": "- Done posts waiting for your acceptance: {0}. Read each with `ens show <n>` and accept or return it.",
    "flight_unread": "- Posts that mention you and that the previous conversation had not read: {0}. `ens read` shows them.",
    "flight_questions": "- Questions waiting for the user: {0}.",
    "flight_watch": "- The survey watch of this ensemble is on (`ens watch status`); keep following its reports.",
    "conductor_ctx_no_note": "You have not recorded a handoff note in this ensemble yet.",
    "conductor_ctx_next": " You get one more notice, and the user a line on the board, if it reaches {0}.",
    "conductor_ctx_note": "Your recorded handoff note is {0}, from {1}; {2} posts came after it.",
    "cover_request": (
        "Before marking ready, also use `ens quip cover <motif>` for today's missing cover. Translate today's "
        "accepted tasks into two or three visual metaphors (objects, places, light or weather). The image provider "
        "receives the motif. No text in the picture, people, names, companies, products, repositories, files, IDs "
        "or user data. Use up to 200 Latin or 80 Chinese characters, in English or the ensemble language."
    ),
    "share_request": (
        "@conductor The user asked to share this ensemble. Missing accepted-task quips: {0}. Missing share title: {1}. "
        "Run `ens quip` and `ens tasks`, then batch the missing lines with `ens quip -` (key, tab, text per line). "
        "Use short Bilibili-style reactions in Chinese or light plain English. Limit each to 24 Chinese or 60 Latin "
        "characters. No names, products, repositories, files, paths, URLs, IDs, original title or user data. "
        "Check the batch summary and retry rejected keys. Within two minutes run `{2}` to mark captions ready. "
        "The waiting caller will render and save the export."
    ),
    "ask_once": (
        "The user answers {0} on the board. Ask it only there: do not ask it again with your agent's own question "
        "tool (Codex request_user_input, Claude Code AskUserQuestion) or as a question in chat. That prompt stays "
        "open after the user answers on the board, so the user would answer twice. End your turn with at most one "
        "line pointing to {0}, or keep doing work that does not depend on the answer. If the user answers in this "
        "conversation instead, record it with `ens answer {0} \"<answer>\"` so the board question closes."
    ),
    "language_en": "Write board posts and talk to the user in English.",
    "language_zh": ("Write board posts and talk to the user in Chinese. Use these terms: conductor = 指挥, member = 成员, "
                    "reviewer = 审阅, scribe = 场记, dismissed or left = 离场."),
    "member_rules": """You are {name} in the ensemble “{title}”. {assignment} Address the conductor as `conductor`.

Rules
- {language_rule}
- Edit only the files assigned to you in the brief.
- Do not launch GUI apps, open windows, or run binaries that can raise system dialogs on the user’s machine unless the brief explicitly allows it. Prefer headless, simulated, or stubbed runs. If you need a real launch, ask the conductor first.
- Do not stop, restart, overwrite, or reinstall apps, commands, or services on the user's machine outside the workspace unless the brief quotes the user's approval for that exact action. This includes Applications folders, ~/.local/bin, Homebrew, global package installs, and running apps and services. If the task seems to require it, post `[blocked]` and ask the conductor.
- Communicate with the conductor and other members only on the board. Use `ens post "<text>"`. For long messages, quotes or line breaks, use `ens post - <<'EOF'`, then the text, then `EOF` on its own line. Never use hc send.
- Run `ens read` when a notice in your terminal says a post mentions you, and before posting `[done]`; repeat it before `[done]` until you have read all mentions. Your brief is already in this message, so you need no read to start. Run `ens read` as a command of its own: do not add it to other commands (`git commit ...; ens read`, `ens read; npm test`), and do not run it after each step, in a loop, or inside a helper that wraps your shell commands. Mentions of you are typed into your terminal as a notice when your turn ends (the conductor's urgent ones reach claude and codex members even while they work), so a read in the middle of work almost always finds nothing.
- Put the `--task` option outside the message quotes, for example `ens post --task {task} "@conductor [done] Finished"`.
- Start each post with @ followed by the one person who needs to act, for example `@conductor`. Each extra mention triggers another turn.
- To refer to a name, code, a package name, a CSS rule, or all without notifying anyone, omit @ or put the text in backticks.
- For work ready to merge, put `[checkpoint]` after the mention. Use `[done]` when finished. Write both in this order: can it be merged; commit IDs; the checks you ran and their results; what was not done or needs attention; what changed, one line each. Put what needs attention before the description of changes.
- Every `[done]` post says what you did not verify, in a form `ens` reads: one `--unverified "item"` per thing (a real device or browser you did not use, a check you did not run, a path you did not exercise, something you could only infer), or `--all-verified` when there is nothing. Example: `ens post --task {task} "@conductor [done] ..." --unverified "real iPhone Safari" --unverified "live site after deploy"`. A `[done]` post with neither is accepted by `ens post` but the conductor cannot tell "nothing" from "forgot", and must stop on each item before accepting. Write it as one short item per line of fact, not a general disclaimer; do not list what you did verify. A defect you saw (an error, a failure, a wrong behaviour, in your work or in what you reviewed) is not an unverified item: report each with `--defect "what you saw, where"` (on a `[done]` post, or on any post with `--task` naming the task you reviewed), and the conductor must give it a fix task before accepting.
- Cite another post by number, such as `#12`. Do not paraphrase it or paste a whole post into yours. To read post 12 in full, run `ens show 12`; `ens show E-n` gives a task's state, owner, brief and later post numbers.
- Put long output (test logs, diffs, search results, reports) in a file, attach it with `ens post --attach <file>`, and post only the conclusion. Large evidence (screenshot bundles, zips) goes in the same way, so it survives your worktree: each file up to 40 MB, all attachments of the ensemble up to 500 MB. Do not cite paths in a temporary directory or your worktree instead: they disappear when you leave. Attach only files from your workspace, a system temporary directory such as `/tmp`, or agy's scratch folder (`~/.gemini/antigravity-cli/brain/<id>/scratch/`); a file anywhere else is refused, so copy it into one of those first.
- Do not re-read a large file that has not changed; read only the parts that did. The longer a conversation gets, the more old content can interfere with later judgment.
- Post when finished or blocked, then end your turn: the notice that wakes you arrives on its own. Use `ens wait` only when you must stay inside this turn for an answer, then `ens read` when notified. Do not poll the board.
- For a decision only the user can make, post `@conductor [blocked] <question>`. The conductor will ask the user.
- If you joined through a built-in preset (claude, codex, agy, pi, grok), use `ens model {name} --model M --effort E` to change your model or effort and keep your conversation. Using `--force` while working interrupts your turn.
- Do not bring in other agents unless the brief allows it.{workspace_rule}

Task brief
{brief}""",
    "worktree_rule": "\n- Work in your own worktree. Commit your changes on branch {0} and include the commit ID in your [done] post.",
    "shared_editing_rule": "\n- You share the conductor’s directory. Do not commit on any branch unless the brief explicitly authorizes a commit and names the branch. By default, leave your changes in place and report them.",
    # 投递进程直接发进终端的通知前面加这一句：发进去的字和用户打的字在屏幕上看起来一样，要让 agent 和读对话的人分得清。
    # ens wait 打印的通知不加：那是命令的输出，不会被当成用户说的话。
    "notice_pushed": "[Ensemble notice from the delivery process, not typed by the user] ",
    "notice_stopped": ("You ended your turn without delivering task {0}. Continue the work, or post blocked with the reason "
                       "(ens post --task {0} \"@conductor [blocked] <reason>\"). Finish with a done post."),
    "notice_stopped_error": ("Your last turn ended with an error. Continue where you stopped on task {0}, or post blocked "
                             "with the reason (ens post --task {0} \"@conductor [blocked] <reason>\"). Finish with a done post."),
    "land_partial_notice": ("@{0} Your commits up to {1} are now in {2} as {3} (post #{4}). Keep working. Before your next "
                            "checkpoint, commit your work and run git rebase --onto {2} {1} in your worktree, so only the commits "
                            "after that one are replayed onto {2}."),
    "land_skipped_notice": ("@{0} ens land could not land your branch and went on with the next member: {2}. Rebase onto {1}, "
                            "rerun the checks, and post a checkpoint again."),
    "notice_wake": ("Wake-up: posts that mention you have gone unread since {0}, and you have run no ens command for a long time. "
                    "Stop what you are doing, run ens read now, then continue. "),
    "notice_one": "{who} mentioned you in post #{seq}. Run ens read to see it.",
    "notice_many": "Mentions in posts {seqs} from {who}. Run ens read to see them.",
    "marker": "Ensemble {0}, member {1}.\n",
    "guide_member_note": ("These are the rules every member receives as the start of its first message. "
                          "Text in braces, such as {name}, {task} and {brief}, is filled in automatically when the member joins."),
    "handoff_request": (
        "@{0} Please post a handoff note. A replacement will not get your conversation, only the brief and this note. "
        "Post it with `ens post - <<'EOF'`, starting with `@conductor [handoff]`, in exactly these five sections. "
        "Write only what the next member needs, with no command output or file contents:\n"
        "## Where things stand\n## Files I own\n## Decisions and why\n## Pitfalls hit\n## Still to do\n"
        "End your turn after posting and do not start new work."),
    "user_goal": "The user's goal: {0}",
    "carried_said": "What the user said, in force ({0}, newest last; `ens said` lists all and shows retired ones):",
    "carried_more": "- ({0} older entries in force are not shown: run `ens said`)",
    "carried_deliverable": "Current deliverable: {0}. Open it: {1}. State: {2} (recorded {3}).",
    "scope_said_hint": "Record standing instructions and corrections from the user verbatim with `ens said \"<quote>\" --kind instruction|correction|preference|decision`.",
    "deliverable_accept_hint": "Say where the result is now with `ens deliverable \"<where>\" --open \"<how the user opens it>\" --state \"<one sentence>\"`{0}.",
    "deliverable_accept_missing": " (no deliverable recorded yet)",
    "deliverable_accept_old": " (the entry is older than the last {0} acceptances)",
    "user_latest": "The user's latest request: {0}",
    "request_both": "{0} (latest request: {1})",
    "left_out_pending": ("\nThe scope's Left out line is only the conductor's proposal, and the user has not agreed to it: {0} "
                         "Until the user agrees, do not narrow the work by it. Follow the user's request as written: {1}"),
    "assignment": "You own task {0}. Your brief appears below and in board post #{1}.",
    "accepted_assignment": "Task {0} has already been accepted.",
    "return_after_post": ("The member was already told at post #{0}. A return right after a post costs the member an extra turn; "
                          "next time put the correction in the return reason alone."),
    "fast_accept_refused": (
        "Nothing was accepted. This comes {0} seconds after the done post and no reviewer has looked. "
        "Say what you opened and saw with `--opened \"<what you ran or looked at, and what you saw>\"`, or have a reviewer look first. "
        "If this task has nothing for the user to see, hear or use (for example a pure refactor or a document), "
        "say that with `--opened \"nothing to open: <why>\"`."),
    "post_to_accepted": ("{0} is accepted, so this post does not reopen it. New work needs a new task: `ens assign <name> \"<brief>\"` for a present member, or `ens add` for a new one."),
    "accepted_wait": "Do not redo the accepted task. Wait for the next mention from the conductor.",
    "handoff_intro": (
        "\n\nYou are the replacement, and the previous member's conversation did not come with you. "
        "Its handoff note (board #{0}) in full:\n\n{1}\n\n"
        "Earlier history is on the board. Use `ens read --task {2}` when you need it; do not read it all."),
    "nonote_intro": (
        "\n\nYou are the replacement. The previous member got stuck and left no handoff note, and its conversation "
        "did not come with you. Start from the changes in the working directory (git status, git diff) and the posts "
        "for this task: `ens read --task {0}`. Ask `@conductor` when unsure."),
    "add_too_fine": ("Last {0} accepted tasks: median {1} minutes from brief to acceptance, "
                     "{2} done by a member on its first and only task."),
    "add_too_fine_advice": ("Each new member pays for starting up and rereading the code: merge small steps into one "
                            "task, or give the next task to a present member with `ens assign <name> \"<brief>\"`."),
    "read_polling": ("Nothing new ({0} empty reads within {1} minutes). Do not poll. No one has written to you; a "
                     "mention reaches you as a notice in your terminal when your turn ends. Keep working and read "
                     "again when a notice says you are mentioned, or before `[done]`. If you are waiting for an answer, "
                     "end your turn, or run `ens wait`. Do not add `ens read` to other commands, and if a helper of "
                     "yours adds it to every shell command, remove it from the helper."),
    "post_long_delivery": "This delivery post is {0} characters, over the {1} the reader needs. It was posted.",
    "done_undeclared": ("This [done] post did not say what you did not verify. Post a one-line correction on the task "
                        "with `ens post --task {0} \"@conductor [done] correction: ...\" --unverified \"item\"` "
                        "(repeat the option per item) or `--all-verified` when there is nothing. The conductor "
                        "must decide each unverified item before accepting, and cannot tell \"nothing\" from "
                        "\"forgot to say\"."),
    "post_order": ("Next time write it in this order: can it be merged; commit IDs; checks and results; what was not "
                   "done or needs attention; what changed, one line each. Move long evidence into a file and attach "
                   "it with `ens post --attach <file>`."),
    "post_long": ("This post is {0} characters, over {1}. It was posted. Keep posts short and attach long evidence "
                  "with `ens post --attach <file>`."),
    "attach_show_more": ("Printed {0} of {1} characters. Read the rest from the file: {2}"),
}

MESSAGES.update({
    "assign_help": {"zh": "把新任务交给在场的成员：建任务、发说明并点它的名，保留它的终端和对话",
                    "en": "Give a new task to a present member: create it, post the brief, mention the member, keep its terminal and conversation"},
    "assign_task_help": {"zh": "改为交出这个已有的 open 任务", "en": "Assign this existing open task instead of creating one"},
    "assign_action": {"zh": "给成员派任务", "en": "assign tasks"},
    "assign_not_present": {"zh": "{0} 不是在场的成员。在场：{1}", "en": "{0} is not a present member. Present: {1}"},
    "assign_busy": {"zh": "{0} 手上的 {1} 还是 {2}，等它交付后再派新任务；补充要求请带 --task {1} 发帖",
                    "en": "{0} still has {1} ({2}). Assign new work after it delivers; post follow-ups with --task {1}"},
    "assigned": {"zh": "{0} 交给了 {1}（任务说明 #{2}），它会收到通知，终端和对话照旧",
                 "en": "Assigned {0} to {1} (brief #{2}). It will be notified and keeps its terminal and conversation"},
    "handoff_note_help": {"zh": "指挥记下自己写的交接说明，下一位接手的指挥会在 ens new 的输出里看到路径",
                          "en": "Record the conductor's handoff note so the next conductor sees its path when ens new takes over"},
    "handoff_note_path_help": {"zh": "交接说明文件的路径", "en": "Path of the handoff note file"},
    "handoff_note_action": {"zh": "记录交接说明", "en": "record a handoff note"},
    "handoff_note_missing": {"zh": "找不到文件 {0}", "en": "No such file: {0}"},
    "handoff_note_post": {"zh": "[handoff-note] 指挥的交接说明：{0}", "en": "[handoff-note] Conductor handoff note: {0}"},
    "handoff_note_recorded": {"zh": "已记下交接说明：{0}。接手的指挥运行 ens new 时会看到它。",
                              "en": "Recorded the handoff note: {0}. A conductor who takes over with ens new will see it."},
    "handoff_note_takeover": {"zh": "前任指挥的交接说明（{1} 写）：{0}。先读它再继续。",
                              "en": "Handoff note from the previous conductor (written {1}): {0}. Read it before you continue."},
    "status_pace": {
        "zh": "节奏：已验收 {0} 个任务，先后来过 {1} 位成员；最近 {2} 个验收的任务从说明到验收中位 {3} 分钟、p75 {4} 分钟，"
              "其中 {5} 个由只做过这一个任务的成员完成；成员角色：{6}",
        "en": "Pace: {0} tasks accepted, {1} members so far; last {2} accepted: median {3} min, p75 {4} min from brief "
              "to acceptance, {5} by a member on its first and only task; member roles: {6}",
    },
    "status_run": {"zh": "运行：合奏开了 {0}；现任指挥已指挥 {1}，其间验收 {2} 个任务",
                   "en": "Run: {0} since the ensemble started; current conductor for {1}, {2} tasks accepted since then"},
    "survey_pace": {"zh": "节奏和读帖", "en": "Pace and reads"},
    "survey_reads": {"zh": "{0} 次 ens read，其中 {1} 次没有新东西（{2}%）",
                     "en": "{0} ens read runs, {1} with nothing new ({2}%)"},
})


# ens setup 的文字。原来在 setup.py 里注册，挪到这里，命令行建参数表时就不必导入 setup.py（连带 dataclasses）
MESSAGES.update({
    "guard_setup": {"zh": "安装 {0} 编辑前检查", "en": "Install the {0} pre-edit check"},
    "guard_help": {"zh": "供 Claude Code 和 Codex 在编辑前调用", "en": "Check a Claude Code or Codex edit before it runs"},
    "allow_help": {"zh": "用户从合奏外允许指挥改一个文件一次", "en": "From outside the ensemble, allow one conductor edit to one file"},
    "guard_notice": {
        "zh": "@conductor 指挥的工作目录里有改动，可能是用户改的。请指挥先核对来源，把后续修改交给成员。若是你改的，请告诉指挥保留。文件有 {0}",
        "en": "@conductor Files changed in the conductor’s directory. The conductor should check who edited them and delegate further changes. If these edits are yours, tell the conductor to keep them. Files changed include {0}",
    },
    "guard_swarm": {
        "zh": "agy swarm 成员改了指挥目录里的这些文件（每十分钟汇总一次，不再逐次提醒）：{0}。成员用 inherit 时直接改主目录；发版前确认这些改动都该带上。",
        "en": "agy swarm members changed these files in the conductor’s directory (summed up every ten minutes): {0}. Members using inherit edit the main directory directly; check that these changes belong in a release before shipping.",
    },
    "guard_external": {"zh": "请用户从合奏外的终端为进行中的合奏放行", "en": "Grant permission from outside the active ensemble"},
    "guard_path": {"zh": "请指定指挥工作目录内的单个文件", "en": "Choose one file in the conductor’s directory"},
    "guard_allowed": {"zh": "@conductor 用户允许指挥在十分钟内修改 {0} 一次", "en": "@conductor The user allows one edit to {0} within ten minutes"},
    "guard_deny": {"zh": "指挥不能直接改文件，请派成员去做。", "en": "The conductor cannot edit files directly. Assign a member."},
    "guard_settings": {"zh": "没有改动 {0}，请检查配置。{1}", "en": "Left {0} unchanged. Check its settings. {1}"},
    "setup_help": {
        "zh": '装好看板 mod，并把 ensemble 命令装进本机的 Claude Code、Codex 和 Antigravity CLI',
        "en": 'Install the board and the ensemble command into Claude Code, Codex and Antigravity CLI on this machine',
    },
    "setup_remove_help": {
        "zh": '删掉 ens setup 装的命令文件和可选的编辑检查（看板 mod 不动）',
        "en": 'Remove installed commands and the optional edit check (the board stays)',
    },
    "setup_force_help": {
        "zh": '先备份，再覆盖内容不同的命令或看板',
        "en": 'Back up and replace commands or the board when their contents differ',
    },
    "setup_wrote": {"zh": '{0}：已写入 {1}', "en": '{0}: wrote {1}'},
    "setup_same": {"zh": '{0}：已是最新 {1}', "en": '{0}: already up to date at {1}'},
    "setup_skipped": {"zh": '{0}：本机没找到，跳过', "en": '{0}: not found on this machine, skipped'},
    "setup_differs": {
        "zh": '{0} 已被修改，或没有安装记录可以核对。要备份并覆盖，请加 --force。',
        "en": '{0} has local changes or no matching installation record. Add --force to back up and replace it.',
    },
    "setup_destination_conflict": {"zh": '多个安装项目的目标路径重叠：{0}', "en": 'Installation destinations overlap at {0}.'},
    "setup_guard_conflict": {"zh": '{0} 已有设置不同的 ens guard 检查，请检查配置。', "en": '{0} already has an ens guard hook with different settings. Check its configuration.'},
    "setup_removed": {"zh": '{0}：已删除 {1}', "en": '{0}: removed {1}'},
    "setup_not_ours": {"zh": '保留 {0}：文件有修改，或没有安装记录可以核对', "en": 'Kept {0}: it has local changes or no matching installation record'},
    "setup_nothing": {"zh": '没有 ens setup 装的文件可删', "en": 'No files installed by ens setup to remove'},
    "setup_use": {
        "zh": '  用法：在 {0} 里输入 {1}，把 <task> 换成你想做的事',
        "en": '  Usage: in {0}, type {1} and replace <task> with what you want done',
    },
    "setup_other": {
        "zh": '用别的命令行启动的 agent 没有这条命令：对它说「运行 ens guide 并照做，任务是：……」。',
        "en": 'An agent started from another command has no such command. Tell it: "Run ens guide and follow it. The task is: ...".',
    },
    "share_default_title": {"zh": "一场合奏", "en": "An Ensemble"},
    "share_no_danmaku": {"zh": "关闭滚动弹幕", "en": "Hide scrolling captions"},
    "quip_action": {"zh": "写分享文案", "en": "write share captions"},
    "quip_help": {"zh": "指挥设置分享标题或任务弹幕，无参数列出缺项；中文弹幕像 B 站观众一样针对工作内容接梗，每条不超过 24 个汉字或 60 个拉丁字符，勿含人名、公司、产品、仓库、文件名、路径、网址、工单号、原题或用户数据。cover 交给配图服务，用英文或合奏语言将 ens tasks 中今天通过的任务写成两三个物件、地点或光影意象，限 80 个汉字或 200 个拉丁字符。画面无人无字，同样不得含上述信息", "en": "Set a separate share title or a light, plain reaction to the work (conductor only). Use at most 60 Latin or 24 Chinese characters without names, identifiers or user data. Omit arguments to list missing captions. For cover, turn today’s accepted tasks from ens tasks into two or three images of objects, places or light. Write in English or the ensemble language, up to 200 Latin or 80 Chinese characters. Sent to the image service. No people, lettering, company, product, repository or file names, IDs or user data."},
    "quip_done_help": {"zh": "按分享请求给出的编号标记文案已就绪，单独使用 --done", "en": "Use --done on its own with the request ID to mark captions ready"},
    "quip_request_expired": {"zh": "分享请求不存在或已过期。", "en": "Share request is unknown or expired."},
    "quip_usage": {"zh": "指定 title、cover 或任务编号和一句话，或用 - 从标准输入逐行读取键、制表符和文案", "en": "Give title, cover or a task ID and a line, or use - to read key, tab and text per line from stdin"},
    "quip_summary": {"zh": "已保存 {0} 条，拒绝 {1} 条。", "en": "Saved {0}, rejected {1}."},
    "quip_bad_row": {"zh": "第 {0} 行 {1} 未保存，需要键、制表符和非空文案。", "en": "Row {0} {1} was not saved. Expected a key, a tab and nonempty text."},
    "share_template_count": {"zh": "视频共 {0} 条弹幕，其中 {1} 条用了内置文案。", "en": "Video captions: {0} total, {1} built in."},
    "quip_refused": {"zh": "{0} 未保存，{1}", "en": "{0} was not saved. {1}"},
    "quip_line": {"zh": "请写一行非空纯文本", "en": "Write a single nonempty line of plain text."},
    "quip_email": {"zh": "疑似电子邮箱", "en": "Possible email address."},
    "quip_url": {"zh": "疑似网址或文件名", "en": "Possible URL or filename."},
    "quip_path": {"zh": "疑似路径", "en": "Possible path."},
    "quip_terminal": {"zh": "疑似终端编号", "en": "Possible terminal ID."},
    "quip_id": {"zh": "疑似编号或长标识符", "en": "Possible ticket or long ID."},
    "quip_name": {"zh": "含成员名或目录名", "en": "Contains a member or directory name."},
    "quip_length": {"zh": "请缩短到 24 个汉字或 60 个拉丁字符以内", "en": "Use at most 24 Chinese or 60 Latin characters."},
    "share_ask": {"zh": "请在线的指挥补写分享文案，最多等两分钟", "en": "Ask the live conductor to complete captions and wait up to two minutes"},
    "share_reveal": {"zh": "导出后在 Finder 中选中文件", "en": "Select exported files in Finder"},
    "share_pending": {"zh": "指挥已收到分享请求，请等上一次请求的文案就绪", "en": "A share request is already pending. Wait for its captions."},
    "share_tip": {"zh": "有 {0} 条任务弹幕和 {1} 个分享标题使用内置文案，可用 ens share --ask 请指挥先补写。", "en": "Using built-in text for {0} task captions and {1} title(s). Use ens share --ask to ask the conductor first."},
    "share_unavailable": {"zh": "合奏已结束或指挥不在线，已用现有文案和内置弹幕导出。", "en": "Ensemble ended or conductor offline. Exported using available captions and built-in text."},
    "share_timeout": {"zh": "等待指挥超过两分钟，已用现有文案和内置弹幕导出。", "en": "Timed out after two minutes. Exported using available captions and built-in text."},
    "share_help": {"zh": "导出五线谱视频，默认仅在本地生成", "en": "Export a staff video locally by default"},
    "quip_cover_length": {"zh": "请缩短到 80 个汉字或 200 个拉丁字符以内", "en": "Use at most 80 Chinese or 200 Latin characters."},
    "score_no_motif": {"zh": "今天没有通过检查的封面意象，已仅按风格配图。", "en": "No valid cover motif for today. Used the style alone."},
    "score_help": {"zh": "把旋律发送给配乐服务，生成两首完整配乐和封面，默认室内乐，可能收费", "en": "Send melody to a scoring provider for two full tracks and artwork (default chamber). Charges may apply."},
    "score_custom": {"zh": "向配乐和配图服务发送自定义风格，自动要求纯音乐", "en": "Send a custom style for music and art. Instrumental instructions are added."},
    "score_take": {"zh": "只导出指定的一首", "en": "Export only this take"},
    "score_refresh": {"zh": "重新付费生成配乐和封面", "en": "Pay for new tracks and artwork"},
    "score_yes": {"zh": "同意上传和付费，非交互配乐时必填", "en": "Approve upload and charges. Required for noninteractive scoring."},
    "score_chamber": {"zh": "室内乐", "en": "Chamber"},
    "score_lofi": {"zh": "Lo-fi", "en": "Lo-fi"},
    "score_custom_style": {"zh": "配乐", "en": "Scored"},
    "score_required": {"zh": "请指定 --score 或 --score-prompt 和非空风格。", "en": "Choose --score or supply a nonempty --score-prompt."},
    "score_mp4": {"zh": "配乐需要 .mp4 输出路径。", "en": "Choose an .mp4 output for scoring."},
    "score_consent": {"zh": "非交互配乐需要 --yes 才能上传和付费。", "en": "Noninteractive scoring requires --yes to approve uploads and charges."},
    "score_quote": {"zh": "配乐服务会收到去掉元数据的旋律音频 melody.wav 和风格。配图服务只收到风格和当天的封面意象（如有）。预计共 {0:g} {1}，约等 {2} 秒。", "en": "The music service receives melody.wav without metadata and the style. Artwork uses only the style and today’s motif if available. Estimate {0:g} {1}, about {2} seconds."},
    "score_art_quote": {"zh": "复用已有音乐，仅发送风格和当天的意象（如有）生成封面。预计 {0:g} {1}，约等 {2} 秒。", "en": "Reusing music. Send only style and any daily motif for artwork. Estimate {0:g} {1}, about {2} seconds."},
    "score_confirm": {"zh": "确认继续？[y/N]", "en": "Continue? [y/N]"},
    "score_cancel": {"zh": "已取消配乐。", "en": "Scoring cancelled."},
    "score_wait": {"zh": "正在等待配乐服务（{0}），中断后可用原命令继续，去掉 --score-refresh。", "en": "Waiting for the provider ({0}). Resume without --score-refresh."},
    "score_install": {"zh": "请把配乐程序的绝对路径写入状态根目录的 score-provider 文件，或设置 ENSEMBLE_SCORE_PROVIDER。", "en": "Set ENSEMBLE_SCORE_PROVIDER or write the provider’s absolute path to score-provider in the state root."},
    "score_login": {"zh": "请先登录配乐服务。", "en": "Sign in to the scoring provider."},
    "score_budget": {"zh": "配乐预算已用完。", "en": "Scoring budget exhausted."},
    "score_timeout": {"zh": "等待配乐超时。已提交的任务可去掉 --score-refresh 后继续等待。", "en": "Scoring timed out. Resume submitted jobs without --score-refresh."},
    "score_short": {"zh": "第 {0} 首比原旋律短。", "en": "Take {0} is shorter than the melody."},
    "score_error": {"zh": "配乐服务操作失败（{0}）。", "en": "Scoring failed ({0})."},
    "score_token": {"zh": "任务编号或恢复令牌为 {0}。", "en": "Task ID or resume token is {0}."},
    "score_log": {"zh": "完整输出见 {0}", "en": "Full output in {0}"},
    "score_fallback": {"zh": "{0} 改为普通导出。", "en": "{0} Using the normal export."},
    "share_output": {"zh": "输出路径，默认在当前目录生成 合奏编号.mp4。指定 .svg 可导出谱图和 MIDI", "en": "Output path (default ./<id>.mp4). Use .svg for a picture and MIDI"},
    "share_no_title": {"zh": "隐藏分享标题", "en": "Omit the share title"},
    "share_requires": {"zh": "视频需要 macOS 和 Swift。", "en": "Video requires macOS and Swift."},
    "share_exists": {"zh": "文件已存在，请换一个名字 {0}", "en": "Choose a different name. File already exists at {0}"},
    "share_sandbox": {"zh": "Codex 沙箱中的系统音源无法初始化。可从自己的终端运行 ens share 或点击看板的分享按钮生成视频。", "en": "The system instrument could not start in the Codex sandbox. Run ens share from your own terminal or use Share on the board to produce the video."},
    "share_signal": {"zh": "Swift 渲染进程因 {0} 退出。可从自己的终端运行 ens share 或点击看板的分享按钮重新生成视频。", "en": "The Swift renderer stopped with {0}. To retry the video, run ens share from your own terminal or use Share on the board."},
    "share_renderer": {"zh": "Swift 未能生成视频。{0}", "en": "Swift could not render the video. {0}"},
    "share_format": {"zh": "请指定 .mp4 或 .svg 路径", "en": "Use an .mp4 or .svg path"},
    "share_failed": {"zh": "导出失败，{0}", "en": "Export failed. {0}"},
    "share_fallback": {"zh": "无法生成视频，已改为导出 SVG 和 MIDI。{0}", "en": "Video unavailable. Saved SVG and MIDI instead. {0}"},
    "share_harp": {"zh": "竖琴", "en": "Harp"},
    "share_piano": {"zh": "钢琴", "en": "Piano"},
    "share_celesta": {"zh": "钢片琴", "en": "Celesta"},
    "share_musicbox": {"zh": "八音盒", "en": "Music box"},
    "share_vibes": {"zh": "颤音琴", "en": "Vibraphone"},
    "share_marimba": {"zh": "马林巴", "en": "Marimba"},
    "share_guitar": {"zh": "吉他", "en": "Guitar"},
    "share_flute": {"zh": "长笛", "en": "Flute"},
    "share_one_note": {"zh": "1 个音", "en": "1 note"},
    "share_notes": {"zh": "{0} 个音", "en": "{0} notes"},
    "play_help": {
        "zh": '把看板上那行五线谱演奏出来：每个任务一个音，高低和谱上画的一样（macOS，不写任何文件）',
        "en": 'Play the staff shown on the board: one note per task, at the pitch drawn there (macOS, writes no file)',
    },
    "play_instrument": {
        "zh": '用哪种乐器的音色。不写时用状态目录下 instrument 文件里的名字，没有这个文件就用 harp',
        "en": 'Which instrument to play it on. Without it: the name in the instrument file of the state folder, or harp when there is no such file',
    },
    "play_midi": {
        "zh": '不发声，把标准 MIDI 写到标准输出，例如 ens play --midi > score.mid',
        "en": 'Make no sound; write a standard MIDI file to standard output, for example ens play --midi > score.mid',
    },
    "play_save": {
        "zh": '和 --instrument 一起用：把这种音色记成以后的默认（写进状态目录的 instrument 文件）',
        "en": 'With --instrument: remember this instrument as the default from now on (written to the instrument file in the state folder)',
    },
    "play_write_score": {
        "zh": '不发声，只按这场合奏的记录重写状态目录里的 score.json（看板照它画谱上的音高）；看板发现缺这个文件时会自己运行它',
        "en": 'Make no sound; only rewrite score.json in the ensemble folder from its record (the board draws the staff pitches from it). The board runs this itself when the file is missing',
    },
    "play_save_needs": {"zh": '--save 要和 --instrument 一起用，例如 ens play --instrument piano --save', "en": '--save needs --instrument, for example ens play --instrument piano --save'},
    "play_empty": {"zh": '谱上还没有音符：这场合奏还没有任务。', "en": 'The staff has no notes yet: this ensemble has no tasks.'},
    "play_midi_tty": {
        "zh": '--midi 输出的是二进制内容，请接到文件或别的程序上，例如 ens play --midi > score.mid',
        "en": '--midi writes binary data. Send it to a file or another program, for example ens play --midi > score.mid',
    },
    "play_no_player": {
        "zh": 'ens play 目前只能在 macOS 上发声（用系统自带的 osascript 和乐器音色库）。别的系统请用 ens play --midi 导出 MIDI，交给你自己的播放器。',
        "en": 'ens play can only make sound on macOS for now (it uses the built-in osascript and instrument bank). On other systems, export MIDI with ens play --midi and hand it to your own player.',
    },
    "play_failed": {"zh": '播放失败：{0}', "en": 'Playback failed: {0}'},
    "preflight_no_hc": {
        "zh": '找不到 hc 命令（{0}）。Ensemble 靠 Herdr 的 hc 启动成员、给成员送信；请先安装并打开 Herdr，或者把 hc 所在目录加进 PATH。',
        "en": 'Cannot find hc ({0}). Ensemble uses Herdr’s hc to start members and deliver posts. Install and open Herdr, or add the folder that holds hc to PATH.',
    },
    "preflight_terminal_unknown": {
        "zh": 'hc 不认识终端 {0}（HC_TERMINAL_ID 的值）。这个 shell 可能不是 Herdr 直接开的，或者 Herdr 重启过。请在 Herdr 里新开一个终端再试。',
        "en": 'hc does not know terminal {0} (the value of HC_TERMINAL_ID). This shell may not have been opened by Herdr, or Herdr was restarted. Open a new terminal in Herdr and try again.',
    },
    "preflight_hc_failed": {
        "zh": 'hc 查不到终端 {0}：{1}。请确认 Herdr 开着；如果你在沙箱里，沙箱可能挡住了 hc 的套接字，请在沙箱外运行。',
        "en": 'hc could not look up terminal {0}: {1}. Check that Herdr is running. If you are in a sandbox, it may block hc’s socket; run outside the sandbox.',
    },
    "preflight_no_ens": {
        "zh": 'PATH 上没有 ens。成员不受影响（它们用合奏状态目录里的 bin/ens），但你之后每条命令都要写出 ens 的完整路径。',
        "en": 'ens is not on PATH. Members are unaffected (they use bin/ens in the ensemble’s state folder), but you must type the full path of ens for every later command.',
    },
    "preflight_blocked": {"zh": '现在开不了场：', "en": 'An ensemble cannot start yet:'},
    "preflight_note": {"zh": '注意：', "en": 'Note:'},
    "state_not_writable": {
        "zh": '写不了 {0}。ens 把合奏记录放在 {1}；你所在的沙箱不允许写这个目录。请在沙箱外重新运行这条命令（向用户申请许可），或者让沙箱允许写这个目录。',
        "en": 'Cannot write {0}. ens keeps its records in {1}, and the sandbox you are in does not allow writing there. Rerun this command outside the sandbox (ask the user for approval), or allow the sandbox to write to that folder.',
    },
    "setup_no_ens": {
        "zh": 'PATH 上找不到 ens，agent 运行不了它，这条命令现在用不了。先安装：{0}（装完仍找不到就运行 uv tool update-shell 并重开终端）。',
        "en": 'ens is not on PATH, so an agent cannot run it and the command will not work yet. Install it first: {0} (if it is still not found, run uv tool update-shell and reopen the terminal).',
    },
    "setup_restart": {
        "zh": '已经打开的 agent 会话要重启后才认得新装的命令。',
        "en": 'Agent sessions that are already open must be restarted to see the new command.',
    },
})


# 项目自己的工单系统（tickets.py）
MESSAGES.update({
    "tickets_status": {"zh": '工单系统：{0}', "en": 'Ticket system: {0}'},
    "tickets_waiting_line": {"zh": '{0} 个问题在 {1}等你回答',
                             "en": '{0} question(s) waiting for you in {1}'},
    "tickets_none": {"zh": '没有在 {0} 检测到工单系统。', "en": 'No ticket system was detected in {0}.'},
    "tickets_keep_outdated": {"zh": "（已过期：票现在是 {0}，写下时是 {1}）", "en": " (outdated: the ticket is {0} now, was {1} when written)"},
    "tickets_keep_outdated_unknown": {"zh": "（可能已过期：票现在是 {0}，写下时的状态没有记录）", "en": " (probably outdated: the ticket is {0} now, its state when written was not recorded)"},
    "tickets_unknown": {"zh": '工单系统 {1} 里没有名为 {0} 的记录，也没有名字相近的。',
                        "en": 'There is no record named {0} in the ticket system {1}, and none with a similar name.'},
    "tickets_unknown_closest": {"zh": '工单系统 {1} 里没有名为 {0} 的记录。名字相近的（可直接复制）：{2}',
                                "en": 'There is no record named {0} in the ticket system {1}. Records with a similar name (copy one): {2}'},
    "tickets_two_words": {"zh": '工单和状态要连着写成 工单=状态，中间没有空格。改成：{0}',
                          "en": 'A ticket and its state are written as one word, TICKET=STATE. Use: {0}'},
    "tickets_refused": {"zh": '{0} 现在不能写成 {1}：{2}', "en": '{0} cannot be set to {1} now: {2}'},
    "tickets_not_linkable": {
        "zh": '{0} 是 {1}，不是能关联任务的工单。任务只关联开发工单和决策票；{1} 的状态用 ens ticket {0}=状态 "原因" 改。',
        "en": '{0} is a {1}, not a ticket a task can be linked to. Tasks link to implementation and decision tickets; set a {1} with ens ticket {0}=STATE "reason".'},
    "tickets_user_words_ignored": {"zh": '这些状态都不需要用户验收，--user-accepted 的出处没有用到，没有记下。',
                                   "en": 'None of these states needs the user’s acceptance, so the --user-accepted source was not needed and were not recorded.'},
    "tickets_cannot_start": {
        "zh": '{0} 的状态是 {1}，不能开始做。要做就先在票里改状态，或者去掉这个 --ticket。',
        "en": '{0} is {1}, which may not start. Change its state in the ticket first, or drop this --ticket.',
    },
    "tickets_blocked": {
        "zh": '{0} 还有没完成的前置：{1}。前置完成后再派；只为它补证据、不想把它标成进行中，就把 --ticket {0} 换成 --ticket-despite {0}="原因"（只关联，不改票的状态，这一个参数就够）；或者去掉这个 --ticket。',
        "en": '{0} is blocked by unfinished records: {1}. Assign it when they are finished; to work on it without starting it (for example to gather evidence), use --ticket-despite {0}="REASON" instead of --ticket {0}: it links the ticket and leaves its state alone, and it is the whole option; or drop this --ticket.',
    },
    "tickets_blocked_by": {"zh": '前置没完成：{0}', "en": 'blocked by {0}'},
    "tickets_mentioned": {
        "zh": '任务说明里写到了工单 {0}，没有关联（只有 --ticket 才关联）。这个任务要做它们，就加上 {1} 重新派。',
        "en": 'The brief names tickets {0}; they are not linked (only --ticket links a ticket). If this task works on them, dispatch it again with {1}.',
    },
    "tickets_despite_note": {
        "zh": '{0} 只关联、不开工，状态保持原样。原因：{1}',
        "en": '{0} is linked but not started; its state stays as it is. Reason: {1}',
    },
    "tickets_despite_unneeded": {
        "zh": '{0} 没有被前置挡住，不需要 --ticket-despite 的原因：照常关联并开工。',
        "en": '{0} is not blocked, so the --ticket-despite reason was not needed: it is linked and started as usual.',
    },
    "tickets_undecided": {
        "zh": '任务和票的状态不一致，但 ens 里没有记下这张票的决定；{0} 保持现状就写 ens ticket {0}={1} "原因" 记一条，要改就写成别的状态。',
        "en": 'The task and the ticket look different, but ens has no decision recorded for this ticket; to record that {0} is right as it is, run ens ticket {0}={1} "reason" (or name another state).',
    },
    "tickets_decided_same": {
        "zh": '验收时确认 {0} 就是对的',
        "en": 'confirmed at accept: {0} is right',
    },
    "tickets_kept": {"zh": '{0} 保持 {1}。', "en": '{0} stays {1}.'},
    "tickets_moved": {"zh": '{0}：{1} → {2}（{3}）', "en": '{0}: {1} → {2} ({3})'},
    "tickets_write_failed": {"zh": '{0} 的状态没写成：{1}', "en": 'Could not write the state of {0}: {1}'},
    "tickets_pair": {"zh": '{0} 要写成「工单=值」：{1}', "en": '{0} takes TICKET=VALUE: {1}'},
    "tickets_not_linked": {
        "zh": '{0} 不是 {1} 关联的工单（关联的是：{2}），不能用在 {3} 里。',
        "en": '{0} is not linked to {1} (linked: {2}), so it cannot be named in {3}.',
    },
    "tickets_state_and_keep": {
        "zh": '{0} 同时给了 --ticket-state 和 --ticket-keep，只能二选一。',
        "en": '{0} was given both --ticket-state and --ticket-keep; choose one.',
    },
    "accepted_empty": {"zh": '--user-accepted 不能为空：写 said:N、Q-N 或 reply:ID。', "en": '--user-accepted cannot be empty: give said:N, Q-N or reply:ID.'},
    "accepted_bare_word": {
        "zh": '「{0}」不是验收：「继续」「好」「ok」这类单个词没说用户验收了哪一张工单，ens 也不收指挥打的原话。'
              '请引用用户真正回答验收问题的那一条：ens said 的条目号（--user-accepted said:N，原话要写清验收了什么）、'
              '看板问题的编号（--user-accepted Q-N，先用 ens ask 问用户）或工单系统里的回复编号（--user-accepted reply:ID）。',
        "en": '“{0}” is not acceptance: one word such as “continue”, “good” or “ok” does not say which ticket the user accepted, '
              'and ens does not take words typed by the conductor. Quote where the user answered the acceptance question: '
              'an `ens said` entry (--user-accepted said:N, its words must say what is accepted), a board question '
              '(--user-accepted Q-N, ask it with `ens ask` first) or a reply in the ticket system (--user-accepted reply:ID).',
    },
    "accepted_not_a_reference": {
        "zh": '--user-accepted 要写用户说这句话的出处，不能直接写原话「{0}」：said:N（ens said 的条目号）、Q-N（看板问题的编号）'
              '或 reply:ID（工单系统里的回复编号）；原话由 ens 从出处引用。用户的话还没记下时，先用 ens said 记下，或用 ens ask 问。',
        "en": '--user-accepted takes where the user said it, not the words “{0}”: said:N (an `ens said` entry), Q-N (a board question) '
              'or reply:ID (a reply in the ticket system); ens quotes the words from there. If the user’s words are not recorded yet, '
              'record them with `ens said` or ask with `ens ask`.',
    },
    "accepted_no_said": {"zh": 'ens said 里没有第 {0} 条。', "en": 'There is no `ens said` entry {0}.'},
    "accepted_said_retired": {"zh": 'ens said 第 {0} 条已经不再适用，不能当作验收。', "en": '`ens said` entry {0} is retired and cannot count as acceptance.'},
    "accepted_said_bare": {
        "zh": 'ens said 第 {0} 条只有「{1}」一个词，没说用户验收了什么，不能当作验收。请引用用户回答具体问题的那一条，或用 ens ask 问。',
        "en": '`ens said` entry {0} is only “{1}”: it does not say what the user accepted, so it cannot count as acceptance. Quote the entry where the user answers the specific question, or ask with `ens ask`.',
    },
    "accepted_no_question": {"zh": '看板上没有 {0} 这个问题。', "en": 'There is no question {0} on the board.'},
    "accepted_question_open": {"zh": '{0} 用户还没回答（或已撤回），不能当作验收。', "en": '{0} has no answer from the user yet (or was withdrawn), so it cannot count as acceptance.'},
    "accepted_no_reply_reader": {"zh": '{0} 这个工单系统里的回复，ens 读不了；请改用 said:N 或 Q-N。', "en": 'ens cannot read replies in {0}; use said:N or Q-N.'},
    "accepted_reply_unreadable": {"zh": '读不了工单系统里的回复 {0}：{1}', "en": 'Could not read the ticket-system reply {0}: {1}'},
    "accepted_no_reply": {"zh": '工单系统里没有找到回复 {0}（要写完整的回复编号，且是用户选了答案的回复）。', "en": 'No reply {0} found in the ticket system (give the full reply id; it must be a reply where the user answered).'},
    "accepted_from_said": {"zh": '{0}（ens said 第 {1} 条）', "en": '{0} (ens said entry {1})'},
    "accepted_from_question": {"zh": '{0}（看板 {1} 的回答）', "en": '{0} (answer to board question {1})'},
    "accepted_from_reply": {"zh": '{0}（工单系统回复 {1}）', "en": '{0} (ticket-system reply {1})'},
    "said_bare_decision": {
        "zh": '「{0}」只是一个继续或同意的词，不能记成决定：它没说用户决定了什么。写清用户回答的是哪个问题、选了什么；或用 ens ask 问，答案会记在看板上。',
        "en": '“{0}” is only a word to continue or agree and cannot be recorded as a decision: it does not say what the user decided. Write which question the user answered and what they chose, or ask with `ens ask` so the answer is on the board.',
    },
    "tickets_user_words_unused": {
        "zh": '--user-accepted 只在把工单写成要用户验收的状态（例如 done）时用。',
        "en": '--user-accepted is only for writing a state that needs the user’s acceptance, such as done.',
    },
    "tickets_missing": {"zh": '工单系统里找不到 {0} 了。', "en": '{0} is no longer in the ticket system.'},
    "tickets_keep_note": {"zh": '{0} 保持 {1}，原因：{2}', "en": '{0} stays {1}. Reason: {2}'},
    "tickets_bad_state": {"zh": '{0} 不能写成 {1}；能用的状态：{2}', "en": '{0} cannot be set to {1}; allowed: {2}'},
    "tickets_needs_user": {
        "zh": '{0} 写成 {1} 要有用户明确的验收：加上 --user-accepted said:N、Q-N 或 reply:ID（用户说这句话的出处，原话由 ens 引用）。',
        "en": 'Setting {0} to {1} needs the user’s explicit acceptance: add --user-accepted said:N, Q-N or reply:ID (where the user said it).',
    },
    "tickets_lost_restored": {
        "zh": '{0} 的票文件里是 {1}，但 ens 写过 {2}（负责人 {3}）：写入被盖掉了，已按 ens 记下的重新写入（{4}）。',
        "en": 'The file of {0} said {1}, but ens had written {2} (assignee {3}): the write was lost, so it was written again from what ens recorded ({4}).'},
    "tickets_lost_left": {
        "zh": '{0} 的票文件里是 {2}，ens 写过 {1}（{3}）。ens 不替指挥决定，没有重写；请指挥看一下。',
        "en": 'The file of {0} says {2}, ens had written {1} ({3}). ens does not decide this for the conductor, so it was not rewritten: check it.'},
    "tickets_lost_how": {
        "zh": '要按 ens 记下的写回去：{0}',
        "en": 'To write what ens recorded again: {0}'},
    "tickets_branch_changes": {
        "zh": '成员分支 {1} 改了票 {0} 的字段区：{2}。合入会带上这些改动，任务还在做时，ens 会在合入后把它写过的进行中状态写回去；别的状态由指挥决定。',
        "en": 'Branch {1} changes the field block of ticket {0}: {2}. Merging brings those changes in; while the task is being worked on, ens writes its recorded in-progress state again after the merge; any other state is the conductor\'s decision.'},
    "tickets_branch_files": {
        "zh": '成员分支 {0} 改了 {1} 个 {2} 下的文件：{3}。项目的看板和工具读指挥目录里的这些文件，合入前看不到；合入后分支里的版本会盖过 ens 写进去的状态。',
        "en": 'Branch {0} changes {1} files under {2}: {3}. The project\'s board and tools read those files in the conductor\'s directory, so they show none of this until it is merged; after the merge the branch\'s version overrides a state ens wrote there.'},
    "tickets_records_warning": {
        "zh": '提醒：{0} 用独立工作区，任务说明像是要它改工单状态或 {1} 下的记录文件。工作区里的改动，项目的看板（读你目录里的文件）要合入后才看得到，也绕开了 ens 的工单规则。改工单状态用 ens ticket 工单=状态 "原因"（直接写在你的目录里，看板马上显示）；Map、索引这类记录文档，自己改，或者加一位 --workspace inherit 的成员。',
        "en": 'Warning: {0} works in its own worktree and the brief looks like it asks it to change ticket states or files under {1}. The project\'s board reads those files in your directory, so it shows nothing of the worktree\'s changes until a merge, and it goes around ens\'s ticket rules. Change ticket states with ens ticket TICKET=STATE "reason" (it writes in your directory and the board shows it at once); edit record documents such as the Map and indexes yourself, or add a member with --workspace inherit.'},
    "tickets_unchanged": {"zh": '{0} 保持 {1}。', "en": '{0} stays {1}.'},
    "tickets_refuse_deliver": {
        "zh": '{0} 的状态 {1} 读不出含义，验收前先在票里改对。',
        "en": '{0} has the state {1}, which has no known meaning. Correct it in the ticket before accepting.',
    },
    "tickets_refuse_return": {
        "zh": '{0} 已经是 {1}，任务却被打回：票不该还停在完成状态。',
        "en": '{0} is already {1}, but the task is being returned: the ticket should not stay finished.',
    },
    "tickets_refuse_drop": {
        "zh": '{0} 还是 {1}，作废这个任务后就没有任务在做它了。',
        "en": '{0} is still {1}, and no task will work on it once this task is dropped.',
    },
    "tickets_decide_head": {
        "zh": '{0} 关联了工单 {1}。任务验收不等于工单交付：ens 不替你决定，验收前给每张票写明新状态或保持原状的原因。',
        "en": '{0} is linked to tickets {1}. Accepting a task does not say its tickets are delivered: ens does not decide this for you. Before accepting, give each ticket a new state or a reason to keep it.',
    },
    "tickets_decide_row": {
        "zh": '- {0}（{1}，现在是 {2}{3}）可用的状态：{4}',
        "en": '- {0} ({1}, now {2}{3}) allowed states: {4}',
    },
    "tickets_decide_wrote": {"zh": '；ens 之前写过 {0}', "en": '; ens had written {0}'},
    "tickets_decide_user": {
        "zh": '写 {0} 还要加 --user-accepted said:N|Q-N|reply:ID',
        "en": 'writing {0} also needs --user-accepted said:N|Q-N|reply:ID',
    },
    "tickets_decide_tail": {
        "zh": '每张票选一行，加在 ens accept {0} 后面再运行。',
        "en": 'Pick one line for each ticket, add it to ens accept {0} and run it again.',
    },
    "tickets_reason_placeholder": {"zh": '原因', "en": 'reason'},
    "unverified_none_line": {"zh": '未验证：无（成员声明没有）', "en": 'Unverified: none (the member states there is nothing)'},
    "unverified_head": {"zh": '未验证 {0} 项：', "en": 'Unverified, {0} item(s):'},
    "unverified_empty": {"zh": '--unverified 的内容不能为空。', "en": '--unverified needs text.'},
    "unverified_both": {
        "zh": '--unverified 和 --all-verified 只能用一个：有没验证的就逐条写 --unverified，一项都没有才写 --all-verified。',
        "en": 'Use either --unverified or --all-verified: list each thing you did not verify with --unverified, or write --all-verified when there is none.',
    },
    "unverified_only_done": {
        "zh": '--unverified 和 --all-verified 只用在成员发的 [done] 帖上。',
        "en": '--unverified and --all-verified belong on a member\u2019s [done] post only.',
    },
    "unverified_pair": {
        "zh": '{0} 要写成 编号=说明，例如 {0} 1="…"，收到 {1}。',
        "en": '{0} takes NUMBER=text, for example {0} 1="...", got {1}.',
    },
    "unverified_nothing_to_decide": {
        "zh": '{0} 的完成帖没有未验证项，不用 --item-verified、--item-send、--item-task、--item-left、--item-later。',
        "en": 'The done post of {0} lists nothing unverified; --item-verified, --item-send, --item-task, --item-left and --item-later do not apply.',
    },
    "unverified_no_such": {
        "zh": '没有第 {0} 项：完成帖列了 {1} 项。',
        "en": 'There is no item {0}: the done post lists {1}.',
    },
    "unverified_twice": {"zh": '第 {0} 项写了不止一个决定。', "en": 'Item {0} has more than one decision.'},
    "unverified_bad_task": {
        "zh": '--item-send 要写一个存在、没作废、不是本任务的任务编号（E-n），收到 {0}。',
        "en": '--item-send needs the id of an existing task (E-n) that is not dropped and not this one, got {0}.',
    },
    "unverified_left_short": {
        "zh": '--item-left 要写清用户做什么（至少 8 个字符）。',
        "en": '--item-left needs what the user does (at least 8 characters).',
    },
    "unverified_head_refuse": {
        "zh": '{0} 的完成帖 #{1} 写了没验证的事（{2}）。验收不等于验证过：验收前给每一项一个决定。',
        "en": 'The done post #{1} of {0} says some things were not verified ({2}). Accepting does not verify them: before accepting, decide each item.',
    },
    "unverified_source_declared": {"zh": '成员用 --unverified 列的', "en": 'listed by the member with --unverified'},
    "unverified_source_text": {
        "zh": '帖子没有结构化清单，这些是从正文里找出来的句子',
        "en": 'the post has no structured list; these are sentences found in its text',
    },
    "unverified_row": {"zh": '{0}. {1}', "en": '{0}. {1}'},
    "unverified_ph_verified": {"zh": '我现在打开或运行了什么，看到了什么', "en": 'what you opened or ran now, and what you saw'},
    "unverified_ph_left": {
        "zh": '做什么；通过：看到什么算通过（可在前面加 打开：网址或版本）',
        "en": 'what to do; pass: what a pass looks like (optionally open: URL or build first)',
    },
    "unverified_ph_task": {"zh": '新任务：谁去验证什么', "en": 'new task: who verifies what'},
    "unverified_row_defect": {
        "zh": '（读起来是发现的缺陷，不能留给用户：交给修复它的任务）',
        "en": ' (this reads like a defect someone saw; it cannot be left for the user: send it to the task that fixes it)',
    },
    "unverified_ph_later": {"zh": '建议或以后的事：谁、在什么之后、做什么', "en": 'a suggestion or follow-up: who, after what, does what'},
    "unverified_tail": {
        "zh": '每项选一行（已验证 / 交给已有任务 / 新建任务 / 留给用户验证 / 记成建议），加在 ens accept {0} 后面再运行；和 --opened、--ticket-state 可以一起写。--item-send N=D1 交给本命令为缺陷 1 建或指定的任务。--item-left 只给现在交付的东西、只有用户能做的检查，写成「做什么；通过：看到什么算通过」（没记成果打开方式时加「打开：…」）：它显示在看板的「等你处理的事」里，用户点「看过，没问题」或「有问题」关掉。可选的、等用户先做决定的、等以后做出来的事，用 --item-later：记在成果的「建议」里，不算等用户处理。交给任务的项在任务验收后自己关掉；其余用 ens unverified U-n "证据" 关。同一项之前留过（同样的文字，或写了 U-n），会并进原来那项。',
        "en": 'Pick one line for each item (verified now / sent to an existing task / a new task / left for the user to check / kept as a suggestion), add it to ens accept {0} and run it again; it works together with --opened and --ticket-state. --item-send N=D1 sends it to the task this command makes or names for defect 1. --item-left is only for a check of what is delivered now that only the user can do, written as "what to do; pass: what a pass looks like" (add "open: ..." when no way to open the result is recorded): it shows in the board’s "Waiting for you", and the user closes it with "Looked, fine" or "Something is wrong". Anything optional, waiting for the user’s decision or for later work goes to --item-later: it is kept under the result’s suggestions and never counts as waiting for the user. Items sent to a task close themselves once that task is accepted; close others with ens unverified U-n "evidence". An item kept before (the same text, or a U-n named) is merged into the earlier one.',
    },
    "unverified_line_verified": {
        "zh": '未验证项 {0}（{1}）：指挥已验证：{2}',
        "en": 'Unverified item {0} ({1}): verified by the conductor: {2}',
    },
    "unverified_line_sent": {
        "zh": '未验证项 {0}（{1}）：交给 {2} 验证',
        "en": 'Unverified item {0} ({1}): sent to {2} to verify',
    },
    "unverified_line_task": {
        "zh": '未验证项 {0}（{1}）：新建 {2} 验证',
        "en": 'Unverified item {0} ({1}): new task {2} verifies it',
    },
    "unverified_reason_task": {"zh": '交给 {0}', "en": 'sent to {0}'},
    "unverified_line_merged": {
        "zh": '「{0}」和留着的 {1} 是同一项，并进 {1}（记下这次的任务），不另编号',
        "en": '"{0}" repeats the open {1}: merged into {1} (this task noted), no new number',
    },
    "unverified_left_defect": {
        "zh": '第 {0} 项读起来是发现的缺陷，不是没验证的事：{1}\n不能留给用户。用 --item-task {0}="…" 新建修复任务，或 --item-send {0}=E-n 交给修复它的任务（本命令里为缺陷建的任务写 D1、D2…）。',
        "en": 'Item {0} reads like a defect someone saw, not something left unchecked: {1}\nIt cannot be left for the user. Use --item-task {0}="..." to make a fix task, or --item-send {0}=E-n for the task that fixes it (D1, D2... for a task this command makes for a defect).',
    },
    "unverified_left_notice": {
        "zh": '--item-left {0}= 只是告诉用户一声（{1}），不是要用户做的检查。用户不用做什么的，记成建议（--item-later {0}="…"），交给任务（--item-send {0}=E-n 或 --item-task {0}="…"），或者指挥现在验证（--item-verified）。是要用户验证的，写成：--item-left {0}="打开：https://example.com/app 2.3 版；在 iPhone Safari 里玩完第 1 关；通过：不卡顿，底部按钮不被挡住"',
        "en": '--item-left {0}= only tells the user something ({1}); it is not a check for the user. If the user does nothing, keep it as a suggestion (--item-later {0}="..."), send it to a task (--item-send {0}=E-n or --item-task {0}="...") or verify it now (--item-verified). If the user checks something, write: --item-left {0}="open: https://example.com/app build 2.3; play level 1 in Safari on an iPhone; pass: no stutter, the bottom buttons are not covered"',
    },
    "unverified_left_later": {
        "zh": '--item-left {0}= 读起来是建议或以后的事（{1}），不是对现在交付的东西的检查。可选的、要等用户先做决定的、要等以后做出来的、买数据、投广告、找别人试的，写 --item-later {0}="…"：它记在成果的「建议」里，不算等用户处理。是现在就能验的检查，就换个写法，写清打开什么、做什么、看到什么算通过，例如：--item-left {0}="打开：https://example.com/app 2.3 版；在 iPhone Safari 里玩完第 1 关；通过：不卡顿，底部按钮不被挡住"',
        "en": '--item-left {0}= reads like a suggestion or a follow-up ({1}), not a check of what is delivered now. Anything optional, waiting for the user’s decision or for later work, buying data, running ads or finding other people goes to --item-later {0}="...": it is kept under the result’s suggestions and never counts as waiting for the user. If it is a check the user can do now, write what to open, what to do and what a pass looks like, for example: --item-left {0}="open: https://example.com/app build 2.3; play level 1 in Safari on an iPhone; pass: no stutter, the bottom buttons are not covered"',
    },
    "unverified_left_shape": {
        "zh": '--item-left {0}= 要让用户拿着就能验：写成「做什么；通过：看到什么算通过」，没记成果打开方式时在前面加「打开：网址、文件或版本」。例如：--item-left {0}="打开：https://example.com/app 2.3 版；在 iPhone Safari 里玩完第 1 关；通过：不卡顿，底部按钮不被挡住"',
        "en": '--item-left {0}= must let the user check it as written: "what to do; pass: what a pass looks like", with "open: URL, file or build" first when no way to open the result is recorded. For example: --item-left {0}="open: https://example.com/app build 2.3; play level 1 in Safari on an iPhone; pass: no stutter, the bottom buttons are not covered"',
    },
    "unverified_left_open": {
        "zh": '--item-left {0}= 没写打开什么，成果里也没记打开方式（ens deliverable）。加「打开：网址、文件或版本」，例如：--item-left {0}="打开：https://example.com/app 2.3 版；在 iPhone Safari 里玩完第 1 关；通过：不卡顿，底部按钮不被挡住"',
        "en": '--item-left {0}= does not say what to open, and the result has no way to open it recorded (ens deliverable). Add "open: URL, file or build", for example: --item-left {0}="open: https://example.com/app build 2.3; play level 1 in Safari on an iPhone; pass: no stutter, the bottom buttons are not covered"',
    },
    "unverified_later_misuse": {
        "zh": '--item-later {0}= 不是建议：它写的是对现在交付的东西的检查，或指挥自己接下来要做的事（{1}）。真机、真人、线上站点上要用户做的检查，写 --item-left {0}="打开：…；做什么；通过：看到什么算通过"；要成员去做的，写 --item-task {0}="谁做什么"，或交给已有任务 --item-send {0}=E-n。只有可选的、要等用户先拍板的、以后才会做的事才用 --item-later。',
        "en": '--item-later {0}= is not a suggestion: it is a check of what is delivered now, or something the conductor does next ({1}). A check on a real device, by a real person or against the live site that only the user can do goes to --item-left {0}="open: ...; what to do; pass: what a pass looks like"; work for a member goes to --item-task {0}="who does what" or an existing task with --item-send {0}=E-n. Use --item-later only for what is optional, waits for the user to decide, or will be done later.',
    },
    "unverified_later_decision": {
        "zh": '--item-later {0}= 写的是要用户做的决定（{1}），而看板和工单系统里没有对应的未答问题。用户的决定要用 ens ask "问题" --option "选项" 问（问的是某张工单的内容时加 --ticket），问出去之后，在这条里写上它的编号（Q-n，或工单系统里问题的编号），例如 --item-later {0}="待 Q-12 回答后再做 …"。',
        "en": '--item-later {0}= is a decision for the user ({1}), and no open question on the board or in the ticket system matches it. Ask the decision with ens ask "question" --option "choice" (add --ticket when it is about a ticket\u2019s content), then name the question in this item (Q-n, or the id of the question in the ticket system), for example --item-later {0}="waits for Q-12, then ...".',
    },
    "unverified_send_no_brief": {
        "zh": '--item-send 指向的任务 {0} 还没有任何成员领走，也没有任务说明，送过去的项没人会做，任务验收时反而会被当成跟进完成。先 ens assign 把它派给成员并写清做什么，或者写 --item-task N="谁做什么" 新开一个任务；只有用户能做的检查写 --item-left。',
        "en": '--item-send points at task {0}, which no member has taken and which has no brief: nobody would do the item, and accepting the task would close it as followed up. Assign it with ens assign and write what it does first, or open a new task with --item-task N="who does what"; a check only the user can do goes to --item-left.',
    },
    "unverified_step_passed_note": {
        "zh": '这是指挥自己接下来要做的步骤，之后任务 {0} 已验收，这一步已过去',
        "en": 'this was the conductor\u2019s own next step, and task {0} was accepted after it, so the step has passed',
    },
    "unverified_step_passed_line": {
        "zh": '{0} 条建议写的是指挥自己接下来要做的步骤，之后又有任务验收了，已离开建议（记入历史）：{1}',
        "en": '{0} suggestion(s) were the conductor\u2019s own next steps, and later tasks were accepted since; they left the suggestions (kept in history): {1}',
    },
    "unverified_left_decision": {
        "zh": '--item-left {0}= 是要用户做决定的事（{1}），不是检查，也没写通过标准。决定用 ens ask "问题" --option "选项" 问用户；先问出去，再把等它答的事记成 --item-later {0}="待 Q-n 回答后再做 …"（写上问题编号）。',
        "en": '--item-left {0}= asks the user to decide something ({1}); it is not a check and has no pass condition. Ask the decision with ens ask "question" --option "choice"; once it is asked, work that waits for the answer is kept with --item-later {0}="waits for Q-n, then ..." (name the question).',
    },
    "unverified_merged_line": {
        "zh": '{0} 条建议和前面的重复，并进了前面那条：{1}',
        "en": '{0} suggestion(s) repeat an earlier one and were merged into it: {1}',
    },
    "unverified_answered_note": {"zh": "用户已经在 {1} 回答了 {0}，问的就是这件事", "en": "the user answered {0} at {1}, which asked about this"},
    "unverified_answered_line": {"zh": "{0} 离开用户的清单：用户已在 {3} 回答 {2}，问的就是它（{1}）",
                                 "en": "{0} left the user’s list: the user answered {2} at {3}, which asked about it ({1})"},
    "unverified_returned_line": {"zh": "{0} 的负责任务 {2} 已放弃，交回指挥（{1}）", "en": "{0} went back to the conductor: its owner task {2} was dropped ({1})"},
    "unverified_returned_post": {
        "zh": "@{0} 下面这些项原来交给的任务已经放弃，现在归你：还要做就用 ens add 交给新任务（写明 U-n），不用做了就 ens unverified U-n \"原因\" 关掉：\n{1}",
        "en": "@{0} The tasks these items were sent to were dropped, so they are yours again: if one still needs doing, give it to a new task with ens add (name the U-n); if not, close it with ens unverified U-n \"reason\":\n{1}",
    },
    "unverified_superseded_note": {"zh": "写的是 {0}，比现在的成果老；同类的新检查 {1} 已经在清单上", "en": "about {0}, older than the current result; the newer check {1} of the same kind is on the list"},
    "unverified_superseded_line": {"zh": "{0} 写的是旧版本 {1}，同类的新检查 {2} 已在清单上，离开用户的清单（已记入历史）",
                                   "en": "{0} is about the older release {1} and the newer check {2} of the same kind is on the list; it left the user’s list (kept in history)"},
    "unverified_asked_note": {
        "zh": '这不是检查而是要用户做的决定，已交给指挥去问用户',
        "en": 'not a check but a decision for the user; the conductor is to ask it',
    },
    "unverified_asked_line": {
        "zh": '{0} 要用户做决定，不是检查，已从用户的检查清单拿掉：{1}',
        "en": '{0} asks the user to decide something and is not a check; taken off the user\u2019s checks: {1}',
    },
    "unverified_asked_post": {
        "zh": '@{0} 下面这些项写的是要用户做的决定，不是检查，场记已把它们从用户的检查清单拿掉。请用 ens ask 问用户（要做决定的事写成问题和选项）：\n{1}',
        "en": '@{0} These items are decisions for the user, not checks; the scribe took them off the user\u2019s checks. Ask them with ens ask (as a question with options):\n{1}',
    },
    "unverified_retired_note": {
        "zh": '已由{0}取代：这项没有写通过标准，写的是更老的版本',
        "en": 'replaced by {0}: it has no pass condition and is about an older release',
    },
    "unverified_retired_line": {
        "zh": '{0} 项没有通过标准、写的是更老版本的检查离开用户的清单（已记入历史，原因：已由{1}取代）：{2}',
        "en": '{0} check(s) with no pass condition about older releases left the user\u2019s list (kept in history, replaced by {1}): {2}',
    },
    "unverified_release_label": {"zh": '版本 {0}', "en": 'release {0}'},
    "unverified_record_label": {"zh": '{0} 记下的成果', "en": 'the result recorded at {0}'},
    "unverified_later_short": {
        "zh": '--item-later 要写建议或以后的事是什么（至少 {0} 个字符）。',
        "en": '--item-later needs what the suggestion or follow-up is (at least {0} characters).',
    },
    "unverified_line_later": {
        "zh": '未验证项 {0}（{1}）：记成建议，不算等用户处理：{2}',
        "en": 'Unverified item {0} ({1}): kept as a suggestion, not waiting for the user: {2}',
    },
    "unverified_kind_iphone": {"zh": '真机 iPhone（Safari、已装的 PWA）', "en": 'a real iPhone (Safari, installed PWA)'},
    "unverified_kind_android": {"zh": '真机 Android 手机', "en": 'a real Android phone'},
    "unverified_kind_listen": {"zh": '真人听声音（外放、耳机）', "en": 'a person listening (speaker, headphones)'},
    "unverified_kind_original": {"zh": '和原作同条件对照', "en": 'side by side with the original game'},
    "unverified_kind_people": {"zh": '找别的玩家试玩、盲测', "en": 'other players trying it, blind tests'},
    "unverified_kind_longplay": {"zh": '长时间游玩、逐关抽查', "en": 'long play, level by level'},
    "unverified_kinds_head": {
        "zh": '要用户亲自做的检查，按类 {0} 类（每类只留最新的一项，较旧的同类项已由它取代）：',
        "en": 'Checks for the user, by kind, {0} kind(s) (each kind keeps its newest item; it replaced the older ones):',
    },
    "unverified_kind_row": {
        "zh": '- {0}：最新版本 {1}，见 {2}（这一类共 {3} 项）',
        "en": '- {0}: latest release {1}, see {2} ({3} item(s) of this kind)',
    },
    "unverified_kind_row_bare": {
        "zh": '- {0}：见 {2}（这一类共 {3} 项）',
        "en": '- {0}: see {2} ({3} item(s) of this kind)',
    },
    "unverified_kind_latest": {"zh": '刷新到最新版本玩一遍', "en": 'refresh to the latest release and play it'},
    "unverified_auto_followup": {"zh": '跟进任务 {0} 已验收', "en": 'its follow-up task {0} is accepted'},
    "unverified_auto_named": {
        "zh": '{0} 已验收，它的任务说明 #{1} 点了这一项',
        "en": '{0} is accepted and its brief #{1} names this item',
    },
    "unverified_auto_fixed": {
        "zh": '修复任务 {0} 已验收，它的任务说明 #{1} 写了「{2}」',
        "en": 'fix task {0} is accepted and its brief #{1} quotes "{2}"',
    },
    "unverified_auto_line": {"zh": '{0} 关闭（{1}）：{2}', "en": '{0} closed ({1}): {2}'},
    "unverified_replaced_note": {"zh": '由同类较新的 {0} 取代', "en": 'replaced by the newer {0} of the same kind'},
    "unverified_replaced_line": {
        "zh": '{0}（{1}）取代同类较旧的 {2} 项：{3}',
        "en": '{0} ({1}) replaces {2} older item(s) of the same kind: {3}',
    },
    "unverified_settled_post": {
        "zh": '[unverified] 留着的未验证项有变化：\n{0}\n关掉的项仍在 deliverable.json 的 closed_unverified 里，写明了原因。',
        "en": '[unverified] Kept unverified items changed:\n{0}\nClosed items stay in closed_unverified in deliverable.json, each with why.',
    },
    "unverified_send_defect": {
        "zh": '{0} 要指向本命令里用 --defect-task 或 --defect-send 处理的缺陷。',
        "en": '{0} must name a defect this command sends to a task with --defect-task or --defect-send.',
    },
    "new_task_short": {
        "zh": '--item-task 和 --defect-task 要写新任务做什么（至少 {0} 个字符），它会成为新任务的标题。',
        "en": '--item-task and --defect-task need what the new task does (at least {0} characters); it becomes the task\u2019s title.',
    },
    "defect_task_created": {
        "zh": '新建了 {0}：{1}。用 ens assign <成员> --task {0} 派出去。',
        "en": 'Created {0}: {1}. Hand it out with ens assign <member> --task {0}.',
    },
    "defect_head": {"zh": '发现缺陷 {0} 项：', "en": 'Defects found, {0}:'},
    "defect_member_only": {
        "zh": '--defect 是成员报告自己看到的缺陷用的；指挥看到的缺陷直接建任务（ens task）。',
        "en": '--defect is for a member reporting a defect it saw; a defect the conductor sees goes straight into a task (ens task).',
    },
    "defect_needs_task": {
        "zh": '--defect 要写在某个任务下：加 --task E-n（审阅的就写你审阅的那个任务）。',
        "en": '--defect needs a task: add --task E-n (a reviewer names the task it reviewed).',
    },
    "defect_post_help": {
        "zh": '你看到的一个缺陷（报错、失败、不对的行为；可重复写），验收前指挥要给它一个修复任务',
        "en": 'one defect you saw (an error, a failure, a wrong behaviour; repeatable); the conductor must give it a fix task before accepting',
    },
    "defect_no_such": {"zh": '没有缺陷 {0}：这个任务报了 {1} 个缺陷。', "en": 'There is no defect {0}: the task has {1} reported.'},
    "defect_twice": {"zh": '缺陷 {0} 写了不止一个决定。', "en": 'Defect {0} has more than one decision.'},
    "defect_bad_task": {
        "zh": '--defect-send 要写一个存在、没作废、没验收、不是本任务的任务编号（E-n），收到 {0}。',
        "en": '--defect-send needs the id of an existing task (E-n) that is not dropped, not accepted and not this one, got {0}.',
    },
    "defect_nothing_to_decide": {
        "zh": '{0} 没有报告缺陷，不用 --defect-task、--defect-send、--defect-not。',
        "en": '{0} has no reported defect; --defect-task, --defect-send and --defect-not do not apply.',
    },
    "defect_not_short": {
        "zh": '--defect-not 要写为什么这不是缺陷（至少 {0} 个字符）。',
        "en": '--defect-not needs why this is not a defect (at least {0} characters).',
    },
    "defect_head_refuse": {
        "zh": '{0} 上有人报告了缺陷。发现的缺陷不是「没验证的事」，不能留给用户：验收前每个缺陷要交给一个修复任务，或写明为什么不是缺陷。',
        "en": 'A defect was reported on {0}. A defect someone saw is not "something not verified" and cannot be left for the user: before accepting, send each defect to a fix task, or say why it is not a defect.',
    },
    "defect_source_declared": {"zh": '成员用 --defect 报的', "en": 'reported with --defect'},
    "defect_source_text": {"zh": '从正文里找出来的', "en": 'found in the text'},
    "defect_row": {"zh": 'D{0}. {1}（#{2}，{3}）', "en": 'D{0}. {1} (#{2}, {3})'},
    "defect_ph_task": {"zh": '修复任务：修什么、怎么复测', "en": 'fix task: what to fix and how to re-test'},
    "defect_ph_not": {"zh": '为什么这不是缺陷', "en": 'why this is not a defect'},
    "defect_tail": {
        "zh": '每个缺陷选一行：--defect-task 在同一条命令里新建修复任务，--defect-send 交给已有任务，--defect-not 写明不是缺陷（比如找错了句子）。几个缺陷一个任务修，写 --defect-task 1,2="…"。',
        "en": 'Pick one line for each defect: --defect-task makes the fix task in the same command, --defect-send gives it to an existing task, --defect-not says it is not a defect (for example a sentence found by mistake). For several defects fixed by one task, write --defect-task 1,2="...".',
    },
    "defect_line_task": {"zh": '缺陷 {0}（{1}）：新建 {2} 修复', "en": 'Defect {0} ({1}): new task {2} fixes it'},
    "defect_line_sent": {"zh": '缺陷 {0}（{1}）：交给 {2} 修复', "en": 'Defect {0} ({1}): sent to {2} to fix'},
    "defect_line_not": {"zh": '缺陷 {0}（{1}）：指挥判断不是缺陷：{2}', "en": 'Defect {0} ({1}): not a defect, the conductor says: {2}'},
    "item_task_help": {
        "zh": '未验证项 N 交给本命令新建的任务：编号=新任务做什么（成为标题）',
        "en": 'unverified item N sent to a task this command creates: N=what the new task does (its title)',
    },
    "defect_task_help": {
        "zh": '缺陷 N 交给本命令新建的修复任务：编号=修什么（成为标题；1,2= 一个任务修几个）',
        "en": 'defect N sent to a fix task this command creates: N=what to fix (its title; 1,2= for one task fixing several)',
    },
    "defect_send_help": {
        "zh": '缺陷 N 交给已有的任务修：编号=任务编号（E-n）',
        "en": 'defect N sent to an existing task to fix: N=task id (E-n)',
    },
    "defect_not_help": {
        "zh": '缺陷 N 不是缺陷：编号=为什么',
        "en": 'defect N is not a defect: N=why',
    },
    "unverified_task_help": {
        "zh": '关掉这个任务留下的全部未验证项',
        "en": 'close every open item this task left',
    },
    "unverified_close_no_task": {"zh": '{0} 没有留着的未验证项。', "en": '{0} has no open unverified item.'},
    "unverified_close_none": {"zh": '要写关哪些项：U-n（可写几个），或 --task E-n。', "en": 'Name the items to close: U-n (several allowed), or --task E-n.'},
    "unverified_close_usage": {
        "zh": '写法：ens unverified U-1 U-4 "证据"，或 ens unverified --task E-n "证据"；证据只写一段，放在最后。',
        "en": 'Usage: ens unverified U-1 U-4 "evidence", or ens unverified --task E-n "evidence"; one piece of evidence, last.',
    },
    "unverified_closed_many": {
        "zh": '[unverified] 已验证 {0} 项：\n{1}\n证据：{2}',
        "en": '[unverified] {0} item(s) verified:\n{1}\nEvidence: {2}',
    },
    "unverified_owner_user": {"zh": '等用户', "en": 'the user'},
    "unverified_owner_conductor": {"zh": '指挥（原任务 {0} 已放弃）', "en": 'the conductor (task {0} was dropped)'},
    "unverified_owner_nobody": {"zh": '没人负责', "en": 'nobody'},
    "unverified_list_also": {"zh": '  之后又出现在：{0}', "en": '  reported again in: {0}'},
    "unverified_line_left": {
        "zh": '未验证项 {0}（{1}）：留给用户验证：{2}',
        "en": 'Unverified item {0} ({1}): left for the user to check: {2}',
    },
    "unverified_undeclared": {
        "zh": '提示：完成帖没有声明未验证项（没用 --unverified / --all-verified），正文里也没找到「未验证」之类的话。',
        "en": 'Note: the done post did not declare unverified items (no --unverified or --all-verified) and its text has no phrase such as "not verified".',
    },
    "unverified_close_unknown": {
        "zh": '没有 {0} 这一项。现在留着的：{1}',
        "en": 'There is no item {0}. Open now: {1}',
    },
    "unverified_closed_post": {
        "zh": '[unverified] {0} 已验证：{1}\n证据：{2}',
        "en": '[unverified] {0} is verified: {1}\nEvidence: {2}',
    },
    "unverified_list_none": {"zh": '没有留着的未验证项。', "en": 'No unverified items are left open.'},
    "unverified_list_head": {"zh": '留着的未验证项 {0} 项：', "en": 'Unverified items left open: {0}'},
    "unverified_list_row": {
        "zh": '- {0}（{1}，{4}）{2}。说明：{3}',
        "en": '- {0} ({1}, {4}) {2}. Note: {3}',
    },
    "unverified_deliverable": {"zh": '未验证 {0} 项留着：{1}', "en": '{0} unverified left open: {1}'},
    "unverified_help": {"zh": '列出或关掉留着的未验证项', "en": 'list or close unverified items left open'},
    "unverified_post_help": {
        "zh": '[done] 帖：一件没验证的事（可重复写）',
        "en": 'on a [done] post: one thing you did not verify (repeatable)',
    },
    "all_verified_help": {
        "zh": '[done] 帖：没有任何没验证的事',
        "en": 'on a [done] post: there is nothing you did not verify',
    },
    "item_verified_help": {
        "zh": '未验证项 N 已由指挥验证：编号=打开或运行了什么、看到了什么',
        "en": 'unverified item N verified by the conductor: N=what you opened or ran and saw',
    },
    "item_send_help": {
        "zh": '未验证项 N 交给已有任务验证：编号=任务编号（E-n），或 D1 表示本命令为缺陷 1 建或指定的任务',
        "en": 'unverified item N sent to an existing task to verify: N=task id (E-n), or D1 for the task this command makes or names for defect 1',
    },
    "item_left_help": {
        "zh": '未验证项 N 留给用户验证：编号=做什么；通过：看到什么算通过（可加 打开：网址或版本）',
        "en": 'unverified item N left for the user to check: N=what to do; pass: what a pass looks like (optionally open: URL or build)',
    },
    "item_later_help": {
        "zh": '未验证项 N 记成建议或以后的事，不算等用户处理：编号=说明',
        "en": 'unverified item N kept as a suggestion or follow-up, not waiting for the user: N=text',
    },
    "unverified_user_help": {
        "zh": '看板上的按钮用：以用户的名义关掉留给用户验证的项（看过，没问题）',
        "en": 'for the board’s buttons: close checks left for the user in the user’s name (looked, fine)',
    },
    "unverified_problem_help": {
        "zh": '和 --user 一起：用户发现有问题，这段话点名转给指挥',
        "en": 'with --user: the user found something wrong; these words go to the conductor as a mention',
    },
    "unverified_all_help": {
        "zh": '和 --user 一起：这些都不用验证了，关掉全部留给用户验证的项，记成用户的决定',
        "en": 'with --user: none of these need checking; closes every check left for the user, recorded as the user’s decision',
    },
    "unverified_user_terminal": {
        "zh": '--user 是看板上用户点的按钮用的，成员和指挥不能替用户点。指挥关项要写证据：ens unverified U-n "证据"；用户在对话里说看过了，就写 ens unverified U-n "用户在对话里说：…"。',
        "en": '--user is for the buttons the user clicks on the board; members and the conductor cannot click them for the user. The conductor closes items with evidence: ens unverified U-n "evidence"; when the user says in the conversation that they checked it, write ens unverified U-n "the user said: ...".',
    },
    "unverified_user_usage": {
        "zh": '写法：ens unverified U-n --user（看过，没问题）、ens unverified U-n --user --problem "用户的话"（有问题）、ens unverified --all --user（这些都不用验证了）。',
        "en": 'Usage: ens unverified U-n --user (looked, fine), ens unverified U-n --user --problem "the user’s words" (something is wrong), ens unverified --all --user (none of these need checking).',
    },
    "unverified_user_unknown": {
        "zh": '没有留给用户验证的 {0}。现在留给用户的：{1}',
        "en": 'There is no check {0} left for the user. Left for the user now: {1}',
    },
    "unverified_user_problem_empty": {"zh": '「有问题」要写用户看到了什么。', "en": '"Something is wrong" needs what the user saw.'},
    "unverified_user_ok_note": {"zh": '用户在看板上点了「看过，没问题」', "en": 'checked by the user: "Looked, fine" on the board'},
    "unverified_user_problem_note": {"zh": '用户在看板上点了「有问题」：{0}', "en": 'the user clicked "Something is wrong" on the board: {0}'},
    "unverified_user_none_note": {"zh": '用户在看板上决定这些都不用验证了', "en": 'the user decided on the board that none of these need checking'},
    "unverified_user_ok_post": {
        "zh": '[unverified] 用户看过，没问题，关掉 {0} 项：\n{1}',
        "en": '[unverified] The user checked it and it is fine; {0} item(s) closed:\n{1}',
    },
    "unverified_user_problem_post": {
        "zh": '@{3} [unverified] 用户验证时发现有问题，关掉 {0} 项：\n{1}\n用户说：{2}\n请给它建修复任务，修好后告诉用户。',
        "en": '@{3} [unverified] The user found something wrong while checking; {0} item(s) closed:\n{1}\nThe user said: {2}\nGive it a fix task, and tell the user once it is fixed.',
    },
    "unverified_user_none_post": {
        "zh": '[unverified] 用户决定这些都不用验证了，关掉 {0} 项：\n{1}',
        "en": '[unverified] The user decided none of these need checking; {0} item(s) closed:\n{1}',
    },
    "unverified_user_none_said": {
        "zh": '这些都不用验证了（在看板上关掉了 {0} 项：{1}）',
        "en": 'None of these need checking (closed {0} item(s) on the board: {1})',
    },
    "unverified_checks_head": {
        "zh": '留给用户验证的 {0} 项（用户在看板上点「看过，没问题」或「有问题」关掉）：',
        "en": 'Checks left for the user, {0} (the user closes them on the board with "Looked, fine" or "Something is wrong"):',
    },
    "unverified_check_row": {"zh": '- {0}（{1}，没验证的：{3}）做：{2}', "en": '- {0} ({1}, not verified: {3}) do: {2}'},
    "unverified_check_kinds": {"zh": '［{0}］', "en": ' [{0}]'},
    "unverified_check_open": {"zh": '  打开：{0}', "en": '  open: {0}'},
    "unverified_check_open_none": {"zh": '没写，成果里也没记打开方式', "en": 'not written, and no way to open the result is recorded'},
    "unverified_check_pass": {"zh": '  通过：{0}', "en": '  pass: {0}'},
    "unverified_check_pass_none": {
        "zh": '没写（这一项留下时还不要求写通过标准）',
        "en": 'not written (the item was kept before a pass had to be written)',
    },
    "unverified_ideas_head": {
        "zh": '建议和以后可做的 {0} 条（不算等用户处理）：',
        "en": 'Suggestions and follow-ups, {0} (not waiting for the user):',
    },
    "unverified_idea_row": {"zh": '- {0}（{1}）{2}', "en": '- {0} ({1}) {2}'},
    "unverified_moved_line": {
        "zh": '{0} 项读起来是建议或以后的事，挪进「建议」，不再算等用户验证：{1}',
        "en": '{0} item(s) read like suggestions or follow-ups; moved to suggestions, no longer waiting for the user: {1}',
    },
    "item_arg": {"zh": '事项', "en": 'ITEM'},
    "item_pair_arg": {"zh": '编号=说明', "en": 'N=TEXT'},
    "unverified_close_arg": {"zh": 'U-n', "en": 'U-n'},
    "unverified_evidence_arg": {"zh": '证据', "en": 'evidence'},
    "tickets_set_no_task": {"zh": '没有任务关联', "en": 'no task linked'},
    "tickets_set_line": {
        "zh": '{0}：{1} → {2}（指挥决定；关联任务 {3}）原因：{4}',
        "en": '{0}: {1} → {2} (the conductor’s decision; linked tasks {3}) Reason: {4}',
    },
    "tickets_set_same": {
        "zh": '{0}：保持 {1}（指挥决定；关联任务 {2}）原因：{3}',
        "en": '{0}: stays {1} (the conductor’s decision; linked tasks {2}) Reason: {3}',
    },
    "tickets_set_assignee": {"zh": '{0} 的 Assignee：{1} → {2}', "en": 'Assignee of {0}: {1} → {2}'},
    "tickets_no_assignee": {"zh": '{0} 这类记录没有 Assignee 字段，不能用 --assignee。',
                            "en": 'The record type of {0} has no Assignee field, so --assignee cannot be used.'},
    "ticket_assignee_help": {"zh": '同时设这张票的 Assignee；给空字符串 "" 清掉它',
                             "en": 'Also set the ticket\'s Assignee; "" clears it'},
    "tickets_set_reason": {"zh": 'ens ticket 要写原因：放在最后，或用 --reason "原因"。',
                           "en": 'ens ticket needs a reason: put it last, or use --reason "the reason".'},
    "ticket_reason_not_option": {
        "zh": '工单的原因没有 --note 和 --why，用 --reason：`ens ticket 工单=状态 [工单=状态 ...] --reason "原因"`。',
        "en": 'ens ticket has no --note or --why; the reason goes in --reason: `ens ticket TICKET=STATE [TICKET=STATE ...] --reason "the reason"`.'},
    "ticket_reason_help": {"zh": '原因（写进看板）；也可以不用这个选项，写在最后一个位置参数',
                           "en": 'The reason (posted on the board); or leave this out and put the reason last'},
    "ticket_reason_arg": {"zh": '原因', "en": 'TEXT'},
    "ticket_examples": {
        "zh": ('例子：\n'
               '  ens ticket 014=open 015=open --reason "用户说这两张先重开"\n'
               '  ens ticket 014=done --reason "用户看过面板" --user-accepted Q-7'),
        "en": ('Examples:\n'
               '  ens ticket 014=open 015=open --reason "the user said reopen both"\n'
               '  ens ticket 014=done --reason "the user checked the panel" --user-accepted Q-7')},
    "ticket_set_action": {"zh": '改工单状态', "en": 'set a ticket’s state'},
    "ticket_set_help": {"zh": '改一张或几张工单的状态并说明原因（只有指挥能用）',
                        "en": 'Set the state of one or more tickets, with one reason (conductor only)'},
    "ticket_set_words_help": {"zh": '工单=状态（可以几个）；原因写在最后（写进看板），或用 --reason',
                              "en": 'TICKET=STATE (one or more); the reason goes last (posted on the board), or use --reason'},
    "ticket_words_arg": {"zh": '工单=状态 … 原因', "en": 'TICKET=STATE ... REASON'},
    "tickets_how_deliver": {
        "zh": '写明新状态（--ticket-state 工单=状态），或者保持原状并说明原因（--ticket-keep 工单="原因"），再运行 ens accept {0}。',
        "en": 'Give the new state (--ticket-state TICKET=STATE), or keep it with a reason (--ticket-keep TICKET="reason"), and run ens accept {0} again.',
    },
    "tickets_how_return": {
        "zh": '写明新状态（--ticket-state 工单=状态），或者保持原状并说明原因（--ticket-keep 工单="原因"），再运行 ens return {0}。',
        "en": 'Give the new state (--ticket-state TICKET=STATE), or keep it with a reason (--ticket-keep TICKET="reason"), and run ens return {0} again.',
    },
    "tickets_how_drop": {
        "zh": '写明新状态（--ticket-state 工单=状态，例如退回待做或暂缓），或者保持原状并说明原因（--ticket-keep 工单="原因"），再运行 ens drop {0}。',
        "en": 'Give the new state (--ticket-state TICKET=STATE, such as back to open or deferred), or keep it with a reason (--ticket-keep TICKET="reason"), and run ens drop {0} again.',
    },
    "tickets_user_note": {
        "zh": '{0} 用户验收（合奏 {1} 的 {2}）：「{3}」',
        "en": '{0} accepted by the user (ensemble {1}, {2}): “{3}”',
    },
    "tickets_parent_counts": {
        "zh": '上级记录 {0} 的子项：推进中 {1}，已完成 {2}，暂缓 {3}，取消或被替代 {4}，状态不明 {5}',
        "en": 'Children of the parent record {0}: {1} advancing, {2} finished, {3} deferred, {4} cancelled or superseded, {5} unknown',
    },
    "tickets_missing_title": {"zh": '（找不到这张票）', "en": '(ticket not found)'},
    "tickets_kept_reason": {"zh": '保持原状', "en": 'kept'},
    "tickets_set_by_conductor": {"zh": '指挥改过', "en": 'set by the conductor'},
    "tickets_linked": {"zh": '关联工单：{0}', "en": 'Tickets: {0}'},
    "tickets_column": {"zh": '工单', "en": 'tickets'},
    "tickets_title": {"zh": '标题', "en": 'title'},
    "tickets_tasks": {"zh": '任务', "en": 'tasks'},
    "tickets_notes": {"zh": '说明', "en": 'notes'},
    "tickets_empty": {"zh": '还没有任务关联工单。用 ens add/assign --ticket 关联；--all 列出系统里全部未结的票。',
                      "en": 'No task is linked to a ticket yet. Link one with ens add/assign --ticket; --all lists every unfinished ticket.'},
    "tickets_help": {"zh": '列出任务关联的工单、它们的状态、在做它们的任务和两边不一致的地方（只读）',
                     "en": 'List linked tickets, their states, the tasks on them and where the two disagree (read-only)'},
    "tickets_all_help": {"zh": '也列出没有关联任务、还没结的票', "en": 'Also list unfinished tickets no task is linked to'},
    "ticket_option_help": {"zh": '这个任务做的工单（工单号或路径，可重复）；只有写了它才关联，任务说明里写到的工单号不关联',
                           "en": 'A ticket this task works on (id or path; repeatable); only this links a ticket, ids written in the brief are not linked'},
    "ticket_state_help": {"zh": '把关联工单写成这个状态：工单=状态（可重复）',
                          "en": 'Write this state into a linked ticket: TICKET=STATE (repeatable)'},
    "ticket_despite_help": {"zh": '关联一张被前置挡住的工单，但不开工、不改它的状态：工单=原因（可重复；不用再加 --ticket；没被挡住的工单照常关联并开工）',
                            "en": 'Link a ticket that unfinished prerequisites block, without starting it: TICKET=REASON (repeatable; no --ticket needed beside it; an unblocked ticket is linked and started as usual)'},
    "ticket_keep_help": {"zh": '关联工单保持原状，并说明原因：工单=原因（可重复）',
                         "en": 'Leave a linked ticket as it is, with the reason: TICKET=REASON (repeatable)'},
    "user_accepted_help": {"zh": '用户说验收的出处：said:N（ens said 条目号）、Q-N（用户回答过的看板问题）或 reply:ID（工单系统里的回复）；原话由 ens 引用，不收直接打的字，也不收「继续」「好」这类单个词。写 done 这类要用户验收的状态时必须给',
                           "en": 'Where the user said it: said:N (an `ens said` entry), Q-N (a board question the user answered) or reply:ID (a reply in the ticket system); ens quotes the words, so typed words and one-word answers such as “continue” or “ok” are refused. Required for states such as done that need the user’s acceptance'},
    "ask_ticket_help": {"zh": '问题关于哪张工单的内容：问题放进工单系统的提问里，用户在那里回答；不写则在看板回答',
                        "en": 'The ticket whose content the question is about: it goes into the ticket system and the user answers there; without it the question is answered on the board'},
    "tickets_ask_where": {"zh": '这个问题在 {0} 等用户回答；用户答了，看板自动记下。',
                          "en": 'The question waits for the user in {0}; when the user answers, the board records it.'},
    "tickets_ask_board": {"zh": '这个问题在合奏看板上回答（按钮或 ens answer）。要问的是某张工单的内容、想让用户在工单系统里答，加 --ticket 工单号 重问。',
                          "en": 'The question is answered on the ensemble board (buttons or ens answer). If it is about a ticket\'s content and should be answered in the ticket system, ask again with --ticket ID.'},
    "tickets_ask_board_linked": {"zh": '这个问题在合奏看板上回答（按钮或 ens answer）；任务关联的工单没有让它进工单系统，只有写明 --ticket 工单号 才会。要问的是工单内容，加 --ticket 重问。',
                                 "en": 'The question is answered on the ensemble board (buttons or ens answer). The task\'s linked tickets do not send it to the ticket system; only --ticket ID does. If it is about a ticket\'s content, ask again with --ticket ID.'},
    "tickets_ask_failed": {"zh": '没能把问题放进工单系统：{0}。问题只在看板上。',
                           "en": 'Could not put the question into the ticket system: {0}. It is on the board only.'},
    "tickets_answer_elsewhere": {"zh": '{0} 要在 {1} 回答，回答后看板自动记下。',
                                 "en": '{0} is answered in {1}; the board records the answer automatically.'},
    "tickets_answered_via": {"zh": '工单系统', "en": 'ticket system'},
    "tickets_clarify": {
        "zh": '用户在 {1} 对 {0} 要求澄清：「{2}」。问题仍开着：用 ens ask --ticket 换个问法再问。',
        "en": 'In {1} the user asked to clarify {0}: “{2}”. The question stays open: ask again with ens ask --ticket.',
    },
    "ticket_arg": {"zh": '工单', "en": 'TICKET'},
    "ticket_pair_arg": {"zh": '工单=状态', "en": 'TICKET=STATE'},
    "ticket_keep_arg": {"zh": '工单=原因', "en": 'TICKET=REASON'},
    "user_words_arg": {"zh": '出处', "en": 'SOURCE'},
    "tickets_user_words_line": {"zh": '用户验收原话：「{0}」', "en": 'The user accepted with: “{0}”'},
    "tickets_ack_failed": {"zh": '{0} 的回答已记到看板，但没能在工单系统里声明已读：{1}',
                           "en": 'The answer to {0} is on the board, but its receipt could not be declared in the ticket system: {1}'},
})

AGENT_MESSAGES.update({
    "tickets_guide_head": (
        "## Ticket system\n\n"
        "This project keeps its work in a ticket system: {0}. Keeping its tickets current is the conductor's job: "
        "ens writes a ticket's state only when you link the ticket with `--ticket` or decide its state yourself."
    ),
    "tickets_guide_tools": (
        "- `ens tickets` lists linked tickets, the tasks on them and where the two disagree. The scribe reminds "
        "you when a ticket contradicts a decision ens has on record (what it wrote, or what you kept or set) "
        "for more than 10 minutes. Where nothing is on record (for example a task accepted before accept asked "
        "for a decision), `ens tickets` shows a neutral note and the scribe stays quiet. `ens ticket T=STATE "
        "\"reason\" [--assignee NAME]` corrects or reopens a ticket outside accept, or records that its "
        "current state is right (nothing is written then), sets the Assignee where the record has one "
        "(`--assignee \"\"` removes it), keeps ens's record in step and posts one board line. It takes several "
        "`T=STATE` pairs with one reason and one `--user-accepted`, and works on tickets no task is linked to "
        "(tickets the user approved closing): do that yourself with `ens ticket`, in one call, instead of "
        "adding a member for it. Write a ticket and its state as one word (`T-1=done`); `T-1 done` is refused "
        "with the corrected command. When a name matches no record, the refusal lists records with similar "
        "names, or says there is none.\n"
        "- The ticket files and record documents (Map, Spec, indexes) the project's board reads are the ones in "
        "your directory. A member in its own worktree edits a copy the board shows only after a merge, and "
        "goes around the rules above: do not ask such a member to change ticket states or record documents. "
        "Ticket states: `ens ticket`. Record documents: write them yourself, or add a member with "
        "`--workspace inherit`. `ens add` and `ens assign` warn when a brief looks like that; `ens accept` and "
        "`ens land` name the record files a branch changes. A brief that bans touching the records or only lists "
        "them to read does not trigger the warning."
    ),
    "tickets_parent_settled": (
        "No other child of the parent is still advancing: ask the user what the parent's state should be "
        "(`ens ask --ticket …`). Do not change it yourself."
    ),
    "tickets_parent_advancing": "Other children of the parent are still advancing or unverifiable: leave the parent as it is.",
    "tickets_remind_head": "[tickets] Linked tickets and their tasks have disagreed for more than 10 minutes:",
    "tickets_remind_row": "- {0} is {1} while {2} is {3}: {4}",
    "tickets_remind_more": "- {0} more: run `ens tickets`.",
    "tickets_why_working": "the task is being worked on, so the ticket should be in progress (a decision ticket: claimed)",
    "tickets_why_reported": "the task reported done, so the ticket should be in progress or in review",
    "tickets_why_accepted": "the task was accepted, so the ticket should be in review or done",
    "tickets_why_dropped": "the task was dropped and no other task works on the ticket",
    "tickets_why_unknown": "the ticket's state cannot be read",
    "tickets_member_head": (
        "Tickets this task works on. The ticket file is the truth: read it, its parent and the evidence of its "
        "prerequisites before you start. The conductor keeps each ticket's state (ens writes it into the "
        "project's directory without committing). Do not edit the ticket file's field block (the Status, "
        "Assignee and other field lines under the title), and do not commit changes to a ticket file: a merge "
        "would overwrite what ens wrote. Even if the brief lists a ticket file among your files, leave the "
        "ticket file alone. Put your evidence and results in your own files and in your [done] post, and say "
        "there what you would have recorded in each ticket (the state you think it should have, and why); the "
        "conductor writes it."
    ),
    "tickets_member_unlinked": (
        "This project keeps its work in a ticket system: {0}. The conductor keeps the tickets' states and the "
        "record files under `{1}`: ens writes them in the conductor's directory, where the project's board reads "
        "them. If you work in your own worktree, do not edit or commit files under `{1}` (ticket states, Map, "
        "Spec, indexes): the board would show nothing until a merge, and the merge would overwrite what ens "
        "wrote. Say in your [done] post what you would have recorded, and the conductor writes it."
    ),
    "tickets_member_rule": (
        "- Tickets: if your task lists tickets, the conductor keeps their state and ens writes it. Do not edit a "
        "ticket file's field block (Status, Assignee and the other field lines under the title) or commit "
        "changes to a ticket file. In your [done] post, say what you would have recorded in each ticket. "
        "A ticket id that only appears in your brief, without being listed as a ticket this task works on, is "
        "context: your task does not move it."
    ),
    "tickets_why_lost": ("ens wrote {0} here, but the file now says {1} (a merge or an edit put an earlier state "
                         "back)"),
    "tickets_why_lost_assignee": ("ens wrote Assignee {2} here, but the file now says {3} (a merge or an edit "
                                  "changed it)"),
    "tickets_member_row": "- {0} ({1}, {2}): {3}",
    "tickets_member_blocked": "  unfinished prerequisites: {0}",
})


MESSAGES.update({
    "model_cause_dns": {"zh": "网络连不上模型服务（DNS 解析失败）", "en": "the network cannot reach the model service (DNS lookup failed)"},
    "model_cause_timeout": {"zh": "连接模型服务超时", "en": "the connection to the model service timed out"},
    "model_cause_reset": {"zh": "和模型服务的连接被断开", "en": "the connection to the model service was dropped"},
    "model_cause_other": {"zh": "向模型服务发的请求失败了", "en": "the request to the model service failed"},
    "model_cause_mixed": {"zh": "向模型服务发的请求失败了（原因不止一种）", "en": "requests to the model service failed (more than one cause)"},
    "model_cause_stuck": {"zh": "一次请求超过 {0} 分钟没有任何进展（没有报错，终端还显示在工作）",
                          "en": "one request has made no progress for over {0} minutes (no error, but the terminal still says working)"},
    "model_short_dns": {"zh": "DNS 解析失败", "en": "DNS lookup failed"},
    "model_short_timeout": {"zh": "连接超时", "en": "connection timed out"},
    "model_short_reset": {"zh": "连接被断开", "en": "connection dropped"},
    "model_short_other": {"zh": "请求失败", "en": "request failed"},
    "model_short_stuck": {"zh": "超过 {0} 分钟没进展", "en": "no progress for {0} min"},
    "model_failing_post": {
        "zh": "{0} 位 agent 向模型服务发的请求没有成功：{1}，从 {2} 起，{3}。场记没有往它们的终端里打字；网络恢复后它们不一定自己接着干，请看看是否需要对话里说一声「继续」。",
        "en": "{0} agent(s) cannot get answers from the model service: {1}, since {2}; {3}. The scribe typed nothing into their terminals. They may not resume by themselves once the network is back; you may need to tell them to continue.",
    },
    "model_network_back_post": {"zh": "网络在 {0} 恢复了，上面那条提醒撤掉。已经停下的 agent 会各收到一条点名，请它们接着干。", "en": "The network came back at {0}. The notice above is withdrawn. Each agent that stopped on the error gets one mention asking it to continue."},
    "model_recovered_post": {"zh": "向模型服务发的请求恢复了，上面那条提醒撤掉。", "en": "Requests to the model service work again. The notice above is withdrawn."},
})
