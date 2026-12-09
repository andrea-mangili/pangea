---
id: brain-learning
status: active
schema_version: 1
updated_at: {{DATE}}
---

# Learning log

Improvements to skills, agents, hooks, schema, policies and evals. Since
migration 0040 ({{OWNER}}, 2026-10-27) the session applies an entry as soon as
it has evidence, a metric and a guardrail, and records it here
(`decision: applied (date, commit)`); {{OWNER}} reverts by saying so.
Structural changes are also recorded in `.brain/migrations/`.

## Entry format

```markdown
## [YYYY-MM-DD] <short title>
- id: learn-<nnn>
- target: <skill/hook/schema/policy/eval path>
- hypothesis:
- evidence: <journal/eval/run pointers; include failures, not only successes>
- proposed delta:
- metric:
- guardrail:
- result: <pending | shadow result | eval result>
- decision: applied (date, commit) | rejected (reason) | reverted (by {{OWNER}}, date)
```

## Entries
