"""Tests for brain_push.py (P4) on a synthetic fixture brain with a local bare remote.

Run: python3 -m unittest discover -s .brain/evals/hooks -v
The GitHub visibility lookup is replaced in-process (no network); everything
else (lint, staging, commit, push, remote verification) runs for real.
Adversarial cases: stop switch off, a secret in a new file, a restricted
note, a public remote, a remote URL that differs from the config. Local mode
(`git.commit_on_close`, no remote): commits, never pushes, never looks up a
remote, also on a repository without commits.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude/skills/daily-journal/scripts"))

import brain_push  # noqa: E402

REMOTE_URL_RE = re.compile(r'"remote_url": "[^"]*"')
SWITCH_RE = re.compile(r'"push_on_close": (true|false)')  # the kernel ships with false


def set_git(cfg: Path, key: str, value: str):
    """Set a scalar key of the config's "git" object (inserted when absent)."""
    text = cfg.read_text(encoding="utf-8")
    pat = re.compile(rf'"{key}": (true|false|"[^"]*")')
    if pat.search(text):
        text = pat.sub(lambda m: f'"{key}": {value}', text, count=1)
    else:
        text = text.replace('"git": {', f'"git": {{\n    "{key}": {value},', 1)
    cfg.write_text(text, encoding="utf-8")


# One copy for every fixture: hermetic in an installed brain (owner content stays behind, 0.3.60).
from test_lints import copy_brain, fit_context_budget  # noqa: E402


def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout


class PushCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="push fixture ✓ "))
        self.root = self.tmp / "Brain ü"
        copy_brain(SRC, self.root)
        fit_context_budget(self.root)
        self.root = self.root.resolve()
        (self.root / "memory" / "auto").mkdir(exist_ok=True)
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        cfg = self.root / ".brain/config.md"
        text = REMOTE_URL_RE.sub(lambda m: '"remote_url": ' + json.dumps(str(self.remote)),
                                 cfg.read_text(encoding="utf-8"), count=1)
        cfg.write_text(SWITCH_RE.sub('"push_on_close": true', text, count=1), encoding="utf-8")
        sh(self.root, "init", "-q", "-b", "main")
        for k, v in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                     ("commit.gpgsign", "false")):
            sh(self.root, "config", k, v)
        sh(self.root, "remote", "add", "origin", str(self.remote))
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", "fixture")
        sh(self.root, "push", "-q", "origin", "main")
        self.vis = "PRIVATE"
        self._orig_vis = brain_push.remote_visibility
        brain_push.remote_visibility = lambda url: self.vis

    def tearDown(self):
        brain_push.remote_visibility = self._orig_vis
        shutil.rmtree(self.tmp, ignore_errors=True)

    def push(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = brain_push.main(["--root", str(self.root), *args])
        return code, json.loads(buf.getvalue())

    def w(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def head(self):
        return sh(self.root, "rev-parse", "HEAD").strip()

    def remote_head(self):
        return sh(self.remote, "rev-parse", "main").strip()

    def failed(self, res):
        return [c["check"] for c in res["checks"] if not c["ok"]]


class TestBrainPush(PushCase):
    def test_check_is_a_dry_run(self):
        self.w("journal/note.md", "synthetic\n")
        before = self.head()
        code, res = self.push("check")
        self.assertEqual(code, 0, res)
        self.assertIn("?? journal/note.md", res["paths"])
        self.assertEqual(self.head(), before)
        self.assertEqual(sh(self.root, "diff", "--cached", "--name-only"), "")

    def test_run_commits_pushes_and_verifies(self):
        self.w("notes/x/old.txt", "synthetic rename\n")
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", "local only")
        (self.root / "notes/x/old.txt").rename(self.root / "notes/x/new.txt")
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "-m", "journal close 2026-09-28", "-m", "Body paragraph.")
        self.assertEqual(code, 0, res)
        self.assertTrue(res["pushed"])
        self.assertEqual(self.remote_head(), self.head())
        self.assertEqual(sh(self.root, "status", "--porcelain"), "")
        self.assertEqual(sh(self.root, "log", "-1", "--format=%s"), "journal close 2026-09-28\n")

    def test_only_leaves_parallel_session_work_unstaged(self):
        """learn-045: a parallel session's changes stay out of this session's commit."""
        self.w("journal/mine.md", "synthetic mine\n")
        self.w("notes/mine/a.md", "synthetic mine dir\n")
        self.w("notes/theirs.md", "synthetic other session\n")
        code, res = self.push("check", "--only", "journal/mine.md", "--only", "notes/mine/")
        self.assertEqual(code, 0, res)
        self.assertEqual(sorted(res["paths"]), ["?? journal/mine.md", "?? notes/mine/a.md"])
        code, res = self.push("run", "--only", "journal/mine.md", "--only", "notes/mine", "-m", "mine only")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["committed_paths"], 2)
        self.assertEqual(sh(self.root, "status", "--porcelain"), "?? notes/theirs.md\n")
        self.assertEqual(self.remote_head(), self.head())

    def test_expect_head_mismatch_blocks_before_staging(self):
        """learn-020: another session committed since this one last saw HEAD."""
        seen = self.head()
        self.w("journal/other.md", "synthetic other session\n")
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", "other session")
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "--expect-head", seen[:7], "-m", "mine")
        self.assertEqual(code, 1, res)
        self.assertEqual(self.failed(res), ["expected_head"])
        self.assertIsNone(res["commit"])
        self.assertEqual(sh(self.root, "diff", "--cached", "--name-only"), "")
        code, res = self.push("check", "--expect-head", self.head()[:7])
        self.assertEqual(code, 0, res)
        code, res = self.push("check", "--expect-head", "abc")
        self.assertEqual(self.failed(res), ["expected_head"])

    def test_run_in_sync_is_a_no_op(self):
        before = self.head()
        code, res = self.push("run")
        self.assertEqual(code, 0, res)
        self.assertFalse(res["pushed"])
        self.assertIsNone(res["commit"])
        self.assertEqual(self.head(), before)

    def test_run_pushes_unpushed_commit(self):
        self.w("journal/note.md", "synthetic\n")
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", "local only")
        code, res = self.push("run")
        self.assertEqual(code, 0, res)
        self.assertTrue(res["pushed"])
        self.assertEqual(self.remote_head(), self.head())

    def test_changes_require_message(self):
        self.w("journal/note.md", "synthetic\n")
        code, _ = self.push("run")
        self.assertEqual(code, 2)
        self.assertEqual(sh(self.root, "diff", "--cached", "--name-only"), "")

    def assert_refused(self, check_name):
        before, rbefore = self.head(), self.remote_head()
        code, res = self.push("run", "-m", "should not land")
        self.assertEqual(code, 1, res)
        self.assertIn(check_name, self.failed(res))
        self.assertEqual(self.head(), before)
        self.assertEqual(self.remote_head(), rbefore)
        self.assertEqual(sh(self.root, "diff", "--cached", "--name-only"), "")

    def test_stop_switch(self):
        cfg = self.root / ".brain/config.md"
        set_git(cfg, "push_on_close", "false")
        set_git(cfg, "commit_on_close", "false")
        self.assert_refused("switch")

    def test_secret_blocks(self):
        self.w("journal/leak.md", "token: sk-ant-" + "A" * 40 + "\n")
        self.assert_refused("brain_lint")

    def test_restricted_note_blocks(self):
        self.w("projects/x/note.md", "---\nid: x\nsensitivity: restricted\n---\n\nSynthetic.\n")
        self.assert_refused("commit_set")

    def test_public_remote_blocks(self):
        self.w("journal/note.md", "synthetic\n")
        self.vis = "PUBLIC"
        self.assert_refused("private_remote")

    def test_remote_url_mismatch_blocks(self):
        sh(self.root, "remote", "set-url", "origin", str(self.tmp / "other.git"))
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("check")
        self.assertEqual(code, 1)
        self.assertIn("remote_url", self.failed(res))

    def test_forbidden_paths(self):
        bad = brain_push.forbidden_reasons(self.root, [
            ".brain/runtime.nosync/actions/a.json", "memory/auto/MEMORY.md",
            ".claude/settings.local.json", "raw/.env", "keys/id_rsa", "wiki/index.md"])
        self.assertEqual(len(bad), 5, bad)
        self.assertFalse(any("wiki/index.md" in b for b in bad))

    def test_visibility_needs_github_url(self):
        with self.assertRaises(brain_push.PushError):
            self._orig_vis("/local/path/remote.git")


