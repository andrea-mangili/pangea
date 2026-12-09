---
id: brain-roles
status: not-defined
schema_version: 1
updated_at: {{DATE}}
---

# People, roles and approvals

Filled by `/define-scope` from the interview (question 10). Until then the
roles and approvals below are **proposals**, not facts; only the names are
known. Names only, no contact details. `AGENTS.md` § 14 explains how
approvals by role work.

| Person | Role | Claude account | Machine | Approves |
|---|---|---|---|---|
| {{OWNER}} | not defined (question 10) | organization seat (to confirm at scope) | own clone | not defined (question 10) |
| {{LEAD}} | not defined (question 10) | organization seat (to confirm at scope) | own clone | not defined (question 10) |
| (at scope) | legal and privacy advisor | none unless decided | — | answers to legal and privacy questions (the brain gives no legal advice) |

Known facts only: {{OWNER}} installed the brain and keeps its journal
(`.brain/config.md`, set at install). Roles in the project and approvals are
not assumed: rows nobody answered stay "not defined". "The person named at
question 10" below means the answer to "chi approva cosa" for that change;
unanswered means both people.

## Approval matrix

| Change | Who approves | Gate |
|---|---|---|
| Settings, hooks, confirmed memory, `rm -rf` | the person named at question 10 (until then: both, in one message) | technical: the approval phrase in the prompt; the hook cannot tell who typed it, so the journal records who approved |
| Scope, risk profile, roles | both people | convention; recorded in the migration |
| New or changed agent (`.claude/agents/`, card in `.brain/agents/`) | the person named at question 10 (until then: both) | convention; `brain_lint` checks card, tools, model, memory; recorded in the journal |
| Scientific/clinical wiki page beyond `emergent` | the person named at question 10 (until then: both) | convention; recorded in the journal |
| Claims registry entry (product and website) | claims reviewer named at scope (proposal: {{OWNER}} or {{LEAD}}) | convention; recorded in the journal |
| Intended use, data classification | the person named at question 10 (until then: both; a specialist when required) | convention |
| Legal or privacy question | legal and privacy advisor, by hand | the brain prepares the question, never the answer |
| Anything outside this repository (accounts, GitHub, contracts, product release) | the person responsible, by hand | not done by the model |
