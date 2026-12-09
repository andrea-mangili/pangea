#!/usr/bin/env python3
"""Merge near-duplicate live memories in place: one survivor keeps every statement verbatim.

Usage: memory_merge.py [--root PATH] [--today YYYY-MM-DD] facts
       memory_merge.py [--root PATH] [--today YYYY-MM-DD] merge --from FILE [--apply]

Memory-layout plan, growth control after phase 2a (decision panel
2026-11-26, projects/brain-system/decisions/2026-11-26-memory-topics-as-source.md):
the insight files stay the source of truth; near-duplicates are merged into
one survivor file instead of moving rules into topic tables.

- facts: JSON, one record per live memory (the set memory_topics.py names):
  id, type, trust, title, scope and a short excerpt of the body. The model
  reads it and proposes groups.
- merge: reads the model's answer, {"merges": [{"survivor", "merged",
  "reason"}]}. Dry run unless --apply. For each accepted group the survivor
  gets one section per merged memory, `## Merged from <id> (<date>): <title>`,
  then its `scope` when it differs from the survivor's ("When it applies:
  ..."), then that memory's body verbatim (its own `# ` title line moves into
  the section heading), and its `supersedes` lists the merged ids; each
  merged file becomes `status: superseded`, `superseded_by: <survivor>`, and
  the archive step (memory_archive.py) moves it to memory/archive/ once
  committed. Nothing else in any file changes.

A group is refused, and nothing of it is written, when: an id is not a live
memory, or appears in two groups or twice; it has no merged id or more than
MAX_GROUP; its memories differ in `type` or `trust` (an inference is never
filed under the owner's words) or `sensitivity` (private text never lands
under an internal label); a restricted memory is never live; a merged memory is
linked from memory/MEMORY.md or a wiki page; a file has uncommitted changes
or is not committed yet (a session's work); or the text check fails: after
the merge, every merged statement and the survivor's own body must appear
verbatim in the survivor (a text check, not a count). At most MAX_MERGES
groups per run; the rest are refused as over the cap.

The Bash sandbox denies memory/insights/ to sessions, so the night job runs
this with --apply (night_consolidate.py, weekly, live mode) and commits it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import BrainError, atomic_write, find_root, parse_frontmatter  # noqa: E402
from memory_archive import git_status, wiki_links  # noqa: E402
from memory_readme import one_line  # noqa: E402
from memory_topics import live, mem_dir  # noqa: E402

MAX_GROUP = 4  # merged ids per survivor
MAX_MERGES = 5  # groups per run
EXCERPT = 300
FM = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def split(text: str) -> tuple[str, str]:
    """(front matter block with its fences, body)."""
    m = FM.match(text)
    if not m:
        raise BrainError("no front matter")
    return text[:m.end()], text[m.end():]


def untitled(body: str) -> tuple[str, str]:
    """(title, body without its first `# ` line), the rest kept verbatim."""
    lines = body.strip("\n").split("\n")
    for i, line in enumerate(lines):
        if line.startswith("# "):
            return line[2:].strip(), "\n".join(lines[:i] + lines[i + 1:]).strip("\n")
        if line.strip():
            break
    return "", body.strip("\n")


def set_field(head: str, key: str, value: str) -> str:
    """Replace a top-level key (and a block value under it) in a front matter block, or append it."""
    lines = head.split("\n")  # "---", fields..., "---", ""
    out, i, done = [], 0, False
    while i < len(lines):
        line = lines[i]
        if not done and re.match(rf"^{re.escape(key)}:", line):
            out.append(f"{key}: {value}")
            i += 1
            while i < len(lines) and lines[i] != "---" and (lines[i].startswith((" ", "\t", "-"))):
                i += 1  # the old block value
            done = True
            continue
        out.append(line)
        i += 1
    if not done:
        out.insert(len(out) - 2, f"{key}: {value}")  # before the closing fence
    return "\n".join(out)


def as_list(v) -> list:
    if isinstance(v, list):
        return [str(x) for x in v if x not in (None, "", "null")]
    return [] if v in (None, "", "null") else [str(v)]


def facts(root: Path) -> list:
    ins = mem_dir(root) / "insights"
    out = []
    for r in live(root):
        try:
            _, body = parse_frontmatter((ins / r["file"]).read_text(encoding="utf-8"))
        except (BrainError, OSError, UnicodeDecodeError):
            continue
        out.append({k: r[k] for k in ("id", "type", "trust", "title", "scope")}
                   | {"excerpt": one_line(untitled(body)[1], EXCERPT)})
    return out


def plan(root: Path, answer, today: str) -> dict:
    mem = mem_dir(root)
    mem_rel = mem.relative_to(root).as_posix()
    ins = mem / "insights"
    records = {r["id"]: r for r in live(root)}
    groups = answer.get("merges") if isinstance(answer, dict) else None
    if not isinstance(groups, list):
        return {"merges": [], "refused": [{"group": None, "reason": "answer has no merges list"}], "writes": {}}
    status = git_status(root, f"{mem_rel}/insights")
    if status is None and (root / ".git").exists():
        return {"merges": [], "refused": [{"group": None, "reason": "git status failed"}], "writes": {}}
    dirty = {path for _, path in status or []}
    idx = mem / "MEMORY.md"
    index = idx.read_text(encoding="utf-8") if idx.is_file() else ""
    wiki = wiki_links(root)
    seen: dict = {}
    for g in groups:
        if isinstance(g, dict):
            for i in [g.get("survivor")] + (g.get("merged") if isinstance(g.get("merged"), list) else []):
                seen[str(i)] = seen.get(str(i), 0) + 1
    merges, refused, writes = [], [], {}
    for g in groups:
        if not isinstance(g, dict):
            refused.append({"group": None, "reason": "not an object"})
            continue
        sid, merged = str(g.get("survivor") or ""), g.get("merged")
        merged = [str(m) for m in merged] if isinstance(merged, list) else []
        label = {"survivor": sid, "merged": merged}

        def no(reason: str) -> None:
            refused.append({"group": label, "reason": reason})

        ids = [sid] + merged
        if not merged:
            no("no merged memory")
        elif len(merged) > MAX_GROUP:
            no(f"more than {MAX_GROUP} merged memories")
        elif any(i not in records for i in ids):
            no("not a live memory: " + ", ".join(i for i in ids if i not in records))
        elif len(set(ids)) != len(ids) or any(seen.get(i, 0) > 1 for i in ids):
            no("a memory appears twice or in two groups")
        elif len({records[i]["type"] for i in ids}) > 1:
            no("different types")
        elif len({records[i]["trust"] for i in ids}) > 1:
            no("different trust labels")
        elif len(merges) >= MAX_MERGES:
            no(f"over the cap of {MAX_MERGES} merges per run")
        else:
            reason = check_files(root, ins, sid, merged, dirty, index, wiki)
            if reason:
                no(reason)
            else:
                try:
                    w = build(root, ins, sid, merged, today)
                except (BrainError, OSError, UnicodeDecodeError) as exc:
                    no(f"cannot build: {exc}")
                    continue
                if isinstance(w, str):
                    no(w)
                    continue
                writes.update(w)
                merges.append(label | {"reason": one_line(g.get("reason"), 200)})
    return {"merges": merges, "refused": refused, "writes": writes}


def check_files(root: Path, ins: Path, sid: str, merged: list, dirty: set, index: str, wiki: str) -> str:
    labels = set()
    for i in [sid] + merged:
        p = ins / f"{i}.md"
        rel = p.relative_to(root).as_posix()
        if p.is_symlink() or not p.is_file():
            return f"{i}: not a plain file"
        if rel in dirty:
            return f"{i}: uncommitted changes (a session's work)"
        try:
            fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        except (BrainError, OSError, UnicodeDecodeError):
            return f"{i}: unreadable front matter"
        labels.add(str((fm or {}).get("sensitivity") or "internal"))
    if len(labels) > 1:  # private text never lands under an internal label
        return "different sensitivity labels"
    for i in merged:
        if f"(insights/{i}.md)" in index:
            return f"{i}: linked from MEMORY.md"
        if f"insights/{i}.md" in wiki:
            return f"{i}: linked from a wiki page"
    return ""


def build(root: Path, ins: Path, sid: str, merged: list, today: str):
    """{path: new text} for the group, or a refusal reason (text check, front matter read-back)."""
    s_text = (ins / f"{sid}.md").read_text(encoding="utf-8")
    s_head, s_body = split(s_text)
    s_fm, _ = parse_frontmatter(s_text)
    s_scope = " ".join(str((s_fm or {}).get("scope") or "").split())
    parts, originals, writes = [s_body.rstrip("\n")], [], {}
    for mid in merged:
        m_text = (ins / f"{mid}.md").read_text(encoding="utf-8")
        m_head, m_body = split(m_text)
        m_fm, _ = parse_frontmatter(m_text)
        title, rest = untitled(m_body)
        scope = " ".join(str((m_fm or {}).get("scope") or "").split())
        when = f"When it applies: {scope}\n\n" if scope and scope != s_scope else ""  # its trigger is kept too
        parts.append(f"## Merged from {mid} ({today})" + (f": {title}" if title else "") + "\n\n" + when + rest)
        originals.append((m_body, title))
        head = set_field(set_field(m_head, "status", "superseded"), "superseded_by", sid)
        writes[ins / f"{mid}.md"] = (head + m_body, m_fm)
    sup = as_list((s_fm or {}).get("supersedes"))
    sup += [m for m in merged if m not in sup]
    new = set_field(s_head, "supersedes", "[" + ", ".join(sup) + "]") + "\n\n".join(parts) + "\n"
    # Text check against the files as read, not the pieces built from them: the survivor's body
    # whole, and every non-blank line of each merged body (its H1 lives on in the section heading).
    lost = s_body.strip("\n") not in new
    for body, title in originals:
        lost = lost or (bool(title) and f": {title}\n" not in new)
        lost = lost or any(ln.strip() and ln not in new and ln != f"# {title}" for ln in body.split("\n"))
    if lost:
        return "text check failed: a statement would not survive verbatim"
    fm, _ = parse_frontmatter(new)
    if as_list((fm or {}).get("supersedes")) != sup or {k: v for k, v in (fm or {}).items() if k != "supersedes"} \
            != {k: v for k, v in (s_fm or {}).items() if k != "supersedes"}:
        return "survivor front matter would not read back"
    out = {}
    for p, (text, old) in writes.items():
        fm, _ = parse_frontmatter(text)
        kept = {k: v for k, v in (fm or {}).items() if k not in ("status", "superseded_by")}
        if (fm or {}).get("status") != "superseded" or (fm or {}).get("superseded_by") != sid \
                or kept != {k: v for k, v in (old or {}).items() if k not in ("status", "superseded_by")}:
            return f"{p.stem}: front matter would not read back"
        out[p] = text
    out[ins / f"{sid}.md"] = new
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--today", default=dt.date.today().isoformat())
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("facts")
    mp = sub.add_parser("merge")
    mp.add_argument("--from", dest="src", required=True)
    mp.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        if a.cmd == "facts":
            print(json.dumps(facts(root), indent=1, ensure_ascii=False))
            return 0
        try:
            answer = json.loads(Path(a.src).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": f"answer unreadable: {exc}"}))
            return 2
        res = plan(root, answer, a.today)
        written = []
        if a.apply:  # survivors first: a write that fails later leaves a statement twice, never nowhere
            order = sorted(res["writes"], key=lambda p: not any(p.stem == m["survivor"] for m in res["merges"]))
            for p in order:
                atomic_write(p, res["writes"][p])
                written.append(p.relative_to(root).as_posix())
    except (BrainError, OSError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    print(json.dumps({"ok": True, "applied": a.apply, "merges": res["merges"], "refused": res["refused"],
                      "paths": sorted(written) if a.apply else sorted(p.relative_to(root).as_posix()
                                                                     for p in res["writes"])},
                     indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
