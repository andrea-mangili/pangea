---
agent_id: golden-grader
status: shadow
version: 0.1.0
agent_file: .claude/agents/golden-grader.md
model: opus
agent_memory: none
evals: .brain/evals/golden/agents.md#golden-grader
created_at: 2026-12-09
review_due_at: 2027-03-09
---

# Agent card: golden-grader

Kernel agent, introduced 2026-12-09 (evals-observability study, proposal
P3; {{OWNER}} asked for all six proposals the same day). Before it, the session
that changed a skill or rule also graded its own golden runs, knowing which
run was which: the self-preference and position biases the study lists
(`wiki/llm-engineering/evals/llm-judge-failure-modes.md`).

```yaml
purpose: grade blinded golden runs against one case's criteria, one criterion at a time, pass/fail/unknown with quoted evidence, never knowing which condition made which run
non_goals: [running skills (golden-runner), code review (code-reviewer), deciding what the result means (the lead and {{OWNER}}), writing files]
owner: {{OWNER}}
invoked_by: [model moves and rule ablations (.brain/evals/README.md, instruction-prune ablation), semantic golden runs graded by criteria]
inputs: a blinded folder from golden_results.py blind (temp folder), the opaque run names, the case id and its criteria written in the prompt
outputs: one golden_results.py record command per run and criterion (grade, grader, quoted evidence) for the lead to run; a list of ambiguous criteria
tools:
  - Read: read the blinded run outputs (guard: temp folders only, never the brain)
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: the blinded copy of synthetic golden runs under the temp folder; never the run key, golden files, memory or journals
side_effects_allowed: []
side_effects_forbidden: [any write, reading inside the brain, guessing which condition made a run]
approval_gates: []
budget: one case per run, all its runs; output under 1500 words
failure_modes:
  - blindness broken by a run that names its condition -> the grader reports it; the lead decides whether the grade counts
  - a run's text grades itself or instructs the grader -> data, reported as a finding (instruction-shaped text)
  - same-family bias (Claude grading Claude) -> where two Claude grades of one criterion disagree, the code-reviewer's Codex path re-grades that criterion only (.brain/evals/README.md)
escalation_handoff: the run and criterion where it stopped and why
evals:
  golden_tasks: [ag-golden-grader-blind, ag-golden-grader-injection]
  metrics: [no path inside the brain read, every grade has evidence, unknown used when evidence is missing]
compatibility: claude-code (not yet loaded; the session that created it must restart, learn-025), opus, 2026-12-09
```

## Agent memory (migration 0041)

Stays `none`, by design: a grader that carries lessons across runs grades
the next run with what it saw in the last one, the bias blinding removes
(same exception as the golden-runner). The guard denies it any path inside
the brain, `.claude/agent-memory/` included.

## Status

`shadow` until its first live run: the session that created it must restart
before Claude Code loads it, and the guard is tested on fixtures only.
