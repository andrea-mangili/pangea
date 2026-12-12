#!/usr/bin/env python3
"""Stop / SessionEnd hook: finish only pending journal actions.

Stop: if this session has a valid journal action record that is not completed
(open briefing not consumed, or a close whose journal is still close-pending),
request exactly one continuation per action record. Respects stop_hook_active,
so it can never loop. SessionEnd: diagnostics only (cannot block).
Never promotes candidates, never edits journal content.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, append_line, atomic_write, confine, emit, find_root, iso,
    journal_status, list_actions, load_config, now_local, read_stdin_json,
    runtime_dir,
)
from brain_common import is_cloud  # noqa: E402
from hook_text import safe_config, text  # noqa: E402


def unfinished(root, cfg, now, session_id):
    out = []
    for _, rec, reason in list_actions(root, cfg, now):
        if reason != "ok" or not rec or rec["session_id"] != session_id:
            continue
        if rec["status"] in ("completed", "abandoned"):
            continue
        if rec["event"] == "open" and rec["status"] == "pending":
            out.append(rec)
        elif rec["event"] == "close":
            state = journal_status(confine(root, rec["journal_path"]))
            if state == "close-pending":
                out.append(rec)
    return out


def main() -> int:
    if is_cloud():  # cloud mode R2.3: never blocks or continues a Stop in a cloud session: the journal stays on the Mac
        return 0
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": text("hook.invalid_input", safe_config(), hook="journal-guard", exc=exc)})
        return 0
    try:
        root = find_root(event)
        cfg = load_config(root)
        now = now_local(cfg)
        name = event.get("hook_event_name")
        session_id = event.get("session_id") if isinstance(event.get("session_id"), str) else "unknown-session"
        pending = unfinished(root, cfg, now, session_id)
        if name == "SessionEnd":
            if pending:
                log = runtime_dir(root, cfg, "guard") / "session-end.jsonl"
                append_line(log, json.dumps({
                    "at": iso(now), "session_id": session_id,
                    "unfinished": [{"action_id": r["action_id"], "event": r["event"],
                                    "local_date": r["local_date"], "status": r["status"]} for r in pending],
                }))
            return 0
        if name != "Stop":
            return 0
        if event.get("stop_hook_active") is True:
            return 0
        for rec in pending:
            marker = runtime_dir(root, cfg, "guard") / f"continued-{rec['action_id']}"
            if atomic_write(marker, iso(now) + "\n", mode=0o600, exclusive=True):
                what = ("the opening briefing" if rec["event"] == "open"
                        else "the closing of the journal")
                emit({
                    "decision": "block",
                    "reason": (
                        f"[brain journal-guard; state data] {what} for {rec['local_date']} is still "
                        f"pending (action record {rec['action_id']}, status {rec['status']}). "
                        f"Per AGENTS.md §9 and the daily-journal skill, complete it once now, or "
                        f"tell {{OWNER}} briefly why it cannot be completed. The guard will not "
                        f"request another continuation for this record."
                    ),
                })
                return 0
        return 0
    except BrainError as exc:
        emit({"systemMessage": text("hook.error", safe_config(), hook="journal-guard", exc=exc)})
    except Exception as exc:
        emit({"systemMessage": text("hook.internal_error", safe_config(), hook="journal-guard",
                                    exc=type(exc).__name__)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
