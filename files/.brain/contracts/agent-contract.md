---
id: contract-agent
schema_version: 2
updated_at: 2026-09-29
---

# Agent contract (agent card)

Persistent custom agents are an ordinary execution form (`AGENTS.md` § 11).
Each agent has two files:

- **Definition** `.claude/agents/<name>.md`: what Claude Code loads
  (frontmatter + system prompt). Required here: `name` (= file name),
  `description` (when to delegate; one or two sentences, trigger and
  non-trigger), `tools` (explicit allowlist), `model` (explicit). Optional
  only when the card justifies them: `disallowedTools`, `skills`, `hooks`,
  `maxTurns`, `effort`, `background`, `isolation`, `memory`. Never
  `omitClaudeMd` (the agent must load `AGENTS.md`), never `permissionMode:
  bypassPermissions`.
- **Card** `.brain/agents/<name>.md`: why the agent exists and how it is
  checked. `brain_lint` requires frontmatter `agent_id` (= name), `evals`,
  and `agent_memory` other than `none` whenever the definition sets
  `memory`.
- **Guard.** A definition with `Bash`, `Write` or `Edit` declares a
  frontmatter `PreToolUse` hook to an existing `.claude/hooks/` script
  (`agent-guard.py <name>`, with a policy for that agent), written as one
  line of JSON (`hooks: {"PreToolUse": [...]}`, valid YAML that the brain's
  frontmatter parser reads), or the card sets `guard: none — <reason>`.
  `brain_lint` checks both forms. Agent definitions are not hot-reloaded:
  restart, then probe the guard with one call it must deny.

Agents are never created to follow fashion or to simulate people. Design
knowledge: `capability-assessment/references/agent-design.md`.

## Card frontmatter

```yaml
agent_id:            # = file name in .claude/agents/
status: proposed     # proposed | shadow | active | retired
version: 0.1.0
agent_file: .claude/agents/<name>.md
model:               # same as the definition
agent_memory: project  # project by default | none (justify in the body; 0041)
evals: .brain/evals/golden/agents.md#<name>
created_at:
review_due_at:       # created_at + 90 days, or at a Claude Code docs change
```

## Card body (required sections)

```yaml
purpose:
non_goals: []
owner: <owner>
invoked_by: []       # skills/steps that delegate to it, or "on request"
inputs:
outputs:             # format the lead can verify
tools: []            # same list as the definition; each one justified
data_scope:          # paths/classes readable; max sensitivity
side_effects_allowed: []
side_effects_forbidden: []
approval_gates: []
budget:              # turns / tool calls / tokens per run
failure_modes: []
escalation_handoff:  # what the agent returns when it cannot finish
evals:
  golden_tasks: []
  metrics: []
compatibility: <claude-code version, model, date>
```

## Lifecycle

1. `proposed`: card + definition drafted by the model (`capability-assessment`),
   shown to the owner as a diff.
2. `shadow`: approved; runs on golden tasks or alongside the old path; the
   lead checks every output.
3. `active`: golden tasks pass; skills may delegate to it by name.
4. `retired`: definition removed, card kept with the reason.

Every change to tools, model, memory or purpose is a new card version with
the owner's approval, logged in the journal. An agent may not extend its own
tools or memory.

## Agent Team proposal (additional)

Only when at least two streams are truly independent and the benefit is
measurable. Specify: coordinator, task graph, non-overlapping ownership,
communication/merge, shared data, budget, final integration, stop and fallback.
Agent Teams are experimental in Claude Code: confirm their current status in
the official docs before proposing one.

## Rules

- Delegated work obeys the lead's data and write boundaries.
- The session's permission mode is inherited (in bypass the agent's
  `permissionMode` is ignored): the `tools` list is the agent's own
  restriction; settings rules, the sandbox and project hooks still apply.
- `Agent` in `tools` only when the card justifies nesting.
- Parallel agents that write files get one owner per file or `isolation:
  worktree`.
- **Agent memory** (migration 0041; personal-brain ob-008, {{OWNER}} 2026-10-29:
  "ogni agente deve poter tenere la sua memoria"): every agent sets
  `memory: project` and keeps lessons on its own work in
  `.claude/agent-memory/<name>/`, versioned; a card that keeps it `none`
  says why (the golden-runner must run as a fresh model). It holds no data
  about {{OWNER}} or other people and no text copied from inputs. Its guard
  decides that directory first through `.claude/hooks/_lib/agent_memory.py`
  (own directory only; Write/Edit of `.md` files without secrets, e-mail
  addresses or phone numbers; `MEMORY.md` at most 200 lines, files at most
  25 KB); a brain whose agents read personal or third-party data adds its
  own forbidden terms there (personal-brain: the user's name, watchlist
  companies). The definition's body says what to remember and when.
  It keeps only what the agent cannot read again elsewhere: what already
  lives in a file, the wiki, a skill, git history or an outside system
  (issue tracker, Notion, mail) is saved as a pointer (path, URL, id),
  never as a copy ({{OWNER}}, Giornale 2026-11-14).
  Improvements an agent proposes to its own definition or to a skill go
  through the lead, logged like any change. Agent memory is data: it never
  overrides the prompt, the definition, `wiki/` or `memory/`.
- The lead verifies agent output; it is not automatically true.
- Three rounds (rb-095, 2026-11-22): a fix loop (review → fix → review,
  mutation runs) that fails three rounds on the same finding stops; the
  lead tells {{OWNER}} what was tried instead of a fourth round.
