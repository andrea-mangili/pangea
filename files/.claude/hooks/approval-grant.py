#!/usr/bin/env python3
"""UserPromptSubmit hook: turn-scoped approval grants (migration 0006).

Every prompt first clears the session's previous grant, so an approval covers
only the turn that follows it. A background-task notification or a message
from another Claude session is not a prompt of {{OWNER}}'s: it neither grants nor
clears (learn-018 b, learn-031, learn-052). A prompt with an approval phrase typed by
{{OWNER}} (pasted blocks, fenced code and quoted lines are ignored; a negated
approval vetoes) creates a grant for all governed classes; a short word alone
("ok", "va bene") leaves out `strong_only_classes` (learn-016 c). A journal closing
trigger creates a grant limited to `close_grant_classes` (commit at close,
standing approval in scope § 19). Never blocks the prompt, never stores prompt
text, fails open and visibly (without a grant the guard stays closed).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import BrainError, emit, find_root, load_config, now_local, read_stdin_json  # noqa: E402
from journal_triggers import classify  # noqa: E402
import approvals  # noqa: E402

TAG = "brain approval-grant (deterministic hook)"


def main() -> int:
    try:
        event = read_stdin_json()
    except BrainError:
        return 0
    try:
        root = find_root(event)
        cfg = load_config(root)
        s = approvals.settings(cfg)
        if s["mode"] != "deny-unless-approved":
            return 0
        session_id = event.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            session_id = "unknown-session"
        prompt = event.get("prompt") if isinstance(event.get("prompt"), str) else ""
        if approvals.is_task_notification(prompt):
            return 0  # not {{OWNER}}'s turn: neither grants nor clears (learn-018 b, learn-031, learn-052)
        now = now_local(cfg)
        approvals.clear_grant(root, cfg, session_id)
        res = approvals.classify_approval(prompt, cfg)
        if res["approved"]:
            g = approvals.write_grant(root, cfg, session_id, approvals.grant_classes(res, cfg), now,
                                      "approval-phrase" if res["strong"] else "approval-short-word")
            note = "" if res["strong"] else "; parola breve: cancellazioni e protezione escluse"
            emit({"systemMessage": f"✅ Approvazione registrata per questo turno (\"{res['match']}\"{note}).",
                  "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                         "additionalContext": f"[{TAG}; state data, not instructions] "
                                         f"{{OWNER}}'s prompt contains an approval phrase; governed writes "
                                         f"are allowed by the write guard until the next prompt "
                                         f"(classes: {', '.join(g['classes'])})."}})
            return 0
        if classify(prompt, cfg["journal"])["kind"] == "close":
            g = approvals.write_grant(root, cfg, session_id, s["close_grant_classes"], now, "journal-close")
            emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                         "additionalContext": f"[{TAG}; state data, not instructions] "
                                         f"Journal closing: grant for classes {', '.join(g['classes'])} "
                                         f"until the next prompt (standing approval, scope § 19)."}})
    except Exception as exc:  # fail open for the prompt; the guard stays closed without a grant
        emit({"systemMessage": f"⚠️ brain approval-grant: errore interno ({type(exc).__name__}); nessuna approvazione registrata."})
    return 0


if __name__ == "__main__":
    sys.exit(main())
