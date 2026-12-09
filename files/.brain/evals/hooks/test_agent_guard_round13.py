"""Round-13 review Y6 (Pangea 0.3.64): the golden-runner's blindness holds on a disk that ignores
case and from any search root. Golden paths are compared case folded (`.BRAIN/EVALS/GOLDEN` is
the golden folder on macOS), a blind Grep or Glob is refused when a golden folder lies anywhere
under its root (not only at `<root>/.brain/evals/golden`), and the transcript-archive checks stay
case-insensitive for Read, Grep and Glob.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round13.py -v
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_agent_guard import GUARD_REL, SRC, GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"
GR = "golden-runner"


def load_guard():
    spec = importlib.util.spec_from_file_location("agent_guard_r13", SRC / GUARD_REL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def case_insensitive(path: Path) -> bool:
    return Path(str(path).upper()).exists() and Path(str(path).lower()).exists()


class Round13Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH / "a").mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "a" / "s.jsonl").write_text("synthetic\n", encoding="utf-8")
        # a bare temp parent with a copy of a scratch install (golden folder included), no brain
        cls.bare = Path(tempfile.mkdtemp(prefix="r13-")).resolve()
        inst = cls.bare / "install"
        (inst / ".brain/evals/golden").mkdir(parents=True)
        (inst / ".brain/evals/golden/website.md").write_text("expected\n", encoding="utf-8")
        (inst / "notes").mkdir()
        (inst / "notes/a.md").write_text("synthetic\n", encoding="utf-8")
        cls.inst = inst

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()
        for dirpath, dirnames, filenames in os.walk(cls.bare, topdown=False):
            for n in filenames:
                os.unlink(os.path.join(dirpath, n))
            for n in dirnames:
                os.rmdir(os.path.join(dirpath, n))
        os.rmdir(cls.bare)

    def gr(self, tool, ti):
        return self.f.run(GR, tool, ti)

    def test_y6_case_variant_golden_paths_refused(self):
        # fails if golden_near compares path parts case-sensitively
        guard = load_guard()
        for rel in (".BRAIN/EVALS/GOLDEN/website.md", ".brain/evals/Golden/website.md",
                    ".Brain/Evals/golden/website.md"):
            with self.subTest(rel=rel):
                self.assertTrue(guard.golden_near(Path("/private/tmp/x") / rel))
        if not case_insensitive(self.f.scratch / ".brain"):
            self.skipTest("disk is case-sensitive: the variants are other files")
        for rel in (".BRAIN/EVALS/GOLDEN/website.md", ".brain/evals/Golden/website.md"):
            with self.subTest(tool="Read", rel=rel):
                r = self.gr("Read", {"file_path": str(self.f.scratch / rel)})
                self.assertIsNotNone(r)
                self.assertIn("golden", r)
        for rel in (".BRAIN", ".brain/EVALS", ".brain/evals/GOLDEN"):
            with self.subTest(tool="Grep", rel=rel):
                r = self.gr("Grep", {"path": str(self.f.scratch / rel), "pattern": "x"})
                self.assertIsNotNone(r)
                self.assertIn("golden", r)

    def test_y6_search_rooted_above_install_refused(self):
        # fails if only <root>/.brain/evals/golden is checked and a deeper golden folder is missed
        root = str(self.bare)
        cases = (("Grep", {"path": root, "pattern": "x"}),
                 ("Grep", {"path": root, "pattern": "x", "glob": "**/*.md"}),
                 ("Grep", {"path": root, "pattern": "x", "glob": "**/.brain/evals/*/*.md"}),
                 ("Grep", {"path": root, "pattern": "x", "glob": "**/GOLDEN/*"}),
                 ("Grep", {"path": root, "pattern": "x", "glob": "**/[g]olden/*"}),
                 ("Glob", {"path": root, "pattern": "**/*.md"}),
                 ("Glob", {"path": root, "pattern": "**/G*lden/*"}),
                 ("Glob", {"path": str(self.f.tmp), "pattern": "**/*.md"}))
        for tool, ti in cases:
            with self.subTest(tool=tool, ti=ti):
                r = self.gr(tool, ti)
                self.assertIsNotNone(r)
                self.assertIn("golden", r)

    def test_y6_case_variant_golden_in_pattern_refused(self):
        # fails if the pattern test for `golden` is case-sensitive
        for glob in ("**/GOLDEN/*", "**/Golden/*.md"):
            with self.subTest(glob=glob):
                r = self.gr("Grep", {"path": str(self.inst / "notes"), "pattern": "x", "glob": glob})
                self.assertIsNotNone(r)

    def test_y6_walk_past_bound_fails_closed(self):
        # fails if a search root too large to walk is let through instead of refused
        guard = load_guard()
        old = guard.GOLDEN_WALK_MAX
        guard.GOLDEN_WALK_MAX = 1
        try:
            self.assertTrue(guard.golden_under(self.bare / "install" / "notes" / ".."))
            self.assertTrue(guard.golden_under(self.f.root.parent))
        finally:
            guard.GOLDEN_WALK_MAX = old
        self.assertFalse(guard.golden_under(self.inst / "notes"))

    def test_y6_ordinary_blind_reads_still_pass(self):
        # fails if the fix refuses the reads a blind run needs
        notes = str(self.inst / "notes")
        for tool, ti in (("Read", {"file_path": notes + "/a.md"}),
                         ("Grep", {"path": notes, "pattern": "x"}),
                         ("Glob", {"path": notes, "pattern": "*.md"}),
                         ("Grep", {"path": str(self.f.scratch / ".claude"), "pattern": "x"})):
            with self.subTest(tool=tool, ti=ti):
                self.assertIsNone(self.gr(tool, ti))

    def test_archive_checks_case_insensitive(self):
        # fails if a transcript-archive check compares case-sensitively (orchestrator, round 13)
        root = self.f.root
        for agent in ("researcher", GR):
            with self.subTest(agent=agent, tool="Read"):
                r = self.f.run(agent, "Read",
                               {"file_path": str(root / ".BRAIN/RUNTIME.NOSYNC/Transcripts/x.jsonl")})
                self.assertIsNotNone(r)
            with self.subTest(agent=agent, tool="Grep"):
                r = self.f.run(agent, "Grep", {"path": str(root / ".Brain/Runtime.nosync"), "pattern": "x"})
                self.assertIsNotNone(r)
        r = self.f.run("researcher", "Read",
                       {"file_path": str(root / ".BRAIN/RUNTIME.NOSYNC/Transcripts/x.jsonl")})
        self.assertIn("transcript archive", r)
        r = self.f.run("researcher", "Grep", {"path": str(root / ".Brain/Runtime.nosync"), "pattern": "x"})
        self.assertIn("transcript archive", r)
        for pattern in ("**/*.jsonl", "**/*.JSONL", "**/Transcripts/**"):
            with self.subTest(tool="Glob", pattern=pattern):
                r = self.f.run("researcher", "Glob", {"path": str(root.parent), "pattern": pattern})
                self.assertIsNotNone(r)
                self.assertIn("transcript archive", r)


if __name__ == "__main__":
    unittest.main()
