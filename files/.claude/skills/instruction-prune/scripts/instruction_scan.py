#!/usr/bin/env python3
"""Read-only scan of the instructions a session always loads (instruction-prune, learn-057).

Measures what every session pays for before the first prompt and lists suspect
lines, never verdicts ({{OWNER}}, 2026-10-22: "la gestione del CLAUDE.md è
fondamentale"). Writes nothing.

Always loaded (counted):
  CLAUDE.md, CLAUDE.local.md, .claude/CLAUDE.md and their @imports (depth 5)
  .claude/rules/**/*.md without `paths:` frontmatter
  memory/MEMORY.md and memory/working.md (a brain's session-start hook)
  skill listing: each skill's `description` and `when_to_use`
  ~/.claude/CLAUDE.md only with --global
Conditional (listed, not counted): rules with `paths:`.

Suspects:
  dead_ref    a backticked path or markdown link that exists nowhere (unfollowable)
  duplicate   the same normalized line (>= 40 chars) in two loaded places
  long_file   a file above the line budget (official guidance: under 200 lines)
  over_budget always-loaded bytes above the budget
Budget: 200 lines / 25000 bytes, hard caps; `context_budget` in .brain/config.md may only tighten them.

Usage:
  instruction_scan.py [--root DIR] [--global] [--top 40]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

HOOK_LOADED = ("memory/MEMORY.md", "memory/working.md")
ROOT_FILES = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
IMPORT_RE = re.compile(r"(?:^|\s)@((?:~/|\.{0,2}/)?[\w.\-/]+\.md)\b")
TICK_RE = re.compile(r"`([^`\s]+)`")
LINK_RE = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")
FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)
PATH_SUFFIXES = (".md", ".py", ".json", ".sh", ".txt", ".yaml", ".yml", ".toml", ".js", ".ts")
PLACEHOLDER = re.compile(r"[*<>{}$|]|YYYY|NNN|\.\.\.|…|^-|=")
DIRECTIVE_RE = re.compile(
    r"\b(always|never|must|do not|don't|only|prefer|avoid|use|sempre|mai|non|solo)\b", re.I)
ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
CODE_FENCE = re.compile(r"^\s*(```|~~~)")


def find_root(start: Path) -> Path:
    for d in (start, *start.parents):
        if any((d / f).is_file() for f in ("CLAUDE.md", "AGENTS.md")):
            return d
    return start


def read(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def budget(root: Path) -> dict:
    out = {"file_max_lines": 200, "total_max_bytes": 25000, "source": "default"}
    text = read(root / ".brain" / "config.md") or ""
    m = re.search(r'"context_budget"\s*:\s*\{([^}]*)\}', text)
    if m:
        for key in ("file_max_lines", "total_max_bytes"):
            k = re.search(rf'"{key}"\s*:\s*(\d+)', m.group(1))
            if k:  # hard caps (2026-12-06): a config may tighten them, never loosen them (brain_lint errors)
                out[key] = min(int(k.group(1)), out[key]) or out[key]
        out["source"] = ".brain/config.md context_budget"
    return out


def prose_lines(text: str):
    """(line number, line) outside code fences."""
    fenced = False
    for n, line in enumerate(text.splitlines(), 1):
        if CODE_FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            yield n, line


def imports(path: Path, text: str) -> list:
    out = []
    for _, line in prose_lines(text):
        for m in IMPORT_RE.finditer(line):
            ref = m.group(1)
            out.append(Path(os.path.expanduser(ref)) if ref.startswith("~")
                       else (path.parent / ref).resolve())
    return out


def collect(root: Path, use_global: bool) -> tuple:
    """Always-loaded files (path, origin) and conditional rules."""
    seen, loaded, conditional = set(), [], []

    def add(p: Path, origin: str, depth: int = 0):
        p = p.resolve() if not str(p).startswith("~") else Path(os.path.expanduser(str(p)))
        if p in seen or depth > 5:
            return
        text = read(p)
        if text is None:
            return
        seen.add(p)
        loaded.append((p, origin, text))
        for q in imports(p, text):
            add(q, f"import from {rel(root, p)}", depth + 1)

    if use_global:
        add(Path.home() / ".claude" / "CLAUDE.md", "user")
    for f in ROOT_FILES:
        if (root / f).is_file():
            add(root / f, "project")
    rules = root / ".claude" / "rules"
    for p in sorted(rules.rglob("*.md")) if rules.is_dir() else []:
        fm = FM_RE.match(read(p) or "")
        if fm and re.search(r"^paths\s*:", fm.group(1), re.M):
            conditional.append(rel(root, p))
        else:
            add(p, "rule")
    for f in HOOK_LOADED:
        if (root / f).is_file():
            add(root / f, "session-start hook")
    return loaded, conditional


def skill_listing(root: Path) -> dict:
    count, size = 0, 0
    for p in sorted((root / ".claude" / "skills").glob("*/SKILL.md")):
        fm = FM_RE.match(read(p) or "")
        if not fm:
            continue
        count += 1
        for key in ("description", "when_to_use"):
            m = re.search(rf"^{key}\s*:\s*(.+)$", fm.group(1), re.M)
            if m:
                size += len(m.group(1).encode("utf-8"))
    return {"skills": count, "bytes": size}


def rel(root: Path, p: Path) -> str:
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return str(p).replace(str(Path.home()), "~", 1)


def looks_like_path(tok: str, root: Path) -> bool:
    tok = tok.lstrip("@")
    if tok.startswith(("http:", "https:", "mailto:")) or PLACEHOLDER.search(tok):
        return False
    if tok.endswith(PATH_SUFFIXES) or tok.endswith("/"):
        return True
    # "publish/send", "owner/repo": a path only when its first part is a real folder
    head = tok.split("/")[0]
    return "/" in tok and head not in ("", "~") and (root / head).is_dir()


def exists(tok: str, root: Path, base: Path) -> bool:
    t = tok.lstrip("@").rstrip("/").split("::")[0]
    if t.startswith("~"):
        p = Path(os.path.expanduser(t))  # an unknown ~user stays as written (rb-176)
        try:
            return p.exists()
        except OSError:
            return True  # unreadable is not dead
    # sibling repos (init-prompt/...) and skill-relative paths (llm-wiki/SKILL.md)
    cands = [root / t, base / t, root.parent / t, root / ".claude" / "skills" / t]
    if "/" not in t:  # a bare file name: anywhere in the tree counts
        return any(c.exists() for c in cands) or any(root.rglob(t))
    return any(c.exists() for c in cands)


def normalize(line: str) -> str:
    s = ITEM_RE.sub("", line).lower()
    s = re.sub(r"[`*_>#]", "", s)
    return re.sub(r"\s+", " ", s).strip(" .;:")


def scan(root: Path, use_global: bool, top: int) -> dict:
    b = budget(root)
    loaded, conditional = collect(root, use_global)
    files, suspects, owners = [], [], {}
    total = 0
    for p, origin, text in loaded:
        name = rel(root, p)
        size = len(text.encode("utf-8"))
        nlines = text.count("\n")
        total += size
        items = directives = 0
        for n, line in prose_lines(text):
            if ITEM_RE.match(line):
                items += 1
            if DIRECTIVE_RE.search(line):
                directives += 1
            refs = TICK_RE.findall(line) + LINK_RE.findall(line)
            for tok in refs:
                if looks_like_path(tok, root) and not exists(tok, root, p.parent):
                    suspects.append({"kind": "dead_ref", "file": name, "line": n, "text": tok})
            key = normalize(line)
            if len(key) >= 40:
                owners.setdefault(key, []).append((name, n))
        files.append({"file": name, "origin": origin, "lines": nlines, "bytes": size,
                      "tokens_est": round(size / 4), "items": items, "directive_lines": directives})
        if nlines > b["file_max_lines"]:
            suspects.append({"kind": "long_file", "file": name, "line": 0,
                             "text": f"{nlines} lines > {b['file_max_lines']}"})
    for key, where in owners.items():
        if len(where) > 1:
            (f, n) = where[1]
            suspects.append({"kind": "duplicate", "file": f, "line": n,
                             "text": f"also at {where[0][0]}:{where[0][1]}: {key[:80]}"})
    if total > b["total_max_bytes"]:
        suspects.insert(0, {"kind": "over_budget", "file": "*", "line": 0,
                            "text": f"{total} bytes > {b['total_max_bytes']}"})
    files.sort(key=lambda f: -f["bytes"])
    return {
        "ok": True,
        "root": str(root),
        "budget": b,
        "total_bytes": total,
        "total_tokens_est": round(total / 4),
        "skill_listing": skill_listing(root),
        "files": files,
        "conditional_rules": conditional,
        "suspects": suspects[:top],
        "suspects_total": len(suspects),
        "note": "signals, not verdicts: a dead_ref may be a file created at run time; "
                "a duplicate may be deliberate. Check each line before proposing a destiny.",
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    ap.add_argument("--global", dest="use_global", action="store_true")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else find_root(Path.cwd().resolve())
    print(json.dumps(scan(root, a.use_global, a.top), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
