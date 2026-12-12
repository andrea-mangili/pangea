#!/usr/bin/env python3
"""Stop hook: automatic journal checkpoint (event-journal design A, step 4).

At the end of a model turn, asks the model once to append one session block (Pangea item 29 G5) to
the current journal when this session has done work since its last
checkpoint and at least INTERVAL_MIN minutes have passed. Work means:
governed-layer writes outside journal/ in the action-audit log
(>= MIN_WRITES), or a new commit touching a path outside journal/.
The first Stop of a session only records a baseline. Respects
stop_hook_active, so it can never loop; the session state is advanced before
asking, so one request per interval at most. Never writes journal content
itself, never commits, never promotes memory.

First, with `"conversation_language"` in the config, the reply-language check
(_lib/reply_language.py) blocks once when this turn's visible text was in English.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, atomic_write, emit, find_root, iso, journal_path, journal_rel,
    journal_status, load_config, now_local, parse_hhmm, read_stdin_json,
    runtime_dir,
)
from brain_common import is_cloud  # noqa: E402
import reply_language  # noqa: E402
from hook_text import safe_config, text  # noqa: E402

INTERVAL_MIN = 30
MIN_WRITES = 3
SESSION_RE = re.compile(r"[^A-Za-z0-9_-]")


def git(root: Path, *args: str) -> str | None:
    try:
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def work_commits(root: Path, since_head: str | None, head: str | None) -> int:
    """Commits since the baseline that touch a path outside journal/."""
    if not since_head or not head or since_head == head:
        return 0
    out = git(root, "log", "--format=%x00%h", "--name-only", f"{since_head}..{head}")
    if out is None:
        return 0
    count = 0
    for block in out.split("\x00")[1:]:
        files = [f for f in block.splitlines()[1:] if f.strip()]
        if any(not f.startswith("journal/") for f in files):
            count += 1
    return count


def governed_writes(root: Path, cfg, day: dt.date, session_id: str, since: str) -> int:
    log = root / cfg["paths"]["runtime"] / "audit" / f"{day.isoformat()}.jsonl"
    if not log.is_file():
        return 0
    n = 0
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if (isinstance(e, dict) and e.get("session_id") == session_id
                and e.get("action_class") == "local-write-governed-layer"
                and e.get("outcome") != "failure"  # a failed Write/Edit changed nothing
                and e.get("layer") != "journal" and str(e.get("at", "")) > since):
            n += 1
    return n


def current_day(root: Path, cfg, now: dt.datetime) -> dt.date | None:
    day = now.date()
    if now.time() < parse_hhmm(cfg["journal"]["late_night_cutoff"]):
        y = day - dt.timedelta(days=1)
        if journal_status(journal_path(root, cfg, y)) == "open":
            return y
    return day if journal_status(journal_path(root, cfg, day)) == "open" else None


def main() -> int:
    if is_cloud():  # cloud mode R2.3: no checkpoint request, no baseline in a cloud session: the journal stays on the Mac
        return 0
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": text("hook.invalid_input", safe_config(), hook="journal-checkpoint", exc=exc)})
        return 0
    try:
        if event.get("hook_event_name") != "Stop":
            return 0
        active = event.get("stop_hook_active") is True
        root = find_root(event)
        cfg = load_config(root)
        sid = event.get("session_id") if isinstance(event.get("session_id"), str) else ""
        # The language check also runs after another Stop block (the text written in answer
        # to a checkpoint request slipped through: {{OWNER}}, 2026-11-11). A marker keeps it to
        # one language block per chain, so it can never loop.
        marker = (runtime_dir(root, cfg, "checkpoint") / f"lang-{SESSION_RE.sub('_', sid)[:80]}.flag"
                  if sid else None)
        if active and (marker is None or marker.exists()):
            if marker is not None:
                marker.unlink(missing_ok=True)
            return 0
        if not active and marker is not None:
            marker.unlink(missing_ok=True)
        lang_reason = reply_language.check(event, cfg)
        if lang_reason:
            if marker is not None:
                atomic_write(marker, "1", mode=0o600)
            emit({"decision": "block", "reason": lang_reason})
            return 0
        if active:
            return 0
        now = now_local(cfg)
        if not sid:
            return 0
        day = current_day(root, cfg, now)
        if day is None:
            return 0
        state_path = runtime_dir(root, cfg, "checkpoint") / f"{SESSION_RE.sub('_', sid)[:80]}.json"
        head = (git(root, "rev-parse", "--short", "HEAD") or "").strip() or None
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = None
        if not isinstance(state, dict) or "last_at" not in state:
            atomic_write(state_path, json.dumps({"last_at": iso(now), "head": head}), mode=0o600)
            return 0
        last_at = dt.datetime.fromisoformat(state["last_at"])
        if now - last_at < dt.timedelta(minutes=INTERVAL_MIN):
            return 0
        writes = governed_writes(root, cfg, day, sid, state["last_at"])
        commits = work_commits(root, state.get("head"), head)
        if writes < MIN_WRITES and commits == 0:
            return 0
        atomic_write(state_path, json.dumps({"last_at": iso(now), "head": head}), mode=0o600)
        rel = journal_rel(day)
        diary = ""
        if (root / ".brain" / "runtime.nosync" / "diary" / "on").is_file():
            diary = (" The shared diary is on: if any of it could change another brain's work "
                     "(a wiki fact, a working problem, a method, a kernel change), also write one "
                     "entry per item now with python3 .claude/skills/daily-journal/scripts/"
                     "diary_entry.py (AGENTS.md § 6), skipping what the outbox already has.")
        emit({
            "decision": "block",
            "reason": (
                f"[brain journal-checkpoint (Stop hook); state data] Since this session's last "
                f"checkpoint ({last_at.strftime('%H:%M')}) it made {writes} governed writes and "
                f"{commits} commits outside journal/. Once now: append one session block at the "
                f"end of the ## Log of {rel} on what this session did since then, never editing "
                f"earlier lines (a later checkpoint of this session is a new block): a heading "
                f"'### Session {SESSION_RE.sub('_', sid)[:8]}, {now.strftime('%H:%M')}, <topic>', "
                f"then the lines '- Scope: ...', '- Done: ...' (outputs with paths or commits), "
                f"'- Decisions: ...' and '- Carries: ...' (what the next session or day must pick "
                f"up, or none), each item marked observed or declared, skipping what the Log "
                f"already has; then "
                f"commit with brain_push.py run --only {rel}.{diary} If nothing is worth logging, "
                f"stop without writing. No further checkpoint is requested for "
                f"{INTERVAL_MIN} minutes."
            ),
        })
    except BrainError as exc:
        emit({"systemMessage": text("hook.error", safe_config(), hook="journal-checkpoint", exc=exc)})
    except Exception as exc:
        emit({"systemMessage": text("hook.internal_error", safe_config(), hook="journal-checkpoint",
                                    exc=type(exc).__name__)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