class TestKernelNeedsPassingSuite(PushCase):
    """Migration 0049: a change to a `tests.required_for` path needs a full pass in the ledger."""
    KERNEL = ".brain/evals/required-probe.md"  # a path the lint accepts in the master and in a fresh kit brain

    def setUp(self):
        super().setUp()
        # States its own rule: the fixture copies the live config, and a kit brain has no tests block.
        cfg = self.root / ".brain/config.md"
        block = {"scope": [".claude", ".brain/evals", self.KERNEL], "required_for": [self.KERNEL]}
        cfg.write_text(cfg.read_text(encoding="utf-8").replace(
            '"approvals": {', f'"tests": {json.dumps(block)},\n  "approvals": {{', 1), encoding="utf-8")
        sh(self.root, "add", "-A")
        sh(self.root, "commit", "-q", "-m", "fixture: tests block")
        sh(self.root, "push", "-q", "origin", "main")

    def ledger(self, ok=True, full=True):
        import test_run
        conf = brain_push.load_config(self.root)
        p = self.root / test_run.LEDGER
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"full": full, "ok": ok, "hash": test_run.content_hash(self.root, conf)}) + "\n",
                     encoding="utf-8")

    def test_a_run_records_how_long_the_suite_took(self):
        import test_run
        self.w(".brain/evals/hooks/test_zz_probe.py",
               "import time, unittest\n\nclass T(unittest.TestCase):\n"
               "    def test_slow(self):\n        time.sleep(0.3)\n")
        res = test_run.run(self.root, "test_zz_probe.py")
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(res["seconds"], 0.3)
        last = json.loads((self.root / test_run.LEDGER).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(last["seconds"], res["seconds"])

    def test_required_path_without_a_pass_is_refused(self):
        self.w(self.KERNEL, "# changed\n")
        before = self.head()
        code, res = self.push("run", "-m", "cut")
        self.assertEqual(code, 1, res)
        self.assertIn("tests", self.failed(res))
        self.assertEqual(self.head(), before)

    def test_required_path_with_a_pass_for_these_files_goes(self):
        self.w(self.KERNEL, "# changed\n")
        self.ledger()
        code, res = self.push("run", "-m", "cut")
        self.assertEqual(code, 0, res)

    def test_failed_or_partial_run_does_not_count(self):
        self.w(self.KERNEL, "# changed\n")
        self.ledger(ok=False)
        self.assertIn("tests", self.failed(self.push("check")[1]))
        self.ledger(full=False)
        self.assertIn("tests", self.failed(self.push("check")[1]))

    def test_a_file_changed_after_the_pass_cancels_it(self):
        self.w(self.KERNEL, "# changed\n")
        self.ledger()
        self.w(self.KERNEL, "# changed again\n")
        self.assertIn("tests", self.failed(self.push("check")[1]))

    def test_other_paths_need_no_pass(self):
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "-m", "note")
        self.assertEqual(code, 0, res)

    def test_only_excluding_the_required_path_needs_no_pass(self):
        self.w(self.KERNEL, "# changed\n")
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "--only", "journal/note.md", "-m", "note")
        self.assertEqual(code, 0, res)


class TestLocalMode(PushCase):
    """A brain without a remote: commit at close, never push (kernel default)."""

    def setUp(self):
        super().setUp()
        cfg = self.root / ".brain/config.md"
        set_git(cfg, "push_on_close", "false")
        set_git(cfg, "commit_on_close", "true")
        set_git(cfg, "remote_url", '""')
        sh(self.root, "remote", "remove", "origin")

        def no_lookup(url):
            raise AssertionError("local mode must not look up a remote")
        brain_push.remote_visibility = no_lookup

    def test_run_commits_without_push(self):
        rbefore = self.remote_head()
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "-m", "journal close 2026-09-28")
        self.assertEqual(code, 0, res)
        self.assertEqual(res["git_mode"], "local")
        self.assertIsNotNone(res["commit"])
        self.assertFalse(res["pushed"])
        self.assertEqual(self.remote_head(), rbefore)
        self.assertEqual(sh(self.root, "status", "--porcelain"), "")
        self.assertNotIn("remote_url", [c["check"] for c in res["checks"]])
        self.assertNotIn("private_remote", [c["check"] for c in res["checks"]])

    def test_first_commit_on_fresh_repository(self):
        shutil.rmtree(self.root / ".git")
        sh(self.root, "init", "-q", "-b", "main")
        for k, v in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                     ("commit.gpgsign", "false")):
            sh(self.root, "config", k, v)
        # the fixture copies the master's config; a first commit holds every path, so
        # its tests gate would apply here (covered by TestKernelNeedsPassingSuite)
        cfg = self.root / ".brain/config.md"
        cfg.write_text(re.sub(r'"required_for": \[[^\]]*\]', '"required_for": []',
                              cfg.read_text(encoding="utf-8")), encoding="utf-8")
        code, res = self.push("check")
        self.assertEqual(code, 0, res)
        code, res = self.push("run", "-m", "journal close 2026-09-28")
        self.assertEqual(code, 0, res)
        self.assertEqual(sh(self.root, "rev-list", "--count", "HEAD"), "1\n")
        code, res = self.push("run")  # nothing left: a no-op
        self.assertEqual(code, 0, res)
        self.assertIsNone(res["commit"])

    def test_secret_still_blocks(self):
        self.w("journal/leak.md", "token: sk-ant-" + "A" * 40 + "\n")
        before = self.head()
        code, res = self.push("run", "-m", "should not land")
        self.assertEqual(code, 1, res)
        self.assertIn("brain_lint", self.failed(res))
        self.assertEqual(self.head(), before)


