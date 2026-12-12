"""Tests for journal-auto.py (event-journal design A, steps 1-2 and 5; xb-015 opening record).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_journal_auto.py" -v

Reuses the fixture brain of .brain/evals/hooks/test_hooks.py, adds a
git repository with dated commits (the fixture copies .claude/hooks).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_hooks import Brain, ctx  # noqa: E402

DAY1 = "2026-09-25"
T_NEXT = "2026-09-26T08:15:00+02:00"


def start(b, now):
    return b.hook("journal-auto.py", {"session_id": "sess-A", "hook_event_name": "SessionStart",
                                      "source": "startup", "cwd": str(b.root)}, now)


class AutoBrain(Brain):
    def git(self, *args, when=None):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t")
        if when:
            env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        return subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True,
                              env=env, check=True)

    def open_day(self, date, status="open", body="## Log\n\n- did something\n"):
        p = self.journal(date)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"---\ndate: {date}\ntimezone: Europe/Rome\nstatus: {status}\n"
                     f"opened_at: {date}T09:00:00+02:00\nclosed_at: null\nprevious_day: null\n"
                     f"next_day: null\nschema_version: 1\n---\n\n# {date}\n\n{body}", encoding="utf-8")


class TestAutonomousRollover(unittest.TestCase):
    """Migration 0036: with upkeep.mode autonomous, the first prompt of a new day in a session left open
    across midnight opens the day as journal-auto does (the owner never says `buongiorno`)."""

    def setUp(self):
        self.b = AutoBrain()
        self.b.open_day(DAY1)

    def tearDown(self):
        self.b.cleanup()

    def autonomous(self):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        assert '"upkeep": {"mode": "assisted"}' in t
        c.write_text(t.replace('"upkeep": {"mode": "assisted"}', '"upkeep": {"mode": "autonomous"}', 1),
                     encoding="utf-8")

    def test_new_day_prompt_seals_opens_and_records(self):
        self.autonomous()
        code, out, _ = self.b.prompt("mi aiuti con la lettera per l'offerta?", now=T_NEXT)
        self.assertEqual(code, 0)
        self.assertEqual(self.b.fm(DAY1)["status"], "closed")
        self.assertEqual(self.b.fm("2026-09-26")["status"], "open")
        recs = self.b.records()
        self.assertEqual([(r["event"], r["trigger_kind"], r["session_id"]) for r in recs],
                         [("open", "journal-auto", "sess-A")])
        self.assertIn(recs[0]["action_id"], ctx(out))
        self.assertIn("Opening steps 1-5", ctx(out))
        self.assertIn("recovery close", ctx(out))
        self.assertNotIn("Buongiorno", out.get("systemMessage", ""))
        code, out, _ = self.b.prompt("e poi?", now=T_NEXT)
        self.assertIsNone(out, "once per day")
        self.assertEqual(len(self.b.records()), 1)

    def test_no_mode_set_is_autonomous(self):
        # Migration 0044: autonomous is the kernel default.
        c = self.b.root / ".brain" / "config.md"
        c.write_text(c.read_text(encoding="utf-8").replace('"upkeep": {"mode": "assisted"},\n  ', "", 1),
                     encoding="utf-8")
        code, out, _ = self.b.prompt("mi aiuti con la lettera?", now=T_NEXT)
        self.assertEqual(self.b.fm("2026-09-26")["status"], "open")
        self.assertNotIn("Buongiorno", out.get("systemMessage", ""))

    def test_assisted_mode_keeps_the_reminder(self):
        code, out, _ = self.b.prompt("mi aiuti con la lettera?", now=T_NEXT)
        self.assertIn("Buongiorno", out["systemMessage"])
        self.assertFalse(self.b.journal("2026-09-26").exists())
        self.assertEqual(self.b.records(), [])

    def test_before_cutoff_nothing_opens(self):
        self.autonomous()
        code, out, _ = self.b.prompt("ancora sveglia", now="2026-09-26T01:30:00+02:00")
        self.assertIsNone(out)
        self.assertEqual(self.b.fm(DAY1)["status"], "open")
        self.assertFalse(self.b.journal("2026-09-26").exists())


class TestJournalAuto(unittest.TestCase):
    def setUp(self):
        self.b = AutoBrain()

    def tearDown(self):
        self.b.cleanup()

    def test_unfinished_seal_is_asked_again_until_the_index_line_is_written(self):
        """study-brain ob-001: the sealing session ended before the recovery close; every later start asks again."""
        self.b.open_day(DAY1)
        start(self.b, T_NEXT)
        later = {"session_id": "sess-B", "hook_event_name": "SessionStart", "source": "startup",
                 "cwd": str(self.b.root)}
        code, out, _ = self.b.hook("journal-auto.py", later, "2026-09-26T11:00:00+02:00")
        c = ctx(out)
        self.assertIn("recovery close never done", c)
        self.assertIn(f"journal/2026/09/{DAY1}.md", c)
        self.assertIn("chiusura automatica da completare", out["systemMessage"])
        self.assertEqual(sorted(r["session_id"] for r in self.b.records()), ["sess-A", "sess-B"])  # uuid filenames: no order
        idx = self.b.root / "journal" / "index.md"
        idx.write_text(idx.read_text(encoding="utf-8").replace(
            "sealed automatically, summary pending", "did something"), encoding="utf-8")
        code, out, _ = self.b.hook("journal-auto.py", dict(later, session_id="sess-C"), "2026-09-26T12:00:00+02:00")
        self.assertIsNone(out, "silent once the index line is written")

    def test_consume_supersedes_sibling_opening_records(self):
        """personal-brain/ob-004: sessions started together each get an opening record; the one that runs
        the opening takes the others with it, so none stays pending for a session that never acts."""
        self.b.open_day(DAY1)
        start(self.b, T_NEXT)
        sib = {"session_id": "sess-B", "hook_event_name": "SessionStart", "source": "startup",
               "cwd": str(self.b.root)}
        self.b.hook("journal-auto.py", sib, T_NEXT)
        recs = {r["session_id"]: r["action_id"] for r in self.b.records()}
        a, b = recs["sess-A"], recs["sess-B"]
        rc, res = self.b.state("consume", a, now=T_NEXT)
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["superseded"], [b])
        rc, res = self.b.state("consume", b, now=T_NEXT)
        self.assertEqual((rc, res.get("superseded_by")), (0, a), "a superseded record is a no-op")
        stop = {"session_id": "sess-B", "hook_event_name": "Stop", "stop_hook_active": False}
        self.assertIsNone(self.b.hook("journal-guard.py", stop, T_NEXT)[1])
        self.assertEqual(self.b.state("complete-open", a, now=T_NEXT)[0], 0)
        st = {r["action_id"]: r["status"] for r in self.b.records()}
        self.assertEqual(st, {a: "completed", b: "completed"})
        self.assertEqual(self.b.state("pending", now=T_NEXT)[1]["pending"], [])

    def test_consume_leaves_other_days_alone(self):
        self.b.open_day(DAY1)
        start(self.b, T_NEXT)
        old = {"session_id": "sess-B", "hook_event_name": "SessionStart", "source": "startup",
               "cwd": str(self.b.root)}
        self.b.hook("journal-auto.py", old, T_NEXT)
        recs = {r["session_id"]: r["action_id"] for r in self.b.records()}
        self.b.state("abandon", recs["sess-B"], now=T_NEXT)
        rc, res = self.b.state("consume", recs["sess-A"], now=T_NEXT)
        self.assertEqual((rc, res["superseded"]), (0, []), "abandoned records stay abandoned")

    def test_creates_today_with_links(self):
        self.b.open_day(DAY1, status="closed")
        code, out, _ = start(self.b, T_NEXT)
        self.assertEqual(code, 0)
        self.assertEqual(self.b.fm("2026-09-26")["status"], "open")
        self.assertEqual(str(self.b.fm("2026-09-26")["previous_day"]), DAY1)
        self.assertEqual(str(self.b.fm(DAY1)["next_day"]), "2026-09-26")
        self.assertIn("aperto", out["systemMessage"])

    def test_new_day_starts_the_pangea_update_in_the_background(self):
        """{{OWNER}}, 2026-11-04: once a day, at the opening, the brain checks Pangea for a newer kernel."""
        import time
        marker = self.b.root / "pangea-called.txt"
        stub = self.b.root / ".claude/skills/daily-journal/scripts/pangea_update.py"
        stub.write_text("import sys\nfrom pathlib import Path\n"
                        f"Path({str(marker)!r}).write_text(' '.join(sys.argv[1:]))\n", encoding="utf-8")
        self.b.open_day(DAY1, status="closed")
        start(self.b, T_NEXT)
        for _ in range(50):
            if marker.exists():
                break
            time.sleep(0.1)
        self.assertEqual(marker.read_text(), "run")
        marker.unlink()
        # 0.3.64 item 18: every session start runs it too, so an urgent release lands at once;
        # the updater itself checks normal releases only once a day
        start(self.b, "2026-09-26T09:15:00+02:00")
        for _ in range(50):
            if marker.exists():
                break
            time.sleep(0.1)
        self.assertEqual(marker.read_text(), "run")

    def _night(self, mode):
        """A night_consolidate.py stub that records its arguments, and `night.mode` set to `mode`."""
        import re
        marker = self.b.root / "night-called.txt"
        stub = self.b.root / ".claude/skills/brain-memory/scripts/night_consolidate.py"
        stub.parent.mkdir(parents=True, exist_ok=True)
        stub.write_text("import sys\nfrom pathlib import Path\n"
                        f"Path({str(marker)!r}).write_text(' '.join(sys.argv[1:]))\n", encoding="utf-8")
        c = self.b.root / ".brain/config.md"
        t = re.sub(r'\n\s*"night": \{[^{}]*\},', "", c.read_text(encoding="utf-8"))
        if mode is not None:
            t = t.replace('"logs": {', f'"night": {{"mode": "{mode}"}},\n  "logs": {{', 1)
            self.assertIn(f'"night": {{"mode": "{mode}"}}', t)
        c.write_text(t, encoding="utf-8")
        return marker

    def _wait(self, marker, tries=30):
        import time
        for _ in range(tries):
            if marker.exists():
                return True
            time.sleep(0.1)
        return False

    def test_a_session_start_launches_the_night_catch_up_when_the_night_job_is_on(self):
        """Pangea (handoff 20261123-2325 step 4): brains without brain-sync's night agent run the
        night pass from their first session; the script itself keeps the once-a-day rule."""
        for mode in ("live", "shadow"):
            marker = self._night(mode)
            start(self.b, T_NEXT)
            self.assertTrue(self._wait(marker), mode)
            self.assertEqual(marker.read_text(), "run --catch-up")
            marker.unlink()

    def test_no_night_catch_up_when_the_night_job_is_off(self):
        marker = self._night("off")
        start(self.b, T_NEXT)
        self.assertFalse(self._wait(marker, tries=10))

    def test_an_unset_night_mode_launches_the_catch_up(self):
        """Pangea 0.3.70 R1 (self-maintenance-on-0370-requirement.md): an absent mode means shadow."""
        marker = self._night(None)
        start(self.b, T_NEXT)
        self.assertTrue(self._wait(marker))
        self.assertEqual(marker.read_text(), "run --catch-up")

    def test_an_unattended_session_never_launches_the_night_catch_up(self):
        marker = self._night("live")
        with mock.patch.dict(os.environ, {"BRAIN_UNATTENDED": "1"}):
            start(self.b, T_NEXT)
        self.assertFalse(self._wait(marker, tries=10))

    def test_a_cloud_session_never_launches_the_night_catch_up(self):
        """2026-11-29: the weekly-watch cloud routine's session ran the night pass in the cloud and
        pushed its memory merge to a side branch. Cloud sessions set CLAUDE_CODE_REMOTE=true."""
        marker = self._night("live")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            start(self.b, T_NEXT)
        self.assertFalse(self._wait(marker, tries=10))

    def test_a_local_session_with_the_cloud_flag_unset_or_false_still_launches_it(self):
        for value in (None, "false"):
            marker = self._night("live")
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_REMOTE"}
            if value is not None:
                env["CLAUDE_CODE_REMOTE"] = value
            with mock.patch.dict(os.environ, env, clear=True):
                start(self.b, T_NEXT)
            self.assertTrue(self._wait(marker), value)
            marker.unlink()

    def test_creator_gets_one_signed_opening_record(self):
        """xb-015: only the session that creates today's page gets the opening, as a valid record."""
        code, out, _ = start(self.b, T_NEXT)
        recs = self.b.records()
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertEqual((rec["event"], rec["trigger_kind"], rec["session_id"], rec["status"],
                          rec["journal_state_before"]), ("open", "journal-auto", "sess-A", "pending", "absent"))
        self.assertIn(rec["action_id"], ctx(out))
        self.assertIn("Opening steps 1-5", ctx(out))
        self.assertNotIn("No action record", ctx(out))
        rc, st = self.b.state("status", now=T_NEXT)
        self.assertEqual([r["action_id"] for r in st["records"]], [rec["action_id"]], "validates")
        code, out, _ = start(self.b, T_NEXT)
        self.assertIsNone(out)
        self.assertEqual(len(self.b.records()), 1)

    def test_stop_guard_enforces_the_opening_once(self):
        start(self.b, T_NEXT)
        stop = {"session_id": "sess-A", "hook_event_name": "Stop", "stop_hook_active": False}
        rc, out, _ = self.b.hook("journal-guard.py", stop, T_NEXT)
        self.assertEqual(out["decision"], "block")
        self.assertIn(self.b.records()[0]["action_id"], out["reason"])
        self.assertIsNone(self.b.hook("journal-guard.py", stop, T_NEXT)[1], "one continuation only")
        rc, out, _ = self.b.hook("journal-guard.py", dict(stop, session_id="sess-B"), T_NEXT)
        self.assertIsNone(out, "other sessions are not blocked")

    def test_consumed_opening_lets_the_session_stop(self):
        start(self.b, T_NEXT)
        aid = self.b.records()[0]["action_id"]
        self.assertEqual(self.b.state("consume", aid, now=T_NEXT)[0], 0)
        self.assertEqual(self.b.state("complete-open", aid, now=T_NEXT)[0], 0)
        stop = {"session_id": "sess-A", "hook_event_name": "Stop", "stop_hook_active": False}
        self.assertIsNone(self.b.hook("journal-guard.py", stop, T_NEXT)[1])

    def test_sealing_with_today_open_gets_the_record_too(self):
        self.b.open_day(DAY1)
        self.b.open_day("2026-09-26")
        code, out, _ = start(self.b, T_NEXT)
        self.assertIn("2026-09-25", out["systemMessage"])
        recs = self.b.records()
        self.assertEqual([(r["event"], r["journal_state_before"]) for r in recs], [("open", "open")])
        self.assertIn("after the sealing step", ctx(out))

    def test_idempotent_second_start_is_silent(self):
        start(self.b, T_NEXT)
        text = self.b.journal("2026-09-26").read_text(encoding="utf-8")
        code, out, _ = start(self.b, T_NEXT)
        self.assertEqual((code, out), (0, None))
        self.assertEqual(self.b.journal("2026-09-26").read_text(encoding="utf-8"), text)

    def test_seals_open_past_day_with_commits_and_index(self):
        self.b.git("init", "-q")
        self.b.open_day(DAY1)
        self.b.git("add", "-A")
        self.b.git("commit", "-q", "-m", "day one work", when=f"{DAY1}T10:00:00+02:00")
        self.b.git("commit", "-q", "--allow-empty", "-m", "next day work", when="2026-09-26T07:00:00+02:00")
        code, out, _ = start(self.b, T_NEXT)
        self.assertEqual(code, 0)
        fm = self.b.fm(DAY1)
        self.assertEqual(fm["status"], "closed")
        self.assertIsNotNone(fm["closed_at"])
        text = self.b.journal(DAY1).read_text(encoding="utf-8")
        self.assertIn("## Commits (recorded at sealing)", text)
        self.assertIn("day one work", text)
        self.assertNotIn("next day work", text)
        self.assertIn("Sealed automatically", text)
        idx = (self.b.root / "journal" / "index.md").read_text(encoding="utf-8")
        self.assertIn(f"- [{DAY1}](2026/09/{DAY1}.md) — closed — sealed automatically, summary pending", idx)
        self.assertIn("chiusi in automatico", out["systemMessage"])
        self.assertIn("brain_push.py run --only", ctx(out))

    def test_seal_asks_for_recovery_close_into_today(self):
        self.b.open_day(DAY1)
        _, out, _ = start(self.b, T_NEXT)
        c = ctx(out)
        self.assertIn("Recovery close", c)
        self.assertIn("never edit the sealed page", c)
        self.assertIn("memory/working.md", c)
        self.assertIn("(recovered from <date>)", c)
        self.assertIn("append to journal/2026/09/2026-09-26.md under ## Log", c)
        self.assertIn("journal/2026/09/2026-09-26.md", c.split("run --only for:")[1])
        self.assertIn("before the opening briefing", c)

    def test_recovery_log_line_targets_current_day_before_cutoff(self):
        self.b.open_day("2026-09-24")
        self.b.open_day(DAY1)
        _, out, _ = start(self.b, "2026-09-26T01:30:00+02:00")
        c = ctx(out)
        self.assertIn(f"append to journal/2026/09/{DAY1}.md under ## Log", c)
        self.assertNotIn("2026-09-26.md", c)

    def test_recovery_skips_log_line_when_current_day_closed(self):
        self.b.open_day("2026-09-24")
        self.b.open_day(DAY1, status="closed")
        _, out, _ = start(self.b, "2026-09-26T01:30:00+02:00")
        c = ctx(out)
        self.assertIn("Recovery close", c)
        self.assertNotIn("under ## Log", c)
        self.assertNotIn(f"{DAY1}.md", c.split("run --only for:")[1])

    def test_close_pending_day_is_sealed_and_closed_day_untouched(self):
        self.b.open_day("2026-09-24", status="closed")
        before = self.b.journal("2026-09-24").read_text(encoding="utf-8")
        self.b.open_day(DAY1, status="close-pending")
        start(self.b, T_NEXT)
        self.assertEqual(self.b.fm(DAY1)["status"], "closed")
        self.assertEqual(self.b.journal("2026-09-24").read_text(encoding="utf-8"), before)

    def test_late_night_keeps_yesterday_open_and_creates_nothing(self):
        self.b.open_day(DAY1)
        code, out, _ = start(self.b, "2026-09-26T01:30:00+02:00")
        self.assertEqual((code, out), (0, None))
        self.assertEqual(self.b.records(), [])
        self.assertEqual(self.b.fm(DAY1)["status"], "open")
        self.assertFalse(self.b.journal("2026-09-26").exists())

    def test_late_night_seals_day_before_yesterday(self):
        self.b.open_day("2026-09-24")
        self.b.open_day(DAY1)
        start(self.b, "2026-09-26T01:30:00+02:00")
        self.assertEqual(self.b.fm("2026-09-24")["status"], "closed")
        self.assertEqual(self.b.fm(DAY1)["status"], "open")

    def test_lock_held_skips_sealing(self):
        self.b.open_day(DAY1)
        lk = subprocess.run([sys.executable, str(self.b.root / ".claude/hooks/_lib/lock.py"),
                             "acquire", "journal-close", "--owner", "other"],
                            capture_output=True, text=True, env=self.b.env(T_NEXT))
        self.assertEqual(lk.returncode, 0, lk.stdout + lk.stderr)
        code, out, _ = start(self.b, T_NEXT)
        self.assertEqual(self.b.fm(DAY1)["status"], "open")
        self.assertIn("Sealing skipped", ctx(out))
        self.assertTrue(self.b.journal("2026-09-26").exists())

    def test_no_git_repo_still_seals(self):
        self.b.open_day(DAY1)
        code, out, _ = start(self.b, T_NEXT)
        self.assertEqual(code, 0)
        self.assertEqual(self.b.fm(DAY1)["status"], "closed")
        self.assertNotIn("## Commits", self.b.journal(DAY1).read_text(encoding="utf-8"))

    def test_invalid_input_never_blocks(self):
        code, out, _ = self.b.hook("journal-auto.py", None, T_NEXT, raw="not json")
        self.assertEqual(code, 0)
        self.assertIn("non valido", out["systemMessage"])


