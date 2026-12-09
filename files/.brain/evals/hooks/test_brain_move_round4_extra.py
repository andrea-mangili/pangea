"""Extra tests for the round-4 security fixes of brain_move / reorganise (mutation audit, 2026-12-07).

Written from the requirement: no step after the path checks follows a symlink; folders are opened one
level at a time (and made that way); the rename goes by folder descriptors; a link source or an
existing target is refused and nothing moves; the index follows (NFC, staged content, mode); a
conflicted entry or a failed index update refuses with the rename undone; the probe never creates and
never follows; opens never block on a FIFO; reorganise reads without following links.
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from test_reorganise import Brain, bm, ro

DAY = dt.date(2026, 12, 7)


def git(root, *args, stdin=None):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True, input=stdin).stdout


def open_fds() -> int:
    return len(os.listdir("/dev/fd"))


class OpenDirTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_returns_a_folder_descriptor_of_the_last_level(self):
        self.b.w("a/b/f.md", "x\n")
        fd = bm.open_dir(self.b.root, ["a", "b"])
        try:
            self.assertTrue(stat.S_ISDIR(os.fstat(fd).st_mode))
            self.assertEqual(os.listdir(fd), ["f.md"])
        finally:
            os.close(fd)

    def test_empty_parts_open_the_base(self):
        self.b.w("f.md", "x\n")
        fd = bm.open_dir(self.b.root, [])
        try:
            self.assertIn("f.md", os.listdir(fd))
        finally:
            os.close(fd)

    def test_a_missing_level_is_an_error_unless_made(self):
        with self.assertRaises(FileNotFoundError):
            bm.open_dir(self.b.root, ["nope", "deeper"])
        self.assertFalse((self.b.root / "nope").exists())

    def test_make_creates_every_missing_level_with_mode_755(self):
        old = os.umask(0)
        try:
            os.close(bm.open_dir(self.b.root, ["n1", "n2", "n3"], make=True))
        finally:
            os.umask(old)
        for rel in ("n1", "n1/n2", "n1/n2/n3"):
            self.assertTrue((self.b.root / rel).is_dir(), rel)
            self.assertEqual(stat.S_IMODE((self.b.root / rel).stat().st_mode), 0o755, rel)

    def test_make_accepts_an_existing_level(self):
        self.b.w("a/f.md", "x\n")
        os.close(bm.open_dir(self.b.root, ["a", "new"], make=True))
        self.assertTrue((self.b.root / "a/new").is_dir())
        self.assertTrue((self.b.root / "a/f.md").is_file())

    def test_a_level_made_by_someone_else_in_between_is_accepted(self):
        real = os.mkdir

        def racing(path, mode=0o777, *, dir_fd=None):
            real(path, mode, dir_fd=dir_fd)  # the other party made it first
            real(path, mode, dir_fd=dir_fd)  # ours then raises FileExistsError

        bm.os.mkdir = racing
        try:
            os.close(bm.open_dir(self.b.root, ["race"], make=True))
        finally:
            bm.os.mkdir = real
        self.assertTrue((self.b.root / "race").is_dir())

    def test_a_linked_level_is_refused_even_with_make(self):
        (self.b.root / "l").symlink_to(self.outside, target_is_directory=True)
        for make in (False, True):
            with self.assertRaises(OSError):
                bm.open_dir(self.b.root, ["l", "sub"], make=make)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_a_linked_middle_level_is_refused_and_nothing_is_made_through_it(self):
        (self.b.root / "a").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            bm.open_dir(self.b.root, ["a", "b", "c"], make=True)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_a_file_in_place_of_a_folder_is_refused(self):
        self.b.w("f", "x\n")
        with self.assertRaises(OSError):
            bm.open_dir(self.b.root, ["f", "g"], make=True)

    def test_no_descriptor_leaks_on_failure(self):
        before = open_fds()
        for _ in range(20):
            with self.assertRaises(OSError):
                bm.open_dir(self.b.root, ["a", "missing"])
        self.assertLessEqual(open_fds(), before + 1)


class OpenNofollowTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_reads_a_nested_file(self):
        self.b.w("a/b/f.md", "hello\n")
        fd = bm.open_nofollow(self.b.root, ["a", "b", "f.md"], os.O_RDONLY)
        try:
            self.assertEqual(os.read(fd, 100), b"hello\n")
        finally:
            os.close(fd)

    def test_a_linked_file_is_refused(self):
        (self.outside / "v").write_text("x", encoding="utf-8")
        (self.b.root / "l").symlink_to(self.outside / "v")
        with self.assertRaises(OSError):
            bm.open_nofollow(self.b.root, ["l"], os.O_RDONLY)

    def test_a_linked_folder_is_refused(self):
        (self.outside / "v").write_text("x", encoding="utf-8")
        (self.b.root / "d").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            bm.open_nofollow(self.b.root, ["d", "v"], os.O_RDONLY)

    def test_a_fifo_opens_at_once_for_reading(self):
        fifo = self.b.root / "p"
        os.mkfifo(fifo)
        box = {}

        def run():
            box["fd"] = bm.open_nofollow(self.b.root, ["p"], os.O_RDONLY)

        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(5)
        if t.is_alive():
            os.close(os.open(fifo, os.O_WRONLY))
            t.join(5)
            self.fail("open_nofollow waited on a FIFO")
        os.close(box["fd"])

    def test_creates_with_mode_644_by_default(self):
        old = os.umask(0)
        try:
            fd = bm.open_nofollow(self.b.root, ["dflt.md"], os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        finally:
            os.umask(old)
        os.close(fd)
        self.assertEqual(stat.S_IMODE((self.b.root / "dflt.md").stat().st_mode), 0o644)

    def test_creates_with_the_given_mode(self):
        old = os.umask(0)
        try:
            fd = bm.open_nofollow(self.b.root, ["new.md"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        finally:
            os.umask(old)
        os.close(fd)
        self.assertEqual(stat.S_IMODE((self.b.root / "new.md").stat().st_mode), 0o600)


class UnwritableTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_a_missing_file_in_a_missing_folder_is_skipped_and_not_made(self):
        self.assertEqual(bm._unwritable(self.b.root, ["no/such/dir/f.md"]), [])
        self.assertFalse((self.b.root / "no").exists())

    def test_a_hard_linked_target_is_unwritable(self):
        self.b.w("projects/p.md", "x\n")
        os.link(self.b.root / "projects/p.md", self.outside / "twin")
        self.assertEqual(bm._unwritable(self.b.root, ["projects/p.md"]), [str(self.b.root / "projects/p.md")])

    def test_a_fifo_target_is_unwritable_and_never_waited_on(self):
        (self.b.root / "projects").mkdir()
        fifo = self.b.root / "projects/p.md"
        os.mkfifo(fifo)
        box = {}
        t = threading.Thread(target=lambda: box.update(r=bm._unwritable(self.b.root, ["projects/p.md"])), daemon=True)
        t.start()
        t.join(5)
        if t.is_alive():
            os.close(os.open(fifo, os.O_RDONLY | os.O_NONBLOCK))
            t.join(5)
            self.fail("the probe waited on a FIFO")
        self.assertEqual(box["r"], [str(fifo)])

    def test_a_folder_target_is_unwritable(self):
        (self.b.root / "projects/p.md").mkdir(parents=True)
        self.assertEqual(bm._unwritable(self.b.root, ["projects/p.md"]), [str(self.b.root / "projects/p.md")])

    def test_a_linked_folder_on_the_way_is_unwritable(self):
        (self.outside / "p.md").write_text("x", encoding="utf-8")
        (self.b.root / "projects").symlink_to(self.outside, target_is_directory=True)
        self.assertEqual(bm._unwritable(self.b.root, ["projects/p.md"]), [str(self.b.root / "projects/p.md")])

    def test_only_the_bad_ones_are_listed_in_order(self):
        self.b.w("projects/ok.md", "x\n")
        (self.b.root / "projects/ln.md").symlink_to(self.outside / "zz")
        (self.b.root / "projects/dir.md").mkdir()
        bad = bm._unwritable(self.b.root, ["projects/ok.md", "projects/gone.md", "projects/ln.md", "projects/dir.md"])
        self.assertEqual(bad, [str(self.b.root / "projects/ln.md"), str(self.b.root / "projects/dir.md")])

    def test_the_content_is_never_changed(self):
        self.b.w("projects/p.md", "keep\n")
        bm._unwritable(self.b.root, ["projects/p.md"])
        self.assertEqual((self.b.root / "projects/p.md").read_text(encoding="utf-8"), "keep\n")

    def test_no_descriptor_leaks(self):
        self.b.w("projects/p.md", "x\n")
        before = open_fds()
        for _ in range(20):
            bm._unwritable(self.b.root, ["projects/p.md"])
        self.assertLessEqual(open_fds(), before + 1)


class RenameNofollowTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_moves_a_file_between_folders(self):
        self.b.w("a/f.md", "x\n")
        (self.b.root / "b/c").mkdir(parents=True)
        bm._rename_nofollow(self.b.root, "a/f.md", "b/c/g.md")
        self.assertFalse((self.b.root / "a/f.md").exists())
        self.assertEqual((self.b.root / "b/c/g.md").read_text(encoding="utf-8"), "x\n")

    def test_moves_a_folder_to_a_top_level_name(self):
        self.b.w("a/f.md", "x\n")
        bm._rename_nofollow(self.b.root, "a", "z")
        self.assertEqual((self.b.root / "z/f.md").read_text(encoding="utf-8"), "x\n")
        self.assertFalse((self.b.root / "a").exists())

    def test_a_link_source_is_refused_and_stays(self):
        (self.outside / "v").write_text("secret", encoding="utf-8")
        (self.b.root / "a").mkdir()
        (self.b.root / "a/l").symlink_to(self.outside / "v")
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a/l", "a/m")
        self.assertTrue((self.b.root / "a/l").is_symlink())
        self.assertFalse(os.path.lexists(self.b.root / "a/m"))

    def test_a_link_to_a_folder_as_source_is_refused(self):
        (self.b.root / "ln").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "ln", "moved")
        self.assertTrue((self.b.root / "ln").is_symlink())
        self.assertFalse(os.path.lexists(self.b.root / "moved"))

    def test_an_existing_target_file_is_refused_and_both_stay(self):
        self.b.w("a/f.md", "src\n")
        self.b.w("a/g.md", "dst\n")
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a/f.md", "a/g.md")
        self.assertEqual((self.b.root / "a/f.md").read_text(encoding="utf-8"), "src\n")
        self.assertEqual((self.b.root / "a/g.md").read_text(encoding="utf-8"), "dst\n")

    def test_an_existing_empty_target_folder_is_refused(self):
        # a plain os.rename would replace an empty folder silently
        self.b.w("a/f.md", "x\n")
        (self.b.root / "e").mkdir()
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a", "e")
        self.assertTrue((self.b.root / "a/f.md").is_file())

    def test_a_dangling_link_as_target_counts_as_existing(self):
        self.b.w("a/f.md", "x\n")
        (self.b.root / "d").symlink_to(self.outside / "nowhere")
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a/f.md", "d")
        self.assertTrue((self.b.root / "a/f.md").is_file())

    def test_a_linked_source_folder_is_never_followed(self):
        (self.outside / "f.md").write_text("secret", encoding="utf-8")
        (self.b.root / "a").symlink_to(self.outside, target_is_directory=True)
        (self.b.root / "b").mkdir()
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a/f.md", "b/f.md")
        self.assertTrue((self.outside / "f.md").is_file())
        self.assertFalse((self.b.root / "b/f.md").exists())

    def test_a_linked_target_folder_is_never_followed(self):
        self.b.w("a/f.md", "x\n")
        (self.b.root / "b").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a/f.md", "b/f.md")
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertTrue((self.b.root / "a/f.md").is_file())

    def test_a_missing_source_is_an_error(self):
        (self.b.root / "b").mkdir()
        with self.assertRaises(OSError):
            bm._rename_nofollow(self.b.root, "a/f.md", "b/f.md")

    def test_no_descriptor_leaks(self):
        self.b.w("a/f.md", "x\n")
        before = open_fds()
        for _ in range(20):
            with self.assertRaises(OSError):
                bm._rename_nofollow(self.b.root, "a/missing", "a/other")
        self.assertLessEqual(open_fds(), before + 1)


class MoveRefusalsTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_a_link_source_is_refused_and_nothing_moves(self):
        (self.outside / "v.md").write_text("secret\n", encoding="utf-8")
        (self.b.root / "projects").mkdir()
        (self.b.root / "projects/l.md").symlink_to(self.outside / "v.md")
        res = bm.move(self.b.root, "projects/l.md", "projects/m.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertTrue((self.b.root / "projects/l.md").is_symlink())
        self.assertFalse(os.path.lexists(self.b.root / "projects/m.md"))
        self.assertFalse((self.b.root / ".brain/moves.md").exists())

    def test_an_existing_target_is_refused_and_nothing_moves(self):
        self.b.w("projects/a.md", "src\n")
        self.b.w("projects/b.md", "dst\n")
        res = bm.move(self.b.root, "projects/a.md", "projects/b.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual((self.b.root / "projects/a.md").read_text(encoding="utf-8"), "src\n")
        self.assertEqual((self.b.root / "projects/b.md").read_text(encoding="utf-8"), "dst\n")
        self.assertFalse((self.b.root / ".brain/moves.md").exists())

    def test_a_target_folder_under_a_link_is_refused(self):
        self.b.w("projects/a.md", "src\n")
        (self.b.root / "projects/dd").symlink_to(self.outside, target_is_directory=True)
        res = bm.move(self.b.root, "projects/a.md", "projects/dd/a.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertTrue((self.b.root / "projects/a.md").is_file())

    def test_missing_target_folders_are_made_for_real(self):
        self.b.w("projects/a.md", "src\n")
        res = bm.move(self.b.root, "projects/a.md", "projects/x/y/z/a.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.b.root / "projects/x/y/z/a.md").read_text(encoding="utf-8"), "src\n")

    def test_a_target_under_a_file_is_refused_with_nothing_moved(self):
        self.b.w("projects/a.md", "src\n")
        self.b.w("projects/b.md", "dst\n")
        res = bm.move(self.b.root, "projects/a.md", "projects/b.md/c.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertIn("nothing moved", res["error"])
        self.assertTrue((self.b.root / "projects/a.md").is_file())

    def test_dry_run_creates_nothing(self):
        self.b.w("projects/a.md", "src\n")
        res = bm.move(self.b.root, "projects/a.md", "projects/new/a.md", True, DAY)
        self.assertTrue(res["ok"], res)
        self.assertFalse((self.b.root / "projects/new").exists())
        self.assertTrue((self.b.root / "projects/a.md").is_file())


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.root = self.b.root

    def tearDown(self):
        self.b.close()

    def fail_git(self, word, code, err):
        real = bm._git

        def failing(root, *args, stdin=None):
            if word in args:
                return subprocess.CompletedProcess(args, code, "", err)
            return real(root, *args, stdin=stdin)

        bm._git = failing
        self.addCleanup(setattr, bm, "_git", real)

    def test_an_executable_keeps_its_mode_in_the_index(self):
        self.b.w("projects/a/run.sh", "#!/bin/sh\n")
        os.chmod(self.root / "projects/a/run.sh", 0o755)
        git(self.root, "add", "projects/a/run.sh")
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        entry = git(self.root, "ls-files", "-s")
        self.assertTrue(entry.startswith("100755 "), entry)
        self.assertTrue(entry.rstrip().endswith("projects/b/run.sh"), entry)

    def test_a_tracked_name_with_a_tab_moves(self):
        # -z records are "<mode> <oid> <stage>\t<path>": a tab inside the path belongs to the path
        self.b.w("projects/a/x\ty.md", "x\n")
        git(self.root, "add", "--", "projects/a/x\ty.md")
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(git(self.root, "ls-files", "-z").split("\0")[:-1], ["projects/b/x\ty.md"])
        self.assertTrue((self.root / "projects/b/x\ty.md").is_file())

    def test_a_read_only_file_inside_the_moved_folder_does_not_stop_the_move(self):
        # it is rewritten at its new path, so the probe at the old path says nothing about it
        if os.geteuid() == 0:
            self.skipTest("root ignores modes")
        self.b.w("projects/a/f.md", "see `projects/a`\n")
        os.chmod(self.root / "projects/a/f.md", 0o444)
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertTrue((self.root / "projects/b/f.md").is_file())
        self.assertFalse((self.root / "projects/a").exists())

    def test_a_tracked_symlink_inside_a_folder_keeps_its_mode(self):
        self.b.w("projects/a/f.md", "x\n")
        (self.root / "projects/a/ln").symlink_to("f.md")
        git(self.root, "add", "projects/a")
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        entries = git(self.root, "ls-files", "-s").splitlines()
        self.assertTrue(any(e.startswith("120000 ") and e.endswith("projects/b/ln") for e in entries), entries)
        self.assertTrue((self.root / "projects/b/ln").is_symlink())

    def test_a_single_tracked_file_moves_in_the_index(self):
        self.b.w("projects/f.md", "x\n")
        git(self.root, "add", "projects/f.md")
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(git(self.root, "ls-files", "projects").split(), ["projects/g.md"])

    def test_the_blob_is_the_staged_one_and_the_old_entry_is_gone(self):
        self.b.w("projects/f.md", "one\n")
        git(self.root, "add", "projects/f.md")
        oid = git(self.root, "rev-parse", ":projects/f.md").strip()
        self.b.w("projects/f.md", "worktree only\n")
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(git(self.root, "rev-parse", ":projects/g.md").strip(), oid)
        self.assertEqual(git(self.root, "ls-files", "projects/f.md"), "")

    def test_a_name_with_glob_characters_moves_only_itself(self):
        self.b.w("projects/a*.md", "star\n")
        self.b.w("projects/ab.md", "other\n")
        git(self.root, "add", "--", "projects/a*.md", "projects/ab.md")
        res = bm.move(self.root, "projects/a*.md", "projects/s.md", False, DAY)
        self.assertTrue(res["ok"], res)
        staged = git(self.root, "ls-files").split()
        self.assertIn("projects/s.md", staged)
        self.assertIn("projects/ab.md", staged)
        self.assertNotIn("projects/a*.md", staged)
        self.assertTrue((self.root / "projects/ab.md").is_file())

    def test_a_folder_move_does_not_take_a_prefix_sibling(self):
        self.b.w("projects/a/f.md", "1\n")
        self.b.w("projects/ab/g.md", "2\n")
        git(self.root, "add", "projects")
        res = bm.move(self.root, "projects/a", "projects/z", False, DAY)
        self.assertTrue(res["ok"], res)
        staged = git(self.root, "ls-files").split()
        self.assertIn("projects/z/f.md", staged)
        self.assertIn("projects/ab/g.md", staged)

    def test_an_untracked_move_leaves_the_index_alone(self):
        self.b.w("projects/other.md", "o\n")
        git(self.root, "add", "projects/other.md")
        self.b.w("projects/u.md", "u\n")
        res = bm.move(self.root, "projects/u.md", "projects/v.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(git(self.root, "ls-files").split(), ["projects/other.md"])

    def test_a_conflicted_entry_refuses_and_moves_nothing(self):
        self.b.w("projects/c.md", "base\n")
        blobs = [git(self.root, "hash-object", "-w", "--stdin", stdin=t).strip() for t in ("1\n", "2\n", "3\n")]
        info = "".join(f"100644 {oid} {n}\tprojects/c.md\n" for n, oid in enumerate(blobs, start=1))
        git(self.root, "update-index", "--index-info", stdin=info)
        before = git(self.root, "ls-files", "-s")
        res = bm.move(self.root, "projects/c.md", "projects/d.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertIn("nothing moved", res["error"])
        self.assertIn("conflict", res["error"])
        self.assertTrue((self.root / "projects/c.md").is_file())
        self.assertFalse((self.root / "projects/d.md").exists())
        self.assertEqual(git(self.root, "ls-files", "-s"), before)
        self.assertFalse((self.root / ".brain/moves.md").exists())

    def test_a_failed_index_update_undoes_the_rename(self):
        self.b.w("projects/a/f.md", "x\n")
        git(self.root, "add", "projects/a/f.md")
        before = git(self.root, "ls-files", "-s")
        self.fail_git("update-index", 1, "boom: index busy\n")
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(res["error"], "git mv failed, nothing moved: boom: index busy")
        self.assertEqual((self.root / "projects/a/f.md").read_text(encoding="utf-8"), "x\n")
        self.assertFalse((self.root / "projects/b").exists())
        self.assertEqual(git(self.root, "ls-files", "-s"), before)
        self.assertFalse((self.root / ".brain/moves.md").exists())

    def test_a_failed_index_update_without_a_message_still_refuses(self):
        self.b.w("projects/f.md", "x\n")
        git(self.root, "add", "projects/f.md")
        self.fail_git("update-index", 3, "")
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(res["error"], "git mv failed, nothing moved: exit 3")
        self.assertTrue((self.root / "projects/f.md").is_file())

    def test_a_failed_ls_files_refuses_before_anything_moves(self):
        self.b.w("projects/f.md", "x\n")
        git(self.root, "add", "projects/f.md")
        self.fail_git("ls-files", 128, "fatal: bad index\n")
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(res["error"], "git mv failed, nothing moved: fatal: bad index")
        self.assertTrue((self.root / "projects/f.md").is_file())
        self.assertFalse((self.root / "projects/g.md").exists())

    def test_a_failed_ls_files_without_a_message_reports_the_exit_code(self):
        self.b.w("projects/f.md", "x\n")
        git(self.root, "add", "projects/f.md")
        self.fail_git("ls-files", 5, "")
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertEqual(res["error"], "git mv failed, nothing moved: exit 5")

    def test_if_the_rename_cannot_be_undone_the_error_says_where_the_file_is(self):
        self.b.w("projects/f.md", "x\n")
        git(self.root, "add", "projects/f.md")
        self.fail_git("update-index", 1, "boom\n")
        real_rn = bm._rename_nofollow
        calls = []

        def rename(root, src, dst):
            calls.append((src, dst))
            if len(calls) == 2:
                raise OSError(5, "no way back")
            return real_rn(root, src, dst)

        bm._rename_nofollow = rename
        self.addCleanup(setattr, bm, "_rename_nofollow", real_rn)
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(calls, [("projects/f.md", "projects/g.md"), ("projects/g.md", "projects/f.md")])
        self.assertEqual(res["error"], "git mv failed after the rename, and projects/g.md could not go back "
                                       "to projects/f.md (no way back): boom")

    def test_a_rename_refused_at_the_last_moment_reports_nothing_moved(self):
        self.b.w("projects/f.md", "x\n")
        git(self.root, "add", "projects/f.md")
        real = bm._rename_nofollow

        def refusing(root, src, dst):
            raise OSError(13, "swapped")

        bm._rename_nofollow = refusing
        self.addCleanup(setattr, bm, "_rename_nofollow", real)
        res = bm.move(self.root, "projects/f.md", "projects/g.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(res["error"], "projects/f.md → projects/g.md: swapped, nothing moved")
        self.assertIn("projects/f.md", git(self.root, "ls-files"))

    def test_a_target_folder_that_cannot_be_opened_reports_nothing_moved(self):
        self.b.w("projects/f.md", "x\n")
        real = bm.open_dir

        def refusing(base, parts, make=False):
            if not make:
                return real(base, parts, make)
            raise OSError(13, "denied")

        bm.open_dir = refusing
        self.addCleanup(setattr, bm, "open_dir", real)
        res = bm.move(self.root, "projects/f.md", "projects/n/g.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertEqual(res["error"], "projects/n/g.md: denied, nothing moved")

    def test_tracked_and_untracked_files_in_a_moved_folder_only_the_tracked_in_the_index(self):
        self.b.w("projects/a/t.md", "t\n")
        self.b.w("projects/a/u.md", "u\n")
        git(self.root, "add", "projects/a/t.md")
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(git(self.root, "ls-files").split(), ["projects/b/t.md"])

    def test_a_references_file_outside_the_moved_folder_is_still_rewritten(self):
        self.b.w("projects/a/f.md", "x\n")
        self.b.w("projects/notes.md", "see `projects/a/f.md`\n")
        res = bm.move(self.root, "projects/a", "projects/b", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertIn("projects/b/f.md", (self.root / "projects/notes.md").read_text(encoding="utf-8"))

    def test_a_read_only_referencing_file_stops_a_move_and_is_named(self):
        # the probe covers files that will be rewritten, not only the logs
        self.b.w("projects/notes.md", "see `projects/q.md`\n")
        self.b.w("projects/q.md", "q\n")
        os.chmod(self.root / "projects/notes.md", 0o444)
        try:
            res = bm.move(self.root, "projects/q.md", "projects/r.md", False, DAY)
        finally:
            os.chmod(self.root / "projects/notes.md", 0o644)
        if os.geteuid() != 0:
            self.assertFalse(res["ok"], res)
            self.assertIn("projects/notes.md", res["error"])
            self.assertTrue((self.root / "projects/q.md").is_file())


class MovesLogTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def test_a_missing_log_starts_with_the_default_head(self):
        self.b.w("projects/u.md", "u\n")
        res = bm.move(self.b.root, "projects/u.md", "projects/w.md", False, DAY)
        self.assertTrue(res["ok"], res)
        text = (self.b.root / bm.MOVES_LOG).read_text(encoding="utf-8")
        self.assertEqual(text, bm.MOVES_HEAD.rstrip("\n") + "\n- 2026-12-07 — projects/u.md → projects/w.md\n")

    def test_an_existing_log_gains_one_line_at_the_end(self):
        self.b.w(bm.MOVES_LOG, "# Moves\n\n- 2026-01-01 — a → b\n")
        self.b.w("projects/u.md", "u\n")
        bm.move(self.b.root, "projects/u.md", "projects/w.md", False, DAY)
        text = (self.b.root / bm.MOVES_LOG).read_text(encoding="utf-8")
        self.assertEqual(text, "# Moves\n\n- 2026-01-01 — a → b\n- 2026-12-07 — projects/u.md → projects/w.md\n")

    def test_a_wiki_move_without_a_wiki_log_works_and_makes_none(self):
        self.b.w("wiki/p/a.md", "a\n")
        res = bm.move(self.b.root, "wiki/p/a.md", "wiki/q/a.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertFalse((self.b.root / "wiki/log.md").exists())

    def test_a_wiki_move_appends_to_an_existing_wiki_log(self):
        self.b.w("wiki/log.md", "# Wiki log\n")
        self.b.w("wiki/p/a.md", "a\n")
        res = bm.move(self.b.root, "wiki/p/a.md", "wiki/q/a.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.b.root / "wiki/log.md").read_text(encoding="utf-8"),
                         "# Wiki log\n\n## [2026-12-07] page-move | wiki/p/a.md → wiki/q/a.md\n")

    def test_a_read_only_wiki_log_does_not_stop_a_move_outside_the_wiki(self):
        self.b.w("wiki/log.md", "# Wiki log\n")
        self.b.w("projects/a.md", "a\n")
        os.chmod(self.b.root / "wiki/log.md", 0o444)
        try:
            res = bm.move(self.b.root, "projects/a.md", "projects/b.md", False, DAY)
        finally:
            os.chmod(self.b.root / "wiki/log.md", 0o644)
        self.assertTrue(res["ok"], res)

    def test_a_read_only_wiki_log_stops_a_wiki_move(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores modes")
        self.b.w("wiki/log.md", "# Wiki log\n")
        self.b.w("wiki/p/a.md", "a\n")
        os.chmod(self.b.root / "wiki/log.md", 0o444)
        try:
            res = bm.move(self.b.root, "wiki/p/a.md", "wiki/q/a.md", False, DAY)
        finally:
            os.chmod(self.b.root / "wiki/log.md", 0o644)
        self.assertFalse(res["ok"], res)
        self.assertTrue((self.b.root / "wiki/p/a.md").is_file())

    def test_a_hard_linked_moves_log_stops_the_move(self):
        self.b.w(bm.MOVES_LOG, "# Moves\n")
        outside = Path(tempfile.mkdtemp())
        try:
            os.link(self.b.root / bm.MOVES_LOG, outside / "twin")
            self.b.w("projects/u.md", "u\n")
            res = bm.move(self.b.root, "projects/u.md", "projects/w.md", False, DAY)
            self.assertFalse(res["ok"], res)
            self.assertTrue((self.b.root / "projects/u.md").is_file())
            self.assertEqual((outside / "twin").read_text(encoding="utf-8"), "# Moves\n")
        finally:
            shutil.rmtree(outside)


class ReorganiseReadsExtraTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.outside = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.outside)
        self.b.close()

    def test_a_missing_page_is_skipped(self):
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/none.md", "wiki/x.txt"]), {})
        self.assertEqual(ro.page_links(self.b.root, "wiki/none.md", {}), set())

    def test_a_hard_linked_page_is_skipped(self):
        self.b.w("wiki/h.md", "---\nid: h1\n---\n[c](c.md)\n")
        os.link(self.b.root / "wiki/h.md", self.outside / "twin.md")
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/h.md"]), {})
        self.assertEqual(ro.page_links(self.b.root, "wiki/h.md", {}), set())

    def test_a_page_under_a_linked_folder_is_skipped(self):
        (self.outside / "p.md").write_text("---\nid: s\n---\n[c](c.md)\n", encoding="utf-8")
        (self.b.root / "wiki").symlink_to(self.outside, target_is_directory=True)
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/p.md"]), {})
        self.assertEqual(ro.page_links(self.b.root, "wiki/p.md", {}), set())

    def test_a_plain_page_is_read_after_a_skipped_one(self):
        self.b.w("wiki/p.md", "---\nid: p1\n---\nx\n")
        (self.b.root / "wiki/l.md").symlink_to(self.b.root / "wiki/p.md")
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/l.md", "wiki/p.md"]), {"p1": "wiki/p.md"})

    def test_only_the_first_2000_characters_are_searched_for_the_id(self):
        # "---\nid: " is 8 characters; the value's last character is the 2001st of the page
        self.b.w("wiki/long.md", "---\nid: " + "a" * 1993 + "\n---\nbody\n")
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/long.md"]), {"a" * 1992: "wiki/long.md"})

    def test_a_non_utf8_page_is_skipped(self):
        (self.b.root / "wiki").mkdir()
        (self.b.root / "wiki/bad.md").write_bytes(b"---\nid: b\n---\n\xff\xfe\n")
        self.assertEqual(ro.page_ids(self.b.root, ["wiki/bad.md"]), {})
        self.assertEqual(ro.page_links(self.b.root, "wiki/bad.md", {}), set())

    def test_read_plain_returns_text_or_none(self):
        self.b.w("wiki/p.md", "hi\n")
        self.assertEqual(ro._read_plain(bm, self.b.root, "wiki/p.md"), "hi\n")
        self.assertIsNone(ro._read_plain(bm, self.b.root, "wiki/none.md"))
        (self.b.root / "wiki/l.md").symlink_to(self.b.root / "wiki/p.md")
        self.assertIsNone(ro._read_plain(bm, self.b.root, "wiki/l.md"))
        (self.b.root / "wiki/bad.md").write_bytes(b"\xff\xfe")
        self.assertIsNone(ro._read_plain(bm, self.b.root, "wiki/bad.md"))

    def test_apply_never_reads_or_writes_a_linked_index(self):
        secret = self.outside / "idx.md"
        secret.write_text("# Wiki index\n", encoding="utf-8")
        (self.b.root / "wiki").mkdir()
        (self.b.root / "wiki/index.md").symlink_to(secret)
        res = ro.apply(self.b.root, {"moves": [], "names": {"x": "y"}, "logs": {}}, DAY, False)
        self.assertFalse(res["index"])
        self.assertEqual(secret.read_text(encoding="utf-8"), "# Wiki index\n")
        self.assertTrue((self.b.root / "wiki/index.md").is_symlink())

    def test_apply_never_follows_a_linked_wiki_log(self):
        self.b.w("wiki/index.md", "# Wiki index\n")
        secret = self.outside / "log.md"
        secret.write_text("# Wiki log\n", encoding="utf-8")
        (self.b.root / "wiki/log.md").symlink_to(secret)
        self.b.w("projects/old/log.md", "# Log\n\n## [2026-11-01] a | b\n")
        res = ro.apply(self.b.root, {"moves": [], "names": {}, "logs": {"old": "projects/old/log.md"}}, DAY, False)
        self.assertFalse(res["log"])
        self.assertEqual(secret.read_text(encoding="utf-8"), "# Wiki log\n")

    def test_apply_skips_a_linked_source_log_and_a_missing_one(self):
        self.b.w("wiki/index.md", "# Wiki index\n")
        self.b.w("wiki/log.md", "# Wiki log\n")
        (self.outside / "s.md").write_text("# Log\n\n## [2026-11-01] leaked | leaked\n", encoding="utf-8")
        (self.b.root / "projects").mkdir()
        (self.b.root / "projects/l.md").symlink_to(self.outside / "s.md")
        res = ro.apply(self.b.root, {"moves": [], "names": {},
                                     "logs": {"a": "projects/l.md", "b": "projects/none.md"}}, DAY, False)
        self.assertFalse(res["log"])
        self.assertNotIn("leaked", (self.b.root / "wiki/log.md").read_text(encoding="utf-8"))

    def test_apply_merges_a_plain_source_log_into_the_wiki_log(self):
        self.b.w("wiki/index.md", "# Wiki index\n")
        self.b.w("wiki/log.md", "# Wiki log\n\n## [2026-12-01] x | y\n")
        self.b.w("projects/old/log.md", "# Log\n\n## [2026-11-01] a | b\n")
        res = ro.apply(self.b.root, {"moves": [], "names": {}, "logs": {"old": "projects/old/log.md"}}, DAY, False)
        self.assertTrue(res["log"], res)
        self.assertIn("2026-11-01", (self.b.root / "wiki/log.md").read_text(encoding="utf-8"))

    def test_apply_without_a_wiki_log_does_nothing_for_the_log(self):
        self.b.w("wiki/index.md", "# Wiki index\n")
        self.b.w("projects/old/log.md", "# Log\n\n## [2026-11-01] a | b\n")
        res = ro.apply(self.b.root, {"moves": [], "names": {}, "logs": {"old": "projects/old/log.md"}}, DAY, False)
        self.assertFalse(res["log"])
        self.assertFalse((self.b.root / "wiki/log.md").exists())


if __name__ == "__main__":
    unittest.main()
