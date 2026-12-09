"""Tests for memory_topics.py, one page per topic (memory-layout plan, phase 2a).

Why: {{OWNER}} (2026-11-26) wants memory/ readable by subject, with each brain
finding its own topics, and no rule ever lost while the layout changes. In
phase 2a the insight files stay the source of truth: topic pages are views
generated from them. The model names the topics; the script checks its answer
(every live memory exactly once) before anything is written.

Run from the brain root:
    python3 .brain/evals/hooks/test_memory_topics.py
"""
from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import SRC, LintCase  # noqa: E402
from test_memory_readme import note  # noqa: E402

TOPICS = SRC / ".claude/skills/brain-memory/scripts/memory_topics.py"
LIVE = ["pref-cv-001", "pref-cv-002", "pref-cv-003", "con-pay", "decision-x"]


class TopicsCase(LintCase):
    def setUp(self):
        super().setUp()
        self.f.empty_kernel()
        for p in (self.f.root / "memory").glob("README.md"):
            p.unlink()
        shutil.rmtree(self.f.root / "memory/topics", ignore_errors=True)  # the fixture copies the brain's own
        w = self.f.w
        w("memory/insights/pref-cv-001.md", note("pref-cv-001", title="CV: never cite a university exam",
                                                  scope="CV and cover letters"))
        w("memory/insights/pref-cv-002.md", note("pref-cv-002", title="CV: one page"))
        w("memory/insights/pref-cv-003.md", note("pref-cv-003", title="CV: | pipes | stay in one cell"))
        w("memory/insights/con-pay.md", note("con-pay", type_="constraint", title="Only countries with fair pay"))
        w("memory/insights/decision-x.md", note("decision-x", type_="decision-pointer"))
        w("memory/insights/old.md", note("old", status="superseded", title="OLD-MARK"))
        w("memory/insights/pref-secret.md", note("pref-secret", title="RESTRICTED-MARK", sens="restricted"))
        w("memory/archive/gone.md", note("gone", status="expired"))

    def run_(self, *extra):
        return self.f.run(TOPICS, *extra)

    def answer(self, topics):
        p = self.f.root / "answer.json"
        p.write_text(json.dumps(topics), encoding="utf-8")
        return str(p)

    def good(self):
        return {"cv-writing": {"title": "CV writing", "scope_line": "CVs and cover letters",
                               "ids": ["pref-cv-001", "pref-cv-002", "pref-cv-003"]},
                "general": {"title": "General", "scope_line": "Everything else", "ids": ["con-pay", "decision-x"]}}

    def topics_json(self):
        return self.f.root / "memory/topics/topics.json"

    def page(self, slug):
        return (self.f.root / f"memory/topics/{slug}.md").read_text(encoding="utf-8")


class TestFacts(TopicsCase):
    def test_lists_every_live_memory_once_and_nothing_else(self):
        rc, out = self.run_("facts")
        self.assertEqual(rc, 0, out)
        facts = json.loads(out)
        self.assertEqual(sorted(x["id"] for x in facts), sorted(LIVE))
        self.assertNotIn("OLD-MARK", out)
        self.assertNotIn("RESTRICTED-MARK", out)  # a restricted memory never reaches the model
        cv = next(x for x in facts if x["id"] == "pref-cv-001")
        self.assertEqual(cv["title"], "CV: never cite a university exam")
        self.assertEqual(cv["scope"], "CV and cover letters")
        self.assertEqual(cv["type"], "preference")


