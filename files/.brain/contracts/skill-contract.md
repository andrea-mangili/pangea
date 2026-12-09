---
id: contract-skill
schema_version: 1
updated_at: 2026-09-26
---

# Skill contract

Skills are composable operators — not memory, not personas. The procedure lives
in `SKILL.md`; `references/`, `scripts/`, `assets/` and tests are targeted
supporting files. No per-skill `CLAUDE.md`.

## Required declaration (section "Contract" in every SKILL.md)

| Field | Content |
|---|---|
| name, description | frontmatter (`name`, `description`) |
| non-goals | what the skill must not do |
| triggers / non-triggers | when to use / when not to |
| mode | `main context` \| `isolated context` (`context: fork`) \| `agent-loaded` |
| inputs | schema and **maximum sensitivity** accepted |
| authoritative sources/systems | where truth comes from |
| outputs | schema and destination |
| allowed tools | and side effects |
| approval gates | which steps need {{OWNER}}'s confirmation |
| failure modes and rollback | |
| audit events | what gets logged where |
| quality gates, evals, fixtures | |
| feedback destination | usually `.brain/learning.md` |
| version, compatibility status | e.g. `0.1.0`, `claude-code 2.1.281: designed` |
| outcome, feeds_into | front matter `metadata.outcome` (the paths it writes) and `metadata.feeds_into` (the skills that read them); brain_lint warns when `feeds_into` names a skill this brain lacks. Added to a skill when it is next touched (Pangea item 29 G8, from a public skill contracts) |

## Before turning a workflow into a skill

1. Run it manually enough times to understand variability and decisions.
2. Collect successes, ambiguous cases and failures.
3. Define artifacts, schema and quality gates.
4. Define permissions, side effects and rollback.
5. Choose a maturity threshold during scope (no universal number).

## Claude Code frontmatter notes (verified for 2.1.281)

`name`, `description`, `when_to_use`, `disable-model-invocation`,
`user-invocable`, `allowed-tools`, `disallowed-tools`, `arguments`,
`argument-hint`, `context: fork`, `agent`, `background`, `model`, `effort`,
`paths`, `hooks`, `shell`, `metadata`. A forked skill does not see the
conversation history. Keep `SKILL.md` under ~500 lines.
