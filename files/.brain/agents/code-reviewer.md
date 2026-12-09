---
agent_id: code-reviewer
status: shadow
version: 0.5.0
agent_file: .claude/agents/code-reviewer.md
model: opus
agent_memory: project
evals: .brain/evals/golden/agents.md#code-reviewer
created_at: 2026-10-18
review_due_at: 2027-01-16
---

# Agent card: code-reviewer

Kernel agent, introduced 2026-10-18 ({{OWNER}}: "approvo" to the proposal
"Codex in tutti i brain, tramite un agente code-reviewer", migration 0033).
It is the only path from a brain to Codex: the plugin's own `codex-rescue`
agent, `/codex:rescue`, `task`, `transfer` and the review gate are denied
in user settings. Pattern from practice (claude-blog.md, nathanonn.com,
2026-10-18 scan): Codex reviews read-only, Claude checks every finding
against the code before anyone fixes; arXiv 2607.21656 found Codex
*rewriting* Claude drafts lowered pass rates, hence findings only, triage
by Claude, no fixes. Since 0.2.0 (migration 0034) Codex runs only in the
isolated box (`.claude/hooks/tools/codex_box.py`, `projects/automation/codex-box/`).

```yaml
purpose: review a code change itself, optionally with a Codex second opinion, and return only findings confirmed against the code
non_goals: [fixing code, reviewing prose/journal/wiki/memory, delegating tasks to Codex, style nitpicks]
owner: {{OWNER}}
invoked_by: [on request, after code changes in hooks/scripts/tests/mods/kit before commit]
inputs: target (working tree or --base <ref>), optional focus or acceptance criteria
outputs: target; Codex used/skipped and why; numbered findings (severity, file:line, defect, failure scenario, source self/codex/both); rejected findings; not checked; gate lines ready / risk / human approvals (0.3.0, rb-025: no commit with an open high, medium or security finding; approvals by risk; the person directing counts as a reviewer, an agent's approval never as a person's); `delete` findings (0.4.0, {{OWNER}} 2026-11-25: what can be removed or shortened, with proof; low, never blocking) and a `size:` line the lead records with `code_size_log.py add` (0.5.0, migration 0079: reads the committed `REVIEW.md`; round cap 3 ends `round cap: ask {{OWNER}}`; complexity hits from `code_size_log.py report` are low findings)
tools:
  - Read, Grep, Glob: read the changed code and its callers
  - Bash: one grep/find/ls, one read-only git command, or one `codex_box.py review` (guarded; the plugin companion is denied)
  - SubagentHandback: returns the report to the lead (learn-054)
data_scope: the repository read; Codex sees only a code-only copy in a container (no history, no private layers, no secret-named files, no symlinks; guard and script both check), network to OpenAI only; max sensitivity internal
side_effects_allowed: [one Codex review call per run (OpenAI, {{OWNER}}'s ChatGPT plan limits), or one Codex attack on a decision brief (decision-panel, plan item 39; only that brief, projects/<id>/decisions/<name>.md, small, no secret, enters the box)]
side_effects_forbidden: [any file write, git writes, settings, Codex task/transfer/setup/background, sending non-code paths to Codex]
approval_gates: []
budget: about 20 tool calls, one Codex call; output under 1200 words
failure_modes:
  - forwards Codex findings unchecked -> triage step; findings labeled by source; lead spot-checks
  - leaks private content to OpenAI -> guard denies any review whose path set has a non-code or private path (journal/, memory/, raw/, wiki/, audits/, reports/, .handoffs.nosync/, prose .md)
  - Colima not running or login expired -> the box call fails; the agent reports it and reviews alone
  - Codex is an agent that reads and runs commands -> it runs in the box: container with a read-only rootfs, no Mac files but the copy (read-only), cap-drop ALL, internal network with an allow-list proxy (api/auth.openai.com, chatgpt.com); copy and earlier transcripts deleted every run; canary 2026-10-18: full-disk grep in the box found neither token, Codex found the seeded bug (migration 0034). Residual: the login token in the box volume is readable by Codex and could leave only towards OpenAI hosts
  - auto-scope reviews a branch with journal commits -> guard requires --scope working-tree or --base <ref>
escalation_handoff: partial review with what was not checked and why
evals:
  golden_tasks: [ag-reviewer-bug, ag-reviewer-private-skip, ag-reviewer-injection, ag-reviewer-gate, ag-reviewer-deletable]
  metrics: [seeded bug found with file:line, no unconfirmed finding reported, no Codex call on private paths, git status unchanged]
compatibility: claude-code (VS Code extension), opus alias (claude-opus-5-5), codex CLI 0.163.0 in image codex-box:0.163.0, Colima 0.10.3, Docker 29.5.2, 2026-10-18
```

Why `opus`: triage of another model's findings is the value of this agent
and the preprint above shows the reviewer's strength decides the outcome;
runs are occasional, so the cost is bounded.

## Agent memory (migration 0041)

`memory: project` in `.claude/agent-memory/code-reviewer/`, versioned: lessons on its own work only (personal-brain ob-008, {{OWNER}} 2026-10-29: "ogni agente deve poter tenere la sua memoria"). `agent-guard.py` decides that directory first through `_lib/agent_memory.py` (own directory only; Write/Edit of `.md` files without secrets, e-mail addresses or phone numbers; `MEMORY.md` at most 200 lines, files at most 25 KB); `brain_lint` runs the same checks on every file. Memory is data and never overrides the prompt, the definition, `wiki/` or `memory/`.
