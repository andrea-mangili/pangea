#!/usr/bin/env python3
"""Reorganise a brain into the LLM Wiki layout: wiki/<project>/, wiki/shared/, one index, one log.

Usage:
  reorganise.py propose --origin ORIGIN.json [--root PATH] [--out PLAN.json]
  reorganise.py apply PLAN.json [--root PATH] [--dry-run] [--today YYYY-MM-DD]

Pangea 0.3.64 item 7 (study `pangea-0364-item7-reorganise-study.md`). A brain merged from
several brains keeps every file where its source had it; this step groups them by project.

ORIGIN.json: {"names": {"<source>": "<project>", ...}, "files": {"<path>": "<source>", ...}}:
where each file came from (migrate writes it from its plan) and the short project name of
each source. `propose` prints a plan, data only:

- a wiki folder or root page goes to wiki/<project>/ of the source most of its files came
  from; files of another source inside it move first, to their own project; a folder linked
  from pages of two or more projects goes to wiki/shared/ instead;
- projects/<source>/ becomes projects/<project>/; a project folder or a root folder or
  root .md file of one source goes under projects/<project>/; a root folder fed by several
  sources stays, listed under `review`;
- raw/, journal/, memory/, archive/ and the kernel files never move.

`apply` runs the moves through brain_move (links rewritten, ids kept, every move in
.brain/moves.md), turns each `## From <source>` block of wiki/index.md into one
`## <project>` section, and merges each source's old wiki log into wiki/log.md, entries
tagged with the project and sorted by date (the old logs stay as history). Then (D6) it adds
one `.brain/schema.md` § Folder registry row per wiki/<folder>/ not listed yet and sets
`wiki_lint.scope_rules` in `.brain/config.md` to the strictest value (strict, folders,
kernel-only) that adds no wiki_lint error, measured in memory first. It never commits.
Standalone (stdlib + brain_move beside it).
"""
from __future__ import annotations

import argparse
import functools
import datetime as dt
import importlib.util
import json
import os
import posixpath
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT_ROOT = {".brain", ".claude", ".git", ".github", ".gitignore", ".mcp.json", "AGENTS.md", "CLAUDE.md",
            "README.md", "archive", "inbox", "journal", "memory", "projects", "raw", "wiki"}
WIKI_FIXED = {"wiki/index.md", "wiki/log.md"}
WIKILINK = re.compile(r"\[\[([^\]|#]+)")
ID_LINE = re.compile(r"^id:\s*['\"]?([^'\"\n]+?)['\"]?\s*$", re.M)
LOG_ENTRY = re.compile(r"^## \[(\d{4}-\d{2}-\d{2})\] ([^|\n]*?)\s*\|\s*(.*)$")
FROM_HEAD = re.compile(r"^## From (.+?)\s*$")
MERGED_MARK = "Entries tagged `<project>:` come from the merged brains"


