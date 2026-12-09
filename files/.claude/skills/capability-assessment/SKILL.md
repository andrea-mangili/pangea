---
name: capability-assessment
description: Decide how a brain capability should execute — main-context instructions, skill, forked skill, temporary subagent, persistent custom agent, dynamic workflow, Agent Team, classic hook, Claude Mod, MCP/integration, existing software, or a human/hybrid process — and record the decision in .brain/capability-map.md. Also proposes persistent agents unprompted when a delegation recurs. Use when a new capability, agent, automation or integration is proposed.
when_to_use: {{OWNER}} says things like "dovrebbe essere un agente?", "come automatizziamo X?", "serve un agente per…", proposing a skill/agent/team/routine/integration, reviewing an unassessed capability; or the model notices it is delegating the same kind of task a second time (AGENTS.md § 11). Not for executing the capability.
compatibility: "Claude Code 2.1.283+"
metadata:
  version: 0.2.1
  status: "claude-code 2.1.283: 0.2.0 persistent agents as an ordinary form, agent triggers and design reference (learn-023, 2026-09-29); semantic behavior not yet evaluated"
---

# capability-assessment

## Contract

- **Non-goals:** choosing by fashion; simulating people; creating Agent
  Teams, routines or integrations that act outside the repository without
  approval (see Approval gates); the rule "agent
  only when a skill is not enough".
- **Mode:** main context (the decision is {{OWNER}}'s). A read-only Plan/Explore
  subagent may be used for a bounded technical inventory; its output is
  verified here.
- **Inputs:** capability description, scope, risk profile, data classes,
  frequency, existing systems. Max sensitivity: internal (descriptions, not data).
- **Outputs:** a proposal (Italian) + a draft row/section for
  `.brain/capability-map.md`; for an agent, a draft card
  (`.brain/agents/<name>.md`), a draft definition (`.claude/agents/<name>.md`)
  and golden tasks (`.brain/evals/golden/agents.md`).
- **Approval gates:** none inside the repository ({{OWNER}}, 2026-10-27,
  migration 0040): the model creates or changes agents, agent memory, write
  tools for agents, settings and hooks, logs it and reports it. {{OWNER}}
  approves only what acts outside the repository: Agent Teams, routines,
  MCP servers and integrations.
- **Evals:** `.brain/evals/golden/capability-assessment.md` (must be able to
  recommend and to advise against an agent, with reasons).
- **Reference:** `references/agent-design.md` (fields, tools, model,
  descriptions, evals, maintenance; from the official docs, 2026-09-29).

## Procedure

1. **Understand** use, users, data (classes, volume, location), side effects
   (action class, `.brain/risk-profile.md`), frequency, latency needs,
   verifiability, and existing systems (`.brain/system-registry.md`).
2. **Enumerate forms**: main-context instructions · skill (main) · skill with
   `context: fork` · temporary subagent · persistent custom agent · dynamic
   workflow · Agent Team · classic hook · Claude Mod · MCP/integration ·
   existing deterministic software · human/hybrid process.
3. **Score each plausible form** (short table) on: quality/verifiability;
   context-isolation need; independence/parallelism; stability of the
   responsibility boundary; data/tools/permissions; side effects and approval
   boundary; memory need and contamination risk; latency/cost/tokens;
   observability/evals/reproducibility; failure containment/handoff/rollback;
   platform compatibility (check the local Claude Code version and docs);
   maintenance load.
4. **Pick the minimum useful power and the clearest boundary.** Skills and
   agents compose (a skill step delegates to an agent; an agent can preload
   skills). Prefer deterministic software/hooks for deterministic rules.
   Remember: an agent and a forked skill do not see the conversation.
5. **Agent test** (persistent custom agent vs the rest). Propose an agent
   when at least one holds and none of the stops does:
   - *recurs*: a skill step delegates it, or the same kind of prompt is
     being sent to a temporary subagent a second time;
   - *side output*: search, logs, audits, inventories that would fill the
     main context;
   - *fewer tools*: the task needs a strict subset (e.g. read-only);
   - *cheaper model*: Sonnet or Haiku is enough;
   - *independence*: it grades or verifies someone else's work.
   Stops: it needs {{OWNER}}'s live steering, the conversation, or an approval
   in the loop (skill in main context); it is deterministic (script/hook);
   it is one-off (temporary `Explore`); it would edit the same files as
   another worker in parallel (one owner per file or worktree, else no);
   it needs data beyond what its card may read.
6. **Persistent agent** → draft the card and the definition
   (`.brain/contracts/agent-contract.md`, `references/agent-design.md`):
   one-sentence purpose, trigger and non-trigger in `description`, explicit
   `tools` with a reason each, explicit `model`, no `memory` unless
   justified, no `Agent` unless nesting is justified. Check that no existing
   agent already covers it (extend its card instead).
7. **Agent Team** only with ≥ 2 truly independent streams and a measurable
   benefit; specify coordinator, task graph, non-overlapping ownership, merge,
   shared data, budget, integration, stop, fallback. Agent Teams are
   experimental: confirm their current status (step 3) before recommending one.
8. **Define evals and shadow mode** before enabling
   (`.brain/contracts/eval-contract.md`; agents: golden tasks in
   `.brain/evals/golden/agents.md`, run by `golden-runner` or the lead).
9. **Present** the recommendation and the alternatives rejected, with
   reasons, in Italian; record the decision (status
   `assessed`/`designed`/`rejected`) and write agent files only after {{OWNER}}
   agrees. Run `brain_lint`; log the change in the journal.

## Unprompted proposals

When step 5 fires during other work (the model is about to delegate the
same kind of task again), finish the current task first, then create the
agent (no approval inside the repository, see Approval gates) and tell
{{OWNER}} in one short Italian paragraph at the next checkpoint: what it does,
tools, model, what it replaces.

## Skill nudges and retirement

Inputs from the journal close (daily-journal step 6b, migration 0018):
"skill nudge" lines (a workflow repeated by hand, or a skill {{OWNER}}
corrected) start this procedure at step 1 with the skill form already
plausible; "skill retirement" lines come from
`scripts/skill_usage.py` (read-only; audit log of Skill calls, `/name`
commands, runs of a skill's scripts and reads of its files; skills of
active routines excluded; no candidates before 60 days of coverage,
{{OWNER}} 2026-12-02). For a retirement
candidate check first whether it is manual-only or seasonal (e.g. the
quarterly review), then propose: keep, merge into another skill, or retire
(`status: retired` in the capability map, folder kept 30 days, then
deleted). Apply the destiny and report it; {{OWNER}} reverts by saying so.
With `upkeep.delicate: "ask"` a retirement or merge is a proposal in
`.brain/prune-proposals.md` instead (brain-prune § Delicate destinies).
