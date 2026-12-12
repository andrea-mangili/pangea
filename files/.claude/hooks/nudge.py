#!/usr/bin/env python3
"""Stop hook: memory nudge every N turns (Hermes nudge_interval, governed).

Counts this session's turns (Stop events without stop_hook_active). Every
`nudge.memory_every_turns` turns (.brain/config.md; 0 disables) it requests one
continuation asking the model to write memory directly from what {{OWNER}}
corrected or declared since the last check (AGENTS.md § 10, brain-memory
§ write, migration 0038). Never reads the transcript, never edits memory
itself. Defers while a journal action of this session is
unfinished (journal-guard has priority; the close captures memory anyway).
Respects stop_hook_active, so it can never loop. Fail-open and visible.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, atomic_write, emit, find_root, iso, list_actions, load_config,
    now_local, read_stdin_json, runtime_dir, sha256_text,
)
from hook_text import safe_config, text  # noqa: E402

DEFAULT_EVERY = 15


def journal_busy(root, cfg, now, session_id) -> bool:
    for _, rec, reason in list_actions(root, cfg, now):
        if reason == "ok" and rec and rec["session_id"] == session_id \
                and rec["status"] not in ("completed", "abandoned"):
            return True
    return False


def main() -> int:
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": text("hook.invalid_input", safe_config(), hook="nudge", exc=exc)})
        return 0
    try:
        if event.get("hook_event_name") != "Stop" or event.get("stop_hook_active") is True:
            return 0
        root = find_root(event)
        cfg = load_config(root)
        every = (cfg.get("nudge") or {}).get("memory_every_turns", DEFAULT_EVERY)
        if not isinstance(every, int) or isinstance(every, bool) or every <= 0:
            return 0
        now = now_local(cfg)
        session_id = event.get("session_id") if isinstance(event.get("session_id"), str) else "unknown-session"
        state_path = runtime_dir(root, cfg, "nudge") / f"{sha256_text(session_id)[:16]}.json"
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            turns, last = int(state["turns"]), int(state["last_memory_nudge"])
        except (OSError, ValueError, KeyError, TypeError):
            turns, last = 0, 0
        turns += 1
        due = turns - last >= every and not journal_busy(root, cfg, now, session_id)
        if due:
            last = turns
        atomic_write(state_path, json.dumps({"turns": turns, "last_memory_nudge": last,
                                             "updated_at": iso(now)}) + "\n", mode=0o600)
        if due:
            emit({
                "decision": "block",
                "reason": (
                    f"[brain memory-nudge; state data] {every} turns since the last memory check in "
                    f"this session. Per AGENTS.md § 10 and brain-memory § write: "
                    f"if in these turns {{OWNER}} corrected how you work or stated a durable preference, "
                    f"constraint or decision that is not yet in memory/MEMORY.md, write it directly "
                    f"in memory/insights/ with its MEMORY.md line (trust: user-said only when you quote "
                    f"their words in sources, otherwise agent-written). A recurring correction of a "
                    f"procedure goes through brain-memory § correct. If nothing qualifies, end the turn "
                    f"without comment. Never ask {{OWNER}} about this nudge."
                ),
            })
        return 0
    except BrainError as exc:
        emit({"systemMessage": text("hook.error", safe_config(), hook="nudge", exc=exc)})
    except Exception as exc:
        emit({"systemMessage": text("hook.internal_error", safe_config(), hook="nudge", exc=type(exc).__name__)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
