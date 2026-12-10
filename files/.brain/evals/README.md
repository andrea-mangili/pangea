# Evals

| Suite | Kind | How to run | Status (2026-09-26) |
|---|---|---|---|
| `hooks/test_hooks.py` | deterministic: classic hooks, journal_state, golden triggers | `python3 -m unittest discover -s .brain/evals/hooks -v` | executed |
| `hooks/test_lints.py` | deterministic: wiki/memory/brain lint incl. adversarial cases | same command | executed |
| `hooks/test_agent_guard.py` | deterministic: agent frontmatter guard policies (golden-runner blindness, research Bash allow-list, fail-closed) | same command | executed 2026-09-29 (8/8; kernel installs 168 and 185 OK) |
| `hooks/test_watch_check.py` | deterministic: source-watch change check (fingerprints, retry, budget, run record) against a local server | same command | executed 2026-09-28 (8/8) |
| `fixtures/journal-triggers.json` | golden trigger cases shared by Python and the Mod | both suites + `claude plugin test` | executed |
| Mod tests (`.brain/mods/brain-memory/tests`) | typed unit/integration with synthetic events | `CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1 claude plugin test .brain/mods/brain-memory` | executed |
| `golden/*.md` | semantic golden tasks for skills (model behavior) | blind read-only subagent per skill (plan-level dry run) or `claude -p` in a fixture copy, graded by rubric; costs model credits, run only with {{OWNER}}'s approval | **baseline 2026-09-27** (plan-level: 30 pass, 1 inconclusive, 0 fail; the origin brain's records); end-to-end not run |

Rules: synthetic data only; record every run (including failures) in the
compatibility record under `.brain/migrations/`; shadow mode compares, never
acts. Cross-model regression = rerun identical fixtures before changing prompts
or policies.

## Forward only (gbrain study D3, 2026-10-18)

A change to a skill (its `SKILL.md`, references or scripts) is kept only if
it does at least as well as before on that skill's evals:

- deterministic tests touched by the change: all pass before the commit;
- golden cases: the cases the change touches are run before and after
  (plan-level, `golden-runner`, blind) and the after-run passes at least
  every case the before-run passed; a case that turns from pass to fail
  blocks the change or is reported to {{OWNER}} with the reason;
- a new behavior gets its golden case in the same change.

The migration record lists the cases run and both results. Golden runs cost
model credits: run only the touched cases, and say when a change has none.

## Routing cases (gbrain study D4, trial 2026-10-18)

A golden file may have a `## routing` section: `- trigger: "phrase"` lines
(phrases that must select this skill; aim for 5) and `- not: "phrase"`
lines (phrases that belong to another skill). `brain_lint` warns when the
same trigger phrase is claimed by two skills, or a `not:` phrase is a
trigger of the same skill. Claude Code routes by meaning, not by string,
so the lint catches only duplicates; whether the right skill fires is a
`golden-runner` case. Trial on the skills most at risk of overlap
(`deep-study`, `llm-wiki`, `brain-memory`, `brain-prune`); extend only if it
catches real overlaps.

## Model moves (Pangea item 43, minimal part; rule written 2026-11-27 before any run)

Agents and the night job name models by alias, so a new version in a family
arrives silently. `.claude/skills/daily-journal/scripts/model_watch.py`
records the exact ids seen (session model at SessionStart, the night
probe's `modelUsage`) and keeps one trusted id per family; the opening's
upkeep scan lists a newer id in a family in use as `model-move`.

On a move:

1. Run every plan-level golden case with `golden-runner`, blind, with the
   Agent model override set to the moved family's alias (it now resolves to
   the new id), in three fresh runs (pass^3), graded blind as in
   "Blind grading" below.
2. **Pass rule:** every case that passed in its newest recorded run (the
   baseline in the origin brain's records or a later record)
   passes in all three runs. Cases already failing or inconclusive there do not
   count either way. Deterministic suites are not part of the rule.
3. Pass: `model_watch.py stage <family> <id> shadow --how "<cases, three
   runs, date>"`. Fail: `stage <family> <id> held --how "<failing cases>"`;
   the briefing names the family, both ids and the failing cases to the
   owner.
4. Record the runs (cases, the three results, ids) as one block in today's
   journal Log.

### Shadow, canary, rollback (plan item 43 additions, migration 0076; rules written 2026-12-03 before any run)

A move goes **gate** (the golden runs above) → **shadow** → **canary** →
`trust`; **held**, from any stage, is the rollback. While a family is at
gate, shadow or held, the night worker (the one component the brain
launches with an explicit model) runs on the trusted exact id, not on the
moved alias.

- **Shadow:** on each night run while the night family is at shadow, the
  worker runs a second time on the new id with the same prompt; its
  operations are validated and counted, never applied; one record per date
  (a failing one is never replaced or trimmed). **Pass rule:** three
  records, each with a shadow call that returned valid operations and
  rejected at most one more operation than the trusted run. Any other
  record: `fail` → `stage … held`, tell the owner. Fewer than three
  records 14 days after the stage began: `stalled`; a family the night job
  does not run: `no-site`. Pass, stalled and no-site go on to `stage …
  canary`, naming the verdict in `--how`.
- **Canary** (one owner, no traffic to split): the alias is released for
  7 days of real, used work on the new id. **Pass rule:** due once 7 days
  have passed and the new id was seen in the window; trust only if no
  night run failed in the window (night state `failures` 0, no
  `last_error`) and no journal Log line of the window records a
  correction the owner attributed to the model's work. Otherwise
  `stage … held`.
- **Held:** the night worker stays pinned. Agents (the Agent tool takes
  aliases only) and the owner's session model are not pinned by the brain:
  the briefing names them; a change to the session's model settings is
  proposed to the owner, never applied. `stage … shadow` restarts from held.

Limits: trust lives in the runtime folder (per machine); if it is lost, the
newest id is baselined without a check. Agents' exact ids are not visible
to hooks: Sonnet is seen through the night probe, Opus through the session.
A trusted id that Anthropic retires makes pinned night runs fail, loudly.
Shadow nights cost two worker calls, each within `max_budget_usd`.

## Blind grading (evals-observability P3/P4, rule written 2026-12-09 before any run)

Model moves and rule ablations (`instruction-prune` step 4) use **three
fresh runs per condition** and count a case only when all three pass
(pass^3). The pass rule is written before the runs (AGENTS.md § 12).

1. Put each run's output in its own folder, then blind them:
   `golden_results.py blind --run before=DIR --run after=DIR ... --out
   $TMPDIR/<name>` (a label may repeat, one per run). The run folders are
   copied under opaque names; the key stays in the runtime folder, outside
   the copy.
2. The `golden-grader` agent (Opus, reads only the blinded copy in a temp
   folder) grades each criterion `pass`/`fail`/`unknown` with a quoted
   evidence line and returns `golden_results.py record` commands; the lead
   runs them. The lead never grades a run it can identify.
3. When two Claude grades of one criterion disagree, the `code-reviewer`
   agent's Codex path re-grades that criterion only.
4. `golden_results.py reveal --out $TMPDIR/<name>` joins grades and key,
   appends one line per case and label to `.brain/evals/results/golden.jsonl`
   and prints `forward_only` (after against before).

**Human anchor (monthly):** the journal opening runs `golden_results.py
anchor-due`; when due, `golden_results.py anchor` shows 5 graded results
without their verdicts, the owner grades them, and `anchor --score FILE`
records how often the owner and the grader agree.
