"""Extra tests for compact-handoff.py, written from the requirement (mutation audit)."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_compact_handoff import NOW, PY, SID, SUMMARY, Base, CBrain  # noqa: E402

FAKE_SCRIPT = r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
d = Path(__file__).resolve().parent
with (d / "calls.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "stdin": sys.stdin.read()}) + "\n")
rp = d / "responses.json"
resp = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else []
if resp:
    r = resp.pop(0)
    rp.write_text(json.dumps(resp), encoding="utf-8")
    if r is not None:
        sys.stdout.write(r if isinstance(r, str) else json.dumps(r))
'''


class FakeBrain(CBrain):
    """A brain whose handoff.py is a recorder returning scripted answers."""

    def __init__(self):
        super().__init__(with_script=True)
        self.sdir = self.root / ".claude/skills/handoff/scripts"
        (self.sdir / "handoff.py").write_text(FAKE_SCRIPT, encoding="utf-8")

    def respond(self, *responses):
        (self.sdir / "responses.json").write_text(json.dumps(list(responses)), encoding="utf-8")

    def calls(self):
        f = self.sdir / "calls.jsonl"
        if not f.exists():
            return []
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]

    def ptr(self, sid=SID):
        return json.loads((self.rt() / f"{sid}.json").read_text(encoding="utf-8"))


def git_out(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          check=True).stdout.rstrip("\n")


class FakeBase(unittest.TestCase):
    def setUp(self):
        self.b = FakeBrain()

    def tearDown(self):
        self.b.cleanup()


class TestExtraSnapshot(Base):
    def test_log_is_last_three_commits_newest_first_and_head_matches(self):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        for i in range(3):
            subprocess.run(["git", "-C", str(self.b.root), "commit", "-q", "--allow-empty",
                            "-m", f"commit number {i}"], env=env, check=True, capture_output=True)
        self.b.pre()
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        lines = snap["log"].splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("commit number 2", lines[0])
        self.assertIn("commit number 0", lines[2])
        self.assertNotIn("first commit", snap["log"])
        self.assertEqual(snap["head"], git_out(self.b.root, "rev-parse", "--short", "HEAD"))

    def _fill_status(self, target):
        have = len(git_out(self.b.root, "status", "--short").splitlines())
        for i in range(target - have):
            (self.b.root / f"fill-{i:02d}.txt").write_text("x", encoding="utf-8")
        self.assertEqual(len(git_out(self.b.root, "status", "--short").splitlines()), target)

    def test_status_of_exactly_forty_lines_is_not_capped(self):
        self._fill_status(40)
        self.b.pre()
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        lines = snap["status"].splitlines()
        self.assertEqual(len(lines), 40)
        self.assertNotIn("more", snap["status"])

    def test_status_of_forty_one_lines_says_one_more(self):
        self._fill_status(41)
        self.b.pre()
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        lines = snap["status"].splitlines()
        self.assertEqual(len(lines), 41)
        self.assertEqual(lines[-1], "... and 1 more")

    def test_clean_status_says_clean(self):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        # Ignore everything: status is empty.
        (self.b.root / ".git/info/exclude").write_text("*\n", encoding="utf-8")
        self.assertEqual(git_out(self.b.root, "status", "--short"), "")
        self.b.pre()
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["status"], "(clean)")

    def test_git_failure_is_recorded_not_fatal(self):
        env = self.b.env()
        env["GIT_DIR"] = str(self.b.root / "no-such-git-dir")
        p = subprocess.run([PY, str(self.b.root / ".claude/hooks/compact-handoff.py")],
                           input=json.dumps({"session_id": SID, "hook_event_name": "PreCompact",
                                             "trigger": "auto", "cwd": str(self.b.root)}),
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)
        self.assertIn("## Goal", p.stdout)
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["head"], "(git failed)")
        self.assertEqual(snap["log"], "(git failed)")
        self.assertEqual(snap["status"], "(git failed)")

    def test_git_missing_is_recorded_not_fatal(self):
        env = self.b.env()
        env["PATH"] = str(self.b.root / "no-such-bin")
        p = subprocess.run([PY, str(self.b.root / ".claude/hooks/compact-handoff.py")],
                           input=json.dumps({"session_id": SID, "hook_event_name": "PreCompact",
                                             "trigger": "auto", "cwd": str(self.b.root)}),
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)
        self.assertIn("## Goal", p.stdout)
        snap = json.loads((self.b.rt() / f"{SID}.pre.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["head"], "(git unavailable)")
        self.assertEqual(snap["status"], "(git unavailable)")

    def test_git_runs_with_no_optional_locks(self):
        fake = Path(tempfile.mkdtemp(prefix="fakegit "))
        try:
            real = shutil.which("git")
            log = fake / "log.txt"
            g = fake / "git"
            g.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(log))}\n'
                         f'exec {shlex.quote(real)} "$@"\n', encoding="utf-8")
            g.chmod(0o755)
            env = self.b.env()
            env["PATH"] = f"{fake}{os.pathsep}{env.get('PATH', '')}"
            subprocess.run([PY, str(self.b.root / ".claude/hooks/compact-handoff.py")],
                           input=json.dumps({"session_id": SID, "hook_event_name": "PreCompact",
                                             "trigger": "auto", "cwd": str(self.b.root)}),
                           capture_output=True, text=True, env=env)
            calls = log.read_text(encoding="utf-8").splitlines()
            self.assertGreaterEqual(len(calls), 3)
            for c in calls:
                self.assertTrue(c.startswith("--no-optional-locks "), c)
            self.assertTrue(any(" status --short" in c for c in calls))
            self.assertTrue(any(" log --oneline -3" in c for c in calls))
            self.assertTrue(any(" rev-parse --short HEAD" in c for c in calls))
        finally:
            shutil.rmtree(fake, ignore_errors=True)

    def test_runtime_files_are_private(self):
        self.b.pre()
        pre = self.b.rt() / f"{SID}.pre.json"
        self.assertEqual(stat.S_IMODE(pre.stat().st_mode), 0o600)
        self.b.post()
        ptr = self.b.rt() / f"{SID}.json"
        self.assertEqual(stat.S_IMODE(ptr.stat().st_mode), 0o600)


class TestExtraSweep(Base):
    def _run_pre_with_ages(self, ages_days):
        d = self.b.rt()
        d.mkdir(parents=True)
        probe = d / "probe"
        probe.write_text("x", encoding="utf-8")
        now = os.stat(probe).st_mtime
        probe.unlink()
        files = {}
        for name, days in ages_days.items():
            p = d / name
            p.write_text("{}", encoding="utf-8")
            os.utime(p, (now - days * 86400, now - days * 86400))
            files[name] = p
        stamp = datetime.fromtimestamp(now, timezone.utc).isoformat()
        self.b.run({"session_id": SID, "hook_event_name": "PreCompact", "trigger": "auto",
                    "cwd": str(self.b.root)}, now=stamp)
        return files

    def test_just_over_a_week_removed_just_under_kept(self):
        files = self._run_pre_with_ages({"over.json": 7 + 1 / 24, "under.json": 7 - 1 / 24,
                                         "ancient.pre.json": 30})
        self.assertFalse(files["over.json"].exists())
        self.assertFalse(files["ancient.pre.json"].exists())
        self.assertTrue(files["under.json"].exists())

    def test_old_pointer_of_own_session_deleted_at_pre(self):
        self.b.post()
        self.assertTrue((self.b.rt() / f"{SID}.json").exists())
        self.b.pre("manual")
        self.assertFalse((self.b.rt() / f"{SID}.json").exists())

    def test_other_sessions_fresh_pointer_survives_pre(self):
        self.b.post(sid="other-session")
        self.b.pre()
        self.assertTrue((self.b.rt() / "other-session.json").exists())


class TestExtraPost(FakeBase):
    def test_script_call_slug_topic_and_body(self):
        self.b.respond({"ok": True, "path": ".handoffs.nosync/x.md"})
        self.b.pre("manual")
        status = git_out(self.b.root, "status", "--short")
        head = git_out(self.b.root, "rev-parse", "--short", "HEAD")
        log = git_out(self.b.root, "log", "--oneline", "-3")
        self.b.post("manual", summary="  \n" + SUMMARY + "\n\n")
        (call,) = self.b.calls()
        self.assertEqual(call["argv"], ["write", "--slug", "compact-manual-abcd1234", "--topic",
                                        "Automatic handoff at manual compaction"])
        expected = (SUMMARY.strip() + "\n\n## Evidence at compaction\n"
                    f"Observed by the compact-handoff hook before the manual compaction, {NOW}, "
                    "not by the model.\n\n"
                    f"- HEAD: {head}\n- Last commits:\n\n```text\n{log}\n```\n\n"
                    f"- git status --short:\n\n```text\n{status}\n```\n")
        self.assertEqual(call["stdin"], expected)
        self.assertEqual(self.b.ptr(), {"session_id": SID, "trigger": "manual", "at": NOW,
                                        "path": ".handoffs.nosync/x.md"})

    def test_fresh_snapshot_when_no_pre(self):
        self.b.respond({"ok": True, "path": "p.md"})
        head = git_out(self.b.root, "rev-parse", "--short", "HEAD")
        self.b.post("auto")
        (call,) = self.b.calls()
        self.assertIn(f"- HEAD: {head}\n", call["stdin"])
        self.assertIn(f"before the auto compaction, {NOW}, ", call["stdin"])
        self.assertIn("dirty.txt", call["stdin"])

    def test_pre_snapshot_is_used_not_a_fresh_one(self):
        self.b.respond({"ok": True, "path": "p.md"})
        self.b.pre()
        pre = self.b.rt() / f"{SID}.pre.json"
        snap = json.loads(pre.read_text(encoding="utf-8"))
        snap.update(head="HEADFROMPRE", log="LOGFROMPRE", status="STATUSFROMPRE",
                    at="2026-01-01T00:00:00+00:00")
        pre.write_text(json.dumps(snap), encoding="utf-8")
        self.b.post()
        (call,) = self.b.calls()
        self.assertIn("- HEAD: HEADFROMPRE\n", call["stdin"])
        self.assertIn("LOGFROMPRE", call["stdin"])
        self.assertIn("STATUSFROMPRE", call["stdin"])
        self.assertIn("compaction, 2026-01-01T00:00:00+00:00, ", call["stdin"])
        self.assertFalse(pre.exists())

    def test_malformed_pre_snapshot_does_not_stop_the_handoff(self):
        for content in ("[1, 2]", "not json", '"text"'):
            with self.subTest(content=content):
                self.b.respond({"ok": True, "path": "p.md"})
                d = self.b.rt()
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{SID}.pre.json").write_text(content, encoding="utf-8")
                before = len(self.b.calls())
                self.b.post()
                self.assertEqual(len(self.b.calls()), before + 1)
                self.assertEqual(self.b.ptr()["path"], "p.md")

    def test_retry_with_again_suffix_once(self):
        self.b.respond({"ok": False, "error": "handoff file already exists: x"},
                       {"ok": True, "path": "again.md"})
        self.b.post("auto")
        c = self.b.calls()
        self.assertEqual(len(c), 2)
        self.assertEqual(c[0]["argv"][2], "compact-auto-abcd1234")
        self.assertEqual(c[1]["argv"][2], "compact-auto-abcd1234-again")
        self.assertEqual(c[0]["stdin"], c[1]["stdin"])
        self.assertEqual(self.b.ptr()["path"], "again.md")

    def test_retry_happens_only_once(self):
        self.b.respond({"error": "already exists"}, {"error": "already exists"},
                       {"ok": True, "path": "third.md"})
        self.b.post("auto")
        self.assertEqual(len(self.b.calls()), 2)
        ptr = self.b.ptr()
        self.assertNotIn("path", ptr)
        self.assertIn("already exists", ptr["error"])

    def test_other_errors_do_not_retry(self):
        self.b.respond({"ok": False, "error": "secret detected"}, {"ok": True, "path": "p.md"})
        self.b.post("auto")
        self.assertEqual(len(self.b.calls()), 1)
        self.assertEqual(self.b.ptr()["error"], "secret detected")

    def test_error_is_truncated_to_300_chars(self):
        self.b.respond({"ok": False, "error": "e" * 500})
        self.b.post("auto")
        self.assertEqual(self.b.ptr()["error"], "e" * 300)

    def test_unusable_answers_become_generic_error(self):
        for resp in ("", "not json", {"ok": True}, {"ok": True, "path": ""}, {"ok": False},
                     {"path": "p.md"}, [1]):
            with self.subTest(resp=resp):
                self.b.respond(resp)
                self.b.post("auto")
                ptr = self.b.ptr()
                self.assertEqual(ptr.get("error"), "handoff.py write failed")
                self.assertNotIn("path", ptr)

    def test_slug_fallback_when_first_eight_chars_are_not_a_clean_slug(self):
        for sid in ("ab_cd_efgh-x", "abc-----xyz", "abcdefg-x"):
            with self.subTest(sid=sid):
                self.b.respond({"ok": True, "path": "p.md"})
                before = len(self.b.calls())
                self.b.post("manual", sid=sid)
                call = self.b.calls()[before]
                self.assertEqual(call["argv"][2], "compact-manual")

    def test_slug_lowercases_the_first_eight_chars_only(self):
        self.b.respond({"ok": True, "path": "p.md"})
        self.b.post("auto", sid="ABCDEFGH-IJKL")
        self.assertEqual(self.b.calls()[0]["argv"][2], "compact-auto-abcdefgh")

    def test_unknown_trigger_and_agent_post_do_nothing(self):
        self.b.respond({"ok": True, "path": "p.md"})
        rc, out, _ = self.b.run({"session_id": SID, "hook_event_name": "PostCompact",
                                 "trigger": "other", "compact_summary": SUMMARY,
                                 "cwd": str(self.b.root)})
        self.assertEqual((rc, out), (0, ""))
        rc, out, _ = self.b.post(agent_id="a1")
        self.assertEqual((rc, out), (0, ""))
        self.assertEqual(self.b.calls(), [])
        self.assertFalse(self.b.rt().exists())

    def test_non_string_summary_records_error(self):
        for summary in (123, ["x"], {"a": 1}):
            with self.subTest(summary=summary):
                self.b.post("auto", summary=summary)
                self.assertIn("no summary", self.b.ptr()["error"])
        self.assertEqual(self.b.calls(), [])


class TestExtraStart(FakeBase):
    def test_context_has_consume_command_and_trigger(self):
        self.b.respond({"ok": True, "path": ".handoffs.nosync/x.md"})
        (self.b.root / ".handoffs.nosync").mkdir()
        (self.b.root / ".handoffs.nosync/x.md").write_text("h", encoding="utf-8")
        self.b.post("manual")
        _, out, _ = self.b.start()
        ctx = out["hookSpecificOutput"]["additionalContext"]
        script = shlex.quote(str(self.b.sdir / "handoff.py"))
        self.assertIn(f'python3 -B {script} consume x.md --note "resumed in the same session '
                      'after compaction"', ctx)
        self.assertIn("compacted (manual)", ctx)
        self.assertIn(".handoffs.nosync/x.md", ctx)
        self.assertIn("git log --oneline -3", ctx)

    def test_error_pointer_context_and_one_shot(self):
        self.b.respond({"ok": False, "error": "refused: reason-xyz"})
        self.b.post("auto")
        _, out, _ = self.b.start()
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("no handoff file was saved", ctx)
        self.assertIn("refused: reason-xyz", ctx)
        self.assertIn("compacted (auto)", ctx)
        self.assertIn("git status --short", ctx)
        self.assertIn("journal checkpoint", ctx)
        self.assertFalse((self.b.rt() / f"{SID}.json").exists())
        self.assertEqual(self.b.start(), (0, None, ""))

    def test_pointer_to_missing_file_is_consumed_and_silent(self):
        self.b.respond({"ok": True, "path": ".handoffs.nosync/never-created.md"})
        self.b.post("auto")
        self.assertEqual(self.b.start(), (0, None, ""))
        self.assertFalse((self.b.rt() / f"{SID}.json").exists())

    def test_latest_hint_names_script_and_is_one_shot_free(self):
        self.b.pre()
        _, out, _ = self.b.start()
        ctx = out["hookSpecificOutput"]["additionalContext"]
        script = shlex.quote(str(self.b.sdir / "handoff.py"))
        self.assertIn(f"python3 -B {script} latest", ctx)
        self.assertIn("compact-", ctx)
        # the pre snapshot is not consumed by SessionStart
        self.assertTrue((self.b.rt() / f"{SID}.pre.json").exists())

    def test_start_for_agent_or_invalid_session_is_silent(self):
        self.b.pre()
        rc, out, _ = self.b.run({"session_id": SID, "hook_event_name": "SessionStart",
                                 "source": "compact", "agent_id": "a1", "cwd": str(self.b.root)})
        self.assertEqual((rc, out), (0, ""))
        rc, out, _ = self.b.run({"session_id": "../x", "hook_event_name": "SessionStart",
                                 "source": "compact", "cwd": str(self.b.root)})
        self.assertEqual((rc, out), (0, ""))

    def test_config_off_silences_start(self):
        self.b.pre()
        self.b.set_cfg('"handoff": {"on_compact": false}')
        self.assertEqual(self.b.start(), (0, None, ""))

    def test_hook_events_do_not_cross(self):
        # PostCompact with trigger invalid but a SessionStart source of compact must not file
        self.b.respond({"ok": True, "path": "p.md"})
        rc, out, _ = self.b.run({"session_id": SID, "hook_event_name": "SessionStart",
                                 "source": "compact", "trigger": "auto", "compact_summary": SUMMARY,
                                 "cwd": str(self.b.root)})
        self.assertEqual((rc, out), (0, ""))
        self.assertEqual(self.b.calls(), [])
        rc, out, _ = self.b.run({"session_id": SID, "hook_event_name": "PreCompact",
                                 "trigger": "auto", "source": "compact",
                                 "compact_summary": SUMMARY, "cwd": str(self.b.root)})
        self.assertIn("## Goal", out)
        self.assertEqual(self.b.calls(), [])


class TestExtraSessionIds(Base):
    def test_session_id_length_limits(self):
        ok, too_long = "a" * 128, "a" * 129
        self.b.pre(sid=ok)
        self.assertTrue((self.b.rt() / f"{ok}.pre.json").exists())
        rc, out, _ = self.b.pre(sid=too_long)
        self.assertEqual((rc, out), (0, ""))
        self.assertFalse((self.b.rt() / f"{too_long}.pre.json").exists())

    def test_invalid_ids_do_nothing_for_post_and_start(self):
        for sid in ("../x", "a b", "", "x/y", 5):
            with self.subTest(sid=sid):
                rc, out, _ = self.b.post(sid=sid)
                self.assertEqual((rc, out), (0, ""))
                rc, out, _ = self.b.run({"session_id": sid, "hook_event_name": "SessionStart",
                                         "source": "compact", "cwd": str(self.b.root)})
                self.assertEqual((rc, out), (0, ""))
        self.assertEqual(self.b.handoffs(), [])
        self.assertFalse(self.b.rt().exists())


if __name__ == "__main__":
    unittest.main()
