"""Extra tests for reorganise.py (mutation survivors); to be merged into test_reorganise.py."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import unittest
from pathlib import Path

from test_reorganise import NAMES, SCRIPT, Brain, ro


class ProposeEdgeTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def plan(self, names=NAMES):
        return ro.propose(self.b.root, {"names": names, "files": self.b.origin})

    def test_external_link_is_not_a_cross_project_link(self):
        b = self.b
        b.w("wiki/decisions/d1.md", "x\n", "SPS-project")
        b.w("wiki/decisions/d2.md", "x\n", "SPS-project")
        b.w("wiki/decisions/x.md", "see [a](https://example.com/p)\n", "study-src")
        plan = self.plan()
        self.assertIn(["wiki/decisions", "wiki/sps/decisions"], plan["moves"])
        self.assertNotIn(["wiki/decisions", "wiki/shared/decisions"], plan["moves"])

    def test_page_without_origin_is_not_a_link_source(self):
        b = self.b
        b.w("wiki/decisions/d1.md", "x\n", "SPS-project")
        b.w("wiki/decisions/README.md", "see [c](../concepts/c.md)\n")  # no origin
        b.w("wiki/concepts/c.md", "x\n", "study-src")
        plan = self.plan()
        self.assertIn(["wiki/concepts", "wiki/thesis/concepts"], plan["moves"])

    def test_unreadable_page_is_skipped(self):
        b = self.b
        b.w("wiki/decisions/d1.md", "x\n", "SPS-project")
        p = b.root / "wiki/decisions/bad.md"
        p.write_bytes(b"\xff\xfe\xfa")
        b.origin["wiki/decisions/bad.md"] = "SPS-project"
        plan = self.plan()
        self.assertTrue(plan["ok"], plan)
        self.assertIn(["wiki/decisions", "wiki/sps/decisions"], plan["moves"])

    def test_source_equal_to_project_or_without_folder_makes_no_project_move(self):
        b = self.b
        b.w("projects/x/a.md", "x\n", "x")
        plan = self.plan({"x": "x", "y": "z"})
        self.assertEqual(plan["moves"], [])
        self.assertEqual(plan["review"], [])

    def test_cli_exit_code_is_1_on_refusal(self):
        origin = Path(self.b.tmp.name) / ".origin.json"
        origin.write_text(json.dumps({"names": {"a": "x", "b": "x"}, "files": {}}), encoding="utf-8")
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), "propose", "--origin", str(origin),
                            "--root", str(self.b.root)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)


class ApplyEdgeTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def test_apply_with_nothing_to_merge_changes_nothing_and_keeps_review(self):
        b = self.b
        b.w("wiki/index.md", "# Index\n\n## Own\n\n### keep\n")
        b.w("wiki/log.md", "# Log\n\n## [2026-11-11] a | b\n- x\n")
        plan = {"moves": [], "names": NAMES, "review": ["tools: split by hand"], "logs": {}}
        res = ro.apply(b.root, plan, dt.date(2026, 11, 18), False)
        self.assertTrue(res["ok"], res)
        self.assertIs(res["index"], False)
        self.assertIs(res["log"], False)
        self.assertEqual(res["review"], ["tools: split by hand"])
        self.assertEqual((b.root / "wiki/log.md").read_text(encoding="utf-8"),
                         "# Log\n\n## [2026-11-11] a | b\n- x\n")

    def test_apply_flags_follow_what_was_written(self):
        b = self.b
        b.w("wiki/a/x.md", "x\n")
        b.w("wiki/index.md", "# Index\n\n## From SPS-project\n\n### d\n")
        b.w("wiki/log.md", "# Log\n")
        b.w("projects/sps/brain/wiki/log.md", "# old\n\n## [2026-09-01] i | a\nbody\n")
        plan = {"moves": [["wiki/a", "wiki/b"]], "names": NAMES, "review": [],
                "logs": {"sps": "projects/sps/brain/wiki/log.md"}}
        dry = ro.apply(b.root, plan, dt.date(2026, 11, 18), True)
        self.assertTrue(dry["ok"], dry)
        self.assertIs(dry["index"], False)
        self.assertIs(dry["log"], False)
        bad = ro.apply(b.root, {**plan, "moves": [["wiki/none", "wiki/c"]]}, dt.date(2026, 11, 18), False)
        self.assertFalse(bad["ok"])
        self.assertIs(bad["index"], False)
        self.assertIs(bad["log"], False)
        res = ro.apply(b.root, plan, dt.date(2026, 11, 18), False)
        self.assertTrue(res["ok"], res)
        self.assertIs(res["index"], True)
        self.assertIs(res["log"], True)

    def test_index_headings_before_any_from_block_stay(self):
        self.assertEqual(ro.merged_index("## Own\n\n### keep\n", {"A": "a"}), "## Own\n\n### keep\n")

    def test_overlap_helper(self):
        self.assertTrue(ro._overlap("wiki/a", "wiki/a"))
        self.assertTrue(ro._overlap("wiki/a", "wiki/a/b"))
        self.assertTrue(ro._overlap("wiki/a/b", "wiki/a"))
        self.assertFalse(ro._overlap("wiki/a", "wiki/ab"))


if __name__ == "__main__":
    unittest.main()
