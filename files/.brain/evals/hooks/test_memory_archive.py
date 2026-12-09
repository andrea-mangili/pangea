"""Tests for the memory archive (memory_archive.py + memory_lint.py; memory-layout plan, phase 1).

Why: personal-brain/ob-031 (2026-11-26) found 73 dead memories (superseded or expired)
mixed with 224 live ones in one flat memory/insights/ folder. Every system we
studied keeps dead entries out of the live view (study-2026-11-26.md). Here a
dead insight moves to memory/archive/ under the same name, the supersede chain
still resolves across both folders, and a live memory in the archive is an
error.

Run from the brain root:
    python3 .brain/evals/hooks/test_memory_archive.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import MEM_LINT, SRC, LintCase  # noqa: E402

ARCHIVE = SRC / ".claude/skills/brain-memory/scripts/memory_archive.py"


def note(stem, status="confirmed", supersedes=None, superseded_by=None):
    return (f"---\nid: {stem}\ntype: preference\nstatus: {status}\ntrust: user-said\nscope: global\n"
            f"confidence: medium\nsources: [user-explicit:2026-09-26/session-x]\ncreated_at: 2026-09-01\n"
            f"reviewed_at: 2026-09-20\nreview_due_at: 2027-03-01\nsensitivity: internal\n"
            f"supersedes: {supersedes or 'null'}\nsuperseded_by: {superseded_by or 'null'}\n---\n\n# {stem}\n")


class ArchiveCase(LintCase):
    def setUp(self):
        super().setUp()
        self.f.empty_kernel()
        w = self.f.w
        w("memory/insights/p-live.md", note("p-live", supersedes="p-old"))
        w("memory/insights/p-old.md", note("p-old", "superseded", superseded_by="p-live"))
        w("memory/insights/p-gone.md", note("p-gone", "expired"))

    def archive(self, *extra):
        rc, out = self.f.run(ARCHIVE, *extra)
        return rc, (json.loads(out) if out.strip().startswith("{") else out)

    def lint(self):
        return self.f.run(MEM_LINT)


class TestArchivePlan(ArchiveCase):
    def test_dry_run_lists_dead_memories_and_moves_nothing(self):
        rc, out = self.archive()
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(m["src"] for m in out["moves"]),
                         ["memory/insights/p-gone.md", "memory/insights/p-old.md"])
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())
        self.assertFalse((self.f.root / "memory/archive").exists())

    def test_a_dead_memory_still_linked_from_the_index_is_held(self):
        idx = self.f.root / "memory/MEMORY.md"
        idx.write_text(idx.read_text(encoding="utf-8")
                       + "- [p-old](insights/p-old.md) — preference · user-said — old — 2027-03-01\n",
                       encoding="utf-8")
        rc, out = self.archive()
        self.assertEqual([m["src"] for m in out["moves"]], ["memory/insights/p-gone.md"])
        self.assertEqual([h["src"] for h in out["held"]], ["memory/insights/p-old.md"])


class TestArchiveApply(ArchiveCase):
    def test_apply_moves_dead_memories_unchanged_and_logs_them(self):
        before = (self.f.root / "memory/insights/p-old.md").read_text(encoding="utf-8")
        rc, out = self.archive("--apply")
        self.assertEqual(rc, 0, out)
        root = self.f.root
        self.assertFalse((root / "memory/insights/p-old.md").exists())
        self.assertFalse((root / "memory/insights/p-gone.md").exists())
        self.assertEqual((root / "memory/archive/p-old.md").read_text(encoding="utf-8"), before)
        self.assertTrue((root / "memory/insights/p-live.md").is_file())
        self.assertEqual(sorted(m["id"] for m in out["moves"]), ["p-gone", "p-old"])

    def test_apply_never_touches_memory_log(self):
        """The session-written log may hold a live session's lines: the commit message says it instead."""
        log = self.f.root / "memory/log.md"
        before = log.read_bytes() if log.is_file() else None
        self.archive("--apply")
        self.assertEqual(log.read_bytes() if log.is_file() else None, before)

    def test_apply_twice_moves_nothing_the_second_time(self):
        self.archive("--apply")
        rc, out = self.archive("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["moves"], [])

    def test_an_existing_archive_file_is_never_overwritten(self):
        self.f.w("memory/archive/p-old.md", "kept\n")
        rc, out = self.archive("--apply")
        self.assertEqual((self.f.root / "memory/archive/p-old.md").read_text(encoding="utf-8"), "kept\n")
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())
        self.assertEqual([h["src"] for h in out["held"]], ["memory/insights/p-old.md"])

    def test_a_symlinked_insight_is_not_moved(self):
        target = self.f.w("elsewhere.md", note("p-link", "expired"))
        (self.f.root / "memory/insights/p-link.md").symlink_to(target)
        rc, out = self.archive("--apply")
        self.assertNotIn("memory/insights/p-link.md", [m["src"] for m in out["moves"]])
        self.assertTrue((self.f.root / "memory/insights/p-link.md").is_symlink())


