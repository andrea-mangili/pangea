"""Extra brain_move tests (mutation survivors); to be merged into test_reorganise.py."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_reorganise import Brain, bm, ro

DAY = dt.date(2026, 11, 18)
BM_SCRIPT = ro.HERE / "brain_move.py"


class MoveEdgeTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def read(self, rel):
        return (self.b.root / rel).read_text(encoding="utf-8")

    def test_merged_brain_history_without_root_and_short_path(self):
        self.assertTrue(bm._frozen("projects/x/brain/a/b.md"))
        self.assertFalse(bm._frozen("projects/x/brain"))

    def test_dated_name_is_a_page_in_wiki_but_a_record_elsewhere(self):
        b = self.b
        b.w("data/a.md", "x\n")
        b.w("wiki/2026-11-01-decision.md", "uses data/a.md\n")
        b.w("notes/2026-11-01-report.md", "uses data/a.md\n")
        res = bm.move(b.root, "data", "projects/sim/data", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("wiki/2026-11-01-decision.md"), "uses projects/sim/data/a.md\n")
        self.assertEqual(self.read("notes/2026-11-01-report.md"), "uses data/a.md\n")

    def test_links_left_alone_and_directory_link_keeps_slash(self):
        b = self.b
        b.w("thesis/ch1.md", "x\n")
        b.w("wiki/n.md", "[a](#sec) [b](mailto:x@y.z) [c](https://e.com/thesis/ch1.md) "
                         "[d](/thesis/ch1.md) [e](../thesis/missing.md) [f](../thesis/) [g](../thesis/ch1.md)\n")
        res = bm.move(b.root, "thesis", "projects/thesis/manuscript", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("wiki/n.md"),
                         "[a](#sec) [b](mailto:x@y.z) [c](https://e.com/thesis/ch1.md) "
                         "[d](/thesis/ch1.md) [e](../thesis/missing.md) [f](../projects/thesis/manuscript/) "
                         "[g](../projects/thesis/manuscript/ch1.md)\n")

    def test_links_of_a_moved_file_are_re_aimed_but_broken_ones_stay(self):
        b = self.b
        b.w("notes/n.md", "x\n")
        b.w("thesis/ch1.md", "[m](../other/missing.md) [o](../notes/n.md)\n")
        res = bm.move(b.root, "thesis", "projects/thesis/manuscript", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("projects/thesis/manuscript/ch1.md"),
                         "[m](../other/missing.md) [o](../../../notes/n.md)\n")

    def test_links_inside_a_moved_folder_that_stay_valid_are_untouched(self):
        b = self.b
        b.w("thesis/b.md", "x\n")
        b.w("thesis/ch1.md", "[s](b.md) [a](#sec)\n")
        res = bm.move(b.root, "thesis", "projects/thesis/manuscript", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("projects/thesis/manuscript/ch1.md"), "[s](b.md) [a](#sec)\n")

    def test_frozen_file_that_moves_gets_links_re_aimed_text_kept_others_untouched(self):
        b = self.b
        b.w("notes/n.md", "x\n")
        b.w("thesis/ch1.md", "x\n")
        b.w("thesis/2026-01-01-report.md", "[r](../notes/n.md) thesis/ch1.md\n")
        b.w("journal/j.md", "[c](../thesis/ch1.md)\n")
        res = bm.move(b.root, "thesis", "projects/thesis/manuscript", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("projects/thesis/manuscript/2026-01-01-report.md"),
                         "[r](../../../notes/n.md) thesis/ch1.md\n")
        self.assertEqual(self.read("journal/j.md"), "[c](../thesis/ch1.md)\n")

    def test_bad_plan_entries_are_refused_not_raised(self):
        b = self.b
        b.w("wiki/a/x.md", "x\n")
        for bad in (["wiki/a"], [1, 2], ["wiki/a", ""]):
            res = bm.run_plan(b.root, [bad], False, DAY)
            self.assertFalse(res["ok"], bad)
            self.assertIn("move 1: not a [source, target] pair", res["error"])

    def test_run_plan_success_result(self):
        b = self.b
        b.w("wiki/a/x.md", "x\n")
        res = bm.run_plan(b.root, [["wiki/a", "wiki/b"]], False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertIs(res["dry_run"], False)
        self.assertEqual(res["planned"], 1)
        self.assertEqual(len(res["done"]), 1)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.b.w("wiki/a/x.md", "x\n")
        self.out = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.b.close()
        self.out.cleanup()

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(BM_SCRIPT), "--root", str(self.b.root),
                               "--today", "2026-11-18", *args], capture_output=True, text=True)

    def plan(self, moves):
        p = Path(self.out.name) / "plan.json"
        p.write_text(json.dumps({"moves": moves}), encoding="utf-8")
        return str(p)

    def test_plan_success_text_dry_run_and_json(self):
        p = self.run_cli("--plan", self.plan([["wiki/a", "wiki/b"]]), "--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("would make 1 moves"), p.stdout)
        self.assertTrue((self.b.root / "wiki/a/x.md").is_file())
        p = self.run_cli("--plan", self.plan([["wiki/a", "wiki/b"]]), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout)["ok"])
        self.assertTrue((self.b.root / "wiki/b/x.md").is_file())

    def test_plan_success_text_summary(self):
        p = self.run_cli("--plan", self.plan([["wiki/a", "wiki/b"]]))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("made 1 moves; "), p.stdout)
        self.assertIn("wiki/a", p.stdout)

    def test_plan_refusal_and_unreadable_plan_exit_1(self):
        p = self.run_cli("--plan", self.plan([["wiki/missing", "wiki/b"]]))
        self.assertEqual(p.returncode, 1)
        self.assertFalse(json.loads(p.stdout)["ok"])
        bad = Path(self.out.name) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        p = self.run_cli("--plan", str(bad))
        self.assertEqual(p.returncode, 1)
        self.assertIn("unreadable plan", p.stdout)

    def test_single_move_needs_both_paths(self):
        p = self.run_cli("wiki/a")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertTrue((self.b.root / "wiki/a/x.md").is_file())
        p = self.run_cli("wiki/a", "wiki/b")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.b.root / "wiki/b/x.md").is_file())
        p = self.run_cli("wiki/nothing", "wiki/c")
        self.assertEqual(p.returncode, 1)


if __name__ == "__main__":
    unittest.main()
