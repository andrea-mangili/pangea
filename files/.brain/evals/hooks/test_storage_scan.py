"""Tests for storage_scan.py (daily-journal opening storage check).

{{OWNER}}, 2026-10-18 ("Approvo"): at the journal opening, warn when free disk
space drops below 10 GB and list the temp folders of Claude Code sessions
idle for more than 24 hours, with sizes, to delete on one yes.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_storage_scan.py
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC  # noqa: E402

SCAN = SRC / ".claude/skills/daily-journal/scripts/storage_scan.py"
DAY = 24 * 3600


def age(path: Path, seconds: float) -> None:
    """Set mtime of path and everything below it to `seconds` ago."""
    t = time.time() - seconds
    for p in [path, *path.rglob("*")]:
        os.utime(p, (t, t))


class StorageScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.project = self.base / "proj tmp"
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def session(self, name: str, mb: int = 1, idle: float = 0) -> Path:
        d = self.project / name
        (d / "scratchpad").mkdir(parents=True)
        (d / "scratchpad" / "blob.bin").write_bytes(b"\0" * (mb * 1024 * 1024))
        if idle:
            age(d, idle)
        return d

    def run_scan(self, *extra, session="current-session"):
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": session}
        r = subprocess.run([PY, str(SCAN), "--project-tmp", str(self.project), *extra],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_low_space_threshold(self):
        self.assertTrue(self.run_scan("--min-free-gb", "1000000")["low_space"])
        out = self.run_scan("--min-free-gb", "0")
        self.assertFalse(out["low_space"])
        self.assertGreater(out["free_gb"], 0)

    def test_stale_sessions_listed_fresh_ones_not(self):
        old = self.session("old-session", mb=2, idle=2 * DAY)
        self.session("fresh-session", idle=3600)
        out = self.run_scan()
        self.assertEqual([s["path"] for s in out["stale"]], [str(old)])
        self.assertGreaterEqual(out["stale"][0]["size_mb"], 2)
        self.assertGreaterEqual(out["stale_mb"], 2)

    def test_near_empty_stale_folders_not_listed(self):
        d = self.project / "empty-session"
        d.mkdir()
        age(d, 3 * DAY)
        self.assertEqual(self.run_scan()["stale"], [])

    def test_current_session_never_listed(self):
        self.session("current-session", idle=5 * DAY)
        self.assertEqual(self.run_scan()["stale"], [])

    def test_recent_nested_write_keeps_session_fresh(self):
        d = self.session("long-session", idle=3 * DAY)
        (d / "scratchpad" / "new.txt").write_text("just written")
        self.assertEqual(self.run_scan()["stale"], [])

    def test_delete_command_quotes_paths_and_scan_deletes_nothing(self):
        old = self.session("old session", idle=2 * DAY)
        out = self.run_scan()
        cmd = shlex.split(out["delete_command"])
        self.assertEqual(cmd[:2], ["rm", "-rf"])
        self.assertEqual(cmd[2:], [str(old)])
        self.assertTrue(old.exists())

    def test_missing_project_tmp_is_not_an_error(self):
        self.tmp.cleanup()
        out = self.run_scan()
        self.assertEqual(out["stale"], [])
        self.assertIsNone(out["delete_command"])

    def test_default_project_tmp_from_brain_root(self):
        r = subprocess.run([PY, str(SCAN), "--root", "/Users/x/My brain_1", "--tmp-root", str(self.base)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["project_tmp"], str(self.base / "-Users-x-My-brain-1"))


if __name__ == "__main__":
    unittest.main()
