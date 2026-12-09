"""Author's and review tests for acceptance_lock.py (migration 0075), outside the locked
acceptance class in test_acceptance_lock.py. Each one names the change that breaks it.

Run: python3 -m unittest discover -s .brain/evals/hooks -p test_acceptance_lock_extra.py -v
Synthetic roots under the temp folder only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
SCRIPT = SRC / ".claude/skills/brain-lint/scripts/acceptance_lock.py"
CLASS = ("import unittest\n\n\n# above the class\nclass AccTests(unittest.TestCase):\n"
         "    def test_a(self):\n        self.assertEqual(1, 1)\n\n    def test_b(self):\n        pass\n")


class AcceptanceLockExtraTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="acc-extra-")).resolve()
        self.put("t/test_a.py", CLASS)
        self.put("t/rubric.md", "| test | requirement | breaks if |\n")

    def tearDown(self):
        for p in self.root.rglob("*"):
            if not p.is_symlink():
                os.chmod(p, 0o700)
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def run_s(self, *args):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *args, "--root", str(self.root)]
                              if args and args[0] in ("lock", "verify") else
                              [sys.executable, "-B", str(SCRIPT), *args],
                              capture_output=True, text=True, cwd=str(self.root), timeout=60)

    def lock(self):
        r = self.run_s("lock", "--task", "x", "--rubric", "t/rubric.md", "--test", "t/test_a.py::AccTests")
        self.assertEqual(r.returncode, 0, r.stderr)

    def verify_kinds(self, rc):
        r = self.run_s("verify", "--task", "x")
        self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
        return [p["kind"] for p in json.loads(r.stdout)["problems"]]

    def test_edit_on_the_class_line_and_first_line_counts(self):
        """Breaks if the hashed text skips the first lines of the class."""
        self.lock()
        for old, new in (("class AccTests(unittest.TestCase):", "class AccTests(unittest.TestCase): "),
                         ("    def test_a(self):", "    def test_a(self) :")):
            self.put("t/test_a.py", CLASS.replace(old, new))
            self.assertEqual(self.verify_kinds(1), ["changed"], new)

    def test_edit_on_the_last_line_counts_and_line_above_does_not(self):
        """Breaks if the hashed text is cut short or starts before the class."""
        self.lock()
        self.put("t/test_a.py", CLASS.replace("        pass\n", "        pass  # x\n"))
        self.assertEqual(self.verify_kinds(1), ["changed"])
        self.put("t/test_a.py", CLASS.replace("# above the class", "# above the class, edited"))
        self.assertEqual(self.verify_kinds(0), [])

    def test_second_class_with_the_locked_name_counts(self):
        """Breaks if verify hashes only the first of two same-name classes (the second wins at run time)."""
        self.lock()
        self.put("t/test_a.py", CLASS + "\n\nclass AccTests(unittest.TestCase):\n    pass\n")
        self.assertEqual(self.verify_kinds(1), ["changed"])
        self.put("t/test_a.py", CLASS + "\n\ndef AccTests():\n    pass\n")
        self.assertEqual(self.verify_kinds(1), ["changed"])

    def test_unusual_line_separators_keep_the_whole_class_hashed(self):
        """Breaks if lines are split on form feed or U+2028 (ast counts only \\n, \\r\\n, \\r):
        the hash window would shift and miss the last line of the class."""
        text = "import unittest\n# a\x0c b   c\n" + CLASS[len("import unittest\n"):]
        self.put("t/test_a.py", text)
        self.lock()
        self.put("t/test_a.py", text.replace("        pass\n", "        pass  # edited\n"))
        self.assertEqual(self.verify_kinds(1), ["changed"])

    def test_nul_byte_in_a_locked_file_is_not_a_traceback(self):
        """Breaks if a parser error other than SyntaxError escapes (exit 1, traceback)."""
        self.lock()
        (self.root / "t/test_a.py").write_bytes(CLASS.encode("utf-8") + b"\x00\n")
        r = self.run_s("verify", "--task", "x")
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual([p["kind"] for p in json.loads(r.stdout)["problems"]], ["missing-class"])

    def test_test_value_without_class_separator_is_usage_error(self):
        """Breaks if `--test file` (no `::Class`) is accepted."""
        for spec in ("t/test_a.py", "t/test_a.py::", "::AccTests"):
            r = self.run_s("lock", "--task", "x", "--rubric", "t/rubric.md", "--test", spec)
            self.assertEqual(r.returncode, 2, spec)
            self.assertTrue(r.stderr.strip(), spec)
        self.assertFalse((self.root / ".brain").exists())

    def test_missing_required_arguments_are_usage_errors(self):
        """Breaks if --task, --rubric, --test or the subcommand become optional."""
        for args in (("lock", "--rubric", "t/rubric.md", "--test", "t/test_a.py::AccTests"),
                     ("lock", "--task", "x", "--test", "t/test_a.py::AccTests"),
                     ("lock", "--task", "x", "--rubric", "t/rubric.md"),
                     ()):
            r = self.run_s(*args)
            self.assertEqual(r.returncode, 2, args)
        self.assertFalse((self.root / ".brain").exists())

    def test_malformed_test_entries_are_usage_errors(self):
        """Breaks if a lock whose tests list holds a non-object or a non-string field is accepted."""
        lp = self.root / ".brain/evals/acceptance/x.json"
        good = {"task": "x", "created_at": "2026-12-03T00:00:00+01:00",
                "rubric": {"path": "t/rubric.md", "sha256": "0" * 64}, "history": []}
        for tests in (["t/test_a.py::AccTests"], [{"file": "t/test_a.py", "class": "AccTests", "sha256": 1}],
                      [{"file": "t/test_a.py", "class": "AccTests"}], "t/test_a.py"):
            lp.parent.mkdir(parents=True, exist_ok=True)
            lp.write_text(json.dumps(dict(good, tests=tests)), encoding="utf-8")
            r = self.run_s("verify", "--task", "x")
            self.assertEqual(r.returncode, 2, tests)

    def test_unreadable_or_non_utf8_locked_file_is_usage_error(self):
        """Breaks if a decode or permission error escapes as a traceback (exit 1, no message)."""
        self.lock()
        p = self.root / "t/test_a.py"
        p.write_bytes(b"class AccTests:\n    x = '\xff'\n")
        r = self.run_s("verify", "--task", "x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("acceptance_lock:", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        p.write_text(CLASS, encoding="utf-8")
        os.chmod(p, 0)
        if os.access(p, os.R_OK):
            self.skipTest("running as a user that ignores file modes")
        r = self.run_s("verify", "--task", "x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        os.chmod(p, 0o600)
        os.chmod(self.root / "t/rubric.md", 0)
        r = self.run_s("verify", "--task", "x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_rubric_is_rejected_by_the_parser(self):
        """Breaks if --rubric stops being a required option of `lock` (the failure then comes later,
        from a path check, with a different message)."""
        r = self.run_s("lock", "--task", "x", "--test", "t/test_a.py::AccTests")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("--rubric", r.stderr)
        self.assertIn("required", r.stderr)
        self.assertFalse((self.root / ".brain").exists())

    def test_crlf_line_endings_are_part_of_the_text(self):
        """Breaks if the file is read with newline translation (a CRLF swap goes unseen)."""
        self.lock()
        (self.root / "t/test_a.py").write_bytes(CLASS.replace("\n", "\r\n").encode("utf-8"))
        self.assertEqual(self.verify_kinds(1), ["changed"])


if __name__ == "__main__":
    unittest.main()
