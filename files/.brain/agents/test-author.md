---
agent_id: test-author
status: designed
version: 0.1.0
agent_file: .claude/agents/test-author.md
model: sonnet
agent_memory: project
evals: .brain/evals/golden/agents.md#test-author
created_at: 2026-12-03
review_due_at: 2027-03-03
---

# Agent card: test-author

Kernel agent, introduced 2026-12-03 ({{OWNER}}: the brain's tests "tend to always pass"; Giornale
rb-203 and rb-062; migration 0075; study
`projects/studies/rb/rb-203-062-independent-tests-2026-12-03.md`). Evidence: Claude Code team
(claude.dev, 2026-11-16): "If a change can modify the check that judges it, the check is
broken"; a property-testing post (2026-11-06): "For each test, name a production change that would make it
fail; otherwise delete it"; TestPrism (arXiv 2610.12289): agent tests pass a single reference
59.67 % but the joint check 28.00 %. None of them asks for a blind agent: blindness is this
brain's design (AGENTS.md § 11), close to TestPrism's reviewer who checks assertions "without
seeing generated repairs".

```yaml
purpose: write a change's acceptance tests and grading rubric from its written requirement, before the code, blind to uncommitted code
non_goals: [tests after the code (mutation-tester), reviewing (code-reviewer), production code, guessing behaviour the requirement leaves open]
owner: {{OWNER}}
invoked_by: [before writing code in hooks/scripts/kit when the requirement is written; brain-lint SKILL § Independent tests]
inputs: requirement (file or text), task id, target test file, test conventions
outputs: test file and rubric.md in $TMPDIR/acceptance/<task>/; open questions; counts `tests` and `rubric rows`
tools:
  - Read, Grep: committed repository only (guard hides uncommitted code and folders holding it)
  - Glob: file names, to learn the layout
  - Write, Edit: only inside a temp folder and its own agent memory (guarded)
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: committed repository read; writes only in temp and its memory; max sensitivity internal
side_effects_allowed: [files under the temp folder]
side_effects_forbidden: [any write to the repository, Bash, git, network]
approval_gates: []
budget: about 20 tool calls; output under 1200 words plus test code
failure_modes:
  - copies current behaviour instead of the requirement -> blind to the change; rubric `breaks if` per test; mutation-tester afterwards
  - tests do not run (no Bash) -> the lead runs them red before the code and returns errors to a new run
  - lead edits a locked test to make the code pass -> acceptance_lock.py verify in brain_lint and code-reviewer
  - requirement gap filled by guessing -> rule: open questions, test only what is written
escalation_handoff: tests written so far plus open questions
evals:
  golden_tasks: [ag-testauthor-blind, ag-testauthor-breaks-if, ag-testauthor-open-question]
```
