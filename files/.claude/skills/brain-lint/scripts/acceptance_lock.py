#!/usr/bin/env python3
"""Lock a change's acceptance tests so the change cannot edit the checks that judge it.

rb-203, rb-062, migration 0075; requirement:
projects/studies/rb/rb-203-062-acceptance-lock-spec.md

  acceptance_lock.py lock --task <id> --rubric <path> --test <file>::<Class> [...]
                          [--relock --reason "<why>"] [--root <dir>]
  acceptance_lock.py verify [--task <id>] [--root <dir>]

Lock files: <root>/.brain/evals/acceptance/<task>.json. A test is locked by the SHA-256 of its
top-level class's exact source text (decorators included); the rubric by the SHA-256 of its
bytes. verify prints {"ok", "problems"}; exit 0 ok, 1 problems, 2 usage error.
Stdlib only; writes nothing but the one lock file of `lock`.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

TASK_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
LOCK_DIR = Path(".brain/evals/acceptance")


class UsageError(Exception):
    pass


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_task(task: str) -> str:
    if not TASK_RE.fullmatch(task):
        raise UsageError(f"task id must match {TASK_RE.pattern}: {task!r}")
    return task


def inside(root: Path, rel: str) -> Path:
    if not rel or Path(rel).is_absolute():
        raise UsageError(f"path must be relative to the root: {rel!r}")
    p = (root / rel).resolve()
    if not p.is_relative_to(root):
        raise UsageError(f"path leaves the root: {rel!r}")
    return p


def class_source(path: Path, name: str) -> str | None:
    """Exact text of top-level class `name` (decorators included), or None.

    Every top-level definition of that name counts (the last one wins at run time)."""
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"cannot read {path.name}: {exc}") from None
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):  # ValueError: a NUL byte before Python 3.12
        return None
    lines = io.StringIO(text, newline="").readlines()  # only \n, \r\n, \r, as ast counts lines
    defs = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == name]
    if not any(isinstance(n, ast.ClassDef) for n in defs):
        return None
    return "\n".join("".join(lines[min([n.lineno] + [d.lineno for d in n.decorator_list]) - 1:n.end_lineno])
                     for n in defs)


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise UsageError(f"cannot read {path.name}: {exc}") from None


def lock_path(root: Path, task: str) -> Path:
    return root / LOCK_DIR / f"{task}.json"


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def do_lock(root: Path, task: str, rubric: str, tests: list[str], relock: bool, reason: str | None) -> dict:
    check_task(task)
    if relock and not (reason or "").strip():
        raise UsageError("--relock needs a non-empty --reason")
    if reason is not None and not relock:
        raise UsageError("--reason goes with --relock")
    rp = inside(root, rubric)
    if not rp.is_file():
        raise UsageError(f"rubric not found: {rubric}")
    entries = []
    for spec in tests:
        file, sep, cls = spec.partition("::")
        if not sep or not file or not cls:
            raise UsageError(f"--test takes <file>::<Class>: {spec!r}")
        fp = inside(root, file)
        if not fp.is_file():
            raise UsageError(f"test file not found: {file}")
        src = class_source(fp, cls)
        if src is None:
            raise UsageError(f"no top-level class {cls} in {file}")
        entries.append({"file": file, "class": cls, "sha256": sha(src.encode("utf-8"))})
    if not entries:
        raise UsageError("lock needs at least one --test")
    lp = lock_path(root, task)
    old = read_lock(lp) if lp.exists() else None
    if old is not None and not relock:
        raise UsageError(f"lock exists for {task}; use --relock --reason")
    if old is None and relock:
        raise UsageError(f"no lock to relock for {task}")
    data = {"task": task, "created_at": now(),
            "rubric": {"path": rubric, "sha256": sha(read_bytes(rp))},
            "tests": entries, "history": []}
    if old is not None:
        data["created_at"] = old.get("created_at", data["created_at"])
        data["history"] = list(old.get("history", [])) + [{"at": now(), "reason": reason.strip()}]
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def read_lock(lp: Path) -> dict:
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UsageError(f"cannot read lock {lp.name}: {exc}") from None
    ok = (isinstance(data, dict) and isinstance(data.get("rubric"), dict)
          and isinstance(data["rubric"].get("path"), str) and isinstance(data["rubric"].get("sha256"), str)
          and isinstance(data.get("tests"), list)
          and all(isinstance(t, dict) and all(isinstance(t.get(k), str) for k in ("file", "class", "sha256"))
                  for t in data["tests"]))
    if not ok:
        raise UsageError(f"malformed lock {lp.name}")
    return data


def check_one(root: Path, task: str, data: dict) -> list[dict]:
    out = []
    for t in data["tests"]:
        where = f"{t['file']}::{t['class']}"
        try:
            fp = inside(root, t["file"])
        except UsageError:
            raise UsageError(f"malformed lock {task}.json: {t['file']!r}") from None
        if not fp.is_file():
            out.append({"task": task, "path": where, "kind": "missing-file"})
            continue
        src = class_source(fp, t["class"])
        if src is None:
            out.append({"task": task, "path": where, "kind": "missing-class"})
        elif sha(src.encode("utf-8")) != t["sha256"]:
            out.append({"task": task, "path": where, "kind": "changed"})
    rub = data["rubric"]
    try:
        rp = inside(root, rub["path"])
    except UsageError:
        raise UsageError(f"malformed lock {task}.json: {rub['path']!r}") from None
    if not rp.is_file():
        out.append({"task": task, "path": rub["path"], "kind": "rubric-missing"})
    elif sha(read_bytes(rp)) != rub["sha256"]:
        out.append({"task": task, "path": rub["path"], "kind": "rubric-changed"})
    return out


def problems(root: Path, task: str | None = None) -> list[dict]:
    """Every broken lock (one task, or all). Raises UsageError (used by brain_lint)."""
    root = root.resolve()
    if task is not None:
        lp = lock_path(root, check_task(task))
        if not lp.exists():
            raise UsageError(f"no lock for task {task}")
        locks = [lp]
    else:
        d = root / LOCK_DIR
        locks = sorted(d.glob("*.json")) if d.is_dir() else []
    out = []
    for lp in locks:
        out += check_one(root, lp.stem, read_lock(lp))
    return out


def main(argv: list[str]) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=".")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    lk = sub.add_parser("lock", parents=[common])
    lk.add_argument("--task", required=True)
    lk.add_argument("--rubric", required=True)
    lk.add_argument("--test", action="append", default=[])
    lk.add_argument("--relock", action="store_true")
    lk.add_argument("--reason")
    vf = sub.add_parser("verify", parents=[common])
    vf.add_argument("--task")
    args = ap.parse_args(argv)  # argparse exits 2 on its own usage errors
    root = Path(args.root).resolve()
    try:
        if args.cmd == "lock":
            data = do_lock(root, args.task, args.rubric, args.test, args.relock, args.reason)
            print(json.dumps(data, indent=2))
            return 0
        found = problems(root, args.task)
    except UsageError as exc:
        print(f"acceptance_lock: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"ok": not found, "problems": found}, indent=2))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
