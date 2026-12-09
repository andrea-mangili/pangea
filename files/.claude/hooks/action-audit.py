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
    BrainError, append_line, emit, find_root, iso, load_config,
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
AUDIT_V = 2


def skill_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    m = SKILL_NAME_RE.fullmatch(value.strip().lstrip("/"))
    return m.group(0) if m else None


def layer_of(rel: str) -> str:
    head = rel.split("/", 1)[0]
    return head if head in LAYERS else "other-in-root"


def main() -> int:
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": f"⚠️ brain action-audit: input non valido ({exc}); evento non registrato."})
        return 0
    try:
        root = find_root(event)
        cfg = load_config(root)
        tool = event.get("tool_name")
        if event.get("hook_event_name") == "UserPromptSubmit":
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
        if tool == "slash-command":
            entry.update(skill=m.group(1), action_class="skill", agent="user")
        elif tool == "Skill":
            name = skill_name(ti.get("skill"))
            if name is None:
                return 0
            entry.update(skill=name, action_class="skill")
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
            if rel is None or not rel.startswith(READ_COUNTED):
                return 0
            entry.update(target=rel, layer=layer_of(rel), action_class="read")
        elif tool == "Bash":
            cmd = ti.get("command") if isinstance(ti.get("command"), str) else ""
            first = cmd.strip().split()[0] if cmd.strip() else ""
            entry.update(command_head=os.path.basename(first)[:40], command_sha256=sha256_text(cmd)[:16],
                         action_class="shell")
            sm = SKILL_SCRIPT_RE.search(cmd)
            if sm:
                entry["skill_script"] = sm.group(1)
        else:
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
