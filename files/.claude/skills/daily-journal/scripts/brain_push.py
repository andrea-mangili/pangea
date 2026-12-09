#!/usr/bin/env python3
"""Commit and push the brain behind blocking pre-checks (scope § 19, AGENTS.md § 13).

Usage (from the brain root, as a bare command: it is in sandbox.excludedCommands):
  brain_push.py check [--expect-head SHA]
  brain_push.py run [--expect-head SHA] [--only PATH ...] -m "<subject>" [-m "<paragraph>" ...]

run waits up to LOCK_WAIT_S (5 min) for a parallel session's push to end, so
a caller sets its tool timeout above that (Claude Code Bash: timeout 600000).

--only: commit just these paths (repeatable; a directory covers its
contents). Use it whenever a parallel session of this brain is live
(`ListAgents`): changes outside the list are its work and stay unstaged.

--expect-head: the HEAD this session last saw (its own last commit, or HEAD
at session start). A mismatch means another session committed meanwhile:
the check fails and nothing is staged (learn-020).

`check` is the dry run: it runs every pre-check and lists the would-be commit
set without touching the index. `run` runs the same pre-checks, stages
everything (`git add -A`), re-checks the staged set, commits if anything
changed, and (in `push` mode) pushes the current branch and verifies that the
remote branch equals HEAD. On a refusal after staging the index is reset
(`git reset -q`).

Git mode (from `.brain/config.md`): `push` when `git.push_on_close` is true;
`local` when it is not but `git.commit_on_close` is true (a brain without a
remote: commit only, never push); `off` otherwise (stop switch; every run is
refused).

Blocking pre-checks: the mode is not `off` (switch); HEAD is on a branch;
brain_lint --pre-push has no errors (secret scan, iCloud conflicts, git fsck);
no forbidden path is tracked or in the commit set (runtime, auto memory, local
settings, secret-like files, `sensitivity: restricted`). In `push` mode also:
the push remote URL equals `git.remote_url`; the remote is private
(`gh api repos/…`) when `git.require_private_remote`.

Output is JSON on stdout; exit 0 on success, 1 on refusal or failure, 2 on
usage error. Never force-pushes, never rewrites history.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3] / "hooks" / "_lib"))
sys.path.insert(0, str(HERE.parents[2] / "brain-lint" / "scripts"))

from brain_common import BrainError, find_root, is_cloud, load_config, now_local, parse_frontmatter  # noqa: E402
from secret_patterns import SECRET_FILE_RE  # noqa: E402
import brain_lint  # noqa: E402
import test_run  # noqa: E402
import lock  # noqa: E402

LOCK_WAIT_S = 300  # how long a push waits for a parallel session's push before refusing
LOCK_POLL_S = 5

FORBIDDEN_PREFIXES = (".brain/runtime.nosync/", "memory/auto/")
FORBIDDEN_FILES = {".claude/settings.local.json", "CLAUDE.local.md"}
GITHUB_RE = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


class PushError(Exception):
    pass


def out(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return code


def git(root, *args, check=True, timeout=120):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        lines = (r.stdout + r.stderr).strip().splitlines()
        raise PushError(f"git {args[0]} failed (exit {r.returncode}): " + " | ".join(lines[:5]))
    return r


def remote_visibility(remote_url):
    """Repository visibility from GitHub (`PRIVATE`, `PUBLIC`, `INTERNAL`)."""
    m = GITHUB_RE.search(remote_url)
    if not m:
        raise PushError(f"cannot verify visibility: not a GitHub remote ({remote_url})")
    # REST, not `gh repo view`: GraphQL is refused in Claude Code cloud sessions (2026-10-11).
    try:
        r = subprocess.run(["gh", "api", f"repos/{m.group(1)}", "--jq", ".visibility"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PushError(f"gh api failed: {exc}")
    if r.returncode != 0:
        lines = (r.stdout + r.stderr).strip().splitlines()
        raise PushError(f"gh api failed (exit {r.returncode}): " + " | ".join(lines[:3]))
    return r.stdout.strip().upper()


def same_remote(a, b):
    """Remote URLs equal up to a trailing `.git` or slash (cloud clones drop `.git`)."""
    norm = lambda u: re.sub(r"(\.git)?/?$", "", (u or "").strip())
    return bool(a) and norm(a) == norm(b)


def under(path, only):
    """True when `only` is empty or `path` equals or lies under one of its entries."""
    return not only or any(path == o.rstrip("/") or path.startswith(o.rstrip("/") + "/") for o in only)


def change_set(root, only=None):
    """Paths `git add -A` would stage: [(XY, path)]; renames appear as delete + add.
    With `only`, just the paths under those entries (learn-045: parallel sessions)."""
    raw = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames").stdout
    parts, items, i = raw.split("\0"), [], 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if not entry:
            continue
        xy, path = entry[:2], entry[3:]
        if "R" in xy or "C" in xy:
            i += 1  # the original path follows
        if under(path, only):
            items.append((xy, path))
    return items


def forbidden_reasons(root, paths):
    """One message per path that must never be committed."""
    found = []
    for rel in paths:
        if rel.startswith(FORBIDDEN_PREFIXES) or rel in FORBIDDEN_FILES:
            found.append(f"local state: {rel}")
        elif SECRET_FILE_RE.search(rel):
            found.append(f"secret-like file: {rel}")
        elif rel.endswith(".md") and (root / rel).is_file():
            try:
                fm, _ = parse_frontmatter((root / rel).read_text(encoding="utf-8"))
            except (BrainError, UnicodeDecodeError, OSError):
                continue
            if fm and str(fm.get("sensitivity", "")).strip() == "restricted":
                found.append(f"sensitivity restricted: {rel}")
    return found


def git_mode(cfg):
    """`push`, `local` (commit without a remote) or `off` (stop switch)."""
    g = cfg.get("git", {})
    if g.get("push_on_close") is True:
        return "push"
    return "local" if g.get("commit_on_close") is True else "off"


def size_log_detail(root, cfg, changes):
    """(ok, detail) of the `size_log` check, or None when it does not apply (migration 0079):
    a commit holding production code must add a row to the review size log."""
    review = cfg.get("review") if isinstance(cfg.get("review"), dict) else {}
    rel, code_paths = review.get("size_log"), review.get("code_paths")
    if not isinstance(rel, str) or not rel or not (root / rel).is_file() or not isinstance(code_paths, list):
        return None

    def production(path):
        parts = Path(path).parts
        return (path.endswith(".py") and "__pycache__" not in parts and not parts[-1].startswith("test_")
                and "tests" not in parts[:-1]
                and any(parts[:len(Path(c).parts)] == Path(c).parts for c in code_paths if isinstance(c, str)))

    if not any(production(p) and "D" not in xy for xy, p in changes):
        return None
    xy = next((x for x, p in changes if p == rel), None)
    if xy == "??":
        rows = [ln for ln in (root / rel).read_text(encoding="utf-8").splitlines() if ln.startswith("| 2")]
    elif xy is not None:
        rows = [ln for ln in git(root, "diff", "--no-color", "HEAD", "--", rel).stdout.splitlines() if ln.startswith("+| 2")]
    else:
        rows = []
    return (True, f"{len(rows)} new size-log row(s)") if rows else (
        False, f"code change without a new row in {rel}: run code_size_log.py add")


def precheck(root, cfg, expect_head=None, only=None):
    """Run every blocking pre-check; returns (checks, context)."""
    g = cfg.get("git", {})
    checks, ctx = [], {"git_mode": git_mode(cfg)}

    def add(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    if expect_head:  # learn-020: another session committed since this one last saw HEAD
        head = git(root, "rev-parse", "HEAD", check=False).stdout.strip()
        exp = expect_head.strip().lower()
        add("expected_head", len(exp) >= 7 and head.startswith(exp),
            f"HEAD {head[:7]}" + ("" if head.startswith(exp) else
                                  f", expected {exp[:7]}: another session committed? stop and ask {{OWNER}}"))

    add("switch", ctx["git_mode"] != "off", {
        "push": "git.push_on_close is true",
        "local": "git.push_on_close is not true; git.commit_on_close is true (commit only, no push)",
        "off": "git.push_on_close and git.commit_on_close are not true"}[ctx["git_mode"]])
    branch = git(root, "symbolic-ref", "--short", "-q", "HEAD", check=False).stdout.strip()
    ctx["branch"] = branch
    add("branch", bool(branch), branch or "detached HEAD")
    if is_cloud():  # cloud mode R3.1: a cloud session never commits or pushes main; the Mac merges it
        ctx["cloud_main"] = branch == "main"
        add("cloud_mode", not ctx["cloud_main"], CLOUD_MAIN if ctx["cloud_main"] else
            f"cloud session on {branch or 'detached HEAD'}: pushes this branch, the Mac merges it")
    remote = g.get("push_remote") or "origin"
    ctx["remote"] = remote
    url = git(root, "remote", "get-url", remote, check=False).stdout.strip()
    expected = g.get("remote_url")
    if ctx["git_mode"] != "local":
        ok = same_remote(url, expected)
        add("remote_url", ok, url if ok else f"{remote} is {url or 'missing'}, config expects {expected}")
    try:
        errors, warnings = brain_lint.check(root, False, now_local(cfg).date(), pre_push=True)
        add("brain_lint", not errors, f"{len(errors)} errors, {len(warnings)} warnings"
            + ("".join(f"; {e}" for e in errors[:5])))
    except Exception as exc:  # a crashing lint is a failed check
        add("brain_lint", False, f"lint crashed: {exc}")
    if ctx["git_mode"] == "local":  # nothing leaves the machine: no remote checks
        pass
    elif g.get("require_private_remote", True):
        try:
            vis = remote_visibility(url or expected or "")
            add("private_remote", vis == "PRIVATE", vis)
        except PushError as exc:
            add("private_remote", False, str(exc))
    else:
        add("private_remote", True, "not required by config")
    tracked = [p for p in git(root, "ls-files", "-z").stdout.split("\0") if p]
    changes = change_set(root, only)
    ctx["changes"] = changes
    if only:
        others = len(change_set(root)) - len(changes)
        add("only", True, f"{len(changes)} paths in scope, {others} left out (other sessions' work)")
    bad = forbidden_reasons(root, sorted(set(tracked) | {p for _, p in changes}))
    add("commit_set", not bad, "; ".join(bad[:10]) or f"{len(changes)} changed paths")
    tests = cfg.get("tests") if isinstance(cfg.get("tests"), dict) else {}
    required = tests.get("required_for") or []
    if required and any(under(p, required) for _, p in changes):  # migration 0049
        passed = test_run.has_full_pass(root, cfg)
        add("tests", passed, "the last full suite run of these files passed" if passed else
            "these files have no passing full run in the ledger: run test_run.py")
    size = size_log_detail(root, cfg, changes)
    if size is not None:
        add("size_log", *size)
    return checks, ctx


CLOUD_MAIN = ("cloud mode: a cloud session does not commit or push main; switch to a session branch "
              "(claude/...), push it, and the Mac merges it into main")


def remote_head(root, remote, branch):
    r = git(root, "ls-remote", remote, f"refs/heads/{branch}", timeout=120)
    return (r.stdout.split() or [None])[0]


def cmd_check(root, cfg, a):
    checks, ctx = precheck(root, cfg, a.expect_head, a.only)
    ok = all(c["ok"] for c in checks)
    return out({"ok": ok, "mode": "check", "git_mode": ctx["git_mode"], "checks": checks,
                "branch": ctx["branch"], "paths": [f"{xy} {p}" for xy, p in ctx["changes"]]},
               0 if ok else 1)


def cmd_run(root, cfg, a):
    """One pusher at a time: the `git` lock (migration 0017). A push held by a parallel
    session is waited for, up to LOCK_WAIT_S, then refused naming the holder (2026-11-22)."""
    base, owner, start = lock.locks_dir(root), f"brain_push-{os.getpid()}", time.monotonic()
    while True:
        try:  # only taking the lock is retried: _run never runs twice
            info = lock.acquire(base, "git", owner, pid_bound=True)
            break
        except lock.LockHeld as exc:
            waited = time.monotonic() - start
            if waited >= LOCK_WAIT_S:
                return out({"ok": False, "mode": "run", "refused": "another commit/push is running",
                            "held": exc.info, "waited_s": round(waited, 1)}, 1)
            time.sleep(min(LOCK_POLL_S, max(LOCK_WAIT_S - waited, 0)))
    try:
        return _run(root, cfg, a, round(time.monotonic() - start, 1))
    finally:
        lock.release(base, "git", info["owner"])


def _run(root, cfg, a, waited_s=0.0):
    checks, ctx = precheck(root, cfg, a.expect_head, a.only)
    result = {"ok": False, "mode": "run", "git_mode": ctx["git_mode"], "checks": checks,
              "commit": None, "pushed": False, "waited_s": waited_s}
    if ctx.get("cloud_main"):
        result["refused"] = CLOUD_MAIN
        return out(result, 1)
    if not all(c["ok"] for c in checks):
        result["problems"] = [f"{c['check']}: {c['detail']}" for c in checks if not c["ok"]]
        return out(result, 1)
    changes, remote, branch = ctx["changes"], ctx["remote"], ctx["branch"]
    if changes:
        if not a.message:
            return out({"ok": False, "error": "changes to commit: -m is required"}, 2)
        git(root, "add", "-A", "--", *(a.only or ["."]))
        staged = [p for p in git(root, "diff", "--cached", "--name-only", "--no-renames", "-z").stdout.split("\0") if p]
        bad = forbidden_reasons(root, staged)
        if bad or set(staged) != {p for _, p in changes}:
            git(root, "reset", "-q")
            result["problems"] = bad or ["staged set differs from the checked set (concurrent change?)"]
            return out(result, 1)
        msg = []
        for m in a.message:
            msg += ["-m", m]
        git(root, "commit", "-q", *msg)
        result["commit"] = git(root, "rev-parse", "--short", "HEAD").stdout.strip()
        result["committed_paths"] = len(staged)
    if ctx["git_mode"] == "local":
        result["ok"] = True
        return out(result, 0)
    head = git(root, "rev-parse", "HEAD").stdout.strip()
    if remote_head(root, remote, branch) != head:
        last = None
        for _ in range(2):  # the first SSH push after idle has failed once (2026-09-28)
            r = git(root, "push", remote, branch, check=False, timeout=180)
            if r.returncode == 0:
                last = None
                break
            last = " | ".join((r.stdout + r.stderr).strip().splitlines()[:5])
        if last:
            result["problems"] = [f"git push failed: {last}"]
            return out(result, 1)
        result["pushed"] = True
    rh = remote_head(root, remote, branch)
    result["remote_head"] = (rh or "")[:7]
    result["ok"] = rh == head
    if not result["ok"]:
        result["problems"] = [f"remote {remote}/{branch} is {rh}, HEAD is {head}"]
    return out(result, 0 if result["ok"] else 1)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    r = sub.add_parser("run")
    r.add_argument("-m", "--message", action="append", default=[])
    for p in (c, r):
        p.add_argument("--expect-head", metavar="SHA",
                       help="refuse unless HEAD starts with SHA (>= 7 chars): the HEAD this session last saw")
        p.add_argument("--only", metavar="PATH", action="append", default=[],
                       help="commit only these paths (repeatable; a directory covers its contents); "
                            "other changes are left to the parallel sessions that own them")
    a = ap.parse_args(argv)
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        cfg = load_config(root)
        return {"check": cmd_check, "run": cmd_run}[a.cmd](root, cfg, a)
    except (BrainError, PushError, subprocess.TimeoutExpired) as exc:
        return out({"ok": False, "error": str(exc)}, 1)


if __name__ == "__main__":
    sys.exit(main())
