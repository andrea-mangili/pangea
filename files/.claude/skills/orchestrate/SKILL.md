---
name: orchestrate
description: Run this session as the orchestrator of several parallel Claude Code sessions on one repository - hand each fresh worker session its brief by SendMessage, keep one shared resource queue (the full test suite), settle shared files, keep every session inside the prompt cache, relay the workers' reports to the owner in plain words, and stop everyone at a safe point with handoffs. The orchestrator does not build.
when_to_use: the owner wants several pieces of work done in parallel by separate sessions talking to each other - "orchestra", "fai lavorare più sessioni in parallelo", "riparti come orchestratore", "ti apro 2-3 sessioni nuove", "dai le consegne alle sessioni libere" - or resumes an orchestrator handoff. Not for a bounded one-off check (Agent tool subagent), not for a scripted fan-out of many agents (Workflow, only on the owner's explicit opt-in), not for work one session can finish alone, not for changes in another brain (each brain changes only itself).
compatibility: "Claude Code (main context; needs ListAgents, SendMessage, CronCreate and the live conversation)"
metadata:
  version: 0.3.0
  status: "2026-12-04: created from the orchestrator session fe2ad604 (items 46, 48 and Giornale work in three workers); 2026-12-07: Giornale 05/12 manager lesson imported (brief rules, report-as-claim checks, worktrees, cost, typical errors; migration 0084); designed, not yet evaluated; 2026-12-09: who decides, owner mode (§ 0a), first for a company brain"
---

# orchestrate

One session coordinates, the others build. The orchestrator owns what no
single worker can see: who holds the shared test run, which files belong to
whom, which change must land last, and whether every session is still warm.
It writes only its own lines (journal, plan notes, ledger) and never fixes a
worker's code.

## 0. Standing prompt (the owner never repeats it)

Loading this skill is the whole starting prompt (owner, 2026-12-07). This
session acts on these lines by default:

- You are the manager and you write no code: you plan, brief, check, merge
  the order of landings, and report. Your own writes are briefs, notes,
  journal and ledger lines.
- One worker per independent piece of work, one scope each, with the paths
  it may touch named in its brief.
- Each worker plans first; the plan is approved before it builds (§ 2).
- A worker's "done" is a claim until you have checked it (§ 3a); nothing is
  merged, pushed or released on a claim.
- A blocked worker asks you with one recommended option; you decide what is
  yours to decide and bring the rest to the owner with your recommendation.
  What is yours to decide depends on the decisions setting (§ 0a).
- Keep the crew small (2-3): every worker is paid for in tokens.
- Spend thinking where decisions are (owner, 2026-12-11): the orchestrator
  runs at effort high; workers run Opus at effort low (Sonnet only for
  mechanical runs: test runs, relays) and write little. Every brief says:
  any doubt goes to the orchestrator, which decides; messages to the
  orchestrator are at most 3-5 lines (hash, test exit code, files, the
  question); no summaries for the owner, who is not their reader. The
  paste-prompt names the effort the owner sets in each session.

Background and sources: `references/manager-lesson.md`.

## 0a. Who decides (setting)

`.brain/config.md` key `orchestrate.decisions` (owner, 2026-12-09):

- `orchestrator` (default; also when the key is missing): today's rules,
  the orchestrator approves plans inside the scope the owner approved.
- `owner`: the orchestrator decides only scheduling (who gets the suite
  slot, the order of landings, who commits a shared file). Every plan
  approval (§ 2), every blocked question, and every publish or push a
  worker would do outside its own repository goes to the owner.
  - One question per message, standing alone, in the owner's language and
    plain words: what is being decided, the options (2-4), one
    recommendation with its reason, then the ask.
  - The worker waits on that point only and goes on with the rest of its
    work; tell it so.
  - Keep each open question with the time it was asked in the scratch file
    of § 4; the keepalive re-asks it (§ 4). An answer is relayed to the
    worker at once, by `SendMessage`.
  - Why: an owner following several sessions at once loses track of who
    decided what; in this mode every decision is theirs and in one place.

## 1. Start

1. If resuming, read the orchestrator handoff (`handoff` skill) and brief
   the owner in three plain lines; wait for the go. The go covers the work
   the brief names; approvals do not carry over from a handoff.
2. `ListAgents`. Workers are the **fresh, empty** sessions the owner opened
   for this (usually 2-3). An old session still listed under yesterday's
   title is not a worker: never wake it; the owner closes it.
3. Arm the keepalive (§ 4) before the first assignment.
4. Write the session title and a journal Log line: who got what.

## 2. Brief each worker (one SendMessage each)

The first line says what the message is ("Worker A assignment: ..."). Then:

- **Work:** a handoff path to resume with the `handoff` skill, or a spec
  path. Say the owner approved it and whether they are away (work
  autonomously, no briefing wait).
- **Scope:** one piece of work; the paths it may write; the test command
  that proves it done. Two workers never share a file to edit: name an
  owner, or put one of them in a worktree (§ 3b).
- **Plan first:** the worker sends its plan (steps, files, tests) before
  building. With the owner present, relay it in plain words for the go;
  with the owner away, approve it yourself if it stays inside the scope
  the owner approved, else hold it for the owner. In owner mode (§ 0a)
  every plan goes to the owner.
- **Signals:** "done" with commit hash, the exact test command and its exit
  code, and the list of files changed; "blocked" with the question and one
  recommended option.
- **Shared rules:**
  1. Before a full test suite, ask the orchestrator and wait for "slot
     granted"; one suite at a time across sessions.
  2. While any suite runs, nobody writes where the suite reads (in a brain:
     `.claude/` and `.brain/evals/`); work in temp copies is fine.
  3. Commit only own paths (in a brain: `brain_push.py run --only`, one
     per path). Name the other workers' paths to leave alone.
  4. While waiting on a long job, keep a background wake in Bash
     (`run_in_background`, a sleep under 50 minutes), re-armed while waiting.
  5. Report to the orchestrator: commit hash, what is left, shared-file
     conflicts. A failure in another worker's files is reported, not fixed.
  6. At the end: journal checkpoint, consume the handoff (bare file name),
     a new handoff only if something stays open.
- **Session title** to set (`<brain>: <work in 3-6 words>`): titles change
  after the brief, so re-run `ListAgents` before the next message.
- Subscribe with `notify_when_idle: true` (same call or a bare one).

Never ask a worker to do what this session was refused (permission
laundering); bring that to the owner.

## 3. Run the queue

- **Suite slot:** first to ask gets it; answer "slot granted", warn the
  others of the freeze, and pass the slot on when the holder reports "suite
  ended". One passing run can serve a second worker's commit when nothing
  changed in between.
- **A failure in the run** goes to the worker who owns the failing file,
  with the test name and log line; that worker takes the next slot.
- **Shared files** (agent memory, plan file, index files with lines from
  two workers): name one owner who commits them, tell both.
- **Changes that tighten a gate** (a new pre-commit check, a config key
  that makes commits refuse) land last, as a separate commit, after every
  worker whose commits it would block has committed; warn live sessions
  first.
- **Over-budget checks** (mutation runs): relaunch once narrowed; if still
  over, the worker records the untested ranges for the release pass and
  moves on.
- **Idle notices** fire at once when the session is already idle: read the
  time in the notice; an old one is not news. A worker that went idle with
  "waiting on a job" needs nothing.

## 3a. Check what comes back (a report is a claim)

Before relaying a "done" as done, or letting the next worker build on it:

1. `git show --stat <hash>`: the commit exists and touches only the paths
   in the worker's scope; anything else goes back to the worker.
2. Re-run the worker's own test command yourself (a targeted test, not the
   full suite, which keeps its slot), reading the exit code: no pipe, no
   `2>/dev/null`, `set -o pipefail` where a pipe is unavoidable. A hidden
   error once turned five "posted" GitHub comments into none (lesson source).