class TestSealOnly(unittest.TestCase):
    """`--seal-only` (brain-sync, launchd): seals past days, opens nothing, writes no record."""

    def setUp(self):
        self.b = AutoBrain()

    def tearDown(self):
        self.b.cleanup()

    def seal_only(self, now):
        p = subprocess.run([sys.executable, str(self.b.root / ".claude/hooks/journal-auto.py"), "--seal-only"],
                           capture_output=True, text=True, env=self.b.env(now), timeout=30, stdin=subprocess.DEVNULL)
        return p.returncode, json.loads(p.stdout)

    def test_seals_past_day_without_opening_today(self):
        self.b.open_day(DAY1)
        code, out = self.seal_only(T_NEXT)
        self.assertEqual(code, 0)
        self.assertEqual(out["sealed"], [DAY1])
        self.assertEqual(out["paths"], [f"journal/2026/09/{DAY1}.md", "journal/index.md"])
        self.assertEqual(self.b.fm(DAY1)["status"], "closed")
        self.assertFalse(self.b.journal("2026-09-26").exists())
        self.assertEqual(self.b.records(), [])
        self.assertIn("sealed automatically, summary pending",
                      (self.b.root / "journal/index.md").read_text(encoding="utf-8"))

    def test_next_session_runs_the_recovery_close(self):
        self.b.open_day(DAY1)
        self.seal_only(T_NEXT)
        code, out, _ = start(self.b, "2026-09-26T10:00:00+02:00")
        self.assertIn("recovery close never done", ctx(out))
        self.assertEqual(self.b.fm("2026-09-26")["status"], "open")
        self.assertEqual(len(self.b.records()), 1)

    def test_before_cutoff_and_idempotent(self):
        self.b.open_day(DAY1)
        self.assertEqual(self.seal_only("2026-09-26T01:30:00+02:00")[1]["sealed"], [])
        self.assertEqual(self.seal_only(T_NEXT)[1]["sealed"], [DAY1])
        self.assertEqual(self.seal_only(T_NEXT)[1], {"ok": True, "sealed": [], "paths": [], "skipped": None})

    def test_lock_held_reports_skip(self):
        self.b.open_day(DAY1)
        subprocess.run([sys.executable, str(self.b.root / ".claude/hooks/_lib/lock.py"),
                        "acquire", "journal-close", "--owner", "other"],
                       capture_output=True, text=True, env=self.b.env(T_NEXT), check=True)
        code, out = self.seal_only(T_NEXT)
        self.assertEqual((out["sealed"], self.b.fm(DAY1)["status"]), ([], "open"))
        self.assertIn("journal-close", out["skipped"])


