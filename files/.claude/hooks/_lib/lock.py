#!/usr/bin/env python3
"""One writer per bulk surface: an atomic mkdir lock with an expiry (a lease).

Migration 0017 (brain-corrections item 6). `os.mkdir` is atomic, so exactly
one caller creates `<locks>/<name>.lock/`; it writes `owner.json` (name,
owner, pid, started_at). A lock older than its TTL (default 30 minutes) is
stale: the next caller takes it over, under a short-lived `.takeover` guard so
two takers cannot both win, and appends a line to `<locks>/takeovers.log`.
A lock held in-process (`held()`, or `acquire(..., pid_bound=True)`) is also
stale as soon as its pid is gone, so a crashed or killed pusher does not block
every commit until the TTL (personal-brain/ob-025). A CLI acquire is not pid-bound:
its process exits at once while the session keeps the lock, so only the TTL frees it.
The pid probe counts only inside the holder's PID namespace (recorded on Linux): a
sandbox that unshares it would see every live outside holder as gone.
Not fencing tokens: one machine, one human (proposal § 4).

Used by brain_push.py run and journal_state.py finalize-close
(in-process), and by the working-memory compaction through the CLI:
  python3 .claude/hooks/_lib/lock.py acquire working-memory --owner <session>
  python3 .claude/hooks/_lib/lock.py release working-memory --owner <session>
  python3 .claude/hooks/_lib/lock.py status
Prints JSON; exit 0 acquired/released, 3 held by someone else.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

DEFAULT_TTL_MIN = 30
GUARD_TTL_S = 60
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


class LockHeld(Exception):
    def __init__(self, info: dict):
        super().__init__(f"lock {info.get('name')} held by {info.get('owner')} "
                         f"(pid {info.get('pid')}, since {info.get('started_at')})")
        self.info = info


def locks_dir(root: Path) -> Path:
    """<runtime>/locks of the brain at `root` (private, confined)."""
    from brain_common import load_config, runtime_dir
    return runtime_dir(root, load_config(root), "locks")


def _iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _read(d: Path) -> dict:
    try:
        info = json.loads((d / "owner.json").read_text(encoding="utf-8"))
        if isinstance(info, dict):
            return info
    except (OSError, ValueError):
        pass
    try:  # crashed between mkdir and owner.json: age from the directory itself
        return {"name": d.name[:-5], "owner": "unknown", "pid": None, "started_ts": d.stat().st_mtime}
    except OSError:
        return {}


def _age(info: dict, now: float) -> float:
    return now - float(info.get("started_ts", now))


def _pid_gone(pid) -> bool:
    """True only when no process has this pid; unknown or not ours counts as alive."""
    if os.name == "nt":  # signal 0 is CTRL_C_EVENT there: os.kill sends a console event, it does not probe
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return True
    except (OSError, TypeError, ValueError, OverflowError):
        return False
    return False


def _pid_ns():
    """This process's PID namespace on Linux ('pid:[4026531836]'); None where there is no /proc (macOS)."""
    try:
        return os.readlink("/proc/self/ns/pid")
    except (OSError, AttributeError):
        return None


def _same_pid_space(info: dict) -> bool:
    """A pid probe means something only inside the holder's PID namespace. A Linux sandbox that unshares it
    sees every outside holder as gone, so a lock from another namespace, or one that did not record its
    namespace while this caller has one, is freed by its TTL only. On Linux an unreadable namespace (no /proc
    in the sandbox) proves nothing, so it is never a match."""
    ns = _pid_ns()
    if ns is None and sys.platform.startswith("linux"):
        return False
    return info.get("pid_ns") == ns


def _stale_reason(info: dict, now: float, ttl_s: float):
    """'expired', 'dead-pid' or None (still held)."""
    if _age(info, now) >= ttl_s:
        return "expired"
    if info.get("pid_bound") and info.get("pid") and _same_pid_space(info) and _pid_gone(info["pid"]):
        return "dead-pid"
    return None


