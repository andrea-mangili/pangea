"""Tests for one-time upgrade steps (upgrade_steps.py; Pangea 0.3.64 item 42 release part).

Why: a release can change how a brain's own data is laid out (item 42: dead memories
leave memory/insights/ for memory/archive/, memory/README.md and topic pages appear,
memory/candidates/ goes). Kernel files arrive by the automatic update, but the night
job that maintains memory is off or in shadow mode in most installs, so the data
would never move. An upgrade step runs once per brain, from the updater, with no hand
work in any brain ({{OWNER}}, 2026-11-26), and is recorded in a committed file so a
second machine does not redo it.

Run from the brain root:
    python3 .brain/evals/hooks/test_upgrade_steps.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import PY, SRC, LintCase  # noqa: E402
from test_memory_archive import note  # noqa: E402

STEPS = SRC / ".claude/skills/daily-journal/scripts/upgrade_steps.py"
DONE = ".brain/upgrades-done.json"
STEP_ID = "0.3.64-memory-layout"
ONE_STEP = """
import sys
from pathlib import Path
script, step = sys.argv[1:3]
sys.path.insert(0, str(Path(script).parent))
import upgrade_steps as m
m.STEPS = [s for s in m.STEPS if s[0] == step]
assert m.STEPS, step
sys.argv = [script] + sys.argv[3:]
sys.exit(m.main())
"""


class UpgradeCase(LintCase):
    def setUp(self):
        super().setUp()
        self.f.empty_kernel()
        w = self.f.w
        w("memory/insights/p-live.md", note("p-live", supersedes="p-old"))
        w("memory/insights/p-old.md", note("p-old", "superseded", superseded_by="p-live"))
        w("memory/insights/p-gone.md", note("p-gone", "expired"))
        w("memory/candidates/.gitkeep", "")
        for rel in ("memory/README.md", DONE):
            (self.f.root / rel).unlink(missing_ok=True)
        for sub in ("archive", "topics"):  # a brain from before item 42 has neither
            shutil.rmtree(self.f.root / "memory" / sub, ignore_errors=True)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.f.root), "-c", "user.name=t", "-c", "user.email=t@t",
                               "-c", "commit.gpgsign=false", *args],
                              check=True, capture_output=True, text=True, timeout=60).stdout

    def run_steps(self, *extra):
        # only the step under test: later releases add their own, with their own tests
        p = subprocess.run([PY, "-B", "-c", ONE_STEP, str(self.f.root / STEPS.relative_to(SRC)), STEP_ID,
                            "run", "--root", str(self.f.root), *extra], capture_output=True, text=True, timeout=300,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(self.f.tmp),
                                "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        out = json.loads(p.stdout) if p.stdout.strip().startswith("{") else p.stdout + p.stderr
        return p.returncode, out

    def done(self):
        p = self.f.root / DONE
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None

    def head_files(self):
        return set(self.git("ls-tree", "-r", "--name-only", "HEAD").split())


class TestMemoryLayoutStep(UpgradeCase):
    def test_dead_memories_move_and_the_maps_are_built_in_one_commit(self):
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        root = self.f.root
        self.assertTrue((root / "memory/archive/p-old.md").is_file())
        self.assertTrue((root / "memory/archive/p-gone.md").is_file())
        self.assertTrue((root / "memory/insights/p-live.md").is_file())
        self.assertTrue((root / "memory/README.md").is_file())
        self.assertTrue((root / "memory/topics/general.md").is_file())
        files = self.head_files()
        self.assertIn("memory/archive/p-old.md", files)
        self.assertNotIn("memory/insights/p-old.md", files)
        self.assertIn("memory/README.md", files)
        self.assertIn("memory/topics/general.md", files)
        self.assertIn(DONE, files)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), "2")  # one commit for the step

    def test_the_empty_candidates_folder_goes(self):
        self.run_steps()
        self.assertFalse((self.f.root / "memory/candidates/.gitkeep").exists())
        self.assertNotIn("memory/candidates/.gitkeep", self.head_files())

    def test_a_candidates_folder_holding_real_files_is_kept_and_named(self):
        self.f.w("memory/candidates/cand-x.md", "# a pending candidate\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "cand")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.f.root / "memory/candidates/cand-x.md").is_file())
        self.assertIn("memory/candidates", json.dumps(out))

    def test_the_step_is_recorded_and_never_runs_twice(self):
        self.run_steps()
        self.assertIn(STEP_ID, [d["id"] for d in self.done()["steps"]])
        head = self.git("rev-parse", "HEAD")
        self.f.w("memory/insights/p-late.md", note("p-late", "expired"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "late")
        head = self.git("rev-parse", "HEAD")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)  # nothing new: the night job owns it now
        self.assertTrue((self.f.root / "memory/insights/p-late.md").is_file())

    def test_uncommitted_session_work_is_never_swept_in(self):
        self.f.w("memory/log.md", "session line not committed\n")
        self.f.w("journal/note.md", "draft\n")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        changed = self.git("show", "--name-only", "--format=", "HEAD").split()
        self.assertNotIn("memory/log.md", changed)
        self.assertNotIn("journal/note.md", changed)
        status = self.git("status", "--porcelain")
        self.assertIn("memory/log.md", status)

    def test_a_dead_memory_with_uncommitted_edits_is_held_and_the_rest_moves(self):
        p = self.f.root / "memory/insights/p-gone.md"
        p.write_text(p.read_text(encoding="utf-8") + "\nedited\n", encoding="utf-8")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertTrue(p.is_file())
        self.assertTrue((self.f.root / "memory/archive/p-old.md").is_file())

    def test_a_kernel_without_the_memory_scripts_waits_and_records_nothing(self):
        (self.f.root / ".claude/skills/brain-memory/scripts/memory_archive.py").unlink()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "old kernel")
        head = self.git("rev-parse", "HEAD")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertIsNone(self.done())
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())

    def test_no_live_memory_is_lost(self):
        live_before = {p.name for p in (self.f.root / "memory/insights").glob("*.md")} - {"p-old.md", "p-gone.md"}
        self.run_steps()
        live_after = {p.name for p in (self.f.root / "memory/insights").glob("*.md")}
        self.assertEqual(live_before, live_after)
        text = (self.f.root / "memory/topics/general.md").read_text(encoding="utf-8")
        self.assertIn("p-live", text)

    def test_dry_run_writes_nothing(self):
        head = self.git("rev-parse", "HEAD")
        rc, out = self.run_steps("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertIn(STEP_ID, json.dumps(out))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")

    def test_a_failed_commit_leaves_nothing_staged_and_the_retry_commits_the_moves(self):
        self.git("config", "commit.gpgsign", "true")
        self.git("config", "gpg.program", "/usr/bin/false")
        head = self.git("rev-parse", "HEAD")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(out["failed"]), 1, out)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("diff", "--cached", "--name-only").strip(), "")  # nothing left staged
        self.assertIsNone(self.done())
        self.assertFalse((self.f.root / "memory/README.md").exists())  # generated files put back
        self.assertFalse((self.f.root / "memory/topics").exists() and any((self.f.root / "memory/topics").iterdir()))
        self.git("config", "commit.gpgsign", "false")
        rc, out = self.run_steps()
        self.assertEqual(len(out["ran"]), 1, out)
        files = self.head_files()
        self.assertIn("memory/archive/p-old.md", files)
        self.assertIn("memory/archive/p-gone.md", files)
        self.assertNotIn("memory/insights/p-old.md", files)
        self.assertNotIn("memory/candidates/.gitkeep", files)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")

    def test_a_sessions_uncommitted_topic_work_makes_the_step_wait(self):
        self.f.w("memory/topics/topics.json", "{}\n")
        head = self.git("rev-parse", "HEAD")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(len(out["waiting"]), 1, out)
        self.assertIsNone(self.done())
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())  # nothing moved
        self.assertEqual((self.f.root / "memory/topics/topics.json").read_text(), "{}\n")
        self.f.w("memory/README.md", "a session's edit\n")  # tracked file edited: kept as it is too
        self.run_steps()
        self.assertEqual((self.f.root / "memory/README.md").read_text(), "a session's edit\n")

    def test_an_untracked_gitkeep_is_left_alone_and_the_step_commits(self):
        self.git("rm", "-q", "--cached", "memory/candidates/.gitkeep")
        self.git("commit", "-q", "-m", "untrack")
        rc, out = self.run_steps()
        self.assertEqual(len(out["ran"]), 1, out)
        self.assertTrue((self.f.root / "memory/candidates/.gitkeep").is_file())

    def test_a_hand_written_topic_page_stops_the_step_before_anything_moves(self):
        self.f.w("memory/topics/general.md", "# my own notes\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "own page")
        rc, out = self.run_steps()
        self.assertEqual(len(out["failed"]), 1, out)
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())
        self.assertFalse((self.f.root / "memory/archive").exists())
        self.assertEqual(self.git("status", "--porcelain").strip(), "")

    def test_the_readme_counts_the_archived_memories(self):
        self.run_steps()
        clean = self.git("status", "--porcelain").strip()
        self.assertEqual(clean, "")
        rc = subprocess.run([PY, str(self.f.root / ".claude/skills/brain-memory/scripts/memory_readme.py"),
                             "--root", str(self.f.root), "--check"], capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stdout)  # what was committed is what a rebuild gives

    def test_a_brain_with_another_memory_folder(self):
        root = self.f.root
        (root / "memory").rename(root / "notes")
        cfg = root / ".brain/config.md"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace('"memory": "memory"', '"memory": "notes"'),
                       encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "renamed")
        rc, out = self.run_steps()
        self.assertEqual(len(out["ran"]), 1, out)
        files = self.head_files()
        self.assertIn("notes/archive/p-old.md", files)
        self.assertIn("notes/README.md", files)
        self.assertIn("notes/topics/general.md", files)
        self.assertNotIn("notes/candidates/.gitkeep", files)
        self.assertEqual(self.git("status", "--porcelain").strip(), "")

    def test_a_held_git_lock_defers_the_step(self):
        sys.path.insert(0, str(self.f.root / ".claude/hooks/_lib"))
        try:
            import lock
            held = lock.acquire(lock.locks_dir(self.f.root), "git", owner="someone-else", ttl_min=60)
        finally:
            sys.path.pop(0)
        head = self.git("rev-parse", "HEAD")
        rc, out = self.run_steps()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertIsNone(self.done())
        self.assertIn("deferred", json.dumps(out))
        lock.release(lock.locks_dir(self.f.root), "git", held["owner"])


if __name__ == "__main__":
    unittest.main()
