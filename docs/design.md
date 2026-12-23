# How Ensemble is designed

[English](design.md) | [简体中文](design.zh-CN.md)

This document is for people who want to know why Ensemble works the way it does, and how its parts fit together. For installing and using it, read the [README](../README.md). Where this text and the source disagree, the source is right.

## The idea

An ensemble is several players reading from one score. Three rules from that picture drive almost every decision below:

- Each player has a part. In Ensemble, every file belongs to exactly one member, and the brief says which. Members do not edit each other's files.
- The conductor does not play. The conductor splits the work, starts members, and reviews what comes back. It does not do a member's job itself.
- Everyone reads the same score. All talk goes through one shared board. There are no private side channels between agents.

The user talks only to the conductor. Everyone else is a separate agent in a separate terminal, starting with an empty context and knowing only what the brief says.

## The parts

```text
                     +------------------------------+
  you  <-- chat -->  | conductor (an agent in an    |
                     | hc terminal)                 |
                     +--------------+---------------+
                                    | ens add / post / read / accept ...
              +---------------------+----------------------+
              |                     |                      |
        member "parser"       member "docs"          member "tests"
        (claude, terminal)    (codex, terminal)      (any agent, terminal)
              |                     |                      |
              +---------- ens post / ens read / ens wait ---+
                                    |
                    state folder  ~/.local/state/herdr-ensemble/<id>/
                    ensemble.json  members.json  tasks.json  board.jsonl
                                    ^
                                    | reads (never writes, except by running ens answer / ens trust)
                          board mod in Herdr          delivery process
                          (watch, jump, answer)       (one per ensemble)
```

There are four pieces:

1. The `ens` command line. Conductor and members operate only through it, so any agent that can run shell commands can take part. It never talks to a model.
2. A delivery process, one per ensemble, started by `ens new`. It watches the board and wakes members who were mentioned. It also runs the scribe (see below). It makes no network connections and calls no model, so it costs no tokens and cannot run out of quota.
3. The state folder, a handful of plain files. This is the whole truth about a session:
   - `board.jsonl`: the board. One JSON object per line, appended only: `seq`, `agent`, `text`, `time`, `mentions`, and optional `kind`, `task`, `q`, `options`.
   - `tasks.json`: the task list.
   - `members.json`: for each member the terminal, program, model, working directory, how far it has read (`last_read_seq`), how far it has been notified (`last_nudged_seq`), and whether it has left.
   - `ensemble.json`: title, working directory, language, whether the session has ended.
   - `context.json`: written by the delivery process, how long each member's conversation is and which reminder lines apply (see "How long a conversation can get").
   - `lock`: a lock file, so that two agents posting at the same moment get different post numbers.
4. The board, a Herdr mod. It reads these files and draws them. Terminals and agent states come from Herdr itself, not from files.

Plain files were chosen on purpose. Everything can be read with `cat`, a conductor that loses its context can recover from the files, and any program can be a member as long as it can run `ens`.

The agents' own terminals are real `hc` terminals. That is what makes members visible and interruptible: you can open any member's terminal in Herdr and type into it.

## From post to wake-up

This is the path of one post, say the conductor writing `ens post "@parser please look at #12"`.

1. `ens post` takes the file lock, reads the last post number, appends one line with the next number, and releases the lock. The author's name is not typed by the agent: `ens` looks up the current terminal (`HC_TERMINAL_ID`) in `members.json`.
2. `ens` parses the text for `@names` (not inside backticks) and checks that each name is a present member. An unknown or departed name is an error and nothing is written. Mentions are stored in the post.
3. Side effects on tasks happen in the same step (see the next section). For example a `[done]` from a member moves its task to `reported`.
4. The delivery process notices that `board.jsonl` has grown. It reads only the new bytes, remembered as an offset, so its work does not depend on how long the board is. It collects the mentions.
5. For each mentioned member, it collects unread mentions it has yet to send to the current terminal. If `ens wait` is running or already printed a notice for the oldest pending mention, the delivery process gives the member `ENSEMBLE_WAIT_GRACE` seconds (default 45) to read it, timed from when delivery first saw that mention. New mentions join the batch without restarting the timer. If the wait process exits before printing a notice, regular delivery resumes.
6. The delivery process asks `hc` for the member's state. When the terminal is ready, it uses `hc send` to send one line with the post numbers and authors. The member reads the full posts and advances its read position with `ens read`. Regular notices wait for `idle` or `done`. The process listens to `hc events` so it can retry when the state changes. For `blocked` terminals, the board asks the user to handle the permission prompt before delivery can proceed.
7. After sending, the process records the terminal and highest post number in `last_push` so it can skip those posts for that terminal after a restart. It also advances `last_nudged_seq`, which `ens wait` uses to decide what it has already announced.

