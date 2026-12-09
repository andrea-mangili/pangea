"""Round-13 review, part b (Pangea 0.3.64, worker B): agent-guard fixes after the read-only review
of rounds 9-13 (spec: projects/brain-system/init-prompt-v0/proposals/pangea-0364-round13-agent-guard.md).

H1: a negated class is judged per case form, so `[!R]` matches `r` as ripgrep's case-sensitive
    globs do, and `.brain/[!R]untime.nosync` reaches the archive.
H2/L3: a glob list is judged under the guard's split and under the tool's split (whitespace, then
    commas in pieces that lack `{` or `}`), so `[{]/,*.jsonl,r?ntime.nosync` cannot hide parts.
L1: the golden-runner's allow-list is checked before the golden walk, and the walk has a deadline
    past which it refuses.
L2: `..`, a leading `~` and `golden` are found in a pattern also through braces, escapes and classes.
L4: a helper module that fails to import denies instead of exiting 1.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round13b.py -v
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
GR = "golden-runner"


def load_guard():
    spec = importlib.util.spec_from_file_location("agent_guard_r13b", SRC / GUARD_REL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Round13bTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        cls.guard = load_guard()

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def grep(self, glob):
        return self.f.run("researcher", "Grep", {"path": str(self.f.root), "pattern": "x", "glob": glob})

    # --- H1 -----------------------------------------------------------------------------------
    def test_h1_negated_class_matches_other_case(self):
        # fails if a negated class is judged "no case form in the body" (round-12 Y1 applied to [^..])
        g = self.guard
        self.assertTrue(g._Cls("R", True).fits("r", g._Steps()))
        self.assertTrue(g._Cls("T", True).fits("t", g._Steps()))
        self.assertTrue(g._Cls("Z-z", False).fits("a", g._Steps()))  # positive range keeps Y1

    def test_h1_negated_class_globs_reach_archive(self):
        # fails if `[!R]untime.nosync` and similar are not judged to reach the archive
        for glob in (".brain/[!R]untime.nosync,.brain/[!R]untime.nosync/*/*.jsonl",
                     ".brain/[!R]untime.nosync{,/*/*.jsonl}",
                     "**/[^R]untime.nosync{,/**}",
                     "[^T]ranscripts"):
            with self.subTest(glob=glob):
                self.assertTrue(self.guard.glob_reaches_archive(glob, ARCH))
                r = self.grep(glob)
                self.assertIsNotNone(r)
                self.assertIn("archive", r)
        r = self.f.run("researcher", "Glob", {"path": str(self.f.root),
                                             "pattern": ".brain/[!R]untime.nosync/[!T]ranscripts/*.jsonl"})
        self.assertIsNotNone(r)
        self.assertIn("archive", r)

    def test_h1_ordinary_classes_still_allowed(self):
        # fails if the per-form rule over-refuses common class globs
        for glob in ("[!.]*.md", "[A-Z]*.md", "[a-z]*.txt", "**/test_[!x]*.py"):
            with self.subTest(glob=glob):
                self.assertIsNone(self.grep(glob))

    # --- H2 / L3 ------------------------------------------------------------------------------
    def test_h2_tool_split(self):
        # fails if the port drifts from the Grep tool's split in Claude Code 2.1.337 (function
        # Ufs: whitespace, then every comma in a piece without both braces, else depth-0 commas
        # with `\x` and `[...]` as opaque tokens); expected values follow that JS code
        g = self.guard
        self.assertEqual(g._tool_split("[{]/,*.jsonl,r?ntime.nosync"), ["[{]/", "*.jsonl", "r?ntime.nosync"])
        self.assertEqual(g._tool_split("{*.py,*.md} a,b"), ["{*.py,*.md}", "a", "b"])
        self.assertEqual(g._tool_split("a\\,b"), ["a\\", "b"])
        self.assertEqual(g._tool_split("{*.py,*.md},x"), ["{*.py,*.md}", "x"])
        self.assertEqual(g._tool_split("[,]{a,b},c"), ["[,]{a,b}", "c"])
        self.assertEqual(g._tool_split("[{]x,*.jsonl,{a}"), ["[{]x", "*.jsonl", "{a}"])
        self.assertEqual(g._tool_split("{a\\,b},c"), ["{a\\,b}", "c"])
        self.assertEqual(g._tool_split("a b﻿c d"), ["a", "b", "c", "d"])
        # Windows regex: only `\,` is an escape, so `\}` closes the brace there and "x}" is a part
        self.assertIn("x}", g._tool_split("{a\\},x},y"))
        self.assertIn("{a\\},x}", g._tool_split("{a\\},x},y"))  # the Unix split, judged too

    def test_h2_brace_in_class_cannot_hide_parts(self):
        # fails if a `{` inside a class keeps the following commas from splitting the list
        for glob in ("[{]/,*.jsonl,r?ntime.nosync", "x[{],*.jsonl", "a[{]b,R?ntime.nosync", "[}]x,R?ntime.nosync",
                     "[{]x,*.jsonl,{a}", "[{]x,r?ntime.nosync,{a}", "{a}[}],*.jsonl"):
            with self.subTest(glob=glob):
                self.assertTrue(self.guard.glob_reaches_archive(glob, ARCH))
                self.assertIsNotNone(self.grep(glob))

    def test_h2_ordinary_lists_still_allowed(self):
        # fails if the double split over-refuses ordinary lists
        for glob in ("*.py,*.md", "{*.py,*.md}", "*.py *.md", "wiki/**,*.json"):
            with self.subTest(glob=glob):
                self.assertIsNone(self.grep(glob))

    # --- L1 -----------------------------------------------------------------------------------
    def test_l1_walk_deadline_fails_closed(self):
        # fails if the golden walk has no deadline, or clears a root when it runs out of time
        g = load_guard()
        tree = self.f.root / "wiki"
        self.assertFalse(g.golden_under(tree))
        g.GOLDEN_WALK_SECONDS = -1.0
        self.assertTrue(g.golden_under(tree))

    def test_l1_allow_list_before_walk(self):
        # fails if a golden-runner search outside its roots walks the tree before being refused
        g = load_guard()

        def boom(_p):
            raise AssertionError("golden_under called before the allow-list")

        g.golden_under = boom
        r = g.check_path(GR, g.POLICIES[GR], "Grep", {"path": "/", "pattern": "x"}, self.f.root, None)
        self.assertIsNotNone(r)
        self.assertIn("reads only", r)

    # --- L2 -----------------------------------------------------------------------------------
    def test_l2_pattern_text_checks_see_through_syntax(self):
        # fails if `..`, `~` or `golden` hide behind braces, escapes or classes
        g = self.guard
        for pat in ("{..,x}/.brain/x", "\\.\\./x", ".[.]/x", "~/x", "{~,x}/y"):
            with self.subTest(pat=pat):
                self.assertFalse(g.pattern_ok(pat, False))
        for pat in ("gol{d}en/**", "gold[e]n/*", "gold?n/*", "GOLDEN/*", "g\\olden/*"):
            with self.subTest(pat=pat):
                self.assertFalse(g.pattern_ok(pat, True))
                self.assertTrue(g.pattern_ok(pat, False) or ".." in pat)
        for pat in ("**/*.md", "{*.py,*.md}", "wiki/**", "[!.]*.md", "a.b.c"):
            with self.subTest(pat=pat):
                self.assertTrue(g.pattern_ok(pat, True))

    def test_l2_golden_through_ranges_negation_stars_and_braces(self):
        # fails if the golden name test treats only `?` as a wildcard: classes with ranges or
        # negation, `*` and brace alternatives can spell it too (re-review of 3e158ed2)
        g = self.guard
        for pat in ("gold[a-z]n/*", "gol*n/*", "g*/evals/golden-free", "g*/evals/g[!x]lden",
                    "{g,x}olden/*", "**/[f-h]old{e,a}n/*.md", "go\\ld*/x", "{..,a}/x", "{a,~}/x"):
            with self.subTest(pat=pat):
                self.assertFalse(g.pattern_ok(pat, True))
        for pat in ("**/*.md", "*.py", "**/test_*.py", "wiki/**", "[!.]*.md", "{*.py,*.md}",
                    "notes/*.txt", "**/SKILL.md"):
            with self.subTest(pat=pat):
                self.assertTrue(g.pattern_ok(pat, True))

    def test_h2_port_depth_clamp(self):
        # fails if the port lets a stray `}` drive the depth below zero (the JS clamps with
        # Math.max(0, nr - 1)): "},{a,b},c" splits into three there
        self.assertEqual(self.guard._tool_split("},{a,b},c"), ["}", "{a,b}", "c"])

    # --- L4 -----------------------------------------------------------------------------------
    def test_l4_broken_helper_import_denies(self):
        # fails if a helper module that cannot be imported makes the hook exit 1 (fails open)
        f = GuardFixture()
        try:
            (f.root / ".claude/hooks/_lib/secret_patterns.py").write_text(
                "raise ImportError('synthetic broken helper')\n", encoding="utf-8")
            r = f.run("researcher", "Read", {"file_path": str(f.root / "wiki/index.md")})
            self.assertIsNotNone(r)
            self.assertIn("refused", r)
        finally:
            f.cleanup()


if __name__ == "__main__":
    unittest.main()
