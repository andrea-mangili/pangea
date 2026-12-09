"""Merge a brain's parallel work back from a git worktree (Pangea item 32).

Claude Code creates the worktrees (`claude --worktree <task>`, `EnterWorktree`, subagents with
`isolation: worktree`) on branch `worktree-<task>`; it has no merge back. This script adds one,
safe by construction:

    python3 .claude/skills/git-work/scripts/worktree_finish.py ready          # inside the worktree
    python3 .claude/skills/git-work/scripts/worktree_finish.py merge <path>   # in the main checkout
    python3 .claude/skills/git-work/scripts/worktree_finish.py pending        # in the main checkout

`ready` needs a clean worktree with commits, rebases it on main (aborting on a conflict), and
when the branch changes files in the test scope it needs a passing full `test_run.py` run on
exactly these files; then it writes a stamp. `merge` fast-forwards main to the stamped tip, only
if nothing moved since; git itself refuses to overwrite a parallel session's uncommitted file.
Never a merge commit, never --force, never a push, never `git worktree remove` (in the sandbox it
fails halfway; Claude Code removes its own worktrees). `journal-auto` calls `auto` at session
start; `worktrees.auto_merge: false` in .brain/config.md stops it.

Output is one JSON object; exit 0 when the work is ready, merged or already in main, 2 when the
script refused and changed nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "brain-lint" / "scripts"))
import test_run  # noqa: E402

BASE = "main"
STAMP = ".brain/runtime.nosync/worktree-ready.json"
OK_STATES = ("ready", "merged", "done")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)


def _out(cwd: Path, *args: str) -> str:
    p = _git(cwd, *args)
    return p.stdout.strip() if p.returncode == 0 else ""


def _is_linked(wt: Path) -> bool:
    gd, common = _out(wt, "rev-parse", "--git-dir"), _out(wt, "rev-parse", "--git-common-dir")
    if not gd or not common:
        return False
    return (wt / gd).resolve() != (wt / common).resolve()


def _branch(cwd: Path) -> str:
    """The checked-out branch's full name minus refs/heads/ ('' when detached). Not --short:
    a tag with the same name makes --short answer 'heads/<name>'."""
    ref = _out(cwd, "symbolic-ref", "HEAD")
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ""


def _ancestor(cwd: Path, a: str, b: str) -> bool:
    return _git(cwd, "merge-base", "--is-ancestor", a, b).returncode == 0


def _dirty(wt: Path) -> list[str]:
    p = _git(wt, "status", "--porcelain", "--untracked-files=all")
    if p.returncode != 0:
        return ["(git status failed)"]
    return [ln[3:] for ln in p.stdout.splitlines() if ln.strip()]


def _in_scope(path: str, scope: list) -> bool:
    for s in scope:
        s = str(s).rstrip("/")
        if path == s or path.startswith(s + "/"):
            return True
    return False


def _read_stamp(wt: Path) -> dict | None:
    try:
        stamp = json.loads((wt / STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return stamp if isinstance(stamp, dict) else None


def _needs_suite(wt: Path, tip: str) -> tuple[bool, dict]:
    """Does the branch change a file in the test scope? --no-renames: a file moved out of the
    scope counts as its deleted source path too."""
    changed = _out(wt, "diff", "--no-renames", "--name-only", BASE, tip).splitlines()
    conf = test_run.read_conf(wt)
    return any(_in_scope(p, test_run.scope_of(conf)) for p in changed), conf


def ready(wt) -> dict:
    wt = Path(wt).resolve()
    if not _is_linked(wt):
        return {"state": "not-worktree", "detail": f"{wt} is not a linked git worktree"}
    (wt / STAMP).unlink(missing_ok=True)
    branch = _branch(wt)
    if not branch:
        return {"state": "not-worktree", "detail": "detached HEAD: no branch to merge"}
    res = {"branch": branch}
    dirty = _dirty(wt)
    if dirty:
        return {**res, "state": "dirty", "detail": "commit or drop first: " + ", ".join(dirty[:10])}
    if _out(wt, "rev-list", "--count", f"{BASE}..HEAD") in ("", "0"):
        return {**res, "state": "empty", "detail": f"no commits outside {BASE}"}
    if _git(wt, "rebase", BASE).returncode != 0:
        if _git(wt, "rebase", "--abort").returncode != 0:
            return {**res, "state": "conflict",
                    "detail": f"rebase on {BASE} conflicts and `git rebase --abort` failed: the worktree is mid-rebase"}
        return {**res, "state": "conflict",
                "detail": f"rebase on {BASE} conflicts; rebase aborted, branch unchanged: resolve it in the worktree"}
    needs_suite, conf = _needs_suite(wt, "HEAD")
    if needs_suite and not test_run.has_full_pass(wt, conf):
        return {**res, "state": "tests",
                "detail": "the branch changes tested code: run test_run.py in this worktree until it passes, then ready again"}
    tip, base = _out(wt, "rev-parse", "HEAD"), _out(wt, "rev-parse", BASE)
    stamp = {"branch": branch, "tip": tip, "base": base, "suite": "passed" if needs_suite else "not-needed",
             "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    p = wt / STAMP
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(stamp, indent=1) + "\n", encoding="utf-8")
    return {**res, "state": "ready", "tip": tip, "suite": stamp["suite"]}


def merge(main, wt) -> dict:
    main, wt = Path(main).resolve(), Path(wt).resolve()
    stamp = _read_stamp(wt)
    if not stamp or not isinstance(stamp.get("branch"), str) or not isinstance(stamp.get("tip"), str):
        return {"state": "not-ready", "detail": "no ready stamp: run `worktree_finish.py ready` inside the worktree"}
    branch = stamp["branch"]
    res = {"branch": branch}
    if _branch(wt) != branch:
        return {**res, "state": "changed", "detail": "the worktree is on another branch than its stamp"}
    tip = _out(main, "rev-parse", "--verify", f"refs/heads/{branch}")
    if tip != stamp["tip"]:
        return {**res, "state": "changed", "detail": "new commits since ready: run ready again"}
    if _dirty(wt):
        return {**res, "state": "dirty", "detail": "uncommitted changes in the worktree since ready"}
    if _branch(main) != BASE:
        return {**res, "state": "blocked", "detail": f"the main checkout is not on {BASE}"}
    if _ancestor(main, tip, BASE):
        return {**res, "state": "done", "detail": f"already in {BASE}"}
    if not _ancestor(main, BASE, tip):
        return {**res, "state": "stale", "detail": f"{BASE} moved since ready: run ready again in the worktree"}
    needs_suite, conf = _needs_suite(wt, tip)  # the stamp is a plain file: check the test pass again
    if needs_suite and not test_run.has_full_pass(wt, conf):
        return {**res, "state": "tests", "detail": "no passing full suite run on the worktree's files"}
    p = _git(main, "merge", "--ff-only", "--no-edit", tip)  # the checked commit, never the name
    if p.returncode != 0:
        tail = " ".join((p.stderr or p.stdout).split())[-300:]
        return {**res, "state": "blocked", "detail": f"git refused the fast-forward, nothing changed: {tail}"}
    return {**res, "state": "merged", "tip": tip}


def pending(main) -> list[dict]:
    main = Path(main).resolve()
    top = Path(_out(main, "rev-parse", "--show-toplevel") or main).resolve()
    rows, cur = [], {}
    for line in _out(main, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            cur = {"path": line[len("worktree "):]}
        elif line.startswith("branch refs/heads/"):
            cur["branch"] = line[len("branch refs/heads/"):]
        elif not line.strip() and cur:
            if cur.get("branch") and Path(cur["path"]).resolve() != top:
                rows.append(cur)
            cur = {}
    out = []
    for r in rows:
        ahead = int(_out(main, "rev-list", "--count", f"{BASE}..refs/heads/{r['branch']}") or 0)
        if ahead == 0:
            continue
        stamp = _read_stamp(Path(r["path"]))
        tip = _out(main, "rev-parse", f"refs/heads/{r['branch']}")
        is_ready = bool(stamp) and stamp.get("branch") == r["branch"] and stamp.get("tip") == tip
        out.append({"branch": r["branch"], "path": r["path"], "ahead": ahead, "ready": is_ready})
    return sorted(out, key=lambda r: r["branch"])


def auto(main, cfg: dict) -> tuple[list[str], list[dict]]:
    """Session start: merge every ready worktree, return (merged branches, kept rows with a state)."""
    if _is_linked(Path(main).resolve()):  # a session inside a worktree never merges anything
        return [], []
    wcfg = cfg.get("worktrees") if isinstance(cfg, dict) and isinstance(cfg.get("worktrees"), dict) else {}
    off = wcfg.get("auto_merge") is False
    merged, kept = [], []
    for row in pending(main):
        if off:
            kept.append({**row, "state": "auto-merge off"})
        elif not row["ready"]:
            kept.append({**row, "state": "not-ready"})
        else:
            res = merge(main, row["path"])
            if res["state"] in ("merged", "done"):
                merged.append(row["branch"])
            else:
                kept.append({**row, "state": res["state"]})
    return merged, kept


def summary(merged: list[str], kept: list[dict]) -> str | None:
    if not merged and not kept:
        return None
    parts = []
    if merged:
        parts.append("merged into main (fast-forward, not pushed yet): " + ", ".join(merged))
    if kept:
        parts.append("kept: " + "; ".join(f"{k['branch']} ({k['state']}, {k.get('ahead', '?')} commits ahead)"
                                          for k in kept))
    return ("worktrees: " + ". ".join(parts) + ". Tell the owner in one line; a kept worktree is finished "
            "with `worktree_finish.py ready` inside it (git-work skill).")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cmd = argv[0] if argv else ""
    if cmd == "ready" and len(argv) == 1:
        res = ready(Path.cwd())
    elif cmd == "merge" and len(argv) == 2:
        res = merge(Path.cwd(), Path(argv[1]))
    elif cmd == "pending" and len(argv) == 1:
        print(json.dumps(pending(Path.cwd()), indent=1))
        return 0
    else:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: worktree_finish.py ready | merge <worktree path> | pending", file=sys.stderr)
        return 64
    print(json.dumps(res, indent=1))
    return 0 if res["state"] in OK_STATES else 2


if __name__ == "__main__":
    sys.exit(main())
