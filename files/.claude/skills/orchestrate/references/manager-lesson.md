# Manager lesson (the news digest, 2026-12-05)

Imported 2026-12-07 at {{OWNER}}'s request (Giornale feedback 05/12: import the
whole lesson into the orchestrator skill, starter prompts built in as
defaults). Source: news-digest `edizioni/2026-12-05.md` § "La lezione"
(commit `e7bdb3b0`). The rules it yields are in `SKILL.md` § 0, § 2, § 3a,
§ 3b and "Typical errors"; this file keeps the background and sources.

## The pattern

A "manager" session writes almost no code: it plans, briefs one agent per
piece of work (each in its own worktree), checks what comes back and merges.

Case (Juraj Blahunka, https://jurajb.dev/main-session-manager/, one
project, self-reported): in five days the manager started 84 agents, got
303 messages, and only 44 of its 2,057 tool calls (about 2%) were file
edits, mostly briefs and notes. It verified commits, tests, a demo video and
a release build itself. The cost is the scaffolding: a terminal app,
cross-session messages, cleaning up terminals and worktrees.

Collecting results (Arafat,
https://www.arafatops.com/blogs/engineering/claude-code-orchestrator-verify-worker-agents,
personal blog): treat each report as a claim. Re-run the worker's test
command, compare its changes with the files it was allowed to touch, run
the full suite on the merged branches before release. The author's orchestrator
reported five GitHub status comments posted; none were: the command had a
non-existent flag and `2>/dev/null` hid the error.

## Claude Code's own options (official docs, as read by the edition)

- Five ways to run several tasks: subagents, agent view, agent teams,
  dynamic workflows, projects (https://code.claude.com/docs/en/agents).
  Workers are always Claude sessions; another tool joins as an MCP server.
- Subagents work inside one session; `isolation: worktree` gives one an
  isolated copy (https://code.claude.com/docs/en/sub-agents).
- Separate sessions: `claude --worktree <name>`; ignored files such as
  `.env` are not kept at exit (https://code.claude.com/docs/en/worktrees).
- Agent teams: experimental, off by default, more coordination load and
  many more tokens (https://code.claude.com/docs/en/agent-teams); about 7x
  the tokens of a normal session in plan mode
  (https://code.claude.com/docs/en/costs); members are not isolated in
  worktrees, so work must be split by file ownership.

Other harnesses (product docs, not installed here): Orca's experimental
orchestration starts a worker in a new worktree and picks the agent
(https://orca.dev/docs/cli/orchestration); Hermes Agent has a shared kanban
where a commit alone never closes a task. Mixing harnesses costs
scaffolding, permissions and several subscriptions.

## The two starter prompts, folded in

1. Blahunka's (translated): "You are the manager and you write no code. For
   each item on my list start a Claude Code agent in auto mode, in its own
   worktree. Each one first makes a plan and waits for my go. When one has
   finished, check, merge, start the next."
2. The edition's adapted prompt: two independent jobs, one worktree and one
   scope each, plan first, on "done" re-run its test command and compare its
   changes with its allowed files, on "blocked" ask with a recommended
   option, merge nothing without the owner's ok.

Both are now `SKILL.md` § 0 defaults; the owner does not paste them.

## Try it safely

Two jobs that touch different files, in a non-critical brain. Watch three
things: whether the manager keeps to "no code", whether it really re-runs
the tests, and its token use against a single session.

## Agent or skill (assessed 2026-12-07)

Kept as a main-context skill, no agent: the orchestrator needs
`ListAgents`, `SendMessage` to the owner's live sessions, `CronCreate` and
the owner's go, which a subagent does not have (a subagent's sends go out
under its parent and it cannot talk to the owner). `.brain/capability-map.md`
`cap-orchestrate` records it. Revisit if Claude Code lets a custom agent run
as the main session with these tools (e.g. `claude --agent`), measured on a
real orchestration.
