"""Cloud mode, code-review round 1 (2026-12-09): regression tests for the findings on the push guard,
its settings entry and the cloud catch-up. Requirement: projects/brain-system/phone-and-night/cloud-mode/
requirement.md (R3.3, R5). The locked acceptance tests stay in test_cloud_mode_hooks.py; this file only adds.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = next(p for p in Path(__file__).resolve().parents
           if (p / "AGENTS.md").is_file() and (p / ".brain" / "config.md").is_file())
sys.path.insert(0, str(SRC / ".brain" / "evals" / "hooks"))
sys.path.insert(0, str(SRC / ".claude" / "hooks" / "_lib"))

import test_cloud_mode_hooks as acc  # noqa: E402


def _helpers_only(cls):
    """A subclass of a locked acceptance class that keeps its fixture and helpers but none of its tests."""
    sub = type(cls.__name__ + "Helpers", (cls,), {})
    for name in dir(cls):
        if name.startswith("test_"):
            setattr(sub, name, None)
    return sub


class PushGuardBypassTests(_helpers_only(acc.AcceptanceCloudPushGuardTests)):
    """R3.3: every push that would update main is denied, whatever shell form carries it."""

    BYPASSES = (
        "env git push origin HEAD:main",
        "command git push origin main",
        "time git push origin main",
        "nohup git push origin main",
        "if true; then git push origin HEAD:main; fi",
        "{ git push origin HEAD:main; }",
        "! git push origin main",
        "git push origin HEAD:main>/dev/null",
        "git push origin main 2>&1",
        "git pu''sh origin HEAD:main",
        "g''it push origin main",
        "git push origin :",
        "git push origin +:",
        "git push origin 'refs/heads/*:refs/heads/*'",
        "git push origin '+refs/heads/*:refs/heads/*'",
        "git push origin --delete main",
        "git push origin :main",
        "bash -c 'git push origin main'",
        "sh -c \"git push origin HEAD:main\"",
        "eval git push origin main",
        "echo $(git push origin main)",
        "git send-pack origin main",
        # round 2
        "bash -o pipefail -c 'git push origin main'",
        "bash -O extglob -c 'git push origin main'",
        "bash --rcfile x -c 'git push origin main'",
        "B=main; git push origin \"$B\"",
        "git push origin HEAD:$B",
        "printf main | xargs -n 1 git push origin",
        "env -S 'git push origin main'",
        "echo \"$(git push origin main)\"",
        "echo \"`git push origin main`\"",
    )
    ALLOWED = (
        "git push origin claude/foo",
        "env git push origin claude/foo",
        "git push -u origin claude/foo >/dev/null 2>&1",
        "git push origin 'refs/heads/claude/*:refs/heads/claude/*'",
        "git status && git log --oneline -3",
        "echo push main",
        "git commit -q -m 'never run `git push origin main` here'",
        "git commit -q -F- <<'EOF'\nnote: `git push origin main` is denied in the cloud\nEOF",
    )

    def test_denies_every_bypass_form(self):
        self.on("claude/foo")
        for command in self.BYPASSES:
            with self.subTest(command=command):
                self.denied(command)

    def test_still_allows_session_branch_pushes(self):
        self.on("claude/foo")
        for command in self.ALLOWED:
            with self.subTest(command=command):
                self.allowed(command)


class PushGuardSettingsTests(unittest.TestCase):
    """The settings entry never blocks every Bash call when the hook file is missing."""

    def entry(self):
        cfg = json.loads((SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        for e in cfg["hooks"]["PreToolUse"]:
            for h in e.get("hooks", []):
                if "cloud-push-guard.py" in h.get("command", ""):
                    return h["command"]
        self.fail("cloud-push-guard.py not registered")

    def test_missing_hook_file_allows(self):
        with tempfile.TemporaryDirectory() as empty:
            env = dict(os.environ, CLAUDE_PROJECT_DIR=empty, CLAUDE_CODE_REMOTE="true")
            p = subprocess.run(["/bin/sh", "-c", self.entry()], input="{}", capture_output=True, text=True,
                               env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "")


class CatchUpReviewTests(_helpers_only(acc.AcceptanceCloudCatchUpTests)):
    """R5: the catch-up finds branches with a single-branch clone, tells a failure from a conflict, and
    fits inside the session-start hook's timeout."""

    def message(self, out):
        self.assertIsInstance(out, dict)
        return out.get("systemMessage", "")

    def test_single_branch_clone_still_sees_session_branches(self):
        self.session_branch()
        sha = self.publish("claude/older", {"older.md": "x\n"}, self.OLD)
        self.g(self.root, "config", "--replace-all", "remote.origin.fetch",
               "+refs/heads/claude/mine:refs/remotes/origin/claude/mine")
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.contains(sha), self.message(out))
        self.assertIn("claude/older", self.message(out))

    def test_failed_merge_that_is_no_conflict_is_not_called_a_conflict(self):
        self.session_branch()
        self.publish("claude/older", {"older.md": "theirs\n"}, self.OLD)
        (self.root / "older.md").write_text("untracked local file\n", encoding="utf-8")
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        msg = self.message(out)
        self.assertIn("claude/older", msg)
        self.assertNotIn("conflict", msg.lower())
        self.assertEqual((self.root / "older.md").read_text(encoding="utf-8"), "untracked local file\n")
        self.assertNotEqual(self.g(self.root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False), 0)

    def test_timeout_midway_keeps_what_was_merged(self):
        """A git call that times out after a merge never loses the merged list or raises."""
        import subprocess as sp
        from unittest import mock
        import cloud_catchup
        self.session_branch()
        self.publish("claude/older", {"older.md": "x\n"}, self.OLD)
        self.publish("claude/newer", {"newer.md": "y\n"}, self.NEW)
        real, merges = cloud_catchup._git, []

        def slow_second_merge(root, *args):
            if args and args[0] == "merge" and "--abort" not in args:
                merges.append(args)
                if len(merges) == 2:
                    raise sp.TimeoutExpired(["git", *args], 1)
            return real(root, *args)

        with mock.patch.dict(os.environ, acc.GITENV), \
                mock.patch.object(cloud_catchup, "_git", side_effect=slow_second_merge):
            res = cloud_catchup.catch_up(self.root)
        self.assertEqual([r.split("/", 1)[-1] for r in res["merged"]], ["claude/older"])
        names = json.dumps(res)
        self.assertIn("claude/newer", names)
        self.assertNotIn("claude/newer", json.dumps(res["merged"]))

    def test_timeout_in_check_or_abort_never_raises(self):
        """A timeout in the ancestry check or the merge abort stops merging without raising."""
        import subprocess as sp
        from unittest import mock
        import cloud_catchup
        for word in ("merge-base", "--abort"):
            with self.subTest(word=word):
                self.setUp()
                self.session_branch()
                self.publish("claude/older", {"older.md": "x\n"}, self.OLD)
                self.publish("claude/newer", {"shared.md": "theirs\n"}, self.NEW)
                real, seen = cloud_catchup._git, []

                def slow(root, *args, word=word):
                    if word in args:
                        seen.append(args)
                        if word == "--abort" or len(seen) == 2:
                            raise sp.TimeoutExpired(["git", *args], 1)
                    return real(root, *args)

                with mock.patch.dict(os.environ, acc.GITENV), \
                        mock.patch.object(cloud_catchup, "_git", side_effect=slow):
                    res = cloud_catchup.catch_up(self.root)
                self.assertEqual(res["state"], "done")
                self.assertIn("claude/newer", json.dumps(res["failed"]) + json.dumps(res["late"]))
                self.assertNotIn("claude/newer", json.dumps(res["merged"]))

    def test_budget_fits_inside_the_hook_timeout(self):
        import cloud_catchup
        cfg = json.loads((SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        timeouts = [h.get("timeout") for e in cfg["hooks"]["SessionStart"] for h in e.get("hooks", [])
                    if "journal-auto.py" in h.get("command", "") and "--seal-only" not in h.get("command", "")]
        self.assertTrue(timeouts)
        self.assertLessEqual(cloud_catchup.BUDGET + 5, min(timeouts))


if __name__ == "__main__":
    unittest.main()