@functools.lru_cache(maxsize=1)
def load_brain_move():
    spec = importlib.util.spec_from_file_location("brain_move", HERE / "brain_move.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def top_of(rel: str, base: str) -> str:
    """The first path part below base: `wiki/sps/x.md` -> `wiki/sps`."""
    rest = rel[len(base) + 1:]
    return f"{base}/{rest.split('/', 1)[0]}"


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def page_links(root: Path, rel: str, ids: dict) -> set:
    bm = load_brain_move()  # the same link forms brain_move re-aims: title, <angle>, reference definitions
    try:  # unsandboxed: read through no link and never a hard link (review round 4)
        text = bm.safe_read(root, rel)
    except (OSError, UnicodeError):
        return set()
    out = set()
    for s, e in bm._link_spans(text):
        link = text[s:e]
        link = (link[1:-1] if link.startswith("<") and link.endswith(">") else link).split("#", 1)[0]
        if not link or re.match(r"^[A-Za-z][\w+.-]*:", link) or link.startswith("/"):
            continue
        out.add(posixpath.normpath(posixpath.join(posixpath.dirname(rel), link)))
    out.update(ids[i.strip()] for i in WIKILINK.findall(text) if i.strip() in ids)
    return out


def page_ids(root: Path, pages: list) -> dict:
    ids = {}
    bm = load_brain_move()
    for rel in pages:
        if not rel.endswith(".md"):
            continue
        try:  # unsandboxed: read through no link and never a hard link (review round 4)
            head = bm.safe_read(root, rel)[:2000]
        except (OSError, UnicodeError):
            continue
        m = ID_LINE.search(head.split("\n---", 1)[0]) if head.startswith("---") else None
        if m:
            ids[m.group(1)] = rel
    return ids


def propose(root: Path, origin: dict) -> dict:
    names, files = origin.get("names") or {}, origin.get("files") or {}
    projects = set(names.values())
    if len(projects) != len(names):
        return {"ok": False, "error": "two sources share one project name: " + json.dumps(names)}
    bm = load_brain_move()
    listed = [r for r in bm.on_disk_files(root) if r.split("/", 1)[0] != ".git"]
    ns_of = {rel: names[src] for rel, src in files.items() if src in names}
    moves, review = [], []

    # wiki: one owner project per top entry, minority files first, shared by links
    wiki = [r for r in listed if r.startswith("wiki/") and r not in WIKI_FIXED]
    ids = page_ids(root, wiki)
    tops = {}
    for rel in wiki:
        tops.setdefault(top_of(rel, "wiki"), []).append(rel)
    linked_from = {}
    for rel in wiki:
        if rel in ns_of and rel.endswith(".md"):
            for target in page_links(root, rel, ids):
                if target.startswith("wiki/") and target not in WIKI_FIXED:
                    linked_from.setdefault(top_of(target, "wiki"), set()).add(ns_of[rel])
    for top in sorted(tops):
        name = top.split("/", 1)[1]
        if name in projects or name == "shared":
            continue
        counts = Counter(ns_of[r] for r in tops[top] if r in ns_of)
        if not counts:
            continue
        owner = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        shared = len(linked_from.get(top, set()) | {owner}) >= 2
        dst = f"wiki/shared/{name}" if shared else f"wiki/{owner}/{name}"
        minority = [[rel, f"wiki/{ns_of[rel]}/{rel[len('wiki/'):]}"] for rel in tops[top]
                    if rel in ns_of and ns_of[rel] != owner]
        # a target already on disk or already planned would be refused by apply: the whole entry
        # goes to review instead, so the plan stays applicable
        hit = [t for _, t in minority + [[top, dst]] if (root / t).exists() or any(_overlap(t, m[1]) for m in moves)]
        if hit:
            review.append(f"{top}: {', '.join(hit)} already taken; move by hand")
            continue
        moves += minority + [[top, dst]]

    # work folders: projects/<source> renamed, single-source folders under projects/<project>/
    taken = {m[1] for m in moves}
    for src, ns in sorted(names.items()):
        if src != ns and (root / "projects" / src).is_dir():
            if (root / "projects" / ns).exists():
                review.append(f"projects/{src}: projects/{ns} already exists; move by hand")
            else:
                moves.append([f"projects/{src}", f"projects/{ns}"])
                taken.add(f"projects/{ns}")
    renamed = {f"projects/{s}" for s in names}
    for base in ("projects", ""):
        group = {}
        for rel in listed:
            if base:
                if not rel.startswith("projects/") or rel.count("/") < 1:
                    continue
                top = top_of(rel, "projects")
                if top in renamed or top.split("/", 1)[1] in projects:
                    continue
            else:
                first = rel.split("/", 1)[0]
                if first in KIT_ROOT or first.startswith(".") or ("/" not in rel and not rel.endswith(".md")):
                    continue
                top = first
            group.setdefault(top, []).append(rel)
        for top, rels in sorted(group.items()):
            srcs = {ns_of[r] for r in rels if r in ns_of}
            if len(srcs) == 1:
                ns = srcs.pop()
                dst = f"projects/{ns}/{top.rsplit('/', 1)[-1]}"
                if dst in taken or (root / dst).exists():
                    review.append(f"{top}: {dst} is taken; move by hand")
                    continue
                moves.append([top, dst])
                taken.add(dst)
            elif len(srcs) > 1:
                review.append(f"{top}: files from {', '.join(sorted(srcs))}; split by hand")
    return {"ok": True, "names": names, "moves": moves, "review": review,
            "logs": {ns: f"projects/{ns}/brain/wiki/log.md" for ns in sorted(projects)}}


def merged_index(text: str, names: dict) -> str:
    """`## From <source>` -> `## <project>`, the block's own headings one level down. migrate
    appends the From blocks at the end of the index and a block may hold `##` sections, so a
    block runs to the next From heading or a `# ` title; fenced code is never touched."""
    out, inside, fence = [], False, None
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\n")
        f = re.match(r"^ {0,3}(`{3,}|~{3,})", bare)
        if fence:
            if f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence):
                fence = None
            out.append(line)
            continue
        if f:
            fence = f.group(1)
            out.append(line)
            continue
        m = FROM_HEAD.match(bare)
        if m:  # a block of a source not in the plan ends the one before, unchanged
            inside = m.group(1) in names
            out.append(f"## {names[m.group(1)]}\n" if inside else line)
            continue
        if re.match(r"^# ", line):
            inside = False
        elif inside and re.match(r"^#{2,5} ", line):
            line = "#" + line
        out.append(line)
    return "".join(out)


