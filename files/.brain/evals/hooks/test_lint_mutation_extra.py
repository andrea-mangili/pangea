"""Extra tests from the K1/K3 requirement (mutation audit, 2026-12-07)."""
from __future__ import annotations

import datetime as dt
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude" / "hooks" / "_lib"))
sys.path.insert(0, str(SRC / ".claude" / "skills" / "brain-lint" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import brain_lint  # noqa: E402


class TestAlwaysLoadedLimits(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="k1x ")).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_total_bytes_exactly_at_cap_is_quiet(self):
        (self.root / "CLAUDE.md").write_text("a" * 60, encoding="utf-8")
        (self.root / "AGENTS.md").write_text("b" * 40, encoding="utf-8")
        cfg = {"context_budget": {"total_max_bytes": 100}}
        self.assertEqual(brain_lint.context_budget_findings(self.root, cfg), [])
        (self.root / "AGENTS.md").write_text("b" * 41, encoding="utf-8")
        out = brain_lint.context_budget_findings(self.root, cfg)
        self.assertEqual(len(out), 1, out)
        self.assertIn("101 bytes", out[0])

    def test_at_most_fifty_files_are_read(self):
        (self.root / "CLAUDE.md").write_text("".join(f"@imp{i}.md\n" for i in range(60)), encoding="utf-8")
        for i in range(60):
            (self.root / f"imp{i}.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(len(list(brain_lint._always_loaded(self.root))), 50)


class TestGitIgnoredAndSlugContract(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="k1y ")).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_not_a_git_repo_means_not_ignored(self):
        self.assertIs(brain_lint._git_ignored(self.root, "memory/auto/"), False)

    def test_git_failure_means_not_ignored(self):
        (self.root / ".git").mkdir()
        with mock.patch.object(brain_lint.subprocess, "run", side_effect=OSError("no git")):
            self.assertIs(brain_lint._git_ignored(self.root, "memory/auto/"), False)

    def test_single_segment_is_never_a_slug(self):
        self.assertIs(brain_lint._not_this_brain(self.root, "x.py", "x.py", set()), False)


class TestCapConfigEdge(unittest.TestCase):
    def test_cap_of_one_is_a_valid_positive_number(self):
        root = Path(tempfile.mkdtemp(prefix="k3x ")).resolve()
        try:
            (root / "a.py").write_text("x = 1\nx = 2\n", encoding="utf-8")
            out = brain_lint.code_size_findings(root, {"lint": {"code_file_max_lines": 1}})
            self.assertEqual(len(out), 1, out)
            self.assertIn("a.py: 2 lines, above the code file cap of 1", out[0])
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestWiringConfig(unittest.TestCase):
    def test_check_passes_the_config_to_the_code_size_lint(self):
        from test_lints import Fixture
        f = Fixture()
        try:
            f.set_config("lint", {"code_file_max_lines": 5})
            errors, warnings = brain_lint.check(f.root, False, dt.date(2026, 9, 26))
            self.assertTrue(any("above the code file cap of 5" in w for w in warnings), warnings)
        finally:
            f.cleanup()


if __name__ == "__main__":
    unittest.main()
