# Installing a Pangea brain (for your agent)

Hand this file to your coding agent (Claude Code or another) and say "install
this". The agent follows the steps below; you answer its questions.

## What the installer touches

The installer writes only inside the folder you choose (`--target`). It writes
nothing outside it: not your home folder, not `~/.claude`, not your shell
profile. A test in the kit checks this on every release. If a future release
ever needs to write outside the target, it will list each file here first.

## What the one command touches

`pangea.py migrate --source <old>` turns an existing folder into a brain and puts
it in the old one's place, so it writes beside that folder. This is every path it
leaves outside the new brain, with `<parent>` the folder that holds the old one and
`<name>` the old folder's name. A test in the kit runs the command and fails on
any other path, and on any write to the home folder.

- `<parent>/<name>-pangea/`: the new brain while it is built and checked; after
  the swap it is at the old folder's path, and this name is gone.
- `<parent>/<name>-pangea.migrate-plan.json`, `<parent>/<name>-pangea.migrate-plan.prev.json`
  and `<parent>/<name>-pangea.pangea-state.json`: the plan and the progress, beside
  the brains until the swap; then the plan moves into the brain's
  `.brain/retired.nosync/`, never committed.
- `<parent>/<name>-pangea.migrate-report.json` and `<parent>/<name>-pangea.migrate-log.txt`:
  only when a check fails, for a look.
- `<parent>/retired/<name>-old/`: the old folder, moved there whole by the swap
  (a free name: `-old-2` and so on if taken).
- `<parent>/retired/<name>-pangea-failed-<time>/` (or `-stale-`): a new brain from
  an earlier run that ended without a migration (a failed check, or new commits in
  the old folder at the swap), moved there whole with its report and log. The run
  then applies again by itself. Once a later run of the same old folder ends
  migrated, Pangea deletes the moved brain and keeps the report and the log.
  A moved brain that was changed after its run ended, before or after the move,
  or whose run was killed before it ended, is kept and never deleted: it may
  hold the owner's work.
- `<parent>/<name>-pangea.pangea-jobs.json`: only between a stop and a restart
  of the launchd jobs; a run that was killed leaves it, and the next run starts
  those jobs again and removes it.
- `<parent>/.<name>-pangea.migrate.lock/`: only while a migration of that folder
  runs, so two runs never write the same new brain; a lock whose process is gone
  is taken over by the next run.
- `<parent>/.pangea-swap.lock`: only while a swap runs; a lock left by a swap that
  crashed is taken over by the next one.

Outside `<parent>`: the system temporary folder, for copies it deletes itself;
launchd, whose jobs that run from the old folder are stopped and started again
(no job file changes); and GitHub, only with `--github`. The home folder, `~/.claude`
and the shell profile are never written.

## Steps for the agent

1. Ask the owner, one question at a time:
   - their name, as the brain should address them;
   - a short name for the brain (lowercase, e.g. `research`);
   - the folder for the brain (outside iCloud Drive, Dropbox or OneDrive:
     sync tools break Git), e.g. `~/Developer/brains/research`;
   - their time zone (IANA, e.g. `Europe/Rome`);
   - the profile: `personal` (one person's life brain, with career and tasks
     skills) or `company` (a shared project brain). There is no default: ask.
     A work or research brain that fits neither installs with no profile and
     `--brain-kind personal` (one owner) or `--brain-kind shared` (a team) in
     place of `--profile`.

   Tell the owner, without asking, that the brain learns from finished
   sessions by itself (the night job), on by default: once a day, at the
   first session, it reads the day before's sessions and writes lessons into
   memory and skill `lessons.md` files, one commit each time, undone with
   `git revert`. It uses the owner's Claude login, capped at 1 USD a run
   (2 USD on the weekly run), and needs the `claude` command on the PATH.
   The first nights only write a report; after two good ones the brain
   turns the night job live by itself. Once a week a read-only
   `/doctor prompt-audit` (budget cap 1 USD) feeds the next session's
   instruction pruning. Only if the owner says no, set
   `"night": {"mode": "off"}` in the JSON block of
   `<folder>/.brain/config.md` after step 3.
2. Check the package, writing nothing:
   `python3 install.py --check`
   Stop and report if it fails: the download is incomplete or altered.
3. Install:
   `python3 install.py --target <folder> --owner "<Name>" --brain-name <name> --timezone <zone> --profile <profile>`
   It runs the brain's tests and lint at the end (a few minutes) and makes the
   brain's first Git commit (local, no remote). `"ok": true` can come with
   `release_failures`: tests the release itself fails here. Each is an open
   review item the brain's first session analyses and fixes, so tell the owner
   and go on. With `"ok": false`, apply the `fix` line if it is inside the
   folder, then run the same command again: it resumes where it stopped.
   Otherwise stop and report the output tail.

   Daily use: `good morning` or `buongiorno` opens the journal; a message
   ending in `good night` or `buonanotte` closes it. Both languages always
   work; the hooks' messages follow `conversation_language` (`en` or `it`) in
   `.brain/config.md`.
