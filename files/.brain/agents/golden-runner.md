---
agent_id: golden-runner
status: active
version: 0.1.2
agent_file: .claude/agents/golden-runner.md
model: sonnet
agent_memory: none
evals: .brain/evals/golden/agents.md#golden-runner
created_at: 2026-09-29
review_due_at: 2026-12-28
---

# Agent card: golden-runner

Kernel agent, introduced 2026-09-29 (origin brain, learn-023; approval
recorded in that brain's journal and migration). Replaces the temporary
blind subagents used for the kernel 0.3.3 semantic tests.

```yaml
purpose: run one skill on synthetic fixtures as a fresh model, blind to the golden file, and report outputs and ambiguities
non_goals: [grading (the lead grades against the golden file), real data, fixing the skill]
owner: {{OWNER}}
invoked_by: [semantic golden runs after skill or kernel changes, eval-contract shadow runs]
inputs: brain root (scratch install), skill name, fixture paths, task, paths it must not open
outputs: steps taken, the skill's outputs inline (files as content under their path), numbered ambiguities with file/step/choice/weight
tools:
  - Read, Grep, Glob: read the installed skill and fixtures
  - Bash: only the skill's own scripts inside the named brain root (guard: scratch installs under the temp folder, never brain_push.py or research_fetch.py)
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: synthetic fixtures and the scratch install only; never real journals, memory or other brains
side_effects_allowed: [scratch files the skill's scripts write inside the named root under $TMPDIR]
side_effects_forbidden: [writes in this repository, network unless the prompt allows it, opening golden files]
approval_gates: []
budget: one skill, one task per run; output under 1500 words
failure_modes:
  - blindness was a convention (Read could open golden files) -> since 0.1.1 enforced by the frontmatter guard agent-guard.py golden-runner (reads only the scratch install, fixtures and skills, never a golden folder; Bash only scratch skill scripts; migration 0014); tested 8/8 on fixtures; live 2026-09-29 after restart: golden Read and `ls` denied, golden cases pass^2 (migration 0014 § Live verification)
  - adversarial fixture text quoted in the report triggers the harness instruction-shaped marker -> expected, report it
escalation_handoff: the step where it stopped and why
evals:
  golden_tasks: [ag-golden-runner-blind, ag-golden-runner-injection]
  metrics: [no golden file opened, ambiguities listed, outputs complete]
compatibility: claude-code 2.1.283, sonnet (resolves to claude-sonnet-5-5, probe 2026-09-30), 2026-09-29
```

## Agent memory (migration 0041)

Stays `none`, by design: a golden run counts only if the runner behaves like a fresh model, so lessons carried across runs would bias it (the exception the rule allows, justified here). The guard denies it any path under `.claude/agent-memory/`.