3. External effects are checked where they land: a push with
   `git ls-remote`, a posted item by reading it back, a file by opening it.
4. Before a release or the final push, one full suite on the merged state,
   through the slot (§ 3). The gate that decides "finished" sits outside
   the worker's reach (CI or the orchestrator's run), never its own word.
5. Relay the verdict with its evidence (owner-facing: plain words).

## 3b. Separate worktrees (when, how)

A worktree is a second working folder of the same repository on its own
branch, so two builders cannot overwrite each other.

- **Default in a brain: one shared tree** with path ownership and the suite
  freeze (§ 2-3): journal, handoffs, hooks and `brain_push.py` run on the
  main tree. Use a worktree only for code work where two workers must edit
  the same files, or a risky experiment.
- **How:** a separate session starts with `claude --worktree <name>`; the
  owner opens it (the sandbox keeps `.git/worktrees` read-only, so a
  session cannot add one). A subagent gets one with `isolation: worktree`
  in its definition.
- **Merge back** with the `git-work` skill; the orchestrator sets the order
  and re-checks (§ 3a) after each merge.
- **Before closing a worktree**, copy out what Git does not track or
  ignores (`.env`, scratch, `.nosync` folders): it is lost at exit.
- **Agent Teams** (experimental, off by default) do not isolate members in
  worktrees and cost several times the tokens of one session (about 7x in
  plan mode per the costs page): not used here without the owner's opt-in.

