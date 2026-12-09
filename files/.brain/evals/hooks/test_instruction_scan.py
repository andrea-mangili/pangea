"""Tests for instruction-prune's instruction_scan.py (learn-057).

Self-contained (no test_hooks import), so it runs in every brain that gets
the skill. Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_instruction_scan.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_REL = ".claude/skills/instruction-prune/scripts/instruction_scan.py"
# Brains keep tests in different places (.brain/evals/hooks, next to the script):
# the first ancestor holding the skill wins.
SCAN = next((d / _REL for d in Path(__file__).resolve().parents if (d / _REL).is_file()),
            Path(_REL))


class InstructionScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        p = self.r / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def scan(self, *args):
        out = subprocess.run([sys.executable, str(SCAN), "--root", str(self.r), *args],
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)

    def kinds(self, d):
        return [(s["kind"], s["file"], s["text"]) for s in d["suspects"]]

    def test_imports_rules_and_hook_files_are_counted(self):
        self.write("CLAUDE.md", "@AGENTS.md\n\n# Adapter\n- Always run the lint.\n")
        self.write("AGENTS.md", "# Contract\n- Never push without a yes.\n")
        self.write(".claude/rules/style.md", "Use type, not interface.\n")
        self.write(".claude/rules/api.md", "---\npaths:\n  - src/api/**\n---\nOnly REST.\n")
        self.write("memory/MEMORY.md", "- pref one\n")
        d = self.scan()
        names = {f["file"]: f for f in d["files"]}
        self.assertEqual(set(names), {"CLAUDE.md", "AGENTS.md", ".claude/rules/style.md",
                                      "memory/MEMORY.md"})
        self.assertEqual(names["AGENTS.md"]["origin"], "import from CLAUDE.md")
        self.assertEqual(d["conditional_rules"], [".claude/rules/api.md"])
        self.assertEqual(d["total_bytes"], sum(f["bytes"] for f in d["files"]))
        self.assertGreaterEqual(names["CLAUDE.md"]["directive_lines"], 1)

    def test_dead_refs_but_not_words_with_slashes_or_code(self):
        self.write("scripts/ok.py", "")
        self.write("CLAUDE.md", "Run `scripts/ok.py` and `scripts/gone.py`.\n"
                   "Classes: `publish/send`, repo `owner/repo`, see [doc](docs/x.md).\n"
                   "Pattern `journal/YYYY/MM.md`, `<path>/x.md`.\n"
                   "```\ncat `scripts/also-gone.py`\n```\n")
        dead = [t for k, _, t in self.kinds(self.scan()) if k == "dead_ref"]
        self.assertEqual(sorted(dead), ["docs/x.md", "scripts/gone.py"])

    def test_duplicate_line_across_files(self):
        rule = "- Commit only your own paths with the push script, one flag per path."
        self.write("CLAUDE.md", f"@AGENTS.md\n{rule}\n")
        self.write("AGENTS.md", f"{rule}\n")
        kinds = [k for k, _, _ in self.kinds(self.scan())]
        self.assertEqual(kinds.count("duplicate"), 1)

    def test_budget_from_config_and_long_file(self):
        self.write(".brain/config.md", '```json\n{"context_budget": {"file_max_lines": 3, '
                   '"total_max_bytes": 50}}\n```\n')
        self.write("CLAUDE.md", "line\n" * 20)
        d = self.scan()
        self.assertEqual(d["budget"]["file_max_lines"], 3)
        kinds = [k for k, _, _ in self.kinds(d)]
        self.assertEqual(kinds[0], "over_budget")
        self.assertIn("long_file", kinds)

    def test_config_cannot_loosen_the_hard_caps(self):
        """company-brain, 2026-12-06: a config of 380 lines / 36000 bytes hid a 358-line AGENTS.md from the scan."""
        self.write(".brain/config.md", '```json\n{"context_budget": {"file_max_lines": 380, '
                   '"total_max_bytes": 36000}}\n```\n')
        self.write("CLAUDE.md", "line\n" * 250)
        d = self.scan()
        self.assertEqual((d["budget"]["file_max_lines"], d["budget"]["total_max_bytes"]), (200, 25000))
        self.assertIn("long_file", [k for k, _, _ in self.kinds(d)])

    # Effective budget (mutation-tester 2026-12-06): each key clamped to the hard cap on its own.
    def cfg(self, block):
        self.write(".brain/config.md", f"```json\n{block}\n```\n")
        self.write("CLAUDE.md", "line\n")
        b = self.scan()["budget"]
        return b["file_max_lines"], b["total_max_bytes"]

    def test_each_key_is_clamped_on_its_own(self):
        self.assertEqual(self.cfg('{"context_budget": {"file_max_lines": 380, "total_max_bytes": 100}}'), (200, 100))
        self.assertEqual(self.cfg('{"context_budget": {"file_max_lines": 50, "total_max_bytes": 36000}}'), (50, 25000))

    def test_boundary_values_and_missing_key(self):
        self.assertEqual(self.cfg('{"context_budget": {"file_max_lines": 200, "total_max_bytes": 25000}}'),
                         (200, 25000))
        self.assertEqual(self.cfg('{"context_budget": {"file_max_lines": 201, "total_max_bytes": 25001}}'),
                         (200, 25000))
        self.assertEqual(self.cfg('{"context_budget": {"file_max_lines": 199}}'), (199, 25000))
        self.assertEqual(self.cfg('{"context_budget": {"total_max_bytes": 24999}}'), (200, 24999))

    def test_zero_falls_back_to_the_hard_cap(self):
        self.assertEqual(self.cfg('{"context_budget": {"file_max_lines": 0, "total_max_bytes": 0}}'), (200, 25000))


# only run the new class, not the inherited tests twice

    def test_default_budget_and_skill_listing(self):
        self.write("CLAUDE.md", "short\n")
        self.write(".claude/skills/a/SKILL.md",
                   "---\nname: a\ndescription: Does a.\nwhen_to_use: When a.\n---\nbody\n")
        d = self.scan()
        self.assertEqual(d["budget"]["source"], "default")
        self.assertEqual(d["skill_listing"], {"skills": 1, "bytes": len("Does a.When a.")})
        self.assertEqual(d["suspects"], [])

    def test_import_cycle_terminates(self):
        self.write("CLAUDE.md", "@a.md\n")
        self.write("a.md", "@CLAUDE.md\n")
        self.assertEqual(len(self.scan()["files"]), 2)


if __name__ == "__main__":
    unittest.main()
