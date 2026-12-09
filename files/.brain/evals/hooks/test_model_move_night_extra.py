"""Unit tests for night_consolidate.model_watch / model_plan / shadow_run (Pangea plan item 43)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_model_move_stages import SRC, load  # noqa: E402

NIGHT = SRC / ".claude/skills/brain-memory/scripts/night_consolidate.py"
sys.path.insert(0, str(NIGHT.parent))  # memory_lint, observations: the script's own folder


class FakeWatch:
    def __init__(self, result=True, raises=False):
        self.calls = []
        self.result = result
        self.raises = raises

    def record_shadow(self, root, cfg, family, mid, trusted, shot):
        self.calls.append((root, cfg, family, mid, trusted, shot))
        if self.raises:
            raise RuntimeError("boom")
        return self.result

    def night_models(self, root, cfg, model):
        self.calls.append((root, cfg, model))
        return {"use": "pinned", "shadow": "sh", "family": "opus"}


class NightUnits(unittest.TestCase):
    def setUp(self):
        self.n = load(NIGHT, "night_extra_under_test")
        self.asked = []

    def fake_ask(self, data=None, raises=None):
        def ask(claude, s, prompt, *a, **k):
            self.asked.append((claude, s, prompt))
            if raises:
                raise raises
            return {"data": data, "cost": 0.25}
        self.n.ask = ask

    def test_model_watch_loads_the_sibling_module(self):
        mw = self.n.model_watch()
        self.assertTrue(callable(mw.night_models))
        self.assertTrue(callable(mw.record_shadow))

    def test_model_plan_without_the_module_leaves_the_model(self):
        self.n.model_watch = lambda: None
        self.assertEqual(self.n.model_plan(Path("/x"), {}, "opus"), {"use": "opus", "shadow": None, "family": None})

    def test_model_plan_asks_night_models(self):
        fw = FakeWatch()
        self.n.model_watch = lambda: fw
        out = self.n.model_plan(Path("/x"), {"a": 1}, "opus")
        self.assertEqual(out, {"use": "pinned", "shadow": "sh", "family": "opus"})
        self.assertEqual(fw.calls, [(Path("/x"), {"a": 1}, "opus")])

    def test_no_shadow_means_no_call_and_none(self):
        self.fake_ask(data={"operations": []})
        for plan in ({"shadow": None, "family": "opus"}, {"family": "opus"}, {"shadow": "", "family": "opus"}):
            self.assertIsNone(self.n.shadow_run(Path("/x"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, lambda o: ([], [])))
        self.assertEqual(self.asked, [])

    def test_good_shadow_call_is_counted_and_recorded(self):
        fw = FakeWatch(result=True)
        self.n.model_watch = lambda: fw
        self.fake_ask(data={"operations": ["a", "b", "c"]})
        seen_ops = []

        def check(ops):
            seen_ops.append(ops)
            return ["ok1", "ok2"], ["bad"]

        plan = {"use": "pinned", "shadow": "claude-opus-5-6", "family": "opus"}
        trusted = {"accepted": 5, "rejected": 0}
        out = self.n.shadow_run(Path("/r"), {"cfg": 1}, Path("/c"), {"model": "claude-opus-5-5", "k": 7}, plan,
                                "the prompt", trusted, check)
        self.assertEqual(seen_ops, [["a", "b", "c"]])
        claude, s, prompt = self.asked[0]
        self.assertEqual((claude, s["model"], s["k"], prompt), (Path("/c"), "claude-opus-5-6", 7, "the prompt"))
        self.assertEqual(out, {"ok": True, "accepted": 2, "rejected": 1, "cost": 0.25,
                               "model": "claude-opus-5-6", "recorded": True})
        root, cfg, family, mid, tr, shot = fw.calls[0]
        self.assertEqual((root, cfg, family, mid, tr), (Path("/r"), {"cfg": 1}, "opus", "claude-opus-5-6", trusted))
        self.assertEqual(shot, {"ok": True, "accepted": 2, "rejected": 1, "cost": 0.25})

    def test_recorded_follows_the_module_answer(self):
        fw = FakeWatch(result=False)
        self.n.model_watch = lambda: fw
        self.fake_ask(data={"operations": []})
        plan = {"shadow": "s", "family": "opus"}
        out = self.n.shadow_run(Path("/r"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, lambda o: ([], []))
        self.assertIs(out["recorded"], False)

    def test_failed_call_is_a_failed_record_with_a_bounded_one_line_error(self):
        fw = FakeWatch()
        self.n.model_watch = lambda: fw
        self.fake_ask(raises=RuntimeError("line one\nline two " + "x" * 400))
        plan = {"shadow": "s", "family": "opus"}
        out = self.n.shadow_run(Path("/r"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, lambda o: ([], []))
        self.assertIs(out["ok"], False)
        self.assertNotIn("\n", out["error"])
        self.assertTrue(out["error"].startswith("line one line two xxx"))
        self.assertLessEqual(len(out["error"]), 201)
        self.assertEqual((out["model"], out["recorded"]), ("s", True))
        self.assertNotIn("accepted", out)
        self.assertIs(fw.calls[0][5]["ok"], False)

    def test_malformed_answer_counts_as_a_failed_record(self):
        fw = FakeWatch()
        self.n.model_watch = lambda: fw
        self.fake_ask(data={})  # no "operations"
        plan = {"shadow": "s", "family": "opus"}
        out = self.n.shadow_run(Path("/r"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, lambda o: ([], []))
        self.assertIs(out["ok"], False)

    def test_check_ops_failure_counts_as_a_failed_record(self):
        fw = FakeWatch()
        self.n.model_watch = lambda: fw
        self.fake_ask(data={"operations": [1]})

        def bad(ops):
            raise ValueError("invalid")

        plan = {"shadow": "s", "family": "opus"}
        out = self.n.shadow_run(Path("/r"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, bad)
        self.assertIs(out["ok"], False)
        self.assertIn("invalid", out["error"])

    def test_without_the_module_nothing_is_recorded(self):
        self.n.model_watch = lambda: None
        self.fake_ask(data={"operations": []})
        plan = {"shadow": "s", "family": "opus"}
        out = self.n.shadow_run(Path("/r"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, lambda o: ([], []))
        self.assertIs(out["recorded"], False)
        self.assertIs(out["ok"], True)

    def test_a_raising_recorder_is_not_recorded_and_never_raises(self):
        fw = FakeWatch(raises=True)
        self.n.model_watch = lambda: fw
        self.fake_ask(data={"operations": []})
        plan = {"shadow": "s", "family": "opus"}
        out = self.n.shadow_run(Path("/r"), {}, Path("/c"), {"model": "m"}, plan, "p", {}, lambda o: ([], []))
        self.assertIs(out["recorded"], False)
        self.assertIs(out["ok"], True)


if __name__ == "__main__":
    unittest.main()
