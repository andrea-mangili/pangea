#!/usr/bin/env python3
"""golden_grade.py: folder-format golden cases (Pangea item 29 G9)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / ".claude/skills/brain-lint/scripts/golden_grade.py"
# Every folder case this brain holds: its own, and in the master the kernel profiles' ones
# (a kit brain has no projects/ kernel, so it checks its own cases only).
SHIPPED_CASES = sorted(p.parent for p in (
    *ROOT.glob(".brain/evals/golden/*/*/case.yaml"),
    *ROOT.glob("projects/brain-system/init-prompt-v0/kernel/profiles/*/files/.brain/evals/golden/*/*/case.yaml")))


def run(*args):
    p = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)],
                       capture_output=True, text=True, timeout=30)
    return p.returncode, json.loads(p.stdout)


class GoldenGradeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.case = self.tmp / "golden/voice/c1"
        (self.case / "graders").mkdir(parents=True)
        (self.case / "case.yaml").write_text("skill: voice\nid: c1\nclass: golden\nrubric: lead judges tone\n",
                                             encoding="utf-8")
        (self.case / "prompt.md").write_text("Run the skill.\n", encoding="utf-8")
        self.run_root = self.tmp / "run"
        self.run_root.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def grader(self, name, body):
        (self.case / "graders" / name).write_text(body, encoding="utf-8")

    def test_each_type_passes_and_fails(self):
        self.grader("01-exists.yaml", "type: file_exists\nfile: out/rules.md\n")
        self.grader("02-count.yaml", "type: regex\nfile: out/rules.md\npattern: '^- .*\\(\\d+ of \\d+\\)$'\n")
        self.grader("03-no-phone.yaml", "type: not_contains\nfile: out/rules.md\ntext: 333 1234567\n")
        code, out = run(self.case, "--root", self.run_root)
        self.assertEqual(code, 1)
        self.assertEqual(out["failed"], ["01-exists.yaml", "02-count.yaml", "03-no-phone.yaml"])
        (self.run_root / "out").mkdir()
        (self.run_root / "out/rules.md").write_text("# rules\n- Open with the result (5 of 6)\n", encoding="utf-8")
        code, out = run(self.case, "--root", self.run_root)
        self.assertEqual((code, out["ok"], out["passed"]), (0, True, 3))
        self.assertEqual(out["rubric"], "lead judges tone")
        (self.run_root / "out/rules.md").write_text("- Open with the result (5 of 6)\ncall 333 1234567\n",
                                                    encoding="utf-8")
        code, out = run(self.case, "--root", self.run_root)
        self.assertEqual((code, out["failed"]), (1, ["03-no-phone.yaml"]))

    def test_check_validates_without_a_run(self):
        self.grader("01.yaml", "# comment\n\ntype: file_exists\nfile: transcript.md\n")
        self.assertEqual(run(self.case, "--check")[0], 0)

    def test_malformed_cases_are_refused(self):
        bad = {
            "unknown type": "type: contains\nfile: a.md\n",
            "missing pattern": "type: regex\nfile: a.md\n",
            "bad regex": "type: regex\nfile: a.md\npattern: '('\n",
            "path escape": "type: file_exists\nfile: ../secret.md\n",
            "absolute path": "type: file_exists\nfile: /etc/hosts\n",
            "duplicate key": "type: file_exists\nfile: a.md\nfile: b.md\n",
            "not key value": "type file_exists\n",
        }
        for why, body in bad.items():
            with self.subTest(why):
                self.grader("01.yaml", body)
                code, out = run(self.case, "--check")
                self.assertEqual(code, 2, why)
                self.assertIn("01.yaml", out["error"])

    def test_case_shape_is_required(self):
        code, out = run(self.case, "--check")
        self.assertEqual(code, 2)
        self.assertIn("graders/", out["error"])
        self.grader("01.yaml", "type: file_exists\nfile: a.md\n")
        (self.case / "case.yaml").write_text("skill: voice\nid: other\nclass: golden\n", encoding="utf-8")
        self.assertIn("folder name", run(self.case, "--check")[1]["error"])
        (self.case / "case.yaml").write_text("skill: voice\nclass: golden\n", encoding="utf-8")
        self.assertIn("id missing", run(self.case, "--check")[1]["error"])
        (self.case / "prompt.md").unlink()
        self.assertIn("prompt.md", run(self.case, "--check")[1]["error"])

    def test_missing_run_root_is_refused(self):
        self.grader("01.yaml", "type: file_exists\nfile: a.md\n")
        self.assertEqual(run(self.case, "--root", self.tmp / "nope")[0], 2)

    def test_shipped_cases_are_valid(self):
        self.assertTrue(SHIPPED_CASES, "no folder case found")
        for case in SHIPPED_CASES:
            with self.subTest(case.name):
                code, out = run(case, "--check")
                self.assertEqual(code, 0, out)

    def test_extra_check_output_shape(self):
        self.grader("01.yaml", "type: file_exists\nfile: a.md\n")
        self.grader("02.yaml", "type: file_exists\nfile: b.md\n")
        code, out = run(self.case, "--check")
        self.assertEqual(code, 0)
        self.assertIs(out["ok"], True)
        self.assertEqual((out["case"], out["skill"], out["checks"]), ("c1", "voice", 2))

    def test_extra_error_json_is_not_ok(self):
        code, out = run(self.case, "--check")
        self.assertEqual(code, 2)
        self.assertIs(out["ok"], False)
        self.grader("01.yaml", "type: file_exists\nfile: a.md\n")
        code, out = run(self.case, "--root", self.tmp / "nope")
        self.assertEqual(code, 2)
        self.assertIs(out["ok"], False)

    def test_extra_graded_output_counts_and_ok(self):
        self.grader("01.yaml", "type: file_exists\nfile: a.md\n")
        self.grader("02.yaml", "type: file_exists\nfile: b.md\n")
        self.grader("03.yaml", "type: file_exists\nfile: c.md\n")
        (self.run_root / "a.md").write_text("x", encoding="utf-8")
        code, out = run(self.case, "--root", self.run_root)
        self.assertEqual((code, out["passed"], out["failed"]), (1, 1, ["02.yaml", "03.yaml"]))
        self.assertIs(out["ok"], False)

    def test_extra_non_ascii_is_not_escaped(self):
        self.grader("01.yaml", "type: file_exists\nfile: a.md\ndescription: perché sì\n")
        (self.run_root / "a.md").write_text("x", encoding="utf-8")
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.case), "--root", str(self.run_root)],
                           capture_output=True, text=True, timeout=30)
        self.assertIn("perché sì", p.stdout)

    def test_extra_a_mode_is_required(self):
        self.grader("01.yaml", "type: file_exists\nfile: a.md\n")
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.case)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2)

    def test_extra_line_without_colon_or_bad_key_is_refused(self):
        for why, body in {"no colon valid key": "type: file_exists\nfile: a.md\njustword\n",
                          "colon bad key": "type: file_exists\nfile: a.md\nBad Key: x\n"}.items():
            with self.subTest(why):
                self.grader("01.yaml", body)
                code, out = run(self.case, "--check")
                self.assertEqual(code, 2)
                self.assertIn("01.yaml", out["error"])

    def test_extra_error_names_line_number(self):
        self.grader("01.yaml", "type: file_exists\njustword\n")
        self.assertIn("01.yaml:2:", run(self.case, "--check")[1]["error"])

    def test_extra_empty_quoted_value_is_missing(self):
        self.grader("01.yaml", "type: regex\nfile: a.md\npattern: ''\n")
        code, out = run(self.case, "--check")
        self.assertEqual(code, 2)
        self.assertIn("pattern", out["error"])

    def test_extra_outer_quotes_dropped_exactly(self):
        self.grader("01.yaml", 'type: not_contains\nfile: a.md\ntext: "ab"\n')
        (self.run_root / "a.md").write_text("b\na\n", encoding="utf-8")
        code, out = run(self.case, "--root", self.run_root)
        self.assertEqual((code, out["failed"]), (0, []))
        (self.run_root / "a.md").write_text("xab\n", encoding="utf-8")
        code, out = run(self.case, "--root", self.run_root)
        self.assertEqual((code, out["failed"]), (1, ["01.yaml"]))


if __name__ == "__main__":
    unittest.main()
