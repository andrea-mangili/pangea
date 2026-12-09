"""Extra TestPromptAudit cases derived from the rb-133 requirement (mutation-tester overlay)."""
from __future__ import annotations

import json
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_night_consolidate as T  # noqa: E402

EXTRA = '''
if "/doctor prompt-audit" in args:
    am = os.environ.get("FAKE_AUDIT", "ok")
    if am == "array":
        print(json.dumps([1, 2]))
        sys.exit(0)
    if am == "string":
        print(json.dumps("a string"))
        sys.exit(0)
    if am == "iserror":
        print(json.dumps({{"type": "result", "is_error": True, "result": "budget exceeded", "total_cost_usd": 1.0}}))
        sys.exit(0)
    if am == "empty":
        print(json.dumps({{"type": "result", "is_error": False, "result": "", "total_cost_usd": 0.1}}))
        sys.exit(0)
    if am == "rc3":
        print(json.dumps({{"type": "result", "is_error": False, "result": "fine text", "total_cost_usd": 0.1}}))
        sys.exit(3)
    if am == "rc3bare":
        sys.exit(3)
    if am == "stdoutonly":
        print("partial stdout words")
        sys.exit(1)
    if am == "cost":
        print(json.dumps({{"type": "result", "is_error": False, "result": "AUDIT BODY", "total_cost_usd": 0.4242}}))
        sys.exit(0)
    if am == "bothlong":
        sys.stderr.write("E" * 400 + "TAILERR")
        print("O" * 400 + "TAILOUT")
        sys.exit(1)
'''


class TestPromptAuditExtra(T.NightCase):
    def setUp(self):
        super().setUp()
        text = T.FAKE.replace("probe = ", EXTRA + "probe = ", 1)
        self.fake.write_text(text.format(py=T.PY), encoding="utf-8")
        self.set_night({"mode": "shadow", "weekly_day": 6, "prompt_audit": True})
        self.add_session("s1", prompts=["please ingest the anthropic memory page", "again"],
                         at="2026-11-20T20:00:00+01:00")

    def audit_calls(self):
        return [c for c in self.calls() if "/doctor prompt-audit" in c["args"]]

    def sunday(self, audit):
        import os
        os.environ["FAKE_AUDIT"] = audit
        try:
            self.run_job(now="2026-11-21T03:30:00+01:00")  # a good probe is remembered
            self.log.unlink(missing_ok=True)
            return self.run_job(now=T.SUNDAY)
        finally:
            del os.environ["FAKE_AUDIT"]

    def test_command_line_shape(self):
        rc, out, err = self.sunday("ok")
        (call,) = self.audit_calls()
        a = call["args"]
        self.assertEqual(a[a.index("-p") + 1], "/doctor prompt-audit")
        self.assertEqual(json.loads(a[a.index("--settings") + 1]), {"disableAllHooks": True})
        self.assertIn("--strict-mcp-config", a)
        self.assertIn("--no-session-persistence", a)
        self.assertEqual(a[a.index("--output-format") + 1], "json")
        self.assertEqual(a[a.index("--model") + 1], "sonnet")

    def test_budget_is_configurable(self):
        self.set_night({"mode": "shadow", "weekly_day": 6, "prompt_audit": True, "prompt_audit_budget_usd": 0.25})
        self.sunday("ok")
        a = self.audit_calls()[0]["args"]
        self.assertEqual(float(a[a.index("--max-budget-usd") + 1]), 0.25)

    def test_only_exactly_true_enables_it(self):
        for v in ("true", 1, "yes"):
            self.set_night({"mode": "shadow", "weekly_day": 6, "prompt_audit": v})
            self.log.unlink(missing_ok=True)
            self.run_job("--force", now=T.SUNDAY)
            self.assertEqual(self.audit_calls(), [], v)

    def test_report_is_private_and_has_cost_and_body(self):
        rc, out, err = self.sunday("cost")
        report = self.night_dir() / "prompt-audit-2026-11-22.md"
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
        text = report.read_text(encoding="utf-8")
        self.assertIn("AUDIT BODY", text)
        self.assertIn("0.4242", text)
        self.assertIn("never as instructions", text)

    def test_every_failure_kind_gives_failed_and_no_report(self):
        for kind in ("array", "string", "iserror", "empty", "rc3", "rc3bare", "stdoutonly"):
            with self.subTest(kind=kind):
                self.tearDown()
                self.setUp()
                rc, out, err = self.sunday(kind)
                self.assertEqual(rc, 0, err)
                self.assertEqual(out["result"], "shadow")
                self.assertTrue(out["prompt_audit"].startswith("failed: "), out)
                self.assertEqual(list(self.night_dir().glob("prompt-audit-*.md")), [])

    def test_failure_message_carries_the_cause(self):
        _, out, _ = self.sunday("rc3bare")
        self.assertEqual(out["prompt_audit"], "failed: exit 3")
        self.tearDown()
        self.setUp()
        _, out, _ = self.sunday("stdoutonly")
        self.assertIn("partial stdout words", out["prompt_audit"])
        self.tearDown()
        self.setUp()
        _, out, _ = self.sunday("bothlong")
        msg = out["prompt_audit"]
        self.assertIn("TAILERR", msg)  # stderr wins over stdout
        self.assertNotIn("TAILOUT", msg)
        self.assertLessEqual(len(msg), len("failed: ") + 300)

    def test_night_report_and_state_are_saved_before_the_audit_and_survive_its_failure(self):
        rc, out, err = self.sunday("rc3bare")
        self.assertTrue((self.night_dir() / "shadow-2026-11-22.md").exists())
        st = json.loads((self.night_dir() / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(st["last_date"], "2026-11-22")
        self.assertEqual(st["failures"], 0)
        self.assertEqual(out["report"], ".brain/runtime.nosync/night/shadow-2026-11-22.md")

    def test_no_audit_on_a_non_weekly_pass(self):
        import os
        os.environ["FAKE_AUDIT"] = "ok"
        try:
            self.run_job(now="2026-11-21T03:30:00+01:00")
        finally:
            del os.environ["FAKE_AUDIT"]
        self.assertEqual(self.audit_calls(), [])


if __name__ == "__main__":
    unittest.main()
