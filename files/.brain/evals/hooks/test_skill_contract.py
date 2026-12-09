"""Tests for brain_lint's contract_findings (skill metadata.feeds_into; Pangea plan item 29, G8).

Why: one common design declares, per skill, what it writes and which skill
reads it next. A chain that names a skill the brain no longer has breaks silently;
brain_lint warns instead.

Run from the brain root:
    python3 .brain/evals/hooks/test_skill_contract.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude/skills/brain-lint/scripts"))
sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))

import brain_lint  # noqa: E402


class ContractFindingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="contract-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)

    def skill(self, name, meta=""):
        d = self.root / ".claude/skills" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n{meta}---\n\n# {name}\n", encoding="utf-8")

    def test_known_names_pass_unknown_ones_are_named(self):
        self.skill("reader")
        self.skill("writer", "metadata:\n  outcome: [memory/x/]\n  feeds_into: [reader, gone]\n")
        self.skill("block", "metadata:\n  feeds_into:\n    - reader\n")
        self.skill("one", "metadata:\n  feeds_into: missing\n")
        self.assertEqual(brain_lint.contract_findings(self.root), [
            "skill one: metadata.feeds_into names 'missing', not a skill in this brain",
            "skill writer: metadata.feeds_into names 'gone', not a skill in this brain"])

    def test_no_metadata_empty_list_and_bad_values(self):
        self.skill("plain")
        self.skill("empty", "metadata:\n  feeds_into: []\n")
        self.skill("bad", "metadata:\n  feeds_into:\n    k: v\n")
        self.assertEqual(brain_lint.contract_findings(self.root),
                         ["skill bad: metadata.feeds_into must be a list of skill names"])

    def test_unreadable_front_matter_and_no_skills_folder_do_not_crash(self):
        self.assertEqual(brain_lint.contract_findings(self.root), [])
        d = self.root / ".claude/skills/broken"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_bytes(b"---\nname: \xff\n---\n")
        self.assertEqual(brain_lint.contract_findings(self.root), [])

    def test_this_brain_has_no_finding(self):
        self.assertEqual(brain_lint.contract_findings(SRC), [])


if __name__ == "__main__":
    unittest.main()
