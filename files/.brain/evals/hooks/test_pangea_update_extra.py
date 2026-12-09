from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pangea_update import PangeaBase, pu  # noqa: E402

RAN_STEPS = """import json
print(json.dumps({"ran": [{"id": "s1", "paths": [], "notes": ["3 dead memories archived"]}], "waiting": [],
                  "deferred": [], "failed": []}))
"""
FAILED_STEPS = """import json
print(json.dumps({"ran": [], "waiting": [], "deferred": [],
                  "failed": [{"id": "s2", "why": "memory_topics: boom"}]}))
"""
LIST_STEPS = "print('[1]')\n"


class UpgradeJournalTest(PangeaBase):
    def page(self):
        page = self.brain / "journal/2026/11/2026-11-05.md"
        page.parent.mkdir(parents=True)
        page.write_text("# Day\n\n## Goal\n\n- g\n\n## Log\n\n- first (observed).\n\n## Closing\n", encoding="utf-8")
        self.commit_brain("journal")
        return page

    def log_of(self, page):
        return page.read_text(encoding="utf-8").split("## Log")[1].split("## Closing")[0]

    def test_a_step_done_writes_one_journal_line_with_its_notes(self):
        self.release("1.0.0", {**self.v1, pu.UPGRADE_REL: RAN_STEPS})
        self.install()
        page = self.page()
        self.update()
        log = self.log_of(page)
        self.assertEqual(log.count("upgrade step s1 done"), 1, log)
        self.assertIn("(3 dead memories archived)", log)

    def test_a_step_failed_writes_one_journal_line_with_the_reason(self):
        self.release("1.0.0", {**self.v1, pu.UPGRADE_REL: FAILED_STEPS})
        self.install()
        page = self.page()
        self.update()
        log = self.log_of(page)
        self.assertEqual(log.count("upgrade step s2 failed"), 1, log)
        self.assertIn("memory_topics: boom", log)

    def test_output_that_is_not_an_object_is_a_failure(self):
        self.release("1.0.0", {**self.v1, pu.UPGRADE_REL: LIST_STEPS})
        self.install()
        r = self.update()
        self.assertEqual(r["upgrade"]["failed"][0]["why"], "unreadable output")
