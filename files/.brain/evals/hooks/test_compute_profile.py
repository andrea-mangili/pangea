#!/usr/bin/env python3
"""compute_profile.py: budgets follow the machine (Pangea plan item 30)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / ".claude/skills/brain-lint/scripts"
sys.path.insert(0, str(SCRIPTS))
import compute_profile as cp  # noqa: E402


class DeriveTest(unittest.TestCase):
    def test_reference_machine_keeps_todays_budgets(self):
        d = cp.derive(cores=4, mem=8.0, speed=1.0)
        self.assertEqual((d["suite_jobs"], d["mutation_jobs"], d["mutation_max"], d["mutation_budget_s"]),
                         (4, 4, 80, 600))
        self.assertTrue(d["mutation_needs_k"])

    def test_slower_or_smaller_machine_keeps_floor_mutants_and_runs_only_its_cores(self):
        d = cp.derive(cores=2, mem=4.0, speed=0.5)
        self.assertEqual((d["suite_jobs"], d["mutation_jobs"]), (2, 2))
        self.assertEqual(d["mutation_max"], 80)
        self.assertEqual(d["mutation_budget_s"], 600)

    def test_faster_machine_spends_headroom_on_coverage(self):
        d = cp.derive(cores=12, mem=32.0, speed=2.0)
        self.assertEqual((d["suite_jobs"], d["mutation_jobs"]), (12, 12))
        self.assertEqual(d["mutation_max"], cp.CAP["mutation_max"])  # 80 * 2 * 3 = 480, capped
        self.assertFalse(d["mutation_needs_k"])
        self.assertEqual(d["mutation_budget_s"], 600, "same wall time, more coverage")

    def test_more_cores_at_reference_speed_still_needs_k(self):
        d = cp.derive(cores=8, mem=16.0, speed=1.0)
        self.assertEqual(d["mutation_max"], 160, "parallel headroom buys mutants")
        self.assertTrue(d["mutation_needs_k"], "one slow test file is no faster on more cores")

    def test_memory_limits_parallel_runs(self):
        d = cp.derive(cores=16, mem=6.0, speed=1.0)
        self.assertEqual(d["suite_jobs"], 4)  # 6 GB // 1.5 GB per job

    def test_caps_hold_on_huge_machines(self):
        d = cp.derive(cores=64, mem=256.0, speed=5.0)
        self.assertEqual((d["suite_jobs"], d["mutation_jobs"], d["mutation_max"]),
                         (cp.CAP["suite_jobs"], cp.CAP["mutation_jobs"], cp.CAP["mutation_max"]))

    def test_unknown_memory_uses_cores(self):
        self.assertEqual(cp.derive(cores=6, mem=None, speed=1.0)["suite_jobs"], 6)


class ProfileFileTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_first_load_measures_and_writes(self):
        prof, why = cp.load(self.root)
        self.assertEqual(why, "no profile")
        self.assertTrue((self.root / cp.REL).is_file())
        self.assertEqual(cp.load(self.root)[1], None, "a fresh profile is reused")
        self.assertEqual(prof["machine"], cp.machine_id(prof["cores"], prof["memory_gb"]))

    def test_another_machine_remeasures(self):
        cp.load(self.root)
        p = json.loads((self.root / cp.REL).read_text())
        p["machine"] = "0000000000000000"
        (self.root / cp.REL).write_text(json.dumps(p))
        self.assertEqual(cp.load(self.root)[1], "machine changed")

    def test_old_profile_remeasures(self):
        cp.load(self.root)
        p = json.loads((self.root / cp.REL).read_text())
        p["measured_at"] = "2020-01-01T00:00:00+00:00"
        (self.root / cp.REL).write_text(json.dumps(p))
        self.assertIn("older than", cp.load(self.root)[1])

    def test_broken_profile_remeasures(self):
        (self.root / cp.REL).parent.mkdir(parents=True)
        (self.root / cp.REL).write_text("{not json")
        self.assertEqual(cp.load(self.root)[1], "no profile")

    def test_budgets_fall_back_to_the_floor(self):
        with mock.patch.object(cp, "load", side_effect=RuntimeError("boom")):
            b = cp.budgets(self.root)
        self.assertEqual({k: b[k] for k in cp.FLOOR}, cp.FLOOR)
        self.assertTrue(b["mutation_needs_k"])

    def test_hand_edited_bad_values_fall_back_to_the_floor(self):
        for bad in ("4", None, 0, -2, 2.5, True):
            cp.load(self.root)
            p = json.loads((self.root / cp.REL).read_text())
            p["mutation_jobs"] = bad
            (self.root / cp.REL).write_text(json.dumps(p))
            b = cp.budgets(self.root)
            self.assertEqual({k: b[k] for k in cp.FLOOR}, cp.FLOOR, repr(bad))
            self.assertTrue(b["mutation_needs_k"])

    def test_machine_id_ignores_the_host_name(self):
        with mock.patch("platform.node", return_value="other-network-name"):
            other = cp.machine_id(4, 8.0)
        self.assertEqual(other, cp.machine_id(4, 8.0))
        self.assertNotEqual(cp.machine_id(4, 8.0), cp.machine_id(8, 8.0))

    def test_cli_measure_gives_what_install_records(self):
        p = subprocess.run([sys.executable, "-B", str(SCRIPTS / "compute_profile.py"), "measure",
                            "--root", str(self.root)], capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        prof = json.loads(p.stdout)["profile"]
        for k in ("cores", "memory_gb", "speed", "suite_jobs", "mutation_max"):
            self.assertIn(k, prof)
        self.assertTrue((self.root / cp.REL).is_file())

    def test_cli_show_reports_remeasure(self):
        p = subprocess.run([sys.executable, "-B", str(SCRIPTS / "compute_profile.py"), "show",
                            "--root", str(self.root)], capture_output=True, text=True, timeout=60)
        out = json.loads(p.stdout)
        self.assertEqual((p.returncode, out["remeasured"], out["why"]), (0, True, "no profile"))
        self.assertIn("suite_jobs", out["profile"])


class WiringTest(unittest.TestCase):
    """Callers take the profile's numbers when no flag is given (Pangea item 30)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        fake = {"suite_jobs": 7, "mutation_jobs": 3, "mutation_max": 123, "mutation_budget_s": 456,
                "mutation_needs_k": False}
        self.patch = mock.patch.object(cp, "budgets", return_value=fake)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self._tmp.cleanup()

    def test_test_run_default_jobs_come_from_the_profile(self):
        import test_run
        self.assertEqual(test_run.suite_jobs(self.root), 7)

    def test_mutate_unset_flags_come_from_the_profile_and_set_flags_win(self):
        import argparse
        import mutate
        a = argparse.Namespace(max=None, jobs=None, budget=None)
        with mock.patch("os.cpu_count", return_value=8):
            mutate.fill_budgets(a, self.root)
        self.assertEqual((a.max, a.jobs, a.budget), (123, 3, 456))
        b = argparse.Namespace(max=5, jobs=1, budget=60)
        mutate.fill_budgets(b, self.root)
        self.assertEqual((b.max, b.jobs, b.budget), (5, 1, 60))

    def test_mutate_never_writes_the_profile(self):
        self.patch.stop()
        import argparse
        import mutate
        try:
            mutate.fill_budgets(argparse.Namespace(max=None, jobs=None, budget=None), self.root)
            self.assertFalse((self.root / cp.REL).exists())
        finally:
            self.patch.start()

    def test_broken_profile_module_falls_back_to_reference_budgets(self):
        import argparse
        import mutate
        import test_run
        with mock.patch.object(cp, "budgets", side_effect=RuntimeError("boom")):
            a = argparse.Namespace(max=None, jobs=None, budget=None)
            with mock.patch("os.cpu_count", return_value=8):
                mutate.fill_budgets(a, self.root)
                self.assertEqual(test_run.suite_jobs(self.root), 8)
        self.assertEqual((a.max, a.jobs, a.budget), (80, 4, 600))


class MemoryTest(unittest.TestCase):
    def test_memory_is_read_without_sysctl(self):
        with mock.patch("subprocess.run", side_effect=AssertionError("sysctl called")):
            m = cp.memory_gb()
        self.assertIsInstance(m, float)
        self.assertGreater(m, 0)


if __name__ == "__main__":
    unittest.main()
