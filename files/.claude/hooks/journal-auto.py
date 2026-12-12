#!/usr/bin/env python3
"""SessionStart hook: the journal opens and seals itself (event-journal design A).

0. First, brings the brain up to date with its remote (`_lib/git_sync.py`,
   kernel 0.3.63): a brain used on two machines must see the other machine's
   page before step 2 creates one; then names this machine against
   `.brain/machines.md`. Then fast-forwards main to every worktree that
   `worktree_finish.py ready` stamped (git-work, Pangea item 32) and names
   the ones it kept; it creates no commit and pushes nothing
   (`worktrees.auto_merge: false` stops it).
1. Seals every past day still `open` or `close-pending`: appends that day's
   commits from `git log` (deterministic), adds a journal/index.md line if
   missing, sets `status: closed` with a "sealed automatically" note.
2. Creates today's page if absent (same template and `next_day` pointer as
   journal-trigger.py).
3. When it sealed a day or created today's page, writes one signed action
   record (event=open, trigger_kind=journal-auto) for this session (xb-015):
   the pending opening is then a validated record (AGENTS.md § 4, § 9), and
   journal-guard.py requests one continuation if the session answers without
   consuming it, so a plain "ciao" cannot skip it.
Before the late-night cutoff (04:00) yesterday is still the current day: it
is neither sealed nor is today created. One sealer at a time: the
`journal-close` lock; if another session holds it, sealing is skipped.
`journal-auto.py --seal-only` (brain-sync, launchd, no session): step 1 only,
JSON `{ok, sealed, paths, skipped}` on stdout; brain-sync commits the paths.
Never writes prose content, never commits, never promotes memory. Output:
a short systemMessage (hook_text catalog) and a data block for the model: the recovery
close of each sealed day (index summary, working.md, a Log line in the
current page; the sealed page stays untouched), then the commit.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, atomic_write, create_action, emit, find_root, is_cloud, iso, journal_path, journal_rel,
    journal_status, journal_template, list_actions, list_journal_dates, load_config,
    now_local, parse_frontmatter, parse_hhmm, read_stdin_json, runtime_dir,
    set_frontmatter_fields,
)
import cloud_catchup  # noqa: E402
import git_sync  # noqa: E402
import lock  # noqa: E402
from hook_text import safe_config, text  # noqa: E402

PLACEHOLDER = "sealed automatically, summary pending"
COMMITS_HEADING = "## Commits (recorded at sealing)"
# xb-015: the opening runs under a signed record, all five steps (consume ...
# complete-open); journal-guard enforces it once at Stop.
OPENING_STEP = (
    "Action record {aid} (event=open, trigger journal-auto) is pending for this session: "
    "before answering {{OWNER}}'s first message run daily-journal § Opening steps 1-5 on "
    "{rel}{after}. If that message is a `buongiorno` trigger, one opening run "
    "consumes and completes both records.")
# personal-brain/ob-020: a night run (`BRAIN_UNATTENDED` set by its launcher) took the opening record
# and nobody ran it; a record that expired unconsumed left the day without an opening, silently.
UNATTENDED_ENV = "BRAIN_UNATTENDED"
REMIND_AFTER_MIN = 20  # a fresh record may be in the works: remind only after this
LATE_OPENING = (
    "Today's journal opening has not run yet (action record {aid}, event=open, pending for this "
    "session{why}). Run daily-journal § Opening steps 1-5 on it now, before answering this message, "
    "and say in the first line of your reply that today's opening was late (personal-brain/ob-020). "
    "This reminder repeats at every prompt until the opening completes or the record is abandoned.")


def unattended() -> bool:
    """A session no person watches (night jobs): it never takes the day's opening."""
    return bool(os.environ.get(UNATTENDED_ENV))


def opening_records(root: Path, cfg, now: dt.datetime, date: dt.date) -> list:
    """(record, validity) for every opening record of `date`, expired ones included."""
    return [(rec, why) for _, rec, why in list_actions(root, cfg, now)
            if rec and rec.get("event") == "open" and rec.get("local_date") == date.isoformat()]


