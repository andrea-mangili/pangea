"""Tests for .claude/skills/daily-journal/scripts/diary_entry.py (shared diary, session side).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_diary_entry.py" -v
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TOOL = ROOT / ".claude/skills/daily-journal/scripts/diary_entry.py"
sys.path.insert(0, str(ROOT / ".claude/skills/daily-journal/scripts"))
sys.path.insert(0, str(ROOT / "projects/brain-system/brain-sync"))
sys.path.insert(0, str(ROOT / ".claude/hooks/_lib"))

try:
    import diary  # noqa: E402
except ImportError:  # brain-sync lives on the master only: a brain gets the tool, not the sender
    diary = None
import diary_entry  # noqa: E402


class TestDiaryEntry(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / ".brain").mkdir()
        marker = self.root / diary_entry.MARKER
        marker.parent.mkdir(parents=True)
        marker.write_text("")

    def tearDown(self):
        shutil.rmtree(self.root)

    def call(self, *args):
        p = subprocess.run([sys.executable, "-B", str(TOOL), "--root", str(self.root), *args],
                           capture_output=True, text=True, timeout=30)
        return p.returncode, json.loads(p.stdout)

    def outbox(self):
        d = self.root / diary_entry.OUTBOX
        return sorted(d.iterdir()) if d.is_dir() else []

    def test_writes_one_valid_entry_with_a_unique_name(self):
        args = ("--kind", "method", "--title", "Lock retry on release", "--what", "Retried once.",
                "--evidence", "commit 08a1e19")
        rc1, out1 = self.call(*args)
        rc2, out2 = self.call(*args)
        self.assertEqual((rc1, rc2), (0, 0))
        files = [p for p in self.outbox() if p.suffix == ".json"]
        self.assertEqual(len(files), 2)
        self.assertNotEqual(out1["file"], out2["file"])
        for f in files:
            self.assertRegex(f.name, r"^\d{8}-\d{6}-lock-retry-on-release-[0-9a-f]{6}\.json$")
            e = json.loads(f.read_text(encoding="utf-8"))
            if diary is not None:
                self.assertIsNone(diary.validate(e))  # brain-sync will accept it

    def test_invalid_or_secret_entry_is_refused_and_nothing_written(self):
        for args in (("--kind", "gossip", "--title", "t", "--what", "w", "--evidence", "e"),
                     ("--kind", "knowledge", "--title", "t", "--what", "x" * 2001, "--evidence", "e"),
                     ("--kind", "knowledge", "--title", "t", "--what", "ghp_" + "a" * 36, "--evidence", "e")):
            rc, out = self.call(*args)
            self.assertEqual(rc, 1)
            self.assertFalse(out["ok"])
        self.assertEqual([p for p in self.outbox() if p.suffix == ".json"], [])

    def test_dry_run_writes_nothing(self):
        rc, out = self.call("--kind", "problem", "--title", "t", "--what", "w", "--evidence", "e", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"])
        self.assertEqual([p for p in self.outbox() if p.suffix == ".json"], [])

    def test_diary_off_for_this_brain_writes_nothing(self):
        (self.root / diary_entry.MARKER).unlink()
        rc, out = self.call("--kind", "problem", "--title", "t", "--what", "w", "--evidence", "e")
        self.assertEqual(rc, 0)
        self.assertFalse(out["written"])
        self.assertEqual([p for p in self.outbox() if p.suffix == ".json"], [])

    def test_not_a_brain_is_refused(self):
        shutil.rmtree(self.root / ".brain")
        rc, out = self.call("--kind", "problem", "--title", "t", "--what", "w", "--evidence", "e")
        self.assertEqual(rc, 1)

    @unittest.skipIf(diary is None, "brain-sync's diary.py is on the master only")
    def test_rules_match_brain_sync(self):
        self.assertEqual(diary_entry.KINDS, diary.KINDS)
        self.assertEqual(diary_entry.MAX, diary.MAX)
        self.assertEqual(diary_entry.OUTBOX, diary.OUTBOX)
        self.assertEqual(diary_entry.MARKER, diary.MARKER)


if __name__ == "__main__":
    unittest.main()
