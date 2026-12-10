"""Extra tests for rules R5.2-R5.7 of projects/brain-system/evals-observability/requirement.md
(error_triage.py), written from the requirement to kill mutants the locked class misses.
New class: the locked AcceptanceErrorTriageTests is not edited. Synthetic data only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_error_triage import AcceptanceErrorTriageTests as _Base  # noqa: E402


class ErrorTriageMutExtraTests(_Base):
    """Reuses the fixture helpers of the locked class; none of its tests run again."""

    # R5 (CLI): a failed result exits non-zero
    def test_failed_result_exits_one(self):
        self.et(mode="bogus")
        rc, out, err = self.tri()
        self.assertEqual(out["result"], "failed")
        self.assertEqual(rc, 1)

    # R5: bad settings give result failed (not a crash, not null)
    def test_bad_window_setting_is_a_failed_result(self):
        self.et(window_days="abc")
        rc, out, err = self.tri()
        self.assertIsNotNone(out, err)
        self.assertEqual(out["result"], "failed")
        self.assertEqual(rc, 1)

    # R5.4 / R5.2(b): the session id of an audit line is the distinct session; one session on two days is 1 session
    def test_audit_one_session_two_days_is_not_a_candidate(self):
        self.put_audit(self.D1, session="aaaaaaaa-end", exit_code=1)
        self.put_audit(self.D2, session="aaaaaaaa-end", exit_code=1)
        self.assertEqual(self.cands(), 0)

    def test_audit_two_sessions_two_days_is_a_candidate(self):
        self.put_audit(self.D1, session="aaaaaaaa-end", exit_code=1)
        self.put_audit(self.D2, session="bbbbbbbb-end", exit_code=1)
        self.assertEqual(self.cands(), 1)

    # R5.4: a session id that is not a string counts as no session (one per day)
    def test_audit_non_string_session_counts_as_no_session(self):
        self.put_audit(self.D1, session=12345, exit_code=1)
        self.put_audit(self.D2, session=12345, exit_code=1)
        self.assertEqual(self.cands(), 1)

    # R5.3: "Exit code N" alone on the first line (no next line) gives head "exit N"
    def test_capture_exit_code_without_second_line(self):
        self.two("Exit code 3")
        rc, out, err = self.tri()
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["candidates"], 1)
        self.assertIn("Bash: exit 3 —", self.report())

    # R5.2(c): a hook line whose time cannot be parsed is not inside any test run, so it counts
    def test_unparsable_time_hook_error_still_counts(self):
        for day in (self.D1, self.D2):
            self.append(self.rt("hook-errors", f"{day}.jsonl"),
                        [{"at": f"{day}T09:00:00+01:00 junk", "hook": "foo", "message": "⚠️ brain foo: broke"}])
        self.put_test_run(self.D1, True)
        self.assertEqual(self.cands(), 1)

    # R5.2(c): a ledger line with a non-numeric `seconds` is ignored, never fatal
    def test_ledger_line_with_bad_seconds_is_skipped(self):
        self.append(self.rt("test-ledger", "runs.jsonl"),
                    [{"at": f"{self.D1}T12:00:00+01:00", "seconds": "abc", "ok": True},
                     {"at": f"{self.D2}T12:00:00+01:00", "seconds": True, "ok": True}])
        for day in (self.D1, self.D2):
            self.put_hook_error(day)
        rc, out, err = self.tri()
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["candidates"], 1)

    # R5.2(c): boolean seconds is not a duration: the one-second "window" must not hide a hook error
    def test_ledger_bool_seconds_is_not_a_window(self):
        for day in (self.D1, self.D2):
            self.append(self.rt("test-ledger", "runs.jsonl"),
                        [{"at": f"{day}T09:00:00+01:00", "seconds": True, "ok": True}])
            self.put_hook_error(day)
        self.assertEqual(self.cands(), 1)

    # R5.7: outside a git repository nothing is dirty: the review file is written
    def test_live_writes_review_outside_git(self):
        self.two("boom happened")
        out = self.live()
        self.assertEqual(out.get("written"), "memory/night-review.md")
        self.assertIn("- [ ] error:", self.review())

    # R5.7: git failing for another reason means uncertain state: write nothing, say so
    def test_live_git_error_blocks_the_write(self):
        (self.root / ".git").write_text("garbage\n", encoding="utf-8")
        self.two("boom happened")
        out = self.live()
        self.assertIn("review_not_written", out)
        self.assertNotIn("written", out)
        self.assertEqual(self.review(), "")

    # R5.7: git not runnable at all: write nothing, say so
    def test_live_no_git_binary_blocks_the_write(self):
        self.two("boom happened")
        self.et(mode="live")
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        env["PATH"] = str(self.work)
        p = subprocess.run([sys.executable, str(self.root / self.SCRIPT), "run", "--root", str(self.root),
                            "--date", self.TODAY], capture_output=True, text=True, env=env, timeout=90)
        out = json.loads(p.stdout)
        self.assertIn("review_not_written", out)
        self.assertEqual(self.review(), "")


for _n in dir(_Base):
    if _n.startswith("test_"):
        setattr(ErrorTriageMutExtraTests, _n, None)
del _Base, _n

if __name__ == "__main__":
    unittest.main()