def opening_done(recs) -> bool:
    return any(rec["status"] in ("completed", "abandoned") for rec, _ in recs)


def live_records(recs, session_id=None) -> list:
    """Records still within their time to live and not finished, of one session or any."""
    return [rec for rec, why in recs if why == "ok" and rec["status"] in ("pending", "consumed")
            and (session_id is None or rec["session_id"] == session_id)]


def owed_marker(root: Path, cfg, date: dt.date) -> Path:
    """Left by an unattended session that created the page: this machine owes its opening."""
    return runtime_dir(root, cfg, "journal") / f"opening-owed-{date.isoformat()}"


def opening_orphaned(root: Path, cfg, now: dt.datetime) -> bool:
    """Today's page is open, this machine owes its opening (an unattended run created the page,
    or a record for it exists here) and it never ran, and no session holds a live record.
    A page pulled from another machine, with no record here, is that machine's (it opened it)."""
    if unattended() or journal_status(journal_path(root, cfg, now.date())) != "open":
        return False
    if now.time() < parse_hhmm(cfg["journal"]["late_night_cutoff"]):
        return False
    recs = opening_records(root, cfg, now, now.date())
    if not recs and not owed_marker(root, cfg, now.date()).exists():
        return False
    return not opening_done(recs) and not live_records(recs)


def _created(rec) -> dt.datetime:
    try:
        return dt.datetime.fromisoformat(rec["created_at"])
    except (TypeError, ValueError):
        return dt.datetime.min.replace(tzinfo=dt.timezone.utc)


def remind_opening(root: Path, cfg, now: dt.datetime, session_id: str):
    """At a prompt: (systemMessage, context) while today's opening has not run, else None.
    Reissues a record for this session when none is live; leaves alone an opening that a
    session is running (consumed) or that another session holds within its time to live.
    Known limits (code-reviewer, 2026-11-13): two sessions prompting at the same instant may
    both get a record (consume supersedes the other); an idle session holding a fresh record
    keeps the others quiet until it expires."""
    today = now.date()
    if unattended() or journal_status(journal_path(root, cfg, today)) != "open":
        return None
    if now.time() < parse_hhmm(cfg["journal"]["late_night_cutoff"]):
        return None
    recs = opening_records(root, cfg, now, today)
    if opening_done(recs):
        return None
    live = live_records(recs)
    if any(rec["status"] == "consumed" for rec in live):
        return None
    mine = [rec for rec in live if rec["session_id"] == session_id]
    if mine:
        rec = max(mine, key=_created)
        reminded = runtime_dir(root, cfg, "reminders") / f"opening-{rec['action_id']}"
        age = (now - _created(rec)).total_seconds() / 60
        if age < REMIND_AFTER_MIN and not reminded.exists():
            return None
        why = ""
    elif live:
        return None
    elif not recs and not owed_marker(root, cfg, today).exists():
        return None  # a page pulled from another machine: that machine ran its opening
    else:
        expired = bool(recs)
        rec = create_action(root, cfg, event="open", local_date=today, trigger_kind="journal-auto",
                            payload=None, journal_rel_path=journal_rel(today), state_before="open",
                            session_id=session_id, now=now)
        why = "; reissued, the earlier one expired unconsumed" if expired else ""
    atomic_write(runtime_dir(root, cfg, "reminders") / f"opening-{rec['action_id']}", iso(now) + "\n",
                 mode=0o600)
    return (text("auto.remind_opening", cfg),
            LATE_OPENING.format(aid=rec["action_id"], why=why))


