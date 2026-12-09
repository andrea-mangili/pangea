"""Tests for brain-prune (prune_scan.py, prune_apply.py) and the Read counter
in action-audit.py. Migration 0030; {{OWNER}}'s rules of 2026-10-17.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_brain_prune.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC, Brain, BrainTestCase  # noqa: E402

SCAN = SRC / ".claude/skills/brain-prune/scripts/prune_scan.py"
APPLY = SRC / ".claude/skills/brain-prune/scripts/prune_apply.py"
TODAY = "2026-12-15"


def fm(**kv) -> str:
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in kv.items()) + "---\n\nbody\n"


class PruneBase(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.r = self.b.root
        self.audit = self.r / ".brain/runtime.nosync/audit"
        self.audit.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.b.cleanup()

    def write(self, rel, text):
        p = self.r / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def commit(self, path, day):
        env = {"GIT_AUTHOR_DATE": f"{day}T12:00:00", "GIT_COMMITTER_DATE": f"{day}T12:00:00",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin:/usr/local/bin", "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
        git = ["git", "-C", str(self.r)]
        if not (self.r / ".git").exists():
            subprocess.run(git + ["init", "-q"], check=True, env=env)
        subprocess.run(git + ["add", path], check=True, env=env)
        subprocess.run(git + ["commit", "-q", "-m", path], check=True, env=env)

    def read_entry(self, day, target):
        with (self.audit / f"{day}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": f"{day}T10:00:00+01:00", "action_class": "read", "target": target}) + "\n")

    def call(self, script, *args):
        p = subprocess.run([PY, str(script), "--root", str(self.r), *args],
                           capture_output=True, text=True, timeout=60)
        return p.returncode, json.loads(p.stdout)


class TestScan(PruneBase):
    def setUp(self):
        super().setUp()
        self.write("projects/old-unread.md", "# old\n")
        self.write("projects/old-read.md", "# read\n")
        self.write("wiki/topic/stable-rule.md", fm(stable="true"))
        self.write("memory/insights/overdue.md", fm(status="confirmed", review_due_at="2026-11-01"))
        self.write("memory/insights/gone.md", fm(status="superseded", review_due_at="2026-01-01"))
        self.write(".claude/skills/oldskill/SKILL.md", fm(name="oldskill"))
        self.commit(".", "2026-09-01")
        self.write(".claude/skills/newskill/SKILL.md", fm(name="newskill"))
        self.write("projects/fresh.md", "# fresh\n")
        self.commit(".", "2026-12-10")
        self.read_entry("2026-10-01", "projects/old-read.md")

    def suspects(self):
        code, out = self.call(SCAN, "--today", TODAY, "--top", "50")
        self.assertEqual(code, 0)
        return {i["path"]: i for i in out["suspects"]}, out

    def test_signals_not_verdicts(self):
        s, out = self.suspects()
        self.assertIn("never read", " ".join(s["projects/old-unread.md"]["reasons"]))
        self.assertNotIn("projects/old-read.md", s)          # read: kept out
        self.assertNotIn("wiki/topic/stable-rule.md", s)     # old but stable
        self.assertNotIn("projects/fresh.md", s)
        self.assertIn("review_due_at", s["memory/insights/overdue.md"]["reasons"][0])
        self.assertNotIn("memory/insights/gone.md", s)       # already superseded
        self.assertIn(".claude/skills/oldskill/SKILL.md", s)
        self.assertNotIn(".claude/skills/newskill/SKILL.md", s)  # young skill, zero uses
        self.assertTrue(all(i["bucket"] == "auto-apply" for i in s.values()))

    def test_reads_in_the_configured_runtime_folder_count(self):
        """personal-brain, 2026-11-10: paths.runtime was .brain/runtime; reads logged there must keep a page out."""
        cfg = self.r / ".brain/config.md"
        text = cfg.read_text(encoding="utf-8")
        cfg.write_text(text.replace('"runtime": ".brain/runtime.nosync"', '"runtime": ".brain/runtime"'), encoding="utf-8")
        for f in self.audit.iterdir():
            f.unlink()
        self.audit = self.r / ".brain/runtime/audit"
        self.audit.mkdir(parents=True)
        for day in ("2026-10-01", "2026-11-20"):
            self.read_entry(day, "projects/old-unread.md")
        s, _ = self.suspects()
        self.assertNotIn("projects/old-unread.md", s)

    def test_young_read_log_is_not_a_signal(self):
        for f in self.audit.iterdir():
            f.unlink()
        self.read_entry("2026-12-10", "projects/old-read.md")
        s, out = self.suspects()
        self.assertIn("5 of 30", out["note"])
        self.assertIn("projects/old-read.md", s)             # flagged on age only, as a hint
        self.assertNotIn(".claude/skills/oldskill/SKILL.md", s)

    def test_due_reads_prune_lines(self):
        code, out = self.call(SCAN, "--due", "--today", TODAY)
        self.assertTrue(out["due"])
        self.assertIsNone(out["last_run"])
        self.write("journal/2026/12/2026-12-05.md", "## Log\n- 10:00 prune: 3 keep, 1 remove\n")
        self.assertFalse(self.call(SCAN, "--due", "--today", TODAY)[1]["due"])
        self.assertTrue(self.call(SCAN, "--due", "--today", "2026-12-20")[1]["due"])


class TestApply(PruneBase):
    def setUp(self):
        super().setUp()
        self.write("projects/draft_v1.md", "x\n")
        self.write("projects/notes.md", "y\n")
        self.write("wiki/page.md", fm(reviewed_at="2026-09-01", review_due_at="2026-11-01"))
        self.write("memory/insights/m.md", fm(status="confirmed"))
        self.write(".claude/skills/olds/SKILL.md", fm(name="olds"))
        self.write(".claude/skills/olds/scripts/x.py", "pass\n")

    def decide(self, items, approved=True):
        d = {"items": items}
        if approved:
            d["approved_by"] = "{{OWNER}}"
        p = self.r / "dec.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        return str(p)

    def test_needs_approval_and_dry_run_changes_nothing(self):
        item = [{"path": "projects/notes.md", "destiny": "remove", "mode": "delete", "reason": "old"}]
        self.assertEqual(self.call(APPLY, self.decide(item, approved=False))[0], 1)
        code, out = self.call(APPLY, self.decide(item))
        self.assertTrue(out["dry_run"])
        self.assertTrue((self.r / "projects/notes.md").exists())
        self.assertFalse((self.r / ".brain/prune-report.md").exists())

    def test_four_destinies(self):
        items = [
            {"path": "wiki/page.md", "destiny": "keep", "reason": "still true"},
            {"path": "projects/draft_v1.md", "destiny": "remove", "mode": "delete", "reason": "superseded draft"},
            {"path": "projects/notes.md", "destiny": "remove", "mode": "archive", "reason": "uncertain"},
            {"path": ".claude/skills/olds/SKILL.md", "destiny": "remove", "mode": "delete", "reason": "unused"},
            {"path": "memory/insights/m.md", "destiny": "update", "reason": "Python 3.9 -> 3.14"},
        ]
        code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY, "--window-days", "90")
        self.assertEqual(code, 0, out)
        page = (self.r / "wiki/page.md").read_text(encoding="utf-8")
        self.assertIn(f"reviewed_at: {TODAY}", page)
        self.assertIn("review_due_at: 2027-03-15", page)
        self.assertFalse((self.r / "projects/draft_v1.md").exists())
        arch = self.r / ".brain/archive.nosync" / TODAY
        self.assertTrue((arch / "projects/notes.md").exists())
        self.assertTrue((arch / ".claude/skills/olds/scripts/x.py").exists())   # skills: whole folder, archived
        self.assertEqual((self.r / ".brain/archive.nosync/.gitignore").read_text(), "*\n")
        report = (self.r / ".brain/prune-report.md").read_text(encoding="utf-8")
        self.assertEqual(report.count(f"- {TODAY} — "), 5)
        self.assertIn("remove/archive — unused", report)
        self.assertFalse((self.r / ".brain/runtime.nosync/locks/prune.lock").exists())

    def test_refusals(self):
        for item, why in (
            ({"path": "memory/insights/m.md", "destiny": "remove", "mode": "delete", "reason": "r"}, "brain-memory"),
            ({"path": "journal/2026/x.md", "destiny": "keep", "reason": "r"}, "protected"),
            ({"path": "../outside.md", "destiny": "keep", "reason": "r"}, "repo-relative"),
            ({"path": "projects/notes.md", "destiny": "burn", "reason": "r"}, "destiny"),
            ({"path": "projects/notes.md", "destiny": "keep", "reason": ""}, "reason"),
        ):
            code, out = self.call(APPLY, self.decide([item]), "--apply")
            self.assertEqual(code, 1)
            self.assertIn(why, out["error"])
        self.assertTrue((self.r / "memory/insights/m.md").exists())

    def test_duplicate_or_nested_removes_are_refused_before_acting(self):
        for items in (
            [{"path": "projects/notes.md", "destiny": "remove", "mode": "delete", "reason": "a"},
             {"path": "projects/notes.md", "destiny": "remove", "mode": "archive", "reason": "b"}],
            [{"path": ".claude/skills/olds/SKILL.md", "destiny": "remove", "mode": "delete", "reason": "a"},
             {"path": ".claude/skills/olds/scripts/x.py", "destiny": "remove", "mode": "delete", "reason": "b"}],
        ):
            code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY)
            self.assertEqual(code, 1, out)
            self.assertIn("duplicate or nested", out["error"])
        self.assertTrue((self.r / "projects/notes.md").exists())
        self.assertTrue((self.r / ".claude/skills/olds/scripts/x.py").exists())
        self.assertFalse((self.r / ".brain/prune-report.md").exists())

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_unwritable_remove_file_itself_stops_the_run(self):
        # a deny on the file (literal or glob) while its folder stays writable
        draft = self.r / "projects/draft_v1.md"
        draft.chmod(0o444)
        try:
            items = [{"path": "projects/notes.md", "destiny": "remove", "mode": "delete", "reason": "a"},
                     {"path": "projects/draft_v1.md", "destiny": "remove", "mode": "delete", "reason": "b"}]
            code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY)
        finally:
            draft.chmod(0o644)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["unwritable"], ["projects/draft_v1.md"])
        self.assertTrue((self.r / "projects/notes.md").exists())

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_unwritable_paths_change_nothing_and_return_an_edit_plan(self):
        # the Bash sandbox protects .brain/*.md and memory/insights (2026-11-22): the run must
        # refuse before acting, never half-apply, and hand back exact lines for the Edit tool
        report = self.write(".brain/prune-report.md", "# Prune report\n\n")
        page = self.r / "wiki/page.md"
        report.chmod(0o444)
        page.chmod(0o444)
        try:
            items = [
                {"path": "projects/draft_v1.md", "destiny": "remove", "mode": "delete", "reason": "superseded"},
                {"path": "wiki/page.md", "destiny": "keep", "reason": "still true"},
            ]
            code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY, "--window-days", "90")
        finally:
            report.chmod(0o644)
            page.chmod(0o644)
        self.assertEqual(code, 1, out)
        self.assertIn("not writable", out["error"])
        self.assertEqual(sorted(out["unwritable"]), [".brain/prune-report.md", "wiki/page.md"])
        self.assertTrue((self.r / "projects/draft_v1.md").exists())          # nothing applied
        self.assertEqual(report.read_text(encoding="utf-8"), "# Prune report\n\n")
        self.assertIn("reviewed_at: 2026-09-01", page.read_text(encoding="utf-8"))
        plan = out["edit_plan"]
        self.assertEqual(plan["removes"], [{"path": "projects/draft_v1.md", "mode": "delete"}])
        self.assertEqual(plan["stamps"], [{"path": "wiki/page.md", "reviewed_at": TODAY,
                                           "review_due_at": "2027-03-15"}])
        self.assertEqual(plan["report_lines"], [
            f"- {TODAY} — `projects/draft_v1.md` — remove/delete — superseded",
            f"- {TODAY} — `wiki/page.md` — keep (stamped) — still true",
        ])
        self.assertFalse((self.r / ".brain/runtime.nosync/locks/prune.lock").exists())

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_unwritable_remove_folder_stops_before_the_first_change(self):
        # a skill folder the sandbox protects (.claude/skills): the earlier delete must not happen
        skills = self.r / ".claude/skills"
        skills.chmod(0o555)
        try:
            items = [
                {"path": "projects/draft_v1.md", "destiny": "remove", "mode": "delete", "reason": "superseded"},
                {"path": ".claude/skills/olds/SKILL.md", "destiny": "remove", "mode": "delete", "reason": "unused"},
            ]
            code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY)
        finally:
            skills.chmod(0o755)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["unwritable"], [".claude/skills"])
        self.assertTrue((self.r / "projects/draft_v1.md").exists())
        self.assertTrue((self.r / ".claude/skills/olds/SKILL.md").exists())
        self.assertFalse((self.r / ".brain/prune-report.md").exists())
        self.assertEqual(out["edit_plan"]["removes"][1], {
            "path": ".claude/skills/olds", "mode": "archive",
            "archive_to": f".brain/archive.nosync/{TODAY}/.claude/skills/olds"})

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_missing_report_in_a_protected_folder_is_not_created(self):
        brain = self.r / ".brain"
        brain.chmod(0o555)
        try:
            items = [{"path": "projects/notes.md", "destiny": "keep", "reason": "r"}]
            code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY)
        finally:
            brain.chmod(0o755)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["unwritable"], [".brain/prune-report.md"])
        self.assertFalse((self.r / ".brain/prune-report.md").exists())
        self.assertEqual([p.name for p in brain.iterdir() if p.name.startswith(".prune-probe")], [])

    def test_stamps_list_only_the_date_keys_the_file_has(self):
        self.write("projects/half.md", fm(reviewed_at="2026-09-01"))
        items = [{"path": "projects/half.md", "destiny": "keep", "reason": "r"}]
        code, out = self.call(APPLY, self.decide(items), "--today", TODAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["edit_plan"]["stamps"], [{"path": "projects/half.md", "reviewed_at": TODAY}])

    def test_stamp_replaces_only_the_frontmatter(self):
        # body quotes the very same key line: only the front matter is renewed
        self.write("projects/half.md", "---\nreviewed_at: 2026-09-01\n---\n\nquote: reviewed_at: 2026-09-01\n")
        items = [{"path": "projects/half.md", "destiny": "keep", "reason": "r"}]
        code, out = self.call(APPLY, self.decide(items), "--apply", "--today", TODAY)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.r / "projects/half.md").read_text(encoding="utf-8"),
                         f"---\nreviewed_at: {TODAY}\n---\n\nquote: reviewed_at: 2026-09-01\n")

    def test_only_skill_md_removes_the_whole_skill_folder(self):
        # a SKILL.md outside .claude/skills is a plain file; another file inside a skill is itself,
        # but still archived (skills are always archived)
        self.write("projects/SKILL.md", "x\n")
        items = [
            {"path": "projects/SKILL.md", "destiny": "remove", "mode": "delete", "reason": "a"},
            {"path": ".claude/skills/olds/scripts/x.py", "destiny": "remove", "mode": "delete", "reason": "b"},
        ]
        code, out = self.call(APPLY, self.decide(items), "--today", TODAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["edit_plan"]["removes"], [
            {"path": "projects/SKILL.md", "mode": "delete"},
            {"path": ".claude/skills/olds/scripts/x.py", "mode": "archive",
             "archive_to": f".brain/archive.nosync/{TODAY}/.claude/skills/olds/scripts/x.py"},
        ])

    def test_directories_are_always_archived(self):
        self.write("projects/dir/a.md", "x\n")
        items = [{"path": "projects/dir", "destiny": "remove", "mode": "delete", "reason": "a"}]
        code, out = self.call(APPLY, self.decide(items), "--today", TODAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["edit_plan"]["removes"], [
            {"path": "projects/dir", "mode": "archive",
             "archive_to": f".brain/archive.nosync/{TODAY}/projects/dir"}])
        self.assertEqual(out["edit_plan"]["report_lines"], [f"- {TODAY} — `projects/dir` — remove/archive — a"])

    @unittest.skipIf(os.geteuid() == 0, "root ignores file modes")
    def test_archive_folder_only_matters_for_archives(self):
        report = self.write(".brain/prune-report.md", "# Prune report\n\n")
        brain = self.r / ".brain"
        brain.chmod(0o555)
        try:
            delete = [{"path": "projects/draft_v1.md", "destiny": "remove", "mode": "delete", "reason": "r"}]
            code1, out1 = self.call(APPLY, self.decide(delete), "--apply", "--today", TODAY)
            arch = [{"path": "projects/notes.md", "destiny": "remove", "mode": "archive", "reason": "r"}]
            code2, out2 = self.call(APPLY, self.decide(arch), "--apply", "--today", TODAY)
        finally:
            brain.chmod(0o755)
        self.assertEqual(code1, 0, out1)
        self.assertFalse((self.r / "projects/draft_v1.md").exists())
        self.assertEqual(code2, 1, out2)
        self.assertEqual(out2["unwritable"], [".brain/archive.nosync"])
        self.assertTrue((self.r / "projects/notes.md").exists())
        self.assertNotIn("notes.md", report.read_text(encoding="utf-8"))

    def test_dry_run_shows_the_report_lines(self):
        items = [{"path": "wiki/page.md", "destiny": "keep", "reason": "still true"}]
        code, out = self.call(APPLY, self.decide(items), "--today", TODAY)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["edit_plan"]["report_lines"],
                         [f"- {TODAY} — `wiki/page.md` — keep (stamped) — still true"])
        self.assertFalse((self.r / ".brain/prune-report.md").exists())

    def test_one_pruner_at_a_time(self):
        # the kernel's shared lock (_lib/lock.py, a directory with owner.json), not a private file (ob-003)
        import time
        lock = self.r / ".brain/runtime.nosync/locks/prune.lock"
        lock.mkdir(parents=True)
        owner = lambda ts: json.dumps({"name": "prune", "owner": "other", "pid": 1, "started_ts": ts})
        (lock / "owner.json").write_text(owner(time.time()))
        item = [{"path": "projects/notes.md", "destiny": "keep", "reason": "r"}]
        code, out = self.call(APPLY, self.decide(item), "--apply", "--session", "me")
        self.assertEqual(code, 1)
        self.assertIn("held by other", out["error"])
        (lock / "owner.json").write_text(owner(time.time() - 7 * 3600))  # stale after 6 hours
        self.assertEqual(self.call(APPLY, self.decide(item), "--apply", "--session", "me")[0], 0)
        self.assertFalse(lock.exists())

    def set_config(self, **paths_and_storage):
        cfg_md = self.r / ".brain/config.md"
        text = cfg_md.read_text(encoding="utf-8")
        start = text.index("```json brain-config\n") + len("```json brain-config\n")
        end = text.index("\n```", start)
        cfg = json.loads(text[start:end])
        cfg["paths"]["archive"] = paths_and_storage["archive"]
        cfg.setdefault("storage", {})["archive_ttl_days"] = paths_and_storage.get("ttl", 30)
        cfg_md.write_text(text[:start] + json.dumps(cfg, indent=2) + text[end:], encoding="utf-8")

    def test_archive_path_from_config(self):
        self.set_config(archive=".tmp/archive")
        item = [{"path": "projects/notes.md", "destiny": "remove", "mode": "archive", "reason": "uncertain"}]
        code, out = self.call(APPLY, self.decide(item), "--apply", "--today", TODAY)
        self.assertEqual(code, 0, out)
        self.assertTrue((self.r / ".tmp/archive" / TODAY / "projects/notes.md").exists())
        self.assertFalse((self.r / ".brain/archive.nosync").exists())

    def test_archive_path_outside_the_brain_refused(self):
        self.set_config(archive="../elsewhere")
        item = [{"path": "projects/notes.md", "destiny": "remove", "mode": "archive", "reason": "uncertain"}]
        code, out = self.call(APPLY, self.decide(item), "--apply", "--today", TODAY)
        self.assertEqual(code, 1)
        self.assertTrue((self.r / "projects/notes.md").exists())

    def test_scan_lists_archives_past_their_ttl(self):
        self.set_config(archive=".tmp/archive", ttl=30)
        for day in ("2026-11-01", "2026-12-01", "not-a-date"):
            self.write(f".tmp/archive/{day}/x.md", "x\n")
        code, out = self.call(SCAN, "--today", TODAY)
        self.assertEqual(code, 0)
        self.assertEqual(out["old_archives"], {"ttl_days": 30, "count": 1, "paths": [".tmp/archive/2026-11-01"]})


class TestReadCounter(BrainTestCase):
    def read(self, path):
        self.b.hook("action-audit.py", {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Read",
                                        "tool_input": {"file_path": str(path)}, "tool_response": {}})

    def test_reads_counted_by_path_in_reviewable_layers_only(self):
        self.read(self.b.root / "memory/working.md")
        self.read(self.b.root / "journal/2026/09/2026-09-26.md")
        self.read("/etc/hosts")
        logs = list((self.b.root / ".brain/runtime.nosync/audit").glob("*.jsonl"))
        lines = [json.loads(l) for f in logs for l in f.read_text(encoding="utf-8").splitlines()]
        reads = [l for l in lines if l.get("action_class") == "read"]
        self.assertEqual([l["target"] for l in reads], ["memory/working.md"])
        self.assertNotIn("content", reads[0])


if __name__ == "__main__":
    unittest.main()
