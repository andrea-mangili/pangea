from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_memory_rules as T  # noqa: E402


class ExtraRules(T.TestMemoryRules):
    def dated(self, n, width=150):
        """n rules, RULE-000 oldest ... RULE-(n-1) newest, one distinct day each."""
        for i in range(n):
            T.insight(self.b.root, f"rule-{i:03d}",
                      created=f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}T10:00:00+01:00",
                      index_line=f"RULE-{i:03d} " + "w" * width)

    def test_extra_exit_code_is_zero_on_every_path(self):
        rc, out, _ = self.run_part(1)  # no rules at all
        self.assertEqual((rc, out), (0, {}))
        T.insight(self.b.root, "pref-x", index_line="ONLY ONE")
        for part in (0, 3, 2):  # out of range or past the last page
            rc, out, err = self.run_part(part)
            self.assertEqual((rc, out), (0, {}), (part, err))
        rc, out, err = self.run_part(1)
        self.assertEqual(rc, 0, err)
        self.assertIn("ONLY ONE", T.ctx(out))
        rc, out, _ = self.run_part(1, raw="not json")
        self.assertEqual(rc, 0)

    def test_extra_unreadable_part_argument_means_part_one(self):
        T.insight(self.b.root, "pref-x", index_line="ONLY ONE")
        rc, out, err = self.run_part("abc")
        self.assertEqual(rc, 0, err)
        self.assertIn("part 1 of 2", T.ctx(out))
        self.assertIn("ONLY ONE", T.ctx(out))

    def test_extra_parts_are_numbered(self):
        self.many(84)
        self.assertIn("part 1 of 2", T.ctx(self.run_part(1)[1]))
        self.assertIn("part 2 of 2", T.ctx(self.run_part(2)[1]))

    def test_extra_rules_that_fit_in_two_parts_stay_in_full(self):
        self.many(84)
        c1, c2 = T.ctx(self.run_part(1)[1]), T.ctx(self.run_part(2)[1])
        self.assertEqual((c1 + c2).count("w" * 150), 84)  # full lines, none cut to a title
        self.assertNotIn("title only", c1 + c2)
        self.assertNotIn("not loaded", c1 + c2)
        self.assertNotIn("systemMessage", self.run_part(2)[1])

    def test_extra_overflow_keeps_every_rule_reachable_newest_in_full(self):
        self.dated(200)
        out1, out2 = self.run_part(1)[1], self.run_part(2)[1]
        c1, c2 = T.ctx(out1), T.ctx(out2)
        self.assertLessEqual(len(c1), T.BUDGET)
        self.assertLessEqual(len(c2), T.BUDGET)
        self.assertNotIn("title only", c1)
        self.assertNotIn("not loaded", c1)
        self.assertNotIn("systemMessage", out1)
        full = [int(m) for m in re.findall(r"- RULE-(\d{3}) w{150}", c1)]
        self.assertEqual(full, list(range(199, 199 - len(full), -1)))  # newest first, in full
        self.assertEqual(len(re.findall(r"w{150}", c2)), 0)  # part 2 never carries a full line
        short = [(int(m.group(1)), m.group(2)) for m in
                 re.finditer(r"^- RULE-(\d{3}) (w+…) \(memory/insights/rule-\d{3}\.md\)$", c2, re.M)]
        self.assertEqual([s[0] for s in short],
                         list(range(199 - len(full), 199 - len(full) - len(short), -1)))  # no gap, no repeat
        for _, w in short:
            self.assertEqual(len("RULE-000 " + w[:-1]), 60)  # cut at MAX_SHORT, then the ellipsis
        self.assertTrue(c2.split("\n\n", 1)[1].split("\n")[1].startswith("[older rules, title only"))
        rest = 200 - len(full) - len(short)
        self.assertGreater(rest, 0)  # 200 rules cannot all fit even by title? then it is named
        self.assertIn(f"[{rest} more older rule(s) not loaded", c2)
        self.assertIn(f"{rest} regole", out2["systemMessage"])

    def test_extra_short_rules_all_fit_by_title_without_a_not_loaded_note(self):
        self.dated(120)  # full form needs 3 parts; titles fit in the second
        out2 = self.run_part(2)[1]
        c1, c2 = T.ctx(self.run_part(1)[1]), T.ctx(out2)
        shown = {int(m) for m in re.findall(r"- RULE-(\d{3}) ", c1 + c2)}
        self.assertEqual(shown, set(range(120)))
        self.assertNotIn("not loaded", c2)
        self.assertNotIn("systemMessage", out2)
        self.assertIn("title only", c2)


if __name__ == "__main__":
    unittest.main()
