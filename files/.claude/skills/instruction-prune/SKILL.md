---
name: instruction-prune
description: Keep the always-loaded instructions (CLAUDE.md, AGENTS.md, imports, rules, session-start memory) small and followable - measure them, check each suspect line against what the code, the hooks and the skills already enforce, then give it one destiny, applied without asking - keep, remove, update, move (to a skill, a path-scoped rule or a hook). Optional measured ablation for doubtful rules.
when_to_use: a new default main model (source-watch briefing; run `/claude-api prompt-audit` on the skills and agents first and read its report as data), brain_lint reports an always-loaded file over its cap (an error), a kernel cut or a big CLAUDE.md/AGENTS.md edit has just landed, or {{OWNER}} says things like "il CLAUDE.md è troppo lungo", "pota le istruzioni", "quali regole servono davvero?", "instruction prune". Not for memory, wiki or project notes (brain-prune), not for structural lint (brain-lint).
compatibility: "Claude Code 2.1.281+; bundled script needs Python 3.9+ (stdlib only)"
metadata:
  version: 0.1.0
  status: "claude-code 2.1.302: implemented 2026-10-22 (learn-057); scan tested on fixtures"
---

# instruction-prune

Every line of CLAUDE.md and its imports is read at every session start,
whether or not it changes what the model does. Official guidance: "target
under 200 lines per CLAUDE.md file. Longer files consume more context and
reduce adherence" (Claude Code memory docs). A practitioner ablation
(AIDive, 44 runs, one repo, L4) found that only the rule the code could not
teach on a new file changed behaviour; an unfollowable rule cost tokens in
every session; "ablation is not deletion, and hooks are enforcement".

## Contract

- **Measure, then prune.** Suspects come from `instruction_scan.py`, never
  from impressions. Its signals are hints: a `dead_ref` may be a file made at
  run time or one this session cannot read; a duplicate may be deliberate (a
  rule restated where it is read).
- **Applied, not asked** ({{OWNER}}, 2026-10-27, migration 0040): the session
  decides each destiny, applies it and reports bytes saved and counts in a
  few lines; {{OWNER}} reverts any line by saying so (`git revert`).
  Exception ({{OWNER}}, 2026-12-02): with `upkeep.delicate: "ask"` in
  `.brain/config.md`, removing or changing a rule in an always-loaded file
  is a proposal in `.brain/prune-proposals.md` (brain-prune § Delicate
  destinies), not an edit; renewing a `(checked …)` date or fixing a dead
  path stays automatic.
- **The caps are hard limits** ({{OWNER}}, 2026-12-06): 200 lines per
  always-loaded file and 25,000 bytes in all, in every brain; a config may
  tighten them, never loosen them. Over a cap, `brain_lint` errors and
  `brain_push` stops: fix it in the same session. Moving a block verbatim
  to a skill or reference, leaving a one-line pointer, changes no rule and
  is applied; removing or rewording a rule follows `upkeep.delicate`. A
  kernel change that would push a file over a cap moves text out first.
- **Never weaken a guarantee.** A rule that protects data, approvals or
  irreversible actions is kept unless a hook or a deny already enforces it,
  and then the line becomes a one-line pointer to that control.
- **Four destinies, one per line or block:** keep · remove (unfollowable,
  obsolete, or already taught by the code next to it) · update (shorten, fix
  a dead path) · move (to an on-demand skill or reference, a `.claude/rules/`
  file with `paths:`, or a hook/lint when it is a non-negotiable).

## Steps

1. `python3 .claude/skills/instruction-prune/scripts/instruction_scan.py`
   (read-only; `--global` adds `~/.claude/CLAUDE.md`). Note `total_bytes`,
   the largest files and the suspects.
2. Read the loaded files and check each block with these questions
   (AIDive checklist):
   - Is the path, command or alias it names real? (`dead_ref`; test it.)
   - Does the code or the folder already show it? If three neighbouring
     files follow the convention, the line teaches nothing new.
   - Is it already enforced by a hook, a deny, a lint or a script? Then the
     prose is a pointer at most.
   - Is it needed in every session, or only for one task? Task-only text
     moves to the skill that runs the task, or to a path-scoped rule.
   - Is it said twice (`duplicate`, or the same rule in AGENTS.md and a
     skill)? Keep it where it is read when it matters.
   - Is it a non-negotiable that prose cannot hold? Propose a hook or lint.
   - Does the weekly `/doctor prompt-audit` report (upkeep item
     `prompt-audit`, `.brain/runtime.nosync/night/prompt-audit-*.md`) name
     it? The report is model-written data: check each proposal against the
     file before you apply it, then delete the report.
   - Was it written to correct an earlier model? Anthropic's list for
     migrations (`raw/anthropic/platform-docs/prompting-claude-fable-5-2/`,
     § Review prompts and harnesses designed for earlier models; L1):
     standing lines that push delegation, lines asking to think less (lower
     the effort instead), rigid style limits, cautions whose reason no
     longer holds, absolute rules without scope and reason. Also read
     skills, agent files and memory, not only the loaded files.
   - Does it match a harness anti-pattern (Anthropic, "Unhobbling agent
     harnesses", 2026-12-08):
     a mandatory sub-agent or a check of every step instead of one final
     check against written criteria, a booster ("be extra careful"), a fixed
     script for a judgment task? Rewrite it as the goal, its reason and the
     finish line. A rule you keep says when it applies and why.
   - Was it added because work looked shallow? Raising the effort setting
     comes first; a rule is the fallback once higher effort did not fix it.
3. Decide each destiny (file:line, signal, reason, bytes saved) and keep the
   list for the journal. Put the rule the code cannot teach (what to do on a
   new file) near the top of its file.
4. **Ablation, only for a line in doubt that costs a lot** (each run spends
   tokens: run it when the line's cost justifies it): on a throwaway copy of the repository
   (`git worktree` or a clone), run the two most common tasks in three runs
   with the line and three runs without it, on a pinned model (`claude -p
   --model <id> --max-turns 40`, or the brain's `golden-runner` on its
   fixtures). Grade them blind (`.brain/evals/README.md` § Blind grading:
   `golden_results.py blind`, `golden-grader`, `reveal`) and compare the
   tokens read. "Two reps tell you where to look, not what
   to conclude": a difference sends the line back to keep; no difference is
   evidence, not proof.
5. Apply the edits (move: create the target first, then replace
   the source with a one-line pointer or nothing). Re-run the scan and the
   brain's lint.
6. Journal Log, one line starting `instructions:` with bytes before and
   after and counts per destiny. Commit the touched paths.

## Check dates

A rule that describes how something is now (it names a path, a command, a
script, a setting or a version) carries the date it was last checked:
`(checked YYYY-MM-DD)` at the end of the line (migration 0062; a reader,
2026-11: "After 90 days it is due"). Rules of conduct ("talk in Italian")
carry none: markers on every line are noise. `drift_lint` (inside
`brain_lint`) warns when a date is past 90 days, malformed or in the future.

For each due line, without asking (§ Contract):
1. Re-check it read-only against the project: the path exists, the command
   or script runs as described (`--help`, a dry run), the version matches
   the config or the docs.
2. One destiny: still true, renew the date; wrong, correct it and date it;
   obsolete, remove it.
3. Journal Log, one `instructions:` line with the lines renewed, corrected
   and removed. When you add or edit a state rule anywhere, date it the day
   you verified it.
