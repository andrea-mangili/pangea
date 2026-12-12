#!/usr/bin/env python3
"""SessionEnd hook: keep session transcripts past Claude Code's own cleanup.

Copies the ending session's transcript (and its subagents', and the changed
transcripts of sibling sessions, within `transcripts.sweep_seconds`) into
.brain/runtime.nosync/transcripts/, redacted, mode 0600; then prunes copies
older than `transcripts.retention_days` (0 keeps them). Off with
`transcripts.enabled: false` (pruning still runs). Plan 0.3.64 item 22,
migration 0081; logic in _lib/transcripts.py. Never blocks, never prints
transcript content or paths. Also appends the session's token use per model
(_lib/usage.py, evals-observability R4), whether or not archiving is on.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import emit, find_root, load_config, log_hook_error, read_stdin_json  # noqa: E402
import transcripts  # noqa: E402
import usage  # noqa: E402
from hook_text import safe_config, text  # noqa: E402


def main() -> int:
    started = time.monotonic()
    warnings: list = []
    try:
        event = read_stdin_json()
        root = find_root(event)
        cfg = load_config(root)
        usage.record(root, cfg, event, warnings)  # never raises
        failures = transcripts.archive(root, cfg, event.get("transcript_path"), started)
        transcripts.prune(root, cfg)
        if failures:
            warnings.append(text("transcripts.not_archived", cfg, n=failures))
    except Exception as exc:
        warnings.append(text("transcripts.internal_error", safe_config(), exc=type(exc).__name__))
    if warnings:  # one JSON object on stdout; each warning still reaches the hook-error log
        for w in warnings[1:]:
            log_hook_error(w[len("⚠️ brain "):].split(":", 1)[0], w)
        emit({"systemMessage": " ".join(warnings)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
