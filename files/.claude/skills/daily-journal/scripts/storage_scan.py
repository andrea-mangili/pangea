#!/usr/bin/env python3
"""Read-only storage check for the journal opening ({{OWNER}}, 2026-10-18).

Reports free disk space and the temp folders of this project's Claude Code
sessions that have been idle for more than --stale-hours. Ended sessions
leave their scratchpad and task outputs behind (1.3 GB in study-brain on
2026-10-18, with the disk full); a session cleans only its own files, so
nobody else did. Writes and deletes nothing: the briefing lists the stale
folders and their sizes, and `delete_command` runs only on {{OWNER}}'s yes
(recursive deletion stays behind the approval gate, AGENTS.md § 8).

Claude Code keeps session temp folders in <tmp-root>/<project slug>/<session
id>/, the slug being the project path with every non-alphanumeric character
replaced by "-". The current session (CLAUDE_CODE_SESSION_ID) is never
listed. A folder is idle when nothing inside it changed for --stale-hours.

Usage:
  storage_scan.py [--root DIR] [--tmp-root DIR] [--project-tmp DIR]
                  [--min-free-gb 10] [--stale-hours 24] [--min-mb 1]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import time
from pathlib import Path

GB = 1024 ** 3
MB = 1024 ** 2


def find_root(start: Path) -> Path:
    for d in (start, *start.parents):
        if (d / ".brain" / "config.md").is_file():
            return d
    return start


def tree_stats(path: Path) -> tuple[float, int]:
    """Newest mtime and total size of everything under path (symlinks not followed)."""
    newest, size = path.lstat().st_mtime, 0
    for dirpath, dirnames, filenames in os.walk(path):
        for name in dirnames + filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            newest = max(newest, st.st_mtime)
            if name in filenames:
                size += st.st_size
    return newest, size


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", help="brain root (default: found from the working directory)")
    ap.add_argument("--tmp-root", default=f"/tmp/claude-{os.getuid()}")
    ap.add_argument("--project-tmp", help="override <tmp-root>/<project slug>")
    ap.add_argument("--min-free-gb", type=float, default=10.0)
    ap.add_argument("--stale-hours", type=float, default=24.0)
    ap.add_argument("--min-mb", type=float, default=1.0, help="smaller idle folders are noise, not listed")
    a = ap.parse_args()

    root = Path(a.root) if a.root else find_root(Path.cwd())
    project_tmp = Path(a.project_tmp) if a.project_tmp else \
        Path(a.tmp_root) / re.sub(r"[^A-Za-z0-9]", "-", str(root))
    current = os.environ.get("CLAUDE_CODE_SESSION_ID", "")

    usage = shutil.disk_usage(Path.home())
    free_gb = round(usage.free / GB, 1)

    stale, cutoff = [], time.time() - a.stale_hours * 3600
    if project_tmp.is_dir():
        for d in sorted(project_tmp.iterdir()):
            if not d.is_dir() or d.is_symlink() or d.name == current:
                continue
            newest, size = tree_stats(d)
            if newest < cutoff and size >= a.min_mb * MB:
                stale.append({"path": str(d), "size_mb": round(size / MB, 1),
                              "idle_hours": round((time.time() - newest) / 3600)})

    print(json.dumps({
        "ok": True,
        "free_gb": free_gb,
        "total_gb": round(usage.total / GB, 1),
        "min_free_gb": a.min_free_gb,
        "low_space": free_gb < a.min_free_gb,
        "project_tmp": str(project_tmp),
        "stale": stale,
        "stale_mb": round(sum(s["size_mb"] for s in stale), 1),
        "delete_command": ("rm -rf " + " ".join(shlex.quote(s["path"]) for s in stale)) if stale else None,
    }, indent=2))


if __name__ == "__main__":
    main()
