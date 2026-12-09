#!/usr/bin/env python3
"""SessionEnd hook: keep session transcripts past Claude Code's own cleanup.

Copies the ending session's transcript (and its subagents', and the changed
transcripts of sibling sessions, within `transcripts.sweep_seconds`) into
.brain/runtime.nosync/transcripts/, redacted, mode 0600; then prunes copies
older than `transcripts.retention_days` (0 keeps them). Off with
`transcripts.enabled: false` (pruning still runs). Plan 0.3.64 item 22,
migration 0081; logic in _lib/transcripts.py. Never blocks, never prints
transcript content or paths.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import emit, find_root, load_config, read_stdin_json  # noqa: E402
import transcripts  # noqa: E402


def main() -> int:
    started = time.monotonic()
    try:
        event = read_stdin_json()
        root = find_root(event)
        cfg = load_config(root)
        failures = transcripts.archive(root, cfg, event.get("transcript_path"), started)
        transcripts.prune(root, cfg)
        if failures:
            emit({"systemMessage": f"⚠️ brain transcripts: {failures} file non archiviati."})
    except Exception as exc:
        emit({"systemMessage": f"⚠️ brain transcripts: errore interno ({type(exc).__name__})."})
    return 0


if __name__ == "__main__":
    sys.exit(main())