def day_commits(root: Path, start: dt.datetime) -> list[str]:
    end = start + dt.timedelta(days=1)
    try:
        p = subprocess.run(
            ["git", "-C", str(root), "log", f"--since={iso(start)}", f"--until={iso(end)}",
             "--no-merges", "--reverse", "--format=%h%x09%s"],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    if p.returncode != 0:
        return []
    lines = []
    for row in p.stdout.splitlines():
        sha, _, subject = row.partition("\t")
        if sha:
            subject = subject if len(subject) <= 160 else subject[:157] + "..."
            lines.append(f"- `{sha}` {subject}")
    return lines


def add_index_line(root: Path, cfg, date: dt.date) -> bool:
    idx = root / cfg["paths"]["journal"] / "index.md"
    if not idx.is_file():
        return False
    text = idx.read_text(encoding="utf-8")
    if f"[{date.isoformat()}]" in text:
        return False
    rel = journal_rel(date).split("/", 1)[1]
    line = f"- [{date.isoformat()}]({rel}) — closed — {PLACEHOLDER}"
    rows = text.split("\n")
    at = next((i for i, r in enumerate(rows) if r.startswith("- [")), None)
    if at is None:
        atomic_write(idx, text.rstrip("\n") + f"\n\n{line}\n")
    else:
        rows.insert(at, line)
        atomic_write(idx, "\n".join(rows))
    return True


def unfinished_seals(root: Path, cfg) -> list[dt.date]:
    """Days sealed earlier whose index line still carries the placeholder: the sealing session ended before the
    recovery close. Asked again at every start until the line is written (study-brain ob-001, 2026-10-17)."""
    try:
        text = (root / cfg["paths"]["journal"] / "index.md").read_text(encoding="utf-8")
    except OSError:
        return []
    pat = r"(?m)^- \[(\d{4}-\d{2}-\d{2})\]\([^)]*\) — closed — " + re.escape(PLACEHOLDER) + r"\s*$"
    out = []
    for m in re.finditer(pat, text):
        try:
            out.append(dt.date.fromisoformat(m.group(1)))
        except ValueError:
            pass
    return sorted(out)


def seal(root: Path, cfg, now: dt.datetime, date: dt.date) -> dict:
    jp = journal_path(root, cfg, date)
    text = jp.read_text(encoding="utf-8")
    start = dt.datetime.combine(date, dt.time(0), tzinfo=now.tzinfo)
    commits = day_commits(root, start)
    body = text.rstrip("\n")
    if commits and COMMITS_HEADING not in body:
        body += f"\n\n{COMMITS_HEADING}\n\n" + "\n".join(commits)
    body += (f"\n\n> Sealed automatically at {iso(now)} by journal-auto "
             "(event-journal design A); no closing run.\n")
    atomic_write(jp, set_frontmatter_fields(body, {"status": "closed", "closed_at": iso(now)}))
    indexed = add_index_line(root, cfg, date)
    return {"date": date.isoformat(), "commits": len(commits), "index_line_added": indexed}


def ensure_today(root: Path, cfg, now: dt.datetime) -> bool:
    today = now.date()
    path = journal_path(root, cfg, today)
    if journal_status(path) is not None:
        return False
    earlier = [d for d in list_journal_dates(root, cfg) if d < today]
    prev = earlier[-1] if earlier else None
    text = journal_template(today, cfg["timezone"], iso(now), prev, int(cfg["journal"]["schema_version"]))
    if not atomic_write(path, text, mode=0o644, exclusive=True):
        return False
    if prev is not None:
        pp = journal_path(root, cfg, prev)
        try:
            ptxt = pp.read_text(encoding="utf-8")
            pfm, _ = parse_frontmatter(ptxt)
            if pfm and "next_day" in pfm and pfm["next_day"] is None:
                atomic_write(pp, set_frontmatter_fields(ptxt, {"next_day": today.isoformat()}))
        except (OSError, BrainError):
            pass  # pointer only; lint will report it
    return True


def current_day(cfg, now: dt.datetime) -> dt.date:
    """Before the late-night cutoff yesterday is still the current day."""
    if now.time() < parse_hhmm(cfg["journal"]["late_night_cutoff"]):
        return now.date() - dt.timedelta(days=1)
    return now.date()


def seal_stale(root: Path, cfg, now: dt.datetime, current: dt.date):
    """Seal every day before `current` still open or close-pending. Returns (sealed, skipped)."""
    sealed, skipped = [], None
    stale = [d for d in list_journal_dates(root, cfg)
             if d < current and journal_status(journal_path(root, cfg, d)) in ("open", "close-pending")]
    if stale:
        try:
            with lock.held(lock.locks_dir(root), "journal-close", owner=f"journal-auto-{os.getpid()}"):
                for d in stale:
                    if journal_status(journal_path(root, cfg, d)) in ("open", "close-pending"):
                        sealed.append(seal(root, cfg, now, d))
        except lock.LockHeld:
            skipped = "another session holds the journal-close lock"
    return sealed, skipped


def seal_only(root: Path, cfg, now: dt.datetime) -> dict:
    """`--seal-only` (brain-sync, run by launchd with no session): seal past days, nothing else. No page
    for today, no action record: the next session sees the index placeholder and runs the recovery close."""
    sealed, skipped = seal_stale(root, cfg, now, current_day(cfg, now))
    paths = [journal_rel(dt.date.fromisoformat(s["date"])) for s in sealed]
    if any(s["index_line_added"] for s in sealed):
        paths.append(f"{cfg['paths']['journal']}/index.md")
    return {"ok": True, "sealed": [s["date"] for s in sealed], "paths": paths, "skipped": skipped}


def start_pangea_update(root: Path) -> None:
    """At every session start (and with a new page opened mid-session): check Pangea for
    a newer kernel, in the background. pangea_update.py decides itself whether it is on;
    it checks normal releases once a day and urgent ones at every run (0.3.64 item 18)."""
    script = root / ".claude/skills/daily-journal/scripts/pangea_update.py"
    if not script.is_file():
        return
    try:
        subprocess.Popen([sys.executable, str(script), "run"], cwd=str(root), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def start_night_catchup(root: Path, cfg) -> None:
    """The night job's in-session scheduler (Pangea; handoff 20261123-2325 step 4): a brain with no
    launchd night agent (brain-sync is the master's own) learns from finished sessions at its first
    session of the day. Unless `night.mode` is written `off` (absent means shadow, Pangea 0.3.70);
    never from an unattended run nor from a cloud
    session (CLAUDE_CODE_REMOTE=true: a cloud routine once ran it and pushed to a side branch,
    2026-11-29); the script keeps its once-a-day rule, waits until `catchup_after`, and skips
    sessions still open."""
    night = cfg.get("night") if isinstance(cfg, dict) else None
    mode = night.get("mode", "shadow") if isinstance(night, dict) else "shadow"
    if mode == "off" or unattended() or is_cloud():
        return
    script = root / ".claude/skills/brain-memory/scripts/night_consolidate.py"
    if not script.is_file():
        return
    try:
        subprocess.Popen([sys.executable, str(script), "run", "--catch-up"], cwd=str(root),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        pass


def auto_open(root: Path, cfg, now: dt.datetime, session_id: str, start_update: bool = True):
    """Seal past days, create today's page, write the open record. Returns
    (notes, ctx) for the hook output, or None when there was nothing to do.
    Also called by journal-trigger.py on the first prompt of a new day when
    `upkeep.mode` is autonomous (migration 0036)."""
    current = current_day(cfg, now)
    sealed, skipped = seal_stale(root, cfg, now, current)
    created = ensure_today(root, cfg, now) if current == now.date() else False
    just = {s["date"] for s in sealed}
    unfinished = [d for d in unfinished_seals(root, cfg) if d.isoformat() not in just]
    orphaned = current == now.date() and not created and opening_orphaned(root, cfg, now)
    if not sealed and not created and not skipped and not unfinished and not orphaned:
        return None
    notes, ctx = [], ["[brain journal-auto (SessionStart hook); state data]"]
    today_rel = journal_rel(now.date())
    if created and unattended():
        atomic_write(owed_marker(root, cfg, now.date()), iso(now) + "\n", mode=0o600)
    if created:
        if start_update:
            start_pangea_update(root)
        notes.append(text("auto.opened", cfg, date=now.date().isoformat()))
        ctx.append(f"Created {today_rel} (status open).")
    if orphaned and not unattended():
        notes.append(text("auto.late_opening", cfg))
        ctx.append(f"{today_rel} was open but its opening never ran (taken by an unattended run, or its "
                   "record expired unconsumed): a new record follows; say so in the first line of your "
                   "reply (personal-brain/ob-020).")
    if not unattended() and (orphaned or created or (
            (sealed or unfinished) and journal_status(journal_path(root, cfg, now.date())) == "open")):
        rec = create_action(root, cfg, event="open", local_date=now.date(), trigger_kind="journal-auto",
                            payload=None, journal_rel_path=today_rel,
                            state_before="absent" if created else "open", session_id=session_id, now=now)
        ctx.append(OPENING_STEP.format(aid=rec["action_id"], rel=today_rel,
                                       after=", after the sealing step below" if sealed or unfinished else ""))
    if sealed or unfinished:
        paths = []
        if sealed:
            notes.append(text("auto.sealed", cfg, dates=", ".join(s["date"] for s in sealed)))
        for s in sealed:
            d = dt.date.fromisoformat(s["date"])
            paths.append(journal_rel(d))
            ctx.append(f"Sealed {journal_rel(d)}: {s['commits']} commits recorded, "
                       f"index line added: {'yes' if s['index_line_added'] else 'no'}.")
        if unfinished:
            notes.append(text("auto.unfinished", cfg, dates=", ".join(d.isoformat() for d in unfinished)))
        for d in unfinished:
            paths.append(journal_rel(d))
            ctx.append(f"Sealed earlier, recovery close never done (index line still '{PLACEHOLDER}'): "
                       f"{journal_rel(d)}; it counts as a sealed day below.")
        cur_rel = journal_rel(current)
        cur_open = journal_status(journal_path(root, cfg, current)) == "open"
        commit = paths + ["journal/index.md", "memory/working.md"] + ([cur_rel] if cur_open else [])
        ctx.append(
            "Pending recovery close, once, before answering {{OWNER}}'s first message and before the "
            "opening briefing (daily-journal › Recovery close), for each sealed day; read its page and "
            "recorded commits, never edit the sealed page: "
            f"(1) in journal/index.md replace '{PLACEHOLDER}' with a one-line summary; "
            "(2) update memory/working.md as close step 5 would have (next actions and pending "
            "decisions the page records and working.md lacks, items the page shows done), each change "
            "marked '(recovered from <date>)', nothing invented; "
            + (f"(3) append to {cur_rel} under ## Log one line per sealed day: 'Recovery close of "
               "<date>: <summary>; working.md: <what changed, or nothing>'; " if cur_open else "")
            + f"then ListAgents and commit with brain_push.py run --only for: {', '.join(commit)}. "
            "Close steps 6 and 6b (memory and skill nudges) do not run: they need the conversation.")
    if skipped:
        ctx.append(f"Sealing skipped: {skipped}.")
    return notes, ctx


def merge_worktrees(root: Path, cfg) -> tuple[str, str] | None:
    """Pangea item 32: merge the ready worktrees; (visible note, context line) or None.
    A brain without the git-work script, or any failure here, never stops the session start."""
    scripts = root / ".claude" / "skills" / "git-work" / "scripts"
    if not (scripts / "worktree_finish.py").is_file():
        return None
    try:
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import worktree_finish
        merged, kept = worktree_finish.auto(root, cfg if isinstance(cfg, dict) else {})
        line = worktree_finish.summary(merged, kept)
    except Exception as exc:
        return (text("auto.parallel_unchecked", cfg),
                f"worktrees: check failed ({type(exc).__name__}); say so in one line.")
    if not line:
        return None
    bits = []
    if merged:
        bits.append(text("auto.parallel_merged", cfg, n=len(merged)))
    if kept:
        bits.append(text("auto.parallel_waiting", cfg, n=len(kept)))
    return ", ".join(bits), line


def record_model(root: Path, cfg: dict, event: dict) -> None:
    """Pangea item 43: the session's exact model id and the night probe's, for model_watch's
    family-move check. Never stops the opening."""
    script = root / ".claude" / "skills" / "daily-journal" / "scripts" / "model_watch.py"
    if not script.is_file():
        return
    try:
        spec = importlib.util.spec_from_file_location("model_watch", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        model = event.get("model")
        mod.record(root, cfg, model if isinstance(model, str) else None)
    except (Exception, SystemExit):  # a broken or exiting script must not stop the day from opening
        pass


def cloud_start(event: dict) -> int:
    """Cloud mode (R2.1, R5): no page, no seal, no record, no pull, no jobs; only the catch-up of
    earlier session branches, then exactly one systemMessage."""
    try:
        root = find_root(event)
        result = cloud_catchup.catch_up(root)
    except Exception as exc:  # the hook never fails a session start
        result = {"state": "fetch-failed", "detail": type(exc).__name__}
    emit({"systemMessage": cloud_catchup.message(result, safe_config(event))})
    return 0


def main() -> int:
    if sys.argv[1:] == ["--seal-only"]:
        if is_cloud():  # cloud mode R2.2: the journal stays on the Mac, nothing is sealed here
            emit({"ok": True, "sealed": [], "paths": [], "skipped": []})
            return 0
        try:
            root = find_root()
            cfg = load_config(root)
            emit(seal_only(root, cfg, now_local(cfg)))
            return 0
        except Exception as exc:
            emit({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return 1
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": text("hook.invalid_input", safe_config(), hook="journal-auto", exc=exc)})
        return 0
    if is_cloud():
        return cloud_start(event)
    try:
        root = find_root(event)
        cfg = load_config(root)
        sid = event.get("session_id") if isinstance(event.get("session_id"), str) else "unknown-session"
        try:  # first: the other machine's day page; a failure here never stops the day from opening
            sync = git_sync.pull(root, cfg)
        except Exception as exc:
            sync = {"state": "failed", "detail": f"internal error ({type(exc).__name__})", "commits": 0}
        done = auto_open(root, cfg, now_local(cfg), sid, start_update=False)
        start_pangea_update(root)  # after the pull: it reads the brain as GitHub left it
        start_night_catchup(root, cfg)
        record_model(root, cfg, event)
        notes, ctx = done if done is not None else ([], ["[brain journal-auto (SessionStart hook); state data]"])
        if sync["state"] == "pulled":
            notes.insert(0, text("auto.pulled", cfg, n=sync["commits"]))
            ctx.append(f"git sync: {sync['detail']}.")
        elif sync["state"] in ("blocked", "diverged", "failed", "skipped", "protected"):
            notes.insert(0, text("auto.sync_failed", cfg))
            ctx.append(f"git sync {sync['state']}: {sync['detail']}. Say so to the owner in one line; "
                       "before the next commit, bring the branch up to date (git-work skill).")
        machine = git_sync.machine_line(root)
        if machine:
            ctx.append(machine)
        worktrees = merge_worktrees(root, cfg)
        if worktrees:
            notes.append(worktrees[0])
            ctx.append(worktrees[1])
        if done is None and len(ctx) == 1:
            return 0
        result = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                         "additionalContext": "\n".join(ctx)}}
        if notes:
            result["systemMessage"] = "📓 " + "; ".join(notes) + "."
        emit(result)
    except BrainError as exc:
        emit({"systemMessage": text("hook.error", safe_config(event), hook="journal-auto", exc=exc)})
    except Exception as exc:
        emit({"systemMessage": text("hook.internal_error", safe_config(event), hook="journal-auto",
                                    exc=type(exc).__name__)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
