#!/usr/bin/env python3
"""Extra tests for compute_profile.py: literal values from the requirement."""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".claude/skills/brain-lint/scripts"))
import compute_profile as cp  # noqa: E402


class LiteralBudgetsTest(unittest.TestCase):
    def test_floor_literals(self):
        self.assertEqual(cp.FLOOR, {"suite_jobs": 4, "mutation_jobs": 4, "mutation_max": 80,
                                    "mutation_budget_s": 600})

    def test_cap_literals(self):
        self.assertEqual(cp.CAP, {"suite_jobs": 16, "mutation_jobs": 12, "mutation_max": 400})

    def test_cap_values_reached_by_derive(self):
        d = cp.derive(cores=64, mem=256.0, speed=5.0)
        self.assertEqual((d["suite_jobs"], d["mutation_jobs"], d["mutation_max"]), (16, 12, 400))

    def test_reference_machine_floor_by_derive(self):
        d = cp.derive(cores=4, mem=8.0, speed=0.1)
        self.assertEqual((d["suite_jobs"], d["mutation_jobs"], d["mutation_max"]), (4, 4, 80))


class AgeBoundaryTest(unittest.TestCase):
    def _profile_aged(self, days):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cp.load(root)
        p = json.loads((root / cp.REL).read_text())
        p["measured_at"] = (dt.datetime.now().astimezone() - dt.timedelta(days=days, hours=1)).isoformat()
        (root / cp.REL).write_text(json.dumps(p))
        return cp.load(root)[1]

    def test_ninety_days_is_still_fresh(self):
        self.assertIsNone(self._profile_aged(90))

    def test_ninety_one_days_is_stale(self):
        self.assertIn("older than 90 days", self._profile_aged(91))

    def test_profile_of_version_one_is_current(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        prof = cp.measure()
        prof["version"] = 1
        cp.write(root, prof)
        self.assertEqual(cp.load(root)[1], None)
        self.assertEqual(cp.measure()["version"], 1)


if __name__ == "__main__":
    unittest.main()
