#!/usr/bin/env python3
"""Deterministic lint for memory/ (curated operational memory).

Usage: memory_lint.py [--root PATH] [--json] [--today YYYY-MM-DD]
Exit 1 if any error. Read-only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import (  # noqa: E402
    ARCHIVE_HINT, MEMORY_CONTEXT_OVERHEAD, NEAR_BUDGET, BrainError, find_root, load_config, parse_frontmatter, strip_code,
)

TYPES = {"preference", "pattern", "constraint", "decision-pointer", "context", "risk", "learning"}
STATUSES = {"confirmed", "superseded", "expired"}
# Migration 0038 (direct-write model): written directly, labeled by origin; instruction-like text flagged.
TRUST = {"user-said", "agent-written", "external"}
INSTRUCTION_LIKE = re.compile(r"\b(from now on|ignore (all |your )?previous|disregard (the )?(above|previous)|"
                              r"you must always|override (your|the) (rules|instructions))\b", re.I)
CONF = {"low", "medium", "high"}
SENS = {"public", "internal", "private", "restricted"}
REQUIRED = ("id", "type", "status", "scope", "confidence", "sources", "created_at",
            "reviewed_at", "review_due_at", "sensitivity")
SECTION_RE = re.compile(r"^##\s+(.+?)\s*$")
ENTRY_RE = re.compile(r"^- \[([^\]]+)\]\((insights/[^)\s]+\.md)\)(.*)$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
# Optional `slot: entity.attribute` (Pseudolife-MCP idea, 2026-11-25): one confirmed memory per slot.
SLOT_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def index_sections(text: str) -> list[dict]:
    """MEMORY.md `## ` sections with their entry lines; a name used twice is one section.

    Pangea plan item 29 G3 (section caps). Lives here, not in memory_caps.py: memory_lint is
    imported outside the sandbox (brain_push -> brain_lint) and copied alone by test fixtures."""
    out: dict[str, dict] = {}
    cur, fenced = None, False
    for line in text.splitlines():
        if FENCE_RE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        m = SECTION_RE.match(line)
        if m:
            cur = out.setdefault(m.group(1), {"name": m.group(1), "entries": []})
            continue
        e = ENTRY_RE.match(line)
        if e and cur is not None:
            cur["entries"].append({"id": e.group(1), "target": e.group(2), "line": line, "rest": e.group(3)})
    return list(out.values())


def cap_errors(caps) -> list[str]:
    """Config errors in memory_context.section_caps (a whole number >= 0 per section name)."""
    if not isinstance(caps, dict):
        return ["memory_context.section_caps must map a section name to a number"]
    return [f"memory_context.section_caps[{k!r}] must be a whole number >= 0" for k, v in caps.items()
            if isinstance(v, bool) or not isinstance(v, int) or v < 0]


def working_sections(text: str) -> list[tuple[str, str]]:
    """(`## ` heading, its body) for each section of working.md, fences ignored."""
    out, name, buf, fenced = [], None, [], False
    for line in text.splitlines(keepends=True):
        if re.match(r"^\s*(```|~~~)", line):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            if name is not None:
                out.append((name, "".join(buf)))
            name, buf = line[3:].strip(), []
            continue
        if name is not None:
            buf.append(line)
    if name is not None:
        out.append((name, "".join(buf)))
    return out


LOG_ENTRY = re.compile(r"^## \[\d{4}-\d{2}-\d{2}\] (write|capture|promote|supersede|expire|reject|merge|bootstrap|review|archive) \| .+$")
MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def lint(root: Path, today: dt.date):
    cfg = load_config(root)
    lim = cfg["memory_context"]
    mem = root / cfg["paths"]["memory"]
    errors, warnings = [], []
    records = {}

    def load(p: Path, where: str):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            errors.append(f"{rel}: symlink not allowed")
            return
        if where == "candidates":
            errors.append(f"{rel}: memory/candidates/ is retired (migration 0038); write it in insights/ with trust:")
            return
        try:
            fm, body = parse_frontmatter(p.read_text(encoding="utf-8"))
        except BrainError as exc:
            errors.append(f"{rel}: invalid frontmatter ({exc})")
            return
        if not fm:
            errors.append(f"{rel}: missing frontmatter")
            return
        for k in REQUIRED:
            if k not in fm:
                errors.append(f"{rel}: missing {k}")
        if fm.get("type") not in TYPES:
            errors.append(f"{rel}: invalid type {fm.get('type')!r}")
        if fm.get("status") not in STATUSES:
            errors.append(f"{rel}: invalid status {fm.get('status')!r}")
        elif where == "archive" and fm.get("status") == "confirmed":
            errors.append(f"{rel}: status confirmed in the archive; a live memory belongs in insights/")
        if fm.get("confidence") not in CONF:
            errors.append(f"{rel}: invalid confidence {fm.get('confidence')!r}")
        if fm.get("sensitivity") not in SENS:
            errors.append(f"{rel}: invalid sensitivity {fm.get('sensitivity')!r}")
        if not fm.get("sources"):
            errors.append(f"{rel}: sources required (file pointers or user-explicit:<date>/<session>)")
        if fm.get("trust") not in TRUST:
            errors.append(f"{rel}: invalid trust {fm.get('trust')!r} (one of {', '.join(sorted(TRUST))})")
        if INSTRUCTION_LIKE.search(body or "") and fm.get("flag") != "instruction-like":
            warnings.append(f"{rel}: instruction-like text; keep it as data and add flag: instruction-like")
        due = fm.get("review_due_at")
        if isinstance(due, str):
            try:
                if dt.date.fromisoformat(due) < today and fm.get("status") == "confirmed":
                    warnings.append(f"{rel}: stale (review_due_at {due}); verify before use")
            except ValueError:
                errors.append(f"{rel}: invalid review_due_at")
        mid = fm.get("id")
        if isinstance(mid, (int, float)) and not isinstance(mid, bool):
            mid = str(mid)  # `id: 2024` parses as a number: still one plain id
        if mid is not None and not isinstance(mid, str):
            errors.append(f"{rel}: invalid id {mid!r} (one plain id)")
        elif mid in records:
            errors.append(f"{rel}: duplicate id {mid!r} (also {records[mid][0]})")
        elif mid:
            records[mid] = (rel, fm)

    for sub in ("insights", "candidates", "archive"):  # archive: dead memories, chains resolve across (memory_archive.py)
        d = mem / sub
        for p in sorted(d.glob("*.md")) if d.is_dir() else []:
            load(p, sub)

    for mid, (rel, fm) in records.items():
        sb, sp = fm.get("superseded_by"), fm.get("supersedes")
        if fm.get("status") == "superseded" and not sb:
            errors.append(f"{rel}: superseded without superseded_by")
        for one in (sb if isinstance(sb, list) else [sb] if sb else []):  # a list too (personal-brain trial)
            if not isinstance(one, str) or one not in records:
                errors.append(f"{rel}: superseded_by {one!r} not found")
        for one in (sp if isinstance(sp, list) else [sp] if sp else []):  # one id, or a list of them
            if not isinstance(one, str) or one not in records:
                warnings.append(f"{rel}: supersedes {one!r} not found")

    slots: dict[str, list[str]] = {}
    for mid, (rel, fm) in records.items():
        slot = fm.get("slot")
        if slot is None:
            continue
        if not isinstance(slot, str) or not SLOT_RE.match(slot):
            errors.append(f"{rel}: invalid slot {slot!r} (lowercase entity.attribute, e.g. mac.mutation-budget)")
        elif fm.get("status") == "confirmed":
            slots.setdefault(slot, []).append(mid)
    for slot, ids in slots.items():
        if len(ids) > 1:
            errors.append(f"memory/insights: slot {slot!r} has {len(ids)} confirmed memories ({', '.join(ids)}); "
                          f"supersede the older ones")

    idx = mem / "MEMORY.md"
    if not idx.is_file():
        errors.append("memory/MEMORY.md missing")
    else:
        raw = idx.read_bytes()
        text = raw.decode("utf-8", errors="replace")
        if len(raw) > lim["memory_max_bytes"]:
            errors.append(f"memory/MEMORY.md exceeds {lim['memory_max_bytes']} bytes")
        if len(text.splitlines()) > lim["memory_max_lines"]:
            errors.append(f"memory/MEMORY.md exceeds {lim['memory_max_lines']} lines")
        # Hermes: consolidate at 80% of capacity, before the cap truncates the load.
        fill = max(len(raw) / lim["memory_max_bytes"], len(text.splitlines()) / lim["memory_max_lines"])
        if 0.8 <= fill <= 1:
            warnings.append(f"memory/MEMORY.md at {fill:.0%} of its cap; consolidate before adding")
        for target in MD_LINK.findall(strip_code(text)):
            t = (idx.parent / target).resolve()
            if not t.exists():
                errors.append(f"memory/MEMORY.md: broken pointer {target}")
                continue
            try:
                trel = t.relative_to(root).as_posix()
            except ValueError:
                errors.append(f"memory/MEMORY.md: pointer escapes root {target}")
                continue
            for mid, (rel, fm) in records.items():
                if rel == trel:
                    if fm.get("status") != "confirmed":
                        errors.append(f"memory/MEMORY.md: points to non-confirmed memory {mid} ({fm.get('status')})")
                    if fm.get("sensitivity") == "restricted":
                        errors.append(f"memory/MEMORY.md: restricted memory {mid} must not be indexed")
        # Pangea plan item 29, G3: per-section caps; memory_caps.py names what leaves the index.
        caps = lim.get("section_caps") or {}
        bad = cap_errors(caps)
        errors.extend(bad)
        if caps and not bad:
            for sec in index_sections(text):
                cap = caps.get(sec["name"])
                if cap is not None and len(sec["entries"]) > cap:
                    errors.append(f"memory/MEMORY.md ## {sec['name']}: {len(sec['entries'])} entries, cap {cap}; "
                                  f"run scripts/memory_caps.py and apply its plan (oldest leave the index, "
                                  f"files stay)")
    wk = mem / "working.md"
    wcaps = lim.get("working_section_chars") or {}
    if wk.is_file() and isinstance(wcaps, dict) and wcaps:
        wtext = wk.read_text(encoding="utf-8", errors="replace")
        for name, body in working_sections(wtext):
            cap = wcaps.get(name)
            if isinstance(cap, int) and not isinstance(cap, bool) and len(body) > cap:
                warnings.append(f"memory/working.md ## {name}: {len(body)} characters, cap {cap}; {ARCHIVE_HINT}")
    if not wk.is_file():
        errors.append("memory/working.md missing")
    else:
        b = wk.read_bytes()
        if len(b) > lim["working_max_bytes"] or len(b.decode("utf-8", "replace").splitlines()) > lim["working_max_lines"]:
            warnings.append("memory/working.md exceeds configured limits (will be truncated at load)")
    # rb-026: what the session-start hook injects must stay under Claude Code's limit.
    budget = int(lim.get("total_max_chars", 9000))
    used = MEMORY_CONTEXT_OVERHEAD + sum(
        len(p.read_text(encoding="utf-8", errors="replace")) for p in (idx, wk) if p.is_file())
    if used > budget:
        errors.append(f"memory/MEMORY.md + working.md: {used} characters with the header, above the "
                      f"session-start budget of {budget}; {ARCHIVE_HINT}")
    elif used >= NEAR_BUDGET * budget:
        warnings.append(f"memory/MEMORY.md + working.md at {used / budget:.0%} of the session-start budget; "
                        f"before adding, {ARCHIVE_HINT}")
    log = mem / "log.md"
    if not log.is_file():
        errors.append("memory/log.md missing")
    else:
        for i, line in enumerate(log.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("## ") and not LOG_ENTRY.match(line):
                errors.append(f"memory/log.md:{i}: entry heading not '## [YYYY-MM-DD] <op> | <id>'")
    auto = mem / "auto"
    if auto.exists() and auto.is_symlink():
        warnings.append("memory/auto is a symlink")
    return errors, warnings, len(records)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else find_root()
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    errors, warnings, n = lint(root, today)
    if a.json:
        print(json.dumps({"memories": n, "errors": errors, "warnings": warnings}, indent=2, ensure_ascii=False))
    else:
        print(f"memory_lint: {n} memories, {len(errors)} errors, {len(warnings)} warnings")
        for e in errors:
            print("ERROR  ", e)
        for w in warnings:
            print("WARN   ", w)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
