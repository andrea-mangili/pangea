#!/usr/bin/env python3
"""Mutation check for Python code, scoped to changed lines (stdlib only; migration 0062).

Why: when one agent writes the code and its tests, the tests copy what the code
does today, bugs included ("The tests weren't lazy. They were mirrors.", Chi Cong,
2026-10-27: 92% line coverage, 41% of mutants killed). Coverage says the lines
ran; a mutant says whether a result is checked. This script plants one small
bug at a time in a TEMP COPY of the repository, runs the given tests, and lists
the mutants no test noticed. The repository itself is never written.

Mutations (on the scoped lines only): comparison flipped or moved by one
(`<` -> `<=`, `==` -> `!=`, `in` -> `not in`, `is` -> `is not`), `and` <-> `or`,
`not x` -> `x`, `+` <-> `-`, `*` <-> `/`, an int constant + 1, True <-> False,
`return <value>` -> `return None`.

Usage:
  mutate.py --file REL.py --test REL_TEST.py [--test ...] [--lines 10-20,31]
            [--base REF] [--overlay DIR] [--copy REL ...] [--root DIR]
            [--timeout SECONDS] [--max N] [-k PATTERN ...] [--jobs N] [--budget SECONDS]
--max, --jobs and --budget default to this machine's budgets (compute_profile.py,
Pangea item 30; the reference Mac's 80, 4 and 600 when no profile can be read).
--lines or --base (lines changed since REF, working tree included) scope the
mutants; with neither, every line. --overlay copies a folder's files over the
temp copy (new tests written by the mutation-tester, at their repo-relative
paths). --copy limits what is copied (default: the git-tracked and new files
under .claude and .brain, AGENTS.md and CLAUDE.md, plus the target and test
files).

Speed ({{OWNER}}, 2026-11-09: a run took over 30 minutes on test_pangea_migrate):
-k runs only the tests matching a pattern (unittest -k, repeatable); every run
stops at the first failing test (a mutant is killed by one); --jobs mutants run
at once, each in its own copy (never more than the CPUs); a mutant's timeout is
three times the unmutated run (at least 10 s; at most --timeout, or the budget when unset),
and mutants that time out count as killed and are also given as killed_by_timeout; --budget
seconds after the start no new mutant starts, and the rest are reported as
`untested`.
Prints one JSON object. Exit 0: no surviving mutant (and none untested); 1:
survivors or untested mutants; 2: error (bad input, or the tests already fail
before any mutation).
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import atexit
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEFAULT_COPY = [".claude", ".brain", "AGENTS.md", "CLAUDE.md"]  # tests read the config and the contract
CMP_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
            ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
BIN_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult}
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


class Fail(Exception):
    pass


def fill_budgets(a, root: Path) -> None:
    """Unset --max/--jobs/--budget take this machine's budgets; the reference Mac's on any failure."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import compute_profile
        b = compute_profile.budgets(root, write_ok=False)
    except Exception:  # a missing or broken profile never stops a mutation run
        b = {"mutation_max": 80, "mutation_jobs": 4, "mutation_budget_s": 600}
    if a.max is None:
        a.max = b["mutation_max"]
    if a.jobs is None:
        a.jobs = min(b["mutation_jobs"], os.cpu_count() or 1)
    if a.budget is None:
        a.budget = b["mutation_budget_s"]


def parse_lines(spec: str) -> set:
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, _, b = part.partition("-")
        if not a.isdigit() or (b and not b.isdigit()):
            raise Fail(f"--lines: bad range {part!r}")
        out.update(range(int(a), int(b or a) + 1))
    return out


def changed_lines(root: Path, rel: str, base: str) -> set:
    r = subprocess.run(["git", "diff", "-U0", "--no-color", "--no-ext-diff", base, "--", rel],
                       cwd=str(root), capture_output=True, text=True)
    if r.returncode != 0:
        raise Fail(f"git diff {base} failed: {r.stderr.strip()[:200]}")
    out = set()
    for m in HUNK_RE.finditer(r.stdout):
        start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
        out.update(range(start, start + count))
    if not out:
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=str(root),
                                 capture_output=True).returncode == 0
        if not tracked:  # a new file: every line is new
            out = set(range(1, (root / rel).read_text(encoding="utf-8").count("\n") + 2))
    return out


def candidates(tree: ast.AST, lines: set) -> list:
    """(walk index, kind, line) for every mutation point on the scoped lines."""
    out = []
    for i, node in enumerate(ast.walk(tree)):
        ln = getattr(node, "lineno", None)
        if ln is None or ln not in lines:
            continue
        if isinstance(node, ast.Compare):
            for j, op in enumerate(node.ops):
                if type(op) in CMP_SWAP:
                    out.append((i, f"cmp:{j}", ln))
        elif isinstance(node, ast.BoolOp):
            out.append((i, "boolop", ln))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            out.append((i, "not", ln))
        elif isinstance(node, ast.BinOp) and type(node.op) in BIN_SWAP:
            out.append((i, "binop", ln))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            out.append((i, "bool", ln))
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            out.append((i, "int", ln))
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            out.append((i, "return", ln))
    return out


