"""Mutation-audit extra tests for Pangea 0.3.70 R3 (baseline commit). Requirement: self-maintenance-on-0370-requirement.md § R3."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402


class MutationBaselineExtra(tpu.PangeaBase):
    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.install()
        shutil.rmtree(self.brain / ".git")
        tpu.git(self.brain, "init", "-q", "-b", "main")

    def has_head(self):
        return subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=self.brain, env=tpu.GIT_ENV,
                              capture_output=True).returncode == 0

    def base_env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR", "GIT_COMMITTER", "EMAIL"))}
        env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "user.useConfigOnly", "GIT_CONFIG_VALUE_0": "true"})
        return env

    def test_author_only_identity_still_gets_a_baseline(self):
        """A brain on a Mac with only an author identity (no committer) must still get its first commit."""
        env = self.base_env()
        env.update({"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@x"})
        r = tpu.pu.update(self.brain, now=self.now, env=env)
        self.assertNotEqual(r["result"], "failed", r)
        self.assertTrue(self.has_head())

    def test_committer_only_identity_still_gets_a_baseline(self):
        env = self.base_env()
        env.update({"GIT_COMMITTER_NAME": "c", "GIT_COMMITTER_EMAIL": "c@x"})
        r = tpu.pu.update(self.brain, now=self.now, env=env)
        self.assertNotEqual(r["result"], "failed", r)
        self.assertTrue(self.has_head())

    def test_reprofile_reports_a_baseline_failure_with_its_reason(self):
        """reprofile on an unborn brain whose baseline cannot be made returns a result naming the baseline."""
        (self.brain / ".git" / "index.lock").write_text("", encoding="utf-8")
        r = tpu.pu.reprofile(self.brain, "personal", now=self.now, env=tpu.GIT_ENV)
        self.assertIsInstance(r, dict)
        self.assertIn("baseline", r["reason"].lower())
        self.assertNotEqual(r["result"], "reprofiled")
        self.assertFalse(self.has_head())


if __name__ == "__main__":
    unittest.main()
