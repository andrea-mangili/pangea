# Relevance criteria (source-watch)

Relevance is judged against what **this brain** actually uses: its skills,
hooks, settings and permissions (`.brain/config.md`, `.claude/`), the
products and plans in `.brain/scope.md`, the systems in
`.brain/system-registry.md`, and the work in `.brain/work-register.md` when
it exists (for example the website: Claude Design, Claude Code frontend
work, hosting). Tuned from {{OWNER}}'s per-item judgements; changes to this
file are logged in `.brain/learning.md`.

## relevant

A change that can alter how this brain behaves, is protected, or should be
designed:

- hooks (events, input/output schema, decisions, `ask`/`deny` semantics),
  settings keys and precedence, permissions, permission modes, the Bash
  sandbox;
- skills, subagents, plugins, output styles, `CLAUDE.md`/rules/auto memory
  loading, context window and compaction behavior;
- a product or feature named in the scope or the work register (e.g. Claude
  Design, artifacts, Claude in Chrome for the website work);
- data handling, retention, training settings and terms for the plans in
  use;
- models in use (`.brain/system-registry.md` § Models in use, when the
  section exists; otherwise the models named in the scope and the agents'
  `model:` fields): a new model in a family in use (an alias such as
  `sonnet` now follows it), a deprecation or retirement date, a change of
  default model, price or limits for the plans in use;
- a fix for a bug the brain worked around (an entry in `.brain/learning.md`
  or a migration note).

## maybe

- features in adjacent surfaces not yet used that the brain could adopt
  (a candidate for `capability-assessment`);
- a new model in a family not in use, when the scope or the work register
  plans a use it could serve (e.g. the product pipeline);
- changes whose effect on the brain needs a test to know;
- anything where the source text is ambiguous.

## irrelevant

- enterprise-only gateway, provider or telemetry plumbing with no effect on
  the plans in use;
- cosmetic UI fixes, terminal rendering, fixes for platforms nobody here
  uses;
- page reformatting with no change of content.

## Rules

- Classify from the source text, not from model memory (L0 cannot make an
  item relevant or irrelevant by itself).
- One item per changelog bullet group that belongs together; do not merge
  unrelated bullets to save space. Pointer pages: one item per source,
  naming each distinct change, split only when the changes point to
  different targets.
- A security-relevant fix is at least `maybe`; `relevant` when this brain's
  configuration is affected, `maybe` (with the reason) when it is not.
- An optional new feature of a setting in use (e.g. a wider allowlist
  syntax) is `maybe`; adopting it follows least privilege.
- A change inside a product named in the work register that does not alter
  the brain's procedure (e.g. one more export format) is `maybe`; one that
  adds a prerequisite or changes a step is `relevant`.
- The people's platforms are those in `.brain/roles.md`; when not stated,
  a platform-only fix is `irrelevant` as a marked inference.
