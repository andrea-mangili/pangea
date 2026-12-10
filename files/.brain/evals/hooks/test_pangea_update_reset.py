"""The Pangea repository's history is reset (Pangea 0.3.65, before going public): main becomes
one orphan commit and every old release tag is deleted on the remote. A brain already connected
keeps its daily update: its bare copy drops the deleted tags from refs/tags but keeps a copy under
refs/pangea-kept/ (Pangea 0.3.68 R1), read only as a merge base, and takes the new signed tag although its commit shares no history with the old ones, and updates untouched
kernel files. A file the owner changed is still 3-way merged: with its base release's tag gone
(a cache that never had it), the base is the file's own text in the brain's git history whose sha256 is the one the kernel
lock records (Pangea 0.3.67); with no such text, it is kept and listed as a conflict.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_pangea_update_reset.py -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402
from test_pangea_update import DOC_V1, GIT_ENV, PangeaBase, git, pu  # noqa: E402

sha = pu.sha


def forget_tags(brain, *tags):
    """Remove release tags from the brain's cache, live and kept, so only the history can be the base."""
    bare = brain / pu.RUNTIME / "repo.git"
    for t in tags:
        for ref in (f"refs/tags/{t}", pu.KEPT_REFS + t):
            git(bare, "update-ref", "-d", ref)


class HistoryResetTest(PangeaBase):
    def connected_brain_with_an_owner_edit(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.assertEqual(self.update(force=True)["result"], "up-to-date")  # the bare copy now exists
        bare = self.brain / pu.RUNTIME / "repo.git"
        self.assertIn("v1.0.0", git(bare, "tag", "-l"))
        return bare

    def drop_cached_tag(self, *tags):
        """A cache without the base tag (the remote deleted it before this brain kept it)."""
        forget_tags(self.brain, *(tags or ("v1.0.0",)))

    def reset_history(self):
        """The remote as the publish leaves it: an orphan main, no old tag."""
        git(self.repo, "checkout", "-q", "--orphan", "fresh")
        git(self.repo, "tag", "-d", "v1.0.0")

    def finish_reset(self):
        git(self.repo, "branch", "-D", "main")
        git(self.repo, "branch", "-m", "fresh", "main")
        git(self.repo, "reflog", "expire", "--expire=now", "--all")
        git(self.repo, "gc", "-q", "--prune=now")

    def new_release(self):
        files = {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n"),
                 ".claude/hooks/a.py": "x = 2\n"}
        self.release("1.0.1", files)
        self.finish_reset()

    def test_update_after_reset_applies_and_keeps_the_owner_edit(self):
        bare = self.connected_brain_with_an_owner_edit()
        self.reset_history()
        self.new_release()
        self.assertEqual(git(self.repo, "rev-list", "--count", "main").strip(), "1")
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(self.lock()["version"], "1.0.1")
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        self.assertEqual(r["conflicts"], [], r)
        self.assertEqual(r["merged"], ["doc.md"], r)  # base from the kept copy of the deleted tag
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))
        self.assertEqual(git(bare, "tag", "-l").split(), ["v1.0.1"])  # the deleted tag is gone here too
        self.assertTrue(pu.tag_oid(bare, "v1.0.0", tpu.GIT_ENV, kept=True))  # kept as a merge base (R1)

    def test_update_after_reset_without_a_kept_tag_merges_from_history(self):
        """A cache that never had the base tag (fresh clone, cloud session): the brain's history is the base."""
        self.connected_brain_with_an_owner_edit()
        self.reset_history()
        self.drop_cached_tag()
        self.new_release()
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))

    def test_history_base_needs_the_hash_the_lock_records(self):
        """A text in the history that the lock does not vouch for is never used as a base."""
        self.connected_brain_with_an_owner_edit()
        lock = self.lock()
        lock["files"]["doc.md"] = "0" * 64
        (self.brain / ".brain/kernel-lock.json").write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
        self.commit_brain("lock edited")
        self.reset_history()
        self.drop_cached_tag()
        self.new_release()
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["conflicts"], ["doc.md"], r)
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertNotIn("line 10 (kernel)", self.text("doc.md"))

    def test_history_base_from_an_older_commit(self):
        """The base text is found even when later commits changed the file again."""
        self.connected_brain_with_an_owner_edit()
        (self.brain / "doc.md").write_text(self.text("doc.md").replace("line 3\n", "line 3 (mine too)\n"),
                                           encoding="utf-8")
        self.commit_brain("second owner edit")
        self.reset_history()
        self.drop_cached_tag()
        self.new_release()
        r = self.update(force=True)
        self.assertEqual(r["merged"], ["doc.md"], r)
        doc = self.text("doc.md")
        for line in ("line 1 (mine)", "line 3 (mine too)", "line 10 (kernel)"):
            self.assertIn(line, doc)

    def test_base_tag_republished_on_an_orphan_commit_merges_again(self):
        self.connected_brain_with_an_owner_edit()
        self.reset_history()
        self.release("1.0.0", self.v1)  # same tree, new orphan commit, new signed tag
        git(self.repo, "checkout", "-q", "--orphan", "fresh2")
        self.new_release_after_base()
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))

    def new_release_after_base(self):
        files = {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n"),
                 ".claude/hooks/a.py": "x = 2\n"}
        self.release("1.0.1", files)
        git(self.repo, "branch", "-D", "main", "fresh")
        git(self.repo, "branch", "-m", "fresh2", "main")
        git(self.repo, "gc", "-q", "--prune=now")

    def test_unsigned_tag_after_reset_is_still_refused(self):
        self.connected_brain_with_an_owner_edit()
        self.reset_history()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"}, key=None)
        self.finish_reset()
        r = self.update(force=True)
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")


