#!/usr/bin/env python3
"""Measure a code change and record it in the size log (plan item 48, migration 0079).

`report` prints the change's code files, line totals and complexity hits as JSON;
`add` appends one row to the log named by `review.size_log` in `.brain/config.md`.
`--head REV` measures commit REV against its first parent (or `--base`) instead of the
working tree (spec § 6, 2026-12-05).
A hit is a changed function above cyclomatic complexity 20 that is new or grew by 5+
(radon, optional: without it complexity is "skipped"). Spec:
projects/studies/rb/rb-184-219-code-size-log-spec.md. Stdlib only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

LIMIT, GROWTH = 20, 5
HEADER = "| date | change | added | removed | deletable | deleted | tokens | complexity | note |"
SKIPPED = "skipped: radon not installed"


class Fail(Exception):
    pass


def git(root, *args, check=True):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise Fail(f"git {args[0]} failed: {r.stderr.strip()}")
    return r


def load_review(root):
    try:
        text = (root / ".brain" / "config.md").read_text(encoding="utf-8")
        m = re.search(r"```json brain-config[ \t]*\n(.*?)\n```", text, re.S)
        review = json.loads(m.group(1)).get("review")
    except (OSError, ValueError, AttributeError):
        review = None
    if not isinstance(review, dict):
        raise Fail("no review config in .brain/config.md")
    paths = review.get("code_paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise Fail("review.code_paths must be a non-empty list")
    return review


def is_code(path, code_paths):
    parts = Path(path).parts
    return (path.endswith(".py") and "__pycache__" not in parts
            and any(parts[:len(Path(c).parts)] == Path(c).parts for c in code_paths))


def is_test(path):
    p = Path(path)
    return p.name.startswith("test_") or "tests" in p.parts[:-1]


def change(root, base, code_paths, head=None):
    """(files, added, removed, {path: status}) of the code files changed against base:
    the working tree, or commit `head` when given (untracked files then ignored)."""
    status = {}
    revs = (base,) if head is None else (base, head)
    fields = git(root, "diff", "--no-renames", "--name-status", "-z", *revs, "--").stdout.split("\0")
    for st, path in zip(fields[0::2], fields[1::2]):
        status[path] = st[0]
    if head is None:
        for path in git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0"):
            if path:
                status[path] = "?"
    status = {p: s for p, s in status.items() if is_code(p, code_paths)}
    added = removed = 0
    tracked = [p for p, s in status.items() if s != "?"]
    if tracked:
        out = git(root, "diff", "--no-renames", "--numstat", "-z", *revs, "--", *tracked).stdout
        for line in filter(None, out.split("\0")):
            a, r, _ = line.split("\t", 2)
            added += int(a) if a.isdigit() else 0
            removed += int(r) if r.isdigit() else 0
    for p, s in status.items():
        if s == "?":
            added += len((root / p).read_text(encoding="utf-8", errors="replace").splitlines())
    return sorted(status), added, removed, status


def radon_visit(root):
    try:
        from radon.complexity import cc_visit
        return cc_visit
    except ImportError:
        pylib = root / ".brain" / "runtime.nosync" / "pylib"
        if not pylib.is_dir():
            return None
        sys.path.insert(0, str(pylib))
        try:
            from radon.complexity import cc_visit
            return cc_visit
        except ImportError:
            return None


def blocks(visit, src):
    """{name: complexity} of top-level functions and methods; the larger wins on a name clash."""
    out = {}
    for b in visit(src):
        if hasattr(b, "methods"):  # a class: its methods also come as flat functions
            continue
        name = f"{b.classname}.{b.name}" if getattr(b, "classname", None) else b.name
        out[name] = max(b.complexity, out.get(name, 0))
    return out


def hits(root, base, status, visit, head=None):
    found = []
    for path, st in sorted(status.items()):
        if st == "D" or is_test(path):
            continue
        old = git(root, "show", f"{base}:{path}", check=False)
        try:
            before = blocks(visit, old.stdout) if old.returncode == 0 else {}
            if head is None:
                after = blocks(visit, (root / path).read_text(encoding="utf-8"))
            else:
                after = blocks(visit, git(root, "show", f"{head}:{path}").stdout)
        except (SyntaxError, ValueError, UnicodeDecodeError):
            found.append({"path": path, "error": "unparsed"})
            continue
        for name in sorted(after):
            cc, prev = after[name], before.get(name)
            if cc > LIMIT and (prev is None or cc - prev >= GROWTH):
                found.append({"path": path, "block": name, "before": prev, "after": cc})
    return found


def measure(root, base, review, head=None):
    files, added, removed, status = change(root, base, review["code_paths"], head)
    visit = radon_visit(root)
    cx = SKIPPED if visit is None else hits(root, base, status, visit, head)
    return {"files": files, "added": added, "removed": removed, "complexity": cx}


def complexity_cell(cx):
    if cx == SKIPPED:
        return "skipped"
    if not cx:
        return "0"
    parts = [f"{h['path']} unparsed" if "error" in h else
             f"{h['path']}:{h['block']} {'new' if h['before'] is None else h['before']}->{h['after']}"
             for h in cx]
    return f"{len(cx)}: " + "; ".join(parts)


def text_arg(value, name, required=False, limit=None):
    if value is None and not required:
        return None
    if not value or "|" in value or "\n" in value or "\r" in value or (limit and len(value) > limit):
        raise Fail(f"{name}: non-empty, no | or newline" + (f", at most {limit} characters" if limit else ""))
    return value


def count_arg(value, name):
    if value is None:
        return None
    if not re.fullmatch(r"\d+", value):
        raise Fail(f"{name} must be a non-negative integer")
    return int(value)


def last_header(lines):
    for i in range(len(lines) - 2, -1, -1):
        if lines[i].startswith("|") and lines[i + 1].startswith("|---"):
            return lines[i].strip()
    return None


def add_args(a):
    """Validated (change, note, unreviewed reason, deletable, deleted, tokens) of `add`."""
    change_text = text_arg(a.change, "--change", required=True, limit=80)
    note = text_arg(a.note, "--note")
    reason = None if a.unreviewed is None else text_arg(a.unreviewed, "--unreviewed", required=True)
    deletable, deleted = count_arg(a.deletable, "--deletable"), count_arg(a.deleted, "--deleted")
    if reason is not None and (deletable is not None or deleted is not None):
        raise Fail("--unreviewed excludes --deletable and --deleted")
    if reason is None and (deletable is None or deleted is None):
        raise Fail("give both --deletable and --deleted, or --unreviewed")
    return change_text, note, reason, deletable, deleted, count_arg(a.tokens, "--tokens")


def cmd_add(root, a, review, base, head):
    change_text, note, reason, deletable, deleted, tokens = add_args(a)
    rel = review.get("size_log")
    log = root / rel if isinstance(rel, str) and rel else None
    if log is None or not log.is_file():
        raise Fail("review.size_log is missing or the log file does not exist")
    text = log.read_text(encoding="utf-8")
    if last_header(text.splitlines()) != HEADER:
        raise Fail(f"the log's last table header must be: {HEADER}")
    m = measure(root, base, review, head)
    if not m["files"]:
        raise Fail("no code file in the change: nothing to log")
    if reason is not None:
        note = f"not reviewed: {reason}" + (f"; {note}" if note else "")
    cells = [dt.date.today().isoformat(), change_text, m["added"], m["removed"],
             "-" if reason is not None else deletable, "-" if reason is not None else deleted,
             "-" if tokens is None else tokens, complexity_cell(m["complexity"]), note or ""]
    row = "| " + " | ".join(str(c) for c in cells) + " |"
    log.write_text(text + ("" if text.endswith("\n") else "\n") + row + "\n", encoding="utf-8")
    print(row)


def is_commit(root, ref):
    return bool(ref) and not ref.startswith("-") and git(
        root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}", check=False).returncode == 0


def refs(root, base, head):
    """(base, head) to measure: head None means the working tree."""
    if head is not None:
        if not is_commit(root, head):
            raise Fail(f"--head does not resolve to a commit: {head!r}")
        head = git(root, "rev-parse", f"{head}^{{commit}}").stdout.strip()
        if base is None:
            if not is_commit(root, f"{head}^"):
                raise Fail(f"--head {head[:12]} is a root commit with no parent: give --base")
            return f"{head}^", head
    base = "HEAD" if base is None else base
    if not is_commit(root, base):
        raise Fail(f"--base does not resolve to a commit: {base}")
    return base, head


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("report", "add"):
        p = sub.add_parser(name)
        p.add_argument("--root")
        p.add_argument("--base")
        p.add_argument("--head")
    add = sub.choices["add"]
    for opt in ("--change", "--deletable", "--deleted", "--unreviewed", "--tokens", "--note"):
        add.add_argument(opt)
    a = ap.parse_args(argv)
    try:
        start = Path(a.root) if a.root else Path.cwd()
        top = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True)
        if top.returncode:
            raise Fail(f"not a git repository: {start}")
        root = Path(top.stdout.strip())
        review = load_review(root)
        base, head = refs(root, a.base, a.head)
        if a.cmd == "report":
            print(json.dumps(measure(root, base, review, head), indent=2))
        else:
            cmd_add(root, a, review, base, head)
    except Fail as exc:
        print(f"code_size_log: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
