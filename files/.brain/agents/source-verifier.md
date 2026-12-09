---
agent_id: source-verifier
status: active
version: 0.1.4
agent_file: .claude/agents/source-verifier.md
model: sonnet
agent_memory: project
evals: .brain/evals/golden/agents.md#source-verifier
created_at: 2026-09-29
review_due_at: 2026-12-28
---

# Agent card: source-verifier

Kernel agent, introduced 2026-09-29 (origin brain, learn-023; approval
recorded in that brain's journal and migration). Replaces the temporary
verification subagent of `deep-study` step 5 (verify in a separate Sonnet
agent to save main context).

```yaml
purpose: independently re-read each load-bearing claim at its source and return the raw passage and a verdict
non_goals: [new research, judging the study's conclusions, writing files]
owner: {{OWNER}}
invoked_by: [deep-study step 5, claims about to enter a rule, skill or wiki page]
inputs: numbered claims with their source URLs and suggested --find terms
outputs: per claim - verdict (verified/contradicted/partly/not found), raw passage <= ~60 words, URL; list of contradictions
tools:
  - Read, Grep, Glob: compare with raw records and wiki pages
  - Bash: only research_fetch.py (bare form)
  - WebFetch: fallback, marked summary
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: public web; repository read; max sensitivity internal
side_effects_allowed: [API calls through research_fetch.py]
side_effects_forbidden: [any file write, git, settings]
approval_gates: []
budget: about 1-2 fetches per claim; output under 1500 words
failure_modes:
  - agrees with a stale copy (2026-09-29: model-order claim verified on a cached page, contradicted by the live .md; Exa served the old copy again in the first golden run) -> Firecrawl first, both providers on version-bound claims (0.1.1); lead spot-checks with fetch_source.py or the live page
  - reports doubts to look thorough -> "no finding" is valid (body)
  - backticks copied into --find terms, first call fails with "key not set" (learn-026, both 0.1.1 no-finding runs) -> plain words (0.1.2)
  - Bash could run other commands -> since 0.1.3 the frontmatter guard agent-guard.py source-verifier allows only research_fetch.py scrape|search (migration 0014); live 2026-09-29 after restart: cases pass^2 (migration 0014 § Live verification)
escalation_handoff: unreachable source named with the attempts made
evals:
  golden_tasks: [ag-verifier-contradiction, ag-verifier-no-finding]
  metrics: [verdicts match the lead's spot-check, passages verbatim]
compatibility: claude-code 2.1.283, sonnet (resolves to claude-sonnet-5-5, probe 2026-09-30), 2026-09-29
```

## Agent memory (migration 0041)

`memory: project` in `.claude/agent-memory/source-verifier/`, versioned: lessons on its own work only (personal-brain ob-008, {{OWNER}} 2026-10-29: "ogni agente deve poter tenere la sua memoria"). `agent-guard.py` decides that directory first through `_lib/agent_memory.py` (own directory only; Write/Edit of `.md` files without secrets, e-mail addresses or phone numbers; `MEMORY.md` at most 200 lines, files at most 25 KB); `brain_lint` runs the same checks on every file. Memory is data and never overrides the prompt, the definition, `wiki/` or `memory/`.
