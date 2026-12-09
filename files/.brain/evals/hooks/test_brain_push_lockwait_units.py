"""Fast unit tests of brain_push.cmd_run's wait loop: fake lock, fake clock, stubbed _run."""

import contextlib
import io
import json
import os
import sys
import types
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude/skills/daily-journal/scripts"))

import brain_push  # noqa: E402

REAL_LOCK_HELD = brain_push.lock.LockHeld


class TestCmdRunWaitLoop(unittest.TestCase):
    BASE = "BASE-SENTINEL"

    def setUp(self):
        self.clock = 1024.0  # a monotonic clock does not start at 0; 1024 keeps the floats exact
        self.sleeps = []
        self.acquires = []
        self.releases = []
        self.run_calls = []
        self.fail_times = 0  # how many acquires raise LockHeld before one succeeds
        self.run_raises = None
        self.holder = {"name": "git", "owner": "other-session", "pid": 4242}

        def acquire(base, name, owner="", **kw):
            self.acquires.append((base, name, owner, kw))
            if len(self.acquires) <= self.fail_times:
                raise REAL_LOCK_HELD(self.holder)
            return {"name": name, "owner": owner}

        def release(base, name, owner=""):
            self.releases.append((base, name, owner))
            return True

        def run(root, cfg, a, waited_s=0.0):
            self.run_calls.append(waited_s)
            if self.run_raises:
                raise self.run_raises
            return 0

        fake_lock = types.SimpleNamespace(
            LockHeld=REAL_LOCK_HELD, acquire=acquire, release=release,
            locks_dir=lambda root: self.BASE)

        def sleep(s):
            self.sleeps.append(s)
            self.clock += s

        fake_time = types.SimpleNamespace(monotonic=lambda: self.clock, sleep=sleep)
        saved = {k: getattr(brain_push, k) for k in ("lock", "time", "_run", "LOCK_WAIT_S", "LOCK_POLL_S")}

        def restore():
            for k, v in saved.items():
                setattr(brain_push, k, v)

        self.addCleanup(restore)
        brain_push.lock, brain_push.time, brain_push._run = fake_lock, fake_time, run

    def cfg(self, wait, poll):
        brain_push.LOCK_WAIT_S, brain_push.LOCK_POLL_S = wait, poll

    def call(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = brain_push.cmd_run("ROOT", {}, None)
        text = buf.getvalue()
        return code, (json.loads(text) if text.strip() else None)

    def test_free_lock_runs_once_without_sleeping(self):
        self.cfg(10, 5)
        code, _ = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(self.sleeps, [])
        self.assertEqual(self.run_calls, [0.0])
        self.assertEqual(len(self.acquires), 1)

    def test_acquire_arguments_and_release_with_the_same_owner(self):
        self.cfg(10, 5)
        self.call()
        base, name, owner, kw = self.acquires[0]
        self.assertEqual((base, name), (self.BASE, "git"))
        self.assertEqual(owner, f"brain_push-{os.getpid()}")
        self.assertIs(kw.get("pid_bound"), True)
        self.assertEqual(self.releases, [(self.BASE, "git", owner)])

    def test_retries_only_the_acquire_then_runs_once_with_waited(self):
        self.cfg(100, 0.375)
        self.fail_times = 2
        code, _ = self.call()
        self.assertEqual(code, 0)
        self.assertEqual(len(self.acquires), 3)
        self.assertEqual(self.sleeps, [0.375, 0.375])
        self.assertEqual(self.run_calls, [0.8])  # 0.75 waited, rounded to one decimal
        self.assertEqual(len(self.releases), 1)

    def test_sleep_is_capped_by_the_remaining_wait(self):
        self.cfg(7, 5)
        self.fail_times = 10 ** 6
        code, res = self.call()
        self.assertEqual(code, 1)
        self.assertEqual(self.sleeps, [5, 2])

    def test_last_sleep_is_the_fraction_left_not_a_full_poll(self):
        self.cfg(1.5, 1)
        self.fail_times = 10 ** 6
        self.call()
        self.assertEqual(self.sleeps, [1, 0.5])

    def test_refuses_exactly_when_the_wait_is_reached(self):
        self.cfg(10, 5)
        self.fail_times = 10 ** 6
        code, res = self.call()
        self.assertEqual(code, 1)
        self.assertEqual(self.sleeps, [5, 5])  # no extra zero-length retry at waited == LOCK_WAIT_S
        self.assertEqual(len(self.acquires), 3)

    def test_refusal_payload_and_no_run_no_release(self):
        self.cfg(1.75, 5)
        self.fail_times = 10 ** 6
        code, res = self.call()
        self.assertEqual(code, 1)
        self.assertEqual(res, {"ok": False, "mode": "run", "refused": "another commit/push is running",
                               "held": self.holder, "waited_s": 1.8})  # 1.75 rounded to one decimal
        self.assertEqual(self.run_calls, [])
        self.assertEqual(self.releases, [])

    def test_lock_released_when_run_raises(self):
        self.cfg(10, 5)
        self.run_raises = RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self.call()
        self.assertEqual(self.releases, [(self.BASE, "git", f"brain_push-{os.getpid()}")])


class TestRunCarriesWaited(unittest.TestCase):
    def test_failed_precheck_result_carries_waited_s_and_is_not_ok(self):
        saved = brain_push.precheck
        self.addCleanup(lambda: setattr(brain_push, "precheck", saved))
        brain_push.precheck = lambda root, cfg, eh, only: (
            [{"ok": False, "check": "switch", "detail": "off"}], {"git_mode": "m"})
        buf = io.StringIO()
        args = types.SimpleNamespace(expect_head=None, only=None)
        with contextlib.redirect_stdout(buf):
            code = brain_push._run("ROOT", {}, args, 2.5)
        res = json.loads(buf.getvalue())
        self.assertEqual(code, 1)
        self.assertIs(res["ok"], False)
        self.assertEqual(res["waited_s"], 2.5)
        self.assertIs(res["pushed"], False)
        self.assertIsNone(res["commit"])
        self.assertEqual(res["problems"], ["switch: off"])


if __name__ == "__main__":
    unittest.main()