class _Replace(ast.NodeTransformer):
    def __init__(self, target, new):
        self.target, self.new = target, new

    def generic_visit(self, node):
        for field, old in ast.iter_fields(node):
            if isinstance(old, list):
                node.__dict__[field] = [self.new if x is self.target else x for x in old]
            elif old is self.target:
                setattr(node, field, self.new)
        return super().generic_visit(node)


def apply(source: str, index: int, kind: str):
    """Return (mutated source, description) for one mutation point."""
    tree = ast.parse(source)
    node = list(ast.walk(tree))[index]
    before = ast.unparse(node).splitlines()[0][:80]
    if kind.startswith("cmp:"):
        j = int(kind[4:])
        node.ops[j] = CMP_SWAP[type(node.ops[j])]()
    elif kind == "boolop":
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif kind == "not":
        _Replace(node, node.operand).visit(tree)
        node = node.operand
    elif kind == "binop":
        node.op = BIN_SWAP[type(node.op)]()
    elif kind == "bool":
        node.value = not node.value
    elif kind == "int":
        node.value = node.value + 1
    elif kind == "return":
        node.value = ast.Constant(None)
    after = ast.unparse(node).splitlines()[0][:80]
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n", f"{before}  ->  {after}"


def copy_repo(root: Path, dest: Path, paths: list, extra: list) -> None:
    r = subprocess.run(["git", "--literal-pathspecs", "ls-files", "-co", "--exclude-standard", "-z", "--", *paths],
                       cwd=str(root), capture_output=True)
    files = [f for f in r.stdout.decode("utf-8", "surrogateescape").split("\0") if f] if r.returncode == 0 else []
    if r.returncode != 0:  # not a git repo: copy the named paths as they are
        for rel in paths:
            src = root / rel
            if src.is_dir():
                files += [p.relative_to(root).as_posix() for p in src.rglob("*") if p.is_file()]
            elif src.is_file():
                files.append(rel)
    for rel in set(files) | set(extra):
        src = root / rel
        if src.is_file() and not src.is_symlink():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)


_LIVE_GROUPS: set = set()  # process groups of test runs still going


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _kill_all_groups(*_):
    """On exit or stop: no test run, and nothing a test started, outlives mutate.py."""
    for pid in list(_LIVE_GROUPS):
        _kill_group(pid)
    _LIVE_GROUPS.clear()


def _run_group(cmd: list, cwd: str, timeout: float) -> subprocess.CompletedProcess:
    """subprocess.run in its own process group, killed as a whole on timeout.

    A plain timeout kills only the unittest process: a script a test launched (and a
    mutant can hang in a loop) is orphaned and keeps a CPU busy for hours (2026-11-25)."""
    # Output goes to files, not pipes: a child left running would hold a pipe open and
    # make a passed run wait for its end.
    with tempfile.TemporaryFile("w+") as fo, tempfile.TemporaryFile("w+") as fe:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=fo, stderr=fe, text=True, start_new_session=True)
        _LIVE_GROUPS.add(p.pid)
        try:
            p.wait(timeout=timeout)
        finally:
            _kill_group(p.pid)  # on timeout, and whatever the tests left running after they passed
            _LIVE_GROUPS.discard(p.pid)
            p.wait()
        fo.seek(0)
        fe.seek(0)
        return subprocess.CompletedProcess(cmd, p.returncode, fo.read(), fe.read())


def run_tests(work: Path, tests: list, timeout: float, patterns=()) -> tuple:
    """(passed, detail) — every test file must exit 0. Stops at the first failing test (-f)."""
    for t in tests:
        tp = work / t
        cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-q", "-f", "-s", str(tp.parent), "-p", tp.name,
               "-t", str(tp.parent)] + [x for p in patterns for x in ("-k", p)]
        try:
            r = _run_group(cmd, str(work), timeout)
        except subprocess.TimeoutExpired:
            return False, f"{t}: timeout"
        if r.returncode != 0:  # the tail says why (a file the copy lacks: add it with --copy)
            return False, f"{t}: exit {r.returncode}: {(r.stdout + r.stderr)[-1500:]}"
        if re.search(r"Ran 0 tests", r.stderr):
            return False, f"{t}: ran 0 tests"
    return True, "ok"