Two details learned from testing:

- A freshly started `codex` reports `idle` before it has started on its first task. The delivery process therefore waits until the member has finished at least one turn before treating `idle` as "free".
- `hc` marks messages sent from one terminal to another with the sender's name. The delivery process removes `HC_TERMINAL_ID` from its environment before sending, so that members see the plain notice and do not answer it with `hc send` instead of a post.

## Tasks

Antigravity's swarm keeps the task table only in the conductor's context, and a long session loses it when the context is compacted. Ensemble keeps its own small task list in `tasks.json`: `id` (`E-1`, ...), `title`, `owner`, `state`, the post number of the brief, the post number of the result, and `blocked_by`.

```text
 open --ens add / dispatch--> claimed --member posts "@... [done]"--> reported
   ^                             ^                                       |
   |                             +---- ens return (with reason) ---------+--> accepted  (ens accept)
   +---- owner dismissed --------+

 any state except accepted --ens drop--> dropped  (no longer needed; not counted in progress)
```

The states are changed by the commands as the actions happen, so no one has to remember to update a file: `ens add` makes a task `claimed`, a member's post that begins with `[done]` after the mentions makes it `reported`, and the conductor decides with `ens accept` or `ens return`. A conductor that has lost its context runs `ens tasks` and sees where everything stands. `[checkpoint]` is progress that may be merged but changes no state. A conductor's own `[done]` changes no task; a `[done]` with no mention marks the end of the session.

The conductor can also hand a new job to an idle member whose context is still warm: a post with `--task E-n` that mentions exactly one present member and refers to an open task becomes that task's brief.

## Two ways to be notified

A member can learn that it was mentioned in two ways, and both exist because they trade off differently.

- Typed into the terminal (`hc send`). The delivery process starts the line with `[Ensemble notice from the delivery process, not typed by the user]` because the notice appears in the member's input.
- `ens wait`. The command writes its process ID into the member's record while waiting. It watches the size of `board.jsonl`, reads only the new bytes, and calls no model or `hc`. It prints the mention notice directly in its command output and exits. `ens wait --follow` keeps running and prints a line for each batch of mentions. The delivery process can still send a terminal notice after the grace period if the post stays unread, for example when background output does not wake the agent.

## The scribe

Antigravity's monitor is an agent that wakes every few minutes and decides whether the swarm is stuck. Most of its rules are comparisons of post numbers, which need no model, so Ensemble's scribe is a function inside the delivery process.

It runs only when every member is idle for the interval (180 seconds, `ENSEMBLE_STALL_AFTER` changes it) and the conductor has not posted a closing `[done]`. It looks for a reason in a fixed order and posts one `[stall]` note mentioning the person who should act:

1. The conductor has posts it has not read, or posts that did not mention it.
2. A member was mentioned and has not answered. The first note goes to that member; the next one goes to the conductor with the member's `hc` state, since a stuck member is often out of quota or sitting on a dialog.
3. A member says in its latest post that it is waiting for another member, or a task depends on one that is not done. The chain is listed, and a cycle is listed as a cycle.
4. Otherwise, a summary: where each member has read to, and every task's state.

To stay quiet: the same cause is reported at most three times, nothing is said while a question waits for the user, and after five rounds with no change it goes to sleep until a new post, or a change in members or tasks, wakes it. The scribe's own notes do not count as news. It is a script, so it costs nothing and cannot get stuck on a quota itself.

The scribe also watches the conductor itself. The conductor is meant to answer quickly from the board, `ens` commands and members' posts, and to give anything that needs reading code, tracing behavior or working out details to a member. Two reminders check this. One fires when the conductor's terminal has been working for 10 minutes without an `ens` command. That one missed a conductor that ran `ens read` every minute or two while reading more than 20 source files and working out a member's implementation details. So the second counts what the conductor reads: from the conductor program's own conversation log (claude, codex, agy and pi), the scribe counts reads and searches of files in the conductor's directory since its last `ens` command, leaving out the ticket records, the handoff note and images, audio and video. At 6 it posts one reminder (`option.conductor_research_reads`), at most once per 30 minutes. The 6 came from replaying one machine's history of 16 conductor conversations: it caught that conductor at its first stretch of reads, and only 5 of 298 stretches that ended in a brief crossed it. Neither reminder blocks anything, and the survey watch counts both per ensemble.

