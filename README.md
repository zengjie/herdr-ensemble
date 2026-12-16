# Ensemble

[English](README.md) | [简体中文](README.zh-CN.md)

Ensemble turns one AI coding agent into a conductor. It splits your job, starts several other agents as members, each in its own Herdr terminal, and checks what they hand back. Members can be Claude Code, Codex, Antigravity CLI, pi, Grok Build, or any agent with a command line. You talk only to the conductor and watch the whole session on a board tab in Herdr.

It is for people who already use the [Herdr app](https://herdr.dev) on macOS and run coding agents in it. To install, paste [one sentence](#install-one-sentence-for-your-agent) to your agent; to start, type `/ensemble <your task>`.

![The Ensemble board in Herdr: a question waiting for you, the members with their instruments and what each is doing, the task staff, and the posts](herdr-mod/preview.png)

## The picture behind the names

An ensemble is a few agents performing one piece together. The names on the board come from that picture, and each one stands for a real thing:

| Name | What it really is |
|:--|:--|
| Ensemble | One session: a folder `~/.local/state/herdr-ensemble/<id>/` holding a few plain files. `ens new` starts it, `ens end` ends it. |
| Conductor | The agent you are talking to. It splits the job, writes each member's brief, reads their reports and accepts or returns the work. It does not play: it never does a member's part itself. |
| Member | Another agent in its own Herdr terminal, started with `ens add`. It plays only its part (the files its brief names) and leaves when done (`ens dismiss`). On the board each member has an instrument icon. |
| Score | The board: `board.jsonl`, one list of numbered posts that everyone shares. All talk is written there, and you answer the conductor's questions there too. |
| Notes | Tasks (`tasks.json`). On the board's staff, played notes are on the left, the ones being played now sit right of a yellow line above each member's instrument, and untaken ones wait on the right. |
| Scribe | A script inside the delivery process (no model, no tokens) that posts a note when everyone has stopped, or when a member's conversation has grown long. |
| Changing players | `ens rotate`: a member writes a handoff note on the board, and a fresh member with the same name carries on from that note. |

<img src="herdr-mod/preview-closeup.png" width="460" alt="Close-up of the board: the task staff with an instrument under each note being played, and the member cards with the same instruments">

Each note on the staff is a task, and the instrument right below a note is the member further down who holds that task.

## When to use it

Ensemble pays off when a job splits into pieces that do not touch the same files, when you want agents from different vendors to check each other, or when you want to watch a long job in one place.

It is not worth it for a small job you could finish alone in a few minutes: every member costs a start-up, a few posts and a review. It does not suit work where several people have to edit the same file at the same time. One member is fine too: the conductor still checks what it hands back.

## Quick start

You need the Herdr app, `uv`, and an agent such as `claude`, `codex`, `agy`, `pi` or `grok` (details under [Requirements](#requirements)). Then two steps: one sentence to an agent installs it, and one slash command starts an ensemble. A small example follows.

### Install: one sentence for your agent

Start an agent (any agent that can run shell commands) and paste this to it:

```text
Install Ensemble from https://github.com/zengjie/herdr-ensemble by following the section "For the agent: install steps" in its README. I already use the Herdr app.
```

If you prefer to do it yourself:

```sh
uv tool install git+https://github.com/zengjie/herdr-ensemble
ens setup
herdr-app check ~/.config/herdr-app/mods/ensemble
```

`ens setup` installs the board mod and adds the `ensemble` command to Claude Code, Codex and Antigravity CLI, whichever of them you have. Restart an agent that was already open, so it sees the new command.

If `ens` is not found after installing, run `uv tool update-shell` and open a new terminal. `uv tool install` puts two names on your PATH, `ens` and `ensemble`. They are the same command, and this README writes `ens`.

Before an ensemble starts, `ens` checks the machine. `ens new` refuses to start, and creates nothing, when it cannot find `hc`, when `hc` does not know this terminal, or when it cannot write `~/.local/state/herdr-ensemble/`; it prints every problem it found and what to do about each. `ens guide` runs the same checks and lists the problems after the guide, so an agent sees them before it plans anything. An agent that runs in a sandbox (Codex with `workspace-write`, for example) cannot write that folder: approve running `ens` outside the sandbox when the agent asks, or add the folder to the sandbox's writable folders.

To watch a specific ensemble in Herdr, click the music-note icon at the top right of its conductor’s or a member’s terminal pane. The icon appears in layouts with a pane header that supports Ensemble. It opens or selects the board in the pane’s space. If the icon is unavailable, run `ens board -e <ID>` in another terminal. The command palette also has an `Ensemble board · 合奏看板` entry for the newest running ensemble.

### Start an ensemble: one slash command

Open a terminal in Herdr, start your agent in it, and type:

```text
/ensemble add edge-case tests for parse_mentions
```

Claude Code and Antigravity CLI (agy) use `/ensemble`. Codex uses `$ensemble`. The agent reads the conductor's instructions, becomes the conductor and starts the ensemble. It answers in the language you write in, and so does everyone in that ensemble.

An agent that you started with some other command has no slash command. Tell it:

```text
Run `ens guide` and follow it. The task: <what you want done>.
```

`ens guide` prints the conductor's instructions: how to split the work, how to start members, how to wait for them, how to review. It is written for the conductor agent, so you do not need to read it. `ens guide member` prints the rules every member is given.

The agent must run inside a Herdr (`hc`) terminal, because that terminal becomes the conductor.

### A complete small example

You type, in a Herdr terminal:

```text
/ensemble add edge-case tests for parse_mentions in tests/test_rules.py. One claude member is enough.
```

At startup the conductor records your exact words with `--request` (use `--request -` for stdin), one or two sentences on completion with `--done-when`, and any omissions and reasons with `--left-out` (write `nothing` if none). All three appear in `ens new`, `ens status` and under the board title. Members receive the completion criteria at startup. The conductor states the criteria and omissions in the first reply after assigning work. Work continues without a reply from you.

The conductor cannot narrow your request on its own. Each new or changed Left out line, other than `nothing`, becomes a question for you, with Agree and Decline buttons on the board (or `ens answer Q-n Agree --user` from your own terminal). When you agree, the board tells every member the line is now in force. Until you agree, `ens status`, `ens scope` and the board mark the line as proposed and not in force, and members are told to follow your request as written. If you decline, the line is removed from the scope and everyone is notified. If you answer in your own words, the line stays proposed until the conductor rewrites it. The conductor cannot answer this question. When you stated the exclusion yourself in the conversation, the conductor adds `--left-out-user-said`, and no question is asked. An unchanged line is not asked again, and `ens scope --confirm` does not approve a pending line. Left out lines in ensembles started before this change stay in force.

```sh
ens new "Edge-case tests for parse_mentions" --request "add edge-case tests for parse_mentions in tests/test_rules.py. One claude member is enough." --done-when "New edge-case tests pass" --left-out "nothing"
ens add tests --agent claude --model sonnet --effort medium - <<'EOF'
You own tests/test_rules.py and nothing else. Add edge-case tests for parse_mentions.
Check with: uv run pytest tests/test_rules.py -q
When finished, post: @conductor [done] <the checks you ran and their results>
EOF
ens wait --follow        # or plain `ens wait` if the agent has no background tasks
```

`ens add` writes the brief on the board, creates task `E-1` and starts the member as a new terminal under the conductor in Herdr. The member works and posts when done:

```sh
ens post "@conductor [done] 9 tests added; uv run pytest tests/test_rules.py -q: 9 passed"
```

That post names the conductor, so `E-1` becomes `reported` and the conductor is notified. It then reviews and closes the session:

```sh
ens read
ens tasks
ens accept E-1                  # or: ens return E-1 "the empty-string case is missing"
ens dismiss tests               # ends the member's terminal
ens post "[done] tests added and checked"    # no @, so nobody is notified
ens end
```

Click the music note in the conductor’s or a member’s terminal header to open the board. If a member is waiting for permission, find the prompt under **Waiting for you** and click **Open its terminal** to return to that member’s terminal and respond there. If the note icon is unavailable, run `ens board -e <ID>` in another terminal.

### Update and remove

`ens mod install` copies the board mod into `~/.config/herdr-app/mods/ensemble/` (or into `$HERDR_APP_HOME/mods/ensemble/` if you set that variable). `ens mod status` compares the installed board with the package. `ens mod install --dry-run` and `ens setup --dry-run` show the paths, changes, backups and conflicts without writing files or running `herdr-app check`. Add the same guard or force flags you plan to use for the installation. If the board check fails after installation, the command reports the failure and leaves the written files in place.

The installer records hashes of the files it installed. A board that matches its last installation record can upgrade normally. The installer stops if the board has local edits, extra files or no matching record. An older installation that already matches the package can get a record by running the installer once. To replace a differing board explicitly, run `ens mod install --force`. The installer moves the old board to `ensemble-backup-<date and time>` next to the `mods` folder before replacing it. After a successful install, the installer keeps the three newest board backups and lists any older backups it removes. A dry run previews those removals. A failed check leaves all backups in place. The installer rejects symbolic links in installation paths, except for the standard macOS aliases for temporary directories.

To update, run `uv tool upgrade herdr-ensemble`, then `ens setup`. Running ensembles pick up the new version by themselves: every three minutes each delivery process compares a hash of the installed package's files with the build it started with. When they differ, it runs the new build's `ens --version`; if that works, it starts the new build's delivery process and exits, the way `ens deliver --restart` hands over, and pending notices carry over. `delivery.log` records the old and new build. If the new build cannot start, the old process keeps delivering and logs this once. Set `ENSEMBLE_NO_AUTO_RESTART=1` in the environment the delivery process starts from to turn this off. When the new conductor guide differs from what the conductor last read with `ens guide`, the Scribe tells the conductor once per new build to run `ens guide --changes`. `ens status` shows a line with the restart command while a delivery process runs an older build, and so do the conductor's other commands, at most once an hour. A delivery process started before builds were recorded never hands over by itself: restart it with `ens deliver --restart`. To remove: run `ens setup --remove` (it deletes the command files that `ens setup` wrote and the optional edit check, and leaves the board alone), then `uv tool uninstall herdr-ensemble`, and delete `~/.config/herdr-app/mods/ensemble/`. Ensemble keeps old sessions in `~/.local/state/herdr-ensemble/`; delete that folder too if you do not want them.

## What you get

| Feature | What it does for you |
|:--|:--|
| One conductor, several members | You give one agent the whole job. It splits the work, starts up to 5 members, and reviews what they hand back. Every member is a real terminal in Herdr that you can open and type into. |
| Members from different vendors | A member can be `claude`, `codex`, `agy`, `pi`, `grok`, or any agent you can start from a command line. A reviewer from a different vendor than the author is easy to arrange. |
| Shared board and @-mentions | All talk goes through one append-only list of numbered posts. Starting a post with `@name` notifies exactly that agent; nobody gets copied by default. |
| Task list | Every job is a task `E-1`, `E-2`, ... with a state (open, claimed, reported, accepted, returned, or dropped when the conductor cancels it). It lives in a file, so a conductor that lost its context can read it back with `ens tasks`. |
| Waiting for mentions | `ens wait` blocks without calling a model, so waiting costs no tokens. The delivery process can send a terminal notice if the mention stays unread. |
| The board in Herdr (a Herdr mod) | One tab shows the members (what each is doing right now), the tasks and the posts. Click a member to pop up its terminal. The board, the commands and the instructions each agent receives come in English or Chinese, chosen per ensemble. |
| Questions that wait for you | The conductor records a decision it needs from you with `ens ask`. You answer in the chat, or by clicking an option (or typing) on the board. |
| Change a member's model without replacing it | `ens model` restarts a member with another model or reasoning effort and resumes the same conversation. Experimental. |
| Own working copy and one-at-a-time merging | In a Git checkout with a commit, `build`, `hard`, and `chore` members get their own working copies by default. `ens land` rebases each member's branch if needed, runs your checks, and fast-forwards it into your branch, one member at a time. Experimental. |
| A scribe that notices when everyone is stuck | A script inside the delivery process (no model, no tokens) posts a `[stall]` note when all members are idle but the job is not finished: unread posts, a mention nobody answered, members waiting on each other. Experimental. |

## Requirements

- The Herdr app and its `hc` command. Ensemble commands run inside an `hc` terminal, which is simply a terminal opened inside Herdr.
- `uv`, to install the `ens` command. Python 3.11 or newer is fetched by `uv` if needed.
- At least one agent that reports its status to Herdr. `claude` (Claude Code), `codex` (Codex CLI), `agy` (Antigravity CLI), `pi` and `grok` (Grok Build) are the ones tested; what each of them supports is in [Built-in agents](#built-in-agents). An agent that does not report status looks permanently "working" to `hc`, so it never gets notifications.
- macOS. Nothing else has been tried. The board mod uses `sh` and `open`.

Tested with `hc` 0.1.23, Claude Code 2.1.346, codex-cli 0.177.3, agy 1.5.30, pi 1.10.0 and grok 1.0.112.

## How it works

```text
you  <->  conductor  --ens add-->  member A (claude)
              |                    member B (codex)
              +---- shared board (posts, @mentions) + task list
```

- The conductor and every member are separate agents, each in its own `hc` terminal. They share nothing except the board.
- A member starts with an empty context and knows only the brief the conductor wrote. The brief is also posted publicly on the board.
- A post that starts with `@name` is a mention. A delivery process (one per ensemble, started by `ens new`) normally waits until the mentioned agent is idle to send a short notice. Notices it sends directly to the terminal start with `[Ensemble notice from the delivery process, not typed by the user]`. The agent reads the full post with `ens read`. If the agent is waiting for permission, the board shows that it needs your approval before it can receive a notice.
- A member that finishes posts `@conductor [done] ...` with the checks it ran. The conductor checks the result itself, then `ens accept` or `ens return`.
- Members follow a short set of rules that `ens add` puts in their first message: touch only the files the brief gives you; talk only through the board; start each post by mentioning the one agent that should act next; start progress posts with `[checkpoint]` and the final one with `[done]`, naming the checks you ran; quote other posts as `#number`; post and end your turn when finished or stuck; post `@conductor [blocked] <question>` for anything a human must decide.

For the reasons behind these choices and how the parts fit together, see [docs/design.md](docs/design.md).

## The board in Herdr

The Herdr board lets you follow the ensemble, open member terminals, answer the conductor's questions, and respond to startup folder trust prompts.

- “Waiting for you” shows one prompt per member, its type, how long it has been waiting and a link to the terminal. Only a verified folder trust prompt offers a direct action. Claude, agy and grok also support “Don’t trust”. The conductor’s questions have option buttons and a text box. The strip disappears when nothing needs your attention.
- The board starts in the current space and ensemble. Click **All ensembles** beside “Waiting for you” (in the header when nothing is pending) to check every open ensemble on this machine. The list groups unanswered board questions, verified folder trust and other terminal prompts, missing conductors and shares waiting for captions by ensemble. Terminal prompts show only their category. Check the directory, ensemble ID, full terminal address and age before going to the board or terminal. The list marks unreadable state, skips ended ensembles and refreshes every 30 seconds while open. It sends no notifications and never answers or takes over for you.
- "In the conductor's hands": finished reports, `[blocked]` requests, scribe notes (including a note that a member's conversation is getting long) and answers you gave that the conductor has not acted on yet. Quieter than the top strip; once you click one it turns dim.
- Members: one card each with name, program and model, what it is doing now (taken from its terminal title), its task, how many mentions it has not read, and how long its conversation is (for example "Conversation length 320k"; past that member's first reminder line it turns yellow and says "long; consider replacing it", past the second it turns bold and says "very long; best replaced now", and the conductor decides whether to; "-" when it can't be read). A card with a permission prompt is red. Click a card to pop up its terminal; hover for two buttons, one to filter the posts to that member and one to jump to its tab.
- Tasks: drawn as one staff that reads "played up to here". On the left, passed tasks in number order form a run of small, faint notes, beamed in fours; a yellow line marks now; to its right is what is being played, one note per member who has work (a half note while doing it, a quarter note when done and waiting for the check, a sharp when sent back), with the instrument icon from that member's card right below it, left to right in the same order as the cards, and "×count" under the icon when a member holds more than one task; at the far right, hollow whole notes for untaken tasks. Each note's pitch comes from its task number, following one fixed 32-note melody, so the run rises and falls; `ens play`, or the triangle button beside the title, plays exactly these notes. A one-line legend below explains each note. Hovering a member card fades the other members' notes; hovering a note lights up the matching card. Then a list with unfinished work first. Tasks the conductor dropped stay off the staff and out of the total; they sit folded at the end of the list under "Dropped". When space runs out, passed notes are packed closer first; after that the untaken tasks, then the earliest passed ones, fold into a pair of repeat signs marked "×N" (click for the list).
- Posts: like a chat, "from to to" in each header, a dot after names that have not read it, labels for done / progress / needs a decision / stalled / returned, `#12` and `E-3` as links, long posts folded. Posts about replacing a member have their own look: the scribe's long-conversation note and the conductor's request for a handoff note open with one plain sentence, with the original behind "Show original message"; a member's handoff note folds to its title and two lines; the replacement itself is a single line that jumps to the handoff note when clicked; a `[limits]` note (a reminder line changed) is also a single line with the old and new value, and hovering it shows both lines and the reason.
- Narrow windows show one column with three tabs (board, members, tasks) instead of two columns.
- Optional: a one-line status bar entry. Add the mod to a layout with the prop `{ "role": "status" }` and it shows the ensemble in the current space, for example how many members are waiting for your approval; it draws nothing when there is none. The mod does not change your layout, so placing it is up to you.

The feed keeps the latest 500 posts. The board checks the full history for open questions, your latest answers, unread mentions and reports awaiting review. Click a report to see its original post even after it leaves the feed. If the board cannot read the history, it warns you and keeps the last available results.

Search reads the full board within your current filters. Enter literal text (case-insensitive) or a post number such as `#12`, then press Enter. Step through occurrences with Prev and Next. Click a post number directly to see the original across filters, or select a task and use Brief or Report. Back or Escape in the search field returns to the feed. Run the search again to include new posts.

Click **Mark caught up** at the end of the unfiltered feed to save your place locally. After five minutes, if new posts have arrived, a summary shows reports, acceptances, returns, scope changes and questions still open. Click the first new post number to read it. Dismissing the summary leaves your place unchanged. Viewing the board never advances a member’s read position.

**References** groups paths, commit IDs and HTTP(S) URLs from done, checkpoint and handoff posts by task. Filter by member or task first. Select a target to copy it, click its post number for context, or choose Open URL. The board keeps the latest mention of each exact target per task. It does not check files, resolve relative paths or fetch previews.

When an ensemble ends the tab stays open with the latest posts.

The same information, read-only, is available in a terminal: `ens board`.

## Command reference

Every command takes `-e <id>` (`--ensemble <id>`) to choose the ensemble. Without it, the ensemble of the current terminal is used, or the one named by the environment variable `ENSEMBLE_ID`. `ens <command> --help` shows all options; the notes below are the rules that `--help` does not spell out.

The everyday commands cover a normal session. The advanced ones are for merging work copies, switching models, questions for the user, and running pieces by hand.

Starting in the same directory first continues the ensemble that the current terminal conducts there: an open one is reused, and one that ended within the reopen window (below) is reopened, even when another terminal conducts a different open ensemble in the same directory. A conductor that keeps receiving requests from the user therefore keeps one ensemble and one board. Otherwise `ens new` reuses the most recently active open ensemble, based on when its board was last written. `ens new` lists any other matches. Paths are resolved before comparison. Inside Git, paths with the same working-tree root count as the same directory. If the conductor’s terminal has gone or finished, the current terminal takes over and the board, members, and tasks carry over. If another terminal is still the conductor, use it or, for a different piece of work that must stay apart, start an independent ensemble with `ens new --separate`. When `--separate` starts a second ensemble while the current terminal already conducts one in the directory, the output names the earlier one and the commands that continue it instead: `ens end -e <new ID>`, then `ens new -e <earlier ID>`. `ens new -e <ID>` continues the named ensemble, reopening it if it has ended. Reuse keeps the original title, scope, and settings. Use the selected ensemble ID with `-e` on later commands, and `ens scope -e <ID>` to update the scope.

When the conductor’s terminal ends, delivery posts one Scribe notice asking the members to finish their current step, save their work, post a `[checkpoint]`, and stop. The Herdr board and `ens status` show how many members are still present and how to recover. To take over, start an agent in the ensemble’s directory and run the Ensemble command. Delivery restarts and sends unread mentions to the new conductor. The Scribe records that a conductor is back. To end the ensemble yourself, run `ens end --user --dismiss-all -e <ID>` from a terminal outside it.

The note icon in Herdr uses the terminal’s ensemble label. For an open ensemble, delivery restores missing or empty labels on live terminals and records conflicting labels in `delivery.log`, where it leaves the existing value in place. `ens status` reports a missing conductor label, and the conductor can also restore it by running `ens new` to reuse the ensemble. If a live terminal still conducts another open ensemble when its labelled ensemble ends, `ens end` switches the label to one that is still open.

If no ensemble is open in the directory, `ens new` reopens the one that ended most recently, provided it ended within the last 12 hours. The current terminal becomes the conductor, delivery restarts, and the board records the new request, completion criteria, and omissions. The original title and settings carry over. Dismissed members stay dismissed, and task numbering picks up where it left off. The command lists the previous task states. Use `ens tasks` and `ens recap` for details. Set `ENSEMBLE_REOPEN_WINDOW` to change the window or use `ens new --separate` to create an independent ensemble.

### Everyday commands

| Command | What it does |
|:--|:--|
| `ens new [--request "…" --done-when "…" --left-out "…" [--left-out-user-said]] [--lang en\|zh] [--ask-trust] [--separate] [--check "cmd"] title` | Create, reuse, or reopen an ensemble in this directory. The ensemble the current terminal conducts here comes first. Supply all three scope fields when creating or reopening an ensemble. A new Left out line waits for your agreement unless `--left-out-user-said` records it as your own words. `-e <ID>` continues the named ensemble. Use `--separate` to start an independent one for a different piece of work. `--lang` sets the ensemble's language. `--ask-trust` asks you to confirm every startup trust prompt in this ensemble. The default is automatic for the ensemble directory and its worktrees. Existing `--trust-workspace` invocations still work. `--check` is the default command that `ens land` runs before and after merging. |
| `ens scope [--confirm\|--request "…" --done-when "…" --left-out "…" [--left-out-user-said]]` | Show the scope and when it was last set. A new or changed Left out line opens a question for you and is not in force until you agree. The conductor can update all three fields together or run `ens scope --confirm` to keep them and refresh the timestamp. Either action creates a board post. Older ensembles need a scope before `ens add`. |
| `ens add --agent PROGRAM [--role ROLE] [--model M] [--effort E] [--workspace inherit\|worktree] [--task E-n] name [brief]` | Start a member and send its brief. With a Git commit checked out, `build`, `hard`, and `chore` default to a worktree. `review`, `look`, and members without a role default to sharing the conductor's directory. An explicit `--workspace` overrides the default. A name used before in this ensemble is refused, and the message suggests the first free variant (`name2`, `name3`, …). |
| `ens task [--blocked-by E-n] title` | Add a task nobody has taken yet. `--blocked-by` can be repeated. |
| `ens post [--task E-n] [--urgent] [--force] [text]` | Post to the board. Use `ens post - <<'EOF'` for long text. Text read from standard input by `ens post`, `ens add`, `ens ask`, `ens return` and `ens quip -` is refused, and nothing is published, when its last line is a heredoc terminator (`EOF`, `EOT` or `END`) followed by a shell operator, such as `EOF; ens read`, or the terminator alone; the terminator must stand alone on its own line. A mention to a conductor whose terminal has ended is saved for the next conductor, and the command tells you the terminal is gone. When the conductor posts to the owner of an already accepted task, the post is published and the command adds a line saying new work needs a new task. |
| `ens read [--since N] [--task E-n]` | Print the posts you have not read and remember where you stopped. With `--task E-n` it prints only the posts of that task and does not move your read position; a member that takes over a task uses it to look up what happened earlier. |
| `ens show N\|E-n ...` | Print board post `N` (or `#N`) in full; with `E-n`, print that task's state, owner and brief, then the numbers and first lines of its later posts. Several allowed. It does not move your read position, and an unknown post or task is an error. |
| `ens wait [--timeout SEC]` | Block until someone mentions you, print a notice, exit. Costs no tokens. |
| `ens accept E-n` | Conductor only: accept a reported task. If the task's done post is under 120 seconds old (`ENSEMBLE_FAST_ACCEPT_SECONDS` changes this) and no reviewer or look member has posted on the task since, the task is still accepted, and the output adds two lines: how many seconds after the done post this came, and a reminder to open the result the way the user will before reporting it as done. The usage journal records `fast_accept`, and `ens survey` prints how many such acceptances it found. |
| `ens return E-n [reason]` | Conductor only: send a reported task back, mentioning its owner. If the conductor already posted to that owner on the task in the last 60 seconds, the command still works and adds a line saying a return right after a post costs the member an extra turn. |
| `ens drop E-n [reason]` | Conductor only: cancel a task that is no longer needed. Its state becomes `dropped`; the board does not count it in the progress total and it does not show as "not started". Its owner, if still present, is mentioned and told to stop. A task that is already accepted cannot be dropped. |
| `ens dismiss name [--force]` | End a member's terminal. |
| `ens end [--dismiss-all] [--user -e <ID>]` | End the ensemble and stop delivery. Use `--dismiss-all` to dismiss every member first. If a member cannot be dismissed, for example because their worktree has uncommitted work, the command stops and the ensemble stays open. Run `--user -e <ID>` yourself from a terminal outside the ensemble to record that you ended it. |
| `ens trust [name] --user -e <ID>` | Confirm a startup “trust this folder?” dialog. Omit the name to confirm all members currently waiting for startup trust. To decline for one named member, add `--no` (Claude, agy, or grok). Run the command yourself or use the Herdr board. |
| `ens status [--all] [--read-only]` | The scope and when it was last set, then members with program, model, state, task, read position, last post, the mentions each member has not answered yet ("Awaiting reply": how many, and how long the oldest has waited, excluding briefs and system records), and the length of each member's conversation ("Context", see "Long conversations"). The last line lists the waiting members and folders with one command to confirm their startup trust prompts. Use `--read-only` to skip writing the command journal and conductor activity records. |
| `ens survey [-e ID] [--since 2h] [--json]` | Review friction across all ensembles or for one ID. Open ensembles without a conductor appear first, with the number of members still present and the time since the conductor left, when known. The report omits their unread conductor mentions. It also shows command failures and repeated failures by caller, current startup dialogs, tasks returned at least twice, mentions and deliveries pending at least 30 minutes, and open ensembles missing scope. It also prints the number of tasks accepted under two minutes after the done post with no reviewer or look member in between. The report follows `ENSEMBLE_LANG`, then `LC_ALL` or `LANG`. With `-e`, it follows that ensemble’s language. JSON keys are the same in both languages. Routine wait timeouts and signal-stopped `wait --follow` runs are omitted. Caption refusals appear under failed commands with the rule names. Each directory gets one row for distinct ensembles that started within an hour of another start, with the count, first and last start times, and IDs. Reusing or reopening an ensemble keeps its original start time and ID. `--since` limits events to the specified period. Current issues can still appear for older open ensembles. Without hc, the report skips startup dialogs and says so. |
| `ens survey --pending` | List the same pending items as All ensembles in JSON, across all open local ensembles. Use without `-e` or `--since`. |
| `ens watch [-e ID] on\|off\|status\|brief\|reviewed [--note "<text>"]` | Conductor only. The Scribe's local watch is off by default. `status` shows its setting, last run, last accepted review and the activity awaiting review. `brief` prints an English brief for a read-only reviewer. `reviewed` records an accepted review, resets the activity counts and can save a note. `ens status` also shows the watch setting and last run. |
| `ens tasks` | The task list. |
| `ens board [--once]` | Live read-only board in this terminal; `q` or Ctrl-C quits. |
| `ens guide [conductor\|member] [--changes]` | Print the conductor's instructions (default), or the members' rules. `ens` remembers, per terminal, which conductor guide it last showed there. With `--changes`: print only the sections whose text differs from that copy and the headings of removed sections, or the whole guide when there is no earlier copy. |
| `ens setup [--dry-run] [--force] [--claude-guard] [--codex-guard]` | Install the board and add the `ensemble` command to the supported agents on this machine. Use `--dry-run` to preview changes to the board, commands and selected edit checks. |
| `ens guard` | Read pre-edit JSON from Claude Code or Codex from stdin. Exit with code 2 to block an edit. |
| `ens allow-edit -e ID FILE` | Allow one conductor edit to one file within ten minutes. |
| `ens mod install [--dry-run]` | Copy the board mod into Herdr's mods folder and run `herdr-app check`. Use `--dry-run` to preview changes. |
| `ens mod status` | Whether the mod is installed and matches the packaged one. |
| `ens --version` | Print the version. |

The Herdr board shows how long ago the scope was set. If the scope lists something under Left out, the Scribe reminds the conductor once when a task has been accepted since the scope was set and no task is unassigned, in progress, or sent back for changes. Running `ens scope --confirm` or supplying all three fields with the same Left out text confirms that text for 24 hours. Changing the Left out text lets the Scribe check the new text immediately under the same task conditions. The Scribe sends at most one reminder between scope updates or confirmations. Scope records saved before timestamps were introduced show their age after the next update.

### Advanced commands

| Command | What it does |
|:--|:--|
| `ens roles` | Show each program’s model and reasoning effort by role, with the source of each setting. |
| `ens model name [--role ROLE] [--model M] [--effort E] [--force]` | Switch a member's model or effort and resume its conversation. |
| `ens rotate name [--task E-n [brief]] [--role ROLE] [--model M] [--effort E] [--agent A] [--no-note]` | Conductor only: replace a member whose conversation has grown too long with a fresh member of the same name, which takes over from a handoff note the old member writes (see "Long conversations"). |
| `ens limits` | Show the two conversation-length reminder lines for each program and model, where each comes from (built-in base value, your `context-limits.json`, or `ENSEMBLE_CONTEXT_LIMIT`) and when it last changed. Works without an ensemble (see "Long conversations"). |
| `ens stats [--bin TOKENS]` | Show, from the delivery records in the state folder, how many deliveries and how many returns each program and model had at each conversation length (bucket width `--bin`, default 100000), and suggest a first line when returns clearly pile up. A reference only; `ens` never changes a line by itself. Works without an ensemble (see "Long conversations"). |
| `ens recap` | Recover the current scope, open questions, reports awaiting review, unanswered mentions, and work saved by members. The summary also includes landing records by commit, earlier answers, and the task list. It uses saved state, calls no model, and leaves read positions alone. |
| `ens play [--instrument name] [--save] [--midi]` | Play the staff shown on the board. Every task is one note at the pitch drawn on the staff: passed tasks are eighth notes in groups of four, a task in progress is a half note, one waiting for review a quarter note, one returned for changes is raised by a semitone (the sharp on the staff), and up to four unassigned tasks are whole notes. Sound needs macOS: `ens` hands the notes to the built-in `osascript` and the system's instrument bank, and writes no file. `--instrument` is one of harp (default), piano, celesta, musicbox, vibes, marimba, guitar, flute. To change the default, which the board's button also uses, write one of these names into `~/.local/state/herdr-ensemble/instrument`, for example `echo piano > ~/.local/state/herdr-ensemble/instrument`; `ens play --instrument piano --save` writes that file for you and then plays. These eight are also the instruments the board gives to members: each member card shows one of them. `--midi` makes no sound and writes a standard MIDI file to standard output. The triangle button beside the board's Tasks title runs this command. |
| `ens share [-o path] [--instrument name] [--no-title] [--no-danmaku] [--ask] [--reveal]` | Save the dark staff and music to `./<id>.mp4`. Each note lights up as it plays. Short captions scroll above and below the music at 60 fps. Fast passages show fewer captions to leave time to read. Chinese captions use Bilibili-style reactions with occasional highlights at the bottom. English captions use light, plain language. Click Share beside Play to save to Downloads. If a scoring provider is configured, the click approves a chamber score. Otherwise it exports the danmaku video with `--ask`. If the title or any accepted task captions are missing, `--ask` requests them from the current conductor on the board. Once the conductor marks them ready, the process that started the request renders and saves the export. The result reports how many captions appeared in the video and how many used built-in text. If the ensemble ends, the conductor goes offline or two minutes pass, it uses the available captions and built-in text. Hold or right-click to choose Chamber score, Lo-fi score or Danmaku (no score). That last option exports immediately with the available captions. The terminal command exports immediately by default and uses the instrument saved for `ens play`. The conductor never waits on itself. `--reveal` selects the result in Finder. Try `ens share -o tune.mp4 --instrument piano --no-title --no-danmaku` for music without a title or captions. The ID, instrument and note count remain visible. Without scoring, the export stays local. With `-o`, each existing output stays available until its replacement is complete. The default filename must be free. Video needs macOS and Swift. If rendering is unavailable, or you specify `-o tune.svg`, you get a static SVG and MIDI file. If the Codex sandbox blocks video rendering, use Share on the board or run the command from your own terminal. |
| `ens share --score [chamber or lofi] [--take 1 or 2] [--score-refresh] [--yes]` | **Scoring is opt-in on the command line and may cost money.** Try `ens share --score -o tune.mp4` for chamber music or `ens share --score lofi`. Your provider sends the melody audio (metadata removed, named `melody.wav`) and style to the music service. The image service gets the style and any checked cover motif for today. Titles, task text, captions and IDs stay local. To supply a style, replace `--score` with `--score-prompt "warm jazz"`. Keep private details out of it. The command adds instrumental instructions and shows the provider’s price and wait estimate before submission. `--yes` approves upload and charges and is required outside a terminal. The Share tooltip displays the provider’s estimate when available. Clicking Share with a provider configured, or choosing Chamber score or Lo-fi score from the menu, approves the upload and any charges. A scored share asks the current conductor for a missing title or today’s cover motif and waits up to two minutes. Missing task captions alone require no request. The board saves both takes and reveals the first in Finder. If scoring fails, the board saves the danmaku version and shows the reason in the Share tooltip. |
| `ens share --score --take 2` | Save only the second video. By default the example above produces `tune-1.mp4` and `tune-2.mp4`. Each track plays in full. At 30 fps, the staff dissolves after one pass into a visualizer driven by the audio. The picture moves locally. No scrolling captions. `--no-title` hides both title lines. The same ensemble, melody, instrument and style reuse the tracks for free, including after moving the provider executable. For a cache created by an older version, export once with the provider at its original path to migrate that score. A different motif needs only new artwork. To resume a pending task repeat the command without `--score-refresh`, which would pay again. If the provider is missing, fails, times out, runs out of budget or returns a short take, you get the ordinary export and a message. |
| `ens quip cover "An open door and a brass bell"` | The conductor can turn today’s accepted tasks from `ens tasks` into two or three visual metaphors such as objects, places or light. Write up to 200 Latin or 80 Chinese characters in English or the ensemble language. No people, lettering, names, companies, products, repositories, files, IDs or user data. Check before sending. The same automatic checks as captions cannot catch every private detail. A scored export uses only today’s checked motif. If missing, `--ask` requests it alongside captions. Without a valid response the command reports that it used the style alone. |
| `ens quip [title or task ID] [text]` or `ens quip --done REQUEST` | The conductor can set a separate share title with `ens quip title "A midnight encore"` and a caption with `ens quip E-1 "One less bug in the orchestra"`. Run `ens quip` to list missing title and accepted task keys. Pipe one key, a tab and one line of text per row to `ens quip -` to save a batch. Valid rows are saved even if others fail. The command reports each rejection and totals, and exits with code 1 if any row failed. Retry only those rows. For a share request, the conductor runs the supplied `ens quip --done REQUEST` command to tell the caller to start rendering. Standalone cheers such as 233333, 666666 and 888888 are allowed. Keep each line within 24 Chinese or 60 Latin characters. The exporter never copies the real title, task descriptions or posts. Missing or rejected text gets a neutral title or a joke based on task state and number. Both saving and exporting check for paths, URLs, emails, long IDs, terminal IDs, directory names, the ensemble title and member names. A rejection names the matching term. Member names made entirely of lowercase English letters, such as `stage` and `note`, are allowed unless they are `conductor` or match another protected value. These checks may flag harmless words and miss people, companies, products, private facts or disguised identifiers. Review the video before sending it. |
| `ens land name [--check "cmd"]` | Conductor only: rebase a worktree member's branch if needed, check, fast-forward it in, check again. |
| `ens ask "question" [--option "choice"]... [--task E-n]` | Conductor only: record a question for the user. |
| `ens questions [--all]` | List questions that still wait for the user (`--all` also shows answered ones). |
| `ens answer Q-n "answer" [--user]` | Record a new or corrected answer. Repeating the latest answer has no effect. `--user` is what the board mod uses. |
| `ens wait --follow` | Keep running and print one line per batch of mentions (for agents that can run a background task). |
| `ens wait --done -e <id>` | For an onlooker: wait until the conductor posts the closing `[done]`. |
| `ens deliver [--restart]` | Run the delivery process in the foreground. `ens new` already starts it. With `--restart`: stop this ensemble's running delivery process and start a new one in the background, then print the old and the new process ID. It only looks at the process ID in `delivery.pid`, and only stops it after checking that the process really is `ens deliver`. A running delivery process keeps the code it started with; it hands over to a newly installed build by itself within a few minutes (see "Update and remove"). Use `--restart` when `ens status` says the delivery process runs an older build, or when it is stuck. |
| `ens setup --remove [--dry-run]` | Remove installed commands that still match their recorded or packaged content, and remove optional Claude Code and Codex edit checks. Keep other settings and the board. |
| `ens mod install --force` | Replace an installed copy that differs; the old folder is first moved aside as a backup. |

When an `ens` call finishes, it records the time the entry is written, the caller and ensemble when known, command and option names, exit code and duration in `usage.jsonl`. Failures include an error identifier and a safe first line. Argument values, briefs, posts and requests stay out of the journal. A fast acceptance adds `fast_accept`. When a command line is rejected, the journal also keeps the guessed subcommand if it is a plain word (letters, digits and dashes, up to 30 characters) and the names of unknown options, never their values; `ens survey` groups these failures by that word. The error output itself names the closest real commands and, for common guesses such as `show`, `help` or `done`, the command to use instead. The exit code stays 2. Each ensemble has its own journal in its state directory. Calls with no resolved ensemble go to the state root. A journal rotates at 4 MiB into `usage.jsonl.1`, and older files move up to `usage.jsonl.2`, `.3` and so on, so a review can see the whole run of an ensemble. The oldest rotated file is deleted only when the newer ones already hold 50 MiB and it is more than 7 days old, or when the rotated files together pass 200 MiB. `ens survey` reads every kept file for failures in the requested time window. If writing fails or the log lock stays busy, the command continues.

### Scoring provider interface

* Put the absolute path to a trusted executable on one line in `score-provider` in the state root. `ENSEMBLE_SCORE_PROVIDER` overrides it. Each call runs in a private working directory and prints one JSON object. A provider may contact external services. Configure only one you trust with the melody and prompts.

- `estimate` returns e.g. `{"cost":0.1,"currency":"USD","seconds":60}` for two tracks and one image. With `--cover-only` quote just the image.
- `music --audio melody.wav --style chamber --prompt TEXT` and `cover --prompt TEXT --size 1280x720` each return `{"token":"opaque"}` immediately after submission. Music styles are `chamber`, `lofi` or `custom`.
- `resume TOKEN --kind music` writes stereo PCM `1.wav` and `2.wav` in the current directory. `resume TOKEN --kind cover` writes a PNG or JPEG named `cover`. Both print `{}` on success. Return a nonzero exit code on failure, 3 for login or 4 for budget. Optional error JSON may include `en` and `zh` messages.

On failure, the command shows the last error line, any available resume token or task ID, and the path to a `score-*.log` file in the ensemble’s state directory. The log contains the provider’s full standard output and error output. Check it for sensitive information before sharing.

### Built-in agents

`ens add --agent` takes one of five built-in shorthands. A shorthand remembers the options that were found necessary by trying the agent in a real terminal, and makes `--model`, `--effort`, switching models and the trust dialog work the same way for all of them. Each cell says supported, not supported, or not verified (not tried).

| Agent | Can be a member | `--model` | `--effort` | Keeps the conversation when switching models | `ens` answers the trust dialog | Shows conversation length |
|:--|:--|:--|:--|:--|:--|:--|
| `claude` | supported | supported | supported | supported | supported | supported |
| `codex` | supported | supported | supported | supported | supported | supported |
| `agy` | supported | supported | supported | supported | supported | supported |
| `pi` | supported | supported | supported | supported | supported | supported |
| `grok` | supported | supported | supported | supported | supported | supported |

- A member has to report its status to `hc`, and `hc send` has to start a new turn; all five do.
- `agy`: starts as `agy ... -i "first message"`. A model name that already ends in a level (`gemini-4-neon-low`) together with `--effort` makes `agy` ignore both and use its default model, so `ens add` refuses that combination; use `--model gemini-4-neon --effort low` instead. `agy` cannot be given a session id, so `ens model` reads it from the log file the running program keeps open. If a slow trust confirmation leaves `hc` at `idle` with `turn=0`, delivery checks the latest step in agy’s local transcript. It sends a notice only after a completed reply with no pending tool call. If the record is missing or unclear, the member can still run `ens wait`. As conductor, use `ens wait` in the foreground. Output from `ens wait --follow` did not wake agy.
- `pi`: `--effort` is `--thinking`. Trust is asked only when the project has a `.pi` folder, and `ens` can only answer "Trust", not refuse. `pi` needs no permission setting. Only tried against a stand-in model server, not a real model.
- `grok`: starts with `--allow 'Bash(ens *)'`, otherwise its default review stops at the first `ens` command and waits for a person. Other commands follow `grok`'s own rules. An unknown model name or effort is silently ignored by `grok`.
- Conversation length: `ens` reads it from each program's own session file, and the place and format are recorded in the `context` field of its shorthand. For `pi` the window size is not in the file, so it comes from `models.json`; for a model of one of `pi`'s own providers it is unknown, and a line that is a share of the window then does not apply.

### Defaults

Use `--role` to say what a member will do. Use `build` for ordinary coding.

| Role | Work | Codex model / effort | Claude model / effort |
| --- | --- | --- | --- |
| `build` | Write code from a clear brief | gpt-6.2-sol / medium | sonnet / medium |
| `hard` | Diagnose subtle defects, solve hard problems, or design interfaces | gpt-6.3-astra / medium | opus / medium |
| `chore` | Rename items in bulk, run and report checks, or sync documentation | gpt-6-luna / low | haiku / low |
| `review` | Review another member’s work | gpt-6.3-astra / medium | opus / medium |
| `look` | Inspect screenshots or use an interface | gpt-6.1-terra / medium | sonnet / medium |

The table draws on the vendors’ short model descriptions and limited experience. During this ensemble, Codex members using gpt-6.3-astra at medium effort delivered six tasks that all passed acceptance. We ran no head-to-head comparisons. agy, pi, grok, and other programs use their own defaults unless you configure them.

Run `ens roles` to see the current settings. Create `roles.json` in the state root (by default `~/.local/state/herdr-ensemble/`) to override individual fields or add settings for another program. Group the fields by program and role.

```json
{"codex": {"build": {"model": "gpt-6.2-sol"}, "review": {"effort": "medium"}}}
```

Explicit `--model` and `--effort` flags take precedence, followed by `roles.json` and the built-in settings. Any option without a setting uses the program default. When starting a member without `--role`, let the program choose its defaults. For an existing member, omitting the role keeps the usual model and rotation behavior. The conductor overrides the role settings only at the user’s request or after a member runs out of quota, and explains why on the board. On quota exhaustion, use `ens model` to keep the member’s conversation. For custom programs, use the full `--agent` value as the JSON key. The program must accept `--model` and `--effort`. Resuming a conversation with a different model still requires a built-in program preset.

When `ens add` sees Codex reject a model selected by role, it reports the role and model and suggests editing `roles.json` or passing `--model`. You can inspect the terminal or launch a replacement with `ens rotate`. Model rejection in other programs has yet to be tested.

You choose the conductor’s model when you start it. We recommend the program’s strongest model at `medium` effort because the conductor mainly splits work and checks results. Codex’s `ultra` effort lets members delegate work themselves, which overlaps with Ensemble’s division of work.

### Rules in detail

Language
- You never have to choose it: the conductor passes the language you write in to `ens new --lang en` (or `zh`). Without `--lang`, `ens new` takes the first of the environment variables `ENSEMBLE_LANG`, `LC_ALL`, `LANG` that is set (a value starting with `zh` means Chinese, anything else English, nothing set means English). `ens guide`, `ens --help`, `ens setup` and `ens mod ...` run outside an ensemble, so they follow the same variables. The protocol words do not change: `[done]`, `[checkpoint]`, `[blocked]`, `[stall]`, and the names `conductor`, `user`, `all`. The Scribe signs its notes `场记` in a Chinese ensemble and `Scribe` in an English one.
- The ensemble's language is stored as `lang` in its `ensemble.json`, and the board mod reads it from there. Output, error messages, `--help`, the conductor's instructions, the members' rules, notifications and the posts that `ens` writes itself (leaving, model changes, merges, accepts, scribe notes) all follow it. Mixed languages inside one ensemble do not happen, because every agent in it reads the same board.

The `ensemble` command
- Claude Code gets a skill at `~/.claude/skills/ensemble/SKILL.md` (under `$CLAUDE_CONFIG_DIR` if you set it), which you call with `/ensemble`. Codex gets a skill at `~/.agents/skills/ensemble/SKILL.md`, which you call with `$ensemble` (Codex has no way to define a `/ensemble` command: its custom prompts are deprecated in favor of skills). Antigravity CLI uses the same skill file as Codex and calls it with `/ensemble`. An agent counts as present when its config folder (`~/.claude`, `$CODEX_HOME` or `~/.codex`, or `~/.gemini/antigravity-cli`) exists or its command is on the PATH.
- The file is a short instruction in English that tells the agent to run `ens guide`, follow it, and take the words after the command as the task. If the agent's shell cannot find `ens`, the file tells the agent to stop and show you the install command; `ens setup` itself exits with 1 and prints that command when `ens` is not on PATH. The installer uses a local hash to verify an unchanged command file before updating it. A differing command with local edits or no matching record requires `ens setup --force`, which saves a copy beside the file before replacing it. `ens setup` reports conflicts before writing the board, commands or optional edit checks.

Conductor edits
- After the first task, the Scribe checks the conductor’s Git directory once a minute. It mentions the conductor on the board and lists files with new uncommitted changes or commits outside `ens land`. Committing an edit already reported does not trigger another reminder. Checks skip landing, rebasing and conflict resolution. While a member shares the directory, the Scribe records changes silently. Git cannot tell who edited a file.
- To block Edit and Write in Claude Code, run `ens setup --claude-guard` and restart Claude Code. Only this flag installs the check in `~/.claude/settings.json`. It covers files inside the conductor’s working directory edited from the conductor’s terminal. Shell commands are outside its scope.
- To block Codex’s `apply_patch`, run `ens setup --codex-guard`. This adds a PreToolUse hook to `$CODEX_HOME/hooks.json` (normally `~/.codex/hooks.json`). Restart Codex, review the `ens guard` command and trust it. Until then the hook will not run. It blocks the whole patch if any file is inside the conductor’s working directory. A grant covers one file only, so moves and multi-file patches still fail. Shell commands are outside its scope.
- To allow one README edit, run `ens allow-edit -e 1214-0930-ab12 README.md` from a terminal outside the ensemble. Substitute the ID on your board. Paths are relative to the conductor’s directory. The board records the grant. It lasts ten minutes and replaces any previous grant. With either hook active, the first matching edit consumes it. Without a hook, the Scribe counts the next observed batch of changes to that file as one edit. Member and conductor terminals cannot grant permission. A shared system account cannot prevent impersonation.

Members and names
- A member name uses lowercase letters, digits, `-` and `_`, starts with a letter or digit, and has at most 24 characters. `conductor`, `all` and `user` are reserved. A name that was used once, even by a member who left, cannot be used again.
- At most 5 members are present at a time. Dismiss finished members first.
- `--agent` is one of the built-in shorthands (`claude`, `codex`, `agy`, `pi`, `grok`; see [Built-in agents](#built-in-agents)) or any command line such as `"aider --yes"`; the first message is appended to it. `--model` and `--effort` work only with the shorthands; for any other program, put them into the command line. If a shorthand has no such option, the command stops and says which one.
- Without `--task`, `ens add` creates a task titled with the first line of the brief (at most 80 characters).

Start-up dialogs
- A new `claude`, `codex`, `agy`, `pi` or `grok` can stop at a "trust this folder?" dialog the first time it runs in a directory (`pi` asks only when the project has a `.pi` folder). `ens add` notices, says which dialog it is, and tells you how to answer: press “Trust and continue” on the Herdr Ensemble board, or use the command printed by `ens add` or `ens status` from another terminal. The command is `ens trust <name> --user -e <ID>` for one member or `ens trust --user -e <ID>` for all waiting members. The conductor never presses it for you; it tells you and waits. With one member named, `--no` declines trust and works for `claude`, `agy` and `grok`: the member's program quits, which counts as a failed start, and its task goes back to `open`. The dialogs of `codex` and `pi` have no matching choice (`pi` keeps running after "Do not trust"), so to refuse, choose it yourself in the member's terminal. `ens add` starts `codex` with `--sandbox workspace-write` (plus `--add-dir` for the state folder), because in a directory it has never trusted `codex` otherwise defaults to a read-only sandbox, ignores `--add-dir` and quits before the dialog appears. This also overrides any sandbox mode you wrote in your own `codex` configuration, for every `codex` member that `ens` starts.
- The board checks the terminal, program, workspace, folder and prompt time again before acting. For menus, `ens trust` checks the selected option before each key. If the prompt changed or a key may already have reached the terminal, finish there. A timeout never triggers an automatic second attempt. Herdr cannot check the screen and send a key in one operation, so avoid changing the selection while the board is acting.
- By default, `ens add` confirms startup trust for the ensemble’s own directory and worktrees it created for this ensemble. It records the member and folder on the board. You confirm prompts for any other directory. Start with `ens new --ask-trust` to confirm every prompt yourself. The setting is stored as `trust_workspace` in `ensemble.json` and shown by `ens status`.
- The delivery process also checks for dialogs that appear after `ens add` returns, even while other members are busy. `ens status` and `ens survey` show one current dialog per member, how long it has been waiting, and the `hc attach` command. They show whether the program is asking to trust a folder, decide on an update, grant permission, answer a question, or give input of an unrecognized type. Only the verified folder trust prompt of a built-in preset can use `ens trust`. Handle the other prompts in the member’s terminal.

Posts and mentions
- `@name` anywhere in a post mentions that member; the same name counts once and mentioning yourself notifies nobody. `@all` mentions everyone present. `@user` notifies nobody. Mentioning a name that is not in the roster or has left is an error and the post is not sent. An `@` inside backticks is not a mention. A post without a mention is allowed and notifies nobody.
- Conductor only: a post with `--task E-n` for an open task that mentions exactly one present member is the brief for that task, and the task goes to that member. This is how you give new work to an idle member whose context is still warm. If any of the three conditions fails it is an ordinary post.
- A member's post that starts with `@name [done]` (after the mentions) makes that member's task `reported`. A member with several unfinished tasks must say which one with `--task E-n`. `[checkpoint]` changes nothing. A `[done]` from the conductor changes no task; one without a mention marks the end of the ensemble and tells the scribe to stop.
- Members run `ens read` after each step and before posting `[done]`. If mentions remain unread, `ens post`, `ens read`, `ens tasks` and `ens wait` list their post numbers at the end of the output. A notification does not mark a post as read. Members must read all mentions before posting `[done]` unless they pass `--force`. The conductor is exempt.
- Before sending a terminal notice, delivery checks again which mentions are unread and whether the terminal still belongs to the member. If sending times out, `ens status` shows that delivery is unconfirmed. Delivery gives the member time to act, then retries if the mentions are still unread and the terminal can receive them.
- If `hc send` reports that the member did not start working after a notice (for example, a Codex side pane had keyboard focus and the text never reached the prompt), delivery treats the notice as not received. `delivery.log` says it was sent but is unconfirmed, and `ens status` shows the same. Delivery sends it again after 30 seconds if the member has not read the mentions or started a new turn, then waits twice as long before each later retry, up to 4 minutes. When the member reads them, `delivery.log` records that the notice is confirmed.
- Only the conductor can use `ens post --urgent "@name …"`. Use it only when a change of direction would make further work a waste. Members using the `claude` or `codex` preset receive a notice even while working. They may respond only after the current command finishes. For other programs, the command prints a warning and delivery waits for the member to be idle. Collect additional requirements into one new task and assign it after the member delivers.
- `ens read` prints at most 12000 characters at a time (`ENSEMBLE_READ_BUDGET` changes this) and tells you how many posts are left; run it again to continue. It skips your own posts but moves past them. Someone who is not a member can read with `-e <id>`: from the start, everything, without remembering anything.

Waiting
- If a mention is already unread and unnotified, `ens wait` prints a notice and exits at once. Otherwise it waits for the next mention or the end of the ensemble. It calls no model and no `hc`. Its output starts directly with the mention notice.
- If `ens wait` is running or has already printed a notice for an unread mention, the delivery process gives the agent time to read the post. When the oldest unread mention it has yet to send has been waiting `ENSEMBLE_WAIT_GRACE` seconds (default 45), the process waits for the terminal to be idle and sends one notice covering the pending mentions. It records which mentions were sent to that terminal, including across delivery restarts. This wakes agents such as Codex 0.177.4, which stays idle when a background `ens wait --follow` prints output.
- With `ens watch on`, the Scribe checks all open local ensembles every 15 minutes by default. It looks for recurring command failures, startup dialogs waiting at least five minutes, absent conductors, active tasks returned at least twice, mentions unread for at least 30 minutes, and open ensembles started within an hour of each other in the same directory. It checks failures from the last 70 minutes or one watch interval, whichever is longer, and ignores failures from this ensemble's own conductor. The Scribe reports a failure group when one caller hits the same error on the same command at least three times or at least three different callers hit it in the same ensemble. `ens survey` shows failures from the first occurrence. A reported group can trigger another report after three more failures while it still meets the threshold. Each round with new findings produces one board post for this ensemble's conductor, with `ens survey` commands for details. The Scribe remembers reports across restarts, stays quiet when an issue clears, and can remind the conductor after 24 hours if an issue persists. The watch stops when the ensemble ends.
- The Scribe asks for a read-only review once at least six hours have passed since the last accepted review or the start of counting. The reminder covers other open ensembles and those that ended in the past seven days. It appears when they have at least 40 new board posts in total (excluding watch reports) or one ensemble both started and ended during the review window. Counting starts when the watch is first enabled, or on the first check after upgrading an already enabled watch. Reminders are at least six hours apart. Run `ens watch brief` to give a member the review instructions, then run `ens watch reviewed` when you accept its report.
- Without background tasks: run `ens wait` in the foreground at the end of the turn. With background tasks: run `ens wait --follow` once in the background; it prints one line per batch of mentions until the ensemble ends.
- Exit code 0 is normal. With `--timeout` and no mention before it runs out, `ens wait` prints "no new mentions" and exits with 2; with `--follow` it stops listening and exits 0.

Questions for the user
- `ens ask` gives the question a number such as `Q-1`. The conductor asks each question only there: it does not ask it again in its own question prompt (such as the one Codex opens), because answering on the board does not close that prompt and you would answer twice. You can answer in the chat ("pick the second one for Q-1"); the conductor records it with `ens answer`. Answers recorded in the conductor’s own terminal never notify the conductor, even with `--user`. The board mod calls `ens answer Q-1 "..." --user -e <id>` and notifies the conductor. Submitting the same latest answer twice creates one post and one notification. You can change your mind, including switching back to an earlier answer. If another view changed the answer first, the board shows the current answer and keeps your draft. After a timeout it checks the board before reporting an uncertain result. `ens status` and `ens board` show how many are open, and the scribe stays quiet while a question waits for you.

Work copies and merging (experimental)
- `--workspace inherit` shares the conductor's directory. Use it for one file-changing member or for members who only read. When it adds a second or later file-changing member to that directory, `ens add` warns that builds and tests will see each other's unfinished changes, and that the conductor must coordinate commits, which the member's agent may refuse. `ens status` shows the same warning while two or more such members share the directory. With a Git commit checked out, omit the flag to give `build`, `hard`, and `chore` members separate worktrees. Without a Git commit, `ens add` tells you when it defaults to sharing. The first message tells a file-changing member who shares the directory to leave changes in place and report them. To allow a commit, authorize it and name the branch in the brief.
- `--workspace worktree` creates branch `ens/<ensemble id>/<name>` from the conductor's current commit in a separate directory, under the worktree folder from `~/.config/herdr-app/settings.json` (default `~/.herdr/worktrees/<repository>/<branch with / replaced by ->`). The conductor must be on a branch in a Git repository. The new directory starts from the commit on that branch. The member commits on its branch and gives the commit in its `[done]`. For `codex`, the shorthand also lets it write to Git's shared directory so it can commit.
- `ens land` lets one member merge at a time per repository. It checks that the member committed everything and has commits to merge. If the member branch already contains the tip of the local base branch, it skips the rebase and preserves merge commits. Otherwise it rebases onto that tip. In both cases it runs the check in the member's directory, then fast-forwards the conductor's branch and runs the check again. The board records the target commit, whether it merged, and what happened to each check. When a check command runs, the record shows the shell exit code. On a rebase conflict it aborts the rebase and restores the branch. Any other failure stops in place and lists both directories and what to do next. If the second check fails, the base branch has already moved; fix it and run the checks again.
- `ens dismiss` keeps the terminal and directory if a worktree member has uncommitted changes or unmerged commits. Commit and `ens land` first. `--force` throws those changes away together with the worktree and branch; it changes nothing for members that share the directory. Members that are dismissed hand their unfinished tasks back to `open`, so `ens add --task E-n` can give them to someone else. The conductor cannot be dismissed. `ens end` refuses while members are present and lists them; `ens end --dismiss-all` dismisses them first.

Switching a model (experimental)
- Works only for members started with a built-in shorthand (`claude`, `codex`, `agy`, `pi`, `grok`). Give at least one of `--model` and `--effort`; the other keeps its value. If the member is working, wait until it stops, or use `--force` to interrupt the turn. `ens` finds the session id (for `agy`, which cannot be given an id, from the log file the running program keeps open), restarts the same program in the same directory with the same labels, and resumes the conversation. Tasks and read position stay. Unread mentions go to the new terminal. The board records the old and new settings without mentioning anyone. If no unread mention exists, post `@name please continue` to wake the member. If the session id cannot be identified uniquely, the old terminal is kept and an error is printed; if the old terminal is gone but `hc` could not start a new one, run the same command again.

Long conversations (experimental)
- The longer a member's conversation gets, the more old text the model has to read again at every answer, and the easier it is led astray by old, no longer relevant content. So `ens` measures it. The length is the amount of text the model reads for one answer, counted in tokens (the small pieces of text a model works with, roughly a short word or part of a word each). The board's member cards and the last column of `ens status` show it as, for example, `106k 279 calls 1 compactions`: 106 thousand tokens in the latest answer, the model called 279 times, and the program shortened the conversation once by summarizing its older part. A `-` means `ens` could not find that member's conversation file; a `!` at the end means the length is over the first reminder line, `!!` over the second.
- There are two reminder lines, counted in tokens. The first means "this conversation is getting long". The second means "above this the program shortens the conversation by itself (compaction), which loses detail". Both depend on the program and the model. They are set from the size of the model's context window, which `ens` reads from the session file (codex, agy, grok), from `models.json` of `pi` (pi; models of pi's own providers are not listed there) or from Claude Code's cached model catalog `~/.claude/cache/model-catalog/*-cc.json` (claude; this is an internal cache of Claude Code, not a public interface). If the window cannot be read, or the model is not in the catalog, a line that is a share of the window does not exist and nobody is reminded; `ens status` shows the length with no mark.
- Where a line comes from, in order: the environment variable `ENSEMBLE_CONTEXT_LIMIT` (all programs, first line only; a whole number is a number of tokens, `40%` is a share of the window, `0` turns reminders off); then `context-limits.json` in the state folder, which you write yourself; then the built-in base values below. In `context-limits.json` a key is a program (`claude`) or `program:model` (`claude:opus`, `claude:claude-opus-5-5`; the more specific key wins, and a name matches whole dash-separated pieces of the model name), and a value is a number, a percentage, `0` (both lines off) or `{"first": ..., "second": ...}` to set the two lines separately. A line you leave out keeps its base value. Example: `{"claude": 300000, "codex": "50%", "claude:sonnet": {"first": "30%", "second": "70%"}}`.
- When the reminders are sent. A member that crosses the second line is reported at once. A member that crosses the first line is not reported at that moment, because it is in the middle of work and the conductor can only wait: the scribe waits until that member posts its next `[done]` or `[checkpoint]` and posts the `[context]` note right after it. Each line is reported once per crossing; the note is sent again only after the conversation has dropped below the line and crossed it again. The note mentions only the conductor and gives the length, its share of the window, the line, where that line comes from, and two ways out: `ens rotate name` after settling the finished task, or carry on. The second-line note says that compaction is near and recommends rotating now. Nothing replaces a member by itself. The `!` and `!!` marks in `ens status` and the flags in `context.json` appear as soon as a line is crossed, with no waiting. The delivery process measures about every `ENSEMBLE_STALL_AFTER` seconds, and also right when a member posts `[done]` or `[checkpoint]`.
- `ens limits` shows the lines in effect for each program and model, where each comes from (base value, your `context-limits.json`, or the environment variable) and when it last changed. `ens stats` shows how you can tune them with your own data: on every `ens accept` or `ens return` of a task a member delivered, one line is appended to `context-stats.jsonl` in the state folder (shared by all ensembles): program, model, effort, the length of the member's conversation when it delivered, its share of the window, and accepted or returned. It holds no task titles or text. `ens stats` groups these by program and model and by length (every 100000 tokens, or `--bin`), with the number of deliveries and the share returned; a bucket with fewer than 5 deliveries is marked "too few samples". The return rate also depends on how hard the task was, how clear the brief was and how strict you are, so it is for reference only and is no proof that a long conversation caused the returns. When one bucket has at least 5 deliveries, the shorter buckets together have at least 10, and its return rate is at least 30 points higher and at least double theirs, `ens stats` prints a suggested first line. `ens` never changes a line by itself: the conductor is told to ask you with `ens ask` before any change, and you edit `context-limits.json` yourself. If the line in effect changes (you edited the file or the variable, or an `ens` upgrade changed a base value), the delivery process posts a `[limits]` note on the board saying which program and model, from what to what, and why, and the conductor tells you. The previous values are kept in `context-limits-seen.json` in the state folder.
- To replace the member, the conductor runs `ens rotate name`, in two steps. The first run asks the member on the board to write a handoff note: what is done, what is left, which decisions were made and where the files are. When the note is on the board, the conductor runs the same command again: the old terminal is ended, and a new member of the same name starts in the same directory and worktree. It keeps the same task by default. If that task was accepted, the replacement gets instructions to wait for the conductor’s next mention in place of the old brief. To assign an existing open task, use `ens rotate name --task E-2 "new brief"` on the run that starts the replacement. The brief defaults to the task title. When continuing unfinished work, its first message holds the member rules, the original brief, the whole handoff note and a pointer to `ens read --task E-n` for anything earlier. Unread mentions are delivered again. The model and effort stay the same unless you give `--role`, `--model`, `--effort` or `--agent` (a different program does not inherit the old model). `--no-note` does not wait for a note, for a member that is stuck: the new member only gets the brief and the board. If the new member cannot start, the old one is already gone and the note is still on the board, so run the command again. The board gets a record of the replacement.

Built-in base values. They come from what people report in the community; no vendor publishes such a threshold, and we have not measured any of them. Treat them as a starting point. The sources and how far each can be trusted are listed in `docs/design.md`.

| Program | First line | Second line | Reliability |
|:--|:--|:--|:--|
| claude, models with a 1M window | 400000 | 800000 | low to medium |
| claude, smaller windows | 60% of the window | 85% of the window | low (no specific basis) |
| codex | 60% of the window | 85% of the window | low to medium |
| agy | 120000 | 250000 | low (one report) |
| grok | 50% of the window | 80% of the window | very low (a generic ratio) |
| pi and other programs | 50% of the window, at most 500000 | 85% of the window | no data (a generic ratio) |

The conversation length of members started with any of the five built-in shorthands can be read; for a program started from a full command line it cannot, so a line for it applies only if you set it as an absolute number and a way to read the length exists.

The scribe (experimental)
- When all members are idle for 3 minutes (`ENSEMBLE_STALL_AFTER` seconds), and the conductor has not posted its closing `[done]`, the scribe checks in this order and posts one `[stall]` note mentioning the one who should act: the conductor has unread posts (or posts that did not mention it); a member was mentioned and has not replied (first the member is nudged, next time the conductor is told with the member's `hc` state); a member says it is waiting for another, or a task depends on another that is not done (a chain or a cycle is listed); otherwise a summary of where everyone is. The same cause is reported at most 3 times; after 5 rounds without change the scribe sleeps until a new post, or a change in members or tasks, wakes it. It stays quiet while a question waits for the user.

- The scribe also watches for a member that ends its turn without delivering. When a member owns a task that is claimed or returned, its agent has been idle or done for 3 minutes (`ENSEMBLE_STOPPED_AFTER`), it has no unread mention, it is not inside `ens wait`, and its latest posts on that task since the brief (or the latest return) contain no `[done]`, `[checkpoint]` or `[blocked]`, the scribe types one notice into its terminal (not on the board): continue the work, or post blocked with the reason, and finish with a done post. If the member is still idle and has still not posted 5 minutes later (`ENSEMBLE_STOPPED_REPORT_AFTER`), the scribe posts once on the board, mentioning the conductor, with the member, the task and the time of the notice. Each member gets at most one notice and one conductor post per task per stop; when the member starts working again the count starts over. `ens status` shows such a member as "stopped, E-n undelivered" instead of idle or done. The scribe skips the conductor, members who have left, ended ensembles, a conductor whose terminal is gone, and agents that report no state. The record is kept in `members.json`, so a delivery restart does not repeat the notice.

- If `hc` reports that the conductor has been working continuously for over 10 minutes without an `ens` command, the scribe posts one reminder to delegate hands-on work. Any `ens` command from the conductor's terminal resets the timer. A foreground `ens wait` pauses the timer until it exits. When there is no controlling terminal, `ens wait --follow` is treated as a background listener. An idle or blocked terminal, or one whose status is unavailable, stops the timer. Claude Code can still report `working` after its turn ends with a background task running. The scribe stops the timer when Claude Code's status says only background tasks remain. A new turn starts the timer again even if those tasks are still running. Running the full test suite before landing is legitimate work that can still trigger a reminder. Incorrect or missing status details from the agent can also cause a reminder while it waits.

- The scribe reminds only the conductor to check for decisions that need your input and put them on the board with `ens ask`. At least two hours must pass, with 10 or more task acceptances or returns, or at least 100 board posts. The clock and counts start at the latest of the ensemble start, the conductor's last `ens ask`, your last answer, and the last reminder. The scribe skips the reminder while a question is open, after the ensemble ends, or if the conductor's terminal is gone.

Terminal board
- `ens board` has three parts: the roster (a blocked member is written "!! blocked" and in colour the whole line is red, meaning someone has to `hc attach` and answer), the task list, and the latest posts with "read" or "unread" next to each mentioned name. It redraws when the files or a member's state change (state is polled from `hc` every 2 seconds). `--once` prints one frame and exits; so does any non-terminal output.

## Environment variables

| Variable | Meaning |
|:--|:--|
| `ENSEMBLE_LANG` | Language (`en` or `zh`) when `--lang` is not given; then `LC_ALL` and `LANG` are tried. An existing ensemble keeps the language written in its `ensemble.json` (an older file without one counts as Chinese). |
| `ENSEMBLE_ID` | Which ensemble to act on when `-e` is not given. |
| `ENSEMBLE_STATE_DIR` | Where ensembles are stored. Default `~/.local/state/herdr-ensemble/<id>/`. The board mod looks only at the default place unless its `state_dir` prop says otherwise. |
| `ENSEMBLE_READ_BUDGET` | Characters `ens read` prints at once (default 12000). |
| `ENSEMBLE_WAIT_GRACE` | Seconds the delivery process gives agents to read mentions when `ens wait` is running or has already printed a notice (default 45). |
| `ENSEMBLE_WATCH_INTERVAL` | Seconds between checks by an enabled watch (default 900). Set it in the delivery process's environment. |
| `ENSEMBLE_REOPEN_WINDOW` | Seconds after an ensemble ends during which `ens new` can reopen it (default 43200, or 12 hours). Set to 0 to disable reopening. |
| `ENSEMBLE_CONDUCTOR_WORK_AFTER` | Seconds of continuous work without an `ens` command before the scribe reminds the conductor (default 600). |
| `ENSEMBLE_USER_QUESTION_AFTER` | Minimum seconds before the reminder to look for questions for the user (default 7200). |
| `ENSEMBLE_USER_QUESTION_TASKS` | Number of task acceptances or returns that qualifies as activity for that reminder (default 10). |
| `ENSEMBLE_USER_QUESTION_POSTS` | Number of board posts that qualifies as activity for that reminder (default 100). |
| `ENSEMBLE_STALL_AFTER` | Seconds of idleness before the scribe looks (default 180). |
| `ENSEMBLE_STOPPED_AFTER` | Seconds a member must sit idle on an unfinished task before the scribe nudges it (default 180). |
| `ENSEMBLE_STOPPED_REPORT_AFTER` | Seconds after the nudge before the scribe tells the conductor (default 300). |
| `ENSEMBLE_STOPPED_CHECK` | Seconds between these checks (default 30). |
| `ENSEMBLE_NO_AUTO_RESTART` | Any value stops the delivery process from handing over to a newly installed `ens` by itself. Set it in the delivery process's environment. |
| `ENSEMBLE_BUILD_CHECK` | Seconds between the delivery process's checks for a newly installed `ens` (default 180). |
| `ENSEMBLE_CONTEXT_LIMIT` | The first reminder line for all programs: a whole number is a number of tokens, `40%` is a share of the model's context window, `0` turns the reminders off. Beats `context-limits.json` and the built-in base values (see "Long conversations"). |
| `HERDR_APP_HOME` | Herdr's config folder for `ens mod install` and `ens setup` (default `~/.config/herdr-app`). |
| `CLAUDE_CONFIG_DIR`, `CODEX_HOME` | Where `ens setup` looks for Claude Code's and Codex's config folders (default `~/.claude` and `~/.codex`). |

## For the agent: install steps

This section is written for the agent that was asked to install Ensemble. Do these in order. If a step fails, stop and tell the person.

1. Before installing anything, read the section "What the mod touches" below and tell the person, in your own words, whether the mod uses the network, runs programs, or reads files outside its own folder.
2. Install the `ens` command: `uv tool install git+https://github.com/zengjie/herdr-ensemble`
3. Run `ens setup`. It copies the board mod into Herdr's mods folder, runs `herdr-app check` on it, and adds the `ensemble` command to Claude Code, Codex and Antigravity CLI (an agent that is not installed is skipped).
4. Confirm that its output says `herdr-app check` passed. If it says it could not find `herdr-app`, run `herdr-app check` yourself on the installed folder (normally ~/.config/herdr-app/mods/ensemble).
5. Tell the person how to open the board in Herdr (the paragraph "Open the board in Herdr" under "Quick start"), and how to start an ensemble ("Start an ensemble" under "Quick start"): restart the agent, then type `/ensemble <what you want done>` in Claude Code or Antigravity CLI, or `$ensemble <what you want done>` in Codex.

## What the mod touches

Herdr asks an agent to tell you this before adding someone else's mod. This is everything the board mod does, read from its source (`herdr-mod/mods/ensemble/main.js`):

- Network: none. It never opens a connection.
- Files outside its own folder: it reads `~/.local/state/herdr-ensemble/` (the state files of each ensemble: `ensemble.json`, `members.json`, `tasks.json`, `board.jsonl`, and `context.json`, which the delivery process writes with each member's conversation length; plus an optional one-line file `browser` there; see below). It never writes there itself. A different folder can be set with the `state_dir` prop.
- Programs it runs: `sh` (with `stat`, `tail`, `head`, `tr`) to read the board in chunks and then read new posts, to list ensembles and to read the language variables `ENSEMBLE_LANG`, `LC_ALL` and `LANG`; `ens answer ... --user` when you answer a question on the board, and `ens trust <name> --user -e <ID>` (with `--no` to decline) when you press a button on a trust-this-folder card (both use `bin/ens` in the ensemble's state folder if executable, otherwise `ens` from your PATH); `open <address>` when you click an `http(s)` link inside a post (it opens your system's default browser; see the next paragraph to pick another one). It also calls Herdr's own commands to show a member's terminal or select a tab.
- Choosing the browser for links: by default links open in the system's default browser. To use another one, write its application name on one line into `~/.local/state/herdr-ensemble/browser` (for example `echo Safari > ~/.local/state/herdr-ensemble/browser`); the mod then runs `open -a <name> <address>`. It reads that file every time you click a link, so a change takes effect at once. The Herdr shared-state key `ensemble.browser` (a string) does the same and wins if both are set. Only links starting with `http://` or `https://` are opened.
- What it stores: in the mod's own browser-style local storage, a snapshot of the last board it saw (at most the last 60 posts), which items you have already looked at, which instrument icon each member got, answers and trust confirmations that are still being sent, and whether the task list is open; and a small summary in Herdr's shared state under the key `ensemble.view`, which other mods may read.

The `ens` command itself also writes only to `~/.local/state/herdr-ensemble/`, to your project directory, to member worktrees under Herdr's worktree folder, and to `hc` terminals. It makes no network connections.

## Status

What has been run for real, and what has not, so you know where to expect rough edges.

- Run for real, once: a conductor (claude) with two members (claude and codex) on a small job, with the real `hc`, for about two minutes: start, posts, notifications, two `[done]` reports, accepting, dismissing, ending. Returning a task, members mentioning each other and stuck members were covered by automated tests only.
- Experimental, tested with automated tests against a stand-in `hc` and temporary Git repositories, but not yet in a long real session: the scribe, `ens model`, `--workspace worktree` with `ens land`, the full-screen mode of `ens board`, the status bar entry.
- Run for real on 2026-12-13, with real claude members: replacing a member with `ens rotate`, and the `[context]` reminder from a running delivery process. On 2026-12-14, two-step replacement and recording conversation length in `context.json` also worked with agy. Replacing a codex member has not been tried. The per-program reminder lines, `ens limits`, `ens stats` and the `[limits]` note are covered by automated tests only, and the base values are not measured. `ens drop` and `ens deliver --restart` were tested with automated tests only.
- Run for real with `ens add` and the real `hc`: `agy` and `grok` members, the trust dialog answered through `--trust-workspace`, `ens model` resuming the conversation; `grok` posted its `[done]`. `agy` ran `ens post` too, which failed only because the test used a state folder in a non-default place. `pi` was started and switched the same way, but no real model was reachable for `pi` on the test machine, so full `pi` turns were tried only against a small stand-in model server.
- Agents other than the five built-in ones have not been tried.
- The board mod passes `herdr-app check`, and answering questions on it has been done in a real Herdr window. The interface is available in English and Chinese.

## Contributing

Run the tests with `uv run pytest -q`. To have git run them before every commit (and `herdr-app check herdr-mod/mods/ensemble` when the commit touches the board mod), enable the hook once per clone:

```sh
git config core.hooksPath .githooks
```

A change that people can see (a command, an option, the board, how to install) updates both `README.md` and `README.zh-CN.md` in the same change. `tests/test_readme_sync.py` checks that every command is in both command references, that every command the READMEs mention exists, and that both READMEs have the same headings in the same order. Text that only agents read (the conductor's instructions, the member rules, notices) is written once, in English; text that people read comes in English and Chinese.

When reporting a problem, include your Ensemble and Herdr versions, the agent program and its version, what you expected, what happened, and the shortest steps to reproduce it with sample data. Leave out personal logs. Send sensitive details privately to the maintainer.

## License

MIT. See [LICENSE](LICENSE).