class TestAssign(TopicsCase):
    def test_a_valid_answer_is_only_checked_without_write(self):
        rc, out = self.run_("assign", "--from", self.answer(self.good()))
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.topics_json().exists())

    def test_a_valid_answer_is_written_with_write(self):
        rc, out = self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.assertEqual(rc, 0, out)
        data = json.loads(self.topics_json().read_text(encoding="utf-8"))
        self.assertEqual(sorted(data), ["cv-writing", "general"])

    def refused(self, topics, why):
        rc, out = self.run_("assign", "--from", self.answer(topics), "--write")
        self.assertNotEqual(rc, 0, out)
        self.assertIn(why, out)
        self.assertFalse(self.topics_json().exists())

    def test_a_missing_memory_refuses_the_whole_answer(self):
        t = self.good()
        t["general"]["ids"].remove("con-pay")
        self.refused(t, "con-pay")

    def test_a_memory_in_two_topics_is_refused(self):
        t = self.good()
        t["general"]["ids"].append("pref-cv-001")
        self.refused(t, "pref-cv-001")

    def test_an_unknown_or_dead_id_is_refused(self):
        t = self.good()
        t["general"]["ids"].append("old")
        self.refused(t, "old")

    def test_a_bad_slug_is_refused(self):
        t = self.good()
        t["CV Writing!"] = t.pop("cv-writing")
        self.refused(t, "CV Writing!")

    def test_a_topic_without_scope_line_is_refused(self):
        t = self.good()
        t["cv-writing"]["scope_line"] = ""
        self.refused(t, "cv-writing")

    def test_too_many_topics_are_refused(self):
        t = {"general": {"title": "General", "scope_line": "x", "ids": []}}
        for i in range(13):
            t[f"t-{i}"] = {"title": "T", "scope_line": "x", "ids": []}
        t["general"]["ids"] = list(LIVE)
        self.refused(t, "13 topics")

    def test_a_topic_under_three_memories_folds_into_general(self):
        t = {"pay": {"title": "Pay", "scope_line": "Salary", "ids": ["con-pay"]},
             "cv-writing": self.good()["cv-writing"],
             "general": {"title": "General", "scope_line": "Everything else", "ids": ["decision-x"]}}
        rc, out = self.run_("assign", "--from", self.answer(t), "--write")
        self.assertEqual(rc, 0, out)
        data = json.loads(self.topics_json().read_text(encoding="utf-8"))
        self.assertNotIn("pay", data)
        self.assertIn("con-pay", data["general"]["ids"])
        self.assertIn("pay", out)  # the fold is reported, never silent