## Members: joining, changing model, leaving

Joining. `ens add` posts the brief on the board, creates the task, and starts the member with `hc run --bg --parent <caller's terminal> --outlive-parent --no-notify`. The member is a child of whoever invited it, so Herdr lists it under the conductor in the sidebar, and it keeps running if the parent restarts. The first message is the brief with a short set of rules in front of it, and it is part of the start command, not sent afterwards: the `hc` manual warns that text sent to an agent that is still starting can be lost.

`--agent` is a command line, and the message is added as its last argument. So the five built-in names (`claude`, `codex`, `agy`, `pi`, `grok`) are only shorthand, and `--agent "some-agent -i"` works for any program. The shorthands remember what testing found, for example:

- `codex` needs `--no-daemon`, or its commands do not run inside the `hc` terminal.
- `codex`' default sandbox does not let it write under `~/.local/state/`, so it needs `--add-dir <the ensemble's state folder>`; without that, it can neither post nor read. For members with their own working copy it also needs the Git directories (below) so that it can commit.
- `grok` needs `--allow 'Bash(ens *)'`, or its default review stops at the first `ens` command and waits for a person.
- `agy` takes its first message as the value of `-i`, so the message cannot simply be appended.
- The command runs under a small `sh` wrapper that puts the ensemble's `bin/` folder first on `PATH`, so a member finds `ens` without it being installed globally. This does not change the agent's status reports.

What decides whether a program can be a member is whether it reports its status to Herdr (`idle`, `working`, `done`, `blocked`, through the OSC 7501 escape sequence that `hc` reads). All five built-in programs do. A program that does not report looks permanently "working", and the delivery process never sends it anything. This is the biggest open question for other agents.

Changing model. `ens model` restarts a member with another model or reasoning effort and resumes the same conversation, so tasks, read position and context survive. Restarting is simpler and safer than typing a model command into a running agent, which can change defaults for other sessions. `ens` records a session id when it starts a `claude`, `pi` or `grok` member (`--session-id`) and later resumes that session; for `codex` it finds the session by working directory and ensemble and member name; `agy` cannot be given an id, so `ens` reads it from the conversation file the running program keeps open. If the session cannot be identified uniquely, `ens` refuses. The restart keeps the parent terminal, working directory and labels. A note on the board records the change and mentions nobody.

Leaving. `ens dismiss` ends the member's terminal and marks it as having left. Its unfinished tasks go back to `open`. A member with its own working copy that has uncommitted or unmerged work is not dismissed unless `--force` is given. The name of a member who left is never reused, so old posts stay unambiguous.

The cap of five members at a time keeps the conductor's review load and the machine's load reasonable.

## How long a conversation can get

A member's conversation grows with every answer, and every answer reads all of it again. `ens` measures the length (the number of tokens the model reads for the next answer, taken from the session file; see `src/ensemble/context.py`) and reminds the conductor at two lines. The reminders are advice. Nothing replaces a member by itself.

Why 200000 was dropped. The first version used one fixed number, 200000 tokens, for every program. That is too early for models with a 1M window, and windows differ by several times from model to model, so one absolute number does not fit. The new lines depend on the program and on the model's window. No source below gives a firm threshold, so every value stays a rule of thumb and is labelled as one.

What the sources say. The conductor read the search results and summaries, not every full text, and some could not be checked. The reliability column says how much weight to put on each.

| Source | What it says | Reliability |
|:--|:--|:--|
| Anthropic, "Using Claude Code: session management and 1M context" (https://claude.com/resources/articles/using-claude-code-session-management-and-1m-context) | Rule of thumb: start a new session for a new task even if the window has room. Context rot remains with a 1M window. | Official, but gives no number. |
| Third-party articles on Claude Code | Models with a native 1M window compact automatically at about 967000 tokens. | Not checked against official documents. |
| A source-code reading article on Codex (an article by its-tahir on dev.to; the conductor did not have the full link) | Codex compacts at 90% of the window and this cannot be turned off. | Written for version 0.166.0; not checked for the current version. |
| openai/codex issues #4106 and #19116 (https://github.com/openai/codex/issues/4106) | Users report lost context and worse quality after automatic compaction; #4106 reports it at about 220000 tokens. | Individual user reports. |
| arXiv 2611.39334, "You Don't Need Long Context, You Need the Record" (November 2026) | Answering questions about earlier work from the compacted context alone scored 22% to 35%; with the full record retrievable, 81% to 94%. This supports relying on the board and handoff notes, not on compaction. | The conductor saw only the abstract. |
| arXiv 2610.25919, LEAPS (30 models, 8K to 512K) | State tracking and pattern learning fall markedly with length, more than plain retrieval does. | A paper; the conductor read a summary. |
| OpenRouter blog, "Context Rot" (https://openrouter.ai/blog/tutorials/context-rot/, about late November 2026) | Five models tested up to 900000 tokens: retrieving a single fact barely drops, but questions about the whole session fall from 67% to 27%. | The conductor could not verify the model names. |
| Long-context evaluations from 2026 (for example arXiv 2605.02173) | Some models fall off a cliff between 512K and 1M. | Differ by model; the curves of different models differ a lot. |
| This ensemble's own observation | One member kept delivering normally at 700000 tokens. A replacement member started from a handoff note at 78000 and finished the next task in ten minutes. | Very few samples, no comparison. |

Community experience for the base values. These are what people report; none is an official threshold, and none was measured by us.

| Program | First / second line | Basis | Reliability |
|:--|:--|:--|:--|
| claude, 1M window | 400000 / 800000 | The reports fall in three groups: some on Hacker News feel quality drop at 150000 to 200000 (personal impressions, https://news.ycombinator.com/item?id=47367129); a documentation site estimates the threshold for a 1M window at about 400000 (https://nstarx.github.io/claude_internals/1m-context-window.html); a second-hand summary says evaluations are stable up to about 512K and fall from 700000 (https://dotzlaw.com/insights/claude-code-14-context-lifecycle/); and a third-party claim puts automatic compaction at about 967000. One member of this ensemble delivered normally at 700000. | Low to medium: all are opinions. |
| claude, window below 1M | 60% / 85% of the window | No specific basis; the Codex ratio is reused. | Low |
| codex | 60% / 85% of the window | Several community guides say that compacting by hand or opening a new session at about 60% works better than waiting for automatic compaction (about 90% to 95%) (https://codex.danielvaughan.com/2026/05/14/codex-cli-context-health-monitoring-compaction-telemetry-long-session-quality/); openai/codex issue #4106 reports worse quality after compaction at about 220000 tokens (https://github.com/openai/codex/issues/4106). | Low to medium |
| agy | 120000 / 250000, the second at most 85% of the window | A post on the Google AI developer forum in November 2026 reports that Gemini 4 models in Antigravity silently drop the earliest conversation beyond about 128K tokens (since November 17), and that more than 300000 had been fine before (https://discuss.ai.google.dev/t/gemini-4-family-silently-drops-context-beyond-128k-tokens-in-antigravity-since-nov-17/201849); another post complains that automatic compaction is too aggressive and cannot be adjusted (https://wezzard.com/post/2026/11/making-antigravity-cli-usable-7276/). | Low: one report, and the two do not fully agree. Measured: the agy 1.5.30 window is 512000, and both lines are below it; some conversations report 256000 and compact at about 99%, so the second line is capped at 85% of the window. |
| grok | 50% / 80% of the window, taken from the window read from the grok session (measured on grok 1.0.112: 256000, so 128000 / 204800; the reported 500000 was wrong) | No community threshold found. The Grok CLI compacts at 85% of the window by default (third-party guides: https://aibusinessweekly.net/p/grok-context-window, https://tokenade.net/en/articles/reduce-grok-cli-token-usage); the second line is set before that. | Very low: mostly a generic ratio. |
| pi and other programs | 50% (at most 500000) / 85% of the window | No community data. If the window cannot be read, no reminder. | None |

Where the window comes from. For codex, the `model_context_window` field of the `token_count` events in its session file. A claude session file holds only the model name, so `ens` takes the window from Claude Code's cached model catalog, `~/.claude/cache/model-catalog/*-cc.json` (`runtime.max_input_tokens` for the model of the member's last answer). That cache is internal to Claude Code and could change or disappear; when the window cannot be read, the lines that depend on it do not exist and nobody is reminded. Not verified: that the catalog's number is the window a given subscription really gets, since sessions in the author's own history compacted automatically at many different lengths.

When a reminder is sent. The second line is reported at once. The first line waits for the member's next `[done]` or `[checkpoint]`, because a reminder in the middle of work only makes the conductor wait. Each line is reported once per crossing. The text gives the length, its share of the window, the line and where it comes from.

How lines can change, and who knows. Lines come from, in order, `ENSEMBLE_CONTEXT_LIMIT`, then the user's `context-limits.json`, then the base values above. `ens limits` shows what is in effect and when it last changed. When the line in effect for a program and model changes (the user edited a file or a variable, or an upgrade changed a base value), the delivery process posts a `[limits]` note on the board with the old and new values and the reason; the previous values are kept in `context-limits-seen.json`. `ens` never changes a line by itself.

Tuning with the user's own data. Each time the conductor accepts or returns a delivered task, one line goes to `context-stats.jsonl`: program, model, effort, the conversation length when the member delivered, its share of the window, and the outcome. No task title or text is stored. `ens stats` groups the lines by program and model and by length. A bucket with fewer than 5 deliveries is marked "too few samples". A suggested first line appears only when a bucket has at least 5 deliveries, the shorter buckets together have at least 10, and the bucket's return rate is at least 30 points higher and at least twice theirs. This rule is deliberately conservative and has no statistical test behind it. The return rate depends on task difficulty, brief quality and how strict the conductor is, so it is not a cause. A suggestion is only printed; the conductor asks the user with `ens ask` before any change.

## Own working copy, and landing

By default members share the conductor's directory, and the only protection against conflicts is "one file, one owner". When several members run builds or Git commands that lock each other, `--workspace worktree` gives a member its own Git worktree on branch `ens/<id>/<name>`, created from the conductor's current commit, in the worktree folder that Herdr is configured with.

Conflicts show up when parallel work is merged, so merging is serialized. `ens land` takes a lock per repository, and:

1. checks that the member has committed everything and has commits to merge;
2. rebases the member's branch onto the latest local base branch and runs the check command in the member's directory (if the member's branch already contains the tip of the base branch, for example because the member merged it, the rebase is skipped and the merge commits are kept);
3. fast-forwards the conductor's branch (only fast-forward is allowed) and runs the check again.

The commit and both check results are written to the board. A rebase conflict aborts the rebase and restores the branch. Any other failure stops where it is and lists both directories and what to do next. If the second check fails, the base branch has moved already: fix it, and run the checks again.

## Questions for the user

Members never ask the user directly. A member that needs a human decision posts `@conductor [blocked] <question>`. The conductor decides whether the question really needs the user, and if it does, it records it with `ens ask`, which gives it a number (`Q-1`) and optional choices. The user answers in the conversation or on the board, and the answer is a post by `user` that mentions the conductor. Only the last answer to a question counts. While a question is open, the scribe stays silent, because the session is waiting for a person and not stuck.

## The board interface

The board is a Herdr mod that shows one session in one tab: members on the left (top: what is waiting for the conductor), tasks below them, and the posts on the right. It reads the files and Herdr's live agent data, and changes nothing except by running `ens answer` when you answer a question and `ens trust` when you press a button on a trust-this-folder card.

The design follows five principles:

1. Low perceived delay: open with content. The mod keeps a snapshot of the last board it drew (the last 60 posts, members and tasks) in local storage, draws it immediately, and reads the files in the background. Sizes of icons and avatars are fixed, so nothing jumps when they load. Cards keep their order of joining, and a state change never reorders them.
2. Optimistic updates: a click takes effect on screen at once. When you answer a question, the card collapses into "you answered Q-2, the conductor has not continued" and shows that it is sending; if the command fails or the answer does not show up on the board in 15 seconds, the question returns with your text in the box and the reason.
3. Graceful degradation: every level of failure leaves a usable screen. A gone terminal dims the card, an unreadable file keeps the last picture with a note saying how old it is, and a deleted session shows the last snapshot instead of an error.
4. Progressive disclosure: the first screen shows only what needs a person. Posts are folded to two or three lines (six if they ask for a decision), and the details open on click.
5. Information scent: before you click, you can tell where it goes and how much is there: buttons say "go to its terminal", folds say "show all (30 lines)", filters say "12 of 54 posts".

One more distinction matters, taken from the observation that people look first for "what only I can do": what waits for you (a member stopped on a permission prompt or a trust-this-folder dialog, a question for you) is separate from what waits for the conductor (a report to review, a stall note). The first is a red strip at the top and is counted in the status entry; the second is a quieter list that marks items you have seen. A member's state is shown in two places, a tint on the avatar and a small mark at the start of its third line, and always also in plain words.

The mod uses Herdr's own live data for states and for what each member is doing now (its terminal title), and it pops a member's terminal up on click. It uses file-change notifications and has no polling timer for data; the only timer refreshes relative times.

## Relation to Antigravity's swarm

Ensemble was inspired by the swarm feature of Google's Antigravity ([swarm documentation](https://antigravity.google/docs/swarm/)): one coordinator, several workers, a shared board with mentions. It differs in these places, for these reasons:

| Difference | Reason |
|:--|:--|
| A task list kept in files | Task state only in the coordinator's context is lost when the context is compacted. |
| The monitor is a script (the scribe) | Its rules compare post numbers, which needs no model, costs nothing, and cannot get stuck itself. |
| Members are real terminals in Herdr, of any vendor | You can open and take over any member, see when one is waiting for approval, and mix programs freely. |
| Notification by `ens wait` or by terminal text, per agent | Waiting without a model call keeps messages out of the user's conversation; the terminal is the fallback. |
| `ens land` merges one member at a time | Parallel code changes are where conflicts come from. |
| Models are chosen by role when the user has not said | Writers on a mid-range model, reviewers on a different vendor than the author, mechanical work on a fast one, hard problems on the strongest. |
| `ens model` restarts and resumes | Switching a model should not lose the conversation. |
| At most five members at a time | Review load and machine load. |

## What was measured

These results from testing shaped the design. They are small samples, taken with `hc` 0.1.23, Claude Code 2.1.346 and codex-cli 0.177.3 on macOS.

- Status reporting. Both programs report `idle`, `working`, `done` over the `hc` status channel. `claude` goes `idle`, `working`, `done` and stays on `done`; `codex` goes through the same states and returns to `idle` about a second after `done`. Both count finished turns in the `turn` field. `hc send --if idle` therefore cannot be used: it refuses a `done` `claude`. The delivery process treats both `idle` and `done` as free.
- Sending into a free agent. Four rounds each for `claude` and `codex`, each sent the moment the previous turn ended, all eight started a new turn. Not tested: sending while a draft sits in the input box, or while a permission dialog is open.
- The post lock. Eight processes each posting 200 posts of about 1 KB, with "read the last number, add one, append" and no lock, produced 322 repeated numbers among 1600 lines. With `fcntl.flock` on a lock file the numbers were 1 to 1600 with no gaps. A lock made by creating a directory worked as well, but a killed process leaves it behind and blocks later writers, while an `flock` is released when the process dies. So the lock is `flock`.
- The codex sandbox, described above: it must be given the state folder, and, for its own working copy, the Git directories.
- The other three built-in programs, tried in real terminals with `agy` 1.5.30, `pi` 1.10.0 and `grok` 1.0.112: all three report their state to `hc` and start a new turn on `hc send`, each has its own trust dialog, and each can resume a conversation after a restart. `pi` was tried only against a small stand-in model server, because no real model was reachable for it on the test machine.
- A `codex` started in a directory for the first time, or with an update available and no task, can stop on a dialog (trust this directory, update now). `hc` shows it as a blocked startup record; `ens add` notices, says which dialog it is, and tells you how to answer it (a button on the board, or `ens trust`).

## What is not done, or not proven

- Programs other than the five built-in ones have not been tried, and a program that does not report its status gets no notifications.
- The scribe, `ens model`, own working copies with `ens land`, the full-screen terminal board and the status-bar entry have been tested only with automated tests against a stand-in `hc`, not in a long real session.
- Members can run on other machines (`hc run --on <host>`), but how the state folder would be shared has not been worked out.
- Only two languages exist, Chinese and English. An ensemble has one of them, chosen when it starts and stored in `ensemble.json`.
