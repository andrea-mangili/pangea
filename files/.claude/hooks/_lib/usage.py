"""Token use per session, from the session's transcript (evals-observability R4, P6).

Called by the SessionEnd hook transcript-archive.py. Reads the ending session's
transcript and its subagents' (<transcript stem>/subagents/*.jsonl) and appends
one line to <runtime>/usage/YYYY-MM.jsonl: token counts per model, the number
of subagent files read and a status (ok, no-usage, no-transcript). Only counts
and model names are written, never message text. Off with
`usage.enabled: false`; nothing in a cloud session. A `no-usage` status means
the transcript format may have changed: the night error pass reports it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from brain_common import append_line, emit, is_cloud, iso, now_local, runtime_dir

FIELDS = (("input", "input_tokens"), ("output", "output_tokens"),
          ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens"))
MODEL_MAX = 80


def enabled(cfg: Dict[str, Any]) -> bool:
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    return u.get("enabled", True) is not False


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def add_file(path: Path, models: Dict[str, Dict[str, int]]) -> int:
    """Add one transcript's usage into `models`; returns the lines counted. Raises OSError."""
    seen: Set[str] = set()  # streaming repeats one message on several lines: count it once
    counted = 0
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            msg = obj.get("message") if isinstance(obj, dict) else None
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not isinstance(usage, dict):
                continue
            mid = msg.get("id")
            if isinstance(mid, str) and mid:
                if mid in seen:
                    continue
                seen.add(mid)
            model = msg.get("model")
            model = model[:MODEL_MAX] if isinstance(model, str) and model else "unknown"
            row = models.setdefault(model, {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0,
                                            "turns": 0})
            for key, src in FIELDS:
                row[key] += _int(usage.get(src))
            row["turns"] += 1
            counted += 1
    return counted


def subagent_files(transcript: Path) -> List[Path]:
    folder = transcript.parent / transcript.stem / "subagents"
    try:
        if not folder.is_dir():
            return []
        return sorted(p for p in folder.iterdir() if p.suffix == ".jsonl" and p.is_file())
    except OSError:
        return []


def summarize(transcript_path: Any) -> Dict[str, Any]:
    models: Dict[str, Dict[str, int]] = {}
    path: Optional[Path] = Path(transcript_path) if isinstance(transcript_path, str) and transcript_path else None
    if path is None or not path.is_file():
        return {"models": models, "subagents": 0, "status": "no-transcript"}
    try:
        counted = add_file(path, models)
    except OSError:
        return {"models": {}, "subagents": 0, "status": "no-transcript"}
    subs = 0
    for sub in subagent_files(path):
        try:
            counted += add_file(sub, models)
        except OSError:
            continue
        subs += 1
    return {"models": models, "subagents": subs, "status": "ok" if counted else "no-usage"}


def record(root: Path, cfg: Dict[str, Any], event: Dict[str, Any], warnings: Optional[list] = None) -> None:
    """Append the session's usage line. Never raises; an internal error becomes the usual warning, or is
    appended to `warnings` when the caller emits one message for the whole hook (stdout holds one JSON)."""
    try:
        if is_cloud() or not enabled(cfg):
            return
        summary = summarize(event.get("transcript_path"))
        now = now_local(cfg)
        sid = event.get("session_id")
        line = {"at": iso(now), "session_id": sid if isinstance(sid, str) else None, **summary}
        log = runtime_dir(root, cfg, "usage") / f"{now.strftime('%Y-%m')}.jsonl"
        append_line(log, json.dumps(line, ensure_ascii=False))
    except Exception as exc:
        from hook_text import text
        msg = text("usage.internal_error", cfg, exc=type(exc).__name__)
        if warnings is None:
            emit({"systemMessage": msg})
        else:
            warnings.append(msg)