class TestBuild(TopicsCase):
    def test_pages_hold_every_live_memory_exactly_once(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        rc, out = self.run_("build")
        self.assertEqual(rc, 0, out)
        cv, gen = self.page("cv-writing"), self.page("general")
        both = cv + gen
        for title in ("CV: never cite a university exam", "CV: one page", "Only countries with fair pay",
                      "Heading of decision-x"):
            self.assertEqual(both.count(title), 1, title)
        self.assertIn("CV: never cite", cv)
        self.assertNotIn("Only countries", cv)
        self.assertNotIn("OLD-MARK", both)
        self.assertNotIn("RESTRICTED-MARK", both)

    def test_a_page_is_a_table_rule_when_since_source(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        cv = self.page("cv-writing")
        self.assertIn("CVs and cover letters", cv)  # scope line first
        self.assertIn("| Rule | When it applies | Since | Source |", cv)
        row = next(l for l in cv.splitlines() if "never cite" in l)
        self.assertIn("CV and cover letters", row)
        self.assertIn("2026-09-01", row)
        self.assertIn("user-said", row)
        self.assertIn("../insights/pref-cv-001.md", row)

    def test_a_pipe_in_a_title_does_not_break_the_table(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        row = next(l for l in self.page("cv-writing").splitlines() if "pipes" in l)
        self.assertEqual(row.replace("\\|", "").count("|"), 5)

    def test_without_topics_everything_goes_to_general(self):
        rc, out = self.run_("build")
        self.assertEqual(rc, 0, out)
        gen = self.page("general")
        for title in ("CV: one page", "Only countries with fair pay"):
            self.assertIn(title, gen)

    def test_a_new_memory_after_assign_lands_in_general_and_is_counted(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.f.w("memory/insights/pref-new.md", note("pref-new", title="NEW-MARK"))
        rc, out = self.run_("build")
        self.assertEqual(rc, 0, out)
        self.assertIn("NEW-MARK", self.page("general"))
        self.assertIn("1 without a topic", out)

    def test_a_memory_dead_since_assign_leaves_its_page(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.f.w("memory/insights/pref-cv-002.md", note("pref-cv-002", status="superseded", title="CV: one page"))
        self.run_("build")
        self.assertNotIn("CV: one page", self.page("cv-writing"))

    def test_an_index_lists_topics_with_scope_and_count(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        idx = (self.f.root / "memory/topics/README.md").read_text(encoding="utf-8")
        self.assertIn("CV writing", idx)
        self.assertIn("CVs and cover letters", idx)
        self.assertIn("(3)", idx)
        self.assertIn("(cv-writing.md)", idx)

    def test_a_topic_dropped_by_a_new_assign_loses_its_page(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        everything = {"general": {"title": "General", "scope_line": "All", "ids": list(LIVE)}}
        self.run_("assign", "--from", self.answer(everything), "--write")
        self.run_("build")
        self.assertFalse((self.f.root / "memory/topics/cv-writing.md").exists())
        self.assertTrue((self.f.root / "memory/topics/topics.json").exists())

    def test_check_mode_reports_stale_pages_without_writing(self):
        rc, out = self.run_("build", "--check")
        self.assertNotEqual(rc, 0)
        self.assertFalse((self.f.root / "memory/topics/general.md").exists())
        self.run_("build")
        rc, out = self.run_("build", "--check")
        self.assertEqual(rc, 0, out)

    def test_a_malformed_topics_file_is_refused_cleanly_and_pages_stay(self):
        """The night job runs build: a bad map must fail with a message, never a traceback or a wipe."""
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        for bad in ("[1, 2]", '{"cv-writing": {"ids": 5}}', '{"cv-writing": {"ids": [["x"]]}}', "{not json"):
            self.topics_json().write_text(bad, encoding="utf-8")
            rc, out = self.run_("build")
            self.assertEqual(rc, 2, out)
            self.assertNotIn("Traceback", out)
            self.assertIn("topics.json", out)
            self.assertTrue((self.f.root / "memory/topics/cv-writing.md").exists(), bad)

    def test_readme_is_not_a_topic_slug(self):
        t = self.good()
        t["readme"] = t.pop("cv-writing")
        rc, out = self.run_("assign", "--from", self.answer(t), "--write")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("readme", out)

    def test_a_hand_written_file_with_a_generated_name_is_never_overwritten(self):
        self.f.w("memory/topics/general.md", "# My own notes\n")
        rc, out = self.run_("build")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("general.md", out)
        self.assertEqual(self.page("general"), "# My own notes\n")

    def test_a_non_utf8_file_in_topics_does_not_crash_build(self):
        (self.f.root / "memory/topics").mkdir(parents=True, exist_ok=True)
        (self.f.root / "memory/topics/binary.md").write_bytes(b"\xff\xfe\x00")
        rc, out = self.run_("build")
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.f.root / "memory/topics/binary.md").exists())

    def test_link_and_comment_syntax_in_titles_is_neutralised(self):
        self.f.w("memory/insights/pref-cv-002.md", note("pref-cv-002", title="CV] (x) <!-- hide"))
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        page = self.page("cv-writing")
        self.assertNotIn("<!-- hide", page.split("\n", 1)[1])  # only the generated marker opens a comment
        row = next(l for l in page.splitlines() if "hide" in l)
        self.assertIn("\\]", row)

    def test_build_is_deterministic(self):
        self.run_("assign", "--from", self.answer(self.good()), "--write")
        self.run_("build")
        first = self.page("cv-writing") + self.page("general")
        self.run_("build")
        self.assertEqual(first, self.page("cv-writing") + self.page("general"))


if __name__ == "__main__":
    unittest.main()
