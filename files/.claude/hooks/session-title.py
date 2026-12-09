#!/usr/bin/env python3
"""UserPromptSubmit hook: apply the session title the model chose.

The model cannot run /rename. When it knows what a session works on, it writes
one line to `<runtime>/session-title/<session_id>` (CLAUDE.md § Parallel
sessions); at the next prompt this hook returns it as
`hookSpecificOutput.sessionTitle` (same effect as /rename), unless the session
already carries that title. Reads one small file, writes nothing, never blocks.
Fail-open and silent: a missing or invalid file means no rename.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, emit, find_root, load_config, read_stdin_json, runtime_dir,
)

MAX_CHARS = 80
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def main() -> int:
    try:
        event = read_stdin_json()
    except BrainError:
        return 0
    try:
        if event.get("hook_event_name") != "UserPromptSubmit":
            return 0
        session_id = event.get("session_id")
        if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
            return 0
        root = find_root(event)
        cfg = load_config(root)
        path = runtime_dir(root, cfg, "session-title") / session_id
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return 0
        lines = raw.strip().splitlines()
        title = re.sub(r"[\x00-\x1f\x7f]", "", lines[0] if lines else "").strip()[:MAX_CHARS]
        if not title or title == event.get("session_title"):
            return 0
        emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "sessionTitle": title}})
    except Exception:  # noqa: BLE001 - a title is never worth a failed prompt
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
