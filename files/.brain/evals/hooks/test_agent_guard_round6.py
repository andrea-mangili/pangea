"""Round-6 review S4 (Pangea 0.3.64): a Grep or Glob rooted at or above the transcript archive is
refused when its glob or pattern can match the archive, its folder or a file in it, by wildcard,
character class, brace or case, not only when it spells the archive's name.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round6.py -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_agent_guard import GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"


class ArchiveGlobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH).mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "s.jsonl").write_text("synthetic\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def deny(self, *a):
        reason = self.f.run(*a)
        self.assertIsNotNone(reason, f"expected deny for {a}")
        self.assertIn("transcript archive", reason)
        return reason

    def test_wildcard_globs_from_the_root_denied(self):
        for glob in ("*", ".brain/runtime.*/**", "**/[Tt]ranscripts/**", "**/tr*ts/**", "**/*.jsonl",
                     "{wiki,.brain}/**", ".BRAIN/RUNTIME.*/**", "**/TR?NSCRIPTS/*"):
            with self.subTest(glob=glob):
                self.deny("researcher", "Grep", {"path": str(self.f.root), "pattern": "x", "glob": glob})

    def test_wildcard_glob_patterns_from_the_root_denied(self):
        for pat in (".brain/runtime.*/*/*", "**/*", ".brain/*/transcripts/*", "**/{runtime,other}.nosync/**"):
            with self.subTest(pat=pat):
                self.deny("researcher", "Glob", {"path": str(self.f.root), "pattern": pat})

    def test_from_inside_dot_brain_and_from_above_the_brain(self):
        self.deny("researcher", "Grep", {"path": str(self.f.root / ".brain"), "pattern": "x", "glob": "r*/**"})
        self.deny("researcher", "Glob", {"path": str(self.f.root / ".brain"), "pattern": "*/*/*"})

    def test_the_refusal_says_to_narrow_the_glob(self):
        reason = self.deny("researcher", "Glob", {"path": str(self.f.root), "pattern": "**/*"})
        self.assertIn("narrow", reason)

    def test_ordinary_searches_still_allowed(self):
        root = str(self.f.root)
        for ti in ({"path": root, "pattern": "x"},
                   {"path": root, "pattern": "x", "glob": "*.py"},
                   {"path": root, "pattern": "x", "glob": "**/*.md"},
                   {"path": root, "pattern": "x", "glob": "wiki/**"},
                   {"path": root, "pattern": "x", "glob": "!**/*.jsonl"}):
            with self.subTest(ti=ti):
                self.assertIsNone(self.f.run("researcher", "Grep", ti))
        for pat in ("wiki/**/*.md", "**/*.py", ".brain/*.md"):
            with self.subTest(pat=pat):
                self.assertIsNone(self.f.run("researcher", "Glob", {"path": root, "pattern": pat}))

    def test_a_search_beside_the_archive_is_not_affected(self):
        (self.f.root / "wiki").mkdir(exist_ok=True)
        self.assertIsNone(self.f.run("researcher", "Glob", {"path": str(self.f.root / "wiki"), "pattern": "**/*"}))


if __name__ == "__main__":
    unittest.main()
