"""Round-5 review R12 (Pangea 0.3.64): agent-guard keeps agents out of the session transcript
archive whatever the case of the path (macOS disks ignore case), and a Grep or Glob from a folder
above the archive may not aim its pattern or glob at it.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round5.py -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_agent_guard import GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"
REPO_AGENTS = ("researcher", "code-reviewer", "mutation-tester")


class ArchiveCaseTests(unittest.TestCase):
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

    def test_read_in_other_case_denied(self):
        for agent in REPO_AGENTS:
            for rel in (".BRAIN/runtime.nosync/Transcripts/s.jsonl", ".brain/RUNTIME.nosync/transcripts/s.jsonl",
                        ".Brain/Runtime.Nosync/TRANSCRIPTS"):
                with self.subTest(agent=agent, rel=rel):
                    self.deny(agent, "Read", {"file_path": str(self.f.root / rel)})

    def test_grep_glob_in_other_case_denied(self):
        for tool in ("Grep", "Glob"):
            with self.subTest(tool=tool):
                self.deny("researcher", tool, {"path": str(self.f.root / ".BRAIN/Runtime.nosync/Transcripts"),
                                               "pattern": "x"})

    def test_grep_from_above_aimed_at_archive_denied(self):
        for ti in ({"path": str(self.f.root), "pattern": "x", "glob": ".brain/runtime.nosync/transcripts/**"},
                   {"path": str(self.f.root), "pattern": "x", "glob": "**/Transcripts/*.jsonl"},
                   {"path": str(self.f.root / ".brain"), "pattern": "x", "glob": "runtime.nosync/**"}):
            with self.subTest(ti=ti):
                self.deny("researcher", "Grep", ti)

    def test_glob_from_above_aimed_at_archive_denied(self):
        for pat in (".brain/runtime.nosync/transcripts/*", "**/TRANSCRIPTS/**", ".brain/runtime.nosync/**"):
            with self.subTest(pat=pat):
                self.deny("researcher", "Glob", {"path": str(self.f.root), "pattern": pat})

    def test_ordinary_searches_from_root_allowed(self):
        self.assertIsNone(self.f.run("researcher", "Grep", {"path": str(self.f.root), "pattern": "synthetic"}))
        self.assertIsNone(self.f.run("researcher", "Grep", {"path": str(self.f.root), "pattern": "x",
                                                            "glob": "*.md"}))
        self.assertIsNone(self.f.run("researcher", "Glob", {"path": str(self.f.root), "pattern": "wiki/**/*.md"}))
        self.assertIsNone(self.f.run("researcher", "Read", {"file_path": str(self.f.root / "wiki/index.md")}))


if __name__ == "__main__":
    unittest.main()