4. Check the new brain's health, read-only:
   `python3 <folder>/.claude/skills/brain-lint/scripts/doctor.py --root <folder>`
   Each WARN or FAIL comes with a `fix:` line. Apply only fixes inside the
   brain folder; give the owner the others as steps.
5. Report to the owner in their language: the folder, the doctor's summary,
   and the next step: open the folder in Claude Code and say hello; the
   brain opens its first day and asks what it is for (`define-scope`).

Wrong profile? The profile decides which files the brain gets. Change it in
place, from the brain's folder:
`python3 .claude/skills/daily-journal/scripts/pangea_update.py reprofile --profile <right one>`
(or `--no-profile`). Files only the old profile shipped go when untouched;
edited ones are kept and listed for the owner. One commit, undone with
`git revert`. The kind alone is only recorded in
`.brain/migrations/0001-kernel-install.md`.

## You already have a brain or a project folder

If the owner has a brain or a project folder, it does not restart from zero:
`migrate.py` makes a NEW brain on this kernel and brings the workspace into it.
The old folder stays exactly as it is, and its Git history stays there too. The
owner loses track of nothing. There is no way to adopt a brain in place: the
target is always a new or empty folder, never equal to, inside or around the old one.

The one command does all of it and puts the new brain in the old one's place.
Ask the owner to close every Claude Code session in the old folder, then to run in
Terminal (a sandboxed agent can neither move folders beside the brain nor talk to
launchd):
`python3 pangea.py migrate --source <old> --value OWNER="<Name>" --value OWNER_ID=<id> [--github create]`
It settles every `review` line the way that keeps the brain working as before and
lists those decisions in the note, under "Settled automatically". It prints one
JSON result; `swapped` means done. `machine.copy_by_hand` holds the one manual
step: the commands that copy the old folder's secrets (`.env`, keys), which it
never reads; the doctor reminds the owner until they are in place. Without
`--github`, `github.next` is the command that makes the brain's own private
repository. The steps below are the same work by hand, one step at a time.

1. Plan: `python3 migrate.py --source <old> --target <new> --plan --value OWNER="<Name>" --value OWNER_ID=<id>`
   This writes `<new>.migrate-plan.json` beside the new folder, one entry per
   file of the old one. Nothing else changes. A brain keeps its paths. A plain
   folder goes on the three layers: code (and the folders the code names) under
   `projects/<its name>/`, the other folders and the root files under
   `raw/<its name>/` with a record each, listed in
   `projects/<its name>/ingest-queue.md` for the brain to ingest; no wiki page is
   written. A root with code or a project file (`pyproject.toml`,
   `package.json`, ...), or a folder a scheduled job runs from, stays whole under
   `projects/<its name>/`.
   Bulky things Git already ignores (scratch, caches, model checkpoints) can stay
   behind unread: add `--exclude <glob>` to the plan, once per glob, as a path
   from the old folder's root or a bare name (`--exclude '.tmp'`). They are
   listed in the note as left behind. A glob that matches a file Git keeps is
   refused, unless the old folder has no Git.
2. Settle every `review` entry by adding fields to it (the head of `migrate.py`
   lists them). Read its `local_lines` and `used_by`. A local rule is carried
   (`decision: carry`, it goes to `.brain/local-rules.md`) or covered by a named
   kernel piece (`decision: replace`). A kernel file the brain changed can be
   kept (`decision: keep` and a reason); updates then merge into it. An own hook
   doing a kernel hook's job (`overlaps`) needs one owner. The rule: the new brain
   must work exactly as the old one did. Show the owner what is dropped.
   Decisions settled on an earlier plan come back with `--plan --decisions <file>`.
3. See it first: `python3 migrate.py --source <old> --target <new> --sample 5`
   This runs the copy and the conversion on 5 pages in a temporary folder and
   shows the diffs. Only frontmatter and known structural lines change; a page's
   body stays byte for byte. Then `--trial` applies the settled plan to a
   throwaway brain and lists every check that would fail, before the real apply;
   the whole output of what failed stays in `<new>.trial-log.txt` beside the plan.
   The old brain's own agents and skills need nothing from the owner: the plan
   gives memory agents Write and Edit, writes a card for an agent without one and
   registers own agents and skills in the capability map.
