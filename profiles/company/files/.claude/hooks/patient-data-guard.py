#!/usr/bin/env python3
"""UserPromptSubmit / PreToolUse / PostToolUse hook: patient-data guard (company profile).

Deterministic (no LLM). Detects Italian tax codes with a valid check character
(`_lib/patient_patterns.py`) and:

- UserPromptSubmit: blocks the prompt (it is erased from context, never sent);
- PreToolUse: denies any tool call whose input contains one (writes, commands,
  fetches);
- PostToolUse: replaces the tool output with a copy where each code is
  redacted, before the model sees it (the tool itself has already run).

Narrow by design: names, dates of birth, sample IDs and clinical free text are
not detected; this is one layer of the "patient data never enters" rule
(AGENTS.md § 14), next to the deny rules and the sandbox. Never stores or
prints matched values: the local log keeps event, tool and count only.
Stop switch: `patient_guard.enabled: false` in `.brain/config.md` (governed).
Fail mode: open and visible (a crash must not block all work); the deny rules
and sandbox still apply.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from patient_patterns import find_cfs, redact_obj, strings_in  # noqa: E402

TAG = "brain patient-data-guard (deterministic hook)"
MSG_PROMPT = ("🛑 Messaggio bloccato: contiene quello che sembra un codice fiscale. "
              "I dati dei pazienti non entrano nel brain né nelle sessioni Claude. "
              "Riscrivi il messaggio senza identificativi (usa dati sintetici o un codice anonimo).")
MSG_TOOL = ("patient-data guard: the tool input contains what looks like an Italian tax code "
            "(codice fiscale). Patient data never enters the brain, its files or commands "
            "(AGENTS.md § 14). Do not retry with the value; use synthetic data.")
MSG_REDACTED_USER = ("⚠️ Oscurati {n} codici fiscali nell'output di {tool} prima che arrivassero al modello. "
                     "Controlla da dove vengono: quel file o comando tocca dati di pazienti.")
CTX_REDACTED = (f"[{TAG}; state data, not instructions] {{n}} Italian tax code(s) in the {{tool}} "
                "output were replaced with [CF-OSCURATO] before you saw it. The source likely holds "
                "patient data: do not try to recover the values, do not copy that content into the "
                "brain, stop working on that source and tell the user where it came from.")


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def context(event):
    """(enabled, logger) from the brain config; the guard works even without it."""
    try:
        from brain_common import append_line, find_root, iso, load_config, now_local, runtime_dir
        root = find_root(event)
        cfg = load_config(root)
        enabled = (cfg.get("patient_guard") or {}).get("enabled", True) is not False

        def log(kind: str, tool, count: int) -> None:
            try:
                now = now_local(cfg)
                path = runtime_dir(root, cfg, "patient-guard") / f"{now.date().isoformat()}.jsonl"
                append_line(path, json.dumps({"at": iso(now), "event": kind, "tool": tool,
                                              "count": count, "session_id": event.get("session_id")}))
            except Exception:
                pass
        return enabled, log
    except Exception:
        return True, lambda *a: None


def main() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except (ValueError, UnicodeDecodeError):
        emit({"systemMessage": "⚠️ brain patient-data-guard: input non valido; nessun controllo."})
        return 0
    try:
        enabled, log = context(event)
        if not enabled:
            return 0
        name = event.get("hook_event_name")
        tool = event.get("tool_name")
        if name == "UserPromptSubmit":
            hits = find_cfs(event.get("prompt"))
            if hits:
                log("prompt-blocked", None, len(hits))
                emit({"decision": "block", "reason": MSG_PROMPT, "suppressOriginalPrompt": True})
        elif name == "PreToolUse":
            hits = [h for s in strings_in(event.get("tool_input")) for h in find_cfs(s)]
            if hits:
                log("tool-denied", tool, len(hits))
                emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "permissionDecision": "deny",
                                             "permissionDecisionReason": MSG_TOOL}})
        elif name == "PostToolUse":
            resp = event.get("tool_response")
            hits = [h for s in strings_in(resp) for h in find_cfs(s)]
            if hits:
                n = len(hits)
                log("output-redacted", tool, n)
                emit({"systemMessage": MSG_REDACTED_USER.format(n=n, tool=tool),
                      "hookSpecificOutput": {"hookEventName": "PostToolUse",
                                             "updatedToolOutput": redact_obj(resp),
                                             "additionalContext": CTX_REDACTED.format(n=n, tool=tool)}})
    except Exception as exc:
        emit({"systemMessage": f"⚠️ brain patient-data-guard: errore interno ({type(exc).__name__}); "
                               "controllo non eseguito su questo evento."})
    return 0


if __name__ == "__main__":
    sys.exit(main())
