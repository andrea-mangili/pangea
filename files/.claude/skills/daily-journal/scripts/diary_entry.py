#!/usr/bin/env python3
"""Write one shared-diary entry to this brain's outbox; brain-sync sends it to Notion.

Use it when something from this brain could help another one: knowledge, a working
problem, a method, or a change the master should apply everywhere. Say what happened,
never private content: no health, no other people's data, no patient or employer data,
no secrets. The same rules are checked again by brain-sync before sending.

Usage (from the brain root):
  python3 .claude/skills/daily-journal/scripts/diary_entry.py --kind knowledge|problem|method|change \
      --title "..." --what "..." --evidence "commit, path or URL" [--dry-run]

The file is written under a temp name and renamed, with a unique name
(YYYYMMDD-HHMMSS-<slug>-<6 hex>.json), as brain-sync's diary.py expects.
It lives in the daily-journal skill, not in .claude/hooks/tools/ (master-only, never exported),
because every brain's close step calls it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))
from secret_patterns import scan_secrets  # noqa: E402

OUTBOX = ".brain/runtime.nosync/diary/outbox"
MARKER = ".brain/runtime.nosync/diary/on"  # written by brain-sync while it sends this brain's outbox
KINDS = ("knowledge", "problem", "method", "change")
MAX = {"title": 150, "what": 2000, "evidence": 1000}


def check(e: dict) -> str | None:
    if e["kind"] not in KINDS:
        return f"kind must be one of {', '.join(KINDS)}"
    for k, n in MAX.items():
        if not e[k].strip():
            return f"{k} is empty"
        if len(e[k]) > n:
            return f"{k} longer than {n} characters"
        hit = scan_secrets(e[k])
        if hit:
            return f"secret pattern in {k}: {hit}"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--kind", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--what", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--root", default=os.environ.get("CLAUDE_PROJECT_DIR") or ".")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    e = {"kind": a.kind, "title": a.title, "what": a.what, "evidence": a.evidence}
    why = None if (root / ".brain").is_dir() else f"not a brain root: {root}"
    why = why or check(e)
    if why:
        print(json.dumps({"ok": False, "error": why}))
        return 1
    slug = re.sub(r"[^a-z0-9]+", "-", a.title.lower()).strip("-")[:40].strip("-") or "entry"
    name = f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{slug}-{secrets.token_hex(3)}.json"
    rel = f"{OUTBOX}/{name}"
    if not (root / MARKER).is_file():  # nothing would read it: do not let entries pile up
        print(json.dumps({"ok": True, "written": False, "reason": "diary off for this brain"}))
        return 0
    if a.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "file": rel}))
        return 0
    d = root / OUTBOX
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f".{name}.tmp"
    tmp.write_text(json.dumps(e, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, d / name)
    print(json.dumps({"ok": True, "written": True, "file": rel}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
