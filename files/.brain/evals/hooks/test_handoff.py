"""Tests for the global handoff script's folder rule ({{OWNER}}, 2026-11-17: the handoff folder is a mess).

Rule: the top of .handoffs.nosync/ holds open handoffs only; a consumed one moves to
consumed/YYYY-MM/ (month of its name) and is deleted 30 days after it was consumed; a new
handoff can supersede open ones; open handoffs older than 7 days are reported as stale.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
# The origin brain keeps the global skill's source; an installed kit ships it as a project skill.
SCRIPT = next((p for p in (
    _ROOT / "projects/brain-system/brain-corrections/global-skills/handoff/scripts/handoff.py",
    _ROOT / ".claude/skills/handoff/scripts/handoff.py") if p.is_file()),
    _ROOT / ".claude/skills/handoff/scripts/handoff.py")


def run(root: Path, *args, stdin: str = ""):
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
    proc = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], cwd=root, input=stdin,
                          capture_output=True, text=True, env=env, timeout=30)
    return proc.returncode, json.loads(proc.stdout) if proc.stdout.strip() else {}


def handoff_text(status: str, created: datetime, consumed: datetime | None = None) -> str:
    return ("---\n"
            f"created_at: {created.astimezone().isoformat()}\n"
            "project: x\n"
            "topic: \"t\"\n"
            f"status: {status}\n"
            f"consumed_at: {consumed.astimezone().isoformat() if consumed else 'null'}\n"
            "journal: none\n"
            "previous_handoff: null\n"
            "---\n\nbody\n")


class HandoffFolderRule(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        self.root.mkdir()
        self.dir = self.root / ".handoffs.nosync"
        self.now = datetime.now()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name: str, status: str, created: datetime, consumed=None, sub: str = "") -> Path:
        d = self.dir / sub if sub else self.dir
        d.mkdir(parents=True, exist_ok=True)
        p = d / name
        p.write_text(handoff_text(status, created, consumed), encoding="utf-8")
        return p

    def name(self, when: datetime, slug: str) -> str:
        return f"{when:%Y%m%d-%H%M}-{slug}.md"

    def test_consume_moves_file_to_month_folder(self):
        when = self.now - timedelta(days=2)
        n = self.name(when, "a")
        self.put(n, "open", when)
        code, res = run(self.root, "consume", n, "--note", "done")
        self.assertEqual(code, 0, res)
        moved = self.dir / "consumed" / f"{when:%Y-%m}" / n
        self.assertTrue(moved.is_file())
        self.assertFalse((self.dir / n).exists())
        self.assertIn("status: consumed", moved.read_text(encoding="utf-8"))
        self.assertEqual(res["path"], moved.relative_to(self.root).as_posix())

    def test_consume_of_consumed_is_refused(self):
        when = self.now - timedelta(days=1)
        n = self.name(when, "b")
        self.put(n, "consumed", when, consumed=when)
        code, _ = run(self.root, "consume", n, "--note", "x")
        self.assertEqual(code, 1)

    def test_write_supersedes_open_handoff(self):
        old = self.now - timedelta(days=3)
        n = self.name(old, "old")
        self.put(n, "open", old)
        code, res = run(self.root, "write", "--slug", "new", "--topic", "t", "--supersedes", n,
                        stdin="# Handoff\nbody\n")
        self.assertEqual(code, 0, res)
        moved = self.dir / "consumed" / f"{old:%Y-%m}" / n
        self.assertTrue(moved.is_file())
        text = moved.read_text(encoding="utf-8")
        self.assertIn("status: consumed", text)
        self.assertIn("superseded by " + Path(res["path"]).name, text)
        self.assertEqual(res["superseded"], [n])
        self.assertEqual(res["previous_handoff"], f".handoffs.nosync/consumed/{old:%Y-%m}/{n}")
        new_text = (self.root / res["path"]).read_text(encoding="utf-8")
        self.assertIn(f"previous_handoff: .handoffs.nosync/consumed/{old:%Y-%m}/{n}", new_text)

    def test_write_supersedes_same_file_twice_once(self):
        old = self.now - timedelta(days=3)
        n = self.name(old, "twice")
        self.put(n, "open", old)
        code, res = run(self.root, "write", "--slug", "new", "--topic", "t", "--supersedes", n,
                        "--supersedes", n, stdin="body\n")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["superseded"], [n])

    def test_impossible_date_name_is_ignored(self):
        when = self.now - timedelta(days=1)
        self.put("20261399-2500-bad.md", "open", when)
        good = self.name(when, "good")
        self.put(good, "open", when)
        for cmd in ("latest", "list", "tidy"):
            code, res = run(self.root, cmd)
            self.assertEqual(code, 0, (cmd, res))
        self.assertEqual(run(self.root, "latest")[1]["latest_open"]["file"], good)
        self.assertTrue((self.dir / "20261399-2500-bad.md").is_file())

    def test_tidy_dry_run_changes_nothing(self):
        created = self.now - timedelta(days=60)
        gone = self.name(created, "gone")
        loose = self.name(created + timedelta(minutes=1), "loose")
        self.put(gone, "consumed", created, consumed=self.now - timedelta(days=40),
                 sub=f"consumed/{created:%Y-%m}")
        self.put(loose, "consumed", created, consumed=self.now - timedelta(days=1))
        before = sorted(p.relative_to(self.dir).as_posix() for p in self.dir.rglob("*"))
        code, res = run(self.root, "tidy", "--dry-run")
        self.assertEqual(code, 0, res)
        self.assertEqual((res["moved"], res["deleted"], res["dry_run"]), ([loose], [gone], True))
        self.assertEqual(sorted(p.relative_to(self.dir).as_posix() for p in self.dir.rglob("*")), before)

    def test_write_refuses_bad_supersedes_and_writes_nothing(self):
        when = self.now - timedelta(days=1)
        n = self.name(when, "done")
        self.put(n, "consumed", when, consumed=when)
        before = sorted(p.name for p in self.dir.iterdir())
        for target in (n, self.name(when, "missing")):
            code, res = run(self.root, "write", "--slug", "new", "--topic", "t", "--supersedes",
                            target, stdin="body\n")
            self.assertEqual(code, 1, res)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), before)

    def test_tidy_moves_top_level_consumed(self):
        when = self.now - timedelta(days=5)
        n = self.name(when, "c")
        self.put(n, "consumed", when, consumed=when)
        code, res = run(self.root, "tidy")
        self.assertEqual(code, 0, res)
        self.assertTrue((self.dir / "consumed" / f"{when:%Y-%m}" / n).is_file())
        self.assertEqual(res["moved"], [n])

    def test_tidy_deletes_consumed_after_30_days_only(self):
        created = self.now - timedelta(days=60)
        old = self.name(created, "old")
        young = self.name(created + timedelta(minutes=1), "young")
        self.put(old, "consumed", created, consumed=self.now - timedelta(days=31),
                 sub=f"consumed/{created:%Y-%m}")
        self.put(young, "consumed", created, consumed=self.now - timedelta(days=29),
                 sub=f"consumed/{created:%Y-%m}")
        code, res = run(self.root, "tidy")
        self.assertEqual(code, 0, res)
        month = self.dir / "consumed" / f"{created:%Y-%m}"
        self.assertFalse((month / old).exists())
        self.assertTrue((month / young).is_file())
        self.assertEqual(res["deleted"], [old])

    def test_tidy_falls_back_to_name_date_and_removes_empty_month(self):
        created = self.now - timedelta(days=45)
        n = self.name(created, "nodate")
        p = self.put(n, "consumed", created, consumed=None, sub=f"consumed/{created:%Y-%m}")
        p.write_text(p.read_text(encoding="utf-8").replace("consumed_at: null", "consumed_at: ?"),
                     encoding="utf-8")
        code, res = run(self.root, "tidy")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["deleted"], [n])
        self.assertFalse((self.dir / "consumed" / f"{created:%Y-%m}").exists())

    def test_open_handoffs_never_moved_or_deleted_and_old_ones_reported_stale(self):
        old = self.now - timedelta(days=40)
        fresh = self.now - timedelta(days=1)
        a, b = self.name(old, "stale"), self.name(fresh, "fresh")
        self.put(a, "open", old)
        self.put(b, "open", fresh)
        code, res = run(self.root, "tidy")
        self.assertEqual(code, 0, res)
        self.assertTrue((self.dir / a).is_file() and (self.dir / b).is_file())
        self.assertEqual(res["stale_open"], [a])
        code, res = run(self.root, "latest")
        self.assertEqual(res["latest_open"]["file"], b)
        self.assertEqual(res["stale_open"], [a])

    def test_other_files_and_symlinks_untouched(self):
        self.dir.mkdir()
        (self.dir / ".gitignore").write_text("*\n", encoding="utf-8")
        (self.dir / "notes.txt").write_text("x", encoding="utf-8")
        when = self.now - timedelta(days=50)
        real = self.put(self.name(when, "real"), "consumed", when, consumed=when,
                        sub="elsewhere")
        link = self.dir / self.name(when, "link")
        link.symlink_to(real)
        code, res = run(self.root, "tidy")
        self.assertEqual(code, 0, res)
        self.assertTrue((self.dir / ".gitignore").is_file())
        self.assertTrue((self.dir / "notes.txt").is_file())
        self.assertTrue(link.is_symlink() and real.is_file())

    def test_list_shows_open_and_counts_consumed(self):
        when = self.now - timedelta(days=2)
        self.put(self.name(when, "o"), "open", when)
        self.put(self.name(when, "k"), "consumed", when, consumed=when,
                 sub=f"consumed/{when:%Y-%m}")
        code, res = run(self.root, "list")
        self.assertEqual(code, 0, res)
        self.assertEqual([e["file"] for e in res["handoffs"]], [self.name(when, "o")])
        self.assertEqual(res["consumed_count"], 1)

    def test_write_tidies(self):
        when = self.now - timedelta(days=2)
        n = self.name(when, "loose")
        self.put(n, "consumed", when, consumed=when)
        code, res = run(self.root, "write", "--slug", "next", "--topic", "t", stdin="body\n")
        self.assertEqual(code, 0, res)
        self.assertTrue((self.dir / "consumed" / f"{when:%Y-%m}" / n).is_file())


if __name__ == "__main__":
    unittest.main()
