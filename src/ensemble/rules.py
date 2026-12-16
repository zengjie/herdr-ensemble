"""成员规则、通知文字，以及交给 hc run 的启动包装。"""
from __future__ import annotations

from .messages import agent_msg, language_rule


def first_message(*, title: str, name: str, task: str, seq: int | None, brief: str, branch: str | None = None,
                  scope: dict | None = None, shared_editor: bool = False) -> str:
    workspace_rule = agent_msg("worktree_rule", branch) if branch else ""
    if shared_editor:
        workspace_rule = agent_msg("shared_editing_rule")
    assignment = agent_msg("accepted_assignment", task) if seq is None else agent_msg("assignment", task, seq)
    if scope:
        criteria = " ".join(scope["done_when"].splitlines())
        assignment += f"\nEnsemble done when: {criteria} (Flag conflicting briefs to @conductor.)"
        if scope.get("left_out_state") == "proposed":
            assignment += agent_msg("left_out_pending", " ".join(scope["left_out"].splitlines()),
                                    " ".join(scope["request"].splitlines()))
    return agent_msg("member_rules").format(title=title, name=name, task=task, assignment=assignment, brief=brief,
                                            workspace_rule=workspace_rule, language_rule=language_rule())


def launch_argv(*, command: str, bin_dir: str, ens_id: str, message: str | None) -> list[str]:
    """交给 hc run 的完整命令。command 是 agents.command_line 给出的那一行，首条消息在 "$1"。

    用 sh 包一层，把本场合奏的 bin 目录放进 PATH，成员跑的 shell 命令就能直接找到 ens。
    实测这样包装不影响 agent 上报状态。首条消息必须随启动命令传入：
    hc 手册说明，往正在启动的 agent 发送可能丢失。
    """
    import shlex

    script = f'PATH={shlex.quote(bin_dir)}:"$PATH" ENSEMBLE_ID={shlex.quote(ens_id)} exec {command}'
    return ["/bin/sh", "-c", script, "ens-member"] + ([message] if message is not None else [])


def notice(posts: list[dict]) -> str:
    """送给被点名成员的一行通知。只说序号和来自谁，全文由成员自己用 ens read 读。"""
    if not posts:
        return ""
    who = []
    for p in posts:
        if p["agent"] not in who:
            who.append(p["agent"])
    if len(posts) == 1:
        return agent_msg("notice_one").format(seq=posts[0]["seq"], who=who[0])
    return agent_msg("notice_many").format(seqs=", ".join(f"#{p['seq']}" for p in posts), who=", ".join(who))