class TestLintAcrossArchive(ArchiveCase):
    def test_the_supersede_chain_resolves_into_the_archive(self):
        self.archive("--apply")
        rc, out = self.lint()
        self.assertNotIn("supersedes 'p-old' not found", out)
        self.assertNotIn("superseded_by", out)

    def test_a_live_memory_in_the_archive_is_an_error(self):
        self.f.w("memory/archive/p-back.md", note("p-back"))
        rc, out = self.lint()
        self.assertNotEqual(rc, 0)
        self.assertIn("memory/archive/p-back.md: status confirmed in the archive", out)

    def test_an_archive_log_line_is_valid(self):
        log = self.f.root / "memory/log.md"
        log.write_text(log.read_text(encoding="utf-8") + "\n## [2026-09-26] archive | p-old\n", encoding="utf-8")
        rc, out = self.lint()
        self.assertNotIn("memory/log.md", out)


class TestArchiveHolds(ArchiveCase):
    def test_a_dead_memory_linked_from_the_wiki_is_held(self):
        self.f.w("wiki/x/page.md", "See [old](../../memory/insights/p-old.md).\n")
        rc, out = self.archive()
        self.assertIn("memory/insights/p-old.md", [h["src"] for h in out["held"]])

    def git(self, *args):
        import subprocess
        subprocess.run(["git", "-C", str(self.f.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        *args], check=True, capture_output=True, text=True)

    def test_a_dead_memory_with_uncommitted_changes_is_held(self):
        """A session mid-supersede: its edit is never swept into the night's commit."""
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        p = self.f.root / "memory/insights/p-old.md"
        p.write_text(p.read_text(encoding="utf-8") + "edited\n", encoding="utf-8")
        rc, out = self.archive()
        self.assertIn("memory/insights/p-old.md", [h["src"] for h in out["held"]])
        self.assertIn("memory/insights/p-gone.md", [m["src"] for m in out["moves"]])

    def test_moves_left_uncommitted_are_reported_as_pending(self):
        """A failed commit is retried: the next run names the moves still to commit."""
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.archive("--apply")
        rc, out = self.archive()
        self.assertEqual(out["moves"], [])
        self.assertEqual(sorted(out["pending"]), ["memory/archive/p-gone.md", "memory/archive/p-old.md",
                                                  "memory/insights/p-gone.md", "memory/insights/p-old.md"])

    def test_an_archive_file_with_no_tracked_twin_is_not_pending(self):
        """A file written by hand in archive/ is not the night's move: never committed by it."""
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.f.w("memory/archive/hand.md", "by hand\n")
        rc, out = self.archive()
        self.assertEqual(out["pending"], [])

    def test_git_status_failing_in_a_repo_moves_nothing(self):
        """Fail closed: without git status the plan cannot tell a session's file from a committed one."""
        self.git("init", "-q")
        (self.f.root / ".git" / "index").write_bytes(b"broken index")
        rc, out = self.archive("--apply")
        self.assertEqual(out["moves"], [])
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())

    def test_a_symlinked_wiki_page_is_not_read_for_links(self):
        """Only real wiki pages count: a symlink may point anywhere outside the brain."""
        target = self.f.w("elsewhere-wiki.md", "See memory/insights/p-old.md\n")
        d = self.f.root / "wiki"
        d.mkdir(exist_ok=True)
        (d / "link.md").symlink_to(target)
        rc, out = self.archive()
        self.assertIn("memory/insights/p-old.md", [m["src"] for m in out["moves"]])

    def test_a_dangling_symlink_at_the_archive_name_holds_the_move(self):
        arc = self.f.root / "memory/archive"
        arc.mkdir(parents=True, exist_ok=True)
        (arc / "p-old.md").symlink_to(self.f.root / "nowhere.md")
        rc, out = self.archive("--apply")
        self.assertEqual([h["src"] for h in out["held"]], ["memory/insights/p-old.md"])
        self.assertTrue((self.f.root / "memory/insights/p-old.md").is_file())

    def test_the_applied_flag_follows_the_option(self):
        rc, out = self.archive()
        self.assertIs(out["applied"], False)
        rc, out = self.archive("--apply")
        self.assertIs(out["applied"], True)


if __name__ == "__main__":
    unittest.main()
