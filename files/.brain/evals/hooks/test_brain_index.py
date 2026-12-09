"""Tests for brain_index.py (the brain's root catalog; Pangea plan item 29, G1).

Why: one common design keeps an index.md of every file, rebuilt after each
write and read first, so a session opens only what a task needs instead of searching
blind. Ours lists the files worth opening, names the folders that have their own
catalog or are dated records, and is deterministic so brain_lint can call it stale.

Run from the brain root:
    python3 .brain/evals/hooks/test_brain_index.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
SCRIPT = SRC / ".claude/skills/brain-lint/scripts/brain_index.py"
PY = sys.executable


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


class BrainIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="index-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        write(self.root, "AGENTS.md", "# AGENTS\n\nThe operating contract.\n")
        write(self.root, "CLAUDE.md", "@AGENTS.md\n\n# CLAUDE\n\nAdapter details.\n")
        write(self.root, ".claude/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Does alpha things.\n---\n# a\n")
        write(self.root, ".claude/agents/rev.md", "---\nname: rev\ndescription: \"Reviews code.\"\n---\n")
        write(self.root, "projects/p/README.md", "# P\n\n```\ncode line\n```\n| table |\n- First prose line here.\n")
        write(self.root, "projects/p/wrapped.md", "# W\n\nFirst half of\na wrapped sentence.\n- a list item\n\nSecond para.\n")
        write(self.root, "projects/p/notes.md", "---\nid: n\n---\n# Notes\n\n" + "word " * 60 + "\n")
        write(self.root, "projects/.hidden/x.md", "hidden\n")
        write(self.root, "projects/p/node_modules/m.md", "vendored\n")
        write(self.root, "projects/x.nosync/y.md", "local\n")
        write(self.root, "memory/MEMORY.md", "# Memory index\n\nLoaded at start.\n")
        write(self.root, "memory/insights/i.md", "insight\n")
        write(self.root, ".brain/config.md", "# Config\n\nSettings.\n")
        write(self.root, ".brain/migrations/0001.md", "migration\n")
        write(self.root, "wiki/index.md", "# Wiki\n")
        write(self.root, "journal/2026/11/2026-11-24.md", "day\n")
        write(self.root, "journal/2026/11/2026-11-23.md", "day\n")

    def run_it(self, *args):
        p = subprocess.run([PY, "-B", str(SCRIPT), "--root", str(self.root), *args],
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def test_lists_what_to_open_and_names_the_rest(self):
        rc, out = self.run_it()
        self.assertEqual(rc, 0, out)
        idx = (self.root / "index.md").read_text(encoding="utf-8")
        for want in ("- [AGENTS.md](AGENTS.md): The operating contract.",
                     "- [CLAUDE.md](CLAUDE.md): Adapter details.",
                     "- [.claude/skills/alpha/SKILL.md](.claude/skills/alpha/SKILL.md): Does alpha things.",
                     "- [.claude/agents/rev.md](.claude/agents/rev.md): Reviews code.",
                     "- [projects/p/README.md](projects/p/README.md): First prose line here.",
                     "- [memory/MEMORY.md](memory/MEMORY.md): Loaded at start.",
                     "- [.brain/config.md](.brain/config.md): Settings.",
                     "- [wiki/index.md](wiki/index.md)",
                     "- [projects/p/wrapped.md](projects/p/wrapped.md): First half of a wrapped sentence.\n",
                     "- `journal/`: 2 dated records"):
            self.assertIn(want, idx)
        for never in ("hidden", "vendored", "y.md", "insights/i.md", "migrations/0001", "2026-11-24.md"):
            self.assertNotIn(never, idx)
        notes = [ln for ln in idx.splitlines() if "projects/p/notes.md" in ln][0]
        self.assertTrue(notes.endswith("…"), notes)
        self.assertLessEqual(len(notes.split("): ", 1)[1]), 140)

    def test_check_says_stale_then_current_and_writes_nothing(self):
        rc, out = self.run_it("--check")
        self.assertEqual(rc, 1, out)
        self.assertFalse((self.root / "index.md").exists())
        self.run_it()
        rc, out = self.run_it("--check")
        self.assertEqual(rc, 0, out)
        write(self.root, "projects/p/new.md", "# New\n\nA new page.\n")
        rc, out = self.run_it("--check")
        self.assertEqual(rc, 1, out)

    def test_deterministic(self):
        self.run_it()
        first = (self.root / "index.md").read_bytes()
        (self.root / "index.md").unlink()
        self.run_it()
        self.assertEqual(first, (self.root / "index.md").read_bytes())

    def test_symlinked_index_is_refused(self):
        target = write(self.root, "elsewhere.md", "x\n")
        (self.root / "index.md").symlink_to(target)
        rc, out = self.run_it()
        self.assertEqual(rc, 2, out)
        self.assertEqual(target.read_text(encoding="utf-8"), "x\n")


if __name__ == "__main__":
    unittest.main()