def split_log(text: str) -> tuple:
    """(preamble, [(date, entry text)]): entries start at `## [YYYY-MM-DD]`."""
    pre, entries, cur = [], [], None
    for line in text.splitlines(keepends=True):
        m = LOG_ENTRY.match(line.rstrip("\n"))
        if m:
            cur = [m.group(1), line]
            entries.append(cur)
        elif cur:
            cur[1] += line
        else:
            pre.append(line)
    return "".join(pre), [(d, t) for d, t in entries]


def tagged(entry: str, ns: str) -> str:
    first, _, rest = entry.partition("\n")
    m = LOG_ENTRY.match(first)
    return f"## [{m.group(1)}] {m.group(2)} | {ns}: {m.group(3)}\n" + rest


def merged_log(new: str, olds: dict, today: str) -> str:
    if MERGED_MARK in new:
        return new
    pre, entries = split_log(new)
    for ns, text in sorted(olds.items()):
        entries += [(d, tagged(t, ns)) for d, t in split_log(text)[1]]
    entries = [(d, t if t.endswith("\n") else t + "\n") for d, t in entries]
    entries.sort(key=lambda e: e[0])  # stable: same-day entries keep their order
    note = (f"{MERGED_MARK} ({today}), copied verbatim from each project's old log, which stays as "
            "history under `projects/<project>/brain/wiki/log.md`.\n\n")
    return pre.rstrip("\n") + "\n\n" + note + "\n".join(t.rstrip("\n") + "\n" for _, t in entries)


SCHEMA = ".brain/schema.md"
CONFIG = ".brain/config.md"
CONFIG_BLOCK = re.compile(r"```json brain-config[ \t]*\n(.*?)\n```", re.S)
REGISTRY_HEAD = re.compile(r"^## Folder registry\s*$", re.M)
REGISTRY_TABLE = "| Path | Zone | Holds | Status |\n|---|---|---|---|\n"
MODES = ("strict", "folders", "kernel-only")  # strictest first
LINT_NAMES = ("lint", "folder_registry", "scope_rules_mode", "load_config", "REGISTRY_WIKI_ROW", "REGISTRY_TOPIC")
DOMAIN = re.compile(r"^[a-z0-9-]+$")  # what wiki_lint's REGISTRY_WIKI_ROW reads as a domain
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")  # source brains and topic folders in the schema


