"""Extra tests for night_consolidate.merge_step / merged_lately (mutation survivors)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_night_merge_unit import FAKE, MERGE_REL, NC, MergeStep, PY  # noqa: E402

# Fake whose `facts` call fails, with output on stdout and/or stderr.
FAILING_FACTS = f"""#!{PY}
import os, sys
root = sys.argv[sys.argv.index('--root') + 1]
sys.stdout.write(open(os.path.join(root, 'f_out')).read())
sys.stderr.write(open(os.path.join(root, 'f_err')).read())
sys.exit(1)
"""


class MergeStepExtra(MergeStep):
    def test_extra_facts_failure_stdout(self):
        self.put(MERGE_REL, FAILING_FACTS)
        self.put("f_out", "oops")
        self.put("f_err", "")
        out = self.step()
        self.assertEqual(out, {"merged": 0, "refused": 0, "error": "facts failed: oops"})
        self.assertIsNone(self.asked)

    def test_extra_facts_failure_stderr_only(self):
        self.put(MERGE_REL, FAILING_FACTS)
        self.put("f_out", "")
        self.put("f_err", "bad thing")
        out = self.step()
        self.assertEqual(out, {"merged": 0, "refused": 0, "error": "facts failed: bad thing"})

    def test_extra_facts_failure_text_is_bounded(self):
        self.put(MERGE_REL, FAILING_FACTS)
        self.put("f_out", "y" * 500)
        self.put("f_err", "")
        out = self.step()
        self.assertEqual(len(out["error"]), 201)  # "facts failed: " + 186 chars cut at 200, then an ellipsis
        self.assertTrue(out["error"].endswith("…"))

    def test_extra_facts_not_a_list(self):
        self.put("facts.json", json.dumps({"a": 1}))
        out = self.step()
        self.assertEqual(out["merged"], 0)
        self.assertEqual(out["refused"], 0)
        self.assertTrue(out["error"].startswith("facts failed:"), out)

    def test_extra_script_failure_counts_zero_and_truncates(self):
        long = "x" * 400
        self.out({"ok": False, "error": long})
        self.put("merge_rc", "2")
        out = self.step(merges=[{"survivor": "a", "merged": ["b"], "reason": "r"}])
        self.assertEqual(out["merged"], 0)
        self.assertEqual(out["refused"], 0)
        self.assertEqual(len(out["error"]), 301)  # 300 chars then an ellipsis
        self.assertTrue(out["error"].endswith("…"))
        self.assertIsNone(self.pushed)

    def test_extra_script_ok_false_with_rc_zero_is_an_error(self):
        self.out({"ok": False, "error": "nope"})
        out = self.step(merges=[{"survivor": "a", "merged": ["b"], "reason": "r"}])
        self.assertEqual((out["merged"], out["refused"]), (0, 0))
        self.assertIn("nope", out["error"])

    def test_extra_prompt_carries_the_caps(self):
        self.step()
        # the worker is told: at most 5 groups, at most 4 merged each (the script's own caps)
        self.assertIn("At most 5 merges, at most 4 merged per survivor", " ".join(self.asked["prompt"].split()))

    def test_extra_merged_lately_returns_booleans(self):
        self.assertIs(NC.merged_lately({}, "2026-11-26"), False)
        self.assertIs(NC.merged_lately({"last_merge": "junk"}, "2026-11-26"), False)
        self.assertIs(NC.merged_lately({"last_merge": "2026-11-20"}, "2026-11-26"), True)
        self.assertIs(NC.merged_lately({"last_merge": "2026-11-19"}, "2026-11-26"), False)


if __name__ == "__main__":
    unittest.main()
