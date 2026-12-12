---
id: brain-capability-map
status: kernel
schema_version: 1
updated_at: {{DATE}}
---

# Capability map

Each capability records the execution form chosen **after** assessment, with
alternatives considered. Status values: `unassessed` · `assessed` · `designed` ·
`implemented` · `tested` · `shadow` · `enabled` · `rejected` · `retired`.
Procedure: `capability-assessment` skill. Nothing listed as `unassessed` has an
active configuration.

## Execution forms compared

main-context instructions · skill (main) · skill `context: fork` · temporary
subagent · persistent custom agent · dynamic workflow · Agent Team · classic
hook · Claude Mod (function hooks) · MCP/integration · existing deterministic
software · human or hybrid process.

Criteria: quality/verifiability, context isolation need, independence and
parallelism, stability of responsibility boundary, data/tools/permissions, side
effects and approval boundary, memory need and contamination risk, latency/cost/
tokens, observability/evals/reproducibility, failure containment/handoff/rollback,
platform compatibility, maintenance load.

## Kernel capabilities

| id | Capability | Chosen form | Alternatives rejected (why) | Action class | Data max | Status | Evals |
|---|---|---|---|---|---|---|---|
| cap-journal-state | Journal triggers and state | classic hook (`journal-trigger.py`) + script | model-only detection (non-deterministic); Mod-only (early access) | draft (today's journal) | private | tested (fixtures) | `.brain/evals/hooks`, golden triggers |
| cap-journal-content | Briefing, checkpoint, closing | skill in main context (`daily-journal`) | `context: fork` (loses conversation and payload); agent (no stable boundary yet) | draft | private | implemented | `.brain/evals/golden/daily-journal.md` (defined, not run) |
| cap-memory-context | Load curated memory at start | classic hook (`memory-context.py`) | auto memory only (non-canonical) | read | private | tested | `.brain/evals/hooks` |
| cap-memory-curation | Capture/review/promote/supersede/expire | skill main (`brain-memory`) + `memory_lint.py` | agent with memory (contamination, invisible canon) | draft; promote gated | private | implemented | golden (defined, not run) |
| cap-write-guard | Governed-write and secret guard | classic hook (`memory-write-guard.py`) | prompt rules only (not enforceable) | n/a | n/a | tested (fixtures) | `.brain/evals/hooks` |
| cap-audit | Minimized audit | classic hook (`action-audit.py`) | none | n/a | internal | tested | `.brain/evals/hooks` |
| cap-wiki | Ingest/query/lint | skill main (`llm-wiki`) + `wiki_lint.py` | batch workflow (premature; Gist prefers supervised ingest) | draft; promote gated | per source | implemented | golden (defined, not run) |
| cap-capability-assessment | Choose execution forms | skill main | agent (decision needs {{OWNER}}) | read/draft | internal | implemented | golden (defined, not run) |
| cap-onboarding | Audit existing systems | skill `onboard-existing-system`; inventory phase may use `context: fork` + Explore (read-only) | executing the system (forbidden before approval) | read/draft | as declared | implemented | golden (defined, not run) |
| cap-scope | Scope interview | skill main (`define-scope`), `disable-model-invocation: true` | automatic invocation (scope is {{OWNER}}'s decision) | draft | as declared | implemented (inactive until invoked) | — |
| cap-brain-lint | Structural/brain lint | skill + `brain_lint.py` | — | read | internal | tested (script) | self-run |
| cap-upkeep-skills | Periodic upkeep shipped with the kernel: `brain-prune` (what may no longer be true) and `source-watch` (changes in followed sources) | skills in main context with read-only scan scripts | automatic deletion (principle 10) | draft | internal | implemented | fixture tests per skill |
| cap-drift-lint | Drift checks: duplicate lines, oversized markdown, unregistered skills/agents/scripts, rule check dates past 90 days (migration 0062) | `drift_lint.py` inside `brain_lint` (warnings); due check dates re-verified by `instruction-prune` § Check dates | a separate skill (same run as brain-lint, no own procedure); errors (would block pushes on age alone) | read | internal | tested 2026-11-09 | `test_drift_mutate.py` |
| cap-mutation-check | Do a change's tests notice a planted bug? Mutants on the changed lines of a temp copy, written by an independent test writer (migration 0062) | persistent agent `mutation-tester` (Sonnet, guarded: writes only in temp) + stdlib `brain-lint/scripts/mutate.py` | the author adds more tests (mirrors: the same session copies current behaviour); mutmut (needs a package and pytest layout; kernel scripts stay stdlib-only for Pangea and company-brain); coverage gate (says lines ran, not that results are checked) | read; temp writes | internal | shadow 2026-11-09 ({{OWNER}}: "serve quindi un agente separato") | `test_drift_mutate.py`; golden `agents.md#mutation-tester` |
| cap-independent-tests | Acceptance tests and a grading rubric written from the requirement before the code, by an agent blind to uncommitted code; locked so the change cannot edit its own checks; code-reviewer grades the rubric (rb-203, rb-062, migration 0075) | persistent agent `test-author` (Sonnet, guarded: no Bash, reads hide uncommitted code, writes only in temp) + stdlib `brain-lint/scripts/acceptance_lock.py` (lock/verify, in `brain_lint`) + `code-reviewer` rubric grading | extend mutation-tester (it must see the code); a second reviewer agent (Claude Code team: tuning the primary beats stacking one); a test-first rule in the instructions alone (unenforced); property-test libraries (kernel stays stdlib) | read; temp writes; lock files in `.brain/evals/acceptance/` | internal | lock, guard and rubric grading in use 2026-12-03; agent `designed`: trial P3 failed (7 real survivors > 3, all on spec gaps), second trial on the next change ({{OWNER}}: tests "tend to always pass") | `test_acceptance_lock.py`, `test_test_author_guard.py`; golden `agents.md#test-author`; study `projects/studies/rb/rb-203-062-independent-tests-2026-12-03.md` |
| cap-blind-grading | Grade golden runs blind and independently: three fresh runs per condition (pass^3) copied under opaque names, graded per criterion by an agent that cannot tell the runs apart; Codex re-grades only disagreements; a monthly owner anchor measures grader agreement (evals-observability P3-P5, 2026-12-09) | persistent agent `golden-grader` (Opus, guarded: Read only, inside the blinded temp copy, writes nothing) + stdlib `brain-lint/scripts/golden_results.py` (blind, record, reveal, anchor, anchor-due) | the lead grades its own runs (self-preference and position bias, study); a hosted eval platform (data leaves the Mac, not stdlib); two runs per condition (too few for pass^k) | read in temp; results in `.brain/evals/results/golden.jsonl`, key in the runtime folder | internal | shadow 2026-12-09 ({{OWNER}} asked for all six proposals); loads after a session restart | `test_golden_results.py`; study `projects/brain-system/evals-observability/study-2026-12-09.md` |
| cap-lesson | Structured lesson with graded questions | skill main (`lesson`) | agent (needs the conversation) | draft | internal | implemented | golden (defined, not run) |
| cap-voice | Learn how the owner writes, one rule file per channel (`memory/voice/`); offered once, a no kept in `voice.offer` (Pangea item 29 G12, from a public repo) | skill main (`voice`) + `personal_data.py`, `linkedin_posts.py` | agent (needs the session's mail tool and the owner's corrections); hook (no trigger worth a hook) | read (mail, read-only) / draft (memory) | private | implemented; scripts tested | `.brain/evals/hooks/test_voice.py`; golden (G9, to define) |
| cap-git-work | Git recovery: rejected push, rebase conflict, lost work, bad commit, parallel sessions | skill main (`git-work`) | agent (needs the session's repository state) | read; local git | internal | implemented (rb-037, kernel 0.3.48) | — |
| cap-decision-panel | Hard-to-undo design decisions attacked before they are taken: brief, two independent opponents, lead's conclusion, journal keeps both attacks | skill main (`decision-panel`): temporary read-only `Plan` subagent (fresh, brief only) + Codex via `code-reviewer` and `codex_box.py attack --brief` (brief alone in the box; master only) or a second `Plan` subagent with a pre-mortem frame (kit, company) | persistent agent (rare, a few times a month: no recurrence yet; the fresh opponent must not carry memory); Agent Team (two attacks need no coordination); hook (judgment, not a rule) | read; one Codex call (OpenAI) on a brief with no private data, guard- and script-checked | internal | implemented 2026-11-26 (Pangea plan item 39); box and guard tested; semantic behavior not yet evaluated | a standing agent only if the same kind of decision recurs |
| cap-challenge | Opinions, methods and choices answered in four steps (context, options, attack with steelman, pre-mortem and a wait for the owner, verification); skipped steps flagged in one line and filled; the schema explained on request (Giornale rb-188..190, 192; methods of the-fool and premortem, MIT, adapted) | skill main (`challenge`) + one-line trigger in `AGENTS.md` § 12; hands hard-to-undo brain decisions to `decision-panel` | decision-panel extension (rare, file brief, fresh agents blind to the conversation vs frequent, conversational, waits for the owner); forked skill or agent (no conversation); hook (judgment, regex false positives) | read / draft | internal | implemented 2026-12-03, tested on synthetic cases (golden-runner 6/6 twice) (Pangea plan item 49; spec `projects/brain-system/init-prompt-v0/proposals/item-49-challenge-spec.md`) | `.brain/evals/golden/challenge.md` (golden-runner, two runs) |
| cap-orchestrate | One session orchestrates 2-3 parallel worker sessions on one repository: briefs by SendMessage, one shared full-suite slot, freeze while a suite runs, shared-file owners, gate-tightening changes last, keepalive inside the 60-minute cache, plain relay to the owner, stop at a safe point with handoffs ({{OWNER}}, 2026-12-04, from session fe2ad604) | skill main (`orchestrate`): needs ListAgents, SendMessage, CronCreate and the conversation | agent ({{OWNER}} asked for a skill; a subagent cannot message the owner's live sessions nor take their go); Workflow (scripted fan-out, explicit opt-in only, workers are not visible sessions) | read / draft; workers commit own paths | internal | implemented 2026-12-04, designed, not yet evaluated; not yet in the kernel export (release pass, item 17; migration 0080) | first real use is the trial: the journal records what the skill missed; 2026-12-07 Giornale manager lesson imported (0084), agent option re-assessed and declined for the same reasons (`references/manager-lesson.md`) |
| cap-session-handoff | Cold-start handoff + paste-prompt for a fresh session | global skill `handoff` (`~/.claude/skills/handoff/`, source `projects/brain-system/brain-corrections/global-skills/handoff/`, shipped by the kernel export as a project skill) + bundled `scripts/handoff.py` (timestamp, exclusive write, secret refusal, open/consumed lifecycle) in `<root>/.handoffs.nosync/` (self-ignoring), names `YYYYMMDD-HHMM-<slug>.md`; brain journal sync when `.brain/` exists | per-brain `session-handoff` skills (retired 2026-10-14: {{OWNER}} wants one skill and one storage for all brains); `journal/handoffs/` (would enter Git); subagent (a handoff reports verified facts) | draft (local runtime) | internal | implemented 2026-10-14; script smoke-tested 9/9; derived from this brain's `session-handoff` (itself from the personal-brain and coach-brain skills) plus {{OWNER}}'s template (what worked, what didn't) | semantic behavior not yet evaluated |
| cap-agents | Persistent custom agents for recurring delegations, each with its own guarded agent memory of lessons (migration 0041; golden-runner off by design) (`researcher`, `source-verifier`, `golden-runner`, `mutation-tester` shadow 2026-11-09 (0062); `test-author` designed 2026-12-03 (0075, trial pending); `code-reviewer` shadow 2026-10-18, the only path to Codex, migration 0033; new ones proposed by `capability-assessment` step 5) | `.claude/agents/<name>.md` + card `.brain/agents/<name>.md` + `brain_lint` agent checks (explicit tools/model, card, memory declared) | temporary `Explore` every time (rules re-sent in each prompt, no fixed tool list, nothing to evaluate); plugin agents (ignore hooks/permissionMode) | read (research APIs through `research_fetch.py`) | internal | active 2026-09-29 ({{OWNER}}; kernel 0.3.5); loads after a session restart | lint tests (`test_lints.py`); golden `agents.md` pass^2 for all six cases, source-verifier 0.1.1 included (migration 0013 § Golden runs) |

## Recommendation examples (for the capability-assessment eval)

- *Recommend a subagent*: a read-only inventory of a large external repository
  whose output is a bounded card — isolation reduces context pollution; no side
  effects; output verified by the lead.
- *Advise against an agent*: the daily journal closing — it needs the live
  conversation, {{OWNER}}'s payload and confirmation; a forked context loses both.
- *Recommend a persistent agent*: the research streams of `deep-study` — the
  same delegation recurs in every study, output is verbose side work, tools
  are a strict read-only subset, Sonnet suffices; the agent fixes the rules
  and tool list once and can be evaluated (`researcher`, cap-agents).