def load_wiki_lint(root: Path):
    """The brain's own wiki_lint (it reads its config and schema helpers beside it), else None."""
    for p in (root / ".claude/skills/llm-wiki/scripts/wiki_lint.py", HERE.parent.parent / "llm-wiki/scripts/wiki_lint.py"):
        if p.is_file():
            spec = importlib.util.spec_from_file_location(f"wiki_lint_{abs(hash(str(p)))}", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if all(hasattr(mod, n) for n in LINT_NAMES):  # an older wiki_lint cannot measure: try the next
                return mod
    return None


def registry_rows(root: Path, names: dict, known: set, today: str) -> list:
    """(domain, row) for each wiki/<folder>/ the schema does not list yet: projects first, then shared."""
    sources = {}
    for src, ns in names.items():
        # plan text lands in .brain/schema.md, a policy file: plain names only (review 0.3.64 round 2)
        if isinstance(src, str) and SAFE_NAME.match(src):
            sources.setdefault(ns, []).append(src)
    wiki = root / "wiki"
    tops = sorted(p.name for p in wiki.iterdir() if p.is_dir() and not p.is_symlink()) if wiki.is_dir() else []
    rows = []
    for d in tops:
        if d in known or not DOMAIN.match(d):
            continue
        topics = sorted(p.name for p in (wiki / d).iterdir()
                        if p.is_dir() and not p.is_symlink() and SAFE_NAME.match(p.name))
        if d in sources:
            holds = f"project {d}: the wiki of {', '.join(sorted(sources[d]))}"
        elif d == "shared":
            holds = "pages linked from two or more projects"
        else:
            holds = "kept where the merged brains had it (review)"
        if topics:
            holds += "; topics: " + ", ".join(f"`{t}/`" for t in topics)
        rows.append((d, f"| `wiki/{d}/` | knowledge | {holds} | created {today} by reorganise |\n"))
    return rows


def with_rows(text: str, rows: list, today: str) -> str:
    """schema.md with the rows at the end of § Folder registry's table, or a new section at the end."""
    add = "".join(r for _, r in rows)
    m = REGISTRY_HEAD.search(text)
    if not m:
        return (text.rstrip("\n") + "\n\n## Folder registry\n\n"
                f"Written by `reorganise` ({today}): one domain per project of the merged brain, `shared/` for "
                "pages linked from two or more projects. `define-scope` keeps these rows and adds its own.\n\n"
                + REGISTRY_TABLE + add)
    nxt = re.search(r"^## ", text[m.end():], re.M)
    end = m.end() + nxt.start() if nxt else len(text)
    section = text[m.end():end]
    lines = section.splitlines(keepends=True)
    last = max((i for i, ln in enumerate(lines) if ln.startswith("|")), default=None)
    if last is None:
        body = section.rstrip("\n") + "\n\n" + REGISTRY_TABLE + add + ("\n" if nxt else "")
    else:
        if not lines[last].endswith("\n"):
            lines[last] += "\n"
        body = "".join(lines[:last + 1]) + add + "".join(lines[last + 1:])
    return text[:m.end()] + body + text[end:]


def registry_phase(root: Path, names: dict, today: str) -> dict:
    """Item 7 D6: one § Folder registry row per wiki/<project>/ (and shared/), and the strictest
    `wiki_lint.scope_rules` that adds no lint error, measured in memory on the new rows."""
    wl = load_wiki_lint(root)
    schema = root / SCHEMA
    if wl is None or not schema.is_file():
        return {"rows": [], "scope_rules": None, "skipped": "no wiki_lint or no .brain/schema.md"}
    cfg = root / CONFIG
    try:  # the config is checked before anything is measured or written
        ctext = cfg.read_text(encoding="utf-8")
        cm = CONFIG_BLOCK.search(ctext)
        data = json.loads(cm.group(1)) if cm else None
        wl.load_config(root)
    except Exception as exc:  # noqa: BLE001  wiki_lint would read no scope_rules from it either
        return {"rows": [], "scope_rules": None, "skipped": f"{CONFIG} unreadable: {type(exc).__name__}: {exc}"}
    if not isinstance(data, dict):
        return {"rows": [], "scope_rules": None, "skipped": f"{CONFIG}: no brain-config JSON object"}
    text = schema.read_text(encoding="utf-8")
    known = wl.folder_registry(root)
    wiki = root / "wiki"
    # a folder wiki_lint cannot read as a domain gets no row; it is named, since it keeps the rules off
    unlisted = sorted(p.name for p in wiki.iterdir() if p.is_dir() and not p.is_symlink()
                      and not DOMAIN.match(p.name)) if wiki.is_dir() else []
    rows = registry_rows(root, names, set(known), today)
    if not rows:
        return {"rows": [], "scope_rules": None, "unlisted": unlisted,
                "skipped": "every wiki folder is already in the registry"}
    new_text = with_rows(text, rows, today)
    domains = {}
    for line in new_text.splitlines():
        r = wl.REGISTRY_WIKI_ROW.match(line)
        if r:
            domains[r.group(1)] = set(wl.REGISTRY_TOPIC.findall(line))
    day = dt.date.fromisoformat(today)
    base = set(wl.lint(root, day)[0])
    current, _ = wl.scope_rules_mode(root)
    orig = (wl.folder_registry, wl.scope_rules_mode)
    chosen, counts = None, {}
    try:
        wl.folder_registry = lambda _root: {k: set(v) for k, v in domains.items()}
        for mode in MODES:
            wl.scope_rules_mode = lambda _root, m=mode: (m, None)
            new = set(wl.lint(root, day)[0]) - base
            counts[mode] = len(new)
            if not new:
                chosen = mode
                break
    finally:
        wl.folder_registry, wl.scope_rules_mode = orig
    if chosen is None:  # kernel-only can still add errors when the brain had folder rules before
        return {"rows": [], "scope_rules": None, "unlisted": unlisted,
                "skipped": f"every mode adds lint errors {counts}"}
    schema.write_text(new_text, encoding="utf-8")
    wrote_config = False
    if chosen != current:
        wlc = data.get("wiki_lint") if isinstance(data.get("wiki_lint"), dict) else {}
        data["wiki_lint"] = {**wlc, "scope_rules": chosen}
        cfg.write_text(ctext[:cm.start(1)] + json.dumps(data, indent=2, ensure_ascii=False) + ctext[cm.end(1):],
                       encoding="utf-8")
        wrote_config = True
    return {"rows": [d for d, _ in rows], "scope_rules": chosen, "config": wrote_config,
            "new_errors": counts, "unlisted": unlisted}


def _read_plain(bm, root: Path, rel: str):
    """The text of a plain brain file, or None when it is missing, linked or unreadable."""
    try:
        return bm.safe_read(root, rel)
    except (OSError, UnicodeError):
        return None


def apply(root: Path, plan: dict, today: dt.date, dry_run: bool) -> dict:
    bm = load_brain_move()
    res = bm.run_plan(root, plan.get("moves") or [], dry_run, today)
    if not res["ok"] or dry_run:
        return {**res, "index": False, "log": False}
    names = plan.get("names") or {}
    done = {"index": False, "log": False}
    # unsandboxed: the index and the logs are read and written only as plain files, by what was
    # opened, never through a link (review round 4: a read by path after the checks)
    old = _read_plain(bm, root, "wiki/index.md")
    if old is not None:
        new = merged_index(old, names)
        if new != old:
            bm.safe_write(root, "wiki/index.md", new)
            done["index"] = True
    olds = {}
    for ns, rel in (plan.get("logs") or {}).items():
        # unsandboxed: only a Markdown log inside the brain, reached through no link (a key or
        # env file the sandbox hides is never .md)
        if (not isinstance(rel, str) or not rel.endswith(".md") or bm.unsafe_path(root, rel, protected=False)
                or bm.link_problem(root / rel)):
            continue
        text = _read_plain(bm, root, rel)
        if text is not None:
            olds[ns] = text
    old = _read_plain(bm, root, "wiki/log.md") if olds else None
    if old is not None:
        new = merged_log(old, olds, today.isoformat())
        if new != old:
            bm.safe_write(root, "wiki/log.md", new)
            done["log"] = True
    done["registry"] = registry_phase(root, names, today.isoformat())
    return {**res, **done, "review": plan.get("review") or []}


def write_out(out: Path, text: str) -> None:
    """Write --out (an absolute path, resolved once before the check) checked again at the write:
    every folder is opened from `/` without following a symlink (review round 3: a folder swapped
    for a link after the check), and never through a hard link."""
    bm = load_brain_move()
    fd = bm.open_nofollow(Path("/"), [*out.parts[1:]], os.O_WRONLY | os.O_CREAT)
    try:
        bm.plain_fd(fd, f"--out {out}")
        os.ftruncate(fd, 0)
        data = text.encode("utf-8")
        while data:
            data = data[os.write(fd, data):]
    finally:
        os.close(fd)


def out_problem(root: Path, out: Path):
    """--out runs unsandboxed: a new or regular `.json` file, through no symlink, either in the
    system temp folder or inside the brain outside its kernel and governance files."""
    if out.suffix != ".json":
        return f"--out {out}: a plan is a .json file"
    if out.is_symlink() or (out.exists() and (not out.is_file() or out.stat().st_nlink > 1)):
        return f"--out {out}: not a regular file (a link or a hard link)"
    parent = out.parent.resolve()
    try:
        rel = (parent / out.name).relative_to(root.resolve()).as_posix()
    except ValueError:
        rel = None
    if rel is not None:
        why = load_brain_move().unsafe_path(root, rel)
        return f"--out: {why}" if why else None
    tmp = Path(tempfile.gettempdir()).resolve()
    if parent == tmp or tmp in parent.parents:
        return None
    return f"--out {out}: only inside the brain or the temp folder"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("propose")
    p.add_argument("--origin", required=True)
    p.add_argument("--root")
    p.add_argument("--out")
    a_ = sub.add_parser("apply")
    a_.add_argument("plan")
    a_.add_argument("--root")
    a_.add_argument("--dry-run", action="store_true")
    a_.add_argument("--today")
    a = ap.parse_args(argv)
    bm = load_brain_move()
    try:
        root = bm.brain_root(a.root)
    except SystemExit as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    try:
        if a.cmd == "propose":
            out = Path(a.out).parent.resolve() / Path(a.out).name if a.out else None  # resolved once
            bad_out = out and out_problem(root, out)
            if bad_out:
                print(json.dumps({"ok": False, "error": bad_out}))
                return 1
            # read through brain_move: inside the brain or the temp folder, no link (round 5, R10)
            res = propose(root, json.loads(bm.read_input(root, a.origin)))
            if out and res["ok"]:
                write_out(out, json.dumps(res, indent=1, ensure_ascii=False) + "\n")
        else:
            today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
            res = apply(root, json.loads(bm.read_input(root, a.plan)), today, a.dry_run)
    except (OSError, ValueError) as exc:
        res = {"ok": False, "error": str(exc)}
    print(json.dumps(res, indent=1, ensure_ascii=False))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
