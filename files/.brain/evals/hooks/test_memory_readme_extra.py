from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_memory_readme as T
from test_memory_readme import note


class TestMemoryReadmeExtra(T.TestMemoryReadme):
    def test_extra_title_cap_boundary(self):
        self.f.w("memory/insights/pref-t160.md", note("pref-t160", title="A" * 160))
        self.f.w("memory/insights/pref-t161.md", note("pref-t161", title="B" * 161))
        self.build()
        t = self.text()
        self.assertIn("- " + "A" * 160 + " —", t)  # exactly the cap: kept whole, no ellipsis
        self.assertNotIn("A" * 160 + "…", t)
        self.assertIn("- " + "B" * 160 + "…", t)  # one over: cut and marked
        self.assertNotIn("B" * 161, t)

    def test_extra_scope_cap_boundary(self):
        self.f.w("memory/insights/pref-s100.md", note("pref-s100", title="T-S100", scope="C" * 100))
        self.f.w("memory/insights/pref-s101.md", note("pref-s101", title="T-S101", scope="D" * 101))
        self.build()
        t = self.text()
        self.assertIn("when: " + "C" * 100 + " (", t)
        self.assertIn("when: " + "D" * 100 + "…", t)
        self.assertNotIn("D" * 101, t)

    def test_extra_other_kind_gets_its_own_section_last(self):
        self.f.w("memory/insights/pat-x.md", note("pat-x", type_="pattern", title="OTHER-MARK"))
        rc, out = self.build()
        self.assertEqual(rc, 0, out)
        t = self.text()
        self.assertIn("## Other", t)
        self.assertLess(t.index("## What the brain learned"), t.index("## Other"))
        self.assertLess(t.index("## Other"), t.index("OTHER-MARK"))

    def test_extra_git_failure_lists_nothing(self):
        spec = importlib.util.spec_from_file_location("memory_readme_x", T.README)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".git").mkdir()
            with mock.patch.object(mod.subprocess, "run", side_effect=OSError("no git")):
                self.assertEqual(mod.tracked(Path(d), "memory"), set())
            with mock.patch.object(mod.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired("git", 60)):
                self.assertEqual(mod.tracked(Path(d), "memory"), set())


if __name__ == "__main__":
    unittest.main()
