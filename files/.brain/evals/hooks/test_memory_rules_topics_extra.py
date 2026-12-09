"""Extra tests for memory-rules.py topic grouping, written from the requirement (mutation audit 2026-11-26)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import ctx  # noqa: E402
import test_memory_rules_topics as tg  # noqa: E402


class TestTopicGroupingExtra(tg.TestTopicGrouping):
    def test_extra_symlinked_topics_file_gives_the_flat_list(self):
        self.three()
        d = self.b.root / "memory" / "topics"
        d.mkdir(parents=True, exist_ok=True)
        real = d / "real.json"
        real.write_text(json.dumps({"git-work": {"title": "Git work", "ids": ["a-old", "c-mid"]}}), encoding="utf-8")
        (d / "topics.json").symlink_to(real)
        rc, out, err = self.run_part(1)
        self.assertEqual(rc, 0, err)
        c = ctx(out)
        self.assertIn("RULE-A", c)
        self.assertNotIn("## ", c)

    def test_extra_oversized_topics_file_gives_the_flat_list(self):
        self.three()
        data = json.dumps({"git-work": {"title": "Git work", "ids": ["a-old", "c-mid"]}})
        tg.topics(self.b.root, data + " " * 300000)  # valid JSON, far over the size cap
        c = ctx(self.run_part(1)[1])
        self.assertIn("RULE-A", c)
        self.assertNotIn("## ", c)

    def test_extra_part_out_of_range_loads_nothing(self):
        self.three()
        for part in (0, 3):
            with self.subTest(part=part):
                rc, out, _ = self.run_part(part)
                self.assertEqual(rc, 0)
                self.assertEqual(out, {})

    def test_extra_exactly_two_pages_means_no_overflow_and_no_title_only(self):
        self.many(84)  # the two-part shape: everything fits in full
        for with_topics in (False, True):
            if with_topics:
                ids = [f"rule-{i:03d}" for i in range(84)]
                tg.topics(self.b.root, {"alpha": {"title": "Alpha", "ids": ids[:40]},
                                        "beta": {"title": "Beta", "ids": ids[40:]}})
            with self.subTest(topics=with_topics):
                c1, c2 = ctx(self.run_part(1)[1]), ctx(self.run_part(2)[1])
                self.assertNotIn("title only", c1 + c2)
                self.assertNotIn("not loaded", c1 + c2)

    def test_extra_title_only_note_only_in_the_last_part(self):
        self.many(200)
        for with_topics in (False, True):
            if with_topics:
                ids = [f"rule-{i:03d}" for i in range(200)]
                tg.topics(self.b.root, {"alpha": {"title": "Alpha", "ids": ids}})
            with self.subTest(topics=with_topics):
                self.assertNotIn("title only", ctx(self.run_part(1)[1]))
                self.assertIn("title only", ctx(self.run_part(2)[1]))


if __name__ == "__main__":
    unittest.main()
