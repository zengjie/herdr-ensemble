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
    "survey_fast_accepts": {"zh": "完成帖发出后不满两分钟就验收，且其间没有审阅成员或只读成员看过的任务：{0} 个",
                            "en": "Tasks accepted under two minutes after the done post with no reviewer or look member in between: {0}"},
    "survey_returned_tasks": {"zh": "退回至少两次的任务", "en": "Tasks returned at least twice"},
    "survey_unread_mentions": {"zh": "至少 30 分钟未读的点名", "en": "Mentions unread for at least 30 minutes"},
    "survey_unacted_done": {"zh": "指挥至少 30 分钟未处理的交付", "en": "Deliveries awaiting conductor action for at least 30 minutes"},
    "survey_nearby_openings": {"zh": "一小时内在同一目录开的合奏", "en": "Ensembles opened in the same directory within an hour"},
    "survey_missing_scope": {"zh": "仍在进行且没有范围记录的合奏", "en": "Open ensembles with no scope record"},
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
    "request_help": {"zh": "用户原话，写 - 从标准输入读取", "en": "Verbatim user request. Use - to read stdin."},
    "done_when_help": {"zh": "用一两句话说明怎样才算完成", "en": "What counts as done, in one or two sentences."},
    "left_out_help": {"zh": "不做的部分及原因，没有则填「无」。新的或改过的一条要等用户同意才生效",
                      "en": "What is left out and why. Enter “nothing” if all is included. A new or changed line takes effect only after the user agrees."},
    "left_out_user_said_help": {"zh": "--left-out 是用户在对话里亲口说的：照用户的话记下，不再问用户",
                                "en": "The --left-out text is what the user said in the conversation. Record it as the user's words and ask no question."},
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
    "scope_required": {"zh": "请同时填写 --request、--done-when 和 --left-out，三项都不能为空。",
                       "en": "Provide --request, --done-when and --left-out together. None can be blank."},
    "scope_missing": {"zh": "尚未记录范围。请指挥先运行 ens scope --request … --done-when … --left-out …",
                      "en": "Scope missing. The conductor must run ens scope --request … --done-when … --left-out … first."},
    "scope_text": {"zh": "用户原话：{0}\n完成标准：{1}\n不做的部分：{2}",
                   "en": "User request: {0}\nDone when: {1}\nLeft out: {2}"},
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
        "zh": 'ens new 要在 hc 终端里运行：它把当前终端登记为指挥，但环境里没有 HC_TERMINAL_ID',
        "en": 'Run ens new in an hc terminal. It needs HC_TERMINAL_ID to register the conductor.',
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
        "zh": "合奏 {0} 仍由终端 {1} 指挥。如果这是另一项必须和它分开的工作，请使用 ens new --separate；之后同一用户在本终端的请求用 ens new 接着这场新合奏。",
        "en": "Ensemble {0} still has a conductor in terminal {1}. If this is a different piece of work that must stay apart from it, use ens new --separate. Later requests from the same user in this terminal then continue that new ensemble with plain ens new.",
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
        "zh": "注意：终端 {0} 已在本目录指挥合奏 {1}（{2}），--separate 又开了第二场 {3}。如果这次请求是同一用户工作的延续，请改为接着 {1}：先运行 ens end -e {3}，再运行 ens new -e {1} 并带上新的三项范围。",
        "en": "Note: terminal {0} already conducts ensemble {1} in this directory ({2}), and --separate started a second one, {3}. If this request continues the same user's work, continue {1} instead: run ens end -e {3}, then ens new -e {1} with the new scope fields.",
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
        "zh": "终端 {0} 在本目录指挥合奏 {1}。同一用户之后的请求用 ens new 接着这场，不要加 --separate。",
        "en": "Terminal {0} conducts ensemble {1} in this directory. ens new continues it for later requests from the same user; do not pass --separate.",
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
        "zh": 'claude、codex、agy、pi、grok，或任何一条命令行，例如 "aider --yes"；首条消息接在最后',
        "en": 'claude, codex, agy, pi, grok, or a full command such as "aider --yes". The first message is appended.',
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
    "workspace_parallel_editors": {
        "zh": "多个会改文件的成员共用指挥目录。构建和测试会读到彼此未完成的改动，提交须由指挥协调，成员的 agent 可能拒绝执行提交。省略 --workspace inherit 可使用独立工作区。",
        "en": "Multiple file-changing members share the conductor’s directory. Builds and tests will see each other’s unfinished edits. The conductor must coordinate commits, and a member’s agent may refuse to commit. Omit --workspace inherit to use separate worktrees.",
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
    "accept_help": {"zh": '指挥接受一个已报告完成的任务', "en": 'Accept a reported task as conductor'},
    "return_help": {"zh": '指挥打回一个已报告完成的任务，并告诉负责人原因', "en": 'Return a reported task and tell its owner why'},
    "reason_help": {"zh": '原因；省略或写 - 时从标准输入读', "en": 'Reason. Omit or use - to read from stdin.'},
    "land_help": {
        "zh": '必要时变基，检查后快进合入成员分支，再检查一次',
        "en": 'Rebase if needed, check, fast-forward the member’s branch into the base, and check again',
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
    "guide_notice_log": {"zh": '指挥说明和指挥上次读的不同，已提醒指挥（版本 {0}）',
                         "en": 'Conductor guidance differs from what the conductor last read; notified the conductor (build {0}).'},
    "guide_changes_help": {
        "zh": '只打印和你上次读的不同的段落；没有上次的记录时打印全文',
        "en": 'Print only the sections that differ from what you last read, or the whole guide if there is no earlier copy',
    },
    "guide_changes_all": {"zh": '没有你上次读的记录，下面是全文。', "en": 'No earlier copy of what you read. The whole guide follows.'},
    "guide_changes_none": {"zh": '和你上次读的一样，没有改动。', "en": 'No changes since you last read the guide.'},
    "guide_changes_removed": {"zh": '已删掉的段落：{0}', "en": 'Removed section: {0}'},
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
    "heredoc_residue": {
        "zh": '文字的最后一行是 {0}，像是 heredoc 的结束词后面接了别的命令，没有发布。结束词必须单独占一行，下一条命令另起一行。',
        "en": 'The last line is "{0}", a heredoc terminator followed by something else, or alone because the heredoc did not close. Nothing was published or saved. The terminator must stand alone on its own line; put the next command on a new line.'},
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
        "zh": '成员名字 {0!r} 不合规：只能用小写字母、数字、- 和 _，以字母或数字开头，最多 24 个字符',
        "en": 'Invalid member name {0!r}. Use up to 24 lowercase letters, digits, hyphens or underscores. Start with a letter or digit.',
    },
    "empty_brief": {"zh": '任务说明是空的', "en": 'The task brief cannot be empty.'},
    "name_taken": {
        "zh": '名字 {0} 在这场合奏里已经用过，换一个，比如 {1}',
        "en": 'This ensemble has already used the name {0}. Choose another name, such as {1}.',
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
    "escalate": {
        "zh": '{0}，{1} 经提醒仍未回复，hc 状态为 {2}。请检查配额或权限对话框。',
        "en": '{0}, {1} has not responded, even after a reminder. Its hc status is {2}. Check for quota limits or a permission prompt.',
    },
    "reminder": {"zh": '{0}一直在等你回复，请看这条点名。', "en": '{0}, your reply has been pending. Please check the mention.'},
    "progress": {"zh": '{0} 读到 #{1}，最后发帖 #{2}', "en": '{0} read through #{1}, last posted at #{2}'},
    "none": {"zh": '无', "en": 'none'},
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
        "zh": '{0} 有未提交或未合入 {1} 的改动。请先提交并用 ens land 合入；确定要丢弃才用 --force',
        "en": '{0} has uncommitted changes or changes not merged into {1}. Commit and run ens land first. Use --force only to discard the changes.',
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
    "land_check_exit": {"zh": '检查命令退出码 {0}', "en": 'check command exit code {0}'},
    "land_check_failed_exit": {"zh": '检查命令失败，退出码 {0}', "en": 'check command failed with exit code {0}'},
    "land_check_not_run": {"zh": '尚未运行', "en": 'did not run'},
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
    "ctx_reminder2": {
        "zh": '{0} 的对话已有约 {1} token（{2}{3} 次模型调用，压缩过 {4} 次），超过了 {5}，到了窗口的 85%。'
              '再往上这个程序会自动压缩，压缩会丢细节。建议现在就让它写交接说明换人：`ens rotate {0}`（它现在的任务 {6}）。'
              '不换的话，它的对话回到 {5} 以下之前这条提醒不会再发。{7}',
        "en": '{0}’s conversation now holds about {1} tokens ({2}{3} model calls, compacted {4} times), over {5}, '
              '85% of its window. Beyond this the program compacts the conversation by itself, and compaction loses detail. '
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
}


# 只给 agent 看的文字，只写英文一份。其中随合奏语言变化的只有 language_rule 那一行。
AGENT_MESSAGES = {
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
- Run `ens read` after each step and before posting `[done]`. Repeat until you have read all mentions.
- Put the `--task` option outside the message quotes, for example `ens post --task {task} "@conductor [done] Finished"`.
- Start each post with @ followed by the one person who needs to act, for example `@conductor`. Each extra mention triggers another turn.
- To refer to a name, code, a package name, a CSS rule, or all without notifying anyone, omit @ or put the text in backticks.
- For work ready to merge, put `[checkpoint]` after the mention. Use `[done]` when finished. Include the checks you ran and their results in both.
- Cite another post by number, such as `#12`. Do not paraphrase it or paste a whole post into yours. To read post 12 in full, run `ens show 12`; `ens show E-n` gives a task's state, owner, brief and later post numbers.
- Write long output (test logs, diffs, search results) to a file and post only the path and the conclusion.
- Do not re-read a large file that has not changed; read only the parts that did. The longer a conversation gets, the more old content can interfere with later judgment.
- Post when finished or blocked, then end your turn. To wait for another mention, use `ens wait`, then `ens read` when notified. Do not poll the board.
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
    "left_out_pending": ("\nThe scope's Left out line is only the conductor's proposal, and the user has not agreed to it: {0} "
                         "Until the user agrees, do not narrow the work by it. Follow the user's request as written: {1}"),
    "assignment": "You own task {0}. Your brief appears below and in board post #{1}.",
    "accepted_assignment": "Task {0} has already been accepted.",
    "return_after_post": ("The member was already told at post #{0}. A return right after a post costs the member an extra turn; "
                          "next time put the correction in the return reason alone."),
    "fast_accept": ("This acceptance came {0} seconds after the done post.\n"
                    "If the user will see, hear or use this result, open it yourself the way they will before reporting it as done; "
                    "a member's report is evidence, not the result."),
    "post_to_accepted": ("{0} is accepted, so this post does not reopen it. New work needs a new task: `ens add --task` or `ens task`."),
    "accepted_wait": "Do not redo the accepted task. Wait for the next mention from the conductor.",
    "handoff_intro": (
        "\n\nYou are the replacement, and the previous member's conversation did not come with you. "
        "Its handoff note (board #{0}) in full:\n\n{1}\n\n"
        "Earlier history is on the board. Use `ens read --task {2}` when you need it; do not read it all."),
    "nonote_intro": (
        "\n\nYou are the replacement. The previous member got stuck and left no handoff note, and its conversation "
        "did not come with you. Start from the changes in the working directory (git status, git diff) and the posts "
        "for this task: `ens read --task {0}`. Ask `@conductor` when unsure."),
}


# ens setup 的文字。原来在 setup.py 里注册，挪到这里，命令行建参数表时就不必导入 setup.py（连带 dataclasses）
MESSAGES.update({
    "guard_setup": {"zh": "安装 {0} 编辑前检查", "en": "Install the {0} pre-edit check"},
    "guard_help": {"zh": "供 Claude Code 和 Codex 在编辑前调用", "en": "Check a Claude Code or Codex edit before it runs"},
    "allow_help": {"zh": "用户从合奏外允许指挥改一个文件一次", "en": "From outside the ensemble, allow one conductor edit to one file"},
    "guard_notice": {
        "zh": "@conductor 指挥的工作目录里有改动，可能是用户改的。请指挥先核对来源，把后续修改交给成员。若是你改的，请告诉指挥保留。文件有 {0}",
        "en": "@conductor Files changed in the conductor’s directory. The conductor should check who edited them and delegate further changes. If these edits are yours, tell the conductor to keep them. Files changed include {0}",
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
