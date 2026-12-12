#!/usr/bin/env python3
"""Per-section caps for memory/MEMORY.md: which entries leave the index (read-only).

Usage: memory_caps.py [--root PATH] [--today YYYY-MM-DD]

`memory_context.section_caps` in `.brain/config.md` maps a `## Section` of
MEMORY.md to the most entries (`- [id](insights/<id>.md) ...` lines) it may
hold. A section over its cap gives up its oldest entries, by the insight's
`reviewed_at` (for an agent-written insight, its `last_seen` when later: the
night job renews a lesson it sees again), then `seen` (agent-written only;
user-said count 0), then `created_at`, then their order in the section, until
it is at the cap (Pangea plan item 33). The insight file stays where it is: only the index line goes.

At session start the memory-rules hook lists every current user-said
preference, constraint or feedback that MEMORY.md does not link; nothing
else. Each move says whether it will still be seen there (`shown_at_start`):
a decision-pointer, a goal or an agent-written entry that leaves the index is
read only when a task opens it. When the insight has no `index_line`, the plan
carries the summary from its MEMORY.md line (`add_index_line`), so the start
list shows words, not a file name. A missing, symlinked or unreadable insight
gets no edit (`insight_ok: false`).

The script writes nothing (the Bash sandbox denies memory/MEMORY.md): it
prints a JSON plan, and the model applies it with Edit - remove each `line`
from MEMORY.md, add `index_line: "<summary>"` to each insight with an
`add_index_line`, then append `log_line` to memory/log.md. Sections without a
cap, entries before the first section and a MEMORY.md with no sections are
never counted; two sections with one name count as one. Exit 0 with or
without moves; 2 on a broken setup.

Origin (MEMORY.md section caps with an
archive move; Pangea plan item 29, G3).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from brain_common import BrainError, find_root, load_config, parse_frontmatter  # noqa: E402
from memory_lint import cap_errors, index_sections  # noqa: E402

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
SHOWN_TYPES = {"preference", "constraint", "feedback"}  # memory-rules.py TYPES


def summary_of(rest: str) -> str:
    """The summary of `— type · trust — summary — review_due_at` (a summary may hold ' — ')."""
    parts = [p.strip() for p in rest.split(" — ")]
    parts = [p for p in parts if p]
    if parts and DATE_RE.fullmatch(parts[-1]):
        parts = parts[:-1]
    if len(parts) >= 2:
        return " — ".join(parts[1:])
    return parts[0] if parts else ""


def text_date(v) -> str:
    return v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else str(v or "")


def strength(fm: dict) -> tuple[str, int]:
    """(date, seen) an entry is ranked by. Pangea plan item 33: an agent-written insight the night
    job saw again is renewed by its `last_seen` and, on equal dates, the one seen more often stays;
    a user-said entry keeps its `reviewed_at` and seen 0 (the owner's words are not scores)."""
    date = text_date(fm.get("reviewed_at"))
    if fm.get("trust") != "agent-written":
        return date, 0
    last = text_date(fm.get("last_seen"))
    if DATE_RE.fullmatch(last) and last > date:
        date = last
    seen = fm.get("seen")
    return date, seen if isinstance(seen, int) and not isinstance(seen, bool) and seen > 0 else 1


def read_insight(p: Path) -> dict | None:
    if p.is_symlink() or not p.is_file():
        return None
    try:
        fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
    except (BrainError, OSError, UnicodeDecodeError):
        return None
    return fm if isinstance(fm, dict) and fm else None


def plan(root: Path) -> dict:
    cfg = load_config(root)
    caps = (cfg.get("memory_context") or {}).get("section_caps") or {}
    bad = cap_errors(caps)
    if bad:
        raise BrainError("; ".join(bad))
    mem = root / cfg["paths"]["memory"]
    idx = mem / "MEMORY.md"
    if not idx.is_file():
        raise BrainError("memory/MEMORY.md missing")
    result = {"ok": True, "sections": [], "moves": [], "log_line": None}
    for sec in index_sections(idx.read_text(encoding="utf-8")):
        cap = caps.get(sec["name"])
        if cap is None:
            continue
        n = len(sec["entries"])
        result["sections"].append({"name": sec["name"], "entries": n, "cap": cap, "over": max(0, n - cap)})
        if n <= cap:
            continue
        ranked = []
        for pos, e in enumerate(sec["entries"]):
            fm = read_insight(idx.parent / e["target"])
            date, seen = strength(fm or {})
            key = (date, seen, text_date((fm or {}).get("created_at")), pos)
            ranked.append((key, e, fm))
        ranked.sort(key=lambda r: r[0])
        for _, e, fm in ranked[: n - cap]:
            ok = fm is not None
            has_line = ok and bool(str(fm.get("index_line") or "").strip())
            result["moves"].append({
                "section": sec["name"], "id": e["id"], "line": e["line"],
                "insight": f"{cfg['paths']['memory']}/{e['target']}",
                "insight_ok": ok,
                "add_index_line": None if (not ok or has_line) else summary_of(e["rest"]),
                "shown_at_start": ok and fm.get("type") in SHOWN_TYPES and fm.get("trust") == "user-said"
                and fm.get("status") in ("confirmed", "active"),
            })
    if result["moves"]:
        by_sec: dict[str, list[str]] = {}
        for m in result["moves"]:
            by_sec.setdefault(m["section"], []).append(m["id"])
        detail = "; ".join(f"## {s}: {', '.join(ids)}" for s, ids in by_sec.items())
        hidden = [m["id"] for m in result["moves"] if not m["shown_at_start"]]
        tail = f"; not listed at start, open when needed: {', '.join(hidden)}" if hidden else ""
        result["log_line"] = (f"## [{{today}}] review | MEMORY.md section caps: moved out of the index "
                              f"(insight files kept) - {detail}{tail}")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
        res = plan(root)
    except (BrainError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    if res["log_line"]:
        res["log_line"] = res["log_line"].replace("{today}", today.isoformat())
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
