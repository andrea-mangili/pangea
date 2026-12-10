"""Tests for the memory nudge (nudge.py), skill-use audit and skill_usage.py.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_nudge.py -v
(also picked up by `unittest discover -s .brain/evals/hooks`). Migration 0018.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC, T_EVENING, T_MORNING, Brain, BrainTestCase  # noqa: E402

USAGE = SRC / ".claude/skills/capability-assessment/scripts/skill_usage.py"


class TestMemoryNudge(BrainTestCase):
    def stop(self, session="sess-A", active=False, now=T_MORNING):
        return self.b.hook("nudge.py", {"session_id": session, "hook_event_name": "Stop",
                                        "stop_hook_active": active}, now)

    def set_every(self, value):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        assert '"memory_every_turns": 15' in t
        c.write_text(t.replace('"memory_every_turns": 15', f'"memory_every_turns": {value}'), encoding="utf-8")

    def test_nudges_once_every_n_turns(self):
        self.set_every(3)
        outs = [self.stop()[1] for _ in range(7)]
        blocks = [i for i, o in enumerate(outs, 1) if o and o.get("decision") == "block"]
        self.assertEqual(blocks, [3, 6])
        self.assertIn("memory/insights/", outs[2]["reason"])
        self.assertIn("trust: user-said", outs[2]["reason"])
        self.assertNotIn("candidate", outs[2]["reason"])

    def test_continuation_not_counted(self):
        self.set_every(2)
        self.stop()
        rc, out, _ = self.stop(active=True)
        self.assertIsNone(out)
        rc, out, _ = self.stop()
        self.assertEqual(out["decision"], "block")

    def test_sessions_counted_separately(self):
        self.set_every(2)
        self.stop(session="sess-A")
        rc, out, _ = self.stop(session="sess-B")
        self.assertIsNone(out)
        rc, out, _ = self.stop(session="sess-A")
        self.assertEqual(out["decision"], "block")

    def test_disabled_with_zero(self):
        self.set_every(0)
        self.assertTrue(all(self.stop()[1] is None for _ in range(20)))

    def test_default_fifteen(self):
        outs = [self.stop()[1] for _ in range(15)]
        self.assertTrue(all(o is None for o in outs[:14]))
        self.assertEqual(outs[14]["decision"], "block")

    def test_deferred_while_journal_action_pending(self):
        self.set_every(1)
        self.b.prompt("buongiorno")  # pending open record for sess-A
        rc, out, _ = self.stop(now="2026-09-26T08:30:00+02:00")
        self.assertIsNone(out)
        rid = self.b.records()[0]["action_id"]
        self.b.state("consume", rid)
        self.b.state("complete-open", rid)
        rc, out, _ = self.stop(now="2026-09-26T08:31:00+02:00")
        self.assertEqual(out["decision"], "block")

    def test_state_file_private_and_without_session_id(self):
        self.set_every(5)
        self.stop(session="sess-SECRET-ID")
        files = list((self.b.root / ".brain/runtime.nosync/nudge").glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertNotIn("sess-SECRET-ID", files[0].name)
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)

    def test_corrupt_state_recovers(self):
        self.set_every(2)
        self.stop()
        f = next((self.b.root / ".brain/runtime.nosync/nudge").glob("*.json"))
        f.write_text("not json", encoding="utf-8")
        rc, out, _ = self.stop()
        self.assertEqual(rc, 0)
        self.assertIsNone(out)  # counter restarts at 1
        rc, out, _ = self.stop()
        self.assertEqual(out["decision"], "block")

    def test_invalid_input_fails_open(self):
        rc, out, _ = self.b.hook("nudge.py", None, raw="{not json")
        self.assertEqual(rc, 0)
        self.assertIn("nudge", out["systemMessage"])

    def test_other_events_ignored(self):
        rc, out, _ = self.b.hook("nudge.py", {"session_id": "s", "hook_event_name": "SessionEnd"})
        self.assertIsNone(out)
        self.assertFalse((self.b.root / ".brain/runtime.nosync/nudge").exists())


class TestSkillAudit(BrainTestCase):
    def log(self):
        p = self.b.root / ".brain/runtime.nosync/audit/2026-09-26.jsonl"
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def test_skill_tool_logged_by_name_only(self):
        self.b.hook("action-audit.py", {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Skill",
                                        "tool_input": {"skill": "llm-wiki", "args": "ARGS-MARKER"},
                                        "tool_response": {}})
        self.b.hook("action-audit.py", {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Skill",
                                        "tool_input": {"skill": "bad name; rm -rf /"}, "tool_response": {}})
        lines = self.log()
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["skill"], lines[0]["action_class"]), ("llm-wiki", "skill"))
        self.assertNotIn("ARGS-MARKER", json.dumps(lines))

    def test_slash_command_logged_prompt_not_kept(self):
        for prompt in ("/lesson PROMPT-MARKER spiegami i token", "/brain-lint", "  /handoff\nresto",
                       "spiegami /lesson", "/Users/someone/file.md", "buongiorno"):
            self.b.hook("action-audit.py", {"session_id": "s", "hook_event_name": "UserPromptSubmit",
                                            "prompt": prompt})
        lines = self.log()
        self.assertEqual([l["skill"] for l in lines], ["lesson", "brain-lint", "handoff"])
        self.assertTrue(all(l["agent"] == "user" and l["tool"] == "slash-command" for l in lines))
        self.assertNotIn("PROMPT-MARKER", json.dumps(lines))

    def test_skill_script_run_logged_by_name_only(self):
        """rb-171 check, 2026-12-02: brain-lint is used through its script, never loaded as a skill."""
        for cmd in ("python3 .claude/skills/brain-lint/scripts/brain_lint.py --json SECRET-MARKER",
                    "python3 /abs/brain/.claude/skills/daily-journal/scripts/journal_state.py status",
                    "python3 projects/x/run.py", "ls .claude/skills/"):
            self.b.hook("action-audit.py", {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Bash",
                                            "tool_input": {"command": cmd}, "tool_response": {}})
        lines = self.log()
        self.assertEqual([l.get("skill_script") for l in lines], ["brain-lint", "daily-journal", None, None])
        self.assertTrue(all(l["v"] == 3 for l in lines))  # audit v3 since evals-observability R1.5
        self.assertNotIn("SECRET-MARKER", json.dumps(lines))


class TestSkillUsage(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        for name in ("alpha", "beta", "gamma"):
            d = self.b.root / ".claude/skills" / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
        self.audit = self.b.root / ".brain/runtime.nosync/audit"
        self.audit.mkdir(parents=True)
        self.commit(".claude/skills", "2026-07-01")

    def commit(self, path, day):
        env = {"GIT_AUTHOR_DATE": f"{day}T12:00:00", "GIT_COMMITTER_DATE": f"{day}T12:00:00",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin:/usr/local/bin", "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
        git = ["git", "-C", str(self.b.root)]
        if not (self.b.root / ".git").exists():
            subprocess.run(git + ["init", "-q"], check=True, env=env)
        subprocess.run(git + ["add", path], check=True, env=env)
        subprocess.run(git + ["commit", "-q", "-m", path], check=True, env=env)

    def tearDown(self):
        self.b.cleanup()

    def test_young_skill_is_never_a_retirement_candidate(self):
        d = self.b.root / ".claude/skills/delta"
        d.mkdir()
        (d / "SKILL.md").write_text("---\nname: delta\n---\n", encoding="utf-8")
        self.commit(".claude/skills/delta", "2026-09-28")
        (self.b.root / ".claude/skills/epsilon").mkdir()
        (self.b.root / ".claude/skills/epsilon/SKILL.md").write_text("---\nname: epsilon\n---\n", encoding="utf-8")
        self.entry("2026-08-01", "alpha")
        out = self.run_usage("2026-10-01")
        self.assertNotIn("delta", out["retirement_candidates"])     # created 3 days ago, zero uses
        self.assertNotIn("epsilon", out["retirement_candidates"])   # untracked: counts as today
        self.assertIn("beta", out["retirement_candidates"])

    def entry(self, day, skill, cls="skill", v=2, **extra):
        e = {"at": f"{day}T10:00:00+02:00", "action_class": cls, "skill": skill, **extra}
        if v:
            e["v"] = v
        with (self.audit / f"{day}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")

    def run_usage(self, today):
        p = subprocess.run([PY, str(USAGE), "--root", str(self.b.root), "--today", today],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_young_log_retires_nothing(self):
        self.entry("2026-09-20", "alpha")
        out = self.run_usage("2026-10-01")
        self.assertEqual(out["coverage_days"], 11)
        self.assertEqual(out["retirement_candidates"], [])
        self.assertIn("11 of 60", out["note"])

    def test_default_window_is_60_days(self):
        """{{OWNER}}, 2026-12-02: 60 days (the Giornale lesson of 2026-11-27 said 60-90)."""
        self.entry("2026-08-10", "alpha")
        out = self.run_usage("2026-10-01")
        self.assertEqual(out["window_days"], 60)
        self.assertEqual(out["retirement_candidates"], [])  # 52 days of log only

    def test_script_runs_and_skill_reads_count_as_use(self):
        self.entry("2026-08-01", None, cls="shell", skill_script="alpha")
        self.entry("2026-08-01", None, cls="read", target=".claude/skills/beta/SKILL.md")
        out = self.run_usage("2026-10-01")
        usage = {s["name"]: s["uses"] for s in out["skills"]}
        self.assertEqual((usage["alpha"], usage["beta"]), (1, 1))
        self.entry("2026-09-20", None, cls="shell", skill_script="alpha")
        self.entry("2026-09-21", None, cls="read", target=".claude/skills/beta/references/x.md")
        self.assertEqual(self.run_usage("2026-10-01")["retirement_candidates"], ["gamma"])

    def test_log_without_script_tracking_retires_nothing(self):
        """Entries written before v2 never saw script runs: their days do not count as coverage."""
        self.entry("2026-07-01", "alpha", v=0)
        self.entry("2026-09-20", "alpha")
        out = self.run_usage("2026-10-01")
        self.assertEqual(out["coverage_since"], "2026-09-20")
        self.assertEqual(out["retirement_candidates"], [])

    def test_skill_of_an_active_cloud_routine_is_never_a_candidate(self):
        """weekly-watch runs source-watch in the cloud: the local audit never sees it."""
        (self.b.root / ".brain/system-registry.md").write_text(
            "# Systems\n\n- system_id: sys-routine-w\n  location: claude.ai routine `trig_x`; skill `beta` (routine mode)\n"
            "  status: active\n\n- system_id: sys-old\n  location: routine; skill `gamma`\n  status: retired\n",
            encoding="utf-8")
        self.entry("2026-08-01", "alpha")
        out = self.run_usage("2026-10-01")
        self.assertEqual(out["scheduled"], ["beta"])
        self.assertEqual(out["retirement_candidates"], ["alpha", "gamma"])

    def test_unused_skills_listed_after_window(self):
        self.entry("2026-08-01", "alpha")
        self.entry("2026-08-01", "beta")
        self.entry("2026-09-25", "project:alpha")  # prefixed form counts
        self.entry("2026-09-25", "not-a-project-skill")
        self.entry("2026-09-26", "gamma", cls="shell")  # not a skill entry
        out = self.run_usage("2026-10-01")
        usage = {s["name"]: s for s in out["skills"]}
        self.assertEqual(usage["alpha"]["uses"], 2)
        self.assertEqual(usage["alpha"]["last_used"], "2026-09-25")
        self.assertEqual(out["retirement_candidates"], ["beta", "gamma"])
        self.assertEqual(out["bucket"], "needs-approval")

    def test_the_configured_runtime_folder_is_read(self):
        """personal-brain, 2026-11-10: paths.runtime was .brain/runtime; the audit went there, the reader looked elsewhere."""
        cfg = self.b.root / ".brain/config.md"
        text = cfg.read_text(encoding="utf-8")
        self.assertIn('"runtime": ".brain/runtime.nosync"', text)
        cfg.write_text(text.replace('"runtime": ".brain/runtime.nosync"', '"runtime": ".brain/runtime"'), encoding="utf-8")
        self.audit = self.b.root / ".brain/runtime/audit"
        self.audit.mkdir(parents=True)
        self.entry("2026-09-25", "alpha")
        usage = {s["name"]: s for s in self.run_usage("2026-10-01")["skills"]}
        self.assertEqual(usage["alpha"]["uses"], 1)

    def test_no_audit(self):
        for f in self.audit.iterdir():
            f.unlink()
        out = self.run_usage("2026-10-01")
        self.assertIsNone(out["coverage_since"])
        self.assertEqual(out["retirement_candidates"], [])


if __name__ == "__main__":
    unittest.main()
