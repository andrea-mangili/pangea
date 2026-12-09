#!/usr/bin/env python3
"""Drift checks for a brain (read-only, stdlib only; migration 0062).

What the other lints did not catch (news-digest 2026-11-09: a public
dependency-free health script, a reader's check dates):

1. duplicate lines: the same non-trivial line twice in one instruction,
   memory or wiki file (a rule pasted twice drifts apart when one copy is fixed);
2. oversized markdown: text files past a size where they stop being read whole
   (SKILL.md over 500 lines, Anthropic's skill-authoring guidance);
3. unregistered components: a skill or agent missing from
   `.brain/capability-map.md`, a script named in a SKILL.md that does not exist;
4. check dates: a rule that describes a state (a path, a command, a version)
   carries `(checked YYYY-MM-DD)`; past 90 days it is due for a read-only
   re-check (instruction-prune skill § Check dates). A malformed or future
   date is also reported;
5. project state: a project folder with any of map.md, latest.md, history.md
   has all three, and latest.md stays within 15 non-empty lines.

All findings are warnings. Usage: drift_lint.py [--root PATH] [--today YYYY-MM-DD] [--json]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

MIN_DUP_CHARS = 40
CHECK_MAX_DAYS = 90
# (glob, unit, limit): lines or chars; limits from the largest files of the
# reference brain on 2026-11-09 with headroom (wiki 15.4k chars, insight 3.6k,
# SKILL.md 353 lines, agent 91 lines).
SIZE_LIMITS = [
    (".claude/skills/*/SKILL.md", "lines", 500),
    (".claude/agents/*.md", "lines", 300),
    (".claude/rules/**/*.md", "lines", 200),
    ("wiki/**/*.md", "chars", 25000),
    ("memory/insights/*.md", "chars", 6000),
]
DUP_GLOBS = ["AGENTS.md", "CLAUDE.md", ".claude/rules/**/*.md", ".claude/skills/*/SKILL.md",
             ".claude/agents/*.md", "memory/MEMORY.md", "memory/working.md", "memory/insights/*.md",
             "wiki/**/*.md"]
DUP_SKIP_NAMES = {"index.md", "log.md"}
CHECK_GLOBS = ["AGENTS.md", "CLAUDE.md", ".claude/rules/**/*.md", ".claude/skills/*/SKILL.md"]
CHECKED_RE = re.compile(r"\(checked ([^)]*)\)")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
SCRIPT_REF_RE = re.compile(r"(~/)?(?:\.claude/skills/([\w-]+)/)?scripts/([\w.-]+\.py)")
TABLE_SEP_RE = re.compile(r"^\|?[\s:|-]+\|?$")


def _files(root: Path, globs) -> list:
    seen, out = set(), []
    for g in globs:
        for p in sorted(root.glob(g)):
            if p.is_file() and p not in seen:
                seen.add(p)
                out.append(p)
    return out


def _body_lines(text: str):
    """(line number, line) outside frontmatter and fenced code blocks."""
    lines = text.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start = i + 1
                break
    fence = False
    for i in range(start, len(lines)):
        s = lines[i].strip()
        if s.startswith("```") or s.startswith("~~~"):
            fence = not fence
            continue
        if not fence:
            yield i + 1, lines[i]


def duplicate_findings(root: Path) -> list:
    out = []
    for p in _files(root, DUP_GLOBS):
        if p.name in DUP_SKIP_NAMES:
            continue
        seen: dict = {}
        for n, line in _body_lines(p.read_text(encoding="utf-8", errors="replace")):
            s = " ".join(line.split())
            if len(s) < MIN_DUP_CHARS or TABLE_SEP_RE.match(s):
                continue
            seen.setdefault(s, []).append(n)
        rel = p.relative_to(root).as_posix()
        for s, ns in seen.items():
            if len(ns) > 1:
                out.append(f"drift: {rel}: line repeated {len(ns)} times (lines {', '.join(map(str, ns))}): "
                           f"{s[:60]}")
    return out


def size_findings(root: Path) -> list:
    out = []
    for g, unit, limit in SIZE_LIMITS:
        for p in _files(root, [g]):
            if p.name in DUP_SKIP_NAMES:
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            size = text.count("\n") if unit == "lines" else len(text)
            if size > limit:
                out.append(f"drift: {p.relative_to(root).as_posix()}: {size} {unit}, above {limit} "
                           "(split it or move detail to references/)")
    return out


def registry_findings(root: Path) -> list:
    out = []
    cmap = root / ".brain/capability-map.md"
    text = cmap.read_text(encoding="utf-8") if cmap.is_file() else ""
    skills_dir = root / ".claude/skills"
    skill_names = sorted(p.name for p in skills_dir.iterdir() if (p / "SKILL.md").is_file()) \
        if skills_dir.is_dir() else []
    if text:
        for name in skill_names:
            if not re.search(rf"(?<!\w){re.escape(name)}(?![\w-])", text):  # cap-<name> counts
                out.append(f"drift: skill {name} not registered in .brain/capability-map.md")
        for p in sorted((root / ".claude/agents").glob("*.md")):
            if not re.search(rf"(?<!\w){re.escape(p.stem)}(?![\w-])", text):
                out.append(f"drift: agent {p.stem} not registered in .brain/capability-map.md")
    for name in skill_names:
        sk = skills_dir / name / "SKILL.md"
        missing = set()
        for m in SCRIPT_REF_RE.finditer(sk.read_text(encoding="utf-8", errors="replace")):
            if m.group(1):  # ~/... : a global skill, outside the brain
                continue
            owner, script = m.group(2), m.group(3)
            if owner:
                ok = (skills_dir / owner / "scripts" / script).is_file()
            else:
                ok = (skills_dir / name / "scripts" / script).is_file() or any(
                    (skills_dir / s / "scripts" / script).is_file() for s in skill_names)
            if not ok:
                missing.add(m.group(0))
        out += [f"drift: .claude/skills/{name}/SKILL.md names a missing script {ref}" for ref in sorted(missing)]
    return out


def check_date_findings(root: Path, today: dt.date) -> list:
    out = []
    for p in _files(root, CHECK_GLOBS):
        rel = p.relative_to(root).as_posix()
        for n, line in _body_lines(p.read_text(encoding="utf-8", errors="replace")):
            for m in CHECKED_RE.finditer(INLINE_CODE_RE.sub("", line)):  # `(checked X)` is an example
                raw = m.group(1).strip()
                try:
                    if not DATE_RE.match(raw):
                        raise ValueError
                    d = dt.date.fromisoformat(raw)
                except ValueError:
                    out.append(f"drift: {rel}:{n}: check date {raw!r} is not YYYY-MM-DD")
                    continue
                age = (today - d).days
                if age < 0:
                    out.append(f"drift: {rel}:{n}: check date {raw} is in the future")
                elif age > CHECK_MAX_DAYS:
                    out.append(f"drift: {rel}:{n}: rule checked {age} days ago ({raw}), due for a read-only "
                               "re-check (instruction-prune § Check dates)")
    return out


PROJECT_STATE = ("map.md", "latest.md", "history.md")
LATEST_MAX_LINES = 15


def project_state_findings(root: Path) -> list:
    """5. project state (Pangea plan item 29 G4): a project
    folder under projects/ that keeps its state has all three files of projects/project-template/,
    and its latest.md (rewritten, never appended) stays within 15 non-empty lines."""
    base = root / "projects"
    if not base.is_dir() or base.is_symlink():
        return []
    out, dirs = [], set()
    # one walk; dot-folders (nested .git), node_modules and symlinked folders are skipped
    for here, subdirs, files in os.walk(base, onerror=lambda e: None):
        subdirs[:] = [s for s in subdirs if not s.startswith(".") and s != "node_modules"
                      and not os.path.islink(os.path.join(here, s))]
        if any(f in PROJECT_STATE and not os.path.islink(os.path.join(here, f)) for f in files):
            dirs.add(Path(here))
    for d in sorted(dirs):
        rel = d.relative_to(root).as_posix()
        missing = [n for n in PROJECT_STATE if not (d / n).is_file()]
        if missing:
            out.append(f"drift: {rel}/: project state without {', '.join(missing)} "
                       "(copy from projects/project-template/)")
        latest = d / "latest.md"
        if latest.is_file() and not latest.is_symlink():
            n = sum(1 for ln in latest.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
            if n > LATEST_MAX_LINES:
                out.append(f"drift: {rel}/latest.md: {n} lines, above {LATEST_MAX_LINES} "
                           "(rewrite it: last point, next step, blockers; history goes to history.md)")
    return out


def lint(root: Path, today: dt.date) -> list:
    return (duplicate_findings(root) + size_findings(root) + registry_findings(root)
            + check_date_findings(root, today) + project_state_findings(root))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--today")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    w = lint(Path(a.root).resolve(), today)
    if a.json:
        print(json.dumps({"warnings": w}, indent=2, ensure_ascii=False))
    else:
        print(f"drift_lint: {len(w)} warnings")
        for x in w:
            print("WARN   ", x)
    return 0


if __name__ == "__main__":
    sys.exit(main())
