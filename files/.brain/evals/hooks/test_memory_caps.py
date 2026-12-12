"""Tests for MEMORY.md per-section caps (memory_caps.py + memory_lint.py; Pangea plan item 29, G3).

Why: MEMORY.md grew past the session-start budget and the hook cut its last lines
(2026-11-24: 32 of 37 lines loaded), silently. One common design caps
each memory section and moves the oldest rows out. Here a section over its cap is
a lint error, memory_caps.py names the oldest entries to leave the index (the
insight files stay, and memory-rules still lists the user-said ones at start), and
working.md sections over their character caps warn.

Run from the brain root:
    python3 .brain/evals/hooks/test_memory_caps.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import MEM_LINT, SRC, LintCase  # noqa: E402

CAPS = SRC / ".claude/skills/brain-memory/scripts/memory_caps.py"
LOG_ENTRY = re.compile(r"^## \[\d{4}-\d{2}-\d{2}\] (write|capture|promote|supersede|expire|reject|merge|bootstrap|review) \| .+$")


def note(stem, reviewed, created, index_line=None):
    extra = f"index_line: {json.dumps(index_line)}\n" if index_line else ""
    return (f"---\nid: {stem}\ntype: preference\nstatus: confirmed\ntrust: user-said\nscope: global\n"
            f"confidence: medium\nsources: [user-explicit:2026-09-26/session-x]\ncreated_at: {created}\n"
            f"reviewed_at: {reviewed}\nreview_due_at: 2027-03-01\nsensitivity: internal\n{extra}"
            f"supersedes: null\nsuperseded_by: null\n---\n\n# Heading of {stem}\n")


def line(stem, summary):
    return f"- [{stem}](insights/{stem}.md) — preference · user-said — {summary} — 2027-03-01\n"


class TestMemoryCaps(LintCase):
    def setUp(self):
        super().setUp()
        mc = self.cfg()
        mc["section_caps"] = {"Preferences": 2, "Decisions": 5}
        mc.pop("working_section_chars", None)
        self.f.set_config("memory_context", mc)

    def cfg(self):
        text = (self.f.root / ".brain/config.md").read_text(encoding="utf-8")
        return json.loads(re.search(r"```json brain-config[ \t]*\n(.*?)\n```", text, re.S).group(1))["memory_context"]

    def caps(self):
        rc, out = self.f.run(CAPS)
        return rc, (json.loads(out) if out.strip().startswith("{") else out)

    def seed(self):
        w = self.f.w
        w("memory/insights/p-new.md", note("p-new", "2026-09-20", "2026-09-01"))
        w("memory/insights/p-old.md", note("p-old", "2026-09-10", "2026-09-05"))
        w("memory/insights/p-tie-a.md", note("p-tie-a", "2026-09-15", "2026-09-03", index_line="Kept line"))
        w("memory/insights/p-tie-b.md", note("p-tie-b", "2026-09-15", "2026-09-02"))
        w("memory/insights/p-free.md", note("p-free", "2026-01-01", "2026-01-01"))
        w("memory/MEMORY.md", "# Memory index\n\n" + line("p-free", "before any section") +
          "\n## Preferences\n\n" + line("p-new", "newest") + line("p-tie-a", "tie a") +
          line("p-old", "oldest one") + "```\n" + line("p-free", "fenced") + "```\n" +
          line("p-tie-b", "tie b") + "\n## Other\n\n" + line("p-free", "uncapped") * 1 + "\n## Decisions\n\n")

    def test_over_cap_is_a_lint_error_and_the_plan_moves_the_oldest(self):
        self.seed()
        rc, out = self.f.run(MEM_LINT)
        self.assertEqual(rc, 1, out)
        self.assertIn("## Preferences: 4 entries, cap 2", out)
        self.assertIn("memory_caps.py", out)
        self.assertNotIn("## Other", out)
        rc, res = self.caps()
        self.assertEqual(rc, 0, res)
        ids = [m["id"] for m in res["moves"]]
        # oldest reviewed_at first; on a tie, the older created_at (p-tie-b, 09-02) goes before p-tie-a
        self.assertEqual(ids, ["p-old", "p-tie-b"])
        self.assertEqual(res["sections"], [{"name": "Preferences", "entries": 4, "cap": 2, "over": 2},
                                           {"name": "Decisions", "entries": 0, "cap": 5, "over": 0}])
        by = {m["id"]: m for m in res["moves"]}
        self.assertEqual(by["p-old"]["add_index_line"], "oldest one")
        self.assertEqual(by["p-old"]["insight"], "memory/insights/p-old.md")
        self.assertEqual(by["p-old"]["line"], line("p-old", "oldest one").rstrip("\n"))
        self.assertRegex(res["log_line"], LOG_ENTRY)
        self.assertIn("[2026-09-26]", res["log_line"])
        self.assertIn("## Preferences: p-old, p-tie-b", res["log_line"])

    def test_tie_on_both_dates_keeps_the_order_in_the_section(self):
        w = self.f.w
        for s in ("a", "b", "c"):
            w(f"memory/insights/{s}.md", note(s, "2026-09-15", "2026-09-02"))
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + line("c", "c") + line("a", "a") + line("b", "b"))
        rc, res = self.caps()
        self.assertEqual([m["id"] for m in res["moves"]], ["c"])

    def test_existing_index_line_is_not_replaced(self):
        w = self.f.w
        w("memory/insights/a.md", note("a", "2026-09-01", "2026-09-01", index_line="Already here"))
        w("memory/insights/b.md", note("b", "2026-09-20", "2026-09-20"))
        w("memory/insights/c.md", note("c", "2026-09-21", "2026-09-21"))
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + line("a", "a") + line("b", "b") + line("c", "c"))
        rc, res = self.caps()
        self.assertEqual(res["moves"][0]["id"], "a")
        self.assertIsNone(res["moves"][0]["add_index_line"])

    def test_applying_the_plan_clears_the_error(self):
        self.seed()
        rc, res = self.caps()
        idx = self.f.root / "memory/MEMORY.md"
        text = idx.read_text(encoding="utf-8")
        for m in res["moves"]:
            text = text.replace(m["line"] + "\n", "", 1)
        idx.write_text(text, encoding="utf-8")
        log = self.f.root / "memory/log.md"
        log.write_text(log.read_text(encoding="utf-8") + "\n" + res["log_line"] + "\n", encoding="utf-8")
        rc, out = self.f.run(MEM_LINT)
        self.assertNotIn("entries, cap", out)
        self.assertNotIn("memory/log.md", out)
        rc, res = self.caps()
        self.assertEqual(res["moves"], [])
        self.assertIsNone(res["log_line"])

    def test_no_sections_or_no_caps_count_nothing(self):
        self.f.w("memory/MEMORY.md", "# Memory index\n\n" + "- [x](insights/x.md) — y\n" * 3)
        rc, res = self.caps()
        self.assertEqual((rc, res["moves"], res["sections"]), (0, [], []))
        rc, out = self.f.run(MEM_LINT)
        self.assertNotIn("entries, cap", out)
        mc = self.cfg()
        mc.pop("section_caps")
        self.f.set_config("memory_context", mc)
        self.seed()
        rc, res = self.caps()
        self.assertEqual((rc, res["moves"]), (0, []))
        rc, out = self.f.run(MEM_LINT)
        self.assertNotIn("entries, cap", out)

    def test_at_the_cap_is_clean(self):
        w = self.f.w
        w("memory/insights/a.md", note("a", "2026-09-01", "2026-09-01"))
        w("memory/insights/b.md", note("b", "2026-09-02", "2026-09-02"))
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + line("a", "a") + line("b", "b"))
        rc, out = self.f.run(MEM_LINT)
        self.assertNotIn("entries, cap", out)
        rc, res = self.caps()
        self.assertEqual(res["moves"], [])

    def test_bad_cap_value_is_refused(self):
        for bad in ("3", -1, True, 2.5):
            with self.subTest(bad=bad):
                mc = self.cfg()
                mc["section_caps"] = {"Preferences": bad}
                self.f.set_config("memory_context", mc)
                self.seed()
                rc, res = self.caps()
                self.assertEqual(rc, 2, res)
                self.assertFalse(res["ok"])
                self.assertIn("section_caps", res["error"])

    def test_working_section_over_its_characters_warns_not_errors(self):
        mc = self.cfg()
        mc["working_section_chars"] = {"Next actions": 50, "Pointers": 1000}
        self.f.set_config("memory_context", mc)
        self.f.w("memory/MEMORY.md", "# Memory index\n")  # the copied brain's own index may have sections
        self.f.w("memory/working.md", "# Working memory\n\n## Next actions\n\n" + "x" * 60 + "\n"
                 "```\n## Pointers\n```\n" + "\n## Pointers\n\n- p\n")
        rc, out = self.f.run(MEM_LINT)
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r"WARN +memory/working.md ## Next actions: \d+ characters, cap 50; archive closed")
        self.assertNotIn("## Pointers:", out)

    def test_review_findings_duplicate_sections_dash_summary_missing_file_and_decisions(self):
        """code-reviewer 2026-11-24: findings 3-6."""
        w = self.f.w
        w("memory/insights/a.md", note("a", "2026-09-01", "2026-09-01"))
        w("memory/insights/b.md", note("b", "2026-09-05", "2026-09-05"))
        w("memory/insights/d.md", note("d", "2026-09-02", "2026-09-02").replace("type: preference", "type: decision-pointer"))
        w("memory/insights/e.md", note("e", "2026-09-06", "2026-09-06"))
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n"
          + "- [a](insights/a.md) — preference · user-said — x — y — 2027-03-01\n" + line("b", "b")
          + "\n## Decisions\n\n" + line("d", "d") + line("e", "e") + line("gone", "gone one")
          + "\n## Preferences\n\n" + line("missing", "m"))
        mc = self.cfg()
        mc["section_caps"] = {"Preferences": 2, "Decisions": 1}
        self.f.set_config("memory_context", mc)
        rc, out = self.f.run(MEM_LINT)
        self.assertIn("## Preferences: 3 entries, cap 2", out)  # two headings, one section
        rc, res = self.caps()
        by = {m["id"]: m for m in res["moves"]}
        self.assertEqual(sorted(by), ["d", "gone", "missing"])
        self.assertEqual(res["sections"][0], {"name": "Preferences", "entries": 3, "cap": 2, "over": 1})
        for gone in ("gone", "missing"):  # no file: sorted oldest, no edit proposed
            self.assertFalse(by[gone]["insight_ok"])
            self.assertIsNone(by[gone]["add_index_line"])
            self.assertFalse(by[gone]["shown_at_start"])
        self.assertTrue(by["d"]["insight_ok"])
        self.assertFalse(by["d"]["shown_at_start"])  # memory-rules lists no decision-pointer
        self.assertIn("not listed at start, open when needed: ", res["log_line"])
        self.assertRegex(res["log_line"], LOG_ENTRY)
        # a summary that holds ' — ' is kept whole
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n"
          + "- [a](insights/a.md) — preference · user-said — x — y — 2027-03-01\n" + line("b", "b") + line("e", "e"))
        rc, res = self.caps()
        self.assertEqual(res["moves"][0]["id"], "a")
        self.assertEqual(res["moves"][0]["add_index_line"], "x — y")
        self.assertTrue(res["moves"][0]["shown_at_start"])
        self.assertNotIn("not listed", res["log_line"])

    def test_bad_cap_value_is_a_lint_error_too(self):
        for bad in ("3", -1, True, 2.5):
            with self.subTest(bad=bad):
                mc = self.cfg()
                mc["section_caps"] = {"Preferences": bad}
                self.f.set_config("memory_context", mc)
                self.seed()
                rc, out = self.f.run(MEM_LINT)
                self.assertEqual(rc, 1, out)
                self.assertIn("section_caps['Preferences'] must be a whole number", out)
                self.assertNotIn("entries, cap", out)

    def test_summary_forms_and_unusable_insights(self):
        """mutation-tester 2026-11-24: one-segment and empty summaries, symlinked and empty insights, UTF-8 out."""
        root = self.f.root
        w = self.f.w
        mc = self.cfg()
        mc["section_caps"] = {"Preferences": 0}
        self.f.set_config("memory_context", mc)
        w("memory/insights/s1.md", note("s1", "2026-09-01", "2026-09-01"))
        w("memory/insights/s2.md", note("s2", "2026-09-02", "2026-09-02"))
        w("memory/insights/s3.md", note("s3", "2026-09-03", "2026-09-03"))
        w("memory/insights/real.md", note("real", "2026-09-04", "2026-09-04"))
        os.symlink(root / "memory/insights/real.md", root / "memory/insights/link.md")
        w("memory/insights/empty.md", "---\n# only a comment\n---\n\n# no front matter fields\n")
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n"
          "- [s1](insights/s1.md) — caffè only\n"
          "- [s2](insights/s2.md)\n"
          "- [s3](insights/s3.md) — preference · user-said — with date — 2027-03-01\n"
          "- [link](insights/link.md) — preference · user-said — via link — 2027-03-01\n"
          "- [empty](insights/empty.md) — preference · user-said — empty fm — 2027-03-01\n")
        rc, out = self.f.run(CAPS)
        self.assertEqual(rc, 0, out)
        self.assertIn("caffè only", out)  # printed as text, not escaped
        res = json.loads(out)
        self.assertIs(res["ok"], True)
        by = {m["id"]: m for m in res["moves"]}
        self.assertEqual(sorted(by), ["empty", "link", "s1", "s2", "s3"])
        self.assertEqual(by["s1"]["add_index_line"], "caffè only")
        self.assertEqual(by["s2"]["add_index_line"], "")
        self.assertEqual(by["s3"]["add_index_line"], "with date")
        for bad in ("link", "empty"):
            self.assertFalse(by[bad]["insight_ok"], bad)
            self.assertIsNone(by[bad]["add_index_line"], bad)
            self.assertFalse(by[bad]["shown_at_start"], bad)

    # mutation-tester 2026-11-24, second run: working.md sections and malformed config
    def working(self, caps, text):
        mc = self.cfg()
        mc["working_section_chars"] = caps
        self.f.set_config("memory_context", mc)
        self.f.w("memory/MEMORY.md", "# Memory index\n")
        self.f.w("memory/working.md", text)
        return self.f.run(MEM_LINT)

    def test_fenced_heading_does_not_split_a_section(self):
        rc, out = self.working({"Now": 10}, "# W\n\n## Now\n\n```\n## Fake\n" + "x" * 30 + "\n```\n")
        self.assertRegex(out, r"WARN +memory/working.md ## Now: \d+ characters, cap 10")
        self.assertNotIn("## Fake", out)

    def test_last_section_is_checked(self):
        rc, out = self.working({"Last": 10}, "# W\n\n## First\n\nshort\n\n## Last\n\n" + "y" * 40 + "\n")
        self.assertRegex(out, r"WARN +memory/working.md ## Last: \d+ characters, cap 10")

    def test_body_counts_newlines_and_the_cap_itself_is_clean(self):
        text = "## S\nab\ncd\nef\n"  # body "ab\ncd\nef\n" = 9 characters
        rc, out = self.working({"S": 8}, text)
        self.assertIn("## S: 9 characters, cap 8", out)
        rc, out = self.working({"S": 9}, text)
        self.assertNotIn("## S:", out)

    def test_missing_working_file_is_an_error_not_a_crash(self):
        mc = self.cfg()
        mc["working_section_chars"] = {"S": 5}
        self.f.set_config("memory_context", mc)
        (self.f.root / "memory/working.md").unlink()
        rc, out = self.f.run(MEM_LINT)
        self.assertNotEqual(rc, 0)
        self.assertIn("memory/working.md missing", out)
        self.assertNotIn("Traceback", out)

    def test_section_caps_not_a_mapping_is_one_error(self):
        mc = self.cfg()
        mc["section_caps"] = ["Preferences"]
        self.f.set_config("memory_context", mc)
        self.f.w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n")
        rc, out = self.f.run(MEM_LINT)
        self.assertNotEqual(rc, 0)
        self.assertIn("memory_context.section_caps must map a section name to a number", out)
        self.assertNotIn("Traceback", out)

    def test_missing_index_is_a_setup_error(self):
        (self.f.root / "memory/MEMORY.md").unlink()
        rc, res = self.caps()
        self.assertEqual(rc, 2)
        self.assertIn("MEMORY.md missing", res["error"])

    def test_an_agent_written_entry_seen_again_stays_longer(self):
        """Pangea plan item 33: an agent-written insight's `last_seen` renews it, and on equal dates
        the one seen more often stays; user-said entries keep their dates (the owner's words are not scores)."""
        w = self.f.w

        def agent(stem, reviewed, seen=None, last_seen=None):
            t = note(stem, reviewed, reviewed).replace("trust: user-said", "trust: agent-written")
            extra = (f"seen: {seen}\n" if seen is not None else "") + (f"last_seen: {last_seen}\n" if last_seen else "")
            return t.replace("supersedes: null", extra + "supersedes: null")
        w("memory/insights/u.md", note("u", "2026-09-15", "2026-09-15"))
        w("memory/insights/a-renewed.md", agent("a-renewed", "2026-09-01", seen=3, last_seen="2026-09-20"))
        w("memory/insights/a-weak.md", agent("a-weak", "2026-09-18", seen=1, last_seen="2026-09-18"))
        w("memory/insights/a-strong.md", agent("a-strong", "2026-09-18", seen=5, last_seen="2026-09-18"))
        w("memory/insights/a-bad.md", agent("a-bad", "2026-09-19", seen="many", last_seen="soon"))
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + "".join(
            line(s, s) for s in ("a-strong", "a-weak", "u", "a-renewed", "a-bad")))
        rc, res = self.caps()
        self.assertEqual(rc, 0, res)
        # u (09-15) leaves first; a-weak and a-strong tie on 09-18 and the weaker leaves; a-bad keeps
        # its reviewed_at (09-19) with seen read as 1; a-renewed (last_seen 09-20) stays
        self.assertEqual([m["id"] for m in res["moves"]], ["u", "a-weak", "a-strong"])

    # strength edges, from the mutation tester (2026-11-25)
    def _agent(self, stem, reviewed, created, **extra):
        t = note(stem, reviewed, created).replace("trust: user-said", "trust: agent-written")
        add = "".join(f"{k}: {v}\n" for k, v in extra.items())
        return t.replace("supersedes: null", add + "supersedes: null")

    def _index(self, *stems):
        self.f.w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + "".join(line(s, s) for s in stems))

    def test_an_invalid_last_seen_does_not_renew(self):
        w = self.f.w
        w("memory/insights/x.md", self._agent("x", "2026-09-19", "2026-09-01", last_seen="soon"))
        w("memory/insights/y.md", self._agent("y", "2026-09-20", "2026-09-01"))
        w("memory/insights/z.md", self._agent("z", "2026-09-21", "2026-09-01"))
        self._index("x", "y", "z")
        rc, res = self.caps()
        self.assertEqual([m["id"] for m in res["moves"]], ["x"])

    def test_user_said_ranks_as_seen_zero_below_an_agent_entry(self):
        w = self.f.w
        w("memory/insights/g.md", self._agent("g", "2026-09-10", "2026-09-01"))
        w("memory/insights/u.md", note("u", "2026-09-10", "2026-09-05"))
        w("memory/insights/h.md", self._agent("h", "2026-09-20", "2026-09-01"))
        self._index("g", "u", "h")
        rc, res = self.caps()
        self.assertEqual([m["id"] for m in res["moves"]], ["u"])

    def test_an_invalid_seen_counts_as_one(self):
        w = self.f.w
        w("memory/insights/p.md", self._agent("p", "2026-09-10", "2026-09-01", seen="many"))
        w("memory/insights/q.md", self._agent("q", "2026-09-10", "2026-09-02", seen=1))
        w("memory/insights/r.md", self._agent("r", "2026-09-10", "2026-09-03", seen=0))
        w("memory/insights/s.md", self._agent("s", "2026-09-10", "2026-09-04", seen=-3))
        w("memory/insights/t.md", self._agent("t", "2026-09-10", "2026-09-05", seen=2))
        self._index("t", "s", "r", "q", "p")
        rc, res = self.caps()
        # p, q, r, s all count 1, so created_at orders them; t (seen 2) stays
        self.assertEqual([m["id"] for m in res["moves"]], ["p", "q", "r"])

    def test_more_seen_stays_on_equal_dates(self):
        w = self.f.w
        w("memory/insights/m.md", self._agent("m", "2026-09-10", "2026-09-01", seen=3))
        w("memory/insights/n.md", self._agent("n", "2026-09-10", "2026-09-02", seen=1))
        w("memory/insights/k.md", self._agent("k", "2026-09-20", "2026-09-01"))
        self._index("m", "n", "k")
        rc, res = self.caps()
        self.assertEqual([m["id"] for m in res["moves"]], ["n"])

    def test_a_user_said_last_seen_is_ignored(self):
        w = self.f.w
        w("memory/insights/u1.md", note("u1", "2026-09-01", "2026-09-01").replace(
            "supersedes: null", "last_seen: 2026-12-01\nseen: 9\nsupersedes: null"))
        w("memory/insights/u2.md", note("u2", "2026-09-10", "2026-09-10"))
        w("memory/insights/u3.md", note("u3", "2026-09-11", "2026-09-11"))
        w("memory/MEMORY.md", "# Memory index\n\n## Preferences\n\n" + line("u1", "1") + line("u2", "2") + line("u3", "3"))
        rc, res = self.caps()
        self.assertEqual([m["id"] for m in res["moves"]], ["u1"])


if __name__ == "__main__":
    unittest.main()
