# Stability: which kernel this brain runs, and how to hold or undo an update

This brain's kernel (rules, skills, hooks, scripts) comes from Pangea releases. Your own
content (`journal/`, `memory/`, `wiki/`, `raw/`, scope) is never touched by an update.

## What auto-update follows

- Once a day, at the journal opening, `pangea_update.py` looks at the Pangea repository's
  release tags. Only plain `vX.Y.Z` tags are releases.
- It takes the newest release above the one recorded in `.brain/kernel-lock.json` that is at
  least `pangea.delay_hours` old (default 48 hours), so a bad release can be pulled before it
  reaches you.
- A release runs only when its tag is signed by a key listed in
  `.claude/skills/daily-journal/pangea-signers`; an unsigned newer tag is skipped and named.
- An urgent release (its signed tag says `Urgent: <why>`) is taken at once, for serious bugs.
- Before applying, the update checks the release's manifest and runs the brain's tests in a
  temporary copy: if any test fails that did not fail before, nothing is applied.
- Files you changed are merged with the new text; a conflict leaves your file as it is and
  lists it. The update makes one commit and one journal Log line; a release's upgrade steps,
  when it has any, run after it, each with its own commit and Log line.

## How to hold the current release

- Stop all updates: set `"auto_update": false` under `pangea` in `.brain/config.md`, or create
  the empty file `.brain/runtime.nosync/pangea/STOP` (local to this machine). Remove it to
  resume.
- Wait longer: raise `pangea.delay_hours`.
- There is no pin to an older release: holding keeps the release you have.
- See where you are: `python3 .claude/skills/daily-journal/scripts/pangea_update.py status`.

## How to roll back

- Each update tags the state before it: `pangea-before-v<new version>`.
- Undo it with `git revert <the update commit>` (its message starts `kernel: Pangea`). A
  reverted release is never applied again; the next release is.
- To stay on the old release after the revert, hold updates as above until a fixed release
  is out.