class TestSkippedOpening(unittest.TestCase):
    """personal-brain/ob-020: an opening record that a night session took, or that expired unconsumed,
    left the day without an opening and without a word to the owner."""

    def setUp(self):
        self.b = AutoBrain()

    def tearDown(self):
        self.b.cleanup()

    def session(self, sid, now, unattended=False):
        payload = {"session_id": sid, "hook_event_name": "SessionStart", "source": "startup",
                   "cwd": str(self.b.root)}
        with mock.patch.dict(os.environ):
            os.environ.pop("BRAIN_UNATTENDED", None)
            if unattended:
                os.environ["BRAIN_UNATTENDED"] = "1"
            return self.b.hook("journal-auto.py", payload, now)

    def prompt(self, sid, now, unattended=False):
        with mock.patch.dict(os.environ):
            os.environ.pop("BRAIN_UNATTENDED", None)
            if unattended:
                os.environ["BRAIN_UNATTENDED"] = "1"
            return self.b.prompt("mi aiuti con la mail?", now=now, session=sid)

    def test_a_page_pulled_from_another_machine_is_not_reopened(self):
        # code-reviewer 2026-11-13: records stay on their machine, the page travels with git.
        self.b.open_day("2026-09-26")
        self.assertIsNone(self.session("sess-A", T_NEXT)[1])
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T13:00:00+02:00")[1])
        self.assertEqual(self.b.records(), [])

    def test_before_the_cutoff_nothing_is_reminded(self):
        self.session("night", "2026-09-26T00:30:00+02:00", unattended=True)
        self.b.open_day("2026-09-26")
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T01:30:00+02:00")[1])

    def test_a_reissued_record_keeps_reminding_inside_the_grace(self):
        self.session("sess-A", T_NEXT)
        self.prompt("sess-A", "2026-09-26T13:00:00+02:00")
        code, out, _ = self.prompt("sess-A", "2026-09-26T13:05:00+02:00")
        self.assertIn("has not run", ctx(out))
        self.assertEqual(len(self.b.records()), 2, "no third record")

    def done(self, aid, now):
        self.assertEqual(self.b.state("consume", aid, now=now)[0], 0)
        self.assertEqual(self.b.state("complete-open", aid, now=now)[0], 0)

    def test_unattended_start_opens_the_page_but_takes_no_opening(self):
        self.session("night", "2026-09-26T05:43:00+02:00", unattended=True)
        self.assertEqual(self.b.fm("2026-09-26")["status"], "open")
        self.assertEqual(self.b.records(), [])

    def test_first_attended_start_after_a_night_run_gets_the_opening(self):
        self.session("night", "2026-09-26T05:43:00+02:00", unattended=True)
        code, out, _ = self.session("sess-B", T_NEXT)
        recs = self.b.records()
        self.assertEqual([(r["session_id"], r["status"]) for r in recs], [("sess-B", "pending")])
        self.assertIn(recs[0]["action_id"], ctx(out))
        self.assertIn("Opening steps 1-5", ctx(out))

    def test_live_record_of_another_session_gives_no_second_one(self):
        self.session("sess-A", T_NEXT)
        code, out, _ = self.session("sess-B", "2026-09-26T08:30:00+02:00")
        self.assertIsNone(out)
        self.assertEqual([r["session_id"] for r in self.b.records()], ["sess-A"])

    def test_expired_record_is_reissued_to_the_next_session(self):
        self.session("sess-A", T_NEXT)
        code, out, _ = self.session("sess-B", "2026-09-26T13:00:00+02:00")
        recs = {r["session_id"]: r["action_id"] for r in self.b.records()}
        self.assertEqual(set(recs), {"sess-A", "sess-B"})
        self.assertIn(recs["sess-B"], ctx(out))
        self.assertEqual(self.b.state("consume", recs["sess-B"], now="2026-09-26T13:01:00+02:00")[0], 0)

    def test_completed_or_abandoned_opening_is_never_reissued(self):
        self.session("sess-A", T_NEXT)
        self.done(self.b.records()[0]["action_id"], T_NEXT)
        self.assertIsNone(self.session("sess-B", "2026-09-26T13:00:00+02:00")[1])
        self.assertIsNone(self.prompt("sess-B", "2026-09-26T13:05:00+02:00")[1])
        self.assertEqual(len(self.b.records()), 1)

    def test_abandoned_opening_counts_as_done(self):
        self.session("sess-A", T_NEXT)
        self.b.state("abandon", self.b.records()[0]["action_id"], now=T_NEXT)
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T13:00:00+02:00")[1])
        self.assertEqual(len(self.b.records()), 1)

    def test_prompt_reminds_after_a_grace_until_the_opening_runs(self):
        self.session("sess-A", T_NEXT)
        aid = self.b.records()[0]["action_id"]
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T08:20:00+02:00")[1], "grace: it may be running")
        code, out, _ = self.prompt("sess-A", "2026-09-26T08:40:00+02:00")
        self.assertIn(aid, ctx(out))
        self.assertIn("has not run", ctx(out))
        self.assertIn("first line", ctx(out))
        self.assertIn("apertura", out["systemMessage"])
        code, out, _ = self.prompt("sess-A", "2026-09-26T08:45:00+02:00")
        self.assertIn(aid, ctx(out), "every prompt until it runs")
        self.done(aid, "2026-09-26T08:46:00+02:00")
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T08:50:00+02:00")[1])

    def test_consumed_opening_in_progress_is_not_nagged(self):
        self.session("sess-A", T_NEXT)
        aid = self.b.records()[0]["action_id"]
        self.assertEqual(self.b.state("consume", aid, now=T_NEXT)[0], 0)
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T08:40:00+02:00")[1])

    def test_prompt_reissues_an_expired_record_for_its_session(self):
        self.session("sess-A", T_NEXT)
        old = self.b.records()[0]["action_id"]
        code, out, _ = self.prompt("sess-A", "2026-09-26T13:00:00+02:00")
        new = [r["action_id"] for r in self.b.records() if r["action_id"] != old]
        self.assertEqual(len(new), 1)
        self.assertIn(new[0], ctx(out))
        self.assertIn("has not run", ctx(out))

    def test_prompt_in_a_session_started_before_the_page_gets_the_opening(self):
        self.session("night", "2026-09-26T05:43:00+02:00", unattended=True)
        code, out, _ = self.prompt("sess-C", "2026-09-26T09:00:00+02:00")
        recs = self.b.records()
        self.assertEqual([r["session_id"] for r in recs], ["sess-C"])
        self.assertIn(recs[0]["action_id"], ctx(out))

    def test_unattended_prompt_is_never_reminded(self):
        self.session("night", "2026-09-26T05:43:00+02:00", unattended=True)
        self.assertIsNone(self.prompt("night", "2026-09-26T06:30:00+02:00", unattended=True)[1])
        self.assertEqual(self.b.records(), [])

    def test_closed_or_close_pending_day_is_not_reminded(self):
        self.b.open_day("2026-09-26", status="close-pending")
        self.assertIsNone(self.prompt("sess-A", "2026-09-26T13:00:00+02:00")[1])
        self.assertEqual(self.b.records(), [])


if __name__ == "__main__":
    unittest.main()
