"""Tests for daily-journal/scripts/upkeep_scan.py (migration 0036).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_upkeep_scan.py" -v

The lint and prune scripts are replaced by stubs printing canned JSON, so the
aggregation is tested deterministically; one test runs the real memory_lint
to pin the stale-warning format the scan parses.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_hooks import PY, SRC, Brain  # noqa: E402

SCAN = ".claude/skills/daily-journal/scripts/upkeep_scan.py"
STUBS = {
    "brain_lint": ".claude/skills/brain-lint/scripts/brain_lint.py",
    "prune_scan": ".claude/skills/brain-prune/scripts/prune_scan.py",
    "memory_lint": ".claude/skills/brain-memory/scripts/memory_lint.py",
    "wiki_lint": ".claude/skills/llm-wiki/scripts/wiki_lint.py",
}
CLEAN = {"brain_lint": {"errors": [], "warnings": []}, "prune_scan": {"ok": True, "due": False},
         "memory_lint": {"errors": [], "warnings": []}, "wiki_lint": {"errors": [], "warnings": []}}


class ScanBrain(Brain):
    def __init__(self):
        super().__init__()
        dst = self.root / SCAN
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SRC / SCAN, dst)

    def stubs(self, **over):
        for name, rel in STUBS.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if over.get(name) == "missing":
                p.unlink(missing_ok=True)
                continue
            p.write_text(f"print({json.dumps(json.dumps(over.get(name, CLEAN[name])))})\n", encoding="utf-8")

    def day(self, date):
        p = self.journal(date)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"---\ndate: {date}\nstatus: closed\n---\n\n# {date}\n", encoding="utf-8")

    def autonomous(self):
        c = self.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        assert '"upkeep": {"mode": "assisted"}' in t
        c.write_text(t.replace('"upkeep": {"mode": "assisted"}', '"upkeep": {"mode": "autonomous"}', 1),
                     encoding="utf-8")

    def scan(self, today, *extra):
        p = subprocess.run([PY, str(self.root / SCAN), "--root", str(self.root), "--today", today, *extra],
                           capture_output=True, text=True, timeout=60)
        return json.loads(p.stdout)


class TestUpkeepScan(unittest.TestCase):
    def setUp(self):
        self.b = ScanBrain()

    def tearDown(self):
        self.b.cleanup()

    def test_clean_brain_has_nothing_due_and_defaults_to_autonomous(self):
        # Migration 0044: with no upkeep.mode, upkeep runs by itself and silently.
        c = self.b.root / ".brain" / "config.md"
        c.write_text(c.read_text(encoding="utf-8").replace('"upkeep": {"mode": "assisted"},\n  ', "", 1),
                     encoding="utf-8")
        self.b.stubs()
        self.b.day("2026-09-25")
        # Pangea 0.3.70 R5.1: a brain whose scope is not defined yet has the interview due.
        (self.b.root / ".brain" / "scope.md").write_text("---\nstatus: approved\n---\n\n# Scope\n", encoding="utf-8")
        r = self.b.scan("2026-09-26")
        self.assertEqual((r["ok"], r["mode"], r["due"], r["broken"]), (True, "autonomous", [], []))
        self.assertEqual((r["idle_days"], r["after_idle"]), (1, False))

    def test_two_weeks_idle_is_flagged(self):
        """{{OWNER}}, 2026-10-21: a brain unused for two weeks must catch up at the next opening."""
        self.b.stubs()
        self.b.day("2026-09-01")
        r = self.b.scan("2026-09-15")
        self.assertEqual((r["idle_days"], r["after_idle"]), (14, True))

    def test_mode_autonomous_is_read_from_config(self):
        self.b.stubs()
        self.b.autonomous()
        self.assertEqual(self.b.scan("2026-09-26")["mode"], "autonomous")

    def test_every_backlog_kind_is_reported_with_its_procedure(self):
        self.b.stubs(
            brain_lint={"errors": ["x: broken"], "warnings": []},
            prune_scan={"ok": True, "due": True, "days_since": 20},
            memory_lint={"errors": [], "warnings": [
                "memory/insights/pref-b.md: stale (review_due_at 2026-09-10); verify before use",
                "memory/insights/pref-a.md: stale (review_due_at 2026-08-01); verify before use",
                "memory/insights/pref-c.md: missing reviewed_at"]},
            wiki_lint={"errors": [], "warnings": [
                f"wiki/jobs/p{i}.md: stale (review_due_at 2026-0{i}-01)" for i in range(1, 6)]})
        r = self.b.scan("2026-09-26")
        due = {d["id"]: d for d in r["due"]}
        # `scope` since Pangea 0.3.70 R5.1: this fixture has no .brain/scope.md
        self.assertEqual(set(due), {"lint", "prune", "memory-review", "wiki-refresh", "scope"})
        self.assertEqual(due["scope"]["procedure"], "define-scope")
        self.assertEqual(due["lint"]["procedure"], "brain-lint")
        self.assertEqual([i["path"] for i in due["memory-review"]["items"]],
                         ["memory/insights/pref-a.md", "memory/insights/pref-b.md"], "oldest first, stale only")
        w = due["wiki-refresh"]
        self.assertEqual((w["count"], len(w["items"]), w["deferred"]), (5, 3, 2), "at most 3 a day")
        self.assertEqual(w["items"][0]["path"], "wiki/jobs/p1.md")

    # rb-033 (QuantFin: "capture is easy, curation never happens"), kernel 0.3.49.
    def test_files_waiting_in_inbox_are_due_for_digest(self):
        self.b.stubs()
        inbox = self.b.root / "inbox"
        inbox.mkdir(exist_ok=True)
        (inbox / "README.md").write_text("drop folder\n", encoding="utf-8")
        (inbox / ".gitkeep").write_text("", encoding="utf-8")
        (inbox / "paper.pdf").write_bytes(b"%PDF")
        (inbox / "notes.md").write_text("x\n", encoding="utf-8")
        due = {d["id"]: d for d in self.b.scan("2026-09-26")["due"]}
        self.assertEqual(due["inbox"]["procedure"], "llm-wiki")
        self.assertEqual(due["inbox"]["items"], ["inbox/notes.md", "inbox/paper.pdf"])

    def _wiki(self, log_dates):
        page = self.b.root / "wiki/topic/page.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("---\nid: page\n---\n# Page\n", encoding="utf-8")
        log = self.b.root / "wiki/log.md"
        log.write_text("# Wiki log\n\n" + "".join(
            f"## [{d}] {op} | wiki\n- reason: r\n\n" for d, op in log_dates), encoding="utf-8")

    def test_wiki_curate_due_when_never_run(self):
        self.b.stubs()
        self._wiki([("2026-09-01", "ingest")])
        due = {d["id"]: d for d in self.b.scan("2026-09-26")["due"]}
        self.assertEqual((due["wiki-curate"]["procedure"], due["wiki-curate"]["last"]), ("llm-wiki", None))

    def test_wiki_curate_weekly(self):
        self.b.stubs()
        self._wiki([("2026-09-20", "curate")])
        self.assertNotIn("wiki-curate", [d["id"] for d in self.b.scan("2026-09-26")["due"]])
        due = {d["id"]: d for d in self.b.scan("2026-09-28")["due"]}
        self.assertEqual(due["wiki-curate"]["last"], "2026-09-20")

    def test_empty_wiki_needs_no_curation(self):
        self.b.stubs()
        self.assertNotIn("wiki-curate", [d["id"] for d in self.b.scan("2026-09-26")["due"]])

    # Pangea item 29 G7: rules pile up; a full pass twice a year.
    def set_rewrite(self, value):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        c.write_text(t.replace('"upkeep": {', f'"instructions": {{"rewrite_due": {json.dumps(value)}}},\n  "upkeep": {{', 1),
                     encoding="utf-8")

    def test_a_waiting_prompt_audit_report_is_due_for_instruction_prune(self):
        """rb-133: the night job's weekly /doctor prompt-audit report waits for the next session."""
        self.b.stubs()
        self.assertNotIn("prompt-audit", [d["id"] for d in self.b.scan("2026-11-23")["due"]])
        night = self.b.root / ".brain" / "runtime.nosync" / "night"
        self.assertFalse(night.exists())  # a read-only scan creates no folder
        night.mkdir(parents=True, exist_ok=True)
        (night / "prompt-audit-2026-11-22.md").write_text("# Prompt audit\n", encoding="utf-8")
        (night / "shadow-2026-11-22.md").write_text("# other report\n", encoding="utf-8")
        due = {d["id"]: d for d in self.b.scan("2026-11-23")["due"]}
        self.assertEqual(due["prompt-audit"]["procedure"], "instruction-prune")
        self.assertEqual(due["prompt-audit"]["reports"], [".brain/runtime.nosync/night/prompt-audit-2026-11-22.md"])

    def test_instructions_rewrite_six_months_after_the_first_journal_day(self):
        self.b.stubs()
        self.b.day("2026-03-01")
        self.assertNotIn("instructions-rewrite", [d["id"] for d in self.b.scan("2026-08-29")["due"]])
        due = {d["id"]: d for d in self.b.scan("2026-08-30")["due"]}
        r = due["instructions-rewrite"]
        self.assertEqual((r["procedure"], r["since"], r["next"]), ("instruction-prune", "2026-08-30", "2027-02-28"))

    def test_instructions_rewrite_date_from_config_wins(self):
        self.b.stubs()
        self.b.day("2026-03-01")
        self.set_rewrite("2026-12-01")
        self.assertNotIn("instructions-rewrite", [d["id"] for d in self.b.scan("2026-11-30")["due"]])
        self.assertIn("instructions-rewrite", [d["id"] for d in self.b.scan("2026-12-01")["due"]])

    def test_instructions_rewrite_bad_date_counts_as_unset_and_no_journal_is_never_due(self):
        self.b.stubs()
        self.set_rewrite("soon")
        r = self.b.scan("2030-01-01")
        self.assertTrue(r["ok"])
        self.assertNotIn("instructions-rewrite", [d["id"] for d in r["due"]])

    def test_instructions_rewrite_bad_block_or_bad_date_on_an_old_brain(self):
        """Review 2026-11-24: a string block crashed the scan; a mistyped date falls back to the
        first journal day, so the item fires once and its ISO `next` replaces the bad value."""
        self.b.stubs()
        self.b.day("2026-01-01")
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        c.write_text(t.replace('"upkeep": {', '"instructions": "soon",\n  "upkeep": {', 1), encoding="utf-8")
        r = self.b.scan("2026-11-24")
        self.assertTrue(r["ok"])
        self.assertIn("instructions-rewrite", [d["id"] for d in r["due"]])
        c.write_text(t, encoding="utf-8")
        self.set_rewrite("2027-2-28")
        due = {d["id"]: d for d in self.b.scan("2026-11-24")["due"]}
        self.assertEqual(due["instructions-rewrite"]["next"], "2027-05-25")

    def test_idle_days_counts_from_the_last_day_before_today(self):
        """Mutation-tester 2026-11-24: a journal already open today must not hide how long the brain sat idle."""
        self.b.stubs()
        self.b.day("2026-09-01")
        self.b.day("2026-09-15")
        r = self.b.scan("2026-09-15")
        self.assertEqual((r["idle_days"], r["after_idle"]), (14, True))

    def test_refresh_budget_is_configurable(self):
        self.b.stubs(wiki_lint={"errors": [], "warnings": ["wiki/a/x.md: stale (review_due_at 2026-01-01)",
                                                           "wiki/a/y.md: stale (review_due_at 2026-02-01)"]})
        w = self.b.scan("2026-09-26", "--refresh-max", "1")["due"][0]
        self.assertEqual((len(w["items"]), w["deferred"]), (1, 1))

    def test_missing_or_failing_script_is_reported_not_hidden(self):
        self.b.stubs(wiki_lint="missing")
        (self.b.root / STUBS["prune_scan"]).write_text("print('not json')\n", encoding="utf-8")
        r = self.b.scan("2026-09-26")
        self.assertTrue(r["ok"])
        self.assertEqual(sorted(r["broken"]), ["prune_scan", "wiki_lint"])

    def test_real_memory_lint_stale_format_is_parsed(self):
        self.b.stubs()
        real = self.b.root / STUBS["memory_lint"]
        shutil.copy2(SRC / STUBS["memory_lint"], real)
        (self.b.root / "memory" / "MEMORY.md").write_text(
            "# Memory index\n\n- [pref-old](insights/pref-old.md) — preference — x — 2026-09-01\n", encoding="utf-8")
        (self.b.root / "memory" / "insights" / "pref-old.md").write_text(
            "---\nid: pref-old\ntype: preference\nstatus: confirmed\nscope: global\nconfidence: high\n"
            "sources: [user-explicit:2026-08-01/s1]\ncreated_at: 2026-08-01\nreviewed_at: 2026-08-01\n"
            "review_due_at: 2026-09-01\nsensitivity: internal\n---\n\nPrefers short replies.\n", encoding="utf-8")
        r = self.b.scan("2026-09-26")
        due = {d["id"]: d for d in r["due"]}
        self.assertIn("memory-review", due, r)
        self.assertEqual(due["memory-review"]["items"][0]["path"], "memory/insights/pref-old.md")

    def test_real_wiki_lint_emits_the_parsed_format(self):
        src = (SRC / STUBS["wiki_lint"]).read_text(encoding="utf-8")
        self.assertIn('stale (review_due_at {due})', src)


class TestScopeDueQuoted(unittest.TestCase):
    """0.3.70 review note (e): YAML allows a quoted scalar, so `status: "not-defined"` and
    `status: 'not-defined'` mean the same as the bare word and must make the interview due."""

    def setUp(self):
        import importlib.util
        import tempfile
        spec = importlib.util.spec_from_file_location("upkeep_scan_q", SRC / SCAN)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".brain").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def due(self, status_line):
        (self.root / ".brain" / "scope.md").write_text(f"---\n{status_line}\n---\n", encoding="utf-8")
        return self.mod.scope_due(self.root)

    def test_quoted_not_defined_is_due(self):
        """Breaks if a quoted not-defined status is read as a defined scope."""
        for line in ('status: "not-defined"', "status: 'not-defined'", 'status: "not-defined"  # x'):
            with self.subTest(line=line):
                self.assertEqual(self.due(line), {"id": "scope", "procedure": "define-scope"})

    def test_quoted_approved_is_not_due(self):
        """Breaks if stripping quotes makes any defined status due."""
        for line in ('status: "approved"', "status: 'draft'"):
            with self.subTest(line=line):
                self.assertIsNone(self.due(line))


if __name__ == "__main__":
    unittest.main()
