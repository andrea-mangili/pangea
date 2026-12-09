#!/usr/bin/env python3
"""Deterministic handoff file operations for the global handoff skill.

Usage (from anywhere inside the project):
  handoff.py write --slug <kebab-slug> --topic "<one line>" [--supersedes <file-name>]...
                                                              (body on stdin)
  handoff.py latest
  handoff.py list
  handoff.py consume <file-name> --note "<what the session actually did>"
  handoff.py tidy [--dry-run]

Every project keeps its handoffs in <root>/.handoffs.nosync/, where <root> is
the git top level (else the working directory). The folder carries its own
.gitignore ("*"), so it is never committed in any repository; ".nosync" keeps
it out of iCloud Drive. File names are YYYYMMDD-HHMM-<slug>.md, timestamped
here (never recalled by the model), created exclusively (never overwritten),
mode 0600. The body is refused if it looks like it contains a secret.

Folder rule (2026-11-17): the top of the folder holds open handoffs only. A consumed
handoff moves to consumed/YYYY-MM/ (month of its name) and is deleted KEEP_DAYS after it
was consumed; the journal keeps the line naming it. write and consume tidy the folder;
open handoffs are never moved or deleted, only reported as stale after STALE_DAYS.
Output is JSON on stdout; exit code 0 on success, 1 on refusal, 2 on usage error.
Python 3 stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

DIR_NAME = ".handoffs.nosync"
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+){0,5}$")
NAME_RE = re.compile(r"^\d{8}-\d{4}-[a-z0-9-]+\.md$")
CONSUMED = "consumed"
KEEP_DAYS = 30
STALE_DAYS = 7
SECRET_RES = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9_-]{32,}")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("assigned secret", re.compile(r"(?i)\b(?:api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?[A-Za-z0-9_\-/+]{16,}")),
]


def out(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return code


def find_root() -> Path:
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, timeout=10)
        if top.returncode == 0 and top.stdout.strip():
            return Path(top.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.cwd()


def handoff_dir(root: Path, create: bool = False) -> Path:
    d = root / DIR_NAME
    if create:
        d.mkdir(mode=0o700, exist_ok=True)
        ignore = d / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# Local session handoffs: never committed.\n*\n", encoding="utf-8")
    return d


def scan_secrets(text: str):
    for label, rx in SECRET_RES:
        if rx.search(text):
            return label
    return None


def parse_frontmatter(text: str) -> dict:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}
    fm = {}
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fm[key.strip()] = value.strip().strip('"')
    return fm


def set_fields(text: str, fields: dict) -> str:
    end = text.find("\n---\n", 4)
    head, rest = text[4:end], text[end:]
    lines = []
    for line in head.splitlines():
        key = line.partition(":")[0].strip()
        lines.append(f"{key}: {fields.pop(key)}" if key in fields else line)
    lines += [f"{k}: {v}" for k, v in fields.items()]
    return "---\n" + "\n".join(lines) + rest


def now_local() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def journal_note(root: Path, now: datetime) -> str:
    """Brains keep a daily journal; record its status so the reader can check drift."""
    if not (root / ".brain").is_dir():
        return "none"
    rel = f"journal/{now:%Y}/{now:%m}/{now:%Y-%m-%d}.md"
    path = root / rel
    if not path.is_file():
        return f"{rel} (absent)"
    status = parse_frontmatter(path.read_text(encoding="utf-8")).get("status", "unknown")
    return f"{rel} ({status})"


def name_time(name: str):
    try:
        return datetime.strptime(name[:13], "%Y%m%d-%H%M").astimezone()
    except ValueError:  # NAME_RE lets through impossible dates (20261399-2500)
        return None


def consumed_dir(root: Path, name: str) -> Path:
    return handoff_dir(root) / CONSUMED / f"{name[:4]}-{name[4:6]}"


def handoff_files(d: Path):
    if not d.is_dir():
        return []
    return [p for p in sorted(d.glob("*.md")) if NAME_RE.match(p.name) and not p.is_symlink()
            and p.is_file() and name_time(p.name) is not None]


def tidy(root: Path, dry_run: bool = False) -> dict:
    """Apply the folder rule; return what moved, what was deleted and the stale open ones.
    Deletion is final (the folder is neither in git nor in iCloud): --dry-run previews it.
    Parallel sessions may move files under it: a file gone midway is skipped."""
    d = handoff_dir(root)
    now = now_local()
    moved, deleted, stale = [], [], []
    for p in handoff_files(d):
        try:
            status = parse_frontmatter(p.read_text(encoding="utf-8")).get("status")
            if status == "consumed":
                target = consumed_dir(root, p.name)
                if not (target / p.name).exists():
                    if not dry_run:
                        target.mkdir(parents=True, exist_ok=True)
                        p.rename(target / p.name)
                    moved.append(p.name)
            elif status == "open" and now - name_time(p.name) > timedelta(days=STALE_DAYS):
                stale.append(p.name)
        except FileNotFoundError:
            continue
    base = d / CONSUMED
    months = sorted(m for m in base.iterdir() if m.is_dir() and not m.is_symlink()) \
        if base.is_dir() and not base.is_symlink() else []
    for month in months:
        for p in handoff_files(month):
            try:
                fm = parse_frontmatter(p.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            if fm.get("status") != "consumed":
                continue
            try:
                when = datetime.fromisoformat(fm.get("consumed_at", "")).astimezone()
            except ValueError:
                when = name_time(p.name)
            if now - when > timedelta(days=KEEP_DAYS):
                if not dry_run:
                    p.unlink(missing_ok=True)
                deleted.append(p.name)
        if not dry_run:
            try:
                if not any(month.iterdir()):
                    month.rmdir()
            except OSError:
                pass
    return {"moved": moved, "deleted": deleted, "stale_open": stale, "dry_run": dry_run}


def entries(root: Path):
    d = handoff_dir(root)
    items = []
    for p in handoff_files(d):
        fm = parse_frontmatter(p.read_text(encoding="utf-8"))
        items.append({
            "file": p.name,
            "path": p.relative_to(root).as_posix(),
            "created_at": fm.get("created_at"),
            "topic": fm.get("topic"),
            "status": fm.get("status"),
        })
    return items


def cmd_write(root: Path, args):
    if not SLUG_RE.match(args.slug):
        return out({"ok": False, "error": "slug must be kebab-case, 1-6 words"}, 2)
    body = sys.stdin.read()
    if not body.strip():
        return out({"ok": False, "error": "empty body on stdin"}, 2)
    hit = scan_secrets(body) or scan_secrets(args.topic)
    if hit:
        return out({"ok": False, "error": f"content looks like a secret ({hit}); remove it"}, 1)
    supersedes = list(dict.fromkeys(args.supersedes))
    open_names = {e["file"] for e in entries(root) if e["status"] == "open"}
    for old in supersedes:
        if old not in open_names:
            return out({"ok": False, "error": f"--supersedes {old}: no open handoff by that name"}, 1)
        if (consumed_dir(root, old) / old).exists():
            return out({"ok": False, "error": f"--supersedes {old}: a consumed copy already exists"}, 1)
    now = now_local()
    prev = entries(root)
    prev_path = prev[-1]["path"] if prev else None
    if prev and prev[-1]["file"] in supersedes:  # it moves below: link where it will be
        prev_path = (consumed_dir(root, prev[-1]["file"]) / prev[-1]["file"]).relative_to(root).as_posix()
    d = handoff_dir(root, create=True)
    name = f"{now:%Y%m%d-%H%M}-{args.slug}.md"
    path = d / name
    topic = args.topic.replace('"', "'").strip()
    header = (
        "---\n"
        f"created_at: {now.isoformat()}\n"
        f"project: {root.name}\n"
        f"topic: \"{topic}\"\n"
        "status: open\n"
        "consumed_at: null\n"
        f"journal: {journal_note(root, now)}\n"
        f"previous_handoff: {prev_path or 'null'}\n"
        "---\n\n"
    )
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return out({"ok": False, "error": f"{name} already exists; handoffs are never overwritten"}, 1)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(header + body.lstrip("\n"))
    for old in supersedes:
        mark_consumed(root, old, f"superseded by {name}")
    return out({"ok": True, "path": path.relative_to(root).as_posix(), "absolute_path": str(path),
                "created_at": now.isoformat(), "previous_handoff": prev_path,
                "superseded": supersedes, **tidy(root)})


def stale_open(root: Path):
    limit = now_local() - timedelta(days=STALE_DAYS)
    return [e["file"] for e in entries(root) if e["status"] == "open" and name_time(e["file"]) < limit]


def cmd_latest(root: Path, args):
    items = [e for e in entries(root) if e["status"] == "open"]
    return out({"ok": True, "latest_open": items[-1] if items else None,
                "stale_open": stale_open(root)})


def cmd_list(root: Path, args):
    base = handoff_dir(root) / CONSUMED
    count = sum(len(handoff_files(m)) for m in base.iterdir() if m.is_dir()) if base.is_dir() else 0
    return out({"ok": True, "handoffs": entries(root), "consumed_count": count,
                "stale_open": stale_open(root)})


def cmd_tidy(root: Path, args):
    return out({"ok": True, **tidy(root, dry_run=args.dry_run)})


def mark_consumed(root: Path, file: str, note: str) -> Path:
    path = handoff_dir(root) / file
    text = path.read_text(encoding="utf-8")
    now = now_local().isoformat()
    new = set_fields(text, {"status": "consumed", "consumed_at": now})
    new = new.replace("\n---\n", f"\n---\n\n> Consumed {now}: {note}. Historical record; "
                      "do not read the state below as current.\n", 1)
    target = consumed_dir(root, file)
    dest = target / file
    for attempt in (1, 2):  # a parallel tidy may remove an empty month folder in between
        target.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileNotFoundError:
            if attempt == 2:
                raise
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(new)
    path.unlink()
    return dest


def cmd_consume(root: Path, args):
    if not NAME_RE.match(args.file):
        return out({"ok": False, "error": "file must be a handoff file name"}, 2)
    path = handoff_dir(root) / args.file
    if not path.is_file() or path.is_symlink():
        return out({"ok": False, "error": "handoff not found"}, 1)
    text = path.read_text(encoding="utf-8")
    status = parse_frontmatter(text).get("status")
    if status != "open":
        return out({"ok": False, "error": f"status is {status!r}, not open"}, 1)
    note = args.note.replace('"', "'").strip()
    if not note:
        return out({"ok": False, "error": "a note on what the session did is required"}, 2)
    if (consumed_dir(root, args.file) / args.file).exists():
        return out({"ok": False, "error": "a consumed copy already exists; resolve it by hand"}, 1)
    dest = mark_consumed(root, args.file, note)
    fm = parse_frontmatter(dest.read_text(encoding="utf-8"))
    return out({"ok": True, "path": dest.relative_to(root).as_posix(),
                "consumed_at": fm.get("consumed_at"), **tidy(root)})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="handoff.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write")
    w.add_argument("--slug", required=True)
    w.add_argument("--topic", required=True)
    w.add_argument("--supersedes", action="append", default=[],
                   help="an open handoff this one replaces (repeatable)")
    sub.add_parser("latest")
    sub.add_parser("list")
    c = sub.add_parser("consume")
    c.add_argument("file")
    c.add_argument("--note", required=True)
    t = sub.add_parser("tidy")
    t.add_argument("--dry-run", action="store_true", help="list what would move or go; change nothing")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    root = find_root()
    return {"write": cmd_write, "latest": cmd_latest, "list": cmd_list,
            "consume": cmd_consume, "tidy": cmd_tidy}[args.cmd](root, args)


if __name__ == "__main__":
    sys.exit(main())
