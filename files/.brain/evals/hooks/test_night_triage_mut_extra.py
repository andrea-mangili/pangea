"""Extra tests (mutation round 3) for night_consolidate.py: error pass import errors and the alone-commit of
the review file (evals-observability R7)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_error_triage as base  # noqa: E402

FAIL_PUSH = r'''#!{py}
import json, os, sys
with open(os.environ["FAKE_PUSH_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
print(json.dumps({{"ok": False, "problems": ["lint refused"]}}))
sys.exit(1)
'''


class NightErrorPassExtraTests(base.AcceptanceErrorTriageTests):
    def live_review_night(self, fail=False):
        self.two("boom happened", where="done")
        self.set_cfg("night", {"mode": "live"})
        self.init_git()
        if fail:
            p = self.root / self.PUSH
            p.write_text(FAIL_PUSH.format(py=base.PY), encoding="utf-8")
            p.chmod(0o755)
        else:
            self.install_push()
        return self.night("--force")

    def test_a_broken_error_triage_import_is_recorded_each_night(self):
        (self.root / self.SCRIPT).write_text("import zz_module_that_does_not_exist_q1\n", encoding="utf-8")
        rc, out, err = self.night("--force")
        self.assertEqual(rc, 0, err)
        self.assertIn("error_triage_error", out)
        self.assertIn("ModuleNotFoundError", out["error_triage_error"])
        self.assertIn("zz_module_that_does_not_exist_q1", out["error_triage_error"])
        self.assertNotIn("error_triage", out)
        self.assertEqual(out["result"], "nothing")

    def test_an_absent_error_triage_script_is_silent(self):
        (self.root / self.SCRIPT).unlink()
        rc, out, err = self.night("--force")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("error_triage_error", out)
        self.assertNotIn("error_triage", out)
        self.assertEqual(out["result"], "nothing")

    def test_alone_commit_success_is_reported_without_an_error(self):
        rc, out, err = self.live_review_night()
        self.assertEqual(rc, 0, err)
        self.assertIs(out["error_triage_committed"], True)
        self.assertNotIn("error_triage_commit_error", out)

    def test_alone_commit_failure_is_reported_with_the_reason(self):
        rc, out, err = self.live_review_night(fail=True)
        self.assertEqual(rc, 0, err)
        self.assertIs(out["error_triage_committed"], False)
        self.assertIn("error_triage_commit_error", out)
        self.assertIn("lint refused", json.dumps(out["error_triage_commit_error"]))


for _n in [n for n in dir(base.AcceptanceErrorTriageTests) if n.startswith("test_")]:
    setattr(NightErrorPassExtraTests, _n, None)

if __name__ == "__main__":
    unittest.main()
