"""Round-8 review U4-U6 (Pangea 0.3.64): a Grep or Glob glob rooted at or above the transcript
archive is refused when it can match a file at any depth under the archive (subagent transcripts
sit at transcripts/<stem>/subagents/<name>.jsonl) (U4); globs split on U+FEFF and every Unicode
whitespace (U5); a glob of many parts is judged fast (U6).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_agent_guard_round8.py -v
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / ".claude/hooks/_lib"))

from test_agent_guard import GuardFixture  # noqa: E402
import transcripts  # noqa: E402

ARCH = ".brain/runtime.nosync/transcripts"


def load_guard():
    spec = importlib.util.spec_from_file_location("agent_guard_r8", ROOT / ".claude/hooks/agent-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ArchiveGlobRound8Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / ARCH / "a" / "subagents").mkdir(parents=True, exist_ok=True)
        (cls.f.root / ARCH / "a" / "subagents" / "s.jsonl").write_text("synthetic\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def both(self, glob):
        root = str(self.f.root)
        for tool, ti in (("Grep", {"path": root, "pattern": "x", "glob": glob}),
                         ("Glob", {"path": root, "pattern": glob})):
            with self.subTest(tool=tool, glob=glob):
                reason = self.f.run("researcher", tool, ti)
                self.assertIsNotNone(reason, f"expected deny for {tool} {glob!r}")
                self.assertIn("transcript archive", reason)

    def allowed(self, glob):
        with self.subTest(glob=glob):
            self.assertIsNone(self.f.run("researcher", "Grep",
                                         {"path": str(self.f.root), "pattern": "x", "glob": glob}))

    def test_u4_spec_globs_reach_subagent_transcripts(self):
        for glob in (".brain/runtime.n?sync/tr?nscripts/*/*/*.jsonl", "**/tr?nscripts/?*/?*/?*",
                     "**/tr?nscripts/[!/]*/[!/]*/[!/]*"):
            self.both(glob)

    def test_u4_any_depth_and_named_layout(self):
        for glob in ("**/tr?nscripts/*/s?bagents/agent-*", "**/tr?nscripts/*/*/*/*/*/*.json?",
                     ".brain/runtime.n?sync/tr?nscripts/", "**/r?ntime.n?sync/*/*/*/x*"):
            self.both(glob)

    def test_u4_basename_globs_that_fit_archive_file_names(self):
        for glob in ("a*", "[0-9a-f]*", "*.tmp", "*-*.json?"):
            self.both(glob)

    def test_ordinary_globs_still_allowed(self):
        for glob in ("*.md", "**/*.md", "wiki/**", "*.py", "Makefile", "docs/**/*.md", ".brain/*.md",
                     "README*.md", "**/*.{md,py}", "*.md,*.py", "**/tr?nscripts.md"):
            self.allowed(glob)

    def test_u4_every_name_the_archive_writes_fits_the_layout(self):
        # if transcripts.py starts writing another kind of name, this fails instead of the guard
        # going quiet on basename globs
        guard = load_guard()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            src = tmp / "proj" / "0b1c2d3e-aaaa-4bbb-8ccc-0123456789ab.jsonl"
            (src.parent / src.stem / "subagents").mkdir(parents=True)
            src.write_text("{}\n", encoding="utf-8")
            (src.parent / src.stem / "subagents" / "agent-a1b2c3.jsonl").write_text("{}\n", encoding="utf-8")
            brain = tmp / "brain"
            brain.mkdir()
            archive = transcripts.archive_dir(brain)
            dests = [b for _, b in transcripts._with_subagents(src, brain, archive)]
            self.assertEqual(len(dests), 2)
            fd, tmpname = tempfile.mkstemp(prefix=f".{dests[0].name}.", suffix=".tmp", dir=tmp)
            os.close(fd)
            names = [d.relative_to(archive).as_posix() for d in dests] + [Path(tmpname).name]
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(guard.archive_file_name(Path(name).name.casefold()), name)
        self.assertIn("subagents", names[1])

    def test_u5_split_on_bom_and_unicode_space(self):
        for sep in ("﻿", " ", " ", "　", " "):
            self.both("*.md" + sep + "**/*.jsonl")

    def test_u6_many_parts_judged_fast(self):
        guard = load_guard()
        for glob in ("a.md," * 40000, ",".join(f"f{i}.md" for i in range(40000)),
                     " ".join(f"d{i}/**/*.md" for i in range(40000))):
            start = time.monotonic()
            guard.glob_reaches_archive(glob, ARCH)
            self.assertLess(time.monotonic() - start, 0.3, glob[:20])

    def test_u6_split_is_linear(self):
        guard = load_guard()
        start = time.monotonic()
        parts = guard._split_globs(",".join(f"f{i}.md" for i in range(40000)))
        self.assertEqual(len(parts), 40000)
        self.assertLess(time.monotonic() - start, 0.3)


if __name__ == "__main__":
    unittest.main()
