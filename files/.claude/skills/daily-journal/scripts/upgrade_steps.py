#!/usr/bin/env python3
"""One-time upgrade steps: data changes a kernel release needs in each brain.

A release replaces kernel files; it never touches a brain's own data (journal,
memory, wiki). When a release changes how that data is laid out, the change
runs here once per brain, with no hand work ({{OWNER}}, 2026-11-26), from the
automatic update (`pangea_update.py`, every full daily check, after the
release check). A brain moved in by `migrate.py` is a Pangea install, so its
first update runs the steps. Each finished step is listed in
`.brain/upgrades-done.json`, committed with the step's own changes, so a
second machine never runs it again.

Rules for a step: deterministic (no model), idempotent, touches only the paths
it returns, never commits a file with uncommitted session changes, and leaves
later upkeep to the brain's own jobs. A step whose prerequisites are missing
(kernel files not here yet), or that finds a session's uncommitted work in the
files it would generate, waits and is not recorded. The commit runs under the
brain's `git` lock (brain_push takes the same one); a held lock defers the step
to the next run. On a failure everything is unstaged, generated files go back
to HEAD, and moves stay on disk for the next run (memory_archive's `pending`).

Steps:
- `0.3.64-memory-layout` (Pangea item 42): topic pages (memories without a
  topic go to `general` until the night job or a session names topics), dead
  memories to <memory>/archive/, <memory>/README.md, and
  <memory>/candidates/.gitkeep removed when that folder holds nothing else
  (other files are kept and named).

Usage: upgrade_steps.py run [--dry-run] [--root DIR]
Prints one JSON object; exit 0 unless the arguments are wrong.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

import lock  # noqa: E402  (the brain's git lock, migration 0017)
from brain_common import load_config  # noqa: E402

DONE = ".brain/upgrades-done.json"
MEM_SCRIPTS = ".claude/skills/brain-memory/scripts"


class Wait(Exception):
    """Not now (prerequisites missing, a session's work in the way): a later run tries again."""


def git(root: Path, *args, check=True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120,
                          check=check)


def script(root: Path, name: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / MEM_SCRIPTS / name), "--root", str(root), *args],
                          capture_output=True, text=True, timeout=240, cwd=str(root))  # 3 calls stay under the caller's 1800 s


def mem_rel(root: Path) -> str:
    """The brain's memory folder (brain-config `paths.memory`), as the memory scripts read it."""
    return str(load_config(root)["paths"]["memory"]).rstrip("/")


def changed_under(root: Path, rel: str) -> list:
    """Paths under `rel` that differ from HEAD (new, changed, deleted; a rename gives both sides)."""
    out = git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--", rel).stdout.split("\0")
    paths, i = [], 0
    while i < len(out):
        e = out[i]
        i += 1
        if len(e) > 3:
            paths.append(e[3:])
            if "R" in e[:2] or "C" in e[:2]:  # -z: the source path follows as its own field
                if i < len(out) and out[i]:
                    paths.append(out[i])
                i += 1
    return sorted(set(paths))


def in_head(root: Path, rel: str) -> bool:
    return git(root, "cat-file", "-e", f"HEAD:{rel}", check=False).returncode == 0


def memory_layout(root: Path, dry: bool, touched: list) -> dict:
    """Item 42. Order: topic pages first (a hand-written page with a generated name stops the step
    before anything moves), then the moves, staged so the README counts them as archived, then
    the README; the empty candidates folder last. Every path written goes into `touched`, so a
    failure can put generated files back and unstage the moves."""
    for name in ("memory_archive.py", "memory_readme.py", "memory_topics.py"):
        if not (root / MEM_SCRIPTS / name).is_file():
            raise Wait(f"{name} not in this kernel yet")
    mem = mem_rel(root)
    busy = changed_under(root, f"{mem}/topics") + changed_under(root, f"{mem}/README.md")
    if busy:  # a session is naming topics or editing the map: never swept into this commit
        raise Wait(f"uncommitted changes in {', '.join(busy[:5])} (a session's work)")
    today = dt.date.today().isoformat()
    cand = root / mem / "candidates"
    keep = sorted(x.name for x in cand.iterdir() if x.name != ".gitkeep") if cand.is_dir() else []
    drop_keep = not keep and in_head(root, f"{mem}/candidates/.gitkeep")  # untracked: not ours to commit
    kept = [f"{mem}/candidates kept, it holds: {', '.join(keep[:10])}"] if keep else []
    if dry:
        p = script(root, "memory_archive.py", "--today", today)
        res = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {}
        moves = res.get("moves") or []
        paths = [m["src"] for m in moves] + [m["dst"] for m in moves] + list(res.get("pending") or [])
        paths += [f"{mem}/candidates/.gitkeep"] if drop_keep else []
        return {"paths": sorted(set(paths)), "notes": [f"{len(moves)} dead memories to archive"] + kept
                + ["README and topic pages rebuilt on the real run"]}
    t = script(root, "memory_topics.py", "build")
    touched += changed_under(root, f"{mem}/topics")
    if t.returncode != 0:
        raise RuntimeError(f"memory_topics: {(t.stdout + t.stderr).strip()[:300]}")
    p = script(root, "memory_archive.py", "--today", today, "--apply")
    try:
        res = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError(f"memory_archive: {(p.stdout + p.stderr).strip()[:300]}") from None
    moves = res.get("moves") or []
    moved = [m["src"] for m in moves] + [m["dst"] for m in moves] + list(res.get("pending") or [])
    touched += moved
    if p.returncode != 0:
        raise RuntimeError(f"memory_archive: {res.get('error') or p.stderr.strip()[:300]}")
    if moved:
        git(root, "add", "-A", "--", *moved)
    r = script(root, "memory_readme.py")
    touched += changed_under(root, f"{mem}/README.md")
    if r.returncode != 0:
        raise RuntimeError(f"memory_readme: {(r.stdout + r.stderr).strip()[:300]}")
    if drop_keep:
        touched.append(f"{mem}/candidates/.gitkeep")
        (cand / ".gitkeep").unlink()
        try:
            cand.rmdir()
        except OSError:
            pass
    held = [f"held: {len(res['held'])}"] if res.get("held") else []
    return {"paths": sorted(set(touched)), "notes": [f"{len(moves)} dead memories archived"] + held + kept}


