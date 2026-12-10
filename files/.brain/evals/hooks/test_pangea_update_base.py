"""refs/pangea/base and history_base, edge cases (Pangea 0.3.67, mutation audit, from the requirement).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_pangea_update_base.py -v
"""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402
from test_pangea_update import DOC_V1, GIT_ENV, OWNER, PangeaBase, git, pu  # noqa: E402

sha = pu.sha


def tree_names(repo, ref):
    return sorted(git(repo, "ls-tree", "-r", "--name-only", ref).split())


class ExtraRecordBaseTest(PangeaBase):
    def make_repo(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        git(d, "init", "-q")
        (d / "f.txt").write_bytes(b"old\n")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "one")
        (d / "f.txt").write_bytes(b"new\n")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "two")
        return d

    def test_failure_and_empty_input_return_exactly_false(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        env = {**GIT_ENV, "GIT_CEILING_DIRECTORIES": str(self.tmp)}
        self.assertIs(pu.record_base(d, {}, "m", env), False)
        self.assertIs(pu.record_base(d, {"f.txt": b"x\n"}, "m", env), False)  # not a repository

    def test_record_base_returns_exactly_true(self):
        self.assertIs(pu.record_base(self.make_repo(), {"f.txt": b"x\n"}, "m", GIT_ENV), True)

    def test_the_given_env_is_used_not_the_process_one(self):
        d = self.make_repo()
        elsewhere = Path(tempfile.mkdtemp(dir=self.tmp))  # a folder that is not a repository
        env = {**GIT_ENV, "GIT_DIR": str(d / ".git")}
        self.assertTrue(pu.record_base(elsewhere, {"g.txt": b"g\n"}, "m", env))
        self.assertEqual(tree_names(d, pu.BASE_REF), ["g.txt"])

    def test_a_blob_missing_from_the_repository_is_skipped_never_raises(self):
        d = self.make_repo()
        oid = git(d, "rev-parse", "HEAD~1:f.txt").strip()
        p = d / ".git/objects" / oid[:2] / oid[2:]
        os.chmod(p, stat.S_IWUSR | stat.S_IRUSR)
        p.unlink()
        self.assertIsNone(pu.history_base(d, "f.txt", sha(b"old\n"), GIT_ENV))
        self.assertEqual(pu.history_base(d, "f.txt", sha(b"new\n"), GIT_ENV), b"new\n")

    def test_a_deleted_file_in_history_does_not_hide_older_texts(self):
        d = self.make_repo()
        git(d, "rm", "-q", "f.txt")
        git(d, "commit", "-q", "-m", "gone")
        self.assertEqual(pu.history_base(d, "f.txt", sha(b"old\n"), GIT_ENV), b"old\n")


class ExtraTempCleanupTest(PangeaBase):
    def test_record_base_leaves_no_temp_folder_behind(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        git(d, "init", "-q")
        scratch = Path(tempfile.mkdtemp(dir=self.tmp))
        old = tempfile.tempdir
        tempfile.tempdir = str(scratch)
        try:
            self.assertTrue(pu.record_base(d, {"f.txt": b"x\n"}, "m", GIT_ENV))
        finally:
            tempfile.tempdir = old
        self.assertEqual(list(scratch.iterdir()), [])


class ExtraUnrecoverableBaseTest(PangeaBase):
    def test_a_file_with_no_recoverable_base_does_not_stop_the_others_being_kept(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        git(self.brain, "add", "-A")
        git(self.brain, "commit", "-q", "--amend", "-m", "install")  # no commit holds the release text of doc.md
        git(self.repo, "tag", "-d", "v1.0.0")
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n"),
                               "owner.md": f"owner: {OWNER}\nnew line\n", "zzz.md": "last\n"})
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["conflicts"], ["doc.md"], r)
        kept = tree_names(self.brain, pu.BASE_REF)
        self.assertNotIn("doc.md", kept)  # no text the lock vouches for exists
        self.assertIn("owner.md", kept)
        self.assertIn("zzz.md", kept)


class ExtraBaseRefContentTest(PangeaBase):
    def test_update_keeps_the_non_seed_lock_files_only(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(tree_names(self.brain, pu.BASE_REF),
                         sorted(f for f in self.lock()["files"] if not f.startswith("journal/")))
        self.assertEqual(git(self.brain, "show", f"{pu.BASE_REF}:.claude/hooks/a.py"), "x = 2\n")


class ExtraConnectBaseTest(PangeaBase):
    pre_pangea, connect = tpu.PangeaConnectTest.pre_pangea, tpu.PangeaConnectTest.connect

    def test_connect_keeps_present_non_seed_release_texts(self):
        self.pre_pangea()
        r = self.connect(delay_hours=0)
        self.assertEqual(r["result"], "connected", r)
        # old.md was dropped by the owner (absent, no lock row); journal/index.md is a seed
        self.assertEqual(tree_names(self.brain, pu.BASE_REF),
                         sorted([".brain/evals/hooks/test_k.py", ".claude/hooks/a.py", "doc.md", "owner.md"]))
        self.assertEqual(git(self.brain, "show", f"{pu.BASE_REF}:doc.md"), DOC_V1)  # release text, not the edit
        self.assertEqual(git(self.brain, "show", f"{pu.BASE_REF}:owner.md"), "owner: Tester\n")


if __name__ == "__main__":
    unittest.main()
