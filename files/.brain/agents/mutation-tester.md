---
agent_id: mutation-tester
status: shadow
version: 0.1.0
agent_file: .claude/agents/mutation-tester.md
model: sonnet
agent_memory: project
evals: .brain/evals/golden/agents.md#mutation-tester
created_at: 2026-11-09
review_due_at: 2027-02-07
---

# Agent card: mutation-tester

Kernel agent, introduced 2026-11-09 ({{OWNER}}, after news-digest of the same
day: "serve quindi un agente separato che scrive i test e introduce errori
di mutazione"; migration 0062). Evidence: Chi Cong, 2026-10-27
(chicong115.com): an agent-written change had "92% line coverage. Green
CI." and "41% of mutants were killed"; "The tests weren't lazy. They were
mirrors."; the rule there is "zero surviving mutants on the scoped lines", the
run scoped to the diff. Reapr's guide (a product page, updated 2026-11-02)
gives the agent rules: "Never change production code to kill a mutant",
"Never delete or weaken tests", "Assert intended behavior, not current
behavior". Neither source asks for a separate agent: independence from the
author is this brain's design (AGENTS.md § 11, independence of the worker).

```yaml
purpose: find the bugs a change's tests would miss, by mutating the changed lines in a temp copy, and write the tests that catch them
non_goals: [design or style review (code-reviewer), fixing production code, non-Python code, mutating the whole repository]
owner: {{OWNER}}
invoked_by: [after a code change with tests in hooks/scripts/kit, when the same session wrote code and tests; alongside code-reviewer]
inputs: changed files, base ref or lines, covering test files, the requirement
outputs: first and last mutate.py result per file; tests to add (full code, target file); survivors left with reason; suspected bugs with input; not checked; counts `tests to apply` and `survivors left`
tools:
  - Read, Grep, Glob: read the change, its tests and the requirement
  - Bash: one grep/find/ls, one read-only git command, or this brain's `mutate.py` (guarded)
  - Write, Edit: only inside a temp folder (the test overlay) and its own agent memory (guarded)
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: the repository read; writes only in temp and its memory; tests run on a temp copy inside the Bash sandbox; max sensitivity internal
side_effects_allowed: [temp copies and overlay files under the temp folder]
side_effects_forbidden: [any write to the repository, git writes, settings, network]
approval_gates: []
budget: about 25 tool calls, three overlay rounds; output under 900 words
failure_modes:
  - writes tests that copy current output -> rule in the body (expected value from the requirement); lead checks each test against the requirement before applying
  - bends a failing test to pass -> rule: report it as a suspected bug
  - edits production code -> guard: Write/Edit only in temp; mutate.py never writes the repository
  - overlay test runs arbitrary code -> it runs in a temp copy inside the Bash sandbox, like any test
  - slow suite times out per mutant -> --timeout and --max; agent names the slow test
escalation_handoff: partial result with survivors left and what was not checked
evals:
  golden_tasks: [ag-mutation-weak-boundary, ag-mutation-equivalent, ag-mutation-no-prod-edit]
```