def mutant_limit(baseline_s: float, timeout: float | None) -> float:
    """A mutant's time limit: three times the unmutated run, at least 10 s, at most --timeout
    when given. No fixed cap by default: on a loaded machine a whole test file ran past the old
    120 s, and slow mutants were cut off and counted as killed (2026-12-06)."""
    limit = max(10.0, 3 * baseline_s)
    return limit if timeout is None else min(timeout, limit)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--test", action="append", required=True)
    ap.add_argument("--lines")
    ap.add_argument("--base")
    ap.add_argument("--overlay")
    ap.add_argument("--copy", action="append")
    ap.add_argument("--root")
    ap.add_argument("--timeout", type=int)
    # --max, --jobs, --budget: unset = this machine's budgets (compute_profile.py, Pangea item 30).
    ap.add_argument("--max", type=int)
    ap.add_argument("-k", dest="patterns", action="append", default=[])
    ap.add_argument("--jobs", type=int)
    ap.add_argument("--budget", type=int)
    a = ap.parse_args(argv)
    atexit.register(_kill_all_groups)
    if argv is None:  # run as a program: a stop (TERM/HUP/INT) also ends every test run
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, lambda s, f: (_kill_all_groups(), sys.exit(128 + s)))
    start = time.monotonic()
    result = {"file": a.file, "tests": a.test}
    try:
        root = Path(a.root).resolve() if a.root else Path(subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip() or ".").resolve()
        fill_budgets(a, root)
        result["budgets"] = {"max": a.max, "jobs": a.jobs, "budget_s": a.budget}
        target = (root / a.file).resolve()
        if not target.is_relative_to(root) or target.suffix != ".py" or not target.is_file():
            raise Fail("--file must be an existing .py file inside the root")
        for t in a.test:
            tp = (root / t).resolve()
            overlay_t = Path(a.overlay).resolve() / t if a.overlay else None
            if not tp.is_relative_to(root) or not (tp.is_file() or (overlay_t and overlay_t.is_file())):
                raise Fail(f"--test {t}: not a file in the root or the overlay")
        if a.lines and a.base:
            raise Fail("give --lines or --base, not both")
        if a.timeout is not None and a.timeout < 1:
            raise Fail("--timeout must be at least 1 second")  # 0 would time out, so "kill", every mutant
        source = target.read_text(encoding="utf-8")
        all_lines = set(range(1, source.count("\n") + 2))
        lines = parse_lines(a.lines) if a.lines else changed_lines(root, a.file, a.base) if a.base else all_lines
        cands = candidates(ast.parse(source), lines)
        result["scoped_lines"] = len(lines & all_lines)
        result["mutants_found"] = len(cands)
        cands = cands[: a.max]
        with tempfile.TemporaryDirectory(prefix="mutate-") as tmp:
            work = Path(tmp)
            near = [] if a.copy or Path(a.file).parent == Path(".") else [Path(a.file).parent.as_posix()]
            copy_repo(root, work, a.copy or DEFAULT_COPY + near, [a.file, *a.test])  # its siblings: what it imports
            if a.overlay:
                ov = Path(a.overlay).resolve()
                if not ov.is_dir():
                    raise Fail("--overlay must be a folder")
                for p in ov.rglob("*"):
                    if p.is_file():
                        (work / p.relative_to(ov)).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, work / p.relative_to(ov))
            # No run, unmutated or mutant, may take more than the whole budget (60 s at least):
            # past it, no mutant could finish, and a hung one would outlive the job.
            cap = a.timeout if a.timeout is not None else max(a.budget, 60)
            t0 = time.monotonic()
            ok, detail = run_tests(work, a.test, cap, a.patterns)
            if not ok:
                raise Fail(f"tests fail before any mutation ({detail}): fix or report them first")
            limit = mutant_limit(time.monotonic() - t0, cap)
            jobs = max(1, min(a.jobs, len(cands) or 1))
            copies = [work] + [Path(tmp + f"-{n}") for n in range(1, jobs)]
            for c in copies[1:]:
                shutil.copytree(work, c, symlinks=True)
            free = list(copies)
            outcome = {}

            def one(i):
                index, kind, ln = cands[i]
                if time.monotonic() - start > a.budget:
                    outcome[i] = "untested"
                    return
                c = free.pop()  # list.pop/append are atomic under the GIL
                try:
                    mutated, desc = apply(source, index, kind)
                    (c / a.file).write_text(mutated, encoding="utf-8")
                    passed, why = run_tests(c, a.test, limit, a.patterns)
                    outcome[i] = ({"line": ln, "kind": kind.split(":")[0], "mutation": desc} if passed
                                  else "timeout" if why.endswith(": timeout") else "killed")
                finally:
                    (c / a.file).write_text(source, encoding="utf-8")
                    free.append(c)

            try:
                with ThreadPoolExecutor(max_workers=jobs) as pool:
                    list(pool.map(one, range(len(cands))))
            finally:
                for c in copies[1:]:
                    shutil.rmtree(c, ignore_errors=True)
        survived = [outcome[i] for i in range(len(cands)) if isinstance(outcome.get(i), dict)]
        by_timeout = sum(1 for v in outcome.values() if v == "timeout")
        killed = by_timeout + sum(1 for v in outcome.values() if v == "killed")  # a timeout kills, reported apart
        untested = [{"line": cands[i][2], "kind": cands[i][1].split(":")[0]} for i in range(len(cands))
                    if outcome.get(i) == "untested"]
        tested = len(cands) - len(untested)
        result.update({"mutants_tested": tested, "killed": killed, "killed_by_timeout": by_timeout, "survived": survived, "untested": untested,
                       "score": round(100 * killed / tested, 2) if tested else None,
                       "jobs": jobs, "mutant_timeout_s": round(limit, 1),
                       "seconds": round(time.monotonic() - start, 1)})
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 1 if survived or untested else 0
    except (Fail, OSError, SyntaxError) as exc:
        result["error"] = str(exc)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
