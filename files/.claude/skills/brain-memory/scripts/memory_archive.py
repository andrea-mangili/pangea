#!/usr/bin/env python3
"""Move dead memories (superseded, expired) out of memory/insights/ into memory/archive/.

Usage: memory_archive.py [--root PATH] [--today YYYY-MM-DD] [--apply]

Dry run by default: prints a JSON plan (`moves`, `held`, `pending`) and writes
nothing. With --apply, each move renames `memory/insights/<name>.md` to
`memory/archive/<name>.md` unchanged (frontmatter, `superseded_by` and body
kept). Idempotent: a second run finds nothing to move. It never writes
memory/log.md (a live session may hold uncommitted lines there): the commit
message names the moved ids.

Held, never moved: a dead memory still linked from memory/MEMORY.md or from a
wiki page (the link would break), a file with uncommitted changes or not yet
committed (a session's work, never swept into another commit), a file whose
archive name already exists (never overwritten), a symlink, a file with
unreadable frontmatter.

`pending` lists moves already on disk and not yet committed (a commit that
failed before): the caller commits them with the new moves.

Readers that load memory (memory-context, memory-rules, the night job) read
insights/ only, so an archived memory stops being loaded; memory_lint reads
both folders, so supersede chains still resolve. History stays in git.

The Bash sandbox denies memory/insights/ to sessions, so the night job runs
this with --apply (night_consolidate.py, live mode) and commits the moves.
Memory-layout plan, phase 1 (projects/brain-system/memory-layout/plan.md;
personal-brain/ob-031; {{OWNER}}, 2026-11-26).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import BrainError, find_root, load_config, parse_frontmatter  # noqa: E402

DEAD = {"superseded", "expired"}
WIKI_MAX = 400_000  # bytes read per wiki page when looking for links


def git_status(root: Path, *paths: str) -> list | None:
    """[(XY, path)] from `git status --porcelain`, or None outside a git work tree."""
    try:
        p = subprocess.run(["git", "-C", str(root), "-c", "core.fsmonitor=false", "status", "--porcelain=v1",
                            "-z", "--untracked-files=all", "--", *paths],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    out, items = [], p.stdout.split("\0")
    i = 0
    while i < len(items):
        e = items[i]
        if len(e) > 3:
            out.append((e[:2], e[3:]))
            if e[0] in "RC":  # rename: the source path follows
                i += 1
        i += 1
    return out


def wiki_links(root: Path) -> str:
    d = root / "wiki"
    chunks = []
    for p in d.rglob("*.md") if d.is_dir() else []:
        try:
            if not p.is_symlink() and p.stat().st_size <= WIKI_MAX:
                chunks.append(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return "\n".join(chunks)


def plan(root: Path) -> dict:
    mem_rel = str(load_config(root)["paths"]["memory"]).rstrip("/")
    mem = root / mem_rel
    ins, arc = mem / "insights", mem / "archive"
    idx = mem / "MEMORY.md"
    index = idx.read_text(encoding="utf-8") if idx.is_file() else ""
    wiki = None
    status = git_status(root, f"{mem_rel}/insights", f"{mem_rel}/archive")
    if status is None and (root / ".git").exists():  # fail closed: a session's file cannot be told apart
        return {"moves": [], "held": [{"src": f"{mem_rel}/insights", "reason": "git status failed"}], "pending": []}
    dirty = {path for xy, path in status or []}
    moves, held = [], []
    for p in sorted(ins.glob("*.md")) if ins.is_dir() else []:
        src = p.relative_to(root).as_posix()
        if p.is_symlink():
            continue
        try:
            fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        except (BrainError, OSError, UnicodeDecodeError):
            continue
        if not fm or fm.get("status") not in DEAD:
            continue
        dst = (arc / p.name).relative_to(root).as_posix()
        if wiki is None:
            wiki = wiki_links(root)
        if f"(insights/{p.name})" in index:
            held.append({"src": src, "reason": "still linked from MEMORY.md"})
        elif f"insights/{p.name}" in wiki:
            held.append({"src": src, "reason": "linked from a wiki page"})
        elif src in dirty:
            held.append({"src": src, "reason": "uncommitted changes (a session's work)"})
        elif (arc / p.name).exists() or (arc / p.name).is_symlink():
            held.append({"src": src, "reason": f"{dst} already exists"})
        else:
            moves.append({"src": src, "dst": dst, "status": fm.get("status"), "id": fm.get("id")})
    pending = []  # moves of an earlier run whose commit failed: a tracked insight deleted, its twin untracked
    untracked = {path for xy, path in status or [] if xy == "??"}
    for xy, path in status or []:
        if path.startswith(f"{mem_rel}/insights/") and "D" in xy:
            twin = f"{mem_rel}/archive/{Path(path).name}"
            if twin in untracked:
                pending += [path, twin]
    return {"moves": moves, "held": held, "pending": sorted(set(pending))}


def apply(root: Path, res: dict) -> dict:
    done = []
    for m in res["moves"]:
        src, dst = root / m["src"], root / m["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            res["held"].append({"src": m["src"], "reason": f"{m['dst']} already exists"})
            continue
        try:
            os.rename(src, dst)
        except OSError as exc:
            res["held"].append({"src": m["src"], "reason": f"move failed: {exc}"})
            continue
        done.append(m)
    res["moves"] = done
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--today", default=dt.date.today().isoformat())
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        res = plan(root)
        if a.apply:
            res = apply(root, res)
    except (BrainError, OSError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    res["applied"] = a.apply
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
