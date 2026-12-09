
## Models in use

Models are execution components (`AGENTS.md` § 1): a new model is evaluated
before it is trusted, and a retirement date is a deadline. One row per use.
`source-watch` judges model news (sources `src-models-overview`,
`src-model-deprecations`, `src-cc-model-config`) against this table. An
alias such as `sonnet` follows the latest model by itself; a full model ID
(for example `claude-sonnet-5-5`) stays fixed until someone changes it.

| Use | Model (alias or ID) | Set in | Follows new models by itself? | Check before trusting a change | Retirement date | Status |
|---|---|---|---|---|---|---|
| Claude Code sessions of the people | account default (`/status`, `/model`) | account, `/model` | yes | none: the people notice and say | — | active |
| Agents `researcher`, `source-verifier`, `golden-runner` | `sonnet` | `.claude/agents/*.md` `model:` | yes | agents' golden runs, twice in a row (`.brain/evals/golden/agents.md`) | — | active |
| Product pipeline (the SaaS), when it calls a model | not defined | — | must not: a full model ID, never an alias | the product's evals on synthetic fixtures, the claims in `.brain/claims-registry.md`, the reviewer named in `.brain/roles.md` | from `src-model-deprecations` | not defined |