def undo(root: Path, touched: list) -> None:
    """After a failure: unstage everything; generated files back to HEAD (new ones removed); the
    moves stay on disk, unstaged, for memory_archive's `pending` at the next run."""
    try:
        mem = mem_rel(root)
    except Exception:
        mem = "memory"
    try:  # a script killed mid-write (timeout) left files it never reported; the busy check had them clean
        touched = touched + changed_under(root, f"{mem}/topics") + changed_under(root, f"{mem}/README.md")
    except Exception:
        pass
    paths = sorted(set(touched))
    if paths:
        git(root, "reset", "-q", "--", *paths, check=False)
    for rel in paths:
        if not (rel in (f"{mem}/README.md", f"{mem}/candidates/.gitkeep", DONE) or rel.startswith(f"{mem}/topics/")):
            continue
        if in_head(root, rel):
            git(root, "checkout", "-q", "HEAD", "--", rel, check=False)
        else:
            (root / rel).unlink(missing_ok=True)


STEPS = [("0.3.64-memory-layout", memory_layout)]


def read_done(root: Path) -> dict:
    p = root / DONE
    try:
        d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict) or not isinstance(d.get("steps"), list):
        d = {"steps": []}
    return d


def run(root: Path, dry: bool = False) -> dict:
    root = Path(root).resolve()
    done = read_done(root)
    have = {s.get("id") for s in done["steps"] if isinstance(s, dict)}
    out = {"ran": [], "waiting": [], "deferred": [], "failed": []}
    for sid, fn in STEPS:
        if sid in have:
            continue
        if dry:
            try:
                out["ran"].append({"id": sid, **fn(root, True, [])})
            except Wait as exc:
                out["waiting"].append({"id": sid, "why": str(exc)})
            except Exception as exc:
                out["failed"].append({"id": sid, "why": f"{type(exc).__name__}: {exc}"[:400]})
            continue
        try:
            info = lock.acquire(lock.locks_dir(root), "git", owner=f"upgrade-steps-{os.getpid()}", pid_bound=True)
        except lock.LockHeld as exc:
            out["deferred"].append({"id": sid, "why": f"git lock held by {exc.info.get('owner')}"})
            continue
        touched: list = []
        try:
            res = fn(root, False, touched)
            done["steps"].append({"id": sid, "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")})
            (root / DONE).write_text(json.dumps(done, indent=1) + "\n", encoding="utf-8")
            paths = sorted(set(res["paths"] + [DONE]))
            idx = set(git(root, "ls-files", "-z", "--", *paths).stdout.split("\0"))
            add = [p for p in paths if (root / p).exists() or p in idx]  # a staged deletion is in neither
            if add:
                git(root, "add", "-A", "--", *add)
            git(root, "-c", "core.hooksPath=/dev/null", "commit", "-q", "--only",
                "-m", f"upgrade: {sid} (one-time step)", "-m", "; ".join(res["notes"]), "--", *paths)
            out["ran"].append({"id": sid, **res})
        except Wait as exc:  # raised before any write: nothing to undo, and the files it saw are a session's
            out["waiting"].append({"id": sid, "why": str(exc)})
        except Exception as exc:  # recorded, never raised: the next run retries
            undo(root, touched + [DONE])
            done["steps"] = [s for s in done["steps"] if not (isinstance(s, dict) and s.get("id") == sid)]
            out["failed"].append({"id": sid, "why": f"{type(exc).__name__}: {exc}"[:400]})
        finally:
            lock.release(lock.locks_dir(root), "git", info["owner"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["run"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root")
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else Path(__file__).resolve().parents[4]
    print(json.dumps(run(root, a.dry_run), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
