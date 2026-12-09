"""Extra mutation-killing tests for reorganise.py D6 (registry rows, config write)."""
from __future__ import annotations

import unittest

from test_reorganise_registry import (DAY, NAMES, REGISTRY, SCHEMA, Tree, config, config_data, ro)

HEADER = "| Path | Zone | Holds | Status |"


class RegistryExtra(unittest.TestCase):
    def tree(self, **kw):
        t = Tree(**kw)
        self.addCleanup(t.close)
        return t

    def test_rows_join_the_table_and_tail_is_kept(self):
        t = self.tree(schema=SCHEMA + "\n" + REGISTRY)
        t.wiki(readmes=True)
        ro.registry_phase(t.root, NAMES, DAY.isoformat())
        text = t.r(".brain/schema.md")
        self.assertTrue(text.startswith(SCHEMA + "\n## Folder registry\n\nZones.\n\n"))
        self.assertTrue(text.endswith("\n\n## Folder rules\n\n1. Rule.\n"))
        self.assertEqual(text.count("## Folder rules"), 1)
        reg = text.split("## Folder registry", 1)[1].split("## Folder rules", 1)[0]
        lines = reg.strip("\n").splitlines()
        start = lines.index(HEADER)
        table = lines[start:]
        self.assertEqual(len(table), 2 + 3)  # header, separator, hand row + 2 new
        self.assertTrue(all(ln.startswith("|") for ln in table))

    def test_last_row_without_final_newline(self):
        reg = ("\n## Folder registry\n\nZones.\n\n" + HEADER + "\n|---|---|---|---|\n"
               "| `wiki/sps/` | knowledge | hand row | created 2026-11-01 |")
        t = self.tree(schema=SCHEMA + reg)
        t.wiki(readmes=True)
        ro.registry_phase(t.root, NAMES, DAY.isoformat())
        text = t.r(".brain/schema.md")
        lines = text.splitlines()
        hand = "| `wiki/sps/` | knowledge | hand row | created 2026-11-01 |"
        self.assertIn(hand, lines)
        rows = [ln for ln in lines if ln.startswith("| `wiki/")]
        self.assertEqual(len(rows), 3)
        self.assertEqual(lines[lines.index(HEADER) + 2:], rows)

    def test_non_ascii_config_kept_literally(self):
        t = self.tree(cfg=config({"owner": "{{OWNER}} Mangilí — città"}))
        t.wiki(readmes=True)
        ro.registry_phase(t.root, NAMES, DAY.isoformat())
        raw = t.r(".brain/config.md")
        self.assertIn("{{OWNER}} Mangilí — città", raw)
        self.assertEqual(config_data(raw)["owner"], "{{OWNER}} Mangilí — città")


if __name__ == "__main__":
    unittest.main()


class ReviewFixesTest(unittest.TestCase):
    """code-reviewer 2026-11-22: unreadable names, config checked before any write, an older wiki_lint."""

    def tree(self, **kw):
        t = Tree(**kw)
        self.addCleanup(t.close)
        return t

    def test_name_lint_cannot_read_gets_no_row_and_is_named(self):
        t = self.tree()
        t.wiki(readmes=True)
        t.w("wiki/study_brain/README.md", "x\n")
        t.w("wiki/.obsidian/app.json", "{}\n")
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["unlisted"], [".obsidian", "study_brain"])
        self.assertNotIn("study_brain", res["rows"])
        text = t.r(".brain/schema.md")
        self.assertNotIn("study_brain", text)
        self.assertNotIn(".obsidian", text)

    def test_config_without_timezone_writes_nothing(self):
        t = self.tree(cfg="# Config\n\n```json brain-config\n{\"brain_id\": \"t\"}\n```\n")
        t.wiki(readmes=True)
        before = (t.r(".brain/schema.md"), t.r(".brain/config.md"))
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["rows"], [])
        self.assertIn("unreadable", res["skipped"])
        self.assertEqual((t.r(".brain/schema.md"), t.r(".brain/config.md")), before)

    def test_config_without_block_or_not_an_object_writes_nothing(self):
        for cfg in ("# Config\n\nNo block.\n", "# Config\n\n```json brain-config\n[1, 2]\n```\n"):
            t = self.tree(cfg=cfg)
            t.wiki(readmes=True)
            before = t.r(".brain/schema.md")
            res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
            self.assertEqual(res["rows"], [], cfg)
            self.assertIn("skipped", res)
            self.assertEqual(t.r(".brain/schema.md"), before)

    def test_older_root_wiki_lint_falls_back(self):
        t = self.tree()
        t.wiki(readmes=True)
        t.w(".claude/skills/llm-wiki/scripts/wiki_lint.py", "def lint(root, today):\n    return [], [], 0\n")
        wl = ro.load_wiki_lint(t.root)
        self.assertTrue(hasattr(wl, "folder_registry"))
        self.assertEqual(ro.registry_phase(t.root, NAMES, DAY.isoformat())["scope_rules"], "folders")
