import unittest

from test_lints import BRAIN_LINT, LintCase

STUBS = (("CLAUDE.md", "@AGENTS.md\n# CLAUDE\n"), ("AGENTS.md", "# AGENTS\n"),
         ("memory/MEMORY.md", "# Memory index\n"), ("memory/working.md", "# Working memory\n"))


class TestContextBudgetBoundaries(LintCase):
    """Requirement (2026-12-06): caps 200 lines per file / 25000 bytes total; over means strictly greater;
    a config may only tighten; a non-whole-number value is an error and the hard cap applies."""

    def setUp(self):
        super().setUp()
        for rel, text in STUBS:
            self.f.w(rel, text)

    def total_bytes(self):
        return sum((self.f.root / rel).stat().st_size for rel, _ in STUBS)

    def test_exactly_200_lines_is_within_the_cap_201_is_over(self):
        self.f.set_config("context_budget", None)
        self.f.w("AGENTS.md", "# AGENTS\n" + "rule\n" * 199)  # 200 lines
        rc, out = self.f.run(BRAIN_LINT)
        self.assertNotIn("AGENTS.md: ", out)
        self.f.w("AGENTS.md", "# AGENTS\n" + "rule\n" * 200)  # 201 lines
        rc, out = self.f.run(BRAIN_LINT)
        self.assertIn("ERROR   AGENTS.md: 201 lines, above the always-loaded cap of 200", out)

    def test_exactly_25000_bytes_total_is_within_the_cap_25001_is_over(self):
        self.f.set_config("context_budget", None)
        base = self.total_bytes()
        pad = 25000 - base
        self.f.w("AGENTS.md", "# AGENTS\n" + ("x" * 999 + "\n") * (pad // 1000)
                  + ("y" * (pad % 1000 - 1) + "\n" if pad % 1000 else ""))
        self.assertEqual(self.total_bytes(), 25000)
        rc, out = self.f.run(BRAIN_LINT)
        self.assertNotIn("always-loaded files:", out)
        self.f.w("AGENTS.md", (self.f.root / "AGENTS.md").read_text(encoding="utf-8") + "z")
        self.assertEqual(self.total_bytes(), 25001)
        rc, out = self.f.run(BRAIN_LINT)
        self.assertIn("ERROR   always-loaded files: 25001 bytes, above the cap of 25000", out)

    def test_values_that_are_not_whole_numbers_are_errors_and_the_hard_cap_applies(self):
        self.f.w("AGENTS.md", "# AGENTS\n" + "rule\n" * 150)  # 151 lines: fine under 200
        for raw, shown in ((True, "True"), (150.5, "150.5"), (-5, "-5"), (0, "0")):
            self.f.set_config("context_budget", {"file_max_lines": raw})
            rc, out = self.f.run(BRAIN_LINT)
            self.assertIn(f"ERROR   context_budget.file_max_lines {shown} is not a whole number", out)
            self.assertNotIn("above the always-loaded cap", out)  # the hard cap 200 judged, not the junk value

    def test_a_cap_of_1_is_a_valid_tightening(self):
        self.f.set_config("context_budget", {"file_max_lines": 1})
        rc, out = self.f.run(BRAIN_LINT)
        self.assertNotIn("is not a whole number", out)
        self.assertIn("ERROR   CLAUDE.md: 2 lines, above the always-loaded cap of 1", out)

    def test_total_bytes_value_checked_like_lines(self):
        self.f.set_config("context_budget", {"total_max_bytes": 24999.5})
        rc, out = self.f.run(BRAIN_LINT)
        self.assertIn("ERROR   context_budget.total_max_bytes 24999.5 is not a whole number", out)
        self.f.set_config("context_budget", {"total_max_bytes": 10})
        rc, out = self.f.run(BRAIN_LINT)
        self.assertNotIn("is not a whole number", out)
        self.assertIn("above the cap of 10", out)


if __name__ == "__main__":
    unittest.main()
