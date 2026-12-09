#!/usr/bin/env python3
"""Deterministic lint for raw/ and wiki/ (LLM Wiki layer).

Usage: wiki_lint.py [--root PATH] [--json | --graph] [--today YYYY-MM-DD]
Exit 1 if any error. Reads files only; never modifies anything. --graph prints
the raw sources no page cites and the pages with too few links (catch-up pass).

Kernel invariants always apply. Scope rules (folders, category READMEs, scope
fields, raw/<publisher>/[<category>/]<series>/ records) apply once `.brain/schema.md`
declares a Folder registry with `wiki/<domain>/` rows; before that, only the
kernel invariants are checked. `wiki_lint.scope_rules` in the brain config narrows
them: `folders` (registry and category READMEs only) or `kernel-only` (none).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import BrainError, find_root, load_config, parse_frontmatter, strip_code  # noqa: E402

LIFECYCLE = {"emergent", "validated", "canonical", "deprecated", "archived"}
SENSITIVITY = {"public", "internal", "private", "restricted"}
REQUIRED = ("id", "title", "type", "status", "sources", "created_at", "updated_at",
            "review_due_at", "sensitivity")
RAW_REQUIRED = ("id", "title", "origin", "acquired_at", "classification", "pointer_only")
MD_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
WIKI_LINK = re.compile(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
LOG_ENTRY = re.compile(r"^## \[\d{4}-\d{2}-\d{2}\] [a-z][a-z-]* \| .+$")
# scope rules (.brain/schema.md § Page types, § Scope fields, § Freshness, § Raw source record)
PAGE_TYPES = {"source-summary", "entity", "concept", "practice", "change", "comparison",
              "study", "category", "unassigned"}
ENTITY_KINDS = {"product", "feature", "model", "tool"}
EVIDENCE = ("L0", "L1", "L2", "L3", "L4")
AUTHORITY = ("L1", "L2", "L3", "L4")
VERDICTS = {"adopt", "evaluate", "ignore"}
RAW_STATUS = {"active", "quarantined"}
MIN_PAGE_LINKS = 2  # links to other wiki pages a live page should carry, so the graph is not a star
CATEGORY_REQUIRED = ("id", "title", "type", "status", "updated_at")
SCOPE_RAW_REQUIRED = ("retrieved_at", "authority", "status", "sha256")
FRESHNESS_DAYS = {"entity": 30, "change": 30, "concept": 90, "practice": 90,
                  "comparison": 90, "study": 90}
REGISTRY_WIKI_ROW = re.compile(r"^\|\s*`wiki/([a-z0-9-]+)/[^`]*`\s*\|")
REGISTRY_TOPIC = re.compile(r"`([a-z0-9-]+)/`")
# A source folder's integrity manifest (sha256sum format): no record of its own; its hashes are checked.
MANIFEST = re.compile(r"^(SHA(1|224|256|384|512)SUMS|MD5SUMS|B2SUMS)$")
MANIFEST_LINE = re.compile(r"^([0-9a-fA-F]{32,128}) [ *](.+)$")
MANIFEST_ALGO = {32: "md5", 40: "sha1", 56: "sha224", 64: "sha256", 96: "sha384", 128: "sha512"}


def manifest_errors(p: Path, root: Path) -> list:
    """Hash mismatches between a manifest and the files it lists that are here. A listed file that is
    absent is not an error: a restricted copy may be kept elsewhere."""
    out = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        return [f"{p.relative_to(root).as_posix()}: manifest unreadable ({type(exc).__name__})"]
    for line in lines:
        m = MANIFEST_LINE.match(line.strip())
        if not m:
            continue
        digest, name = m.group(1).lower(), m.group(2).strip()
        algo = "blake2b" if p.name == "B2SUMS" else MANIFEST_ALGO.get(len(digest))
        if not algo or Path(name).is_absolute() or ".." in Path(name).parts:
            continue  # only files inside this folder are checked
        f = p.parent / name
        if not f.is_file() or f.is_symlink():
            continue
        h = hashlib.blake2b(digest_size=len(digest) // 2) if algo == "blake2b" else hashlib.new(algo)
        with f.open("rb") as fh:  # streamed: a listed dataset may be gigabytes
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != digest:
            out.append(f"{p.parent.relative_to(root).as_posix()}/{name}: {algo} differs from {p.name} (raw modified?)")
    return out


def folder_registry(root: Path) -> dict:
    """{domain: {listed topics}} from .brain/schema.md § Folder registry; empty before scope."""
    p = root / ".brain" / "schema.md"
    domains: dict = {}
    if not p.is_file():
        return domains
    for line in p.read_text(encoding="utf-8").splitlines():
        m = REGISTRY_WIKI_ROW.match(line)
        if m:
            domains[m.group(1)] = set(REGISTRY_TOPIC.findall(line))
    return domains


def git_ignored(root: Path, rels) -> set:
    """The paths of `rels` (root-relative) that git ignores: machine-local by design, so absent on a clone
    without the private files (plan 0.3.64 item 25d, work-brain ob-002). Empty when git cannot say."""
    rels = sorted({r for r in rels if r})
    if not rels:
        return set()
    try:
        p = subprocess.run(["git", "-C", str(root), "check-ignore", "--stdin", "-z"], capture_output=True,
                           input=b"\0".join(r.encode("utf-8") for r in rels) + b"\0", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return set()
    if p.returncode not in (0, 1):  # 1: none ignored; 128: not a repository or a fatal error
        return set()
    return {x for x in p.stdout.decode("utf-8", "replace").split("\0") if x}


def as_list(v):
    if v in (None, ""):
        return []
    return v if isinstance(v, list) else [v]


def as_date(v):
    try:
        return dt.date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def meta_path(root: Path, source: str) -> Path:
    """The .meta.md record of a raw/ source path (the record itself for pointer records)."""
    p = root / source
    return p if p.name.endswith(".meta.md") else p.parent / (p.name.rsplit(".", 1)[0] + ".meta.md")


def lint_raw(root: Path, raw: Path, scoped: bool, errors: list, warnings: list) -> dict:
    """Check raw/ items and records; return {rel meta path: frontmatter} of valid records."""
    records, ids, mixed = {}, {}, set()
    for p in sorted(raw.rglob("*")):
        if p.is_dir() or p.name == ".gitkeep":
            continue
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            errors.append(f"{rel}: symlink not allowed in raw/")
            continue
        if scoped and len(Path(rel).parts) not in (4, 5):
            errors.append(f"{rel}: raw item outside raw/<publisher>/[<category>/]<series>/")
        elif scoped and len(Path(rel).parts) == 5:
            holder = Path(rel).parents[1]  # the category folder: series folders only (0069)
            if any(c.is_file() and c.name != ".gitkeep" for c in (root / holder).iterdir()):
                mixed.add(holder.as_posix())
        if p.name.endswith(".meta.md"):
            try:
                fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
            except BrainError as exc:
                errors.append(f"{rel}: invalid frontmatter ({exc})")
                continue
            if not fm:
                errors.append(f"{rel}: missing frontmatter")
                continue
            records[rel] = fm
            for k in RAW_REQUIRED:
                if k not in fm:
                    errors.append(f"{rel}: missing {k}")
            if fm.get("classification") not in SENSITIVITY:
                errors.append(f"{rel}: invalid classification")
            rid = fm.get("id")
            if rid in ids:
                errors.append(f"{rel}: duplicate raw id {rid!r} (also {ids[rid]})")
            elif rid:
                ids[rid] = rel
            stem = p.name[: -len(".meta.md")]
            # A copy is a file whose own last-dot stem is this one, as a raw file finds its record below:
            # `x.agg.json` has `x.agg.meta.md`, never `x.meta.md` (work-brain, 2026-11-11). `[EN]x` is a name.
            copies = [c for c in p.parent.iterdir() if c.is_file() and not c.name.endswith(".meta.md")
                      and "." in c.name and c.name.rsplit(".", 1)[0] == stem]
            # Several files sharing a stem (profile.csv, profile.jpg): `copies`, one `name=sha256` each.
            listed = dict(str(x).partition("=")[::2] for x in as_list(fm.get("copies")))
            if fm.get("pointer_only") is False:
                if not copies:
                    errors.append(f"{rel}: pointer_only false but no local copy")
                for c in copies:
                    digest = hashlib.sha256(c.read_bytes()).hexdigest()
                    if (listed.get(c.name) if listed else fm.get("sha256")) != digest:
                        errors.append(f"{c.relative_to(root).as_posix()}: sha256 mismatch (raw modified?)")
            if not scoped:
                continue
            for k in SCOPE_RAW_REQUIRED:
                if k == "sha256" and listed:  # one hash per copy instead
                    continue
                if fm.get(k) in (None, ""):
                    errors.append(f"{rel}: missing {k}")
            if fm.get("authority") not in AUTHORITY + (None, ""):
                errors.append(f"{rel}: invalid authority {fm.get('authority')!r}")
            if fm.get("status") not in RAW_STATUS | {None, ""}:
                errors.append(f"{rel}: invalid status {fm.get('status')!r}")
            if fm.get("pointer_only") is True:
                if copies:
                    errors.append(f"{rel}: pointer_only true but a local copy exists")
                if not as_list(fm.get("excerpts")):
                    warnings.append(f"{rel}: pointer-only record without excerpts")
        elif MANIFEST.match(p.name):
            errors.extend(manifest_errors(p, root))
        else:
            stem = p.name.rsplit(".", 1)[0]
            if not (p.parent / f"{stem}.meta.md").exists():
                errors.append(f"{rel}: raw item without {stem}.meta.md record")
    for holder in sorted(mixed):
        errors.append(f"{holder}: a category folder holds records; records go in a series folder")
    if scoped:
        for rel, fm in records.items():
            sup = fm.get("supersedes")
            if sup and sup not in ids:
                errors.append(f"{rel}: supersedes {sup!r} not found in raw/")
    return records


def lint_folders(root: Path, wiki: Path, domains: dict, errors: list, warnings: list):
    """Folder rules (.brain/schema.md § Folder registry, § Folder rules)."""
    for d in sorted(p for p in wiki.rglob("*") if p.is_dir()):
        rel = d.relative_to(root).as_posix()
        parts = Path(rel).parts
        if d.is_symlink():
            errors.append(f"{rel}: symlink not allowed in wiki/")
            continue
        if parts[1] not in domains:
            if len(parts) == 2:
                errors.append(f"{rel}: domain folder not in schema § Folder registry (new domains need {{OWNER}}'s approval)")
            continue
        if len(parts) > 3:
            errors.append(f"{rel}: deeper than wiki/<domain>/<topic>/")
        elif len(parts) == 3 and parts[2] not in domains[parts[1]]:
            warnings.append(f"{rel}: topic folder not in schema § Folder registry "
                            "(log folder-create, add it, weekly review)")
        if not (d / "README.md").is_file():
            errors.append(f"{rel}: category folder without README.md")


def lint_scope_fields(rel, fm, pages_by_id, raw_records, root, domains, errors, warnings):
    """Scope fields of a non-category page (.brain/schema.md § Scope fields, § Freshness)."""
    ptype = fm.get("type")
    if ptype == "unassigned":
        warnings.append(f"{rel}: type unassigned (valid only for pages created before the schema)")
        return
    doms = as_list(fm.get("domain"))
    if not doms:
        errors.append(f"{rel}: missing domain")
    for d in doms:
        if d not in domains:
            errors.append(f"{rel}: unknown domain {d!r}")
    folder_domain = Path(rel).parts[1] if len(Path(rel).parts) > 2 else None
    if doms and folder_domain in domains and folder_domain not in doms:
        errors.append(f"{rel}: domain does not include its folder's domain {folder_domain!r}")
    ev = fm.get("evidence_level")
    if ev not in EVIDENCE:
        errors.append(f"{rel}: missing or invalid evidence_level {ev!r}")
    else:
        levels, cited = [], False
        for s in as_list(fm.get("sources")):
            if isinstance(s, str) and s.startswith("raw/"):
                cited = True
                rec = raw_records.get(meta_path(root, s).relative_to(root).as_posix())
                if rec and rec.get("authority") in AUTHORITY:
                    levels.append(rec["authority"])
                if rec and rec.get("status") == "quarantined":
                    errors.append(f"{rel}: cites quarantined source {s}")
        expected = min(levels) if levels else (None if cited else "L0")
        if expected and ev != expected:
            errors.append(f"{rel}: evidence_level {ev} but sources give {expected}")
    if ptype == "entity" and fm.get("entity_kind") not in ENTITY_KINDS:
        errors.append(f"{rel}: entity without valid entity_kind")
    if ptype == "change" or (ptype == "entity" and fm.get("entity_kind") == "feature"):
        if not fm.get("availability"):
            errors.append(f"{rel}: missing availability")
    if ptype in ("change", "practice"):
        if fm.get("verdict") not in VERDICTS:
            errors.append(f"{rel}: missing or invalid verdict")
        if not as_date(fm.get("verdict_at")):
            errors.append(f"{rel}: missing or invalid verdict_at")
    for key in ("relates_to", "contradicts"):
        for pid in as_list(fm.get(key)):
            if pid not in pages_by_id:
                errors.append(f"{rel}: {key} {pid!r} not found")
    days = FRESHNESS_DAYS.get(ptype)
    upd, due = as_date(fm.get("updated_at")), as_date(fm.get("review_due_at"))
    if days and upd and due and due > upd + dt.timedelta(days=days):
        warnings.append(f"{rel}: review_due_at beyond updated_at + {days} days")


def review_dates_mode(root: Path) -> str:
    """`wiki_lint.review_dates` from the brain config: required (default) or optional (PB2)."""
    try:
        cfg = load_config(root)
    except (BrainError, OSError):
        return "required"
    wl = cfg.get("wiki_lint")
    mode = wl.get("review_dates", "required") if isinstance(wl, dict) else "required"
    return mode if mode in ("required", "optional") else "required"


SCOPE_RULES = ("strict", "folders", "kernel-only")


def scope_rules_mode(root: Path):
    """(`wiki_lint.scope_rules`, the unknown value or None) from the brain config.

    strict (default): every scope rule once § Folder registry has wiki/<domain>/ rows.
    folders: folder registry and category READMEs only, for a merged brain whose pages and
    raw/ follow their own layout (work-brain ob-001). kernel-only: no scope rule at all.
    An unknown value applies strict and is reported, so a typo never switches rules off.
    """
    try:
        cfg = load_config(root)
    except (BrainError, OSError):
        return "strict", None
    wl = cfg.get("wiki_lint")
    if wl is None:
        return "strict", None
    if not isinstance(wl, dict):  # e.g. "wiki_lint": "folders": strict, reported
        return "strict", json.dumps(wl)
    mode = wl.get("scope_rules", "strict")
    if mode in SCOPE_RULES:
        return mode, None
    return "strict", json.dumps(mode)  # as written in the config, null included


TIMELINE_LINE = re.compile(r"^- (\d{4}-\d{2}-\d{2}): \S")


def lint_aliases_timeline(rel, fm, body, errors, warnings):
    """Optional `aliases:` (list of strings) and `## Timeline` (dated lines, oldest first)."""
    if "aliases" in fm:
        al = fm.get("aliases")
        if not isinstance(al, list) or not all(isinstance(a, str) and a.strip() for a in al):
            errors.append(f"{rel}: aliases must be a list of non-empty strings")
    lines = body.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == "## Timeline")
    except StopIteration:
        return
    last = ""
    for i, ln in enumerate(lines[start + 1:], start + 2):
        if ln.startswith("## "):
            break
        if not ln.strip() or ln.startswith("  "):
            continue
        m = TIMELINE_LINE.match(ln)
        if not m:
            errors.append(f"{rel}: timeline line not '- YYYY-MM-DD: text' ({ln[:40]!r})")
            continue
        if m.group(1) < last:
            warnings.append(f"{rel}: timeline out of date order at {m.group(1)}")
        last = max(last, m.group(1))


def link_targets(root: Path, rel: str, body: str, pages: dict) -> set:
    """Repo-relative paths a page body links to (Markdown links and [[wikilinks]]), existing ones only."""
    base, out = (root / rel).parent, set()
    for target in MD_LINK.findall(strip_code(body)):
        if re.match(r"^[a-z]+://|^mailto:|^#", target):
            continue
        t = (base / target.split("#")[0]).resolve()
        try:
            out.add(t.relative_to(root).as_posix())
        except ValueError:
            continue
    for name in WIKI_LINK.findall(strip_code(body)):
        out.update(r for r in pages if Path(r).stem == name.strip() or pages[r][0].get("id") == name.strip())
    return out


def graph_gaps(root: Path, pages: dict, categories: set, raw_records: dict):
    """(raw records no page cites, live pages linking fewer than MIN_PAGE_LINKS other pages).

    A page cites a raw source through `sources:` or a body link to the raw copy or its record.
    Records another record supersedes, and quarantined ones, need no citation.
    """
    cited, few = set(), []
    for rel, (fm, body) in pages.items():
        if rel in categories:
            continue
        refs = {s for s in as_list(fm.get("sources")) if isinstance(s, str) and s.startswith("raw/")}
        targets = link_targets(root, rel, body, pages)
        refs |= {t for t in targets if t.startswith("raw/")}
        for s in refs:
            try:
                cited.add(meta_path(root, s).relative_to(root).as_posix())
            except ValueError:
                continue
        if fm.get("status") not in ("deprecated", "archived"):
            if len({t for t in targets if t in pages and t != rel}) < MIN_PAGE_LINKS:
                few.append(rel)
    replaced = {str(x) for fm in raw_records.values() for x in as_list(fm.get("supersedes"))}
    uncited = sorted(r for r, fm in raw_records.items()
                     if r not in cited and str(fm.get("id")) not in replaced and fm.get("status") != "quarantined")
    return uncited, few


def lint(root: Path, today: dt.date, gaps: dict | None = None):
    """Return (errors, warnings, page count); `gaps`, when given, receives the full graph-gap lists."""
    errors, warnings = [], []
    review_optional = review_dates_mode(root) == "optional"
    wiki = root / "wiki"
    raw = root / "raw"
    mode, bad_mode = scope_rules_mode(root)
    if bad_mode is not None:
        warnings.append(f".brain/config.md: wiki_lint.scope_rules {bad_mode} unknown "
                        f"(strict, folders, kernel-only); strict applied")
    domains = folder_registry(root) if mode != "kernel-only" else {}
    folder_rules = bool(domains)  # strict and folders: § Folder registry, category READMEs
    scoped = folder_rules and mode == "strict"  # strict only: raw layout, page types, scope fields
    raw_records = lint_raw(root, raw, scoped, errors, warnings)
    if folder_rules:
        lint_folders(root, wiki, domains, errors, warnings)
    pages, categories = {}, set()
    missing = []  # (page, what, root-relative path): an error, or a warning when git ignores the path
    for p in sorted(wiki.rglob("*.md")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            errors.append(f"{rel}: symlink not allowed in wiki/")
            continue
        if rel in ("wiki/index.md", "wiki/log.md"):
            continue
        try:
            fm, body = parse_frontmatter(p.read_text(encoding="utf-8"))
        except BrainError as exc:
            errors.append(f"{rel}: invalid frontmatter ({exc})")
            continue
        if not fm:
            errors.append(f"{rel}: missing frontmatter")
            continue
        pages[rel] = (fm, body)
        # kernel-only still reads a folder README typed category as one (no page rules on it)
        is_category = p.name == "README.md" and (folder_rules or (
            mode == "kernel-only" and fm.get("type") == "category"))
        if folder_rules:
            if is_category and fm.get("type") != "category":
                errors.append(f"{rel}: README.md must be type category")
            if not is_category and fm.get("type") == "category":
                errors.append(f"{rel}: type category only for a folder's README.md")
            if scoped and fm.get("type") not in PAGE_TYPES:
                errors.append(f"{rel}: invalid type {fm.get('type')!r}")
            if len(Path(rel).parts) == 2:
                errors.append(f"{rel}: page outside a domain folder")
        if is_category:
            # category READMEs describe a folder: no sources, freshness or scope fields
            categories.add(rel)
            for k in CATEGORY_REQUIRED:
                if fm.get(k) in (None, "", []):
                    errors.append(f"{rel}: missing {k}")
            if fm.get("status") not in LIFECYCLE:
                errors.append(f"{rel}: invalid status {fm.get('status')!r}")
            continue
        for k in REQUIRED:
            if k not in fm or fm[k] in (None, "", []):
                if k == "review_due_at" and review_optional:
                    continue
                (errors if k != "review_due_at" else warnings).append(f"{rel}: missing {k}")
        if fm.get("status") not in LIFECYCLE:
            errors.append(f"{rel}: invalid status {fm.get('status')!r}")
        if fm.get("sensitivity") not in SENSITIVITY:
            errors.append(f"{rel}: invalid sensitivity {fm.get('sensitivity')!r}")
        srcs = as_list(fm.get("sources"))
        real = [s for s in srcs if isinstance(s, str) and s.startswith("raw/")]
        for s in real:
            if not (root / s).exists():
                missing.append((rel, f"source {s} does not exist", s))
        if fm.get("status") in ("validated", "canonical") and not real:
            errors.append(f"{rel}: status {fm.get('status')} requires at least one raw/ source")
        due = fm.get("review_due_at")
        if isinstance(due, str):
            try:
                if (dt.date.fromisoformat(due) < today and not review_optional
                        and fm.get("status") not in ("deprecated", "archived")):
                    warnings.append(f"{rel}: stale (review_due_at {due})")
            except ValueError:
                errors.append(f"{rel}: invalid review_due_at {due!r}")
        lint_aliases_timeline(rel, fm, body, errors, warnings)
    ids = {}
    for rel, (fm, _) in pages.items():
        pid = fm.get("id")
        if pid in ids:
            errors.append(f"{rel}: duplicate id {pid!r} (also {ids[pid]})")
        elif pid:
            ids[pid] = rel
    for rel, (fm, _) in pages.items():
        sb = fm.get("superseded_by")
        if sb and sb not in ids:
            errors.append(f"{rel}: superseded_by {sb!r} not found")
        if scoped and rel not in categories:
            lint_scope_fields(rel, fm, ids, raw_records, root, domains, errors, warnings)
    names = {str(pid).strip().lower(): rel for pid, rel in ids.items()}
    for rel, (fm, _) in pages.items():
        for name in as_list(fm.get("aliases")):
            if not isinstance(name, str) or not name.strip():
                continue
            key = name.strip().lower()
            if key in names and names[key] != rel:
                warnings.append(f"{rel}: alias {name!r} also names {names[key]} (possible duplicate page)")
            else:
                names[key] = rel
    inbound = {rel: 0 for rel in pages if rel not in categories}
    link_sources = dict(pages)
    idx = wiki / "index.md"
    if idx.is_file():
        link_sources["wiki/index.md"] = ({}, idx.read_text(encoding="utf-8"))
    else:
        errors.append("wiki/index.md missing")
    for rel, (_, body) in link_sources.items():
        base = (root / rel).parent
        for target in MD_LINK.findall(strip_code(body)):
            if re.match(r"^[a-z]+://|^mailto:|^#", target):
                continue
            t = (base / target.split("#")[0]).resolve()
            try:
                trel = t.relative_to(root).as_posix()
            except ValueError:
                errors.append(f"{rel}: link escapes root ({target})")
                continue
            if not t.exists():
                missing.append((rel, f"broken link {target}", trel))
            elif trel in inbound and trel != rel:
                inbound[trel] += 1
        for name in WIKI_LINK.findall(strip_code(body)):
            cands = [r for r in pages if Path(r).stem == name.strip() or pages[r][0].get("id") == name.strip()]
            if not cands:
                errors.append(f"{rel}: broken wikilink [[{name}]]")
            for c in cands:
                if c != rel and c in inbound:
                    inbound[c] += 1
    ignored = git_ignored(root, [path for _, _, path in missing])
    for rel, what, path in missing:
        if path in ignored:
            warnings.append(f"{rel}: {what} (ignored by git: machine-local, absent on this clone)")
        else:
            errors.append(f"{rel}: {what}")
    for rel, n in inbound.items():
        if n == 0:
            warnings.append(f"{rel}: orphan (not in index, no inbound links)")
    uncited, few = graph_gaps(root, pages, categories, raw_records)
    if gaps is not None:
        gaps.update(uncited_raw=uncited, few_links=few)
    # Aggregated, never errors: an old brain may hold a hundred uncited sources (personal-brain/ob-026).
    if uncited:
        warnings.append(f"raw: {len(uncited)} source(s) cited by no wiki page (fan them out; "
                        f"--graph lists them): {', '.join(uncited[:3])}")
    if few:
        warnings.append(f"wiki: {len(few)} page(s) link fewer than {MIN_PAGE_LINKS} other pages "
                        f"(--graph lists them): {', '.join(few[:3])}")
    log = wiki / "log.md"
    if log.is_file():
        for i, line in enumerate(log.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("## ") and not LOG_ENTRY.match(line):
                errors.append(f"wiki/log.md:{i}: entry heading not '## [YYYY-MM-DD] op | object'")
    else:
        errors.append("wiki/log.md missing")
    return errors, warnings, len(pages) - len(categories)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--today")
    ap.add_argument("--graph", action="store_true",
                    help="print every raw source no page cites and every page with too few links (JSON)")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else find_root()
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    gaps = {}
    errors, warnings, n = lint(root, today, gaps)
    if a.graph:
        print(json.dumps(gaps, indent=2, ensure_ascii=False))
    elif a.json:
        print(json.dumps({"pages": n, "errors": errors, "warnings": warnings}, indent=2, ensure_ascii=False))
    else:
        print(f"wiki_lint: {n} pages, {len(errors)} errors, {len(warnings)} warnings")
        for e in errors:
            print("ERROR  ", e)
        for w in warnings:
            print("WARN   ", w)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
