#!/usr/bin/env python3
"""Deterministic journal state operations for the daily-journal skill.

Usage (from the brain root):
  journal_state.py status [--date YYYY-MM-DD]
  journal_state.py pending
  journal_state.py consume <action_id>
  journal_state.py complete-open <action_id>
  journal_state.py finalize-close <action_id>
  journal_state.py abandon <action_id> --reason "<short reason>"
  journal_state.py reopen <YYYY-MM-DD> --confirmed-by-user
  journal_state.py retro-create <YYYY-MM-DD> --confirmed-by-user
  journal_state.py close-stale <YYYY-MM-DD> --confirmed-by-user   (manual fallback:
      the journal-auto SessionStart hook seals past days by itself, migration 0020)

Only action records written by the journal-trigger hook in the local runtime
directory are accepted (schema, checksum, filename, freshness, confined path).
Output is JSON on stdout; exit code 0 on success, 1 on refusal, 2 on usage error.
Never reads prompts; never promotes memory candidates.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

ROOT_GUESS = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT_GUESS / ".claude" / "hooks" / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, DATE_RE, atomic_write, find_root, iso, journal_path, journal_rel,
    journal_status, list_actions, list_journal_dates, load_config, now_local,
    parse_frontmatter, runtime_dir, set_frontmatter_fields, update_action,
)
import lock  # noqa: E402

SECTION_RE = re.compile(r"^## (.+)$", re.M)


def out(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return code


def find_record(root, cfg, now, action_id):
    for path, rec, reason in list_actions(root, cfg, now):
        if path.name == f"{action_id}.json":
            return path, rec, reason
    return None, None, "not found in runtime actions directory"


def sections_with_content(body):
    parts = SECTION_RE.split(body)
    filled = []
    for i in range(1, len(parts) - 1, 2):
        content = parts[i + 1].strip()
        if content:
            filled.append(parts[i].strip())
    return filled


def cmd_status(root, cfg, now, args):
    date = dt.date.fromisoformat(args.date) if args.date else now.date()
    p = journal_path(root, cfg, date)
    recs = []
    invalid = []
    for path, rec, reason in list_actions(root, cfg, now):
        if reason == "ok":
            recs.append({k: rec[k] for k in ("action_id", "event", "local_date", "status",
                                             "created_at", "session_id", "trigger_kind")})
        else:
            invalid.append({"file": path.name, "reason": reason})
    dates = list_journal_dates(root, cfg)
    return out({"local_date": date.isoformat(), "timezone": cfg["timezone"],
                "journal_path": journal_rel(date), "journal_status": journal_status(p) or "absent",
                "latest_journal": dates[-1].isoformat() if dates else None,
                "records": recs, "invalid_or_stale_records": invalid})


def cmd_pending(root, cfg, now, args):
    recs = [rec for _, rec, reason in list_actions(root, cfg, now)
            if reason == "ok" and rec["status"] in ("pending", "consumed")]
    return out({"pending": recs})


def cmd_consume(root, cfg, now, args):
    path, rec, reason = find_record(root, cfg, now, args.action_id)
    if reason != "ok":
        return out({"ok": False, "refused": reason}, 1)
    if rec.get("superseded_by"):
        # another session already took this day's opening with its own record (personal-brain/ob-004)
        return out({"ok": True, "record": rec, "superseded_by": rec["superseded_by"]})
    if rec["status"] != "pending" or rec["consumed_at"] is not None:
        return out({"ok": False, "refused": f"record already {rec['status']}"}, 1)
    rec = update_action(root, cfg, path, rec, status="consumed", consumed_at=iso(now))
    superseded = []
    if rec["event"] == "open":
        # sessions started together each get an opening record for the same day; one opening
        # run serves them all, so the others never stay pending for a session that never acts
        for p, other, why in list_actions(root, cfg, now):
            if (why == "ok" and p != path and other["event"] == "open" and other["status"] == "pending"
                    and other["local_date"] == rec["local_date"]):
                update_action(root, cfg, p, other, status="consumed", consumed_at=rec["consumed_at"],
                              superseded_by=rec["action_id"])
                superseded.append(other["action_id"])
    return out({"ok": True, "record": rec, "superseded": superseded})


def cmd_complete_open(root, cfg, now, args):
    path, rec, reason = find_record(root, cfg, now, args.action_id)
    if reason != "ok":
        return out({"ok": False, "refused": reason}, 1)
    if rec["event"] != "open" or rec["status"] != "consumed":
        return out({"ok": False, "refused": "record is not a consumed open action"}, 1)
    rec = update_action(root, cfg, path, rec, status="completed", completed_at=iso(now))
    for p, other, why in list_actions(root, cfg, now):
        if why == "ok" and other.get("superseded_by") == rec["action_id"] and other["status"] == "consumed":
            update_action(root, cfg, p, other, status="completed", completed_at=rec["completed_at"])
    return out({"ok": True, "record": rec})


def cmd_finalize_close(root, cfg, now, args):
    """One closer at a time: the `journal-close` lock (migration 0017)."""
    try:
        with lock.held(lock.locks_dir(root), "journal-close", owner=f"journal_state-{os.getpid()}"):
            return _finalize_close(root, cfg, now, args)
    except lock.LockHeld as exc:
        return out({"ok": False, "refused": "another session is closing the journal",
                    "held": exc.info}, 1)


def _finalize_close(root, cfg, now, args):
    path, rec, reason = find_record(root, cfg, now, args.action_id)
    if reason != "ok":
        return out({"ok": False, "refused": reason}, 1)
    if rec["event"] != "close" or rec["status"] != "consumed":
        return out({"ok": False, "refused": "record is not a consumed close action (consume it first)"}, 1)
    date = dt.date.fromisoformat(rec["local_date"])
    jp = journal_path(root, cfg, date)
    if journal_status(jp) != "close-pending":
        return out({"ok": False, "refused": f"journal status is {journal_status(jp)}, expected close-pending"}, 1)
    problems = verify_closable(root, cfg, jp, date)
    if problems:
        return out({"ok": False, "refused": "closing not verified", "problems": problems}, 1)
    text = jp.read_text(encoding="utf-8")
    atomic_write(jp, set_frontmatter_fields(text, {"status": "closed", "closed_at": iso(now)}))
    rec = update_action(root, cfg, path, rec, status="completed", completed_at=iso(now))
    return out({"ok": True, "journal": journal_rel(date), "status": "closed", "record": rec})


def verify_closable(root, cfg, jp, date):
    problems = []
    fm, body = parse_frontmatter(jp.read_text(encoding="utf-8"))
    if not fm:
        return ["journal has no frontmatter"]
    for key in ("date", "timezone", "status", "opened_at", "closed_at", "schema_version"):
        if key not in fm:
            problems.append(f"frontmatter missing {key}")
    if str(fm.get("date")) != date.isoformat():
        problems.append("frontmatter date mismatch")
    filled = sections_with_content(body)
    if not filled:
        problems.append("no section has content: write the closing summary first")
    idx = root / cfg["paths"]["journal"] / "index.md"
    if not idx.is_file() or date.isoformat() not in idx.read_text(encoding="utf-8"):
        problems.append("journal/index.md has no entry for this date")
    return problems


def cmd_abandon(root, cfg, now, args):
    path, rec, reason = find_record(root, cfg, now, args.action_id)
    if rec is None:
        return out({"ok": False, "refused": reason}, 1)
    if rec["status"] in ("completed", "abandoned"):
        return out({"ok": False, "refused": f"record already {rec['status']}"}, 1)
    rec = update_action(root, cfg, path, rec, status="abandoned", completed_at=iso(now),
                        abandon_reason=(args.reason or "")[:200])
    return out({"ok": True, "record": rec})


def cmd_reopen(root, cfg, now, args):
    if not args.confirmed_by_user:
        return out({"ok": False, "refused": "reopening requires --confirmed-by-user after {{OWNER}} confirms"}, 1)
    date = dt.date.fromisoformat(args.date)
    jp = journal_path(root, cfg, date)
    if journal_status(jp) != "closed":
        return out({"ok": False, "refused": f"journal status is {journal_status(jp) or 'absent'}"}, 1)
    text = set_frontmatter_fields(jp.read_text(encoding="utf-8"), {"status": "open", "closed_at": None})
    text = text.rstrip("\n") + f"\n\n> Reopened at {iso(now)} with {{OWNER}}'s explicit confirmation.\n"
    atomic_write(jp, text)
    return out({"ok": True, "journal": journal_rel(date), "status": "open"})


def cmd_retro_create(root, cfg, now, args):
    if not args.confirmed_by_user:
        return out({"ok": False, "refused": "retroactive days require --confirmed-by-user after {{OWNER}} confirms"}, 1)
    date = dt.date.fromisoformat(args.date)
    if date > now.date():
        return out({"ok": False, "refused": "retro-create is only for today or past dates"}, 1)
    jp = journal_path(root, cfg, date)
    if jp.exists():
        return out({"ok": False, "refused": "journal already exists"}, 1)
    earlier = [d for d in list_journal_dates(root, cfg) if d < date]
    prev = earlier[-1].isoformat() if earlier else "null"
    text = (
        "---\n"
        f"date: {date.isoformat()}\n"
        f"timezone: {cfg['timezone']}\n"
        "status: close-pending\n"
        "opened_at: null\n"
        "closed_at: null\n"
        f"previous_day: {prev}\n"
        "next_day: null\n"
        f"schema_version: {cfg['journal']['schema_version']}\n"
        "retroactive: true\n"
        "---\n\n"
        f"# {date.isoformat()} (retroactive)\n\n"
        f"> Created retroactively at {iso(now)} with {{OWNER}}'s explicit confirmation.\n"
        "> Content is reconstructed; mark what is observed vs. declared.\n\n"
        "## Log\n\n## Decisions\n\n## Outputs\n\n## Next actions\n\n## Open questions\n"
    )
    if not atomic_write(jp, text, exclusive=True):
        return out({"ok": False, "refused": "journal already exists"}, 1)
    return out({"ok": True, "journal": journal_rel(date), "status": "close-pending",
                "next": "write content, update journal/index.md, then run finalize-retro"})


def cmd_finalize_retro(root, cfg, now, args):
    date = dt.date.fromisoformat(args.date)
    jp = journal_path(root, cfg, date)
    fm, _ = parse_frontmatter(jp.read_text(encoding="utf-8")) if jp.is_file() else (None, "")
    if not fm or fm.get("retroactive") is not True or fm.get("status") != "close-pending":
        return out({"ok": False, "refused": "not a close-pending retroactive journal"}, 1)
    problems = verify_closable(root, cfg, jp, date)
    if problems:
        return out({"ok": False, "refused": "closing not verified", "problems": problems}, 1)
    atomic_write(jp, set_frontmatter_fields(jp.read_text(encoding="utf-8"),
                                            {"status": "closed", "closed_at": iso(now)}))
    return out({"ok": True, "journal": journal_rel(date), "status": "closed"})


def cmd_close_stale(root, cfg, now, args):
    """Close a past close-pending day whose close record is gone or expired
    (e.g. the close could not run under the sandbox, learn-008), or a past
    day left open because no close was ever triggered (learn-045)."""
    if not args.confirmed_by_user:
        return out({"ok": False, "refused": "closing a stale day requires --confirmed-by-user after {{OWNER}} confirms"}, 1)
    date = dt.date.fromisoformat(args.date)
    if date >= now.date():
        return out({"ok": False, "refused": "close-stale is only for past dates"}, 1)
    jp = journal_path(root, cfg, date)
    if journal_status(jp) not in ("close-pending", "open"):
        return out({"ok": False, "refused": f"journal status is {journal_status(jp) or 'absent'}, expected close-pending or open"}, 1)
    problems = verify_closable(root, cfg, jp, date)
    if problems:
        return out({"ok": False, "refused": "closing not verified", "problems": problems}, 1)
    text = set_frontmatter_fields(jp.read_text(encoding="utf-8"), {"status": "closed", "closed_at": iso(now)})
    text = text.rstrip("\n") + f"\n\n> Closed late at {iso(now)} with {{OWNER}}'s explicit confirmation (close record unavailable).\n"
    atomic_write(jp, text)
    return out({"ok": True, "journal": journal_rel(date), "status": "closed"})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("status"); s.add_argument("--date")
    sub.add_parser("pending")
    for name in ("consume", "complete-open", "finalize-close"):
        sub.add_parser(name).add_argument("action_id")
    a = sub.add_parser("abandon"); a.add_argument("action_id"); a.add_argument("--reason", default="")
    for name in ("reopen", "retro-create", "close-stale"):
        r = sub.add_parser(name); r.add_argument("date"); r.add_argument("--confirmed-by-user", action="store_true")
    sub.add_parser("finalize-retro").add_argument("date")
    args = ap.parse_args(argv)
    if getattr(args, "date", None) and not DATE_RE.match(args.date):
        return out({"ok": False, "refused": "date must be YYYY-MM-DD"}, 2)
    try:
        root = find_root()
        cfg = load_config(root)
        now = now_local(cfg)
        handler = {
            "status": cmd_status, "pending": cmd_pending, "consume": cmd_consume,
            "complete-open": cmd_complete_open, "finalize-close": cmd_finalize_close,
            "abandon": cmd_abandon, "reopen": cmd_reopen, "retro-create": cmd_retro_create,
            "finalize-retro": cmd_finalize_retro, "close-stale": cmd_close_stale,
        }[args.cmd]
        return handler(root, cfg, now, args)
    except BrainError as exc:
        return out({"ok": False, "error": str(exc)}, 1)


if __name__ == "__main__":
    sys.exit(main())
