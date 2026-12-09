"""Pangea 0.3.64 round-6 fix S9: an update whose tests give no verdict (no test ran, or a bare exit code with no
test id) never compares as "not worse", even when the old tree gives the same key (independent review,
2026-12-08). A real test id that failed before and still fails stays "not worse"."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pangea_update import PangeaBase, git, pu  # noqa: E402


class NoVerdictIsAlwaysWorse(PangeaBase):
    def stub(self, *results):
        """failing_tests gives results in order: the new tree's run, then the old tree's."""
        queue = list(results)
        orig = pu.failing_tests
        pu.failing_tests = lambda tree, env=None: queue.pop(0)
        self.addCleanup(setattr, pu, "failing_tests", orig)

    def run_update(self):
        self.release("1.0.0", self.v1)
        self.install()
        head = git(self.brain, "rev-parse", "HEAD")
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        return head, self.update()

    def assert_not_applied(self, head, r):
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertEqual(self.lock()["version"], "1.0.0")
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)

    def test_no_test_ran_before_and_after_fails(self):
        self.stub({("suite", "no test ran")}, {("suite", "no test ran")})
        self.assert_not_applied(*self.run_update())

    def test_the_same_bare_exit_before_and_after_fails(self):
        self.stub({("suite", "exit 7")}, {("suite", "exit 7")})
        self.assert_not_applied(*self.run_update())

    def test_an_old_real_failure_still_failing_applies(self):
        t = ("test_a", "test_k.T.test_a")
        self.stub({t}, {t})
        _, r = self.run_update()
        self.assertNotEqual(r["result"], "failed", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")


if __name__ == "__main__":
    unittest.main()
