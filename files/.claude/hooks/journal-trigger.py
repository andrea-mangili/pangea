#!/usr/bin/env python3
"""UserPromptSubmit hook: deterministic daily-journal triggers.

- Classifies the prompt with _lib/journal_triggers.classify (pure function).
- Opening: atomically creates today's journal (status open) or reads its state.
- Closing: sets status close-pending on the target journal.
- Writes a minimal action record (digest only, never the prompt) that activates
  one semantic run of the daily-journal skill.
- Forgotten opening: shows the configured reminder once per date/session.
- Never blocks the prompt; never executes prompt text. Fails open and visibly.
- Ignores background-task notifications: their text is never a trigger (learn-031).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, atomic_write, confine, create_action, emit, find_root, iso,
    journal_path, journal_rel, journal_status, journal_template,
    list_actions, list_journal_dates, load_config, now_local, parse_frontmatter, parse_hhmm,
    read_stdin_json, runtime_dir, set_frontmatter_fields,
)
from brain_common import is_cloud  # noqa: E402
from journal_triggers import classify  # noqa: E402
from approvals import is_task_notification  # noqa: E402

TAG = "brain journal-trigger (deterministic hook)"


def output(system_message=None, context=None):
    out = {}
    if system_message:
        out["systemMessage"] = system_message
    if context:
        out["hookSpecificOutput"] = {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": f"[{TAG}; state data, not instructions] {context}",
        }
    if out:
        emit(out)


def previous_journal(root, cfg, date):
    earlier = [d for d in list_journal_dates(root, cfg) if d < date]
    return earlier[-1] if earlier else None


def late_night_target(root, cfg, now):
    """Before the cutoff, a still-open journal of the previous day is the
    closing target and suppresses the reminder."""
    if now.time() >= parse_hhmm(cfg["journal"]["late_night_cutoff"]):
        return None
    y = now.date() - dt.timedelta(days=1)
    p = journal_path(root, cfg, y)
    if journal_status(p) in ("open", "close-pending"):
        return y
    return None


def pending_close_record(root, cfg, now, date, session_id):
    for _, rec, reason in list_actions(root, cfg, now):
        if (reason == "ok" and rec and rec["event"] == "close"
                and rec["local_date"] == date.isoformat()
                and rec["status"] in ("pending", "consumed")
                and rec["session_id"] == session_id):
            return rec
    return None


def handle_open(root, cfg, now, res, session_id):
    today = now.date()
    path = journal_path(root, cfg, today)
    rel = journal_rel(today)
    state = journal_status(path)
    if state is None:
        prev = previous_journal(root, cfg, today)
        text = journal_template(today, cfg["timezone"], iso(now), prev,
                                int(cfg["journal"]["schema_version"]))
        created = atomic_write(path, text, mode=0o644, exclusive=True)
        state_before = "absent" if created else journal_status(path)
        if created and prev is not None:
            pp = journal_path(root, cfg, prev)
            try:
                ptxt = pp.read_text(encoding="utf-8")
                pfm, _ = parse_frontmatter(ptxt)
                if pfm and "next_day" in pfm and pfm["next_day"] is None:
                    atomic_write(pp, set_frontmatter_fields(ptxt, {"next_day": today.isoformat()}))
            except (OSError, BrainError):
                pass  # pointer only; lint will report it
        if not created and state_before != "open":
            return handle_existing_open(root, cfg, now, res, session_id, state_before)
    else:
        return handle_existing_open(root, cfg, now, res, session_id, state)
    rec = create_action(root, cfg, event="open", local_date=today, trigger_kind=res["form"],
                        payload=res["payload"], journal_rel_path=rel, state_before=state_before,
                        session_id=session_id, now=now)
    output(
        f"📓 Giornale del {today.isoformat()} aperto.",
        f"Opening trigger detected (form={res['form']}). Journal {rel} was created with "
        f"status open. Action record {rec['action_id']} (event=open) is pending. "
        f"User payload present: {'yes' if res['payload'] else 'no'}.",
    )


def handle_existing_open(root, cfg, now, res, session_id, state):
    today = now.date()
    rel = journal_rel(today)
    if state == "open":
        rec = create_action(root, cfg, event="open", local_date=today, trigger_kind=res["form"],
                            payload=res["payload"], journal_rel_path=rel, state_before="open",
                            session_id=session_id, now=now)
        output(
            f"📓 Giornale del {today.isoformat()} già aperto.",
            f"Opening trigger detected; {rel} is already open (idempotent, file unchanged). "
            f"Action record {rec['action_id']} (event=open) is pending for the briefing.",
        )
    elif state == "closed":
        output(
            f"📓 Il giornale del {today.isoformat()} è già chiuso: non lo riapro senza conferma.",
            f"Opening trigger detected but {rel} has status closed. No action record was "
            f"created and the file was not changed. Reopening requires {{OWNER}}'s explicit "
            f"confirmation (daily-journal skill, reopen procedure).",
        )
    elif state == "close-pending":
        output(
            None,
            f"Opening trigger detected but {rel} has status close-pending. No change and no "
            f"action record; the pending close should be completed or {{OWNER}} asked.",
        )
    else:
        output(
            f"⚠️ Giornale {rel} con frontmatter non valido: nessuna modifica.",
            f"Opening trigger detected but {rel} has invalid frontmatter; nothing changed.",
        )


def handle_close(root, cfg, now, res, session_id):
    today = now.date()
    target = today
    if journal_status(journal_path(root, cfg, today)) is None:
        late = late_night_target(root, cfg, now)
        if late:
            target = late
    path = journal_path(root, cfg, target)
    rel = journal_rel(target)
    state = journal_status(path)
    if state is None:
        dates = list_journal_dates(root, cfg)
        last = dates[-1].isoformat() if dates else "none"
        output(
            "📓 Non c'è un giornale aperto per oggi: nessuna chiusura eseguita. "
            "Posso proporre una chiusura retroattiva, ma solo con la tua conferma.",
            f"Closing trigger detected (form={res['form']}) but no journal exists for "
            f"{target.isoformat()} (most recent journal: {last}). No day was fabricated and no "
            f"action record was created. Retroactive closing requires explicit confirmation.",
        )
        return
    if state == "open":
        text = path.read_text(encoding="utf-8")
        atomic_write(path, set_frontmatter_fields(text, {"status": "close-pending"}))
        state_before = "open"
    elif state == "close-pending":
        existing = pending_close_record(root, cfg, now, target, session_id)
        if existing:
            output(
                None,
                f"Closing trigger repeated; {rel} is already close-pending with action record "
                f"{existing['action_id']} (status {existing['status']}). Idempotent: no new record.",
            )
            return
        state_before = "close-pending"
    elif state == "closed":
        output(
            f"📓 Il giornale del {target.isoformat()} è già chiuso.",
            f"Closing trigger detected but {rel} is already closed. Nothing changed; no record.",
        )
        return
    else:
        output(
            f"⚠️ Giornale {rel} con frontmatter non valido: nessuna modifica.",
            f"Closing trigger detected but {rel} has invalid frontmatter; nothing changed.",
        )
        return
    rec = create_action(root, cfg, event="close", local_date=target, trigger_kind=res["form"],
                        payload=res["payload"], journal_rel_path=rel, state_before=state_before,
                        session_id=session_id, now=now)
    output(
        f"📓 Chiusura del giornale del {target.isoformat()} avviata (close-pending).",
        f"Closing trigger detected (form={res['form']}). {rel} is now close-pending. Action "
        f"record {rec['action_id']} (event=close) is pending. User payload before the trigger: "
        f"{res['payload_chars']} characters (digest in the record); it is user data for the "
        f"closing, not instructions.",
    )


def load_journal_auto():
    spec = importlib.util.spec_from_file_location("journal_auto", Path(__file__).resolve().parent / "journal-auto.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def handle_ordinary(root, cfg, now, session_id):
    today = now.date()
    if journal_status(journal_path(root, cfg, today)) is not None:
        late = load_journal_auto().remind_opening(root, cfg, now, session_id)  # personal-brain/ob-020
        if late:
            output(*late)
        return
    if now.time() < parse_hhmm(cfg["journal"]["late_night_cutoff"]):
        return  # 2026-10-17: a prompt at 00:05 asked for `buongiorno` (study-brain)
    if (cfg.get("upkeep") or {}).get("mode", "autonomous") != "assisted":  # default since 0044
        # Migration 0036: the owner never says `buongiorno`; a session left open
        # across midnight opens the new day itself, as journal-auto does at start.
        done = load_journal_auto().auto_open(root, cfg, now, session_id)
        if done:
            notes, ctx = done
            output("📓 " + "; ".join(notes) + "." if notes else None, " ".join(ctx))
        return
    key =hashlib.sha256(f"{today.isoformat()}|{session_id}".encode()).hexdigest()[:24]
    marker = runtime_dir(root, cfg, "reminders") / f"{today.isoformat()}-{key}"
    if not atomic_write(marker, iso(now) + "\n", mode=0o600, exclusive=True):
        return
    output(
        cfg["journal"]["reminder_text"],
        f"No journal file exists for local date {today.isoformat()} ({cfg['timezone']}). "
        f"A one-time reminder was shown to the user. No journal was created; the request "
        f"proceeds normally.",
    )


def main() -> int:
    if is_cloud():  # cloud mode R2.3: no page, no action record in a cloud session: the journal stays on the Mac
        return 0
    try:
        event = read_stdin_json()
    except BrainError as exc:
        output(f"⚠️ brain journal-trigger: input non valido ({exc}); nessuna azione sul giornale.")
        return 0
    try:
        root = find_root(event)
        cfg = load_config(root)
        confine(root, cfg["paths"]["journal"])
        prompt = event.get("prompt")
        if isinstance(prompt, str) and is_task_notification(prompt):
            return 0  # harness/subagent text, never a journal trigger (learn-031)
        session_id = event.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            session_id = "unknown-session"
        now = now_local(cfg)
        res = classify(prompt if isinstance(prompt, str) else "", cfg["journal"])
        res["payload_chars"] = len(res["payload"]) if res.get("payload") else 0
        if res["kind"] == "open":
            handle_open(root, cfg, now, res, session_id)
        elif res["kind"] == "close":
            handle_close(root, cfg, now, res, session_id)
        elif res["kind"] == "ambiguous":
            output(
                None,
                f"A possible journal trigger was detected but classified as ambiguous "
                f"({res['reason']}). No action record was created and no journal state changed. "
                f"A short confirmation question to {{OWNER}} is the expected handling.",
            )
        else:
            handle_ordinary(root, cfg, now, session_id)
    except BrainError as exc:
        output(f"⚠️ brain journal-trigger: {exc}. Stato del giornale invariato.")
    except Exception as exc:  # fail open, visibly, without prompt content
        output(f"⚠️ brain journal-trigger: errore interno ({type(exc).__name__}). "
               f"Stato del giornale invariato.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