class HistoryBaseTest(PangeaBase):
    """history_base and record_base on their own (mutation audit, from the requirement)."""

    def repo_with_history(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        git(d, "init", "-q")
        (d / "f.txt").write_bytes(b"old\n")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "one")
        (d / "f.txt").write_bytes(b"new\n")
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "two")
        return d

    def test_returns_the_text_whose_hash_matches(self):
        d = self.repo_with_history()
        self.assertEqual(pu.history_base(d, "f.txt", sha(b"old\n"), GIT_ENV), b"old\n")
        self.assertEqual(pu.history_base(d, "f.txt", sha(b"new\n"), GIT_ENV), b"new\n")

    def test_no_text_with_that_hash_is_none(self):
        d = self.repo_with_history()
        self.assertIsNone(pu.history_base(d, "f.txt", sha(b"never committed\n"), GIT_ENV))
        self.assertIsNone(pu.history_base(d, "missing.txt", sha(b"old\n"), GIT_ENV))

    def test_empty_or_missing_lock_hash_is_none(self):
        d = self.repo_with_history()
        self.assertIsNone(pu.history_base(d, "f.txt", "", GIT_ENV))
        self.assertIsNone(pu.history_base(d, "f.txt", None, GIT_ENV))

    def test_never_raises_outside_a_git_repository(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        env = {**GIT_ENV, "GIT_CEILING_DIRECTORIES": str(self.tmp)}
        self.assertIsNone(pu.history_base(d, "f.txt", sha(b"old\n"), env))
        self.assertIsNone(pu.history_base(d / "nowhere", "f.txt", sha(b"old\n"), env))
        self.assertFalse(pu.record_base(d / "nowhere", {"f.txt": b"x\n"}, "m", env))

    def test_record_base_keeps_texts_off_the_branches_and_history_base_finds_them(self):
        d = self.repo_with_history()
        head = git(d, "rev-parse", "HEAD")
        self.assertTrue(pu.record_base(d, {"f.txt": b"kept\n", "a/b.md": b"deep\n"}, "Pangea 9", GIT_ENV))
        self.assertTrue(pu.record_base(d, {"f.txt": b"kept 2\n"}, "Pangea 10", GIT_ENV))
        self.assertEqual(git(d, "rev-parse", "HEAD"), head)  # the branch is untouched
        self.assertEqual(git(d, "status", "--porcelain"), "")
        self.assertEqual(git(d, "rev-list", "--count", pu.BASE_REF).strip(), "2")  # one chain
        self.assertEqual(git(d, "log", "-1", "--format=%an %s", pu.BASE_REF).strip(), "pangea-update Pangea 10")
        self.assertEqual(pu.history_base(d, "f.txt", sha(b"kept\n"), GIT_ENV), b"kept\n")
        self.assertEqual(pu.history_base(d, "a/b.md", sha(b"deep\n"), GIT_ENV), b"deep\n")
        self.assertIsNone(pu.history_base(d, "f.txt", sha(b"not kept\n"), GIT_ENV))
        self.assertFalse(pu.record_base(d, {}, "empty", GIT_ENV))


class MergedBeforeResetTest(PangeaBase):
    """Code review 0.3.67: a merged file's release text is never committed; the base ref keeps it."""
    connected_brain_with_an_owner_edit = HistoryResetTest.connected_brain_with_an_owner_edit
    reset_history, finish_reset = HistoryResetTest.reset_history, HistoryResetTest.finish_reset
    new_release, drop_cached_tag = HistoryResetTest.new_release, HistoryResetTest.drop_cached_tag

    def test_base_found_past_a_commit_where_the_file_was_deleted(self):
        self.connected_brain_with_an_owner_edit()
        (self.brain / "doc.md").unlink()
        self.commit_brain("owner deletes doc")
        (self.brain / "doc.md").write_text(
            DOC_V1.replace("line 1\n", "line 1 (mine)\n").replace("line 3\n", "line 3 (back)\n"),
            encoding="utf-8")
        self.commit_brain("owner restores doc with a change")
        self.reset_history()
        self.drop_cached_tag()
        self.new_release()
        r = self.update(force=True)
        self.assertEqual(r["merged"], ["doc.md"], r)
        doc = self.text("doc.md")
        for line in ("line 1 (mine)", "line 3 (back)", "line 10 (kernel)"):
            self.assertIn(line, doc)

    def test_a_file_merged_before_the_reset_merges_again_after_it(self):
        self.connected_brain_with_an_owner_edit()
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 5\n", "line 5 (k1)\n")})
        r = self.update(force=True)
        self.assertEqual(r["merged"], ["doc.md"], r)  # 1.0.1's text is in no commit of main
        self.assertEqual(git(self.brain, "log", "-1", "--format=%s", pu.BASE_REF).strip(), "Pangea 1.0.1")
        git(self.repo, "checkout", "-q", "--orphan", "fresh")
        for t in ("v1.0.0", "v1.0.1"):
            git(self.repo, "tag", "-d", t)
        self.drop_cached_tag("v1.0.0", "v1.0.1")
        self.release("1.0.2", {**self.v1, "doc.md": DOC_V1.replace("line 5\n", "line 5 (k1)\n")
                               .replace("line 10\n", "line 10 (k2)\n")})
        self.finish_reset()
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertEqual(r["conflicts"], [], r)
        doc = self.text("doc.md")
        for line in ("line 1 (mine)", "line 5 (k1)", "line 10 (k2)"):
            self.assertIn(line, doc)

    def test_a_text_on_another_ref_with_the_wrong_hash_is_ignored(self):
        self.connected_brain_with_an_owner_edit()
        lock = self.lock()
        lock["files"]["doc.md"] = sha(b"something else\n")
        (self.brain / ".brain/kernel-lock.json").write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
        self.commit_brain("lock edited")
        pu.record_base(self.brain, {"doc.md": DOC_V1.encode()}, "decoy", GIT_ENV)
        self.reset_history()
        self.drop_cached_tag()
        self.new_release()
        r = self.update(force=True)
        self.assertEqual(r["conflicts"], ["doc.md"], r)


class BaseRefTest(PangeaBase):
    """refs/pangea/base after connect and for held files (code review 0.3.67 round 2)."""
    pre_pangea, connect = tpu.PangeaConnectTest.pre_pangea, tpu.PangeaConnectTest.connect

    def base_text_on_ref(self, rel):
        return git(self.brain, "show", f"{pu.BASE_REF}:{rel}")

    def test_connect_keeps_the_base_of_a_file_that_differs(self):
        self.pre_pangea()
        root = git(self.brain, "rev-list", "--max-parents=0", "HEAD").strip()
        git(self.brain, "reset", "-q", "--soft", root)  # no commit of the brain holds the release text
        git(self.brain, "commit", "-q", "--amend", "-m", "pre-Pangea brain, one commit")
        self.assertEqual(self.connect()["result"], "connected")
        self.assertEqual(self.base_text_on_ref("doc.md"), DOC_V1)
        git(self.repo, "tag", "-d", "v1.0.0")  # the base tag goes away
        if (self.brain / pu.RUNTIME / "repo.git").is_dir():
            forget_tags(self.brain, "v1.0.0")  # and the cache never kept it: only refs/pangea/base has it
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n")})
        r = self.update(force=True)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))

    def test_a_held_file_keeps_its_old_base_on_the_ref(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1 + "uncommitted\n", encoding="utf-8")  # dirty: held
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n"),
                               ".claude/hooks/a.py": "x = 2\n"})
        r = self.update(force=True)
        self.assertEqual(r["conflicts"], ["doc.md"], r)
        self.assertEqual(self.lock()["held"], {"doc.md": "1.0.0"})
        self.assertEqual(self.base_text_on_ref("doc.md"), DOC_V1)  # 1.0.0's text, as the lock row says
        self.assertEqual(self.base_text_on_ref(".claude/hooks/a.py"), "x = 2\n")


if __name__ == "__main__":
    unittest.main()