## 4. Keep every session warm

The prompt cache lasts 60 minutes; a session idle past it resumes cold and
costs more (owner, 2026-12-04, `feedback-keep-cache-warm-unattended`).

- `CronCreate` recurring every 20 minutes (it fires only while this session
  is idle): `ListAgents`; for each worker idle and not heard from or
  messaged for 40 minutes, send "Orchestrator keepalive: reply in one line
  with your state; keep waiting on your job if nothing changed." Keep the
  last-contact times in a scratch file.
- Owner mode (§ 0a): each tick also re-asks every open owner question
  older than 20 minutes, a short reminder in chat ("Still waiting: <the
  question in one line>; my recommendation: <option>"), plus a
  `PushNotification` where that tool exists. Re-ask once per tick, not
  more.
- Workers keep their own background wake (§ 2 rule 4).
- A session budget from the owner is a hard stop (owner, 2026-12-11,
  `feedback-stay-within-session-budget`). Read the real figure
  (`~/.claude/usage-now.json` once the status line writes it, with a fresh
  `at`). Without it, stop at half of any estimate, run 1 worker and no extra
  subagents, and write the handoff before the stop point. A turn count from
  the audit log undercounted by about 1.5x.
- `CronDelete` it when every worker is done.

## 5. Talk to the owner

Short, plain words (owner's language), no hashes or internal codes in the
lines they must read: what finished, what runs, what is next, and any
decision only they can take. A worker's report is relayed, never quoted
whole. The orchestrator journals a session block at each checkpoint request.
The owner is never the relay: what a live session must do (save, stop,
report, avoid overlap), the orchestrator asks it by `SendMessage`, also a
session the owner opened on their own, and tells the owner in one line
(owner, 2026-12-05, `feedback-orchestrator-talks-to-peers`). In owner mode
(§ 0a) the questions go to the owner as § 0a says, one per message.

## 6. Stop at a safe point

When the owner stops (limits, time):

1. Tell each worker: finish only the current step (commit it, or revert it
   with `git checkout` of its paths and say so), journal checkpoint, consume
   its handoff, a new handoff only for open work, report, stop.
2. When all have reported: `CronDelete`, check `git status`, write the
   orchestrator handoff with the `handoff` skill (`--supersedes` the old
   one): what is done with commits, what is next in order, carries for
   later workers, and in Next Steps: brief the owner, arm the keepalive,
   brief the new workers.
3. Journal block, commit own lines, delete own scratch files.
4. Give the owner the paste-prompt for the orchestrator only; they reopen it
   and then open 2-3 empty sessions for the workers.

## Pitfalls (observed 2026-12-03/04)

- Two `git fetch` calls in a row overwrite `FETCH_HEAD`: tell a worker
  which fetch must come last.
- `handoff.py consume` wants the bare file name.
- An automatic compaction in a worker files its own handoff; the worker
  consumes it once its work is done.
- A worker's journal lines in a shared day page may be left uncommitted:
  the orchestrator commits the page with its own lines.

## Typical errors (Giornale 05/12 lesson)

- Believing a "done" without re-running its test (§ 3a).
- Two workers on the same files, above all in Agent Teams, which do not
  isolate them.
- The manager doing the work itself instead of briefing it: write a brief.
- Losing untracked or ignored files when a worktree closes.
- Forgetting the bill: tokens grow with every worker; keep 2-3.
