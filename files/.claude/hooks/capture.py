#!/usr/bin/env python3
"""UserPromptSubmit / PostToolUse / SessionEnd hook: automatic capture.

Appends one sanitized observation per prompt, tool call and session end to
.brain/runtime.nosync/observations/pending/<session>.jsonl (local,
gitignored, mode 0600; secrets redacted before storage). The next session
consolidates them: its first prompt claims ended sessions and gets their
digest (brain-memory § consolidate); at its end, a claim it never marked
done goes back to pending (ob-007). Migration 0040. Never blocks, never
prints prompt content.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import BrainError, emit, find_root, load_config, read_stdin_json  # noqa: E402
from brain_common import is_cloud  # noqa: E402
import observations  # noqa: E402
from hook_text import safe_config, text  # noqa: E402


def main() -> int:
    if is_cloud():  # cloud mode R2.4: nothing written under the runtime folder in a cloud session: the journal stays on the Mac
        return 0
    try:
        event = read_stdin_json()
        root = find_root(event)
        cfg = load_config(root)
        key = observations.session_key(event.get("session_id"))
        name = event.get("hook_event_name")
        earlier = name == "UserPromptSubmit" and key is not None and observations.has_prompt(root, cfg, key)
        recorded = observations.record(root, cfg, event)  # False for an empty prompt or capture disabled
        if name == "SessionEnd" and key is not None:
            observations.release(root, cfg, key)
        if name == "UserPromptSubmit" and recorded and not earlier:  # personal-brain/ob-007: empty prompt is not first
            block = observations.offer(root, cfg, key)
            if block:
                emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": block}})
    except BrainError as exc:
        emit({"systemMessage": text("capture.error", safe_config(), exc=exc)})
    except Exception as exc:
        emit({"systemMessage": text("capture.internal_error", safe_config(), exc=type(exc).__name__)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
