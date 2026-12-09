"""brain_lint skips Claude Code's git worktrees under .claude/worktrees/ (Pangea item 32): each is a
full second checkout, so linting it as part of the brain reports every kernel file twice
("language policy duplicated") and blocks every brain_push.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_brain_lint_worktrees.py" -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1].parent / ".claude" / "skills" / "brain-lint" / "scripts"))

import brain_lint  # noqa: E402


class Skipped(unittest.TestCase):
    def test_worktree_contents_skipped(self):
        self.assertTrue(brain_lint.skipped((".claude", "worktrees", "task", "AGENTS.md")))
        self.assertTrue(brain_lint.skipped((".claude", "worktrees")))

    def test_only_the_claude_worktrees_folder(self):
        self.assertFalse(brain_lint.skipped(("wiki", "worktrees", "page.md")))
        self.assertFalse(brain_lint.skipped(("worktrees", "AGENTS.md")))
        self.assertFalse(brain_lint.skipped((".claude", "skills", "worktrees", "SKILL.md")))
        self.assertFalse(brain_lint.skipped((".claude", "settings.json")))

    def test_old_skip_dirs_still_skipped(self):
        for part in brain_lint.SKIP_DIRS:
            self.assertTrue(brain_lint.skipped(("wiki", part, "x.md")), part)


if __name__ == "__main__":
    unittest.main()
