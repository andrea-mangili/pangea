"""Round-2 extra tests for error_triage.py (R5.2c, R5.2e, R5.7), written from the requirement.
New class; the locked AcceptanceErrorTriageTests is not edited. Synthetic data only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_error_triage import AcceptanceErrorTriageTests as _Base  # noqa: E402


class ErrorTriageMutExtra2Tests(_Base):

    # R5.2(c): the window is [at, at + seconds] inclusive; a 0-second run still covers its own instant
    def test_zero_second_run_hides_hook_error_at_same_instant(self):
        for day in (self.D1, self.D2):
            self.append(self.rt("test-ledger", "runs.jsonl"),
                        [{"at": f"{day}T09:00:00+01:00", "seconds": 0, "ok": True}])
            self.put_hook_error(day)  # at = {day}T09:00:00+01:00, the run's start
        self.assertEqual(self.cands(), 0)

    # R5.2(c): one second after a 0-second run is outside the window
    def test_hook_error_after_zero_second_run_counts(self):
        for day in (self.D1, self.D2):
            self.append(self.rt("test-ledger", "runs.jsonl"),
                        [{"at": f"{day}T08:59:59+01:00", "seconds": 0, "ok": True}])
            self.put_hook_error(day)
        self.assertEqual(self.cands(), 1)

    # R5.2(c): a hook error exactly at the end of the window (at + seconds) is hidden
    def test_hook_error_at_window_end_is_hidden(self):
        for day in (self.D1, self.D2):
            self.append(self.rt("test-ledger", "runs.jsonl"),
                        [{"at": f"{day}T08:59:00+01:00", "seconds": 60, "ok": True}])
            self.put_hook_error(day)
        self.assertEqual(self.cands(), 0)

    # R5.2(e): an empty pattern means the full run
    def test_empty_pattern_is_full(self):
        for day in (self.D1, self.D2):
            self.put_test_run(day, False, pattern="")
        rc, out, err = self.tri()
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["candidates"], 1)
        self.assertIn("tests: failing run (full)", self.report())

    # R5.7: an existing review file without a trailing newline gets a clean append
    def test_review_without_trailing_newline_is_appended_cleanly(self):
        self.two("boom happened")
        self.review_path().parent.mkdir(parents=True, exist_ok=True)
        self.review_path().write_text("# Night review\n\n- [ ] existing item", encoding="utf-8")
        out = self.live()
        self.assertEqual(out.get("written"), "memory/night-review.md")
        text = self.review()
        self.assertTrue(text.startswith("# Night review\n\n- [ ] existing item\n\n## " + self.TODAY + "\n\n- [ ] error: "), text)
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(text.count("- [ ] existing item"), 1)


for _n in dir(_Base):
    if _n.startswith("test_"):
        setattr(ErrorTriageMutExtra2Tests, _n, None)
del _Base, _n

if __name__ == "__main__":
    unittest.main()
