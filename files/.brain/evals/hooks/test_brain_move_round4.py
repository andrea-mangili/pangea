"""brain_move / reorganise / project-lessons: security review round 4 (2026-12-07, release pass 0.3.64).

These scripts run outside the sandbox. Round 4 found path-based steps left after the checks:
1. the move itself (mkdir, rename, git mv) ran by path, so a folder swapped for a link after the
   last check could carry the source into a protected folder (`.claude/hooks/_lib`);
2. the writability probe opened targets with O_CREAT through links;
3-4. reorganise and the moves-log head read by path after the checks;
5. a FIFO swapped in for a file made the no-follow opens hang.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from test_reorganise import Brain, bm, ro

DAY = dt.date(2026, 12, 7)
SRC = Path(__file__).resolve().parents[3]


def load_lessons():
    spec = importlib.util.spec_from_file_location("project_lessons_r4", SRC / ".claude/hooks/project-lessons.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def returns_in_time(call, fifo: Path, seconds: float = 5.0):
    """Run call in a thread; True when it ended (returned or raised) within the time. A call still
    blocked on the FIFO is released by opening the other end, so the test never hangs."""
    box = {}

    def run():
        try:
            box["value"] = call()
        except OSError as exc:
            box["error"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        for flags in (os.O_WRONLY | os.O_NONBLOCK, os.O_RDONLY | os.O_NONBLOCK):
            try:
                os.close(os.open(fifo, flags))
            except OSError:
                pass
        t.join(5)
        return False, box
    return True, box


class SwapAfterCheckTest(unittest.TestCase):
    """Finding 1 and test gap 6: a folder swapped for a link after the last `unsafe_path`."""

    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())
        self.b.w("projects/a/f.md", "hello\n")
        (self.b.root / "projects/dd").mkdir(parents=True)
        self.real = bm.unsafe_path

    def tearDown(self):
        bm.unsafe_path = self.real
        shutil.rmtree(self.outside)
        self.b.close()

    def swap_after_last_check(self, folder: str, dst: str):
        """Make the target's folder a link to `outside` right after the last check of dst."""
        calls = {"n": 0}
        root = self.b.root

        def spy(r, rel, protected=True):
            why = self.real(r, rel, protected)
            if rel.strip("/") == dst:
                calls["n"] += 1
                if calls["n"] == 3:  # plan check, re-check, re-check after mkdir
                    os.rename(root / folder, root / (folder + ".gone"))
                    os.symlink(self.outside, root / folder, target_is_directory=True)
            return why

        bm.unsafe_path = spy
        return calls

    def test_an_untracked_source_never_lands_through_a_swapped_folder(self):
        calls = self.swap_after_last_check("projects/dd", "projects/dd/f.md")
        res = bm.move(self.b.root, "projects/a/f.md", "projects/dd/f.md", False, DAY)
        self.assertEqual(calls["n"], 3, "the swap must happen after the last path check")
        self.assertFalse(res["ok"], res)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertEqual((self.b.root / "projects/a/f.md").read_text(encoding="utf-8"), "hello\n")

    def test_a_tracked_source_never_lands_through_a_swapped_folder(self):
        subprocess.run(["git", "-C", str(self.b.root), "add", "projects/a/f.md"], check=True)
        calls = self.swap_after_last_check("projects/dd", "projects/dd/f.md")
        res = bm.move(self.b.root, "projects/a/f.md", "projects/dd/f.md", False, DAY)
        self.assertEqual(calls["n"], 3)
        self.assertFalse(res["ok"], res)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertTrue((self.b.root / "projects/a/f.md").is_file())

    def test_a_missing_target_folder_swapped_on_the_way_is_never_followed(self):
        # the target's folders are made one level at a time from what was opened
        (self.b.root / "projects/dd").rmdir()
        real_mkdir = os.mkdir
        root = self.b.root

        def mkdir_then_swap(path, mode=0o777, *, dir_fd=None):
            real_mkdir(path, mode, dir_fd=dir_fd)
            if str(path) in ("dd", str(root / "projects/dd")):
                os.rename(root / "projects/dd", root / "projects/dd.gone")
                os.symlink(self.outside, root / "projects/dd", target_is_directory=True)

        bm.os.mkdir = mkdir_then_swap
        try:
            res = bm.move(self.b.root, "projects/a/f.md", "projects/dd/sub/f.md", False, DAY)
        finally:
            bm.os.mkdir = real_mkdir
        self.assertFalse(res["ok"], res)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertTrue((self.b.root / "projects/a/f.md").is_file())


class MoveStillWorksTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.b.root), *args], capture_output=True,
                              text=True, check=True).stdout

    def test_a_tracked_folder_moves_into_new_folders_and_the_index_follows(self):
        self.b.w("projects/a/f.md", "one\n")
        self.b.w("projects/a/sub/g.md", "two\n")
        self.b.w("projects/a/local.tmp", "untracked\n")
        self.git("add", "projects/a/f.md", "projects/a/sub/g.md")
        res = bm.move(self.b.root, "projects/a", "projects/new/deep/a", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.b.root / "projects/new/deep/a/sub/g.md").read_text(encoding="utf-8"), "two\n")
        self.assertTrue((self.b.root / "projects/new/deep/a/local.tmp").is_file())
        self.assertFalse((self.b.root / "projects/a").exists())
        staged = self.git("ls-files").split()
        self.assertIn("projects/new/deep/a/f.md", staged)
        self.assertIn("projects/new/deep/a/sub/g.md", staged)
        self.assertNotIn("projects/a/f.md", staged)
        # an untracked file stays untracked, as git mv leaves it
        self.assertNotIn("projects/new/deep/a/local.tmp", staged)

    def test_staged_content_and_a_name_with_glob_characters_move_as_git_mv_moves_them(self):
        self.b.w("projects/a/x(1).md", "committed\n")
        self.git("add", "projects/a/x(1).md")
        self.git("-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "-m", "c")
        self.b.w("projects/a/x(1).md", "staged\n")
        self.git("add", "projects/a/x(1).md")
        self.b.w("projects/a/x(1).md", "worktree\n")
        res = bm.move(self.b.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.git("show", ":projects/b/x(1).md"), "staged\n")
        self.assertEqual((self.b.root / "projects/b/x(1).md").read_text(encoding="utf-8"), "worktree\n")
        self.assertEqual(self.git("ls-files", "projects/a"), "")

    def test_names_in_decomposed_form_reach_the_index_precomposed(self):
        # macOS hands names in NFD; Git keeps NFC: the moved entries must match the files on disk
        import unicodedata
        self.b.w("projects/città/x.md", "x\n")
        self.git("add", "projects/città/x.md")
        nfd = lambda s: unicodedata.normalize("NFD", s)  # noqa: E731
        folds = (self.b.root / nfd("projects/città")).exists()  # APFS: yes; ext4: no
        res = bm.move(self.b.root, nfd("projects/città"), nfd("projects/perché"), False, DAY)
        if not folds:
            # A filesystem that keeps the two forms apart (ext4 on Linux): the NFD name is another
            # folder, which does not exist, so the move refuses and touches nothing.
            self.assertFalse(res["ok"], res)
            self.assertIn("does not exist", res["error"])
            self.assertTrue((self.b.root / "projects/città/x.md").is_file())
            self.assertIn("projects/città/x.md", self.git("ls-files", "-z").split("\0"))
            return
        self.assertTrue(res["ok"], res)
        staged = self.git("ls-files", "-z").split("\0")
        self.assertIn(unicodedata.normalize("NFC", "projects/perché/x.md"), staged)
        self.assertNotIn("projects/città/x.md", staged)
        self.assertNotIn("??", self.git("status", "--porcelain", "--untracked-files=all", "projects"))

    def test_a_locked_index_moves_nothing(self):
        self.b.w("projects/a/f.md", "one\n")
        self.git("add", "projects/a/f.md")
        (self.b.root / ".git/index.lock").write_text("", encoding="utf-8")
        try:
            res = bm.move(self.b.root, "projects/a", "projects/n/a", False, DAY)
        finally:
            (self.b.root / ".git/index.lock").unlink()
        self.assertFalse(res["ok"], res)
        self.assertIn("nothing moved", res["error"])
        self.assertTrue((self.b.root / "projects/a/f.md").is_file())
        self.assertFalse((self.b.root / "projects/n/a").exists())
        self.assertIn("projects/a/f.md", self.git("ls-files"))

    def test_an_untracked_file_moves(self):
        self.b.w("projects/u.md", "u\n")
        res = bm.move(self.b.root, "projects/u.md", "projects/v/u.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.b.root / "projects/v/u.md").read_text(encoding="utf-8"), "u\n")

    def test_the_moves_log_head_is_read_without_following_links(self):
        self.b.w(".brain/moves.md", "# Moves\n\nOwn head.\n")
        self.b.w("projects/u.md", "u\n")
        seen = []
        real = bm.safe_read

        def spy(root, rel):
            seen.append(rel)
            return real(root, rel)

        bm.safe_read = spy
        try:
            res = bm.move(self.b.root, "projects/u.md", "projects/w.md", False, DAY)
        finally:
            bm.safe_read = real
        self.assertTrue(res["ok"], res)
        self.assertIn(bm.MOVES_LOG, seen)
        text = (self.b.root / ".brain/moves.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Moves\n\nOwn head."), text)
        self.assertIn("projects/u.md → projects/w.md", text)


class ProbeTest(unittest.TestCase):
    """Finding 2: the writability probe never creates a file and never follows a link."""

    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_a_missing_target_is_not_created(self):
        (self.b.root / ".claude/hooks").mkdir(parents=True)
        self.assertEqual(bm._unwritable(self.b.root, [".claude/hooks/json.py"]), [])
        self.assertFalse((self.b.root / ".claude/hooks/json.py").exists())

    def test_a_linked_target_is_unwritable_and_untouched(self):
        victim = self.outside / "v.md"
        victim.write_text("KEEP\n", encoding="utf-8")
        (self.b.root / "projects").mkdir()
        (self.b.root / "projects/l.md").symlink_to(victim)
        self.assertEqual(bm._unwritable(self.b.root, ["projects/l.md"]), [str(self.b.root / "projects/l.md")])
        dangling = self.b.root / "projects/d.md"
        dangling.symlink_to(self.outside / "made.py")
        bm._unwritable(self.b.root, ["projects/d.md"])
        self.assertFalse((self.outside / "made.py").exists())
        self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP\n")

    def test_a_plain_target_is_writable_and_unchanged(self):
        self.b.w("projects/p.md", "same\n")
        self.assertEqual(bm._unwritable(self.b.root, ["projects/p.md"]), [])
        self.assertEqual((self.b.root / "projects/p.md").read_text(encoding="utf-8"), "same\n")

    def test_a_read_only_target_stops_the_move(self):
        self.b.w("projects/p.md", "see `projects/q.md`\n")
        self.b.w("projects/q.md", "q\n")
        os.chmod(self.b.root / "projects/p.md", 0o444)
        try:
            res = bm.move(self.b.root, "projects/q.md", "projects/r.md", False, DAY)
        finally:
            os.chmod(self.b.root / "projects/p.md", 0o644)
        self.assertFalse(res["ok"], res)
        self.assertTrue((self.b.root / "projects/q.md").is_file())


class FifoTest(unittest.TestCase):
    """Finding 5: a FIFO in place of a file is refused at once, never waited on."""

    def setUp(self):
        self.b = Brain()
        (self.b.root / "projects").mkdir()
        self.fifo = self.b.root / "projects/f.md"
        os.mkfifo(self.fifo)

    def tearDown(self):
        self.b.close()

    def test_safe_read_does_not_hang(self):
        done, box = returns_in_time(lambda: bm.safe_read(self.b.root, "projects/f.md"), self.fifo)
        self.assertTrue(done, "safe_read waited on a FIFO")
        self.assertIn("error", box)

    def test_safe_write_does_not_hang(self):
        done, box = returns_in_time(lambda: bm.safe_write(self.b.root, "projects/f.md", "x"), self.fifo)
        self.assertTrue(done, "safe_write waited on a FIFO")
        self.assertIn("error", box)

    def test_reorganise_write_out_does_not_hang(self):
        # resolved: the temp folder may sit under a system link (/tmp, /var), refused on its own
        done, box = returns_in_time(lambda: ro.write_out(self.fifo.resolve(), "x"), self.fifo)
        self.assertTrue(done, "write_out waited on a FIFO")
        self.assertIn("error", box)

    def test_project_lessons_read_does_not_hang(self):
        pl = load_lessons()
        done, box = returns_in_time(lambda: pl.read_nofollow(self.b.root, self.fifo), self.fifo)
        self.assertTrue(done, "read_nofollow waited on a FIFO")
        self.assertIn("error", box)


class ReorganiseReadsTest(unittest.TestCase):
    """Finding 3: reorganise reads pages, the index and the logs without following a link."""

    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())
        self.secret = self.outside / "s.md"
        self.secret.write_text("---\nid: stolen\n---\n[x](../../etc/passwd)\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_page_reads_never_follow_a_link(self):
        (self.b.root / "wiki").mkdir()
        (self.b.root / "wiki/l.md").symlink_to(self.secret)
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/l.md"]), {})
        self.assertEqual(ro.page_links(self.b.root, "wiki/l.md", {}), set())

    def test_page_reads_still_read_plain_pages(self):
        self.b.w("wiki/p.md", "---\nid: p1\n---\n[c](c.md)\n")
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/p.md"]), {"p1": "wiki/p.md"})
        self.assertEqual(ro.page_links(self.b.root, "wiki/p.md", {}), {"wiki/c.md"})

    def test_apply_reads_through_safe_read(self):
        self.b.w("wiki/index.md", "# Wiki index\n")
        self.b.w("wiki/log.md", "# Wiki log\n\n## [2026-12-01] x | y\n")
        self.b.w("projects/old/log.md", "# Log\n\n## [2026-11-01] a | b\n")
        seen = []
        real = bm.safe_read

        def spy(root, rel):
            seen.append(rel)
            return real(root, rel)

        bm.safe_read = spy
        try:
            ro.apply(self.b.root, {"moves": [], "names": {}, "logs": {"old": "projects/old/log.md"}}, DAY, False)
        finally:
            bm.safe_read = real
        for rel in ("wiki/index.md", "wiki/log.md", "projects/old/log.md"):
            self.assertIn(rel, seen)


if __name__ == "__main__":
    unittest.main()
