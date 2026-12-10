---
name: brain-lint
description: Run the brain's deterministic structural lint (kernel files, config, settings and hook registration, skills, journal, secrets, layer separation) plus the wiki and memory lints, and explain the findings. Use when {{OWNER}} asks to check the brain's health, after structural changes, and before reporting a change as verified.
when_to_use: {{OWNER}} says things like "controlla il brain", "brain lint", after editing settings/skills/hooks/policies, before a compatibility record.
compatibility: "Claude Code 2.1.281+; bundled scripts need Python 3 (stdlib only)"
metadata:
  version: 0.2.1
  status: "claude-code 2.1.283: implemented; script tested on the kernel"
---

# brain-lint

## Contract

- **Non-goals:** fixing governance files automatically; promoting or deleting
  content; reading secret values (the scan reports pattern names only).
- **Mode:** main context (short) — the work is done by deterministic scripts.
- **Inputs:** the repository. **Outputs:** findings report in Italian.
- **Tools:** Bash for the scripts below; Read to inspect findings.
- **Side effects:** none (read-only scripts), except `brain_move.py`, which
  moves what it is told to and rewrites references (step 4), and
  `reorganise.py apply`, which runs a layout plan through it.
- **Approval gates:** none, settings and hooks included (`AGENTS.md` § 8, migration 0040).
- **Evals:** the scripts are covered by `.brain/evals/hooks/test_lints.py`.

## Procedure

```bash
python3 .claude/skills/brain-lint/scripts/brain_lint.py            # full kernel lint
python3 .claude/skills/brain-lint/scripts/brain_lint.py --bootstrap # + empty-kernel checks
python3 .claude/skills/brain-lint/scripts/brain_lint.py --pre-push  # + git fsck (before every push)
python3 -m unittest discover -s .brain/evals/hooks                  # hook/lint test suite
python3 .claude/skills/brain-lint/scripts/test_run.py               # same suite, real result in the ledger
python3 .claude/skills/brain-lint/scripts/test_run.py --estimate    # duration to quote before a full run
python3 .claude/skills/brain-lint/scripts/drift_lint.py             # drift checks alone (also inside brain_lint)
```

`drift:` warnings (migration 0062): a repeated line, keep one copy (or a
pointer); an oversized file, split it or move detail to `references/`; an
unregistered skill or agent, add its row to `.brain/capability-map.md`; a
missing script, fix the reference; a due check date, `instruction-prune`
§ Check dates.

Context-budget errors (hard caps, {{OWNER}} 2026-12-06): an always-loaded
file over 200 lines, or all of them over 25,000 bytes, or a
`context_budget` key that loosens either cap, is an error that blocks
`brain_push`; fix it at once with `instruction-prune` (move text out).

`mutate.py` (same folder) is the mutation-tester agent's tool, not a lint:
it plants bugs in the changed lines of a temp copy and lists the ones the
tests miss. Delegate to `mutation-tester` after a code change that ships
in the kernel export, or whose tests the same session wrote (no
`test-author` run): there it catches gaps the review misses. On other
changes the blind tests and the review already cover it (measured
2026-12-09: 0 catches in about 10 runs after test-author; re-check after
10 more, `projects/brain-system/prompt-audit-2026-12-09/mutation-tester-measure.md`).

**Independent tests** (rb-203, rb-062, migration 0075). The session that
writes code does not write the checks that judge it. For a code change in
hooks, scripts or the kit with more than a few lines of logic:
1. Write the requirement down (plan item, migration or a spec file), with
   its error cases: missing or invalid arguments, malformed input, exact
   boundaries. Blind tests cover only what is written (trial 2026-12-03:
   every surviving mutant sat on a spec gap). Answer its open questions in
   the spec and run it again before locking.
2. Delegate to `test-author` before writing the code: requirement, task id,
   target test file. It cannot see uncommitted code.
3. Copy its test classes and `rubric.md` (to `.brain/evals/acceptance/<task>.md`)
   into the repository; run them: each must fail now, unless its rubric row
   says `existing`. A test that passes on the old code goes back to it.
4. `acceptance_lock.py lock --task <id> --rubric <rubric> --test <file>::<Class> ...`.
5. Write the code and any further tests in other classes. A locked test
   that seems wrong goes back to a new `test-author` run, then
   `lock --relock --reason "<why>"`; never edit it by hand.
6. `code_size_log.py report` (its JSON goes in the review prompt), then
   `code-reviewer` with the task id and the round number (it runs `verify`
   and grades the rubric; round 3 is the cap), then `mutation-tester` when
   the change ships in the kernel export.
   Before the commit, `code_size_log.py add` with the reviewer's `size:`
   line (migration 0079). `brain_lint` errors on any broken lock;
   `brain_push.py` refuses a code commit without a new size-log row.

1. Run the lint; exit code 1 means errors.
2. Group findings: structure/config, settings/hooks, skills, journal, wiki,
   memory, secrets/data plane.
3. For each error apply the minimal fix, settings and hooks included, and
   report it (`AGENTS.md` § 8, migration 0040).
4. Warnings (stale pages/memories, orphans, open past days, context budget):
   run the owning skill (`brain-prune`, `instruction-prune`) or apply the fix,
   then report it; never silently.
   `folders:` warnings (schema § Folder hierarchy, mandatory): plan the
   category subfolders, run `brain_move.py SRC DST --dry-run`, then without
   `--dry-run`, one move at a time; check by hand the references outside
   the brain it lists as not checked and the scripts it lists under
   "check by hand" (paths built by join or from their own location); rerun
   the lint. `--check` also counts gitignored folders (migration 0046). When none is left,
   set `"folder_hierarchy": "error"` in `.brain/config.md`.
   Many moves at once: `brain_move.py --plan FILE` (`{"moves": [[src, dst], ...]}`,
   in order, all checked before the first). A brain merged from several brains:
   `reorganise.py propose --origin ORIGIN.json` writes the LLM Wiki layout plan
   (`wiki/<project>/`, `wiki/shared/`, work folders under `projects/<project>/`;
   what it cannot place is under `review`); read it, edit it if needed, then
   `reorganise.py apply PLAN.json` moves, makes one `wiki/index.md` and one
   `wiki/log.md`. It never commits: lint, own tests, then commit.
5. Report "verified" only with the lint output as evidence.
