#!/usr/bin/env python3
"""Read-only scan for pruning suspects (brain-prune, migration 0030).

Lists items that may no longer be true or needed, with signals, never
verdicts ({{OWNER}}, 2026-10-17: "measure, then prune"; age is a hint, not a
condemnation; a stable rule can be old and right). Writes nothing.

Signals per item:
  age_days     days since the last Git commit touching it (untracked = 0;
               mtime is not used: iCloud rewrites it)
  reads        Read calls in the audit log (action-audit, since 0030)
  uses         skill uses in the audit log (skills only)
  overdue      review_due_at in the past
  stable       frontmatter `stable: true`: never flagged by age alone
  born_days    skills: days since the SKILL.md entered Git

An item is a suspect when it is overdue, or (not stable and age >= --age-days
and, once the read log covers --age-days, never read), or a skill unused for
--age-days that is older than --age-days. Buckets (memory-policy § 9):
every suspect is auto-apply (needs-approval merged into it, migration
0040; applied silently, migration 0044), listed apart for handoffs
consumed more than 14 days ago; the reviewer moves conflicts to ask-{{OWNER}}.

Usage:
  prune_scan.py [--root DIR] [--today YYYY-MM-DD] [--age-days 30] [--top 15]
  prune_scan.py --due [--every 14]   # is a pruning run due? (journal `- prune:` lines)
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
from brain_common import BrainError, confine, load_config, runtime_path  # noqa: E402

SCOPES = ("memory/insights", "memory/auto", "wiki", "projects", ".claude/skills")
SKIP_PARTS = {"__pycache__", "node_modules", ".git"}
FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)
PRUNE_LINE = re.compile(r"^- (?:\d{2}:\d{2} )?prune:", re.M)


def find_root(start: Path) -> Path:
    for d in (start, *start.parents):
        if (d / ".brain" / "config.md").is_file():
            return d
    raise SystemExit(json.dumps({"ok": False, "error": "brain root not found"}))


def frontmatter(path: Path) -> dict:
    try:
        m = FM_RE.match(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, sep, v = line.partition(":")
        if sep and not line.startswith((" ", "\t")):
            out[k.strip()] = v.strip().strip('"\'')
    return out


def git_last_change(root: Path) -> dict[str, dt.date]:
    """Path -> date of the last commit touching it, one git call."""
    try:
        out = subprocess.run(["git", "-C", str(root), "log", "--name-only", "--format=@%ad",
                              "--date=short", "--no-renames"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    last: dict[str, dt.date] = {}
    day = None
    for line in out.splitlines():
        if line.startswith("@"):
            day = dt.date.fromisoformat(line[1:])
        elif line and day and line not in last:
            last[line] = day
    return last


def git_born(root: Path, rel: str) -> dt.date | None:
    try:
        out = subprocess.run(["git", "-C", str(root), "log", "--diff-filter=A", "--format=%ad",
                              "--date=short", "--", rel], capture_output=True, text=True, timeout=10).stdout.split()
        return dt.date.fromisoformat(out[-1]) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def audit(root: Path):
    """(reads by path, skill uses by name, first day with a read entry)."""
    reads: dict[str, int] = {}
    uses: dict[str, int] = {}
    first_read = None
    base = runtime_path(root, "audit")
    for log in sorted(base.glob("*.jsonl")) if base.is_dir() else []:
        try:
            lines = log.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                e = json.loads(line)
                day = dt.date.fromisoformat(str(e["at"])[:10])
            except (ValueError, KeyError, TypeError):
                continue
            if not isinstance(e, dict) or e.get("outcome") == "failure":  # no read, no use (audit v3)
                continue
            if e.get("action_class") == "read" and isinstance(e.get("target"), str):
                reads[e["target"]] = reads.get(e["target"], 0) + 1
                first_read = day if first_read is None or day < first_read else first_read
            elif e.get("action_class") == "skill" and isinstance(e.get("skill"), str):
                name = e["skill"].rsplit(":", 1)[-1]
                uses[name] = uses.get(name, 0) + 1
    return reads, uses, first_read


def candidates(root: Path):
    for scope in SCOPES:
        base = root / scope
        if not base.is_dir():
            continue
        if scope == ".claude/skills":
            yield from sorted(base.glob("*/SKILL.md"))
            continue
        for p in sorted(base.rglob("*.md")):
            if not SKIP_PARTS.intersection(p.relative_to(root).parts) and p.name not in ("MEMORY.md", "index.md", "log.md"):
                yield p


def handoffs(root: Path, today: dt.date):
    base = root / ".handoffs.nosync"
    for p in sorted(base.glob("*.md")) if base.is_dir() else []:
        fm = frontmatter(p)
        try:
            when = dt.date.fromisoformat(str(fm.get("consumed_at", ""))[:10])
        except ValueError:
            continue
        if fm.get("status") == "consumed" and (today - when).days > 14:
            yield {"path": p.relative_to(root).as_posix(), "layer": "handoffs",
                   "reasons": [f"consumed {(today - when).days} days ago"], "bucket": "auto-apply",
                   "signals": {"consumed_at": when.isoformat()}}


def due(root: Path, today: dt.date, every: int) -> dict:
    last = None
    for page in sorted((root / "journal").rglob("????-??-??.md")) if (root / "journal").is_dir() else []:
        try:
            if PRUNE_LINE.search(page.read_text(encoding="utf-8", errors="replace")):
                last = dt.date.fromisoformat(page.stem)
        except (OSError, ValueError):
            continue
    days = (today - last).days if last else None
    return {"ok": True, "last_run": last.isoformat() if last else None, "days_since": days,
            "every_days": every, "due": last is None or days >= every}


def old_archives(root: Path, today: dt.date) -> dict:
    """Day folders of the brain's archive (paths.archive) older than
    storage.archive_ttl_days: listed for {{OWNER}}'s yes, never deleted here (ob-003)."""
    cfg = load_config(root)
    ttl = int(cfg.get("storage", {}).get("archive_ttl_days", 30))
    try:
        base = confine(root, cfg.get("paths", {}).get("archive", ".brain/archive.nosync"))
    except BrainError:
        return {"ttl_days": ttl, "count": 0, "paths": []}
    old = []
    for d in sorted(base.iterdir()) if base.is_dir() else []:
        try:
            day = dt.date.fromisoformat(d.name)
        except ValueError:
            continue
        if d.is_dir() and (today - day).days > ttl:
            old.append(d.relative_to(root).as_posix())
    return {"ttl_days": ttl, "count": len(old), "paths": old}


