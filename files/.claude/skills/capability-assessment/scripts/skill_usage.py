#!/usr/bin/env python3
"""Skill usage from the local audit log; lists retirement candidates.

Read-only. Reads .brain/runtime.nosync/audit/*.jsonl entries with
action_class "skill" (written by the action-audit hook since migration 0018:
Skill tool calls and slash commands) and the project skills in
.claude/skills/*/SKILL.md. Prints JSON:

  coverage_since   first day with a skill entry (null if none)
  coverage_days    days from coverage_since to today
  skills           [{name, uses, last_used}] for every project skill
  scheduled        skills an active routine runs (.brain/system-registry.md,
                   "skill `name`"): cloud runs never reach the local audit
  retirement_candidates
                   skills not used for --days days (default 60, {{OWNER}}
                   2026-12-02); a use is a Skill load, a slash command, a
                   run of the skill's script or a read of its files;
                   empty until the v2 log (script runs logged) covers
                   --days days, so a young log never retires anything;
                   scheduled skills never are;
                   a skill created less than --days days ago (first Git
                   commit of its SKILL.md; untracked = today) is never one
  bucket           "needs-approval" (memory-policy § 9): a proposal only

Usage: python3 .claude/skills/capability-assessment/scripts/skill_usage.py [--days 30] [--root DIR] [--today YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))
from brain_common import runtime_path  # noqa: E402


def find_root(start: Path) -> Path:
    for d in (start, *start.parents):
        if (d / ".brain" / "config.md").is_file():
            return d
    raise SystemExit(json.dumps({"ok": False, "error": "brain root not found"}))


def project_skills(root: Path) -> list[str]:
    base = root / ".claude" / "skills"
    return sorted(p.parent.name for p in base.glob("*/SKILL.md")) if base.is_dir() else []


def born(root: Path, name: str, today: dt.date) -> dt.date:
    """Day the skill first entered Git; untracked or unknown counts as today."""
    try:
        out = subprocess.run(["git", "-C", str(root), "log", "--diff-filter=A", "--format=%ad",
                              "--date=short", "--", f".claude/skills/{name}/SKILL.md"],
                             capture_output=True, text=True, timeout=10).stdout.split()
        return dt.date.fromisoformat(out[-1]) if out else today
    except (OSError, ValueError, subprocess.SubprocessError):
        return today


READ_RE = re.compile(r"\.claude/skills/([^/]+)/")
SCHEDULED_RE = re.compile(r"skill `([A-Za-z0-9][\w.-]*)`")


def scheduled_skills(root: Path) -> list[str]:
    """Skills run by an active routine in .brain/system-registry.md: cloud runs
    never reach the local audit, so these are never retirement candidates."""
    try:
        text = (root / ".brain" / "system-registry.md").read_text(encoding="utf-8")
    except OSError:
        return []
    found: set[str] = set()
    for block in re.split(r"\n(?=- system_id:)", text):
        if re.search(r"^\s*status:\s*active", block, re.M):
            found.update(SCHEDULED_RE.findall(block))
    return sorted(found)


def skill_entries(root: Path):
    """(skill name or None, day, v) per audit entry; name None = no skill use."""
    audit = runtime_path(root, "audit")
    for log in sorted(audit.glob("*.jsonl")) if audit.is_dir() else []:
        try:
            lines = log.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                e = json.loads(line)
                day = dt.date.fromisoformat(str(e["at"])[:10])
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if not isinstance(e, dict) or e.get("outcome") == "failure":  # a failed call is no use (audit v3)
                continue
            v = e.get("v") if isinstance(e.get("v"), int) else 1
            name = None
            if e.get("action_class") == "skill" and isinstance(e.get("skill"), str):
                # "plugin:name" and "dir:name" forms count for the bare skill name
                name = e["skill"].rsplit(":", 1)[-1]
            elif isinstance(e.get("skill_script"), str):
                name = e["skill_script"]
            elif e.get("action_class") == "read" and isinstance(e.get("target"), str):
                m = READ_RE.match(e["target"])
                name = m.group(1) if m else None
            yield name, day, v


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--root")
    ap.add_argument("--today")
    a = ap.parse_args()
    root = Path(a.root).resolve() if a.root else find_root(Path.cwd().resolve())
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    names = project_skills(root)
    uses = {n: 0 for n in names}
    last: dict[str, dt.date] = {}
    first = None
    for name, day, v in skill_entries(root):
        if v >= 2:  # coverage starts where script runs were logged too
            first = day if first is None or day < first else first
        if name in uses:
            uses[name] += 1
            if name not in last or day > last[name]:
                last[name] = day
    coverage_days = (today - first).days if first else 0
    cutoff = today - dt.timedelta(days=a.days)
    scheduled = scheduled_skills(root)
    retire = [n for n in names if coverage_days >= a.days and (n not in last or last[n] < cutoff)
              and n not in scheduled and born(root, n, today) <= cutoff]
    print(json.dumps({
        "ok": True,
        "coverage_since": first.isoformat() if first else None,
        "coverage_days": coverage_days,
        "window_days": a.days,
        "skills": [{"name": n, "uses": uses[n], "last_used": last[n].isoformat() if n in last else None}
                   for n in names],
        "scheduled": scheduled,
        "retirement_candidates": retire,
        "note": None if coverage_days >= a.days else
                f"audit covers {coverage_days} of {a.days} days: no retirement candidates yet",
        "bucket": "needs-approval",
    }, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
