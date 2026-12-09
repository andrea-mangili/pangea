#!/usr/bin/env python3
"""Run the brain's test suite and record the real result in a ledger (migration 0049).

Why: "tests passed" written by a session is the session's own account. This script
reads the suite's exit code itself and appends one line to
`.brain/runtime.nosync/test-ledger/runs.jsonl`: time, full or partial run, exit code,
tests run and skipped, duration in seconds, and a hash of the files in scope. `brain_push.py` reads the
ledger when the config asks for it (`tests.required_for`).

What the ledger guards against: a mistaken report, not a hostile agent. The write
guard refuses direct writes to it, but the suite runs inside the Bash sandbox like
any session command, so sandboxed code could still reach the folder. A test can also
print what it likes: the ledger proves that the suite ran and how it exited, not that
the tests are good.

A run with zero tests fails. Output goes to `last-run.log` next to the ledger,
replaced by each run and named in the result.

Usage: python3 .claude/skills/brain-lint/scripts/test_run.py [--pattern test_x.py] [--root DIR]
Prints one JSON object; the exit code is 0 only when the suite passed.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import os
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

LEDGER = ".brain/runtime.nosync/test-ledger/runs.jsonl"
LAST_LOG = "last-run.log"
SUITE = ".brain/evals/hooks"
DEFAULT_SCOPE = [".claude", ".brain/evals"]
CONFIG_BLOCK_RE = re.compile(r"```json brain-config\n(.*?)\n```", re.S)


def read_conf(root: Path) -> dict:
    p = root / ".brain/config.md"
    m = CONFIG_BLOCK_RE.search(p.read_text(encoding="utf-8")) if p.is_file() else None
    try:
        conf = json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}
    return conf if isinstance(conf, dict) else {}


def scope_of(conf: dict) -> list:
    tests = conf.get("tests") if isinstance(conf.get("tests"), dict) else {}
    return tests.get("scope") or DEFAULT_SCOPE


def content_hash(root: Path, conf: dict) -> str:
    """Hash of the tracked and new files in scope, as they are on disk now."""
    p = subprocess.run(["git", "--literal-pathspecs", "ls-files", "-co", "--exclude-standard", "-z", "--",
                        *scope_of(conf)], cwd=str(root), capture_output=True, check=True)
    h = hashlib.sha256()
    for rel in sorted({r for r in p.stdout.decode("utf-8", "surrogateescape").split("\0") if r}):
        if "agent-memory/" in rel:  # agents' own notes change while reviews run
            continue
        f = root / rel
        if f.is_file():
            h.update(rel.encode("utf-8", "surrogateescape") + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


def counts(output: str) -> dict:
    """The last "Ran N tests" and "skipped=N" of the output: a parallel run's summary comes last."""
    ran = re.findall(r"^Ran (\d+) tests?", output, re.M)
    skipped = re.findall(r"skipped=(\d+)", output)
    return {"ran": int(ran[-1]) if ran else 0, "skipped": int(skipped[-1]) if skipped else 0}


def _one(root: Path, pattern: str | None) -> tuple:
    """(exit code, output, seconds) of one unittest process over the files `pattern` matches."""
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", SUITE] + (["-p", pattern] if pattern else [])
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr, round(time.monotonic() - t0, 1)


def _parallel(root: Path, pattern: str | None, jobs: int) -> tuple:
    """One process per test file, `jobs` at a time, largest files first (plan 0.3.64 item 11: the
    serial suite took ~50 min on 4 cores). Exit 0 only when every file exits 0; counts are summed
    into one "Ran N tests" line, and the log keeps each file's output with its own time."""
    files = sorted((p for p in (root / SUITE).glob(pattern or "test*.py") if p.is_file()),
                   key=lambda p: (-p.stat().st_size, p.name))
    if not files:
        return _one(root, pattern)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        done = list(zip(files, pool.map(lambda f: _one(root, f.name), files)))
    ran = sum(counts(out)["ran"] for _f, (_c, out, _s) in done)
    skipped = sum(counts(out)["skipped"] for _f, (_c, out, _s) in done)
    failed = [(f.name, code) for f, (code, _o, _s) in done if code != 0]
    parts = [f"== {f.name}: exit {code}, {secs} s ==\n{out}" for f, (code, out, secs) in done]
    summary = (f"Ran {ran} tests in {len(files)} files, {jobs} at a time (skipped={skipped})"
               + ("\nFAILED: " + ", ".join(n for n, _c in failed) if failed else "\nOK") + "\n")
    return (failed[0][1] if failed else 0), "".join(parts) + summary, None


