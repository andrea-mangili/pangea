#!/usr/bin/env python3
"""Extra wiring tests: unknown CPU count and jobs capped by the CPUs (Pangea item 30)."""
from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".claude/skills/brain-lint/scripts"))
import compute_profile as cp  # noqa: E402

FAKE = {"suite_jobs": 7, "mutation_jobs": 3, "mutation_max": 123, "mutation_budget_s": 456,
        "mutation_needs_k": False}


class CpuWiringTest(unittest.TestCase):
    def test_mutation_jobs_never_exceed_the_cpus(self):
        import mutate
        a = argparse.Namespace(max=None, jobs=None, budget=None)
        with mock.patch.object(cp, "budgets", return_value=FAKE), mock.patch("os.cpu_count", return_value=2):
            mutate.fill_budgets(a, Path("."))
        self.assertEqual(a.jobs, 2)

    def test_unknown_cpu_count_means_one_job(self):
        import mutate
        a = argparse.Namespace(max=None, jobs=None, budget=None)
        with mock.patch.object(cp, "budgets", return_value=FAKE), mock.patch("os.cpu_count", return_value=None):
            mutate.fill_budgets(a, Path("."))
        self.assertEqual(a.jobs, 1)

    def test_suite_jobs_falls_back_to_one_when_cpu_count_unknown(self):
        import test_run
        with mock.patch.object(cp, "budgets", side_effect=RuntimeError("boom")), \
                mock.patch("os.cpu_count", return_value=None):
            self.assertEqual(test_run.suite_jobs(Path(".")), 1)

    def test_main_default_jobs_from_profile_and_flag_wins(self):
        import test_run
        ok = {"ok": True, "exit": 0}
        with mock.patch.object(cp, "budgets", return_value=FAKE), \
                mock.patch.object(test_run, "run", return_value=ok) as run, \
                mock.patch("builtins.print"):
            test_run.main(["--root", "."])
            self.assertEqual(run.call_args.kwargs["jobs"], 7)
            test_run.main(["--root", ".", "--jobs", "2"])
            self.assertEqual(run.call_args.kwargs["jobs"], 2)

    def test_suite_jobs_returns_an_int_from_the_profile(self):
        import test_run
        with mock.patch.object(cp, "budgets", return_value=dict(FAKE, suite_jobs=7)):
            self.assertEqual(test_run.suite_jobs(Path(".")), 7)

    def test_estimate_is_the_slowest_of_the_last_three_full_runs(self):
        import json
        import tempfile
        import test_run
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(test_run.expected_seconds(d))
            ledger = Path(d) / test_run.LEDGER
            ledger.parent.mkdir(parents=True)
            rows = [{"full": True, "seconds": 9000}, {"full": True, "seconds": 100},
                    {"full": False, "seconds": 8000}, {"full": True, "seconds": 300},
                    {"full": True, "seconds": 200}]
            ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
            self.assertEqual(test_run.expected_seconds(d), 300.0)
            with mock.patch("builtins.print") as out, mock.patch.object(test_run, "run") as run:
                self.assertEqual(test_run.main(["--root", d, "--estimate"]), 0)
            run.assert_not_called()
            self.assertEqual(json.loads(out.call_args.args[0])["expected_minutes"], 5)


if __name__ == "__main__":
    unittest.main()
