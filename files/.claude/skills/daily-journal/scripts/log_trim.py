#!/usr/bin/env python3
"""Age caps on the two runtime logs that otherwise grow forever (rb-023 R1, migration 0052).

`logs` in `.brain/config.md`:
  audit_days      day files `audit/YYYY-MM-DD.jsonl` older than this go (default 180)
  approvals_days  lines of `guard/approvals.jsonl` older than this go (default 365)
0 turns a cap off. A cap under 30 days or not a whole number stops the run with nothing
deleted: prune_scan reads a 30-day window of audit, and a typo must not erase the logs.

Runs once at each journal opening, silently. Only what the owner's caps name is touched;
unknown files and unreadable lines stay. The approvals file is rewritten only when a line is
past its cap, so the moment in which a parallel append could be lost is rare and short; it is
an audit trail, not a grant, so such a loss removes one record and changes no decision.

Usage: log_trim.py [--root DIR] [--today YYYY-MM-DD]
Prints one JSON object; exit 0 done or skipped, 1 refused.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

import lock  # noqa: E402
from brain_common import BrainError, atomic_write, find_root, load_config, now_local, runtime_dir  # noqa: E402

DEFAULTS = {"audit_days": 180, "approvals_days": 365}
MIN_DAYS = 30
DAY_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.jsonl$")


def caps(cfg: dict) -> dict:
    out = {**DEFAULTS, **(cfg.get("logs") or {})}
    for key in DEFAULTS:
        v = out[key]
        if isinstance(v, bool) or not isinstance(v, int) or v < 0 or 0 < v < MIN_DAYS:
            raise ValueError(f"logs.{key} must be 0 (off) or a whole number of days >= {MIN_DAYS}, got {v!r}")
    return out


def trim_audit(root: Path, cfg: dict, today: dt.date, keep: int) -> int:
    removed = 0
    if not keep:
        return removed
    for p in sorted(runtime_dir(root, cfg, "audit").iterdir()):
        m = DAY_FILE_RE.match(p.name)
        if not m or not p.is_file() or p.is_symlink():
            continue
        try:
            if (today - dt.date.fromisoformat(m.group(1))).days > keep:
                p.unlink()
                removed += 1
        except ValueError:
            continue
    return removed


def _past_cap(line: str, today: dt.date, keep: int) -> bool:
    try:
        return (today - dt.datetime.fromisoformat(json.loads(line)["at"]).date()).days > keep
    except (ValueError, KeyError, TypeError):
        return False  # unreadable lines stay


def trim_approvals(root: Path, cfg: dict, today: dt.date, keep: int) -> int:
    p = runtime_dir(root, cfg, "guard") / "approvals.jsonl"
    if not keep or not p.is_file():
        return 0
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [x for x in lines if not _past_cap(x, today, keep)]
    if len(kept) == len(lines):
        return 0
    atomic_write(p, "".join(kept), mode=0o600)
    return len(lines) - len(kept)


def trim(root: Path, today: dt.date | None = None) -> dict:
    cfg = load_config(root)
    limits = caps(cfg)
    today = today or now_local(cfg).date()
    try:
        with lock.held(lock.locks_dir(root), "log-trim", owner="log-trim"):
            return {"ok": True, "audit_files_removed": trim_audit(root, cfg, today, limits["audit_days"]),
                    "approval_lines_removed": trim_approvals(root, cfg, today, limits["approvals_days"])}
    except lock.LockHeld:
        return {"ok": True, "skipped": "lock held"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--today")
    a = ap.parse_args()
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        print(json.dumps(trim(root, dt.date.fromisoformat(a.today) if a.today else None)))
        return 0
    except (BrainError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
