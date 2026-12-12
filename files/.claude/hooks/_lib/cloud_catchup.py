"""Cloud mode, R5: a cloud session starts from earlier cloud sessions' work.

A Claude Code cloud session runs on a fresh clone and its own `claude/*` branch. The Mac
merges those branches into main only while it is awake (brain_sync, R4), so at the start of
a cloud session this module fetches origin and merges into the current session branch every
`origin/claude/*` branch whose tip it does not contain yet, oldest tip commit first, with
`git merge --no-edit`. A merge that conflicts is aborted, which leaves the branch exactly as
it was before that merge; a merge git refuses for another reason (an untracked file in the
way, no identity) is reported as a failure, not a conflict. The other branches are still
tried. On `main` nothing is merged. The fetch names the session branches explicitly, so a
single-branch clone still sees them. The whole catch-up stays within BUDGET seconds, below
the session-start hook's timeout, so the hook is never killed in the middle of a merge.

The caller (journal-auto.py) runs this only when `brain_common.is_cloud()` is true.
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional

from hook_text import text

TIMED_OUT = "timed out"  # a `failed` reason; message() gives its text in the brain's language
PREFIX = "claude/"
REMOTE = "origin"
TIMEOUT = 20      # one git call at most
BUDGET = 30       # the whole catch-up; journal-auto's hook timeout is 40 s
MERGE_RESERVE = 8  # seconds a merge (and its abort) may need; below it, no new merge starts
_deadline = [0.0]


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    left = _deadline[0] - time.monotonic() if _deadline[0] else TIMEOUT
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=max(1.0, min(TIMEOUT, left)))


def _time_left() -> float:
    return _deadline[0] - time.monotonic() if _deadline[0] else float(BUDGET)


def current_branch(root: Path) -> Optional[str]:
    p = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return p.stdout.strip() if p.returncode == 0 and p.stdout.strip() else None


def session_refs(root: Path) -> List[Dict[str, str]]:
    """Remote session branches, oldest tip commit first (committer date, then name)."""
    p = _git(root, "for-each-ref", "--format=%(committerdate:unix) %(objectname) %(refname)",
             f"refs/remotes/{REMOTE}/{PREFIX}")
    rows = []
    for line in p.stdout.splitlines():
        parts = line.split(" ", 2)
        if len(parts) != 3:
            continue
        when, sha, ref = parts
        short = ref[len("refs/remotes/"):]
        rows.append({"when": int(when) if when.isdigit() else 0, "sha": sha, "ref": short,
                     "branch": short[len(REMOTE) + 1:]})
    rows.sort(key=lambda r: (r["when"], r["branch"]))
    return rows


def contains(root: Path, sha: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", sha, "HEAD").returncode == 0


def catch_up(root: Path) -> Dict[str, object]:
    """Merge earlier session branches into the current session branch.

    Returns {"state": "on-main" | "no-branch" | "fetch-failed" | "done",
             "branch", "merged": [ref...], "conflicts": [ref...],
             "failed": [{"ref", "reason"}...], "late": [ref...]}.
    """
    _deadline[0] = time.monotonic() + BUDGET
    try:
        return _catch_up(root)
    finally:
        _deadline[0] = 0.0


def _merging(root: Path) -> bool:
    return _git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0


def _catch_up(root: Path) -> Dict[str, object]:
    out: Dict[str, object] = {"state": "done", "branch": None, "merged": [], "conflicts": [],
                              "failed": [], "late": []}
    branch = current_branch(root)
    out["branch"] = branch
    if branch is None:
        out["state"] = "no-branch"
        return out
    if branch == "main":
        out["state"] = "on-main"
        return out
    try:
        fetched = _git(root, "fetch", "--quiet", "--no-tags", REMOTE,
                       f"+refs/heads/{PREFIX}*:refs/remotes/{REMOTE}/{PREFIX}*")
    except (OSError, subprocess.SubprocessError):
        fetched = None
    if fetched is None or fetched.returncode != 0:
        out["state"] = "fetch-failed"
        return out
    rows = session_refs(root)
    stopped = False  # after a git call ran out of time, no further merge starts
    for row in rows:
        if row["branch"] == branch:
            continue
        if stopped or _time_left() < MERGE_RESERVE:
            out["late"].append(row["ref"])  # type: ignore[union-attr]
            continue
        try:
            if contains(root, row["sha"]):
                continue
            _merge_one(root, row["ref"], out)
        except (OSError, subprocess.SubprocessError):
            # A merge, abort or check killed on timeout: what was merged stays, this branch
            # and the rest are reported, and the hook is never killed mid-run.
            stopped = True
            out["failed"].append({"ref": row["ref"], "reason": TIMED_OUT})  # type: ignore[union-attr]
    return out


def _merge_one(root: Path, ref: str, out: Dict[str, object]) -> None:
    merge = _git(root, "merge", "--no-edit", "--quiet", ref)
    if merge.returncode == 0:
        out["merged"].append(ref)  # type: ignore[union-attr]
    elif _merging(root):
        _git(root, "merge", "--abort")
        out["conflicts"].append(ref)  # type: ignore[union-attr]
    else:
        said = (merge.stderr or merge.stdout).strip()
        first = said.splitlines()[0] if said else f"exit {merge.returncode}"
        out["failed"].append({"ref": ref, "reason": first[:160]})  # type: ignore[union-attr]


def message(result: Dict[str, object], cfg: object) -> str:
    """The one systemMessage of a cloud session start (R2.1, R5.3-R5.5), in the brain's language."""
    parts = [text("cloud.intro", cfg)]
    state = result.get("state")
    if state == "on-main":
        parts.append(text("cloud.on_main", cfg))
    elif state == "no-branch":
        parts.append(text("cloud.no_branch", cfg))
    elif state == "fetch-failed":
        parts.append(text("cloud.fetch_failed", cfg))
    else:
        merged = result.get("merged") or []
        conflicts = result.get("conflicts") or []
        failed = result.get("failed") or []
        late = result.get("late") or []
        if failed:
            refs = []
            for f in failed:  # type: ignore[attr-defined]
                reason = text("cloud.timed_out", cfg) if f["reason"] == TIMED_OUT else f["reason"]
                refs.append(f"{f['ref']} ({reason})")
            parts.append(text("cloud.refused", cfg, refs="; ".join(refs)))
        if late:
            parts.append(text("cloud.late", cfg, refs=", ".join(late)))  # type: ignore[arg-type]
        if merged:
            parts.append(text("cloud.merged", cfg, refs=", ".join(merged)))  # type: ignore[arg-type]
        if conflicts:
            parts.append(text("cloud.conflicts", cfg, refs=", ".join(conflicts),  # type: ignore[arg-type]
                              first=conflicts[0]))  # type: ignore[index]
        if not merged and not conflicts and not failed and not late:
            parts.append(text("cloud.nothing", cfg))
    return " ".join(parts)
