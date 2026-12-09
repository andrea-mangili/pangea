---
name: git-work
description: Handle Git when it pushes back - a rejected push, a diverged branch, a rebase conflict, lost work after a reset, a rule that broke at an unknown commit, two sessions on one repository. Safe defaults for brains and their routines - take the others' commits with pull --rebase, never --force, and only --force-with-lease with --force-if-includes when history was rewritten on purpose.
when_to_use: a push is rejected ("non-fast-forward", "fetch first", diverged), brain_push.py fails at the push, a rebase stops on a conflict, work seems lost, something that worked has stopped and the bad commit is unknown, or parallel sessions or routines write the same repository, or parallel work in a worktree is finished and must be merged back into main. Not for staging and committing in a brain (brain_push.py does that), not for GitHub settings or access (constraint-github-access-from-sandbox).
compatibility: "Git 2.30+ (--force-if-includes); Claude Code worktrees (2.1.330 checked); scripts/worktree_finish.py (Python 3, stdlib)"
metadata:
  version: 0.2.0
  status: "2026-11-05: written from the git-scm.com pages cited below (rb-037, Giornale lesson of 2026-11-04)"
---

# git-work

The brain's rules come first: in a brain, commits and pushes go through
`brain_push.py run --only <path>` (never `git add -A`, never another
session's files), and the guard allows pushes only to `guards.git_push_allow`.
This skill covers what to do when Git refuses.

## Rejected push

A push refuses to update a remote ref that is not an ancestor of the local
one: someone published first ([git-push](https://git-scm.com/docs/git-push)).
Take their commits, do not force:

    git pull --rebase origin main

Then run the push again (in a brain: `brain_push.py run` again). Rebase only
what you have not published: rebased commits are new commits, and anyone
who took the old ones gets a different history.

## Rebase conflict

Git stops at the first commit that conflicts and leaves markers in the file
([git-rebase](https://git-scm.com/docs/git-rebase)):

    <<<<<<< HEAD
    the version already on the target branch
    =======
    your version
    >>>>>>> a1b2c3d (your commit)

In a rebase the sides are swapped: "ours" is the series already replayed on
the base, "theirs" is your work. Keep the right text, remove every marker,
then `git add <file>` and `git rebase --continue`. If unsure,
`git rebase --abort` restores the state before the pull. A conflict in a
file another live session owns: abort and tell the person, do not choose
for that session.

## Forcing, only when history was rewritten on purpose

Never `--force`. On a branch only you use, after a deliberate rebase:

    git push --force-with-lease --force-if-includes origin <branch>

`--force-with-lease` updates the remote only if it still points where your
tracking ref says. Without an expected value it misbehaves when something
fetches in the background (a scheduled `git fetch`, a routine): the tracking
ref moves by itself and the lease looks valid. `--force-if-includes` checks
that those background updates are in your local history first
([git-push](https://git-scm.com/docs/git-push)). Never force a shared
branch (`main` of a brain, a routine's branch): pull and rebase instead.
The guard may refuse a forced push; that refusal stands.

## Lost work

`git reflog` lists where HEAD and branch tips were, locally
([git-reflog](https://git-scm.com/docs/git-reflog)); `HEAD@{2}` is two moves
ago. Look there before calling work lost. Going back with
`git reset --hard HEAD@{n}` discards uncommitted changes: check
`git status` first and ask the person if anything uncommitted is not yours.

## Finding the commit that broke something

- `git log --oneline --graph` for the shape of history.
- `git blame <file>`: last change of each line; it says nothing about
  deleted lines ([git-blame](https://git-scm.com/docs/git-blame)).
- `git log -S"<text>" --oneline`: commits that added or removed the text.
- `git bisect start`, `git bisect bad`, `git bisect good <rev>`: binary
  search, about ten steps for a thousand commits; with a test that fails on
  the defect, `git bisect run <test command>` does every step
  ([git-bisect](https://git-scm.com/docs/git-bisect)). End with
  `git bisect reset`.

## Several sessions or routines, one repository

- Routines that publish to a shared branch run `git pull --rebase` before
  pushing and never force.
- Parallel sessions in a brain: commit only your own paths; see `CLAUDE.md`
  § Parallel sessions. For long parallel work, one worktree per session,
  each on its own branch: `git worktree add` refuses a branch already in use
  elsewhere ([git-worktree](https://git-scm.com/docs/git-worktree)).

## Parallel work in a worktree, merged back by the brain

Claude Code makes the worktree; the brain merges it back
([worktrees](https://code.claude.com/docs/en/worktrees), checked 2026-11-26).

1. **Start** only through Claude Code, named after the task: `claude
   --worktree <task>`, `EnterWorktree` with that name, or a subagent with
   `isolation: worktree`. The branch is `worktree-<task>`. Never `git
   worktree add` or `git worktree remove` from Bash: in the sandbox they
   fail halfway and leave a half-deleted folder.
2. **Finish inside the worktree.** Commit your work, then run
   `python3 .claude/skills/git-work/scripts/worktree_finish.py ready`. It
   rebases on `main` (a conflict aborts the rebase and leaves the branch as
   it was) and, when the branch changes tested code (`tests.scope`), needs a
   passing `test_run.py` full run in the worktree first. Inside a worktree,
   git aimed at the main checkout is refused by Claude Code; do not try.
3. **Merge.** From the main checkout, `worktree_finish.py merge <worktree
   path>` fast-forwards `main` to the ready tip, or refuses and changes
   nothing (`stale`: main moved, run `ready` again; `blocked`: a parallel
   session has an uncommitted file the merge would overwrite, or main is on
   another branch). Otherwise the next session start does it: `journal-auto`
   merges every ready worktree and names the kept ones in one line
   (`worktrees.auto_merge: false` in `.brain/config.md` stops it). Nothing
   is pushed: the next `brain_push` pushes `main`.
4. **Report.** `worktree_finish.py pending` lists worktrees with commits not
   in `main`. Say each kept one to the owner in one line with its reason.
   Claude Code removes merged worktree folders itself (exit prompt,
   `ExitWorktree`, periodic sweep).

## Keeping this skill current

When Git or the brain's routines change how pushes work (a new release note,
a guard change, a routine that pushes), update the matching section and
`metadata.version`, citing the page.
