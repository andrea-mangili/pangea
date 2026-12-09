"""Round-11 review X4 (Pangea 0.3.64): glob classes are matched without a regex, by a counted
matcher (compiling a wide Unicode class with re.IGNORECASE was work no step counted); the step
budget has a wall-clock backstop that refuses; any exception while judging a call denies it
(an uncaught one exited 1, a non-blocking hook error, and the call went ahead).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round11.py -v
"""
from __future__ import annotations

import importlib.util
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_agent_guard import GUARD_REL, SRC, GuardFixture  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"


def load_guard():
    spec = importlib.util.spec_from_file_location("agent_guard_r11", SRC / GUARD_REL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def wide_classes() -> str:
    """The review's X4 input: 256 parts of `q/` and 16 distinct wide Unicode classes."""
    return " ".join("q/" + "".join(f"[{chr(0x100 + p * 16 + c)}-\U0010fffe]" for c in range(16))
                    for p in range(256))


def plant(fixture: GuardFixture, anchor: str, line: str) -> None:
    """Put a raise right after anchor in the fixture's copy of the guard (never the real one)."""
    path = fixture.root / GUARD_REL
    text = path.read_text(encoding="utf-8")
    assert text.count(anchor) == 1, anchor
    path.write_text(text.replace(anchor, anchor + line), encoding="utf-8")


class Round11Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH / "a").mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "a" / "s.jsonl").write_text("synthetic\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def grep(self, glob, f=None):
        return (f or self.f).run("researcher", "Grep", {"path": str((f or self.f).root), "pattern": "x", "glob": glob})

    def test_x4_wide_classes_judged_fast(self):
        # fails if a class is compiled to a regex (uncounted work: 27 s on this input)
        glob = wide_classes()
        for tool, ti in (("Grep", {"path": str(self.f.root), "pattern": "x", "glob": glob}),
                         ("Glob", {"path": str(self.f.root), "pattern": glob})):
            with self.subTest(tool=tool):
                start = time.monotonic()
                self.f.run("researcher", tool, ti)
                self.assertLess(time.monotonic() - start, 2.0)

    def test_x4_no_regex_in_class_matching(self):
        # fails if _parse_glob still hands a compiled pattern to the matcher
        guard = load_guard()
        alts, _ = guard._parse_glob("[a-f0-9][!x]")
        for node in alts[0]:
            self.assertNotIsInstance(node[1], type(guard.re.compile("x")))

    def test_x4_class_test_is_counted(self):
        # fails if a class test charges nothing, or a flat cost whatever its width
        guard = load_guard()
        narrow, wide = guard._Cls("a", False), guard._Cls("a-bc-de-fg-hi-jk-l", False)
        s1, s2 = guard._Steps(), guard._Steps()
        narrow.fits("z", s1)
        wide.fits("z", s2)
        self.assertLess(s1.left, guard.GLOB_MAX_STEPS)
        self.assertLess(s2.left, s1.left)

    def test_x4_class_semantics(self):
        # fails if the counted matcher drops case folding, negation, ranges or a leading ']'
        guard = load_guard()
        s = guard._Steps()
        cases = [("a-z", False, "q", True), ("a-z", False, "Q", True), ("A-Z", False, "q", True),
                 # [^a] fits "A" and "a": the candidate is casefolded and the disk ignores case, so
                 # a name "a" may be spelled "A" on disk (round-13 review H1; was False)
                 ("a", True, "A", True), ("a", True, "a", True), ("a", True, "b", True), ("]a", False, "]", True),
                 ("a-", False, "-", True), ("0-9", False, "x", False), ("Ā-\U0010fffe", False, "一", True)]
        for raw, neg, ch, want in cases:
            with self.subTest(raw=raw, neg=neg, ch=ch):
                self.assertEqual(guard._Cls(raw, neg).fits(ch, s), want)
        with self.assertRaises(ValueError):
            guard._Cls("z-a", False)

    def test_x4_reversed_range_refused(self):
        # fails if a class ripgrep rejects is judged instead of refused (fail closed)
        reason = self.grep("**/[z-a]*.md")
        self.assertIsNotNone(reason)

    def test_backstop_refuses_on_time(self):
        # fails if the budget has no wall-clock check
        guard = load_guard()
        steps = guard._Steps(10 ** 12, 0.0)
        time.sleep(0.01)
        with self.assertRaises(guard._GlobBudget):
            for _ in range(1000):
                steps.take()

    def test_exception_in_glob_judge_denies(self):
        # fails if an exception in the archive judgement lets the call through (exit 1)
        f = GuardFixture()
        try:
            plant(f, 'def glob_reaches_archive(glob: str, arch_rel: str, steps: "_Steps | None" = None) -> bool:\n',
                  '    raise RuntimeError("planted")\n')
            reason = self.grep("*.md", f)
            self.assertIsNotNone(reason)
            self.assertIn("RuntimeError", reason)
        finally:
            f.cleanup()

    def test_exception_in_path_check_denies(self):
        # fails if an exception while judging a path lets the call through
        f = GuardFixture()
        try:
            plant(f, "def check_path(agent: str, policy: dict, tool: str, ti: dict, root: Path, cwd: str | None) -> str | None:\n",
                  '    raise RuntimeError("planted")\n')
            reason = f.run("researcher", "Read", {"file_path": str(f.root / "wiki/index.md")})
            self.assertIsNotNone(reason)
            self.assertIn("RuntimeError", reason)
        finally:
            f.cleanup()

    def test_ordinary_globs_still_pass(self):
        # fails if the new matcher or the backstop refuses ordinary globs
        for glob in ("*.py", "**/*.md", "[!.]*.md", "**/test_*.py", "**/[!x]*.py", "[A-Z]*.md",
                     "**/*.{md,py,txt,json,yml}", "*{s,r,,.,/}" * 8 + "z"):
            with self.subTest(glob=glob):
                self.assertIsNone(self.grep(glob))

    def test_class_pins_still_refused(self):
        # fails if the counted matcher loosens the round-9 V1 refusals
        hex_neg = "[!\x01-/:-`g-\U0010ffff]"
        for glob in (hex_neg * 2 + "*", "**/" + hex_neg * 2 + "*", "[0-9a-f][0-9a-f]*", "**/*.JSONL",
                     "**/*.[j]sonl"):
            with self.subTest(glob=glob):
                self.assertIsNotNone(self.grep(glob))


if __name__ == "__main__":
    unittest.main()
