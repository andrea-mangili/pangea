"""Unit tests for wiki_lint.git_ignored (plan 0.3.64 item 25d): the set of root-relative paths git ignores;
empty whenever git cannot say (no repository, git not runnable, timeout)."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("wiki_lint_under_test", SRC / ".claude/skills/llm-wiki/scripts/wiki_lint.py")
wiki_lint = importlib.util.module_from_spec(_spec)
sys.path.insert(0, str(SRC / ".claude/skills/llm-wiki/scripts"))
_spec.loader.exec_module(wiki_lint)


class TestGitIgnored(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="git ignored "))
        self.addCleanup(shutil.rmtree, self.root, True)

    def repo(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True)
        (self.root / ".gitignore").write_text("private/\n", encoding="utf-8")

    def test_ignored_path_is_returned_and_others_are_not(self):
        self.repo()
        got = wiki_lint.git_ignored(self.root, ["private/a.md", "projects/b.md", "", "private/a.md"])
        self.assertEqual(got, {"private/a.md"})

    def test_nothing_ignored_is_an_empty_set(self):
        self.repo()
        self.assertEqual(wiki_lint.git_ignored(self.root, ["projects/b.md"]), set())

    def test_outside_a_repository_is_an_empty_set(self):
        got = wiki_lint.git_ignored(self.root, ["private/a.md"])
        self.assertIsInstance(got, set)
        self.assertEqual(got, set())

    def test_git_not_runnable_is_an_empty_set(self):
        with mock.patch.object(wiki_lint.subprocess, "run", side_effect=FileNotFoundError("git")):
            got = wiki_lint.git_ignored(self.root, ["private/a.md"])
        self.assertIsInstance(got, set)
        self.assertEqual(got, set())

    def test_git_timeout_is_an_empty_set(self):
        with mock.patch.object(wiki_lint.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("git", 60)):
            got = wiki_lint.git_ignored(self.root, ["private/a.md"])
        self.assertIsInstance(got, set)
        self.assertEqual(got, set())

    def test_no_paths_is_an_empty_set(self):
        self.assertEqual(wiki_lint.git_ignored(self.root, []), set())
        self.assertEqual(wiki_lint.git_ignored(self.root, [""]), set())


if __name__ == "__main__":
    unittest.main()