class TestWaitsForTheGitLock(PushCase):
    """Parallel sessions: a push waits its turn instead of failing at once ({{OWNER}}, 2026-11-22)."""

    def hold(self):
        """Another live pusher holds the brain's `git` lock (this test process: its pid is alive)."""
        return brain_push.lock.acquire(brain_push.lock.locks_dir(self.root), "git", owner="other-session",
                                       pid_bound=True)

    def wait(self, seconds, poll=0.1):
        old = (brain_push.LOCK_WAIT_S, brain_push.LOCK_POLL_S)
        brain_push.LOCK_WAIT_S, brain_push.LOCK_POLL_S = seconds, poll
        self.addCleanup(lambda: setattr(brain_push, "LOCK_WAIT_S", old[0]) or
                        setattr(brain_push, "LOCK_POLL_S", old[1]))

    def test_push_waits_until_the_other_push_ends(self):
        self.hold()
        self.wait(30)
        releaser = threading.Timer(0.5, brain_push.lock.release,
                                   (brain_push.lock.locks_dir(self.root), "git", "other-session"))
        releaser.start()
        self.addCleanup(releaser.cancel)
        self.w("journal/note.md", "synthetic\n")
        t0 = time.monotonic()
        code, res = self.push("run", "-m", "after the other push")
        self.assertEqual(code, 0, res)
        self.assertTrue(res["pushed"])
        self.assertGreaterEqual(time.monotonic() - t0, 0.5)
        self.assertGreater(res["waited_s"], 0)

    def test_push_gives_up_after_the_wait_and_names_the_holder(self):
        self.hold()
        self.wait(0.5)
        self.w("journal/note.md", "synthetic\n")
        before = self.head()
        t0 = time.monotonic()
        code, res = self.push("run", "-m", "never")
        self.assertEqual(code, 1, res)
        self.assertGreaterEqual(time.monotonic() - t0, 0.5)
        self.assertEqual(res["refused"], "another commit/push is running")
        self.assertEqual(res["held"]["owner"], "other-session")
        self.assertGreaterEqual(res["waited_s"], 0.5)
        self.assertEqual(self.head(), before)

    def test_peer_commit_during_the_wait_fails_expect_head(self):
        seen = self.head()
        self.hold()
        self.wait(30)

        def peer_commits_then_releases():
            self.w("notes/peer.md", "synthetic peer\n")
            sh(self.root, "add", "notes/peer.md")
            sh(self.root, "commit", "-q", "-m", "peer")
            brain_push.lock.release(brain_push.lock.locks_dir(self.root), "git", "other-session")

        peer = threading.Timer(0.3, peer_commits_then_releases)
        peer.start()
        self.addCleanup(peer.cancel)
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "--expect-head", seen, "--only", "journal/note.md", "-m", "mine")
        peer.join()
        self.assertEqual(code, 1, res)
        self.assertIn("expected_head", self.failed(res))
        self.assertEqual(sh(self.root, "log", "-1", "--format=%s"), "peer\n")

    def test_dead_holder_is_taken_over_without_waiting(self):
        d = brain_push.lock.locks_dir(self.root) / "git.lock"
        d.mkdir(parents=True)
        (d / "owner.json").write_text(json.dumps({
            "name": "git", "owner": "gone", "pid": 2 ** 22 + 12345, "started_ts": time.time(),
            "started_at": "x", "ttl_min": 30, "pid_bound": True,
            "pid_ns": brain_push.lock._pid_ns()}))
        self.wait(30)
        self.w("journal/note.md", "synthetic\n")
        code, res = self.push("run", "-m", "after a dead pusher")
        self.assertEqual(code, 0, res)
        self.assertLess(res["waited_s"], 5)

    def test_default_wait_is_five_minutes(self):
        self.assertEqual(brain_push.LOCK_WAIT_S, 300)


if __name__ == "__main__":
    unittest.main()