def _take_over(base: Path, d: Path, ttl_s: float, now: float, owner: str) -> bool:
    """Remove a stale lock under a guard; True if this caller removed it."""
    guard = base / f"{d.name}.takeover"
    try:
        os.mkdir(guard)
    except FileExistsError:
        try:
            if now - guard.stat().st_mtime > GUARD_TTL_S:  # a taker crashed mid-takeover
                os.rmdir(guard)
        except OSError:
            pass
        return False
    try:
        info = _read(d)  # re-check inside the guard: someone may have retaken it
        reason = _stale_reason(info, now, ttl_s) if info else None
        if not reason:
            return False
        shutil.rmtree(d, ignore_errors=True)
        with (base / "takeovers.log").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"at": _iso(now), "lock": d.name, "taken_by": owner,
                                  "stale_owner": info.get("owner"), "stale_pid": info.get("pid"),
                                  "stale_since": info.get("started_at"), "reason": reason}) + "\n")
        return True
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(guard)


def acquire(base: Path, name: str, owner: str = "", ttl_min: float = DEFAULT_TTL_MIN,
            now: float | None = None, pid_bound: bool = False) -> dict:
    if not NAME_RE.match(name):
        raise ValueError(f"bad lock name {name!r}")
    now = time.time() if now is None else now
    owner = owner or f"pid-{os.getpid()}"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"{name}.lock"
    taken_over = False
    try:
        os.mkdir(d)
    except FileExistsError:
        info = _read(d)
        if not _stale_reason(info, now, ttl_min * 60) or not _take_over(base, d, ttl_min * 60, now, owner):
            raise LockHeld(info or {"name": name}) from None
        taken_over = True
        try:
            os.mkdir(d)
        except FileExistsError:
            raise LockHeld(_read(d)) from None
    info = {"name": name, "owner": owner, "pid": os.getpid(), "started_ts": now,
            "started_at": _iso(now), "ttl_min": ttl_min, "pid_bound": bool(pid_bound), "pid_ns": _pid_ns()}
    (d / "owner.json").write_text(json.dumps(info), encoding="utf-8")
    return {**info, "taken_over": taken_over}


def release(base: Path, name: str, owner: str = "") -> bool:
    """Release if `owner` (default: this pid's owner name) holds it; False otherwise."""
    d = base / f"{name}.lock"
    info = _read(d)
    if not info or info.get("owner") != (owner or f"pid-{os.getpid()}"):
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True


@contextlib.contextmanager
def held(base: Path, name: str, owner: str = "", ttl_min: float = DEFAULT_TTL_MIN):
    info = acquire(base, name, owner, ttl_min, pid_bound=True)
    try:
        yield info
    finally:
        release(base, name, info["owner"])


def status(base: Path, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    out = []
    for d in sorted(base.glob("*.lock")) if base.is_dir() else []:
        info = _read(d)
        out.append({**info, "age_min": round(_age(info, now) / 60, 1)})
    return out


def main(argv: list[str]) -> int:
    import argparse
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["acquire", "release", "status"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--owner", default="")
    ap.add_argument("--ttl", type=float, default=DEFAULT_TTL_MIN)
    ap.add_argument("--root")
    a = ap.parse_args(argv)
    from brain_common import find_root
    base = locks_dir(Path(a.root).resolve() if a.root else find_root())
    if a.cmd == "status":
        print(json.dumps({"locks": status(base)}, ensure_ascii=False))
        return 0
    if not a.name:
        ap.error("name required")
    if a.cmd == "acquire":
        try:
            print(json.dumps({"ok": True, **acquire(base, a.name, a.owner, a.ttl)}, ensure_ascii=False))
            return 0
        except LockHeld as exc:
            print(json.dumps({"ok": False, "held": exc.info}, ensure_ascii=False))
            return 3
    ok = release(base, a.name, a.owner)
    print(json.dumps({"ok": ok, **({} if ok else {"error": "not held by this owner"})}))
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
