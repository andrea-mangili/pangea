"""Acceptance tests for Pangea 0.3.70 R2.1 to R2.6: a shadow night job promotes itself to live.

Requirement: projects/brain-system/init-prompt-v0/proposals/self-maintenance-on-0370-requirement.md § R2.
Written before the code, from the requirement only. Temp brain with a git repository, a stub `claude`,
a stub brain_push.py that logs its arguments (the helpers of test_night_consolidate.py). No network.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_night_promotion_0370.py -v
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_night_consolidate as tnc  # noqa: E402


class AcceptanceNightPromotionTests(tnc.NightCase):
    BLOCK = re.compile(r"```json brain-config[ \t]*\n(.*?)\n```", re.S)
    SUBJECT = "night: live after 2 good shadow nights"
    SUNDAYS = ("2026-11-22T03:30:00+01:00", "2026-11-29T03:30:00+01:00")  # weekly passes
    FAKE_EDIT = '''#!PYTHON
import json, os, subprocess, sys
args = sys.argv[1:]
sys.stdin.read()
if "--json-schema" not in args:
    print(json.dumps({"type": "result", "is_error": False, "result": "ok", "total_cost_usd": 0.001}))
    sys.exit(0)
root = os.environ["FAKE_ROOT"]
conf = root + "/.brain/config.md"
t = open(conf, encoding="utf-8").read()
a = t.index("\\n", t.index("```json")) + 1
z = t.index("```", a)
cfg = json.loads(t[a:z])
cfg.setdefault("night", {})["mode"] = os.environ["FAKE_SET_MODE"]
open(conf, "w", encoding="utf-8").write(t[:a] + json.dumps(cfg, indent=2) + "\\n" + t[z:])
ident = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
subprocess.run(["git", "-C", root, *ident, "add", ".brain/config.md"], check=True)
subprocess.run(["git", "-C", root, *ident, "commit", "-q", "-m", "owner sets the mode"], check=True)
ops = json.loads(open(os.environ["FAKE_OPS"], encoding="utf-8").read())
print(json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": ops,
                  "total_cost_usd": 0.12}))
'''

    def setUp(self):
        super().setUp()  # shadow mode, stub claude, empty ops
        push = self.b.root / tnc.PUSH_REL
        push.write_text(tnc.FAKE_PUSH.format(py=tnc.PY), encoding="utf-8")
        push.chmod(0o755)
        self.snapshot()

    # helpers -------------------------------------------------------------------------------
    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.b.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *args], capture_output=True, text=True, check=True)

    def snapshot(self):
        """Commit the brain as it is: the config is clean until a test changes it."""
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "base")

    def fresh(self):
        self.tearDown()
        self.setUp()

    def parts(self):
        t = (self.b.root / ".brain" / "config.md").read_text(encoding="utf-8")
        m = self.BLOCK.search(t)
        return t[:m.start(1)], json.loads(m.group(1)), t[m.end(1):]

    def mode(self):
        night = self.parts()[1].get("night")
        return night.get("mode") if isinstance(night, dict) else None

    def state(self):
        f = self.night_dir() / "state.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}

    def count(self):
        return self.state().get("good_shadow", 0)

    def ts(self, n):
        return f"2026-11-{16 + n:02d}T03:30:00+01:00"  # night 1 is 2026-11-17 ... night 5 is 2026-11-21

    def night(self, n, kind="good", **kw):
        """A new ended session `g<n>` and a run on night n. kind: good, mixed, empty or rejected."""
        sid = f"g{n}"
        self.add_session(sid, prompts=[f"please ingest the anthropic memory page {sid}", "again"], skills=["llm-wiki"])
        good = self.good_op(evidence={"session": sid, "quote": f"ingest the anthropic memory page {sid}"})
        bad = self.good_op(evidence={"session": sid, "quote": "this quote appears nowhere in the session"})
        self.set_ops({"good": [good], "mixed": [good, bad], "empty": [], "rejected": [bad]}[kind])
        return self.run_job(now=self.ts(n), **kw)

    def config_pushes(self):
        return [a for a in self.pushes_logged() if ".brain/config.md" in a]

    def pushes_logged(self):
        f = self.work / "push.jsonl"
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def values_of(self, args, flag):
        return [args[i + 1] for i, a in enumerate(args) if a == flag and i + 1 < len(args)]

    def assert_promoted(self, out):
        self.assertIs(out.get("promoted"), True, out)
        self.assertEqual(self.mode(), "live")

    def assert_not_promoted(self, out):
        self.assertIsNot(out.get("promoted"), True, out)
        self.assertNotEqual(self.mode(), "live")

    # R2.1, R2.3, R2.4 ------------------------------------------------------------------------
    def test_first_good_night_is_counted_and_does_not_promote(self):
        """Breaks if a single good shadow night promotes, or if the count is not kept in state.json as `good_shadow`."""
        rc, out, err = self.night(1)
        self.assertEqual((rc, out["result"]), (0, "shadow"), err)
        self.assertEqual(self.state().get("good_shadow"), 1)
        self.assert_not_promoted(out)
        self.assertEqual(self.mode(), "shadow")
        self.assertEqual(self.config_pushes(), [])

    def test_the_second_good_night_promotes_and_commits_the_config_alone(self):
        """Breaks if promotion is missing, rewrites more than night.mode (other keys, text outside the JSON
        block), commits other files, uses another subject, omits `promoted`, or does not record promoted_at."""
        self.night(1)
        before_prefix, before_cfg, before_suffix = self.parts()
        rc, out, err = self.night(2)
        self.assertEqual((rc, out["result"]), (0, "shadow"), err)
        self.assert_promoted(out)
        prefix, cfg, suffix = self.parts()
        expected = json.loads(json.dumps(before_cfg))
        expected.setdefault("night", {})["mode"] = "live"
        self.assertEqual(cfg, expected)
        self.assertEqual((prefix, suffix), (before_prefix, before_suffix))
        (args,) = self.config_pushes()
        self.assertEqual(self.values_of(args, "--only"), [".brain/config.md"])
        subjects = self.values_of(args, "-m")
        self.assertTrue(subjects and subjects[0].startswith(self.SUBJECT), subjects)
        self.assertIn("2026-11-18", str(self.state().get("promoted_at")))

    def test_the_night_after_a_promotion_runs_live(self):
        """Breaks if the promotion is only reported: the next night must run with night.mode live."""
        self.night(1)
        self.night(2)
        rc, out, err = self.night(3)
        self.assertEqual((rc, out["result"]), (0, "live"), err)

    def test_a_mode_set_back_by_hand_after_a_promotion_is_never_promoted_again(self):
        """Breaks if the job promotes a second time after the owner put night.mode back to shadow (R2.5)."""
        self.night(1)
        self.assert_promoted(self.night(2)[1])
        self.set_night({"mode": "shadow"})
        self.snapshot()
        for n in (3, 4, 5):
            self.assert_not_promoted(self.night(n)[1])

    def test_a_missing_night_key_is_created_on_promotion(self):
        """Breaks if promotion needs an existing `night` object, or fails on the default-shadow brain
        that never had one."""
        self.set_night(None)
        self.snapshot()
        self.night(1)
        rc, out, err = self.night(2)
        self.assertEqual(rc, 0, err)
        self.assert_promoted(out)
        self.assertEqual(self.parts()[1]["night"]["mode"], "live")

    def test_a_night_object_without_mode_keeps_its_other_keys(self):
        """Breaks if promotion replaces the whole `night` object instead of setting its `mode`."""
        self.set_night({"prompt_audit": False})
        self.snapshot()
        self.night(1)
        rc, out, err = self.night(2)
        self.assertEqual(rc, 0, err)
        self.assert_promoted(out)
        self.assertEqual(self.parts()[1]["night"], {"prompt_audit": False, "mode": "live"})

    # R2.1: what counts as good ---------------------------------------------------------------
    def test_a_night_with_accepted_and_rejected_operations_is_good(self):
        """Breaks if any rejection makes a night bad (the rule is: at least one accepted, or none rejected)."""
        rc, out, err = self.night(1, kind="mixed")
        self.assertEqual((out["accepted"], out["rejected"]), (1, 1), out)
        self.assertEqual(self.count(), 1)
        rc, out, err = self.night(2)
        self.assert_promoted(out)

    def test_a_night_that_read_a_session_and_found_nothing_to_propose_is_good(self):
        """Breaks if a night with sessions >= 1 and zero operations (nothing rejected) does not count."""
        rc, out, err = self.night(1, kind="empty")
        self.assertEqual((out["result"], out["sessions"], out["accepted"], out["rejected"]), ("shadow", 1, 0, 0))
        self.assertEqual(self.count(), 1)

    # R2.2: resets and neutral results --------------------------------------------------------
    def test_a_night_that_rejected_every_operation_resets_the_count(self):
        """Breaks if an accepted == 0 and rejected >= 1 night keeps or raises the count."""
        self.night(1)
        rc, out, err = self.night(2, kind="rejected")
        self.assertEqual((out["accepted"], out["rejected"]), (0, 1), out)
        self.assertEqual(self.count(), 0)
        self.assert_not_promoted(self.night(3)[1])
        self.assertEqual(self.count(), 1)
        self.assert_promoted(self.night(4)[1])

    def test_a_failed_run_resets_the_count(self):
        """Breaks if a failed night leaves the count alone (two good nights with a failure between them
        would then promote)."""
        self.night(1)
        rc, out, err = self.night(2, mode="exit")
        self.assertEqual((rc, out["result"]), (1, "failed"))
        self.assertEqual(self.count(), 0)
        self.assert_not_promoted(self.night(3)[1])
        self.assert_promoted(self.night(4)[1])

    def neutral(self, event, good_night):
        self.night(1)
        self.assertEqual(self.count(), 1)
        event()
        self.assertEqual(self.count(), 1, "a night with nothing to read neither counts nor resets")
        self.assert_promoted(self.night(good_night)[1])

    def test_nothing_to_read_neither_counts_nor_resets(self):
        """Breaks if result `nothing` resets or raises the count."""
        def event():
            out = self.run_job(now=self.ts(2))[1]
            self.assertEqual(out["result"], "nothing")
        self.neutral(event, 3)

    def test_busy_neither_counts_nor_resets(self):
        """Breaks if result `busy` (an open session) resets or raises the count."""
        def event():
            open_session = self.add_session("open", prompts=["still working on it", "more"], end=False, age_s=600)
            self.assertEqual(self.run_job(now=self.ts(2))[1]["result"], "busy")
            open_session.unlink()
        self.neutral(event, 3)

    def test_done_today_neither_counts_nor_resets(self):
        """Breaks if result `done-today` (a second run the same day) resets or raises the count."""
        def event():
            self.assertEqual(self.run_job(now=self.ts(1))[1]["result"], "done-today")
        self.neutral(event, 2)

    def test_stopped_neither_counts_nor_resets(self):
        """Breaks if result `stopped` (STOP file) resets or raises the count."""
        def event():
            stop = self.night_dir() / "STOP"
            stop.write_text("", encoding="utf-8")
            self.assertEqual(self.run_job(now=self.ts(2))[1]["result"], "stopped")
            stop.unlink()
        self.neutral(event, 3)

    def test_early_catch_up_neither_counts_nor_resets(self):
        """Breaks if result `early` (a catch-up before 05:00) resets or raises the count."""
        def event():
            rc, out, err = self.run_job("--catch-up", now=self.ts(2))
            self.assertEqual(rc, 0, err)
            self.assertTrue(out is None or out["result"] == "early", out)  # quiet results print nothing
        self.neutral(event, 3)

    def test_weekly_shadow_runs_that_read_no_session_never_count(self):
        """Breaks if a shadow run with sessions == 0 (a weekly pass over an empty week) counts as good:
        two of them would promote a brain that has learned nothing."""
        for when in self.SUNDAYS:
            rc, out, err = self.run_job(now=when)
            self.assertEqual((rc, out["result"], out["sessions"]), (0, "shadow", 0), err)
            self.assertEqual(self.count(), 0)
            self.assert_not_promoted(out)
        self.assertEqual(self.config_pushes(), [])

    # R2.5: no promotion over someone else's work ---------------------------------------------
    def test_a_dirty_config_defers_the_promotion_and_the_next_good_night_tries_again(self):
        """Breaks if promotion overwrites or commits a config with uncommitted changes, drops the count,
        omits `promotion: deferred...`, or gives up for good after one deferral."""
        self.night(1)
        config = self.b.root / ".brain" / "config.md"
        config.write_text(config.read_text(encoding="utf-8") + "\nOwner note, not committed yet.\n", encoding="utf-8")
        rc, out, err = self.night(2)
        self.assertEqual(rc, 0, err)
        self.assertTrue(str(out.get("promotion", "")).startswith("deferred"), out)
        self.assert_not_promoted(out)
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.config_pushes(), [])
        self.assertIn("Owner note, not committed yet.", config.read_text(encoding="utf-8"))
        self.git("add", ".brain/config.md")
        self.git("commit", "-q", "-m", "owner note")
        rc, out, err = self.night(3)
        self.assert_promoted(out)
        self.assertEqual(len(self.config_pushes()), 1)

    def test_a_mode_set_by_hand_before_the_write_always_wins(self):
        """Breaks if promotion overwrites a night.mode (off, or a hand-set value) that differs from shadow
        at write time, e.g. an owner who switched the job off while the second good night was running."""
        for value in ("off", "live"):
            with self.subTest(mode=value):
                self.fresh()
                self.night(1)
                edit = self.work / "claude"
                edit.write_text(self.FAKE_EDIT.replace("PYTHON", tnc.PY), encoding="utf-8")
                edit.chmod(0o755)
                env = {"FAKE_ROOT": str(self.b.root), "FAKE_SET_MODE": value}
                with mock.patch.dict(os.environ, env):
                    rc, out, err = self.night(2)
                self.assertEqual(rc, 0, err)
                self.assertEqual(self.mode(), value)
                self.assertIsNot(out.get("promoted"), True, out)
                self.assertEqual(self.config_pushes(), [])

    # R2.6: a refused commit --------------------------------------------------------------------
    def test_a_refused_commit_leaves_the_config_live_and_reports_the_error(self):
        """Breaks if a refused brain_push rolls the config change back, or is not reported as
        `promotion_commit_error` (the next session's close would never know to commit it)."""
        self.night(1)
        rc, out, err = self.night(2, push="fail")
        self.assertEqual(rc, 0, err)
        self.assertIn("promotion_commit_error", out)
        self.assertEqual(self.mode(), "live")


if __name__ == "__main__":
    unittest.main()
