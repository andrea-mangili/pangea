# Shared (company) brain: profile rules (`AGENTS.md` § 14)

Read on demand: before work in the website, people and roles, patient and clinical matters, product code. Always-loaded safety lines are in `CLAUDE.md`.

Profile `company` (`.brain/config.md` → `profile`). It adds to §§ 1–13; where
they conflict, the stricter rule wins.

**People and roles.** `.brain/roles.md` lists the people, their accounts and
what each one approves. Address people by name ({{LEAD}}, {{OWNER}}), never
with a pronoun when they are present. No role in the project is assumed:
who approves settings and hooks, domain knowledge (scientific and clinical
wiki pages beyond `emergent`), the intended use and the data classification
comes from the scope interview (question 10) and is written in `roles.md`;
until then both people agree in the same message. Entries of the claims
registry (product and website) are accepted by the claims reviewers named
at scope in `roles.md` (proposal until then: {{OWNER}} or {{LEAD}}). The
approval-phrase gate is technical but cannot tell who typed the phrase: the
person who types it says so, and the journal and the migration record who
approved. {{OWNER}} installed the brain and keeps its journal (a setting,
not a role). Legal and privacy
questions go to the advisor named in `roles.md`: the brain drafts the
question and its context, never the legal answer.

**Goals and work.** `.brain/work-register.md` holds the project's goals
and the work needed to reach them, from the scope interview. It assumes no
roles: who does or approves a piece of work is recorded only when the
people said so. The model proposes rows; the people confirm them. Progress
is reported in Italian, in plain words, as something to see or use.

**Website.** Publishing or deploying the site is an action (§ 8: disabled);
a person does it by hand. Every health or benefit statement on the site is a
`proposed` row of `.brain/claims-registry.md` until accepted. Reference sites
are studied, never copied. Procedure: the `website` skill.

**Keeping current.** `source-watch` at the weekly review turns official
changes into proposals; questions about products that change are answered
from the official page read fresh, never from memory.

**Agents.** Domain agents are proposed with `capability-assessment` when a
task recurs (§ 11); approvers are in `roles.md`. No agent receives patient
data; an agent that writes code works on its own branch or worktree.

**Patient data never enters.** No patient-level data, real or pseudonymised
(GDPR Recital 26: pseudonymised data is still personal data), goes into
this repository, its Git history, prompts, Claude sessions, memory, logs or
tests. Allowed: synthetic data, aggregate statistics without identifiers,
file types and locations (never values). If patient data shows up (a file,
a paste, a tool output, a redaction notice from the guard): stop using that
source, do not copy or summarize it, tell the person, and log an incident
in `.brain/incidents.md` without any value. Technical layers:
`patient-data-guard` hook (Italian tax codes only), Read deny rules and the
sandbox for data file types and folders; everything else is convention
(`.brain/config.md` § Controls).

**Expected inputs.** `.brain/intake-plan.md` lists the materials the
people will give and when: the brain asks for the next one when its
conditions are met (at journal opening and after the step that unlocks
it), never the other way round. Report PDFs are handled by local scripts
the brain writes and tests on synthetic or masked layouts; the brain needs
a report's layout, never its values. Pseudonym keys never enter.

**Not a clinical authority.** The brain and the product under construction
never produce an interpretation for a real patient in this repository. What
the product may claim is recorded in `.brain/claims-registry.md` with its
evidence; the regulatory qualification of the product (medical device or
not) belongs to a qualified specialist, not to the brain
(`.brain/intended-use.md`).

**Two machines, one history.** Each person works on their own clone. The
`git-sync` hook fast-forwards the clone at session start; the journal close
commits and pushes (`brain_push.py`). Diverged histories are shown to the
person at the keyboard, never merged, rebased or forced by the model. The
journal is kept by {{OWNER}} (set at install); the other person does not
need to open or close it.

**Accounts.** Only the organization's Claude accounts, one seat per person;
never a consumer account or a shared login for this brain. Do not use
`/feedback` (it can send the transcript), cloud sessions or connectors until
`.brain/data-classification.md` allows them.

**Product code.** Where the product lives (a separate repository or a folder
of this one) is decided at scope and recorded in `.brain/system-registry.md`;
the same data rules apply there.
