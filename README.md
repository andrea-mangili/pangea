<p align="center">
  <img src="docs/assets/pangea-demo.gif" alt="Four project folders drift apart and their CLAUDE.md notes crumble; they merge into one Pangea brain with a journal, a memory, a wiki and guards; one signed update then reaches every brain. Pangea: a common ground for every brain you build." width="900">
</p>

<p align="center"><b>Claude Code forgets between sessions, and your projects drift apart.<br>
Pangea gives each project a brain that remembers.</b></p>

<p align="center">
  <a href="https://github.com/andrea-mangili/pangea/releases"><img alt="Release" src="https://img.shields.io/github/v/tag/andrea-mangili/pangea?label=release&color=1B2542"></a>
  <a href="https://github.com/andrea-mangili/pangea/actions"><img alt="Install and test" src="https://img.shields.io/github/actions/workflow/status/andrea-mangili/pangea/test.yml?branch=main&label=install%20%2B%20test"></a>
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-1B2542"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#what-a-day-looks-like">A day with a brain</a> ·
  <a href="#what-you-can-ask-it">What you can ask it</a> ·
  <a href="#why-not-just-claudemd">Why not just CLAUDE.md</a> ·
  <a href="#what-is-inside">What is inside</a> ·
  <a href="#how-updates-arrive">Updates</a> ·
  <a href="#questions">Questions</a>
</p>

A brain is a folder Claude Code works in. It keeps a cited wiki of what you learn, a memory
of your preferences and decisions, a journal of each day's work, and the skills and guards
that run all three. It opens the day by itself, closes yesterday's page if you forgot,
prunes what went stale and installs kernel updates on its own.

Every brain you install runs the same kernel. Fix a rule once, publish a release, and each
brain picks it up by itself, while your own notes stay as you left them.

## Quick start

You need Claude Code, Python 3.10 or newer, and Git.

```bash
git clone https://github.com/andrea-mangili/pangea.git
cd pangea
claude "Read INSTALL.md and install a Pangea brain for me"
```

Or skip the terminal and ask Claude Code directly (type it, or dictate it with `/voice`):

```text
Install a Pangea brain for me from https://github.com/andrea-mangili/pangea: clone it, read its INSTALL.md and follow it.
```

