"""Tests for compact-handoff.py (Pangea plan item 47: a handoff at every compaction).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_compact_handoff.py" -v

Reuses the fixture brain of test_hooks.py, made a git repository, with the handoff skill's
script copied in; HOME points to an empty folder so the user's own skill is never used.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_hooks import PY, SRC, Brain  # noqa: E402

# The origin brain keeps the global skill's source; an installed kit ships it as a project skill.
HANDOFF_SRC = next((p for p in (
    SRC / "projects/brain-system/brain-corrections/global-skills/handoff/scripts/handoff.py",
    SRC / ".claude/skills/handoff/scripts/handoff.py") if p.is_file()),
    SRC / ".claude/skills/handoff/scripts/handoff.py")
SID = "AbCd1234-5678-90ef-aaaa-bbbbbbbbbbbb"
NOW = "2026-09-26T10:00:00+02:00"
SUMMARY = ("# Handoff: synthetic focus\n## Goal\nFinish the synthetic task.\n"
           "## Next Steps\n1. Run the synthetic test.\n")


class CBrain(Brain):
    def __init__(self, with_script=True):
        super().__init__()
        self.home = Path(tempfile.mkdtemp(prefix="home "))
        if with_script:
            d = self.root / ".claude/skills/handoff/scripts"
            d.mkdir(parents=True)
            shutil.copy2(HANDOFF_SRC, d / "handoff.py")
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        for args in (("init", "-q"), ("add", "AGENTS.md"), ("commit", "-q", "-m", "first commit")):
            subprocess.run(["git", "-C", str(self.root), *args], env=env, check=True,
                           capture_output=True)
        (self.root / "dirty.txt").write_text("x\n", encoding="utf-8")

    def cleanup(self):
        shutil.rmtree(self.home, ignore_errors=True)
        super().cleanup()

    def env(self, now=NOW):
        e = super().env(now)
        e["HOME"] = str(self.home)
        return e

    def run(self, payload, now=NOW):
        data = json.dumps(payload)
        p = subprocess.run([PY, str(self.root / ".claude/hooks/compact-handoff.py")], input=data,
                           capture_output=True, text=True, env=self.env(now), timeout=60)
        return p.returncode, p.stdout, p.stderr

    def pre(self, trigger="auto", sid=SID, **extra):
        return self.run({"session_id": sid, "hook_event_name": "PreCompact", "trigger": trigger,
                         "custom_instructions": None, "cwd": str(self.root), **extra})

    def post(self, trigger="auto", summary=SUMMARY, sid=SID, **extra):
        return self.run({"session_id": sid, "hook_event_name": "PostCompact", "trigger": trigger,
                         "compact_summary": summary, "cwd": str(self.root), **extra})

    def start(self, source="compact", sid=SID, **extra):
        rc, out, err = self.run({"session_id": sid, "hook_event_name": "SessionStart",
                                 "source": source, "cwd": str(self.root), **extra})
        return rc, (json.loads(out) if out.strip() else None), err

    def rt(self):
        return self.root / ".brain/runtime.nosync/compact-handoff"

    def handoffs(self):
        d = self.root / ".handoffs.nosync"
        return sorted(p for p in d.glob("*.md")) if d.is_dir() else []

    def set_cfg(self, block):
        c = self.root / ".brain/config.md"
        t = c.read_text(encoding="utf-8")
        c.write_text(t.replace('"source_watch": {', block + ',\n  "source_watch": {', 1),
                     encoding="utf-8")


class Base(unittest.TestCase):
    def setUp(self):
        self.b = CBrain()

    def tearDown(self):
        self.b.cleanup()


class TestPreCompact(Base):
    def test_prints_handoff_template_as_summary_instructions(self):
        for trigger in ("auto", "manual"):
            with self.subTest(trigger=trigger):
                rc, out, _ = self.b.pre(trigger)
                self.assertEqual(rc, 0)
                for section in ("## Goal", "## Current Progress", "## What Worked",
                                "## What Didn't Work", "## Decisions", "## Next Steps",
                                "## Read First"):
                    self.assertIn(section, out)
                self.assertLess(len(out), 10000)  # docs: keep stdout under 10,000 characters
                with self.assertRaises(ValueError):  # plain instructions, never a JSON decision
                    json.loads(out)

    def test_saves_evidence_snapshot(self):
        self.b.pre("manual")
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["trigger"], "manual")
        self.assertIn("first commit", snap["log"])
        self.assertIn("dirty.txt", snap["status"])
        self.assertTrue(snap["head"])
        self.assertEqual(snap["at"], NOW)

    def test_status_is_capped(self):
        for i in range(45):
            (self.b.root / f"extra-{i:02d}.txt").write_text("x", encoding="utf-8")
        self.b.pre()
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        total = len(subprocess.run(["git", "-C", str(self.b.root), "status", "--short"],
                                   capture_output=True, text=True).stdout.splitlines())
        self.assertGreater(total, 41)
        lines = snap["status"].splitlines()
        self.assertEqual(len(lines), 41)
        self.assertEqual(lines[-1], f"... and {total - 40} more")

    def test_unknown_trigger_and_subagent_do_nothing(self):
        for kwargs in ({"trigger": "other"}, {"agent_id": "a1"}):
            with self.subTest(**kwargs):
                trig = kwargs.pop("trigger", "auto")
                rc, out, _ = self.b.pre(trig, **kwargs)
                self.assertEqual((rc, out), (0, ""))
                self.assertFalse((self.b.rt() / f"{SID}.pre.json").exists())


class TestPostCompact(Base):
    def test_files_summary_with_evidence_as_open_handoff(self):
        self.b.pre("auto")
        rc, out, _ = self.b.post("auto")
        self.assertEqual((rc, out), (0, ""))
        files = self.b.handoffs()
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].name.endswith("-compact-auto-abcd1234.md"), files[0].name)
        text = files[0].read_text(encoding="utf-8")
        self.assertIn("status: open", text)
        self.assertIn('topic: "Automatic handoff at auto compaction"', text)
        self.assertIn("# Handoff: synthetic focus", text)
        self.assertIn("## Evidence at compaction", text)
        self.assertIn("dirty.txt", text)
        self.assertIn("first commit", text)
        self.assertIn(NOW, text)
        ptr = json.loads((self.b.rt() / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertEqual(ptr["path"], f".handoffs.nosync/{files[0].name}")
        self.assertEqual(ptr["trigger"], "auto")
        self.assertFalse((self.b.rt() / f"{SID}.pre.json").exists())

    def test_without_pre_snapshot_takes_one_now(self):
        self.b.post("manual")
        text = self.b.handoffs()[0].read_text(encoding="utf-8")
        self.assertIn("## Evidence at compaction", text)
        self.assertIn("dirty.txt", text)

    def test_empty_summary_records_error_and_writes_nothing(self):
        for summary in ("", "   \n", None):
            with self.subTest(summary=summary):
                self.b.post("auto", summary=summary)
                self.assertEqual(self.b.handoffs(), [])
                ptr = json.loads((self.b.rt() / f"{SID}.json").read_text(encoding="utf-8"))
                self.assertIn("no summary", ptr["error"])
                self.assertNotIn("path", ptr)

    def test_secret_in_summary_is_refused_by_handoff_script(self):
        self.b.post("auto", summary=SUMMARY + "\nkey sk-ant-" + "a" * 30 + "\n")
        self.assertEqual(self.b.handoffs(), [])
        ptr = json.loads((self.b.rt() / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertIn("secret", ptr["error"])

    def test_two_compactions_two_handoffs_never_overwritten(self):
        # handoff.py names files by the real minute: same trigger twice in a row collides
        self.b.post("manual")
        self.b.post("manual", summary=SUMMARY + "second\n")
        files = self.b.handoffs()
        self.assertEqual(len(files), 2)
        self.assertTrue(any(f.name.endswith("-compact-manual-abcd1234-again.md") for f in files))
        ptr = json.loads((self.b.rt() / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertTrue(ptr["path"].endswith("-again.md"))
        self.assertIn("second", (self.b.root / ptr["path"]).read_text(encoding="utf-8"))


class TestPostCompactNoScript(unittest.TestCase):
    def test_missing_script_records_error(self):
        b = CBrain(with_script=False)
        try:
            rc, _, _ = b.post("auto")
            self.assertEqual(rc, 0)
            ptr = json.loads((b.rt() / f"{SID}.json").read_text(encoding="utf-8"))
            self.assertIn("not found", ptr["error"])
            rc, out, _ = b.start()
            ctx = out["hookSpecificOutput"]["additionalContext"]
            self.assertIn("no handoff file was saved", ctx)
            self.assertIn("not found", ctx)
        finally:
            b.cleanup()

    def test_falls_back_to_user_skill_in_home(self):
        b = CBrain(with_script=False)
        try:
            d = b.home / ".claude/skills/handoff/scripts"
            d.mkdir(parents=True)
            shutil.copy2(HANDOFF_SRC, d / "handoff.py")
            b.post("auto")
            self.assertEqual(len(b.handoffs()), 1)
            _, out, _ = b.start()
            self.assertIn(shlex.quote(str(d / "handoff.py")), out["hookSpecificOutput"]["additionalContext"])
        finally:
            b.cleanup()


class TestSessionStart(Base):
    def test_points_to_handoff_once(self):
        self.b.pre()
        self.b.post()
        name = self.b.handoffs()[0].name
        rc, out, _ = self.b.start()
        self.assertEqual(rc, 0)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f".handoffs.nosync/{name}", ctx)
        self.assertIn(f"consume {name}", ctx)
        self.assertIn("git status --short", ctx)
        self.assertIn("Approvals do not carry over", ctx)
        self.assertFalse((self.b.rt() / f"{SID}.json").exists())
        self.assertEqual(self.b.start(), (0, None, ""))  # one-shot

    def test_consume_command_in_context_works(self):
        self.b.post()
        name = self.b.handoffs()[0].name
        _, out, _ = self.b.start()
        ctx = out["hookSpecificOutput"]["additionalContext"]
        script = str(self.b.root / ".claude/skills/handoff/scripts/handoff.py")
        self.assertIn(f"python3 -B {shlex.quote(script)} consume {name}", ctx)  # root has spaces
        p = subprocess.run([PY, "-B", str(self.b.root / ".claude/skills/handoff/scripts/handoff.py"),
                            "consume", name, "--note", "resumed"], cwd=str(self.b.root),
                           capture_output=True, text=True, env=self.b.env())
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.b.handoffs(), [])

    def test_other_sources_and_other_sessions_silent(self):
        self.b.post()
        for source in ("startup", "resume", "clear"):
            with self.subTest(source=source):
                self.assertEqual(self.b.start(source), (0, None, ""))
        self.assertEqual(self.b.start(sid="other-session"), (0, None, ""))
        self.assertTrue((self.b.rt() / f"{SID}.json").exists())  # still there for its session

    def test_pointer_to_deleted_file_is_not_trusted(self):
        self.b.post()
        self.b.handoffs()[0].unlink()
        self.assertEqual(self.b.start(), (0, None, ""))

    def test_start_before_post_points_to_latest(self):
        self.b.pre()  # PostCompact has not run yet
        _, out, _ = self.b.start()
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertRegex(ctx, r"handoff\.py'? latest")

    def test_second_compaction_never_points_to_the_first(self):
        # order SessionStart before PostCompact: compaction 1's pointer arrives late
        self.b.pre()
        self.b.start()
        self.b.post()
        first = self.b.handoffs()[0].name
        self.b.pre("manual")  # compaction 2 starts
        self.assertFalse((self.b.rt() / f"{SID}.json").exists())
        _, out, _ = self.b.start()
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn(first, ctx)
        self.assertRegex(ctx, r"handoff\.py'? latest")

    def test_old_error_pointer_not_reported_for_next_compaction(self):
        self.b.post(summary="")
        self.b.pre()
        _, out, _ = self.b.start()
        self.assertNotIn("no handoff file was saved", out["hookSpecificOutput"]["additionalContext"])

    def test_nothing_happened_is_silent(self):
        self.assertEqual(self.b.start(), (0, None, ""))


class TestSweep(Base):
    def test_week_old_leftovers_removed_recent_kept(self):
        d = self.b.rt()
        d.mkdir(parents=True)
        old, recent = d / "gone-session.json", d / "live-session.pre.json"
        for p in (old, recent):
            p.write_text("{}", encoding="utf-8")
        now = os.stat(recent).st_mtime
        os.utime(old, (now - 8 * 86400, now - 8 * 86400))
        os.utime(recent, (now - 6 * 86400, now - 6 * 86400))
        from datetime import datetime, timezone
        stamp = datetime.fromtimestamp(now, timezone.utc).isoformat()
        self.b.run({"session_id": SID, "hook_event_name": "PreCompact", "trigger": "auto",
                    "cwd": str(self.b.root)}, now=stamp)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue((d / f"{SID}.pre.json").exists())


class TestSwitchAndRobustness(Base):
    def test_config_off_disables_every_event(self):
        self.b.set_cfg('"handoff": {"on_compact": false}')
        self.assertEqual(self.b.pre()[:2], (0, ""))
        self.b.post()
        self.assertEqual(self.b.handoffs(), [])
        self.assertFalse(self.b.rt().exists())

    def test_config_on_explicitly_works(self):
        self.b.set_cfg('"handoff": {"on_compact": true}')
        self.assertIn("## Goal", self.b.pre()[1])

    def test_bad_input_never_fails(self):
        for raw in ("", "not json", "[]", json.dumps({"hook_event_name": "PreCompact"}),
                    json.dumps({"hook_event_name": "PreCompact", "session_id": "../x",
                                "trigger": "auto"})):
            with self.subTest(raw=raw):
                p = subprocess.run([PY, str(self.b.root / ".claude/hooks/compact-handoff.py")],
                                   input=raw, capture_output=True, text=True, env=self.b.env())
                self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_registered_in_settings(self):
        s = json.loads((SRC / ".claude/settings.json").read_text(encoding="utf-8"))

        def matchers(event):
            return [g.get("matcher", "") for g in s["hooks"].get(event, [])
                    if any("compact-handoff.py" in h.get("command", "") for h in g["hooks"])]
        self.assertEqual(matchers("PreCompact"), ["auto|manual"])
        self.assertEqual(matchers("PostCompact"), ["auto|manual"])
        self.assertEqual(matchers("SessionStart"), ["compact"])


if __name__ == "__main__":
    unittest.main()
