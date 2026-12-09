"""Tests for daily-journal/scripts/log_trim.py (age caps on runtime logs, rb-023 R1, migration 0052).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_log_trim.py" -v
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_hooks import PY, SRC, Brain  # noqa: E402

TRIM = ".claude/skills/daily-journal/scripts/log_trim.py"
TODAY = dt.date(2027, 6, 30)


class TrimBrain(Brain):
    def __init__(self):
        super().__init__()
        dst = self.root / TRIM
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SRC / TRIM, dst)
        self.runtime = self.root / ".brain" / "runtime.nosync"

    def caps(self, value):
        """Replace the logs block of the fixture's config (None removes it)."""
        import re
        c = self.root / ".brain" / "config.md"
        t = re.sub(r'\n\s*"logs": \{[^{}]*\},', "", c.read_text(encoding="utf-8"))
        if value is not None:
            t = t.replace('"capture": {', f'"logs": {json.dumps(value)},\n  "capture": {{', 1)
        c.write_text(t, encoding="utf-8")

    def audit(self, *days):
        d = self.runtime / "audit"
        d.mkdir(parents=True, exist_ok=True)
        for n in days:
            (d / f"{(TODAY - dt.timedelta(days=n)).isoformat()}.jsonl").write_text("{}\n", encoding="utf-8")

    def approvals(self, *lines):
        d = self.runtime / "guard"
        d.mkdir(parents=True, exist_ok=True)
        (d / "approvals.jsonl").write_text("".join(x + "\n" for x in lines), encoding="utf-8")

    def line(self, days_ago, tag="x"):
        at = dt.datetime.combine(TODAY - dt.timedelta(days=days_ago), dt.time(12), dt.timezone.utc)
        return json.dumps({"at": at.isoformat(), "class": "git", "target": tag, "decision": "denied-no-grant"})

    def trim(self, *args):
        p = subprocess.run([PY, str(self.root / TRIM), "--root", str(self.root), "--today", TODAY.isoformat(), *args],
                           capture_output=True, text=True, timeout=30, cwd=str(self.root))
        return p.returncode, json.loads(p.stdout)


class TestLogTrim(unittest.TestCase):
    def setUp(self):
        self.b = TrimBrain()

    def tearDown(self):
        self.b.cleanup()

    def names(self):
        return sorted(p.name for p in (self.b.runtime / "audit").iterdir())

    def test_audit_day_files_past_the_cap_go_and_the_boundary_stays(self):
        self.b.audit(0, 180, 181, 400)
        code, out = self.b.trim()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["audit_files_removed"], 2)
        keep = [f"{(TODAY - dt.timedelta(days=n)).isoformat()}.jsonl" for n in (180, 0)]
        self.assertEqual(self.names(), keep)

    def test_files_that_are_not_day_files_are_left_alone(self):
        self.b.audit(400)
        other = self.b.runtime / "audit" / "notes.txt"
        other.write_text("keep", encoding="utf-8")
        self.b.trim()
        self.assertTrue(other.exists())
        self.assertEqual(self.names(), ["notes.txt"])

    def test_approvals_lines_past_the_cap_go_others_stay_in_order(self):
        new, edge, old, broken = self.b.line(1, "new"), self.b.line(365, "edge"), self.b.line(366, "old"), "not json"
        self.b.approvals(old, edge, broken, new)
        code, out = self.b.trim()
        self.assertEqual((code, out["approval_lines_removed"]), (0, 1), out)
        text = (self.b.runtime / "guard" / "approvals.jsonl").read_text(encoding="utf-8")
        self.assertEqual(text.splitlines(), [edge, broken, new])

    def test_approvals_file_stays_private_and_untouched_when_nothing_is_old(self):
        self.b.approvals(self.b.line(1))
        p = self.b.runtime / "guard" / "approvals.jsonl"
        p.chmod(0o600)
        before = p.stat().st_mtime_ns
        self.assertEqual(self.b.trim()[1]["approval_lines_removed"], 0)
        self.assertEqual(p.stat().st_mtime_ns, before, "no rewrite without a reason")
        self.b.approvals(self.b.line(1), self.b.line(900))
        self.b.trim()
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_a_brain_without_the_key_gets_the_defaults(self):
        self.b.caps(None)
        self.b.audit(181)
        self.b.approvals(self.b.line(366))
        _, out = self.b.trim()
        self.assertEqual((out["audit_files_removed"], out["approval_lines_removed"]), (1, 1))

    def test_config_caps_are_read(self):
        self.b.caps({"audit_days": 60, "approvals_days": 90})
        self.b.audit(61, 59)
        self.b.approvals(self.b.line(91), self.b.line(89))
        _, out = self.b.trim()
        self.assertEqual((out["audit_files_removed"], out["approval_lines_removed"]), (1, 1))

    def test_zero_turns_a_cap_off(self):
        self.b.caps({"audit_days": 0, "approvals_days": 0})
        self.b.audit(5000)
        self.b.approvals(self.b.line(5000))
        _, out = self.b.trim()
        self.assertEqual((out["audit_files_removed"], out["approval_lines_removed"]), (0, 0))

    def test_a_bad_or_too_short_cap_deletes_nothing(self):
        # prune_scan reads a 30-day window of audit: a shorter cap (a typo) would blind it.
        for bad in ({"audit_days": 7}, {"audit_days": "soon"}, {"approvals_days": -1}, {"audit_days": True}):
            with self.subTest(bad=bad):
                self.b.caps(bad)
                self.b.audit(400)
                self.b.approvals(self.b.line(900))
                code, out = self.b.trim()
                self.assertEqual(code, 1, out)
                self.assertFalse(out["ok"])
                self.assertEqual(len(self.names()), 1)
                self.assertTrue((self.b.runtime / "guard" / "approvals.jsonl").read_text(encoding="utf-8"))

    def test_a_held_lock_skips_the_run(self):
        sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))
        import lock
        lock.acquire(self.b.runtime / "locks", "log-trim", owner="other")
        self.b.audit(400)
        code, out = self.b.trim()
        self.assertEqual(code, 0, out)
        self.assertEqual(out.get("skipped"), "lock held")
        self.assertEqual(len(self.names()), 1)

    def test_no_logs_yet_is_fine_and_the_real_config_declares_the_caps(self):
        code, out = self.b.trim()
        self.assertEqual((code, out["audit_files_removed"], out["approval_lines_removed"]), (0, 0, 0))
        import re
        cfg = (SRC / ".brain/config.md").read_text(encoding="utf-8")
        self.assertTrue(re.search(r'"logs": \{\s*"audit_days": 180,\s*"approvals_days": 365', cfg))


if __name__ == "__main__":
    unittest.main()
