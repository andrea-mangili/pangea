"""Round-10 review W3 (Pangea 0.3.64): the archive judgement's step budget counts every closure
expansion and every alternative, empty ones included, so no glob list does real work the budget
does not see; every hostile form found so far ends, judged or refused, well inside the hook's
timeout.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round10.py -v
"""
from __future__ import annotations

import importlib.util
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))

from test_agent_guard import GuardFixture  # noqa: E402
from test_agent_guard_round9 import costly_list  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"


def load_guard():
    spec = importlib.util.spec_from_file_location("agent_guard_r10", ROOT / ".claude/hooks/agent-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parts(make) -> str:
    return " ".join(make(i) for i in range(256))


def empty_alternatives(commas: int = 340) -> str:
    """The review's W3 input: 256 distinct parts `*{` + commas + `}NNN.md`."""
    return parts(lambda i: "*{" + "," * commas + "}" + f"{i:03d}.md")


def cjk(i: int, n: int, width: int = 2) -> str:
    return ",".join(chr(0x4E00 + i * 90 + j) * width for j in range(n))


HOSTILE = {
    "empty alternatives": empty_alternatives(),
    "deep CJK alternation (round-9 V2)": costly_list(),
    "negated classes": parts(lambda i: "**/" * 8 + "[!a]" * 8 + "{" + cjk(i, 45) + "}/x.md"),
    "positive classes": parts(lambda i: "**/" * 8 + "[a-z0-9]" * 8 + "{" + cjk(i, 45) + "}/x.md"),
    "nested empty groups": parts(lambda i: "{" + ",".join("{" + "," * 30 + "}" for _ in range(10)) + f"}}*{i}.md"),
    "star chains": parts(lambda i: "*" + "?*" * 7 + "{" + cjk(i, 60, 1) + "}.md"),
    "star alternation (round 7)": parts(lambda i: "*{s,r,,.,/}" * 8 + f"z{i}"),
}


class StepBudgetRound10Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH).mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def test_w3_empty_alternatives_refused_fast(self):
        # fails if empty alternatives or closure expansions are left out of the step budget
        glob = empty_alternatives()
        for tool, ti in (("Grep", {"path": str(self.f.root), "pattern": "x", "glob": glob}),
                         ("Glob", {"path": str(self.f.root), "pattern": glob})):
            with self.subTest(tool=tool):
                start = time.monotonic()
                reason = self.f.run("researcher", tool, ti)
                self.assertLess(time.monotonic() - start, 2.0)
                self.assertIsNotNone(reason)
                self.assertIn("too costly", reason)

    def test_w3_every_hostile_form_ends_fast(self):
        # fails if some work grows without being counted: a hostile form then runs past the cap's
        # time (about 0.56 s at the slowest rate measured on the M6, 2 s allowed under a loaded suite)
        guard = load_guard()
        for name, glob in HOSTILE.items():
            with self.subTest(form=name):
                start = time.monotonic()
                try:
                    guard.glob_reaches_archive(glob, ARCH, guard._Steps())
                except guard._GlobBudget:
                    pass
                self.assertLess(time.monotonic() - start, 2.0)

    def test_w3_overrun_is_bounded(self):
        # fails if a single charge can overshoot the cap by more than one large step, i.e. the
        # budget is checked only between parts and not inside the work
        guard = load_guard()
        steps = guard._Steps()
        with self.assertRaises(guard._GlobBudget):
            guard.glob_reaches_archive(empty_alternatives(), ARCH, steps)
        self.assertGreater(steps.left, -guard.GLOB_MAX_STEPS // 10)

    def test_w3_ordinary_globs_within_budget(self):
        # fails if the counting is so heavy that the round-7 star alternation or ordinary lists
        # are refused
        guard = load_guard()
        for glob in ("*{s,r,,.,/}" * 8 + "z", "**/*.{md,py,txt,json,yml}", "?*" * 8 + "z",
                     " ".join(f"d{i}/**/*.md" for i in range(256)), "**/[!x]*.py, [!.]*.md"):
            with self.subTest(glob=glob[:30]):
                self.assertFalse(guard.glob_reaches_archive(glob, ARCH, guard._Steps()))


if __name__ == "__main__":
    unittest.main()
