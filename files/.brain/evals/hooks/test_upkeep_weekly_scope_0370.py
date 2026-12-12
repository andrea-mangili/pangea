"""Acceptance tests for Pangea 0.3.70 R4.1 (weekly-review due item) and R5.1 (scope due item).

Requirement: projects/brain-system/init-prompt-v0/proposals/self-maintenance-on-0370-requirement.md § R4, R5.
Written before the code, from the requirement only. The fixture brain and the stubbed lint scripts are the
ones of test_upkeep_scan.py. Synthetic data, no network.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_upkeep_weekly_scope_0370.py -v
"""
from __future__ import annotations

import datetime as dt
import json
import random
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_upkeep_scan as tus  # noqa: E402


class AcceptanceUpkeepWeeklyReviewTests(unittest.TestCase):
    BLOCK = re.compile(r"(```json brain-config[ \t]*\n)(.*?)(\n```)", re.S)
    ROW = "| src-001 | Example docs | L1 | https://example.invalid/docs | 2026-12-01 | 2026-12-01 | active |"
    HEADER = ("# Source registry\n\n| id | name | level | url | added | checked | status |\n"
              "|---|---|---|---|---|---|---|\n")
    TODAY = "2026-12-09"  # a Wednesday, ISO week 2026-W50

    def setUp(self):
        self.b = tus.ScanBrain()
        self.b.stubs()
        self.b.day("2026-12-08")
        self.scope("approved")  # keep the scope item out of the way
        self.registry([self.ROW])

    def tearDown(self):
        self.b.cleanup()

    # helpers -------------------------------------------------------------------------------
    def set_rituals(self, value):
        """value None removes the `rituals` object; a dict replaces it."""
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        m = self.BLOCK.search(t)
        cfg = json.loads(m.group(2))
        cfg.pop("rituals", None)
        if value is not None:
            cfg["rituals"] = value
        c.write_text(t[:m.start(2)] + json.dumps(cfg, indent=2) + t[m.end(2):], encoding="utf-8")

    def registry(self, rows):
        p = self.b.root / ".brain" / "source-registry.md"
        p.write_text(self.HEADER + "".join(r + "\n" for r in rows), encoding="utf-8")

    def scope(self, status):
        p = self.b.root / ".brain" / "scope.md"
        if status is None:
            p.unlink(missing_ok=True)
        else:
            p.write_text(f"---\nid: scope\nstatus: {status}\n---\n\n# Scope\n", encoding="utf-8")

    def label(self, date):
        y, w, _ = dt.date.fromisoformat(date).isocalendar()
        return f"{y}-W{w:02d}"

    def report(self, date, name=None):
        """this week's report, in the month folder (dates used are on days 8-21: month unambiguous)."""
        d = self.b.root / "reports" / "weekly" / date[:7]
        d.mkdir(parents=True, exist_ok=True)
        p = d / (name or f"{self.label(date)}.md")
        p.write_text("# Weekly report\n", encoding="utf-8")
        return p

    def due(self, today=None):
        return {d["id"]: d for d in self.b.scan(today or self.TODAY)["due"]}

    def random_dates(self, n=12):
        rng = random.Random(370)
        out = []
        for _ in range(n):
            y, m, d = rng.randint(2025, 2028), rng.randint(1, 12), rng.randint(8, 21)
            out.append(f"{y}-{m:02d}-{d:02d}")
        return out

    def test_a_report_filed_under_the_other_month_of_its_week_counts(self):
        """Breaks if the report is looked for only in today's month folder: a week across two months is
        filed under its Thursday's month (2026-W49: Monday 30 November, report in 2026-12/)."""
        d = self.b.root / "reports" / "weekly" / "2026-12"
        self.assertIn("weekly-review", self.due("2026-11-30"))
        d.mkdir(parents=True)
        (d / "2026-W49.md").write_text("# Weekly report\n", encoding="utf-8")
        self.assertNotIn("weekly-review", self.due("2026-11-30"))
        self.assertIn("weekly-review", self.due("2026-12-09"))

    # R4.1: the item ------------------------------------------------------------------------
    def test_item_has_the_required_shape_when_the_flag_is_absent(self):
        """Breaks if the item is missing when `rituals.weekly_review` is absent (default must be true), has a
        different id or procedure, or a week label that is not the ISO week of today."""
        self.set_rituals(None)
        for date in self.random_dates():
            with self.subTest(today=date):
                item = self.due(date).get("weekly-review")
                self.assertIsNotNone(item, f"no weekly-review item on {date}")
                self.assertEqual((item["procedure"], item["week"]), ("source-watch", self.label(date)))

    def test_item_appears_when_the_flag_is_true_and_the_rituals_object_has_other_keys(self):
        """Breaks if the item needs the flag to be spelled out, or reads another key of `rituals`."""
        self.set_rituals({"weekly_review": True})
        self.assertEqual(self.due()["weekly-review"]["week"], "2026-W50")
        self.set_rituals({"something_else": False})
        self.assertIn("weekly-review", self.due())

    def test_week_label_is_the_iso_week_at_year_boundaries(self):
        """Breaks if the label uses the calendar year or %W/%U numbering instead of ISO 8601: 2027-01-01 is
        2026-W53, 2024-12-30 is 2025-W01, 2026-01-28 is 2026-W05."""
        for today, week in (("2026-01-28", "2026-W05"), ("2027-01-01", "2026-W53"),
                            ("2024-12-30", "2025-W01"), ("2026-12-09", "2026-W50")):
            with self.subTest(today=today):
                self.assertEqual(self.due(today)["weekly-review"]["week"], week)

    def test_no_item_when_the_flag_is_false(self):
        """existing-safe guard: breaks if `rituals.weekly_review: false` is ignored."""
        self.set_rituals({"weekly_review": False})
        self.assertNotIn("weekly-review", self.due())

    def test_no_item_when_no_source_is_followed(self):
        """Breaks if the item is emitted for a brain whose registry has no active source row (an empty
        table, or a missing registry file)."""
        self.registry([])
        self.assertNotIn("weekly-review", self.due())
        (self.b.root / ".brain" / "source-registry.md").unlink()
        self.assertNotIn("weekly-review", self.due())

    def test_a_source_that_is_not_active_is_not_followed(self):
        """Breaks if any registry row counts as followed, including retired ones."""
        self.registry([self.ROW.replace("| active |", "| retired |")])
        self.assertNotIn("weekly-review", self.due())

    def test_no_item_when_this_weeks_report_exists(self):
        """Breaks if the existing `reports/weekly/YYYY-MM/YYYY-Www.md` is not looked up (wrong folder,
        wrong week label) so that the review runs again and again."""
        for date in self.random_dates(8):
            with self.subTest(today=date):
                self.report(date)
                self.assertNotIn("weekly-review", self.due(date))

    def test_last_weeks_report_or_a_checks_file_does_not_suppress_the_item(self):
        """Breaks if any file in the month folder suppresses the item: only this ISO week's report counts."""
        prev = (dt.date.fromisoformat(self.TODAY) - dt.timedelta(days=7)).isoformat()
        self.report(prev)
        self.report(self.TODAY, name=f"{self.label(self.TODAY)}.checks.json")
        self.assertEqual(self.due()["weekly-review"]["week"], "2026-W50")

    # R5.1: the scope item ------------------------------------------------------------------
    def test_scope_item_when_the_status_is_not_defined(self):
        """Breaks if a brain whose scope.md says `status: not-defined` is not asked to define it."""
        self.scope("not-defined")
        item = self.due()["scope"]
        self.assertEqual(item["procedure"], "define-scope")

    def test_scope_item_when_the_file_is_missing(self):
        """Breaks if a missing .brain/scope.md is treated as defined."""
        self.scope(None)
        self.assertEqual(self.due()["scope"]["procedure"], "define-scope")

    def test_no_scope_item_for_any_other_status(self):
        """Breaks if the item is emitted for a scope that has any status other than `not-defined`."""
        for status in ("approved", "active", "draft", "proposed", "defined", "pending-approval"):
            with self.subTest(status=status):
                self.scope(status)
                self.assertNotIn("scope", self.due())


if __name__ == "__main__":
    unittest.main()
