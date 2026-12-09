"""Extra tests for night_consolidate.topics_step, written from the requirement (mutation audit 2026-11-26)."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_night_topics_unit as T  # noqa: E402

NC = T.NC


class TopicsStepExtra(T.TopicsStep):
    def test_extra_facts_not_a_list_stops_early_naming_the_output(self):
        self.put("facts.json", '{"oops": 1}')
        out = self.step()
        self.assertEqual(out["named"], False)
        self.assertEqual(out["new"], 0)
        self.assertTrue(out["error"].startswith("facts failed: "))
        self.assertIn("oops", out["error"])
        self.assertIsNone(self.asked)
        self.assertEqual(self.calls(), ["facts"])

    def test_extra_refused_answer_error_carries_the_reason(self):
        self.put("assign_rc", "1")
        out = self.step(answer=[{"slug": "t", "title": "x", "scope_line": "y", "ids": ["a"]}])
        self.assertTrue(out["error"].startswith("topic answer refused: "))
        self.assertIn("bad slug", out["error"])

    def test_extra_build_failure_is_reported_and_keeps_the_earlier_error(self):
        (self.root / "build_text").mkdir()  # the fake build then crashes: exit 1
        out = self.step(claude=None)
        self.assertTrue(out["error"].startswith("build: "), out["error"])
        self.put("assign_rc", "1")
        out = self.step(answer=[{"slug": "t", "title": "x", "scope_line": "y", "ids": ["a"]}])
        self.assertTrue(out["error"].startswith("topic answer refused"), out["error"])

    def test_extra_git_status_failure_returns_counts_and_keeps_first_error(self):
        real = subprocess.run

        def flaky(args, *a, **kw):
            if args[0] == "git":
                raise subprocess.TimeoutExpired(args, 1)
            return real(args, *a, **kw)
        with mock.patch.object(NC.subprocess, "run", side_effect=flaky):
            out = self.step(claude=None)
        self.assertEqual(out["named"], False)
        self.assertEqual(out["new"], 3)
        self.assertTrue(out["error"])
        self.assertIsNone(self.pushed)
        self.put("assign_rc", "1")
        with mock.patch.object(NC.subprocess, "run", side_effect=flaky):
            out = self.step(answer=[{"slug": "t", "title": "x", "scope_line": "y", "ids": ["a"]}])
        self.assertTrue(out["error"].startswith("topic answer refused"), out["error"])
        self.assertEqual(out["new"], 3)

    def test_extra_malformed_entries_in_the_old_map_are_ignored(self):
        self.topics_json({"str-topic": "text", "no-ids": {"title": "NoIds"},
                          "good": {"title": "Good", "scope_line": "s", "ids": ["a"]}})
        out = self.step(answer=[{"slug": "good", "title": "Good", "scope_line": "s", "ids": ["a", "b", "c"]}])
        self.assertEqual(out["new"], 2)
        self.assertIsNone(out["error"])
        self.assertNotIn("str-topic", self.asked["prompt"])
        self.assertNotIn("NoIds", self.asked["prompt"])

    def test_extra_current_topic_title_is_bounded_and_prompt_keeps_unicode(self):
        self.topics_json({"t": {"title": "Caffè " + "T" * 120, "scope_line": "s" * 300, "ids": ["a"]}})
        self.step(answer=[{"slug": "t", "title": "T", "scope_line": "s", "ids": ["a", "b", "c"]}])
        p = self.asked["prompt"]
        self.assertIn("Caffè", p)  # not escaped to è
        self.assertNotIn("T" * 100, p)  # title cut to 80 characters
        self.assertNotIn("s" * 161, p)  # scope line cut to 160

    def test_extra_prompt_states_the_topic_limits(self):
        self.step(answer=[])
        self.assertIn("at most 12 topics", self.asked["prompt"])
        self.assertIn("fewer than 3", self.asked["prompt"])

    def test_extra_worker_error_text_is_bounded(self):
        out = self.step(ask_error="x" * 500)
        self.assertLessEqual(len(out["error"]), 301)
        self.assertGreater(len(out["error"]), 200)


if __name__ == "__main__":
    unittest.main()
