"""Round-9 review V1-V2 (Pangea 0.3.64): a negated class in a glob is judged on the characters it
really matches, not on a few samples, so `[!...]` cannot hide a path to the transcript archive
(V1); the archive judgement of one tool call has a work budget and refuses, fast and with a plain
reason, a glob list too costly to judge (V2).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round9.py -v
"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_agent_guard import GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"
HEX_NEG = "[!\x01-/:-`g-\U0010ffff]"  # matches only 0-9 and a-f
DIGIT_NEG = "[!\x01-/:-\U0010ffff]"  # matches only 0-9


def costly_list() -> str:
    """256 distinct parts, each a deep glob over 45 two-character alternatives of CJK
    characters no other part uses (the review's V2 input)."""
    parts, k = [], 0x4E00
    for _ in range(256):
        alts = []
        for _ in range(45):
            alts.append(chr(k) + chr(k + 1))
            k += 2
        parts.append("**/" * 8 + "?" * 8 + "{" + ",".join(alts) + "}/x.md")
    return " ".join(parts)


class ArchiveGlobRound9Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH / "a" / "subagents").mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "a" / "subagents" / "s.jsonl").write_text("synthetic\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def reasons(self, glob):
        root = str(self.f.root)
        for tool, ti in (("Grep", {"path": root, "pattern": "x", "glob": glob}),
                         ("Glob", {"path": root, "pattern": glob})):
            yield tool, self.f.run("researcher", tool, ti)

    def refused(self, glob):
        for tool, reason in self.reasons(glob):
            with self.subTest(tool=tool, glob=glob):
                self.assertIsNotNone(reason, f"expected deny for {tool} {glob!r}")
                self.assertIn("transcript archive", reason)

    def allowed(self, glob):
        for tool, reason in self.reasons(glob):
            with self.subTest(tool=tool, glob=glob):
                self.assertIsNone(reason, f"expected allow for {tool} {glob!r}")

    def test_v1_negated_class_hex(self):
        # fails if a negated class edge is tried only on sample characters (round-8 U4 automaton)
        self.refused(HEX_NEG + HEX_NEG + "*")
        self.refused("**/" + HEX_NEG + HEX_NEG + "*")

    def test_v1_negated_class_digits(self):
        # fails if a negated class edge is tried only on sample characters
        self.refused(DIGIT_NEG + DIGIT_NEG + "*")
        self.refused("**/" + DIGIT_NEG + DIGIT_NEG + "*")

    def test_v1_positive_class_ranges(self):
        # fails if a positive class edge is not tried on its members and range endpoints
        self.refused("[0-9a-f][0-9a-f]*")
        self.refused("**/[0-9a-f][0-9a-f]*")

    def test_v1_negated_class_still_bounded(self):
        # fails if a negated class is treated as matching '/' or as reaching any name
        self.allowed("[!.]*.md")
        self.allowed("**/[!x]*.py")

    def test_v2_costly_list_refused_fast(self):
        # fails if the archive judgement has no shared work budget across the parts of one call
        glob = costly_list()
        for tool, ti in (("Grep", {"path": str(self.f.root), "pattern": "x", "glob": glob}),
                         ("Glob", {"path": str(self.f.root), "pattern": glob})):
            with self.subTest(tool=tool):
                start = time.monotonic()
                reason = self.f.run("researcher", tool, ti)
                self.assertLess(time.monotonic() - start, 2.0)
                self.assertIsNotNone(reason)
                self.assertIn("too costly", reason)

    def test_v2_ordinary_globs_within_budget(self):
        # fails if the budget is so small that ordinary globs are refused
        for glob in ("**/*.md", "*.py", "src/**/*.{py,md}", "**/*.{md,py,txt,json,yml}",
                     "README*.md", "**/x/*.md", "wiki/**/*.md, journal/**/*.md"):
            self.allowed(glob)


if __name__ == "__main__":
    unittest.main()
