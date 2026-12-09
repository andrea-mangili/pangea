"""reorganise.py item 7 D6: Folder registry rows per project and the measured wiki_lint.scope_rules."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
SCRIPT = SRC / ".claude/skills/brain-lint/scripts/reorganise.py"
spec = importlib.util.spec_from_file_location("reorganise_reg_t", SCRIPT)
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)

NAMES = {"SPS-project": "sps", "study-src": "thesis"}
DAY = dt.date(2026, 11, 22)
SCHEMA = "---\nid: schema\n---\n\n# Schema\n\n## Taxonomy\n\nKernel text.\n"
REGISTRY = ("## Folder registry\n\nZones.\n\n| Path | Zone | Holds | Status |\n|---|---|---|---|\n"
            "| `wiki/sps/` | knowledge | hand row | created 2026-11-01 |\n\n## Folder rules\n\n1. Rule.\n")
PAGE = "---\nid: {id}\ntitle: {id}\nstatus: emergent\n---\n\n# {id}\n\nText.\n"
README = "---\nid: {id}\ntitle: {id}\ntype: category\nstatus: validated\n---\n\n# {id}\n\nWhat goes here.\n"


def config(extra: dict | None = None) -> str:
    data = {"brain_id": "t", "timezone": "Europe/Rome", **(extra or {})}
    return "# Config\n\n```json brain-config\n" + json.dumps(data, indent=2) + "\n```\n\nAfter.\n"


def config_data(text: str) -> dict:
    return json.loads(re.search(r"```json brain-config[ \t]*\n(.*?)\n```", text, re.S).group(1))


class Tree:
    def __init__(self, schema=SCHEMA, cfg=None):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.w(".brain/schema.md", schema)
        self.w(".brain/config.md", cfg if cfg is not None else config())

    def w(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def r(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def wiki(self, readmes: bool, topics: bool = True):
        self.w("wiki/index.md", "---\nid: wiki-index\n---\n\n# Index\n")
        self.w("wiki/log.md", "---\nid: wiki-log\n---\n\n# Log\n")
        for ns in ("sps", "thesis", "shared"):
            sub = f"wiki/{ns}/notes" if topics else f"wiki/{ns}"
            self.w(f"{sub}/p-{ns}.md", PAGE.format(id=f"p-{ns}"))
            if readmes:
                self.w(f"wiki/{ns}/README.md", README.format(id=f"cat-{ns}"))
                if topics:
                    self.w(f"{sub}/README.md", README.format(id=f"cat-{ns}-notes"))

    def close(self):
        self.tmp.cleanup()


class RegistryTest(unittest.TestCase):
    def tree(self, **kw):
        t = Tree(**kw)
        self.addCleanup(t.close)
        return t

    def test_new_section_one_row_per_folder(self):
        t = self.tree()
        t.wiki(readmes=True)
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["rows"], ["shared", "sps", "thesis"])
        text = t.r(".brain/schema.md")
        self.assertTrue(text.startswith(SCHEMA.rstrip("\n")))
        self.assertIn("\n## Folder registry\n", text)
        self.assertIn("| `wiki/sps/` | knowledge | project sps: the wiki of SPS-project; topics: `notes/` |", text)
        self.assertIn("| `wiki/thesis/` | knowledge | project thesis: the wiki of study-src;", text)
        self.assertIn("| `wiki/shared/` | knowledge | pages linked from two or more projects;", text)
        wl = ro.load_wiki_lint(t.root)
        self.assertEqual(set(wl.folder_registry(t.root)), {"sps", "thesis", "shared"})
        self.assertEqual(wl.folder_registry(t.root)["sps"], {"notes"})

    def test_mode_is_the_strictest_that_adds_no_error(self):
        t = self.tree()
        t.wiki(readmes=True)
        before = set(ro.load_wiki_lint(t.root).lint(t.root, DAY)[0])
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        # pages without scope fields fail strict; folders only wants the registry and READMEs
        self.assertGreater(res["new_errors"]["strict"], 0)
        self.assertEqual(res["scope_rules"], "folders")
        self.assertTrue(res["config"])
        data = config_data(t.r(".brain/config.md"))
        self.assertEqual(data["wiki_lint"]["scope_rules"], "folders")
        self.assertEqual(data["brain_id"], "t")
        self.assertTrue(t.r(".brain/config.md").endswith("\n```\n\nAfter.\n"))
        self.assertLessEqual(set(ro.load_wiki_lint(t.root).lint(t.root, DAY)[0]), before)

    def test_missing_readmes_fall_back_to_kernel_only(self):
        t = self.tree()
        t.wiki(readmes=False)
        before = set(ro.load_wiki_lint(t.root).lint(t.root, DAY)[0])
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertGreater(res["new_errors"]["folders"], 0)
        self.assertEqual(res["scope_rules"], "kernel-only")
        self.assertEqual(config_data(t.r(".brain/config.md"))["wiki_lint"]["scope_rules"], "kernel-only")
        self.assertLessEqual(set(ro.load_wiki_lint(t.root).lint(t.root, DAY)[0]), before)

    def test_strict_kept_and_config_untouched_when_nothing_fails(self):
        t = self.tree()
        t.w("wiki/index.md", "---\nid: wiki-index\n---\n\n# Index\n")
        t.w("wiki/sps/README.md", README.format(id="cat-sps"))
        before = t.r(".brain/config.md")
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["rows"], ["sps"])
        self.assertEqual(res["scope_rules"], "strict")
        self.assertFalse(res["config"])
        self.assertEqual(t.r(".brain/config.md"), before)

    def test_other_wiki_keys_kept(self):
        t = self.tree(cfg=config({"wiki_lint": {"review_dates": "optional"}}))
        t.wiki(readmes=True)
        ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(config_data(t.r(".brain/config.md"))["wiki_lint"],
                         {"review_dates": "optional", "scope_rules": "folders"})

    def test_existing_registry_extended_in_place(self):
        t = self.tree(schema=SCHEMA + "\n" + REGISTRY)
        t.wiki(readmes=True)
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["rows"], ["shared", "thesis"])
        text = t.r(".brain/schema.md")
        self.assertEqual(text.count("## Folder registry"), 1)
        self.assertEqual(text.count("`wiki/sps/`"), 1)
        reg = text.split("## Folder registry", 1)[1].split("## Folder rules", 1)[0]
        rows = [ln for ln in reg.splitlines() if ln.startswith("| `wiki/")]
        self.assertEqual([r.split("`")[1] for r in rows], ["wiki/sps/", "wiki/shared/", "wiki/thesis/"])
        self.assertIn("| `wiki/thesis/` |", reg)
        self.assertTrue(text.rstrip().endswith("1. Rule."))

    def test_section_without_table_gets_one(self):
        t = self.tree(schema=SCHEMA + "\n## Folder registry\n\nNone yet.\n\n## Folder rules\n\n1. Rule.\n")
        t.wiki(readmes=True)
        ro.registry_phase(t.root, NAMES, DAY.isoformat())
        text = t.r(".brain/schema.md")
        reg = text.split("## Folder registry", 1)[1].split("## Folder rules", 1)[0]
        self.assertIn("None yet.", reg)
        self.assertIn("| Path | Zone | Holds | Status |", reg)
        self.assertIn("| `wiki/sps/` |", reg)
        self.assertEqual(set(ro.load_wiki_lint(t.root).folder_registry(t.root)), {"sps", "thesis", "shared"})

    def test_other_folder_is_marked_for_review(self):
        t = self.tree()
        t.wiki(readmes=True)
        t.w("wiki/old/README.md", README.format(id="cat-old"))
        ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertIn("| `wiki/old/` | knowledge | kept where the merged brains had it (review) |", t.r(".brain/schema.md"))

    def test_nothing_to_add_writes_nothing(self):
        t = self.tree(schema=SCHEMA + "\n" + REGISTRY)
        t.w("wiki/sps/README.md", README.format(id="cat-sps"))
        before = t.r(".brain/schema.md")
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["rows"], [])
        self.assertIn("skipped", res)
        self.assertEqual(t.r(".brain/schema.md"), before)

    def test_no_schema_is_skipped(self):
        t = self.tree()
        (t.root / ".brain/schema.md").unlink()
        t.wiki(readmes=True)
        res = ro.registry_phase(t.root, NAMES, DAY.isoformat())
        self.assertEqual(res["rows"], [])
        self.assertFalse((t.root / ".brain/schema.md").exists())

    def test_apply_runs_it_and_dry_run_does_not(self):
        t = self.tree()
        t.wiki(readmes=True)
        before = t.r(".brain/schema.md")
        res = ro.apply(t.root, {"moves": [], "names": NAMES}, DAY, True)
        self.assertNotIn("registry", res)
        self.assertEqual(t.r(".brain/schema.md"), before)
        res = ro.apply(t.root, {"moves": [], "names": NAMES}, DAY, False)
        self.assertEqual(res["registry"]["scope_rules"], "folders")
        self.assertIn("| `wiki/sps/` |", t.r(".brain/schema.md"))


if __name__ == "__main__":
    unittest.main()
