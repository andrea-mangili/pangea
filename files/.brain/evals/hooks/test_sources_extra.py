"""Extra wiki_sources.py tests (mutation audit, Pangea 0.3.64 item 19)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import unittest

import test_lints
from test_lints import PAGE, PY, SRC, WIKI_SOURCES, LintCase


class TestWikiSourcesExtra(LintCase):
    SERIES = test_lints.TestWikiLint.SERIES
    add_raw = test_lints.TestWikiLint.add_raw
    add_category = test_lints.TestWikiLint.add_category

    def setUp(self):
        super().setUp()
        self.f.with_scope()

    def run_sources(self, *extra):
        p = subprocess.run([PY, str(self.f.root / WIKI_SOURCES.relative_to(SRC)), "--root", str(self.f.root), *extra],
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout

    def page(self, rel, sources, status="emergent"):
        return self.f.w(rel, PAGE.format(id=rel.rsplit("/", 1)[-1][:-3], status=status, sources=sources, ev="L1"))

    def test_a_category_page_is_untouched_even_with_raw_sources(self):
        src = self.add_raw()
        cat = self.f.w("wiki/claude-code/README.md",
                       f"---\nid: cat-cc\ntitle: C\ntype: category\nstatus: emergent\nsources: [{src}]\n"
                       "created_at: 2026-09-20\nupdated_at: 2026-09-20\nsensitivity: internal\n---\n\nScope.\n")
        before = cat.read_text(encoding="utf-8")
        rc, out = self.run_sources("--apply")
        self.assertEqual(json.loads(out)["changed"], [])
        self.assertEqual(cat.read_text(encoding="utf-8"), before)

    def test_a_symlinked_page_and_index_and_log_are_skipped(self):
        src = self.add_raw()
        self.add_category("wiki/claude-code", "cc")
        real = self.page("wiki/claude-code/real.md", src)
        (self.f.root / "wiki/claude-code/alias.md").symlink_to("real.md")
        for name in ("index.md", "log.md"):
            self.page(f"wiki/{name}", src)
        before = {n: (self.f.root / "wiki" / n).read_text(encoding="utf-8") for n in ("index.md", "log.md")}
        rc, out = self.run_sources("--apply")
        self.assertEqual(json.loads(out)["changed"], ["wiki/claude-code/real.md"])
        for n, text in before.items():
            self.assertEqual((self.f.root / "wiki" / n).read_text(encoding="utf-8"), text)
        self.assertEqual(real.read_text(encoding="utf-8").count("<!-- sources:auto"), 1)

    def test_success_output_is_ok_and_keeps_non_ascii_paths_readable(self):
        src = self.add_raw()
        self.add_category("wiki/claude-code", "cc")
        self.page("wiki/claude-code/caffè.md", src)
        rc, out = self.run_sources()
        self.assertEqual(rc, 0, out)
        self.assertIs(json.loads(out)["ok"], True)
        self.assertIn("wiki/claude-code/caffè.md", out)  # not è-escaped

    def test_a_record_with_a_dotted_name_is_found_by_its_full_stem(self):
        # bound.agg.json belongs to bound.agg.meta.md, never to bound.meta.md
        self.add_raw(name="bound")
        p = self.f.w(f"{self.SERIES}/bound.agg.json", "{}\n")
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        self.f.w(f"{self.SERIES}/bound.agg.meta.md",
                 f"---\nid: bound-agg\ntitle: Agg\norigin: synthetic\nacquired_at: 2026-09-26\n"
                 f"retrieved_at: 2026-09-26T10:00:00+02:00\nclassification: internal\nsha256: {digest}\n"
                 f"pointer_only: false\nsupersedes: null\nauthority: L1\nstatus: active\n---\n")
        self.add_category("wiki/claude-code", "cc")
        page = self.page("wiki/claude-code/p1.md", f"{self.SERIES}/bound.agg.json")
        self.run_sources("--apply")
        text = page.read_text(encoding="utf-8")
        self.assertIn("- [Agg](../../raw/synthetic/series-a/bound.agg.meta.md)\n", text)
        self.assertNotIn("bound.meta.md", text)

    def test_a_link_label_falls_back_to_the_id_then_the_file_name(self):
        self.add_category("wiki/claude-code", "cc")
        self.f.w(f"{self.SERIES}/by-id.md", "x\n")
        self.f.w(f"{self.SERIES}/by-id.meta.md", "---\nid: the-id\n---\n")
        self.f.w(f"{self.SERIES}/by-name.md", "x\n")
        self.f.w(f"{self.SERIES}/by-name.meta.md", "---\nstatus: active\n---\n")
        page = self.page("wiki/claude-code/p1.md", f"{self.SERIES}/by-id.md, {self.SERIES}/by-name.md")
        self.run_sources("--apply")
        text = page.read_text(encoding="utf-8")
        self.assertIn("- [the-id](../../raw/synthetic/series-a/by-id.meta.md)\n", text)
        self.assertIn("- [by-name](../../raw/synthetic/series-a/by-name.meta.md)\n", text)


if __name__ == "__main__":
    unittest.main()
