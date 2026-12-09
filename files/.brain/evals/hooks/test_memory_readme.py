"""Tests for memory/README.md, the readable map of memory (memory_readme.py; memory-layout plan phase 1).

Why: {{OWNER}} (2026-11-26) opened memory/insights/ and found a list of file names
with cryptic prefixes that says nothing to a person. The README lists every live
memory by its plain title, grouped by kind, with the trigger and the file, and
says how many dead memories sit in the archive.

Run from the brain root:
    python3 .brain/evals/hooks/test_memory_readme.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import SRC, LintCase  # noqa: E402

README = SRC / ".claude/skills/brain-memory/scripts/memory_readme.py"


def note(stem, type_="preference", status="confirmed", trust="user-said", title=None, scope="global",
         sens="internal"):
    t = f"title: {json.dumps(title)}\n" if title else ""
    return (f"---\nid: {stem}\ntype: {type_}\nstatus: {status}\ntrust: {trust}\nscope: {scope}\n{t}"
            f"confidence: medium\nsources: [user-explicit:2026-09-26/session-x]\ncreated_at: 2026-09-01\n"
            f"reviewed_at: 2026-09-20\nreview_due_at: 2027-03-01\nsensitivity: {sens}\n"
            f"supersedes: null\nsuperseded_by: null\n---\n\n# Heading of {stem}\n")


class TestMemoryReadme(LintCase):
    def setUp(self):
        super().setUp()
        self.f.empty_kernel()
        (self.f.root / "memory/README.md").unlink(missing_ok=True)  # the fixture copies the brain's own
        w = self.f.w
        w("memory/insights/pref-cv-001.md", note("pref-cv-001", title="CV: never cite a university exam",
                                                  scope="CV and cover letters"))
        w("memory/insights/con-pay.md", note("con-pay", type_="constraint", title="Only countries with fair pay"))
        w("memory/insights/decision-x.md", note("decision-x", type_="decision-pointer"))
        w("memory/insights/learning-night-1.md", note("learning-night-1", type_="learning", trust="agent-written"))
        w("memory/insights/old.md", note("old", status="superseded", title="OLD-MARK"))
        w("memory/archive/gone.md", note("gone", status="expired"))

    def build(self, *extra):
        return self.f.run(README, *extra)

    def text(self):
        return (self.f.root / "memory/README.md").read_text(encoding="utf-8")

    def test_lists_live_memories_by_plain_title_with_trigger_and_file(self):
        rc, out = self.build()
        self.assertEqual(rc, 0, out)
        t = self.text()
        self.assertIn("CV: never cite a university exam", t)
        self.assertIn("when: CV and cover letters", t)
        self.assertIn("(insights/pref-cv-001.md)", t)
        self.assertIn("Heading of decision-x", t)  # no title: the heading, never the file stem alone

    def test_groups_by_kind_with_rules_from_the_owner_first(self):
        self.build()
        t = self.text()
        self.assertLess(t.index("CV: never cite"), t.index("Heading of decision-x"))
        self.assertLess(t.index("Heading of decision-x"), t.index("Heading of learning-night-1"))
        self.assertLess(t.index("## Your rules"), t.index("## Decisions"))

    def test_dead_memories_are_not_listed_and_the_archive_is_counted(self):
        self.build()
        t = self.text()
        self.assertNotIn("OLD-MARK", t)
        self.assertIn("2 dead memories", t)  # 1 still in insights (waits for the night move) + 1 archived
        self.assertIn("(archive/)", t)

    def test_check_mode_reports_a_stale_readme_without_writing(self):
        rc, out = self.build("--check")
        self.assertNotEqual(rc, 0)
        self.assertFalse((self.f.root / "memory/README.md").exists())
        self.build()
        rc, out = self.build("--check")
        self.assertEqual(rc, 0, out)

    def test_title_text_cannot_inject_markdown_structure(self):
        self.f.w("memory/insights/pref-evil.md", note("pref-evil", title="## Fake section"))
        self.build()
        self.assertNotIn("\n## Fake section", self.text())

    def test_a_restricted_memory_never_reaches_the_readme(self):
        """brain_push never commits a restricted file; its title must not travel in the README."""
        self.f.w("memory/insights/pref-secret.md", note("pref-secret", title="RESTRICTED-MARK", sens="restricted"))
        self.build()
        self.assertNotIn("RESTRICTED-MARK", self.text())

    def test_an_uncommitted_memory_is_left_out_in_a_git_brain(self):
        """The README is committed by the night job: it lists only memories git already has."""
        import subprocess
        run = lambda *a: subprocess.run(["git", "-C", str(self.f.root), "-c", "user.name=t", "-c",
                                         "user.email=t@example.invalid", *a], check=True, capture_output=True)
        run("init", "-q")
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        self.f.w("memory/insights/pref-new.md", note("pref-new", title="UNCOMMITTED-MARK"))
        self.build()
        self.assertNotIn("UNCOMMITTED-MARK", self.text())
        self.assertIn("CV: never cite", self.text())


if __name__ == "__main__":
    unittest.main()