def run(root, pattern: str | None = None, conf: dict | None = None, jobs: int = 1) -> dict:
    root = Path(root).resolve()
    conf = read_conf(root) if conf is None else conf
    digest = content_hash(root, conf)
    started = dt.datetime.now().astimezone()
    t0 = time.monotonic()
    code, output, _secs = _parallel(root, pattern, jobs) if jobs > 1 else _one(root, pattern)
    seconds = round(time.monotonic() - t0, 1)  # measured, so durations quoted to {{OWNER}} come from here
    c = counts(output)
    rec = {"at": started.isoformat(timespec="seconds"), "full": pattern is None, "pattern": pattern,
           "exit": code, **c, "ok": code == 0 and c["ran"] > 0, "seconds": seconds, "jobs": jobs,
           "hash": digest}
    ledger = root / LEDGER
    ledger.parent.mkdir(parents=True, exist_ok=True)
    log = ledger.parent / LAST_LOG  # one file, replaced each run: nothing piles up in shared temp
    log.write_text(output, encoding="utf-8")
    with ledger.open("a", encoding="utf-8") as out:
        out.write(json.dumps(rec) + "\n")
    return {**rec, "log": str(log)}


def has_full_pass(root, conf: dict | None = None) -> bool:
    """True when the last full run of exactly the files now in scope passed."""
    root = Path(root).resolve()
    conf = read_conf(root) if conf is None else conf
    ledger = root / LEDGER
    if not ledger.is_file():
        return False
    digest = content_hash(root, conf)
    verdict = False
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("full") is True and rec.get("hash") == digest:
            verdict = rec.get("ok") is True
    return verdict


def suite_jobs(root: Path) -> int:
    """This machine's parallel test files (Pangea item 30); the CPU count if the profile fails."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compute_profile
        return int(compute_profile.budgets(root)["suite_jobs"])
    except Exception:  # a broken profile never stops a test run
        return os.cpu_count() or 1


def expected_seconds(root) -> float | None:
    """The slowest of the last 3 full runs in the ledger: the duration to quote before a full run
    (a guess from the file count or another brain's run was off by 4x, 2026-11-26)."""
    ledger = Path(root).resolve() / LEDGER
    if not ledger.is_file():
        return None
    secs = []
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("full") is True and isinstance(rec.get("seconds"), (int, float)):
            secs.append(float(rec["seconds"]))
    return max(secs[-3:]) if secs else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--estimate", action="store_true",
                    help="print the expected full-run duration (slowest of the last 3) and exit")
    ap.add_argument("--pattern", help="only test files matching this (a partial run, not a full pass)")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[4]))
    ap.add_argument("--jobs", type=int,
                    help="test files run at once, one process each (default: this machine's suite_jobs "
                         "from compute_profile.py; 1 = one process)")
    a = ap.parse_args(argv)
    if a.estimate:
        s = expected_seconds(a.root)
        print(json.dumps({"expected_seconds": s, "expected_minutes": None if s is None else round(s / 60)}))
        return 0
    if a.jobs is None:
        a.jobs = suite_jobs(Path(a.root))
    r = run(a.root, a.pattern, jobs=max(1, a.jobs))
    print(json.dumps(r, indent=1))
    return 0 if r["ok"] else (r["exit"] or 1)


if __name__ == "__main__":
    sys.exit(main())
