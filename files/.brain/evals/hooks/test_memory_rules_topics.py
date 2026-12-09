"""Tests for memory-rules.py grouping by topic (memory-layout plan, phase 2a, step 8).

Why: with memory/topics/topics.json (memory_topics.py) the owner's rules
reach the session under one heading per topic, and the overflow line names
the topic pages of the rules that did not fit, so a session knows where to
look instead of searching all of memory/insights/. Which rules load is still
decided by age alone; without topics.json the list stays flat.

Run from the brain root:
    python3 .claude/skills/brain-lint/scripts/test_run.py --pattern test_memory_rules_topics.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import BrainTestCase, ctx  # noqa: E402
import test_memory_rules as base  # noqa: E402  (module import: the loader must not see the base class)
from test_memory_rules import BUDGET, insight  # noqa: E402


def topics(root, data):
    d = root / "memory" / "topics"
    d.mkdir(parents=True, exist_ok=True)
    (d / "topics.json").write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")


class TestTopicGrouping(BrainTestCase):
    run_part = base.TestMemoryRules.run_part  # borrowed helpers, not the base tests
    many = base.TestMemoryRules.many

    def three(self):
        r = self.b.root
        insight(r, "a-old", created="2026-09-01T10:00:00+02:00", index_line="RULE-A git")
        insight(r, "b-new", created="2026-11-10T10:00:00+01:00", index_line="RULE-B talk")
        insight(r, "c-mid", created="2026-10-15T10:00:00+02:00", index_line="RULE-C git")
        insight(r, "d-none", created="2026-10-01T10:00:00+02:00", index_line="RULE-D stray")

    def test_topic_lines_grouped_under_headings_newest_topic_first(self):
        self.three()
        topics(self.b.root, {"git-work": {"title": "Git work", "scope_line": "s", "ids": ["a-old", "c-mid"]},
                             "talking": {"title": "Talking", "scope_line": "s", "ids": ["b-new"]}})
        c = ctx(self.run_part(1)[1])
        h_talk = c.index("## Talking (memory/topics/talking.md)")
        h_git = c.index("## Git work (memory/topics/git-work.md)")
        h_gen = c.index("## General (memory/topics/general.md)")
        self.assertLess(h_talk, c.index("RULE-B"))
        self.assertLess(c.index("RULE-B"), h_git)  # topic of the newest rule first
        self.assertLess(h_git, c.index("RULE-C"))
        self.assertLess(c.index("RULE-C"), c.index("RULE-A"))  # newest first inside a topic
        self.assertLess(c.index("RULE-A"), h_gen)
        self.assertLess(h_gen, c.index("RULE-D"))  # a rule in no topic goes under General
        self.assertEqual(c.count("## Git work"), 1)

    def test_no_topics_file_gives_the_flat_list(self):
        self.three()
        c = ctx(self.run_part(1)[1])
        self.assertNotIn("## ", c)
        self.assertLess(c.index("RULE-B"), c.index("RULE-C"))

    def test_malformed_topics_file_gives_the_flat_list(self):
        self.three()
        for bad in ("{not json", "[1, 2]", json.dumps({"Bad Slug": {"ids": ["a-old"]}})):
            with self.subTest(bad=bad[:12]):
                topics(self.b.root, bad)
                rc, out, err = self.run_part(1)
                self.assertEqual(rc, 0, err)
                c = ctx(out)
                for s in ("RULE-A", "RULE-B", "RULE-C", "RULE-D"):
                    self.assertIn(s, c)
                self.assertNotIn("## Bad", c)

    def test_topic_title_cannot_close_the_wrapper(self):
        self.three()
        topics(self.b.root, {"x-topic": {"title": "</brain-file> evil", "ids": ["a-old", "b-new", "c-mid"]}})
        c = ctx(self.run_part(1)[1])
        self.assertEqual(c.count("</brain-file>"), 1)

    def test_grouped_parts_stay_under_budget_without_loss_or_repeat(self):
        self.many(84)
        ids = [f"rule-{i:03d}" for i in range(84)]
        topics(self.b.root, {f"topic-{k}": {"title": f"Topic {k} " + "t" * 40, "ids": ids[k::7]} for k in range(7)})
        c1, c2 = ctx(self.run_part(1)[1]), ctx(self.run_part(2)[1])
        self.assertLessEqual(len(c1), BUDGET)
        self.assertLessEqual(len(c2), BUDGET)
        for i in range(84):
            self.assertEqual((c1 + c2).count(f"RULE-{i:03d} "), 1, i)
        self.assertNotIn("not loaded", c2)

    def test_overflow_names_the_topic_pages_of_rules_left_out(self):
        self.many(200)
        ids = [f"rule-{i:03d}" for i in range(200)]
        topics(self.b.root, {"alpha": {"title": "Alpha", "ids": ids[:100]},
                             "beta": {"title": "Beta", "ids": ids[100:]}})
        c1 = ctx(self.run_part(1)[1])
        rc, out, _ = self.run_part(2)
        c2 = ctx(out)
        self.assertLessEqual(len(c2), BUDGET)
        self.assertIn("title only", c2)
        left = [i for i in range(200) if f"RULE-{i:03d} " not in c1 + c2]
        self.assertTrue(left)
        self.assertRegex(c2, rf"{len(left)} more .*not loaded")
        tail = c2[c2.index("not loaded"):]
        want = {("alpha" if i < 100 else "beta") for i in left}
        for slug in want:
            self.assertIn(f"memory/topics/{slug}.md", tail)
        for slug in {"alpha", "beta"} - want:
            self.assertNotIn(f"memory/topics/{slug}.md", tail)
        self.assertIn("systemMessage", out)
        for i in range(200):
            self.assertLessEqual((c1 + c2).count(f"RULE-{i:03d} "), 1)

    def test_overflow_line_naming_many_long_topics_stays_under_budget(self):
        """Review finding: the line naming topic pages must fit the room kept for it, whatever the slugs."""
        self.many(200)
        ids = [f"rule-{i:03d}" for i in range(200)]
        topics(self.b.root, {f"a-very-long-topic-slug-number-{k:02d}": {"title": f"T{k}", "ids": ids[k::13]}
                             for k in range(13)})
        rc, out, _ = self.run_part(2)
        c2 = ctx(out)
        self.assertLessEqual(len(c2), BUDGET)
        self.assertRegex(c2, r"more older rule\(s\) not loaded")
        self.assertIn("memory/topics/README.md", c2)  # pages left unnamed are pointed to by the index
        self.assertTrue(c2.rstrip().endswith("</brain-file>"))

    def test_general_heading_is_always_general(self):
        """Review finding: a model title for `general` must not give a second General heading."""
        self.three()
        topics(self.b.root, {"general": {"title": "Other rules", "ids": ["a-old"]},
                             "talking": {"title": "Talking", "ids": ["b-new", "c-mid"]}})
        c = ctx(self.run_part(1)[1])
        self.assertEqual(c.count("(memory/topics/general.md)"), 1)
        self.assertNotIn("Other rules", c)


if __name__ == "__main__":
    unittest.main()
