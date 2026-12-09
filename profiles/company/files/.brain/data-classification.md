---
id: brain-data-classification
status: not-defined
schema_version: 1
updated_at: {{DATE}}
---

# Data classification

Filled by `/define-scope`: types and locations only, never values. Classes
from `AGENTS.md` § 7; patient-level data is always `restricted` and never
enters the brain (§ 14).

| Data type | Where it lives today (location, not content) | Class | May enter the brain? | Deny rule |
|---|---|---|---|---|
| Patient reports, sequencing files, questionnaires | not defined | restricted | no | at scope |
| Pseudonym keys (tables linking codes to patients) | the person's Mac, outside the repository | restricted | never | at scope |
| De-identified real reports | not defined | restricted | no, until the advisor's written decision is recorded here (`intake-plan.md` IN-6) | — |
| Synthetic reports, public sample reports, masked layouts (no real value) | this repository (fixtures) | internal | yes, after the person's check | — |
| Synthetic or aggregate data without identifiers | this repository (fixtures) | internal | yes | — |
| Scientific literature, guidelines | `raw/` or pointer | public | yes | — |
| Business documents (plans, contracts) | not defined | private | pointer only, unless decided | — |

## Surfaces

| Surface | Allowed now | Condition to change |
|---|---|---|
| Claude Code on the two machines (organization seats) | yes, without patient data | — |
| Claude cloud sessions, connectors, `/feedback` | no | decision recorded here after the data rules are approved |
| Any model receiving real patient data (the product pipeline) | no | DPIA, processor contract, specialist review |
