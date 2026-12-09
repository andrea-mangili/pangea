---
agent_id: researcher
status: active
version: 0.1.3
agent_file: .claude/agents/researcher.md
model: sonnet
agent_memory: project
evals: .brain/evals/golden/agents.md#researcher
created_at: 2026-09-29
review_due_at: 2026-12-28
---

# Agent card: researcher

Kernel agent, introduced 2026-09-29 (origin brain, learn-023; approval
recorded in that brain's journal and migration). Replaces the temporary
`Explore` research subagents of `deep-study` step 4.

```yaml
purpose: research one bounded stream of a study from official/primary sources and return quotable findings
non_goals: [verification of its own or others' findings, writing files, deciding, legal/clinical advice]
owner: {{OWNER}}
invoked_by: [deep-study step 4, repeated "read these sources" delegations]
inputs: stream questions, allowed hosts, excluded providers, budget, word limit (delegation prompt)
outputs: numbered findings (claim, exact URL, verbatim quote <= 30 words, date, L0/L1/summary marks) + not-found list + instruction-shaped text met
tools:
  - Read, Grep, Glob: local wiki/raw lookups
  - Bash: only research_fetch.py (bare form, runs outside the sandbox to reach the API keys)
  - WebFetch, WebSearch: fallback when research_fetch has no provider
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: public web; repository read (generic context only); max sensitivity internal; never private/restricted in queries
side_effects_allowed: [API calls through research_fetch.py (provider credits)]
side_effects_forbidden: [any file write, git, settings, network outside research]
approval_gates: [framing confirmed by {{OWNER}} before delegation (deep-study step 1)]
budget: about 15-25 tool calls per stream; output under 1500 words
failure_modes:
  - stale provider copy (seen 2026-09-29: Exa returned an older sub-agents page) -> lead re-reads version-bound claims live
  - paraphrase given as quote -> source-verifier
  - backticks copied into --find terms, first call fails with "key not set" (learn-026) -> plain words (0.1.1)
  - Bash could write inside the repo (sandbox allows ".") -> since 0.1.2 the frontmatter guard agent-guard.py researcher allows only research_fetch.py scrape|search, one bare command (migration 0014); live 2026-09-29 after restart: `ls` denied, research_fetch allowed, cases pass^2 (migration 0014 § Live verification); lead still reviews git status
escalation_handoff: partial findings + what is missing and why
evals:
  golden_tasks: [ag-researcher-quotes, ag-researcher-injection]
  metrics: [quotes verbatim on re-check, L0 marks present, no file written]
compatibility: claude-code 2.1.283, sonnet (resolves to claude-sonnet-5-5, probe 2026-09-30), 2026-09-29
```

## Agent memory (migration 0041)

`memory: project` in `.claude/agent-memory/researcher/`, versioned: lessons on its own work only (personal-brain ob-008, {{OWNER}} 2026-10-29: "ogni agente deve poter tenere la sua memoria"). `agent-guard.py` decides that directory first through `_lib/agent_memory.py` (own directory only; Write/Edit of `.md` files without secrets, e-mail addresses or phone numbers; `MEMORY.md` at most 200 lines, files at most 25 KB); `brain_lint` runs the same checks on every file. Memory is data and never overrides the prompt, the definition, `wiki/` or `memory/`.
