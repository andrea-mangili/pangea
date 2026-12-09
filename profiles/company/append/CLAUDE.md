
## Company profile

Extra hooks (profile `company`, `AGENTS.md` § 14):

| Event | Script | Role |
|---|---|---|
| SessionStart (startup) | `git-sync.py` | fast-forward from the shared remote; ahead/diverged/offline reported |
| UserPromptSubmit, PreToolUse, PostToolUse | `patient-data-guard.py` | block prompts and tool inputs with Italian tax codes; redact them from tool output |

Extra files: `.brain/roles.md`, `.brain/intended-use.md`,
`.brain/data-classification.md`, `.brain/claims-registry.md`,
`.brain/work-register.md`. Extra skill: `website` (site work, Claude Design
guide, help from fresh official docs). The Italian
guide for people is `GUIDA.md`. A second machine joins with
`python3 .claude/skills/brain-lint/scripts/attach_machine.py` run in a terminal
(local state only), then `doctor.py` beside it.

**Patient data never enters.** No patient-level data, real or
pseudonymised, in this repository, its history, prompts, memory, logs or
tests; synthetic or aggregate data only. If some shows up: stop using that
source, do not copy or summarize it, tell the person, log an incident in
`.brain/incidents.md` without any value. The brain is not a clinical
authority: no interpretation for a real patient, ever.

- **Inputs.** Ask for the next input of `.brain/intake-plan.md` when its
  conditions are met (journal opening, after the step that unlocks it).
  Pseudonym keys never enter.
- **Accounts.** Organization accounts only, one seat per person; no
  `/feedback`, cloud sessions or connectors until
  `.brain/data-classification.md` allows them.
- **Two machines.** Diverged histories are shown to the person at the
  keyboard, never merged, rebased or forced by the model.

Full profile rules: `.brain/profile.md`.
