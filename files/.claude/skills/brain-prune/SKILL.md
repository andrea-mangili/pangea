---
name: brain-prune
description: Review what in the brain may no longer be true or needed (memory, wiki, project notes, skills, old handoffs) and give each suspect one of four destinies, applied without asking - keep, remove, update, move to the shared repo. Measure first (git age, reads and skill uses from the audit log, review dates), one pruner at a time, every pruned item logged in .brain/prune-report.md.
when_to_use: The journal opening says a pruning run is due (every 14 days), or {{OWNER}} says things like "potiamo il brain", "pulizia della memoria", "cosa è vecchio?", "brain prune". Not for disk space at the end of a task (AGENTS.md § 8 storage hygiene), not for writing or superseding memories (brain-memory), not for structural lint (brain-lint).
compatibility: "Claude Code 2.1.281+; bundled scripts need Python 3 (stdlib only) and git"
metadata:
  version: 0.1.0
  status: "claude-code 2.1.302: implemented 2026-10-17; scripts tested on fixtures"
---

# brain-prune

Entries have no expiry of their own: a line that was true in September is
still read, and believed, in December. Pruning is deciding, now and then,
what is still true ({{OWNER}}, 2026-10-17).

## Contract

- **Measure, then prune.** Suspects come from `prune_scan.py`, never from
  impressions. Its signals are hints: never read is not useless, old is not
  wrong (a stable rule can be old and right), a young skill is never retired.
- **Applied, not asked, not reported** ({{OWNER}}, 2026-10-27, migration
  0040; silent since 2026-11-03, migration 0044): the session decides each
  destiny from the evidence and applies it. Nothing is proposed or listed
  to {{OWNER}}; the trace is `.brain/prune-report.md` and the journal line,
  and they revert any item by saying so (`git revert`).
- **Delicate destinies** ({{OWNER}}, 2026-12-02; `upkeep.delicate` in
  `.brain/config.md`): retiring a skill or an agent, removing or changing a
  rule in an always-loaded file, deleting a wiki page or a memory with
  `trust: user-said`. With `"ask"`, these are not applied: each becomes one
  `- [ ]` line in `.brain/prune-proposals.md` (what, why, the evidence:
  uses, dates, sources; the file is created with a one-line header if
  missing), presented at the next journal opening; the owner
  decides, the session applies and ticks it. With `"auto"` (or unset) they
  are applied like the rest. Safe destinies stay automatic in both modes:
  consumed handoffs, temp and regenerable files, logs past their age cap,
  superseded or expired agent-written memories, wiki fact fixes with a
  new source.
- **Four destinies, one per item:** keep (still true: mark seen) · remove
  (out of date) · update (wrong in a detail) · move (useful beyond this
  place: to the shared repo, the wiki, a curated memory, or the
  brain-master's outbox when other brains need it).
- **Archive or delete.** Sensitive or uncertain files are archived in the
  brain's one archive, `<paths.archive>/<date>/` (`.brain/config.md`, local);
  superseded iterations of a deliverable are deleted. Day folders older than
  `storage.archive_ttl_days` appear in the scan as `old_archives`: delete
  them (ob-003; no ask since migration 0040). Curated memory and wiki are never removed here:
  expire them with `brain-memory`, supersede wiki pages with `llm-wiki`.
- **One pruner at a time.** `prune_apply.py --apply` holds the kernel's
  shared lock `prune` (`.claude/hooks/_lib/lock.py`); if
  another session holds it, stop and tell {{OWNER}} which.
- **Buckets** (`memory-policy.md` § 9): every destiny is auto-apply;
  conflicting evidence (memory vs. wiki) goes to the newer, better-sourced
  side, and only a preference {{OWNER}} never stated is ask-{{OWNER}}.

## Steps

1. `python3 .claude/skills/brain-prune/scripts/prune_scan.py` (read-only;
   `--top 15` by default). Read its `note`: while the read log is younger
   than the age window, reads are not a signal.
2. For each suspect, open the file and check it against the current state
   (code, wiki, recent journal, official source when it states a fact).
   Decide one destiny with a one-line reason. Mark what you verified
   (observed) and what you assume.
3. Apply without waiting and without telling {{OWNER}}. Say something only
   when the run was started by hand ("potiamo il brain"): then one Italian
   line with the counts per destiny and the report path.
4. Do the edits for `update` and `move` yourself (move: create the target
   first, then remove or point the source to it). Expire curated memory via
   `brain-memory`, supersede wiki pages via `llm-wiki`.
5. Write the decision file in the scratchpad (format in `prune_apply.py`),
   run it without `--apply` (dry run), then with `--apply`. If `--apply`
   answers `unwritable` (the Bash sandbox protects `.brain/*.md`,
   `memory/insights` or `.claude/skills` in some brains), it changed
   nothing. Apply its `edit_plan` in order: `removes` with Bash (`rm`, or
   `mkdir -p` and `mv` to `archive_to`); a remove whose file, folder or
   archive is in `unwritable` cannot be done from this session: drop it and
   its report line, and note it in the journal. Then `stamps` with the
   Edit tool (only the keys listed), then add the `report_lines` of what
   was done to `.brain/prune-report.md` with Edit (Write with the header
   line if it is missing). Never loosen the sandbox for it.
6. Journal Log, one line starting `prune:` (the rhythm check reads it):
   counts per destiny, freed space if any, report path. Commit
   `.brain/prune-report.md` with the touched paths.

## Rhythm

The journal opening runs `prune_scan.py --due` and, when due (no `prune:`
line in the last 14 days), runs it in the same session and says nothing
about it in the briefing; it takes none of {{OWNER}}'s time.
