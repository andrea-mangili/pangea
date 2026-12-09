"""Tests for .claude/hooks/_lib/lock.py (one writer per bulk surface, migration 0017).

Run: python3 -m unittest discover -s .brain/evals/hooks -v
Two or more racing processes: exactly one wins. A stale lock is taken over
and logged. A crash inside the lock leaves a lock that expires.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
LIB = SRC / ".claude/hooks/_lib"
sys.path.insert(0, str(LIB))

import lock  # noqa: E402

RACER = """
import sys, time
sys.path.insert(0, {lib!r})
import lock
from pathlib import Path
t0 = float(sys.argv[1])
while time.time() < t0:
    pass
try:
    lock.acquire(Path({base!r}), "race", owner="racer-" + sys.argv[2])
    time.sleep(0.5)  # hold it while the others try
    print("won")
except lock.LockHeld:
    print("lost")
"""

CRASH = """
import os, sys
sys.path.insert(0, {lib!r})
import lock
from pathlib import Path
lock.acquire(Path({base!r}), "crash", owner="crasher")
os._exit(1)  # dies inside the lock, no release
"""


class TestLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "locks"

    def tearDown(self):
        self.tmp.cleanup()

    def test_racing_processes_exactly_one_wins(self):
        n = 8
        code = RACER.format(lib=str(LIB), base=str(self.base))
        t0 = time.time() + 1.0
        procs = [subprocess.Popen([sys.executable, "-c", code, str(t0), str(i)],
                                  stdout=subprocess.PIPE, text=True) for i in range(n)]
        results = [p.communicate(timeout=30)[0].strip() for p in procs]
        self.assertEqual(results.count("won"), 1, results)
        self.assertEqual(results.count("lost"), n - 1, results)

    def test_held_lock_refuses_then_release_frees(self):
        info = lock.acquire(self.base, "push", owner="a")
        self.assertFalse(info["taken_over"])
        with self.assertRaises(lock.LockHeld) as cm:
            lock.acquire(self.base, "push", owner="b")
        self.assertEqual(cm.exception.info["owner"], "a")
        self.assertFalse(lock.release(self.base, "push", owner="b"))  # not b's lock
        self.assertTrue(lock.release(self.base, "push", owner="a"))
        lock.acquire(self.base, "push", owner="b")

    def test_stale_lock_is_taken_over_and_logged(self):
        old = time.time() - 2 * 3600
        lock.acquire(self.base, "close", owner="old-session", now=old)
        info = lock.acquire(self.base, "close", owner="new-session")
        self.assertTrue(info["taken_over"])
        log = (self.base / "takeovers.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log), 1)
        entry = json.loads(log[0])
        self.assertEqual((entry["stale_owner"], entry["taken_by"]), ("old-session", "new-session"))

    def test_crash_leaves_a_lock_that_expires(self):
        code = CRASH.format(lib=str(LIB), base=str(self.base))
        subprocess.run([sys.executable, "-c", code], timeout=30)
        self.assertTrue((self.base / "crash.lock").is_dir())
        with self.assertRaises(lock.LockHeld):
            lock.acquire(self.base, "crash", owner="next")
        later = time.time() + 31 * 60
        info = lock.acquire(self.base, "crash", owner="next", now=later)
        self.assertTrue(info["taken_over"])

    @unittest.skipIf(os.name == "nt" or (sys.platform.startswith("linux") and lock._pid_ns() is None),
                     "no pid probe here (Windows, or Linux without a readable PID namespace): TTL only")
    def test_holder_that_cannot_be_probed_counts_as_alive(self):
        # a sandbox answers EPERM for live processes outside it (probed 2026-11-13): never take those over
        from unittest import mock
        lock.acquire(self.base, "git", owner="pusher", pid_bound=True)
        with mock.patch.object(lock.os, "kill", side_effect=PermissionError):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(self.base, "git", owner="other")
        with mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
            self.assertTrue(lock.acquire(self.base, "git", owner="other")["taken_over"])

    def test_in_process_callers_bind_their_locks(self):
        # these callers take and release the lock in one process: a crash there must not block for the TTL
        scripts = SRC / ".claude/skills"
        for rel, n in (("daily-journal/scripts/pangea_update.py", 3), ("brain-prune/scripts/prune_apply.py", 1)):
            text = (scripts / rel).read_text(encoding="utf-8")
            self.assertEqual(text.count("lock.acquire("), n, rel)
            self.assertEqual(text.count("pid_bound=True"), n, rel)

    @unittest.skipIf(os.name == "nt" or (sys.platform.startswith("linux") and lock._pid_ns() is None),
                     "no pid probe here (Windows, or Linux without a readable PID namespace): TTL only")
    def test_dead_in_process_holder_is_taken_over_before_expiry(self):
        # ob-025: a brain_push that died inside `held()` must not block commits for 30 minutes
        code = CRASH.format(lib=str(LIB), base=str(self.base)).replace(
            'owner="crasher")', 'owner="crasher", pid_bound=True)')
        subprocess.run([sys.executable, "-c", code], timeout=30)
        info = lock.acquire(self.base, "crash", owner="next")
        self.assertTrue(info["taken_over"])
        entry = json.loads((self.base / "takeovers.log").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((entry["stale_owner"], entry["reason"]), ("crasher", "dead-pid"))

    def test_live_in_process_holder_still_refuses(self):
        lock.acquire(self.base, "git", owner="pusher", pid_bound=True)  # this process: alive
        with self.assertRaises(lock.LockHeld):
            lock.acquire(self.base, "git", owner="other")

    def test_expired_takeover_is_logged_as_expired(self):
        lock.acquire(self.base, "close", owner="old", now=time.time() - 2 * 3600)
        lock.acquire(self.base, "close", owner="new")
        entry = json.loads((self.base / "takeovers.log").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(entry["reason"], "expired")

    def test_held_binds_the_lock_to_this_process(self):
        with lock.held(self.base, "git", owner="pusher") as info:
            self.assertTrue(info["pid_bound"])
            on_disk = json.loads((self.base / "git.lock/owner.json").read_text(encoding="utf-8"))
            self.assertEqual((on_disk["pid"], on_disk["pid_bound"]), (os.getpid(), True))

    def test_cli_acquire_is_not_bound_to_its_short_lived_pid(self):
        # the CLI process exits at once while the session keeps the lock: only the TTL frees it
        import contextlib
        import io
        from unittest import mock
        out = io.StringIO()
        with mock.patch.object(lock, "locks_dir", return_value=self.base), contextlib.redirect_stdout(out):
            code = lock.main(["acquire", "working-memory", "--owner", "session-x", "--root", self.tmp.name])
        self.assertEqual(code, 0, out.getvalue())
        self.assertFalse(json.loads(out.getvalue())["pid_bound"])

    def test_live_lock_is_held_just_under_its_expiry_and_taken_just_over(self):
        # rb-023 M1: `ttl_min / 60` in place of `* 60` left every other test green,
        # so a live 30-minute lock could be taken after half a second.
        t0 = time.time()
        lock.acquire(self.base, "push", owner="a", now=t0)
        with self.assertRaises(lock.LockHeld):
            lock.acquire(self.base, "push", owner="b", now=t0 + 29 * 60)
        info = lock.acquire(self.base, "push", owner="b", now=t0 + 31 * 60)
        self.assertTrue(info["taken_over"])
        self.assertEqual(info["owner"], "b")

    def test_custom_ttl_sets_the_expiry(self):
        t0 = time.time()
        lock.acquire(self.base, "memory", owner="a", ttl_min=5, now=t0)
        with self.assertRaises(lock.LockHeld):
            lock.acquire(self.base, "memory", owner="b", ttl_min=5, now=t0 + 4 * 60)
        self.assertTrue(lock.acquire(self.base, "memory", owner="b", ttl_min=5, now=t0 + 6 * 60)["taken_over"])

    def test_takeover_guard_blocks_until_it_expires(self):
        # A taker that crashed mid-takeover leaves `<name>.lock.takeover`: it blocks other
        # takers for GUARD_TTL_S (60 s), then the next attempt clears it.
        old = time.time() - 2 * 3600
        lock.acquire(self.base, "close", owner="old", now=old)
        guard = self.base / "close.lock.takeover"
        guard.mkdir()
        t0 = time.time()
        os.utime(guard, (t0, t0))
        with self.assertRaises(lock.LockHeld):
            lock.acquire(self.base, "close", owner="new", now=t0 + lock.GUARD_TTL_S - 1)
        self.assertTrue(guard.is_dir(), "a guard under its expiry stays")
        with self.assertRaises(lock.LockHeld):  # expired: this attempt only clears it
            lock.acquire(self.base, "close", owner="new", now=t0 + lock.GUARD_TTL_S + 1)
        self.assertFalse(guard.exists(), "an expired guard is cleared")
        self.assertTrue(lock.acquire(self.base, "close", owner="new", now=t0 + lock.GUARD_TTL_S + 2)["taken_over"])

    def test_missing_owner_file_ages_from_directory(self):
        d = self.base / "half.lock"
        d.mkdir(parents=True)
        os.utime(d, (time.time() - 3600, time.time() - 3600))
        self.assertTrue(lock.acquire(self.base, "half", owner="x")["taken_over"])

    def test_context_manager_and_bad_name(self):
        with lock.held(self.base, "memory", owner="s") as info:
            self.assertEqual(info["owner"], "s")
            self.assertTrue((self.base / "memory.lock").is_dir())
        self.assertFalse((self.base / "memory.lock").exists())
        with self.assertRaises(ValueError):
            lock.acquire(self.base, "../escape")


if __name__ == "__main__":
    unittest.main()
