#!/usr/bin/env python3
"""PostToolUse hook: minimized local audit of side-effecting tool calls.

Appends one JSON line per Write/Edit/MultiEdit/NotebookEdit/Bash call to
.brain/runtime.nosync/audit/YYYY-MM-DD.jsonl (local, gitignored, mode 0600).
Also records skill use (name only): Skill tool calls (PostToolUse) and
slash commands typed by {{OWNER}} (UserPromptSubmit, `/name` at the start of
the prompt; nothing else of the prompt is kept), and Bash runs of a skill's
script (`skill_script`, the skill name only). Read by
capability-assessment/scripts/skill_usage.py (migration 0018). Read calls
on memory/, wiki/, projects/, .brain/ and skills are counted by path only,
for brain-prune/scripts/prune_scan.py (migration 0030).
Failures (v3, evals-observability R1): PostToolUseFailure lines for any tool,
`outcome: failure`, with exit_code, interrupted and duration_ms but never the
error text; SubagentStop (agent type, id, report length) and StopFailure
(error type only). Readers skip failure lines when counting uses and reads.
Nothing in a cloud session.
Records: time, session, actor, agent, tool, target (relative path) and layer,
action class, permission mode, outcome. Never records file content, prompts or
full shell commands (only the first word and a digest). Not a surveillance log:
no content, no inference about the user.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, append_line, emit, find_root, is_cloud, iso, load_config,
    now_local, read_stdin_json, rel_inside, runtime_dir, sha256_text,
)

PATH_KEYS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path",
             "NotebookEdit": "notebook_path"}
LAYERS = ("raw", "wiki", "journal", "memory", ".brain", ".claude")
READ_COUNTED = ("memory/", "wiki/", "projects/", ".claude/skills/", ".brain/")
SKILL_NAME_RE = re.compile(r"[A-Za-z0-9][\w.:-]{0,63}")
SLASH_RE = re.compile(r"\s*/([A-Za-z0-9][\w.:-]{0,63})(?=\s|$)")
# a skill used through its script (brain-lint, journal_state.py): name only (rb-171, 2026-12-02)
SKILL_SCRIPT_RE = re.compile(r"\.claude/skills/([A-Za-z0-9][\w.-]{0,63})/scripts/")
# v2: Bash entries carry skill_script; skill_usage.py counts coverage from the first v2 entry
# v3: failures, durations, subagent stops and API stop failures (evals-observability R1)
AUDIT_V = 3
EXIT_RE = re.compile(r"Exit code (-?\d+)")
STOP_ERRORS = frozenset({
    "rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error",
    "invalid_request", "model_not_found", "server_error", "max_output_tokens", "cloud_credential_error",
    "unknown"})


def skill_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    m = SKILL_NAME_RE.fullmatch(value.strip().lstrip("/"))
    return m.group(0) if m else None


def layer_of(rel: str) -> str:
    head = rel.split("/", 1)[0]
    return head if head in LAYERS else "other-in-root"


def duration_of(event) -> int | None:
    d = event.get("duration_ms")
    return d if isinstance(d, int) and not isinstance(d, bool) and d >= 0 else None


def exit_code_of(error) -> int | None:
    if not isinstance(error, str):
        return None
    m = EXIT_RE.fullmatch(error.split("\n", 1)[0])
    return int(m.group(1)) if m else None


def main() -> int:
    if is_cloud():  # a cloud session keeps no local audit (evals-observability preamble)
        return 0
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": f"⚠️ brain action-audit: input non valido ({exc}); evento non registrato."})
        return 0
    try:
        root = find_root(event)
        cfg = load_config(root)
        tool = event.get("tool_name")
        hook_event = event.get("hook_event_name")
        failed = hook_event == "PostToolUseFailure"
        if hook_event == "SubagentStop":
            tool = "subagent-stop"
        elif hook_event == "StopFailure":
            tool = "stop-failure"
        if hook_event == "UserPromptSubmit":
            m = SLASH_RE.match(event.get("prompt") if isinstance(event.get("prompt"), str) else "")
            if not m:
                return 0
            tool = "slash-command"
        ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
        now = now_local(cfg)
        entry = {
            "at": iso(now),
            "session_id": event.get("session_id"),
            "actor": cfg.get("actor"),
            "agent": event.get("agent_type") or "main",
            "tool": tool,
            "permission_mode": event.get("permission_mode"),
            "outcome": "success",
            "v": AUDIT_V,
        }
        if hook_event in ("PostToolUse", "PostToolUseFailure"):
            d = duration_of(event)
            if d is not None:
                entry["duration_ms"] = d
        if failed:  # the error text itself is never written (no content)
            entry["outcome"] = "failure"
            code = exit_code_of(event.get("error"))
            if code is not None:
                entry["exit_code"] = code
            if event.get("is_interrupt") is True:
                entry["interrupted"] = True
        if tool == "subagent-stop":
            agent = event.get("agent_type")
            entry["agent"] = agent if isinstance(agent, str) and agent else "internal"
            aid = event.get("agent_id")
            if isinstance(aid, str) and aid:
                entry["agent_id"] = aid[:64]
            msg = event.get("last_assistant_message")
            entry["report_chars"] = len(msg) if isinstance(msg, str) else 0
        elif tool == "stop-failure":
            err = event.get("error")
            entry.update(outcome="failure",
                         error_type=err if isinstance(err, str) and err in STOP_ERRORS else "unknown")
        elif tool == "slash-command":
            entry.update(skill=m.group(1), action_class="skill", agent="user")
        elif tool == "Skill":
            name = skill_name(ti.get("skill"))
            if name is not None:
                entry.update(skill=name, action_class="skill")
            elif not failed:
                return 0
        elif tool in PATH_KEYS:
            target = ti.get(PATH_KEYS[tool])
            rel = rel_inside(root, target) if isinstance(target, str) and target else None
            if rel is not None:
                entry.update(target=rel, layer=layer_of(rel), action_class="local-write-governed-layer"
                             if layer_of(rel) != "other-in-root" else "local-write")
            else:
                entry.update(target="outside-brain-root", layer="external", action_class="local-write-outside-brain")
        elif tool == "Read":
            # use counter for brain-prune (2026-10-17): path only, reviewable layers only
            target = ti.get("file_path")
            rel = rel_inside(root, target) if isinstance(target, str) and target else None
            if (rel is None or not rel.startswith(READ_COUNTED)) and not failed:
                return 0  # a failed Read is recorded whatever its path
            entry.update(target=rel if rel is not None else "outside-brain-root",
                         layer=layer_of(rel) if rel is not None else "external", action_class="read")
        elif tool == "Bash":
            cmd = ti.get("command") if isinstance(ti.get("command"), str) else ""
            first = cmd.strip().split()[0] if cmd.strip() else ""
            entry.update(command_head=os.path.basename(first)[:40], command_sha256=sha256_text(cmd)[:16],
                         action_class="shell")
            sm = SKILL_SCRIPT_RE.search(cmd)
            if sm:
                entry["skill_script"] = sm.group(1)
        elif not failed:  # any failed tool is recorded (R1.1)
            return 0
        log = runtime_dir(root, cfg, "audit") / f"{now.date().isoformat()}.jsonl"
        append_line(log, json.dumps(entry, ensure_ascii=False))
    except BrainError as exc:
        emit({"systemMessage": f"⚠️ brain action-audit: {exc}; evento non registrato."})
    except Exception as exc:
        emit({"systemMessage": f"⚠️ brain action-audit: errore interno ({type(exc).__name__}); evento non registrato."})
    return 0


if __name__ == "__main__":
    sys.exit(main())