Claude asks a few questions (your name, the brain's folder, what kind of brain), checks the
package, installs it and verifies the result. Then open Claude Code in the new folder. A
short guided setup (`define-scope`) asks what the brain is for, one step at a time, and you
can change every answer later.

<details>
<summary>Install by hand</summary>

First check that the package is complete:

```bash
python3 install.py --check
```

Then install, choosing the folder, your name, the brain's name and its kind:

```bash
python3 install.py --target <folder> --owner <your name> --brain-name <brain name> --profile personal
```

There is no default kind. Pick one of these and use its options in place of
`--profile personal`:

| Kind of brain | Options |
|---|---|
| One person's life brain, with career and tasks skills | `--profile personal` |
| A shared project brain for a company | `--profile company` |
| A work or research brain with one owner | `--brain-kind personal` |
| A work or research brain for a team | `--brain-kind shared` |

The full guide is [INSTALL.md](INSTALL.md).

</details>

<details>
<summary>Already have a project folder or an older brain?</summary>

This command turns it into a brain in the same place:

```bash
python3 pangea.py migrate --source <folder>
```

The old folder is moved, whole, to `retired/` beside it. Every path the command writes is
listed in [INSTALL.md](INSTALL.md).

</details>

Runs on macOS and Linux. On Windows, use Ubuntu on WSL2: [docs/windows.md](docs/windows.md).

## What a day looks like

```text
 open Claude Code  ──▶ journal opening   yesterday's open items, what is due, what went stale
 │
 ▼
 you work as usual ──▶ memory            "remember that…"  → a labeled memory, with a review date
 │                 ──▶ wiki              a source you approve → raw/ + a cited wiki page
 │                 ──▶ guards            every tool call checked against the brain's rules
 │
 ▼
 end of the day    ──▶ journal close     what was done, decided, left open → one commit
 │
 ▼
 next morning      ──▶ update check      a newer signed Pangea release? tested on a copy, then applied
```

Hooks open and close the journal, so it gets written even when Claude forgets. Every
compaction leaves a handoff, and the session picks up from it.

## What you can ask it

You talk in plain words. Each request below starts one of the brain's skills.

| You say | What the brain does |
|---|---|
| "Remember that I review pull requests in the morning" | writes a memory, labeled as your own words, with a date to review it |
| "Add this article to the wiki" | keeps the source in `raw/` and compiles a wiki page that cites it |
| "What does the wiki say about pytest fixtures?" | answers from the wiki, naming the pages it used |
| "Study how other teams run their CI" | splits the research between agents, checks each claim against its source, writes a cited study |
| "What do you think of this plan?" | lays out the options and attacks the one you lean to before it agrees |
| "Write a handoff" | saves the goal, progress and next steps so a fresh session can resume |
| "Check the brain" | runs the structural lint and explains what it found |
| "What is out of date?" | reviews memory, wiki and notes for what stopped being true, and prunes it |

## Why not just CLAUDE.md

|  | A `CLAUDE.md` and Claude's own memory | A Pangea brain |
|---|---|---|
| Where it lives | one file, or the tool's own store | plain Markdown under git, in a folder you own |
| What it keeps | instructions and notes | a cited wiki, a daily journal, memory labeled by origin and review date |
| Who maintains it | you, when you remember | the brain: daily opening and close, pruning, instruction caps |
| Across projects | each one drifts on its own | every brain runs the same kernel and updates from signed releases |
| Across models | tied to one tool | files any model can read, plus a read-only MCP server |

## What is inside

| Layer | Where | What it holds |
|---|---|---|
| Knowledge | `wiki/`, `raw/` | your sources and the cited pages compiled from them |
| Memory | `memory/` | preferences, constraints, decisions, each with its origin and a review date |
| Journal | `journal/` | one page a day: what was done, decided and left open |
| Skills | `.claude/skills/` | 17 procedures, plus a few more from the profile |
| Guards | `.claude/hooks/` | 18 hooks on session start, prompts, tool calls and session end |
| Agents | `.claude/agents/` | 6 agents, each with its own tools and limits |
| MCP server | `.claude/mcp/` | read-only access to wiki, memory, journal and skills for other clients |

<details>
<summary>The 17 kernel skills</summary>

| Skill | What it does |
|---|---|
| `daily-journal` | opens the day with a briefing, takes checkpoints, closes the day with one commit |
| `brain-memory` | writes, recalls, supersedes and expires memories, each labeled by origin |
| `llm-wiki` | ingests an approved source, answers from the wiki with citations, lints the wiki |
| `deep-study` | splits a research question into streams and checks each claim against its primary source |
| `source-watch` | checks the sources you follow for changes and drafts a weekly report |
| `challenge` | answers a request for an opinion in four steps: context, options, attack, verification |
| `decision-panel` | puts a hard-to-undo decision through two independent attacks before it is taken |
| `brain-prune` | finds what may no longer be true or needed and keeps, updates, moves or removes it |
| `instruction-prune` | keeps the always-loaded instructions small, checking each line against what the code already enforces |
| `brain-lint` | structural lint of kernel files, settings, hooks, skills, journal and secrets |
| `handoff` | writes a handoff so a fresh session resumes where this one stopped |
| `orchestrate` | runs several parallel Claude Code sessions on one repository from one session |
| `git-work` | handles rejected pushes, diverged branches, rebase conflicts and lost work |
| `capability-assessment` | decides whether a new capability should be a skill, an agent, a hook or a tool |
| `onboard-existing-system` | read-only audit of an existing script, notebook or service before you integrate it |
| `voice` | learns how you write from text you wrote, one rule file per channel |
| `define-scope` | the guided setup of a new brain |

The `personal` profile adds `career` (job applications, CV, cover letter drafts) and
`tasks` (a to-do list kept from plain requests). The `company` profile adds `website`
(redesign, build and run the project's site).

</details>

<details>
<summary>The guards and agents</summary>

The hooks are Python, standard library only.

- At session start they load curated memory and the owner's stated rules as labeled data,
  and open the journal.
- On every prompt they check journal triggers and turn-scoped approvals, set the session
  title and show news from your other brains.
- On every tool call they guard writes to governed layers and to secrets, limit what each
  agent may do and log side effects. When a command fails, they recall the memories written
  about that error; the first time a project is touched, they show its lessons.
- At stop and session end they take journal checkpoints, nudge memory, finish pending
  journal actions, keep transcripts past Claude Code's own cleanup and write a handoff on
  every compaction.

The agents are `researcher` and `source-verifier` (read-only research and claim checks),
`code-reviewer`, `test-author` (acceptance tests written from the requirement, before the
code), `mutation-tester` (plants bugs to find what the tests miss) and `golden-runner`
(runs a skill on synthetic fixtures for evaluation).

</details>

The instructions loaded in every session weigh 15 to 19 KB (about 4,000 to
5,000 tokens). That limit is tested on every release. Each release also passes a kernel suite
of over 4,000 tests and a fresh install before it is published, and installs again on CI.

## How updates arrive

Once a day, at the journal opening, each brain looks at Pangea's release tags.

- It takes only tags signed by a key the brain lists. An unsigned newer tag is skipped and
  named.
- It waits until a release is 48 hours old, so a bad release can be pulled before it reaches
  you. You can change the delay. A release marked urgent in its signed tag is taken at once.
- It runs the brain's tests on a temporary copy first. If a test fails that did not fail
  before, nothing is applied.
- Files you changed are merged with the new text. A conflict leaves your file as it is and
  lists it.
- `journal/`, `memory/`, `wiki/`, `raw/` and your scope are never touched.

Each update is one commit and one journal line. To hold updates, set `auto_update` to `false`
or create a `STOP` file. To undo one, `git revert` its commit; a reverted release is never
applied again. More in [STABILITY.md](files/STABILITY.md). The full file list is in [KERNEL.md](KERNEL.md).

## Questions

<details>
<summary>How much of my context window does it take?</summary>

The instructions loaded in every session are 15 to 19 KB, about 4,000 to 5,000 tokens.
Everything else (wiki pages, journal, skills) is read only when a task needs it.

</details>

<details>
<summary>Can I stop or undo an update?</summary>

Yes. To keep the release you have, set `auto_update` to `false` in `.brain/config.md`, or
create this empty file in the brain's folder:

```bash
touch .brain/runtime.nosync/pangea/STOP
```

To undo an update, revert its commit (its message starts with `kernel: Pangea`):

```bash
git revert <commit>
```

More in [STABILITY.md](files/STABILITY.md).

</details>

<details>
<summary>Is it tied to Claude?</summary>

The skills and hooks run in Claude Code. What the brain knows is plain Markdown under git, so
any model or editor can read it, and the read-only MCP server serves wiki, memory, journal
and skills to other clients such as Codex and Claude Desktop.

</details>

<details>
<summary>Can a team share a brain?</summary>

Yes. Install it with the `company` profile, or with `--brain-kind shared` for a team's work
or research brain.

</details>

<details>
<summary>What if I picked the wrong kind of brain?</summary>

Change it in place, from the brain's folder:

```bash
python3 .claude/skills/daily-journal/scripts/pangea_update.py reprofile --profile <right one>
```

Use `--no-profile` for a work or research brain. Files you edited are kept and listed.

</details>

<p align="center"><sub>Before the drift, every land was one.</sub><br>
<sub>Made by Andrea Mangili · <a href="LICENSE">Apache 2.0</a></sub></p>
