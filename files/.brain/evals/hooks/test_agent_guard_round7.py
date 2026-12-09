"""Round-7 review T6-T8 (Pangea 0.3.64): globs that reach the transcript archive by spelling its
name with `**/` segments (T6, a round-6 regression), glob lists split on whitespace or commas (T7),
and ripgrep's `[^…]` classes, backslash escapes and brace products past any expansion cap (T8) are
refused for a Grep or Glob rooted at or above the archive.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round7.py -v
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_agent_guard import GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"


class ArchiveGlobRound7Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH / "a").mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "a" / "s.jsonl").write_text("synthetic\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def deny(self, tool, ti):
        reason = self.f.run("researcher", tool, ti)
        self.assertIsNotNone(reason, f"expected deny for {tool} {ti}")
        self.assertIn("transcript archive", reason)

    def both(self, glob):
        root = str(self.f.root)
        with self.subTest(tool="Grep", glob=glob):
            self.deny("Grep", {"path": root, "pattern": "x", "glob": glob})
        with self.subTest(tool="Glob", glob=glob):
            self.deny("Glob", {"path": root, "pattern": glob})

    def test_t6_spelled_out_names_with_double_star_segments(self):
        for glob in (".brain/runtime.nosync/transcripts/**/*", "**/transcripts/**/*.jsonl",
                     ".brain/**/transcripts/**/*", "**/runtime.nosync/**/*"):
            self.both(glob)

    def test_t6_substring_check_kept(self):
        # the round-5 name test stays as a floor: a name the matcher would miss is still refused
        for glob in ("transcripts.weird[", "**/RUNTIME.NOSYNC"):
            self.both(glob)

    def test_t7_glob_lists(self):
        for glob in ("*.md,.brain/runtime.nosync/transcripts/*", "*.md .brain/runtime.nosync/**",
                     "*.py\t**/*.jsonl", "{a,b}.md,**/*.jsonl"):
            self.both(glob)

    def test_t8_negated_class_escape_and_brace_product(self):
        for glob in ("**/[^x]ranscripts/**", "**/tr\\anscripts/**",
                     "**/{t,x}{r,x}{a,x}{n,x}{s,x}{c,x}{r,x}ipts/*"):
            self.both(glob)

    def test_t8_unreadable_glob_fails_closed(self):
        for glob in ("**/[", "**/[]x"):
            self.both(glob)

    def test_hostile_globs_return_fast_and_fail_closed(self):
        for glob in ("{" * 200 + "a" + "}" * 200, "*" * 50, "a*" * 50 + "b", "{a,b}" * 40 + "c",
                     "[" * 300):
            start = time.monotonic()
            self.both(glob)
            self.assertLess(time.monotonic() - start, 2.0, glob[:40])

    def test_globs_within_the_caps_are_judged_fast(self):
        # a backtracking regex took minutes on these; the matcher must stay polynomial
        root = str(self.f.root)
        for glob in ("*{s,r,,.,/}" * 8 + "z", "?*" * 8 + "z", "{,?}" * 16 + "*z"):
            start = time.monotonic()
            self.f.run("researcher", "Grep", {"path": root, "pattern": "x", "glob": glob})
            self.assertLess(time.monotonic() - start, 2.0, glob[:40])

    def test_bang_only_skips_a_whole_part(self):
        # `!` inside a class is a negation, not an exclude: `[!x]ranscripts` reaches the archive
        self.both("**/[!x]ranscripts/**")
        self.both("!*.md,**/*.jsonl")

    def test_ordinary_globs_still_allowed(self):
        root = str(self.f.root)
        for glob in ("*.py", "wiki/**", "**/*.md", "{a,b}.md", "*.md,*.py", "*.md *.py",
                     "!.brain/**", "!**/*.jsonl", "[a-z]*.md", "\\*.md"):
            with self.subTest(glob=glob):
                self.assertIsNone(self.f.run("researcher", "Grep", {"path": root, "pattern": "x", "glob": glob}))


if __name__ == "__main__":
    unittest.main()