4. Apply: `python3 migrate.py --source <old> --target <new> --apply`
   It refuses while a `review` entry is open or if the old folder changed since
   the plan. The new brain's history reads by itself: `kernel`, `migrated: copied
   as they were`, `migrated: kernel files merged`, `migrated: formats converted`
   (it reverts alone), `migrated: record`.
5. Read the result. `migrated` means the kernel's tests and the doctor passed,
   kept own tests and the `--dry-run` of the old folder's launchd jobs did no
   worse than on a copy of the old folder (`same_as_before` lists what failed
   there too), every file has its destiny and the old folder did not change.
   `needs-review` means something failed: `report` names a file beside the new
   folder with every failure. The new folder stays for a look; the owner may
   delete it and start again. The old folder was never at risk.
6. Show the owner `archive/from-<old name>/NOTE.md`: what stayed behind (secrets
   by name, caches, machine state, listed by path only), what went to the
   archive, what to review. Pages without a stated sensitivity are `private` until
   the owner says otherwise. A brain's handoffs and other working state come along
   on disk and are never committed. No remote is created; that is the owner's.
   What Git ignores (data, exports, Python environments) and files over 100 MB
   come along too, hash checked and never committed: back them up as before. The
   note says how to rebuild an environment and stop and start scheduled jobs when
   the new brain takes the old one's path.

### Several folders into one brain

Repeat `--source` and name the new brain:
`python3 migrate.py --source <a> --source <b> --source <c> --target <new> --plan --value BRAIN_NAME=<name> --value OWNER="<Name>" --value OWNER_ID=<id>`
The steps are the same; the plan holds one block per source. Wiki, memory
insights, raw sources, projects and own tools are shared; each brain's seeds,
logs, history and journal go to `projects/<its name>/brain/`, a plain folder to
`projects/<its name>/` and `raw/<its name>/` as above. What two folders would put in one place is a clash
(`clashes` in the plan, `clash` on the entries): one path with other bytes or
another decision, one page id twice, one own heading in a kernel file with two
texts. `--apply` refuses until each is settled: keep it in one folder, archive or
move it in the others. Identical files are one copy. Settings and config: where
values differ the first `--source` wins (lists are joined), and each note lists
them. `--sample` takes one folder: pass one `--source`. Each folder gets its own note under
`archive/from-<its name>/`.

## The same brain on another computer

A brain already on GitHub is cloned, not installed again. A fresh clone lacks
what never travels with Git: `.claude/settings.local.json`, `memory/auto/` and
`.brain/runtime.nosync/`. Ask the owner to run these from Terminal (Claude Code's
sandbox protects `settings.local.json`):

1. `git clone <the brain's GitHub URL> <folder>`, then go into the folder.
2. `python3 .claude/skills/brain-lint/scripts/attach_machine.py`: writes only
   that local state; it must print `"ok": true`.
3. `python3 .claude/skills/brain-lint/scripts/doctor.py`: each problem has its fix.
4. Open Claude Code in the folder. The brain updates and pulls only when a
   session starts, so until the first one, doctor says `machine session`:
   no session has run here.

Run both computers' sessions on one brain one at a time, and let each session
finish its commits before you switch computers.

A clone already on the second computer catches up by itself at session start,
from release 0.3.63 on. A clone on an older release has no such step: ask the
owner to run `git pull --ff-only` once from Terminal in its folder; after that
it keeps up alone. To catch up mid-session (the other computer just committed),
run `python3 .claude/hooks/_lib/git_sync.py now`: it fast-forwards only, never
over a local file, and when the update would change files the sandbox keeps
read-only it stops before writing and names the Terminal command that finishes.
In `.brain/machines.md`, each computer's section starts with its host name, or
carries an `alias: <host name>` line (a section called `## Mac personale`).
Files Git ignores on purpose (private data that stays on one machine) may be
missing on the other: the wiki lint lists links to them as warnings, not errors.

## Other apps

Claude Code reads the brain through its own read-only server,
`.claude/mcp/brain_mcp.py`, registered in `.mcp.json` and pre-approved: it
searches the wiki, recalls memory with its trust labels, looks up the
journal and lists the skills. It never writes and never goes online. Other
apps on the same computer can use it too. They get `--max-sensitivity
internal` (no file marked `private`, and journal pages, which carry no
sensitivity, count as private) unless the owner says otherwise, because what
they read goes to that app's company under its terms. `restricted` is never
served. Replace `<brain>` with the brain's absolute path.

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.brain]
command = "python3"
args = ["<brain>/.claude/mcp/brain_mcp.py", "--root", "<brain>", "--max-sensitivity", "internal"]
cwd = "<brain>"
default_tools_approval_mode = "writes"
```

Claude Desktop (`claude_desktop_config.json`, Settings > Developer > Edit Config):

```json
{"mcpServers": {"brain": {"command": "python3",
  "args": ["<brain>/.claude/mcp/brain_mcp.py", "--root", "<brain>", "--max-sensitivity", "internal"]}}}
```

The brain is not offered to phone or web apps: they reach a server only over
the public internet, from their company's cloud.

## Requirements

Python 3.10 or newer and Git. No network access is needed to install.
