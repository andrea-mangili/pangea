"""Acceptance tests for Pangea 0.3.70 R3: the updater makes a baseline commit on a brain with no commit yet.

Requirement: projects/brain-system/init-prompt-v0/proposals/self-maintenance-on-0370-requirement.md § R3.
Written before the code, from the requirement only. Local git repositories only, no network.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_update_baseline_0370.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402


class AcceptanceUpdateBaselineTests(tpu.PangeaBase):
    SUBJECT = "kernel: Pangea 1.0.0 baseline (first commit)"

    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.install()
        self.unborn()

    # helpers -------------------------------------------------------------------------------
    def unborn(self):
        """The brain as an install leaves it when the owner never ran git commit: a repository, no commit."""
        shutil.rmtree(self.brain / ".git")
        tpu.git(self.brain, "init", "-q", "-b", "main")
        (self.brain / ".gitignore").write_text(".brain/runtime.nosync/\nignored.txt\n", encoding="utf-8")
        (self.brain / "ignored.txt").write_text("not for git\n", encoding="utf-8")
        (self.brain / "notes.md").write_text("owner notes\n", encoding="utf-8")
        runtime = self.brain / ".brain" / "runtime.nosync"
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "scratch.txt").write_text("runtime\n", encoding="utf-8")

    def has_head(self):
        return subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=self.brain, env=tpu.GIT_ENV,
                              capture_output=True).returncode == 0

    def subjects(self):
        """Commit subjects, oldest first."""
        out = tpu.git(self.brain, "log", "--reverse", "--format=%s")
        return out.splitlines()

    def tracked(self):
        return set(tpu.git(self.brain, "ls-tree", "-r", "--name-only", "HEAD").splitlines())

    def no_identity_env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR", "GIT_COMMITTER", "EMAIL"))}
        env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "user.useConfigOnly", "GIT_CONFIG_VALUE_0": "true"})
        return env

    # tests ---------------------------------------------------------------------------------
    def test_an_up_to_date_run_on_an_unborn_brain_makes_the_baseline_commit(self):
        """Breaks if the updater leaves a brain with no commit alone when it is already on the latest release
        (the brain then never gets its first commit and `rev-parse HEAD` keeps failing)."""
        self.assertFalse(self.has_head())
        r = self.update()
        self.assertNotEqual(r["result"], "failed", r)
        self.assertTrue(self.has_head())
        self.assertEqual(self.subjects(), [self.SUBJECT])

    def test_the_baseline_takes_the_files_git_does_not_ignore(self):
        """Breaks if the baseline uses `git add -f` or skips owner files: it must be `add -A` under the
        brain's own .gitignore (tracked: kernel files, the lock and the owner's notes; not: ignored files,
        the runtime folder)."""
        self.update()
        tracked = self.tracked()
        for rel in ("doc.md", ".brain/kernel-lock.json", "notes.md", ".gitignore"):
            self.assertIn(rel, tracked)
        self.assertNotIn("ignored.txt", tracked)
        self.assertFalse([t for t in tracked if t.startswith(".brain/runtime.nosync/")])

    def test_a_newer_release_is_applied_in_the_same_run_after_the_baseline(self):
        """Breaks if the baseline is made after the update (the first commit would then hold the new
        release, with no commit to go back to), or if the update refuses on the untracked lock."""
        self.release("1.0.1", {**self.v1, "doc.md": tpu.DOC_V1.replace("line 3\n", "line 3 new\n")})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(self.subjects()[0], self.SUBJECT)
        self.assertGreaterEqual(len(self.subjects()), 2)
        self.assertEqual(self.lock()["version"], "1.0.1")
        self.assertIn("line 3 new", self.text("doc.md"))
        old_lock = tpu.git(self.brain, "show", "HEAD~1:.brain/kernel-lock.json")
        self.assertIn('"version": "1.0.0"', old_lock)

    def test_the_baseline_works_with_no_git_identity_configured(self):
        """Breaks if the baseline commit relies on the owner's user.name / user.email: a brain on a fresh Mac
        has none, and the first commit must not fail on it."""
        env = self.no_identity_env()
        probe = subprocess.run(["git", "commit", "--allow-empty", "-q", "-m", "x"], cwd=self.brain, env=env,
                               capture_output=True)
        self.assertNotEqual(probe.returncode, 0, "precondition: git must refuse without an identity")
        r = tpu.pu.update(self.brain, now=self.now, env=env)
        self.assertNotEqual(r["result"], "failed", r)
        self.assertTrue(self.has_head())
        author = tpu.git(self.brain, "log", "-1", "--format=%an|%ae")
        name, email = author.strip().split("|")
        self.assertTrue(name and email, author)

    def test_a_configured_identity_is_used_for_the_baseline(self):
        """Breaks if the baseline always uses a fixed identity and ignores the one the environment sets."""
        r = self.update()
        self.assertNotEqual(r["result"], "failed", r)
        self.assertEqual(tpu.git(self.brain, "log", "-1", "--format=%an").strip(), "t")

    def test_a_brain_that_already_has_a_commit_gets_no_baseline(self):
        """existing: breaks if a committed brain also gets a baseline commit (it must only fill an unborn HEAD)."""
        shutil.rmtree(self.brain / ".git")
        tpu.git(self.brain, "init", "-q", "-b", "main")
        tpu.git(self.brain, "add", "-A")
        tpu.git(self.brain, "commit", "-q", "-m", "owner first commit")
        self.update()
        self.assertEqual(self.subjects(), ["owner first commit"])

    def test_a_baseline_that_cannot_be_made_fails_with_a_clear_reason(self):
        """Breaks if a failing baseline is swallowed (update goes on with no commit) or surfaces only as
        the raw `rev-parse` error: the result must be `failed` and the reason must name the baseline."""
        (self.brain / ".git" / "index.lock").write_text("", encoding="utf-8")
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("baseline", r["reason"].lower())
        self.assertNotIn("rev-parse", r["reason"])
        self.assertFalse(self.has_head())
        # the failure is recorded like any other: the session start and the doctor read last.json
        last = json.loads((self.brain / tpu.pu.RUNTIME / "last.json").read_text(encoding="utf-8"))
        self.assertEqual((last["result"], last["reason"]), ("failed", r["reason"]))

    def test_an_orphan_branch_of_a_brain_with_history_gets_no_baseline(self):
        """Breaks if an unborn HEAD is taken for an empty repository: on a new orphan branch the brain's
        history is on another branch, and a baseline there would start a second one."""
        tpu.git(self.brain, "add", "-A")
        tpu.git(self.brain, "commit", "-q", "-m", "owner first commit")
        tpu.git(self.brain, "checkout", "-q", "--orphan", "other")
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("other branches", r["reason"])
        self.assertFalse(self.has_head())


class AcceptanceReprofileBaselineTests(tpu.PangeaBase):
    """reprofile goes through the same path as an update (R3: updater and reprofile)."""

    def setUp(self):
        super().setUp()
        profiles = {"personal": {"files": {"skills/career.md": "career\n"}},
                    "company": {"files": {"skills/website.md": "web\n"}}}
        self.release("1.0.0", self.v1, install_text=tpu.PROFILE_INSTALL, profiles=profiles)
        self.install(profile="personal")
        shutil.rmtree(self.brain / ".git")
        tpu.git(self.brain, "init", "-q", "-b", "main")

    def test_reprofile_on_an_unborn_brain_starts_with_the_baseline_commit(self):
        """Breaks if reprofile refuses on the untracked lock or on the missing HEAD, or if its first commit is
        the reprofile itself (the baseline must come first, so the change can be undone)."""
        r = tpu.pu.reprofile(self.brain, "company", now=self.now, env=tpu.GIT_ENV)
        self.assertEqual(r["result"], "reprofiled", r)
        first = tpu.git(self.brain, "log", "--reverse", "--format=%s").splitlines()[0]
        self.assertEqual(first, "kernel: Pangea 1.0.0 baseline (first commit)")


if __name__ == "__main__":
    unittest.main()
