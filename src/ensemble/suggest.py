"""Agent-facing hints appended to argparse errors, so a wrong guess names the right command.

English only: these lines are read by agents. Never echo the guessed word or any value here.
"""
from __future__ import annotations

import difflib
import re

# Guessed subcommand -> (what the agent probably wanted, the real command with an example).
# The first word of each example is a real command; a test keeps this honest.
_POST_DONE = ("To report finished work", 'ens post --task E-n "@conductor [done] <what you did and the checks you ran>"')
_POST = ("To write on the board", 'ens post --task E-n "@person <text>"')
_READ = ("To read the board", "ens read")
_HELP = ("To see the rules and commands", "ens guide member, ens --help, or ens <command> --help")

COMMAND_HINTS = {
    "help": _HELP, "usage": _HELP, "man": _HELP, "docs": _HELP, "commands": _HELP, "rules": _HELP,
    "done": _POST_DONE, "finish": _POST_DONE, "complete": _POST_DONE, "deliver-work": _POST_DONE,
    "submit": _POST_DONE, "report": _POST_DONE, "handoff": _POST_DONE, "checkpoint": _POST_DONE,
    "send": _POST, "say": _POST, "reply": _POST, "message": _POST, "msg": _POST, "tell": _POST,
    "comment": _POST, "write": _POST, "notify": _POST,
    "block": ("To report that you are blocked", 'ens post --task E-n "@conductor [blocked] <what you need>"'),
    "blocked": ("To report that you are blocked", 'ens post --task E-n "@conductor [blocked] <what you need>"'),
    "inbox": _READ, "messages": _READ, "mentions": _READ, "unread": _READ, "log": _READ,
    "view": _READ, "get": _READ, "cat": _READ, "fetch": _READ, "check": _READ, "list": _READ,
    "ls": _READ, "tail": _READ, "posts": _READ,
    "who": ("To see members and their state", "ens status"),
    "members": ("To see members and their state", "ens status"),
    "whoami": ("To see members and their state", "ens status"),
    "info": ("To see members and their state", "ens status"),
    "ps": ("To see members and their state", "ens status"),
    "poll": ("To wait for the next mention", "ens wait"),
    "listen": ("To wait for the next mention", "ens wait"),
    "sleep": ("To wait for the next mention", "ens wait"),
    "question": ("To ask the user a decision", 'ens post "@conductor [blocked] <question>"'),
    "ask-user": ("To ask the user a decision", 'ens post "@conductor [blocked] <question>"'),
}

# (command, unknown option) -> hint, for guesses seen in practice.
OPTION_HINTS = {
    ("read", "--all"): "ens read --since 0 prints every post",
    ("board", "--tail"): "ens board is the live view for the user and takes only --once; to read the latest posts run: ens read --since N (N is a post number)",
    ("board", "-n"): "ens board is the live view for the user and takes only --once; to read the latest posts run: ens read --since N (N is a post number)",
}

# (command, option) -> a line printed when the option got a value it does not take.
CHOICE_HINTS = {
    ("said", "--kind"): 'Use instruction (a request or standing order), correction (the user said something was wrong), '
                        'preference (a taste) or decision (an answer to a question), for example: ens said --kind correction "<quote>"',
}


# The values an option takes when it has no `choices` to read them from.
OPTION_VALUES = {
    ("add", "--workspace"): "worktree or inherit",
    ("assign", "--workspace"): "worktree or inherit",
}


def missing_value_hint(command: str | None, option: str, following: str | None, values: str | None) -> str:
    """One line for an option that got no value: which one, what follows it, what it takes."""
    takes = values or OPTION_VALUES.get((command, option))
    where = (f"it is followed directly by {following}" if following and following.startswith("-") and len(following) > 1
             and not following.lstrip("-").isdigit() else "nothing follows it" if following is None else "")
    text = f"{option} has no value" + (f" ({where})" if where else "")
    if takes:
        text += f"; it takes {takes}, for example {option} {re.split(r' or |, ', takes)[0]}"
    return text + "."


def command_hint(word: str, choices) -> str:
    """Hint for an unknown top-level command. `word` is only used to look things up."""
    choices = sorted(choices)
    lines = []
    mapped = COMMAND_HINTS.get(word.lower())
    if mapped:
        lines.append(f"{mapped[0]}, run: {mapped[1]}")
    close = [] if mapped else difflib.get_close_matches(word.lower(), choices, n=3, cutoff=0.5)
    if close:
        lines.append("Closest commands: " + ", ".join(f"ens {c}" for c in close))
    lines.append("Run ens --help for every command, or ens guide member for the member rules.")
    return "\n".join(lines)


def option_hint(command: str | None, unknown, options) -> str:
    """Hint for unknown options of a known command. `options` are that command's real option strings."""
    lines = []
    for name in unknown:
        if (known := OPTION_HINTS.get((command, name))):
            lines.append(known)
        elif close := difflib.get_close_matches(name, sorted(options), n=2, cutoff=0.5):
            lines.append(f"Closest options of ens {command}: " + ", ".join(close))
    if command:
        lines.append(f"Run ens {command} --help for its options.")
    return "\n".join(lines)
