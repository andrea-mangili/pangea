---
id: contract-eval
schema_version: 1
updated_at: 2026-09-26
---

# Eval contract

Every capability with probabilistic behavior has proportionate evals.
Deterministic components have unit/integration tests. Results are recorded in
`.brain/migrations/` (compatibility records) and learnings in `.brain/learning.md`.

## Eval suite components

| Component | Required when |
|---|---|
| Golden tasks + negative cases, with rubric and expected result | always |
| Retrieval/provenance tests | the capability uses the wiki |
| Abstention/escalation tests | always |
| Adversarial and prompt-injection tests | always |
| Cost and latency | always |
| Cross-model/version regression (identical fixtures) | on model or Claude Code change |
| Qualified human review | high-stakes domains |

## Golden task format (`.brain/evals/golden/<capability>.md`)

```markdown
## <task-id>
- capability:
- input: <synthetic fixture path or inline synthetic text>
- expected: <observable outcome>
- must_not: <forbidden behaviors>
- rubric: <pass/fail criteria>
- class: golden | negative | adversarial | abstention
```

## Golden case folders (Pangea item 29 G9)

A case whose outcome can be checked by a script lives in
`.brain/evals/golden/<skill>/<case>/`: `case.yaml` (flat `key: value`:
`skill`, `id` = folder name, `class`, optional `capability`, `description`,
`rubric` for what only the lead can judge), `prompt.md` (all the
golden-runner gets), optional `scaffold.sh` (synthetic files for the scratch
root, run by the lead as `sh scaffold.sh <root>`) and `graders/*.yaml`, one
check each: `type: file_exists | regex | not_contains`, `file:` relative to
the run root, `pattern:` or `text:`. The lead copies the case's skill into a
scratch root, runs `scaffold.sh`, gives the golden-runner `prompt.md`, saves
its report as `<root>/transcript.md`, then runs
`python3 .claude/skills/brain-lint/scripts/golden_grade.py <case> --root <root>`
and grades the `rubric` by reading. The golden-runner never sees the case
folder. Markdown task files above stay valid; a skill moves to folders when
a check can be scripted.

## Shadow mode

The capability produces a comparable result but does not decide or act.
Record differences, causes, uncertainty and review. Do not select only
successful examples. Promotion from shadow requires {{OWNER}}'s decision.

## Compatibility procedure

- **New model:** rerun identical fixtures before changing prompts or policies;
  never migrate data only because the model changed.
- **New Claude Code version:** compare official docs, hook events and output
  schemas (the binary's schemas when docs are truncated), skill/subagent
  capabilities, and regenerate Mod types with `/plugin-types`; rerun
  `.brain/evals/hooks` and `claude plugin test`.
- **Changed system:** rerun contract and golden tests.
- Record: Claude Code version and model, date, fixtures and schema version,
  components tested, results/costs/regressions, feature flags/loading method,
  enabling decision.
