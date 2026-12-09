"""Extra tests for .claude/hooks/_lib/lock.py (mutation-tester additions)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))

import lock  # noqa: E402


class TestLockExtra(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "locks"

    def tearDown(self):
        self.tmp.cleanup()

    def _plant(self, pid, pid_bound=True, now=None):
        now = time.time() if now is None else now
        d = self.base / "git.lock"
        d.mkdir(parents=True)
        (d / "owner.json").write_text(json.dumps({
            "name": "git", "owner": "ghost", "pid": pid, "started_ts": now,
            "started_at": "x", "ttl_min": 30, "pid_bound": pid_bound}), encoding="utf-8")
        return now

    def test_unprobeable_pid_value_counts_as_alive(self):
        now = self._plant("not-a-pid")
        with self.assertRaises(lock.LockHeld):
            lock.acquire(self.base, "git", owner="other", now=now + 1)

    def test_permission_error_on_probe_counts_as_alive(self):
        now = self._plant(4242)
        with mock.patch.object(lock.os, "kill", side_effect=PermissionError):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(self.base, "git", owner="other", now=now + 1)

    def test_missing_process_is_dead_only_for_pid_bound(self):
        now = self._plant(4242, pid_bound=False)
        with mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
            with self.assertRaises(lock.LockHeld):  # not pid-bound: only the TTL frees it
                lock.acquire(self.base, "git", owner="other", now=now + 1)

    def test_holder_in_another_pid_namespace_counts_as_alive(self):
        # a Linux sandbox that unshares the PID namespace sees a live outside pusher as gone: TTL only
        now = self._plant(4242)
        meta = self.base / "git.lock/owner.json"
        meta.write_text(json.dumps({**json.loads(meta.read_text()), "pid_ns": "pid:[4026531836]"}))
        with mock.patch.object(lock, "_pid_ns", return_value="pid:[4026532999]"), \
                mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(self.base, "git", owner="other", now=now + 1)
            info = lock.acquire(self.base, "git", owner="other", now=now + 30 * 60)  # the TTL still frees it
        self.assertTrue(info["taken_over"])

    def test_holder_without_recorded_namespace_counts_as_alive_where_namespaces_exist(self):
        now = self._plant(4242)  # written by an older lock.py, or where there is no /proc
        with mock.patch.object(lock, "_pid_ns", return_value="pid:[4026531836]"), \
                mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(self.base, "git", owner="other", now=now + 1)

    @unittest.skipIf(os.name == "nt", "Windows never probes a pid: TTL only")
    def test_dead_holder_in_the_same_namespace_is_taken_over(self):
        with mock.patch.object(lock, "_pid_ns", return_value="pid:[4026531836]"):
            lock.acquire(self.base, "git", owner="pusher", pid_bound=True)
            on_disk = json.loads((self.base / "git.lock/owner.json").read_text())
            self.assertEqual(on_disk["pid_ns"], "pid:[4026531836]")
            with mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
                self.assertTrue(lock.acquire(self.base, "git", owner="other")["taken_over"])

    def test_unreadable_namespace_on_linux_never_matches(self):
        # no /proc inside a Linux sandbox: None on both sides proves nothing about sharing a namespace
        now = self._plant(4242)
        with mock.patch.object(lock, "_pid_ns", return_value=None), \
                mock.patch.object(lock.sys, "platform", "linux"), \
                mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(self.base, "git", owner="other", now=now + 1)

    @unittest.skipIf(os.name == "nt", "Windows never probes a pid: TTL only")
    def test_no_namespaces_off_linux_trusts_the_probe(self):
        # macOS has no /proc: the Seatbelt probe (EPERM for live foreign pids) is what keeps live locks
        now = self._plant(4242)
        with mock.patch.object(lock, "_pid_ns", return_value=None), \
                mock.patch.object(lock.sys, "platform", "darwin"), \
                mock.patch.object(lock.os, "kill", side_effect=ProcessLookupError):
            self.assertTrue(lock.acquire(self.base, "git", owner="other", now=now + 1)["taken_over"])

    def test_windows_never_probes_a_pid(self):
        # os.kill(pid, 0) on Windows sends CTRL_C_EVENT: it must never be called on a holder
        with mock.patch.object(lock.os, "name", "nt"), mock.patch.object(lock.os, "kill") as kill:
            self.assertFalse(lock._pid_gone(4242))
        kill.assert_not_called()

    def test_pid_namespace_read_from_proc_or_none(self):
        with mock.patch.object(lock.os, "readlink", return_value="pid:[7]") as rl:
            self.assertEqual(lock._pid_ns(), "pid:[7]")
        rl.assert_called_once_with("/proc/self/ns/pid")
        with mock.patch.object(lock.os, "readlink", side_effect=FileNotFoundError):
            self.assertIsNone(lock._pid_ns())

    def test_lock_is_expired_exactly_at_its_ttl(self):
        t0 = 1_000_000.0
        lock.acquire(self.base, "push", owner="a", ttl_min=1, now=t0)
        info = lock.acquire(self.base, "push", owner="b", ttl_min=1, now=t0 + 60)
        self.assertTrue(info["taken_over"])

    def test_lock_just_past_ttl_is_taken_over(self):
        t0 = 1_000_000.0
        lock.acquire(self.base, "push", owner="a", ttl_min=30, now=t0)
        info = lock.acquire(self.base, "push", owner="b", ttl_min=30, now=t0 + 30 * 60 + 5)
        self.assertTrue(info["taken_over"])

    def test_takeover_rechecks_ttl_inside_the_guard(self):
        # between the first read and the guard, another taker retook the lock: it is fresh now
        t0 = 1_000_000.0
        lock.acquire(self.base, "push", owner="a", now=t0)
        stale = {"owner": "a", "pid": 1, "started_ts": t0 - 7200}
        fresh = {"owner": "c", "pid": 2, "started_ts": t0 + 990}
        reads = iter([stale, fresh, fresh, fresh])
        with mock.patch.object(lock, "_read", side_effect=lambda d: next(reads)):
            with self.assertRaises(lock.LockHeld):
                lock.acquire(self.base, "push", owner="b", now=t0 + 1000)


if __name__ == "__main__":
    unittest.main()
