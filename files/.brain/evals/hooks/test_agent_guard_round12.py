"""Round-12 review Y1 (Pangea 0.3.64): a glob is parsed from its original text and only the
candidate characters are case folded, so a class such as `[Z-z]` keeps its range (casefolding
the glob first shrank it to `[z-z]`, and `[Z-z]untime.nosync` slipped past the archive check).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round12.py -v
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_agent_guard import GUARD_REL, SRC, GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"


def load_guard():
    spec = importlib.util.spec_from_file_location("agent_guard_r12", SRC / GUARD_REL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Round12Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH / "a").mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "a" / "s.jsonl").write_text("synthetic\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def reasons(self, glob):
        root = str(self.f.root)
        for tool, ti in (("Grep", {"path": root, "pattern": "x", "glob": glob}),
                         ("Glob", {"path": root, "pattern": glob})):
            yield tool, self.f.run("researcher", tool, ti)

    def test_y1_spec_inputs_refused(self):
        # fails if the glob is case folded before its classes are built ([Z-z] -> [z-z])
        for glob in ("{[Z-z]untime.nosync,*.[Z-z]sonl}", ".brain/[Z-z]untime.nosync/*/*.jsonl"):
            for tool, reason in self.reasons(glob):
                with self.subTest(tool=tool, glob=glob):
                    self.assertIsNotNone(reason)
                    self.assertIn("transcript archive", reason)

    def test_y1_mixed_case_class_sweep(self):
        # fails if any class whose range spans both cases loses its upper or lower half
        guard = load_guard()
        for glob in ("*.[Z-z]sonl", "*.[I-j]sonl", ".brain/[Q-z]untime.nosync/*/*", ".brain/[A-z]untime.nosync/**",
                     ".brain/[R-r]untime.nosync/*/*.jsonl", ".brain/[!a-q]untime.nosync/*/*.jsonl",
                     "**/*.[J-j]SONL", ".BRAIN/RUNTIME.NOSYNC/**", ".brain/[R-R]untime.nosync/*/*.jsonl",
                     "**/*.[J-j]sonl"):
            with self.subTest(glob=glob):
                self.assertTrue(guard.glob_reaches_archive(glob, ARCH))

    def test_y1_literals_still_folded(self):
        # fails if literals stop being case folded once the parser sees the original text
        guard = load_guard()
        alts, _ = guard._parse_glob("A\\Bß")
        self.assertEqual([n[1] for n in alts[0]], ["a", "b", "s", "s"])
        self.assertTrue(guard.glob_reaches_archive("**/*.JSONL", ARCH))
        self.assertTrue(guard.glob_reaches_archive("**/*.JS\\ONL", ARCH))

    def test_y1_ordinary_globs_still_pass(self):
        # fails if the change refuses ordinary mixed-case globs
        for glob in ("*.py", "**/*.md", "[A-Z]*.md", "[!.]*.md", "**/Test_*.py", "README*.md",
                     "Straße*.md"):
            for tool, reason in self.reasons(glob):
                with self.subTest(tool=tool, glob=glob):
                    self.assertIsNone(reason)


if __name__ == "__main__":
    unittest.main()