def scan(root: Path, today: dt.date, age_days: int, top: int) -> dict:
    last = git_last_change(root)
    reads, uses, first_read = audit(root)
    read_coverage = (today - first_read).days if first_read else 0
    reads_count = read_coverage >= age_days
    items = []
    for p in candidates(root):
        rel = p.relative_to(root).as_posix()
        fm = frontmatter(p)
        changed = last.get(rel)
        age = (today - changed).days if changed else 0
        stable = str(fm.get("stable", "")).lower() == "true"
        sig = {"age_days": age, "reads": reads.get(rel, 0), "stable": stable}
        reasons = []
        try:
            due_at = dt.date.fromisoformat(fm["review_due_at"]) if fm.get("review_due_at") else None
        except ValueError:
            due_at = None
        if due_at and due_at < today:
            sig["overdue_days"] = (today - due_at).days
            reasons.append(f"review_due_at {due_at.isoformat()} passed")
        if fm.get("status") in ("superseded", "expired"):
            continue
        if rel.startswith(".claude/skills/"):
            name = rel.split("/")[2]
            born = git_born(root, rel)
            born_days = (today - born).days if born else 0
            sig.update(uses=uses.get(name, 0), born_days=born_days)
            if sig["uses"] == 0 and born_days >= age_days and read_coverage >= age_days:
                reasons.append(f"skill unused for {age_days}+ days of log")
        elif not stable and age >= age_days:
            if not reads_count:
                reasons.append(f"unchanged {age} days")
            elif sig["reads"] == 0:
                reasons.append(f"unchanged {age} days and never read in {read_coverage} days")
        if rel.startswith("memory/auto/") and age >= age_days:
            reasons.append("auto memory: still true? useful beyond this brain? (move to repo)")
        if reasons:
            items.append({"path": rel, "layer": rel.split("/")[0] if not rel.startswith("memory/") else "/".join(rel.split("/")[:2]),
                          "reasons": reasons, "bucket": "auto-apply", "signals": sig})
    items.sort(key=lambda i: (-i["signals"].get("overdue_days", -1), -i["signals"]["age_days"]))
    old = list(handoffs(root, today))
    return {"ok": True, "today": today.isoformat(), "age_days": age_days,
            "read_log_days": read_coverage,
            "note": None if reads_count else
                    f"read log covers {read_coverage} of {age_days} days: reads are not a signal yet",
            "suspects_total": len(items), "suspects": items[:top],
            "old_handoffs": {"count": len(old), "paths": [h["path"] for h in old]},
            "old_archives": old_archives(root, today)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--today")
    ap.add_argument("--age-days", type=int, default=30)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--due", action="store_true")
    ap.add_argument("--every", type=int, default=14)
    a = ap.parse_args()
    root = Path(a.root).resolve() if a.root else find_root(Path.cwd().resolve())
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    out = due(root, today, a.every) if a.due else scan(root, today, a.age_days, a.top)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
