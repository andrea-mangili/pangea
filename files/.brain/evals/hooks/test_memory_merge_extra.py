"""Extra tests for memory_merge.py (mutation survivor: symlinked memory file)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_memory_merge import MergeCase, note  # noqa: E402


class TestMergeExtra(MergeCase):
    def test_extra_symlinked_merged_file_is_refused_and_nothing_written(self):
        target = self.f.root / "memory/real-brief.md"
        target.write_text(note("p-brief", "Keep answers brief."), encoding="utf-8")
        link = self.f.root / "memory/insights/p-brief.md"
        link.unlink()
        link.symlink_to(target)
        before_s, before_t = self.read("p-short"), target.read_text(encoding="utf-8")
        rc, out = self.merge([self.group()], "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["merges"], [])
        self.assertEqual(len(out["refused"]), 1)
        self.assertEqual(self.read("p-short"), before_s)
        self.assertEqual(target.read_text(encoding="utf-8"), before_t)


if __name__ == "__main__":
    unittest.main()
