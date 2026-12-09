"""The Pangea repository's history is reset (Pangea 0.3.65, before going public): main becomes
one orphan commit and every old release tag is deleted on the remote. A brain already connected
keeps its daily update: its bare copy drops the deleted tags (fetch --prune), takes the new
signed tag although its commit shares no history with the old ones, and updates untouched
kernel files. A file the owner changed cannot be 3-way merged without its base release, so it
is kept and listed as a conflict; re-publishing the base release's tag on an orphan commit of
the same tree brings the merge back.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_pangea_update_reset.py -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_pangea_update import DOC_V1, PangeaBase, git, pu  # noqa: E402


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
        self.assertEqual(r["conflicts"], ["doc.md"], r)  # no base release left to merge from
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertEqual(git(bare, "tag", "-l").split(), ["v1.0.1"])  # the deleted tag is gone here too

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


if __name__ == "__main__":
    unittest.main()
