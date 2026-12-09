#!/usr/bin/env python3
"""Give every wiki page a `## Sources` block linking its raw sources, so the graph shows them.

Usage: wiki_sources.py [--root PATH] [--apply] [PAGE ...]

A page names its raw sources in the `sources:` frontmatter, which Obsidian's graph does not
draw. This script writes, between two marker lines, one relative Markdown link per `raw/`
source to its `.meta.md` record (a Markdown file, so a graph node). The block sits under the
page's own `## Sources` heading if it has one, else in a new `## Sources` section before
`## Timeline` (or at the end). Only the marked block is ever rewritten; frontmatter,
`updated_at` and the timeline are left alone (a link list is not a content change).
Markers and headings count only as whole lines outside fenced code. A page whose markers are
unpaired is skipped and reported, never guessed at. A record whose path holds whitespace,
`)`, `#`, `<` or `>` is listed as text, not linked: wiki_lint and brain_move read link
targets without them.

Dry run by default: prints the pages that would change. Idempotent. JSON on stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import BrainError, find_root, parse_frontmatter  # noqa: E402

BEGIN = "<!-- sources:auto (wiki_sources.py; edits here are overwritten) -->"
END = "<!-- /sources:auto -->"
BEGIN_RE = re.compile(r"^<!-- sources:auto\b[^>\n]*-->[ \t]*$", re.M)
END_RE = re.compile(r"^<!-- /sources:auto -->[ \t]*$", re.M)
HEADING = re.compile(r"^## Sources[ \t]*$", re.M)
NEXT_H2 = re.compile(r"^## ", re.M)
TIMELINE = re.compile(r"^## Timeline[ \t]*$", re.M)
FENCE = re.compile(r"^[ \t]*(```|~~~)", re.M)
UNLINKABLE = re.compile(r"[\s)#<>]")


class Malformed(Exception):
    """A page whose marker lines are unpaired."""


def as_list(v):
    if v in (None, ""):
        return []
    return v if isinstance(v, list) else [v]


def record_of(root: Path, source: str) -> Path:
    """The .meta.md record of a raw/ source path (the record itself for pointer records)."""
    p = root / source
    return p if p.name.endswith(".meta.md") else p.parent / (p.name.rsplit(".", 1)[0] + ".meta.md")


def label(rec: Path) -> str:
    try:
        fm, _ = parse_frontmatter(rec.read_text(encoding="utf-8"))
    except (OSError, BrainError):
        fm = None
    text = str((fm or {}).get("title") or (fm or {}).get("id") or rec.name[: -len(".meta.md")])
    return re.sub(r"[\[\]\n]", " ", text).strip()


def fenced(text: str) -> list:
    """(start, end) offsets of fenced code blocks; an unclosed fence runs to the end."""
    spans, start, mark = [], None, None
    for m in FENCE.finditer(text):
        if start is None:
            start, mark = m.start(), m.group(1)
        elif m.group(1) == mark:
            end = text.find("\n", m.end())
            spans.append((start, len(text) if end < 0 else end))
            start = None
    if start is not None:
        spans.append((start, len(text)))
    return spans


def hits(rx, text: str, spans: list, pos: int = 0) -> list:
    return [m for m in rx.finditer(text, pos) if not any(a <= m.start() < b for a, b in spans)]


def find_block(text: str, spans: list):
    """(start, end) of the one marked block, None when there is none; Malformed when unpaired."""
    begins, ends = hits(BEGIN_RE, text, spans), hits(END_RE, text, spans)
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1 or ends[0].start() < begins[0].end():
        raise Malformed(f"{len(begins)} begin and {len(ends)} end marker line(s)")
    stop = ends[0].end() + (1 if text[ends[0].end():ends[0].end() + 1] == "\n" else 0)
    return begins[0].start(), stop


def block_for(root: Path, page: Path, sources: list):
    """(block text, raw record paths that cannot be linked)."""
    lines, seen, unlinked = [], set(), []
    for s in sources:
        rec = record_of(root, s)
        if rec in seen or not rec.is_file():
            continue
        seen.add(rec)
        rel = Path(os.path.relpath(rec, page.parent)).as_posix()
        if UNLINKABLE.search(rel):
            where = rec.relative_to(root).as_posix()
            unlinked.append(where)
            lines.append(f"- {label(rec)} (`{where}`: not linkable, rename the file)")
        else:
            lines.append(f"- [{label(rec)}]({rel})")
    return BEGIN + "\n" + "\n".join(lines) + ("\n" if lines else "") + END + "\n", unlinked


def place(text: str, block: str) -> str:
    """Put the block in the page body: replace the marked one, else add it (see module doc)."""
    spans = fenced(text)
    found = find_block(text, spans)
    if found:
        return text[:found[0]] + block + text[found[1]:]
    h = hits(HEADING, text, spans)
    if h:
        nxt = hits(NEXT_H2, text, spans, h[0].end())
        at = nxt[0].start() if nxt else len(text)
        head = text[:at].rstrip("\n") + "\n\n"
        return head + block + ("\n" + text[at:] if nxt else "")
    tl = hits(TIMELINE, text, spans)
    if tl:
        head = text[: tl[0].start()].rstrip("\n") + "\n\n"
        return head + "## Sources\n\n" + block + "\n" + text[tl[0].start():]
    return text.rstrip("\n") + "\n\n## Sources\n\n" + block


def update(root: Path, page: Path):
    """(new text, or None when nothing changes; unlinkable record paths). Raises Malformed."""
    text = page.read_text(encoding="utf-8")
    try:
        fm, _ = parse_frontmatter(text)
    except BrainError:
        return None, []
    if not fm or fm.get("type") == "category":
        return None, []
    sources = [s for s in as_list(fm.get("sources")) if isinstance(s, str) and s.startswith("raw/")]
    has_block = find_block(text, fenced(text)) is not None
    if not sources and not has_block:
        return None, []
    block, unlinked = block_for(root, page, sources)
    if block == BEGIN + "\n" + END + "\n" and not has_block:
        return None, []  # no source has a record (e.g. a whole raw folder): no empty section
    new = place(text, block)
    return (None if new == text else new), unlinked


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--apply", action="store_true", help="write the pages (default: dry run)")
    ap.add_argument("pages", nargs="*", help="wiki pages to update (default: every page)")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else find_root()
    wiki = root / "wiki"
    if a.pages:
        targets = [(Path(p) if Path(p).is_absolute() else root / p).resolve() for p in a.pages]
        bad = [str(p) for p in targets if not p.is_file() or wiki.resolve() not in p.parents]
        if bad:
            print(json.dumps({"ok": False, "error": "not a wiki page", "pages": bad}))
            return 2
    else:
        targets = [p for p in sorted(wiki.rglob("*.md"))
                   if p.relative_to(wiki).as_posix() not in ("index.md", "log.md") and not p.is_symlink()]
    changed, skipped, unlinkable = [], [], []
    for page in targets:
        rel = page.resolve().relative_to(root).as_posix()
        try:
            new, unlinked = update(root, page)
        except Malformed as exc:
            skipped.append({"page": rel, "reason": f"sources block markers: {exc}; fix by hand"})
            continue
        unlinkable += [u for u in unlinked if u not in unlinkable]
        if new is None:
            continue
        changed.append(rel)
        if a.apply:
            page.write_text(new, encoding="utf-8")
    print(json.dumps({"ok": True, "applied": a.apply, "changed": changed, "skipped": skipped,
                      "unlinkable": unlinkable}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
