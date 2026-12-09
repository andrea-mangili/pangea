"""Acceptance tests for kernel cloud mode, rules R1-R3 and R5 (requirement.md, 2026-12-08).

Written from the requirement alone, before the code. Until the code exists these
tests live in projects/brain-system/phone-and-night/cloud-mode/tests/; they move to
.brain/evals/hooks/ with the code.

Run from the brain root:
    python3 -m unittest discover -s projects/brain-system/phone-and-night/cloud-mode/tests -p "test_cloud_mode_hooks.py" -v

ASSUMPTIONS the code must follow (the requirement leaves them open; align the code):
  A1. R1.1: the helper is `is_cloud()` in .claude/hooks/_lib/brain_common.py. It reads
      os.environ at every call (no caching) and returns the bool True only for "true".
  A2. R3.3: the PreToolUse hook is the new file .claude/hooks/cloud-push-guard.py. It
      reads the standard PreToolUse JSON on stdin (tool_name, tool_input.command, cwd),
      finds the current branch with git in `cwd` (or $CLAUDE_PROJECT_DIR), exits 0 and
      answers a deny with
      {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                              "permissionDecisionReason": "<English text>"}}
      An allow is empty stdout or any JSON without permissionDecision "deny".
      It is registered in .claude/settings.json under hooks.PreToolUse with a matcher
      that names Bash.
  A3. R2.1/R5.3: the cloud systemMessage contains the words "cloud" and "Mac" (any case)
      and it is the only key of the hook's JSON output.
  A4. R3.1: `brain_push.py` prints the JSON key `refused` (text naming "cloud") for `run`;
      for `check` a failed entry of `checks` whose check name or detail names "cloud".
  A5. R3.3: the deny reason contains "session branch" and "Mac" (any case).
  A6. R5.4: the message on main contains "session branch"; R5.5: the message matches
      /catch.?up/ (any case) when the fetch failed; R5.3: it names each merged branch and
      each conflicting branch (as "claude/x", an "origin/" prefix is fine) and, for a
      conflict, contains "git show".
  A7. R5 merge commits are made with the git identity of the environment; the tests give
      one through GIT_AUTHOR_*/GIT_COMMITTER_* variables.

Tests use only temp folders and temp git repos; the real brain's runtime state and
~/.claude are never touched. CLAUDE_CODE_REMOTE and BRAIN_UNATTENDED are removed from
the hooks' environment unless a test sets them.
"""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import random
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

SRC = next(p for p in Path(__file__).resolve().parents
           if (p / "AGENTS.md").is_file() and (p / ".brain" / "config.md").is_file())
sys.path.insert(0, str(SRC / ".brain" / "evals" / "hooks"))

import test_hooks as th  # noqa: E402  (fixture brain)
import test_brain_push as tbp  # noqa: E402  (fixture brain with a bare origin)

PY = sys.executable
GITENV = dict(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
              GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")


# ---------------------------------------------------------------------------
class AcceptanceCloudDetectionTests(unittest.TestCase):
    """R1.1: one detection point, `is_cloud()`."""

    def is_cloud_with(self, value):
        import brain_common
        with mock.patch.dict(os.environ):
            if value is None:
                os.environ.pop("CLAUDE_CODE_REMOTE", None)
            else:
                os.environ["CLAUDE_CODE_REMOTE"] = value
            return brain_common.is_cloud()

    def test_true_only_for_exact_lowercase_true(self):
        """R1.1 'returns True only for CLAUDE_CODE_REMOTE == "true"'.
        Fails if is_cloud is missing, or returns a truthy non-bool, or is False for "true"."""
        self.assertIs(self.is_cloud_with("true"), True)

    def test_every_other_value_is_local(self):
        """R1.1 '"True", "1", "" and an unset variable all count as local'.
        Fails if is_cloud compares case-insensitively, accepts "1"/"yes", or treats "" or unset as cloud."""
        cases = [None, "", "1", "True", "TRUE", " true", "true ", "yes", "false", "0", "truee"]
        cases += ["".join(p) for p in itertools.product(*[(c, c.upper()) for c in "true"])
                  if "".join(p) != "true"]
        for value in cases:
            with self.subTest(value=value):
                self.assertIs(self.is_cloud_with(value), False)

    def test_reads_environment_at_each_call(self):
        """R1.1 (a session's env decides; brain_push calls it in-process).
        Fails if is_cloud caches its first answer at import time."""
        import brain_common
        with mock.patch.dict(os.environ):
            os.environ["CLAUDE_CODE_REMOTE"] = "true"
            first = brain_common.is_cloud()
            os.environ["CLAUDE_CODE_REMOTE"] = "1"
            second = brain_common.is_cloud()
        self.assertEqual((first, second), (True, False))

    def test_no_script_reads_the_variable_itself(self):
        """R1.1 'Every check uses one shared helper'. Fails if any hook or skill script other than
        brain_common.py still reads CLAUDE_CODE_REMOTE itself (journal-auto.py does today), or if one of
        the five cloud-aware hooks does not use is_cloud."""
        pat = re.compile(r"(environ|getenv)[^\n]*CLAUDE_CODE_REMOTE")
        files = list((SRC / ".claude" / "hooks").rglob("*.py")) + list((SRC / ".claude" / "skills").glob("*/scripts/*.py"))
        offenders = [str(p.relative_to(SRC)) for p in files
                     if p.name != "brain_common.py" and pat.search(p.read_text(encoding="utf-8", errors="replace"))]
        self.assertEqual(offenders, [])
        for name in ("journal-auto.py", "journal-trigger.py", "journal-guard.py", "journal-checkpoint.py", "capture.py"):
            with self.subTest(hook=name):
                self.assertIn("is_cloud", (SRC / ".claude" / "hooks" / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
class AcceptanceCloudJournalHooksTests(unittest.TestCase):
    """R2.1-R2.4: journal hooks and capture stay quiet in a cloud session; R1.2 for the other values."""

    PAST = "2026-09-25"
    NOW = th.T_MORNING  # 2026-09-26 08:15 Europe/Rome
    LATER = "2026-09-26T09:00:00+02:00"

    def setUp(self):
        self.b = th.Brain()
        self.addCleanup(self.b.cleanup)

    # -- helpers --
    def env(self, b, remote, now):
        e = b.env(now)
        e.pop("CLAUDE_CODE_REMOTE", None)
        e.pop("BRAIN_UNATTENDED", None)
        if remote is not None:
            e["CLAUDE_CODE_REMOTE"] = remote
        return e

    def run_hook(self, script, payload, remote=None, now=None, args=(), b=None):
        b = b or self.b
        p = subprocess.run([PY, str(b.root / ".claude" / "hooks" / script), *args],
                           input=json.dumps(payload) if payload is not None else "",
                           capture_output=True, text=True, env=self.env(b, remote, now or self.NOW), timeout=60)
        parsed = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, parsed, p.stderr

    def start(self, remote=None, b=None, now=None):
        b = b or self.b
        return self.run_hook("journal-auto.py", {"session_id": "sess-A", "hook_event_name": "SessionStart",
                                                 "source": "startup", "cwd": str(b.root)}, remote, now, b=b)

    def prompt(self, text, remote=None, b=None, now=None):
        b = b or self.b
        return self.run_hook("journal-trigger.py", {"session_id": "sess-A", "hook_event_name": "UserPromptSubmit",
                                                    "cwd": str(b.root), "prompt": text}, remote, now, b=b)

    def stop(self, remote=None, active=False, event="Stop", now=None):
        return self.run_hook("journal-guard.py", {"session_id": "sess-A", "hook_event_name": event,
                                                  "stop_hook_active": active, "cwd": str(self.b.root)},
                             remote, now or self.LATER)

    def open_day(self, b, date):
        p = b.journal(date)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"---\ndate: {date}\ntimezone: Europe/Rome\nstatus: open\nopened_at: {date}T09:00:00+02:00\n"
                     f"closed_at: null\nprevious_day: null\nnext_day: null\nschema_version: 1\n---\n\n"
                     f"# {date}\n\n## Log\n\n- did something\n", encoding="utf-8")

    def snap(self, b, sub):
        base = b.root / sub
        if not base.is_dir():
            return {}
        return {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}

    def runtime(self, b=None):
        return self.snap(b or self.b, ".brain/runtime.nosync")

    def git(self, cwd, *args):
        p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                           env=dict(os.environ, **GITENV))
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def with_origin_and_jobs(self, b):
        """Brain as a git repo with a bare origin that is one commit ahead, plus fake update and night
        scripts that leave a marker file in their working directory. Returns the origin path."""
        for rel, marker in ((".claude/skills/daily-journal/scripts/pangea_update.py", "pangea.marker"),
                            (".claude/skills/brain-memory/scripts/night_consolidate.py", "night.marker")):
            p = b.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"from pathlib import Path\nPath.cwd().joinpath({marker!r}).write_text('ran')\n",
                         encoding="utf-8")
        # night.mode must not depend on the host brain's config: set it to "live" explicitly
        cfg = b.root / ".brain/config.md"
        text = re.sub(r'\n\s*"night": \{[^{}]*\},', "", cfg.read_text(encoding="utf-8"))
        text = text.replace('"logs": {', '"night": {"mode": "live"},\n  "logs": {', 1)
        self.assertIn('"night": {"mode": "live"}', text)
        cfg.write_text(text, encoding="utf-8")
        remote = b.tmp / "origin.git"
        self.git(b.tmp, "init", "-q", "--bare", "-b", "main", str(remote))
        self.git(b.root, "init", "-q", "-b", "main")
        self.git(b.root, "remote", "add", "origin", str(remote))
        self.git(b.root, "add", "-A")
        self.git(b.root, "commit", "-q", "-m", "fixture")
        self.git(b.root, "push", "-q", "origin", "main")
        other = b.tmp / "other"
        self.git(b.tmp, "clone", "-q", str(remote), str(other))
        (other / "from-other.md").write_text("written on the other machine\n", encoding="utf-8")
        self.git(other, "add", "-A")
        self.git(other, "commit", "-q", "-m", "other machine")
        self.git(other, "push", "-q", "origin", "HEAD:main")
        return remote

    def wait_for(self, path, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if path.exists():
                return True
            time.sleep(0.2)
        return path.exists()

    # -- R2.1 --
    def test_cloud_session_start_emits_one_message_and_changes_no_journal(self):
        """R2.1 'does none of: create a journal page, seal a past day, write an action record ... emits exactly
        one short systemMessage saying that this is a cloud session and that the journal stays on the Mac.
        It exits 0.' Fails if journal-auto in the cloud creates today's page, seals the past day, writes an
        action record, emits additionalContext, or says nothing about cloud and the Mac."""
        self.open_day(self.b, self.PAST)
        before = self.snap(self.b, "journal")
        rc, out, err = self.start(remote="true")
        self.assertEqual(rc, 0, err)
        self.assertIsInstance(out, dict)
        self.assertEqual(set(out), {"systemMessage"}, out)
        msg = out["systemMessage"].lower()
        self.assertIn("cloud", msg)
        self.assertIn("mac", msg)
        self.assertEqual(self.snap(self.b, "journal"), before, "journal must be untouched")
        self.assertIn("status: open", self.b.journal(self.PAST).read_text(encoding="utf-8"))
        self.assertFalse(self.b.journal("2026-09-26").exists())
        self.assertEqual(self.b.actions(), [], "no action record in the cloud")

    def test_cloud_session_start_does_not_pull_main_or_start_jobs(self):
        """R2.1 'does none of: run the git sync pull, start the Pangea update, start the night catch-up'.
        The fixture is on main with origin one commit ahead: the cloud start must not fast-forward it
        (R5.4 merges nothing on main either), nor launch pangea_update.py or night_consolidate.py (marker
        files). Fails if the git sync pull still runs or a job is started."""
        self.with_origin_and_jobs(self.b)
        head = self.git(self.b.root, "rev-parse", "HEAD")
        rc, out, err = self.start(remote="true")
        self.assertEqual(rc, 0, err)
        time.sleep(2.5)  # the jobs are detached background processes: give them time to show
        self.assertEqual(self.git(self.b.root, "rev-parse", "HEAD"), head, "no pull in the cloud")
        self.assertFalse((self.b.root / "from-other.md").exists())
        self.assertFalse((self.b.root / "pangea.marker").exists(), "Pangea update started")
        self.assertFalse((self.b.root / "night.marker").exists(), "night catch-up started")

    def test_local_session_start_still_syncs_opens_and_starts_jobs(self):
        """R1.2 / R2.1 control (existing behaviour): without CLAUDE_CODE_REMOTE the same fixture pulls, opens
        today's page with a record and starts both jobs. Guards the negative tests above against a vacuous
        pass (existing)."""
        remote = self.with_origin_and_jobs(self.b)
        rc, out, err = self.start(remote=None)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.git(self.b.root, "rev-parse", "HEAD"), self.git(remote, "rev-parse", "main"))
        self.assertTrue(self.wait_for(self.b.root / "pangea.marker"))
        self.assertTrue(self.wait_for(self.b.root / "night.marker"))
        self.assertTrue(self.b.journal("2026-09-26").is_file())
        self.assertEqual(len(self.b.actions()), 1)

    def test_non_cloud_values_session_start_is_local(self):
        """R1.1 + R1.2 'True', '1' and '' count as local: journal-auto opens the day as today.
        Fails if a loose comparison (case-insensitive, truthiness) turns these into cloud mode."""
        for value in ("True", "1", ""):
            with self.subTest(value=value):
                b = th.Brain()
                try:
                    rc, out, err = self.start(remote=value, b=b)
                    self.assertEqual(rc, 0, err)
                    self.assertTrue(b.journal("2026-09-26").is_file())
                    self.assertEqual(len(b.actions()), 1)
                finally:
                    b.cleanup()

    # -- R2.2 --
    def test_cloud_seal_only_changes_nothing(self):
        """R2.2 'In a cloud session, --seal-only changes no file. It reports ok: true with no sealed paths.'
        Fails if the cloud seal-only still seals the open past day, reports sealed dates/paths, or ok false."""
        self.open_day(self.b, self.PAST)
        before = self.snap(self.b, "journal")
        rc, out, err = self.run_hook("journal-auto.py", None, remote="true", args=("--seal-only",))
        self.assertEqual(rc, 0, err)
        self.assertIs(out["ok"], True)
        self.assertEqual(out["sealed"], [])
        self.assertEqual(out["paths"], [])
        self.assertEqual(self.snap(self.b, "journal"), before)

    def test_seal_only_outside_cloud_still_seals(self):
        """R1.2 control (existing): unset, 'True', '1', '' all seal the open past day as today.
        Fails if cloud detection leaks into seal-only for non-cloud values."""
        for value in (None, "True", "1", ""):
            with self.subTest(value=value):
                b = th.Brain()
                try:
                    self.open_day(b, self.PAST)
                    rc, out, err = self.run_hook("journal-auto.py", None, remote=value, args=("--seal-only",), b=b)
                    self.assertEqual(rc, 0, err)
                    self.assertEqual(out["sealed"], [self.PAST])
                    self.assertIn("status: closed", b.journal(self.PAST).read_text(encoding="utf-8"))
                finally:
                    b.cleanup()

    # -- R2.3 --
    def test_cloud_trigger_writes_no_action_record(self):
        """R2.3 'journal-trigger.py writes no action record ... exit 0' in a cloud session.
        Fails if a trigger phrase in the cloud still opens a page or writes a record."""
        for text in ("Buongiorno, apriamo il giornale", "buonanotte", "ciao, mi aiuti con una lettera?"):
            with self.subTest(prompt=text):
                rc, out, err = self.prompt(text, remote="true")
                self.assertEqual(rc, 0, err)
                self.assertEqual(self.b.actions(), [])
                self.assertFalse(self.b.journal("2026-09-26").exists())

    def test_cloud_guard_never_blocks_and_writes_nothing(self):
        """R2.3 'journal-guard.py ... never block or continue a Stop, write no action record, exit 0'.
        A pending opening record made earlier (locally) must not make the cloud guard block, write a
        continuation marker or a session-end log. Fails if the guard ignores cloud mode."""
        self.prompt("Buongiorno, apriamo il giornale")
        self.assertEqual(len(self.b.actions()), 1)
        before = self.runtime()
        for active, event in ((False, "Stop"), (True, "Stop"), (False, "SessionEnd")):
            with self.subTest(active=active, event=event):
                rc, out, err = self.stop(remote="true", active=active, event=event)
                self.assertEqual(rc, 0, err)
                self.assertTrue(out is None or "decision" not in out, out)
                self.assertEqual(self.runtime(), before)

    def test_cloud_checkpoint_never_blocks_and_writes_nothing(self):
        """R2.3 'journal-checkpoint.py ... never block or continue a Stop, write no action record, exit 0'.
        Fails if the cloud checkpoint records its baseline state file or asks for a session block."""
        self.prompt("Buongiorno, apriamo il giornale")  # an open page for today
        before = self.runtime()
        for active in (False, True):
            with self.subTest(active=active):
                rc, out, err = self.run_hook("journal-checkpoint.py", {
                    "session_id": "sess-A", "hook_event_name": "Stop", "stop_hook_active": active,
                    "cwd": str(self.b.root)}, remote="true", now=self.LATER)
                self.assertEqual(rc, 0, err)
                self.assertTrue(out is None or "decision" not in out, out)
                self.assertEqual(self.runtime(), before)

    def test_local_trigger_guard_checkpoint_keep_working(self):
        """R1.2 control (existing): outside the cloud the trigger writes a record, the guard blocks once for
        the pending opening and the checkpoint records its baseline, also for 'True', '1', ''.
        Fails if cloud detection leaks into these hooks for non-cloud values."""
        for value in (None, "True", "1", ""):
            with self.subTest(value=value):
                b = th.Brain()
                try:
                    self.prompt("Buongiorno, apriamo il giornale", remote=value, b=b)
                    self.assertEqual(len(b.actions()), 1)
                    rc, out, _ = self.run_hook("journal-guard.py", {
                        "session_id": "sess-A", "hook_event_name": "Stop", "stop_hook_active": False,
                        "cwd": str(b.root)}, remote=value, now=self.LATER, b=b)
                    self.assertEqual(out["decision"], "block")
                    self.run_hook("journal-checkpoint.py", {
                        "session_id": "sess-A", "hook_event_name": "Stop", "stop_hook_active": False,
                        "cwd": str(b.root)}, remote=value, now=self.LATER, b=b)
                    self.assertTrue((b.root / ".brain/runtime.nosync/checkpoint/sess-A.json").is_file())
                finally:
                    b.cleanup()

    # -- R2.4 --
    CAPTURE_EVENTS = (
        {"hook_event_name": "UserPromptSubmit", "prompt": "synthetic prompt text"},
        {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"},
         "tool_response": {"stdout": "x"}},
        {"hook_event_name": "Stop", "last_assistant_message": "synthetic answer"},
        {"hook_event_name": "SessionEnd", "reason": "other"},
    )

    def test_cloud_capture_writes_nothing_under_runtime(self):
        """R2.4 'capture.py writes nothing under .brain/runtime.nosync/ and exits 0' for every event it handles.
        Fails if capture in the cloud still appends an observation or any other file."""
        for event in self.CAPTURE_EVENTS:
            with self.subTest(event=event["hook_event_name"]):
                rc, out, err = self.run_hook("capture.py", dict(event, session_id="sess-A", cwd=str(self.b.root)),
                                             remote="true")
                self.assertEqual(rc, 0, err)
                self.assertEqual(self.runtime(), {})

    def test_capture_outside_cloud_records(self):
        """R1.2 control (existing): unset, 'True', '1', '' still record the prompt under observations/pending.
        Fails if cloud detection leaks into capture for non-cloud values."""
        for value in (None, "True", "1", ""):
            with self.subTest(value=value):
                b = th.Brain()
                try:
                    rc, _, err = self.run_hook("capture.py", {
                        "session_id": "sess-A", "hook_event_name": "UserPromptSubmit",
                        "prompt": "synthetic prompt text", "cwd": str(b.root)}, remote=value, b=b)
                    self.assertEqual(rc, 0, err)
                    self.assertTrue((b.root / ".brain/runtime.nosync/observations/pending/sess-A.jsonl").is_file())
                finally:
                    b.cleanup()


# ---------------------------------------------------------------------------
class AcceptanceCloudBrainPushTests(tbp.PushCase):
    """R3.1, R3.2 (and R1.2): brain_push.py in a cloud session, on a fixture brain with a bare origin."""

    @contextlib.contextmanager
    def remote_env(self, value):
        with mock.patch.dict(os.environ):
            if value is None:
                os.environ.pop("CLAUDE_CODE_REMOTE", None)
            else:
                os.environ["CLAUDE_CODE_REMOTE"] = value
            yield

    def remote_has(self, branch):
        return subprocess.run(["git", "-C", str(self.remote), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                              capture_output=True, text=True).returncode == 0

    def test_run_on_main_in_cloud_is_refused_without_commit(self):
        """R3.1 'brain_push.py run refuses when the current branch is main. It prints JSON with ok: false and a
        refused text that names cloud mode, and it does not commit.' Fails if the run commits or pushes main,
        or the refusal does not name cloud mode."""
        self.w("journal/note.md", "synthetic\n")
        head, remote_before = self.head(), self.remote_head()
        with self.remote_env("true"):
            code, res = self.push("run", "-m", "cloud try")
        self.assertNotEqual(code, 0, res)
        self.assertIs(res["ok"], False)
        self.assertIn("cloud", str(res["refused"]).lower())
        self.assertEqual(self.head(), head, "no commit")
        self.assertEqual(self.remote_head(), remote_before, "main on the remote untouched")
        self.assertIn("?? journal/note.md", tbp.sh(self.root, "status", "--porcelain"))

    def test_check_on_main_in_cloud_reports_a_failed_check(self):
        """R3.1 'brain_push.py check reports the same problem as a failed check'.
        Fails if check passes on main in the cloud, or the failed check does not name cloud mode."""
        self.w("journal/note.md", "synthetic\n")
        with self.remote_env("true"):
            code, res = self.push("check")
        self.assertNotEqual(code, 0, res)
        self.assertIs(res["ok"], False)
        failed = [c for c in res["checks"] if not c["ok"]]
        self.assertTrue(failed, res)
        self.assertTrue(any("cloud" in (c["check"] + " " + c["detail"]).lower() for c in failed), failed)

    def test_run_on_session_branch_in_cloud_commits_and_pushes_the_branch(self):
        """R3.2 'On a session branch, brain_push.py works as it does today: it commits and pushes that branch.'
        Fails if cloud mode refuses every push, or pushes main instead of the branch."""
        tbp.sh(self.root, "checkout", "-q", "-b", "claude/foo")
        main_before = self.remote_head()
        self.w("journal/note.md", "synthetic\n")
        with self.remote_env("true"):
            code, res = self.push("run", "-m", "session work")
        self.assertEqual(code, 0, res)
        self.assertIs(res["ok"], True)
        self.assertIs(res["pushed"], True)
        self.assertEqual(tbp.sh(self.remote, "rev-parse", "claude/foo").strip(), self.head())
        self.assertEqual(self.remote_head(), main_before, "main on the remote untouched")
        self.assertEqual(tbp.sh(self.root, "log", "-1", "--format=%s"), "session work\n")

    def test_check_on_session_branch_in_cloud_passes(self):
        """R3.2 (check side): on claude/foo in the cloud, check has no cloud-related failure.
        Fails if the cloud refusal is applied to every branch."""
        tbp.sh(self.root, "checkout", "-q", "-b", "claude/foo")
        self.w("journal/note.md", "synthetic\n")
        with self.remote_env("true"):
            code, res = self.push("check")
        self.assertEqual(code, 0, res)

    def test_run_on_other_branch_in_cloud_is_not_refused(self):
        """R3.1 refuses only 'when the current branch is main'. A branch outside claude/ is not main.
        Fails if cloud mode refuses everything that is not a claude/ branch."""
        tbp.sh(self.root, "checkout", "-q", "-b", "feature/x")
        self.w("journal/note.md", "synthetic\n")
        with self.remote_env("true"):
            code, res = self.push("run", "-m", "other branch")
        self.assertEqual(code, 0, res)
        self.assertTrue(self.remote_has("feature/x"))

    def test_non_cloud_values_on_main_push_as_today(self):
        """R1.1 + R1.2 (existing): unset, 'True', '1', '' push main exactly as before.
        Fails if a loose cloud test refuses these values."""
        for i, value in enumerate((None, "True", "1", "")):
            with self.subTest(value=value):
                self.w(f"journal/n{i}.md", f"synthetic {i}\n")
                with self.remote_env(value):
                    code, res = self.push("run", "-m", f"local {i}")
                self.assertEqual(code, 0, res)
                self.assertIs(res["pushed"], True)
                self.assertEqual(self.remote_head(), self.head())


# ---------------------------------------------------------------------------
class AcceptanceCloudPushGuardTests(unittest.TestCase):
    """R3.3, R3.4: the PreToolUse Bash hook .claude/hooks/cloud-push-guard.py (assumption A2)."""

    HOOK = "cloud-push-guard.py"
    EXPLICIT_MAIN = (
        "git push origin main", "git push origin HEAD:main", "git push origin x:main",
        "git push origin refs/heads/main", "git push -u origin main", "git push --set-upstream origin main",
        "git push -f origin main", "git push --force origin main", "git push --force-with-lease origin main",
        "git push origin main --force", "git push origin claude/foo:main",
        "git push --all", "git push --all origin", "git push --mirror", "git push --mirror origin",
    )
    BARE = ("git push", "git push origin")
    WRAPPERS = (
        "{c}", "echo start && {c}", "cd . ; {c}", "git fetch origin || {c}", "{c} && echo done",
        "{c}; git status", "echo a | cat && {c}", "(cd . && {c})", "git push origin claude/foo && {c}",
        "true\n{c}",
    )

    def setUp(self):
        self.b = th.Brain()
        self.addCleanup(self.b.cleanup)
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "fixture")

    def git(self, *args):
        p = subprocess.run(["git", "-C", str(self.b.root), *args], capture_output=True, text=True,
                           env=dict(os.environ, **GITENV))
        self.assertEqual(p.returncode, 0, p.stderr)

    def on(self, branch):
        self.git("checkout", "-q", "-B", branch)

    def ask(self, command, remote="true", tool="Bash"):
        """(exit code, permissionDecision or None, reason) of the hook for one tool call."""
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.b.root))
        env.pop("CLAUDE_CODE_REMOTE", None)
        env.pop("BRAIN_UNATTENDED", None)
        if remote is not None:
            env["CLAUDE_CODE_REMOTE"] = remote
        payload = {"session_id": "sess-A", "hook_event_name": "PreToolUse", "tool_name": tool,
                   "tool_input": {"command": command}, "cwd": str(self.b.root)}
        p = subprocess.run([PY, str(self.b.root / ".claude" / "hooks" / self.HOOK)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, cwd=str(self.b.root), timeout=60)
        out = json.loads(p.stdout) if p.stdout.strip() else {}
        spec = out.get("hookSpecificOutput", {}) if isinstance(out, dict) else {}
        return p.returncode, spec.get("permissionDecision"), spec.get("permissionDecisionReason", "")

    def denied(self, command, **kw):
        rc, decision, reason = self.ask(command, **kw)
        self.assertEqual(rc, 0, command)
        self.assertEqual(decision, "deny", command)
        low = reason.lower()
        self.assertIn("session branch", low, command)
        self.assertIn("mac", low, command)

    def allowed(self, command, **kw):
        rc, decision, _ = self.ask(command, **kw)
        self.assertEqual(rc, 0, command)
        self.assertNotEqual(decision, "deny", command)

    def test_hook_is_registered_for_bash_pre_tool_use(self):
        """R3.3 'A PreToolUse hook on Bash'. Fails if .claude/settings.json does not register
        cloud-push-guard.py under hooks.PreToolUse with a matcher that names Bash."""
        cfg = json.loads((SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        found = [e for e in cfg.get("hooks", {}).get("PreToolUse", [])
                 if "Bash" in str(e.get("matcher", ""))
                 and any(self.HOOK in str(h.get("command", "")) for h in e.get("hooks", []))]
        self.assertTrue(found, "cloud-push-guard.py not registered on Bash")

    def test_denies_explicit_main_pushes_on_any_branch(self):
        """R3.3 explicit main destination, forced pushes to main, --all and --mirror are denied, with a
        reason saying to push the session branch and let the Mac merge it. Fails if one of these forms
        (HEAD:main, x:main, refs/heads/main, -u, -f/--force/--force-with-lease, --all, --mirror) slips through."""
        for branch in ("claude/foo", "main"):
            self.on(branch)
            for cmd in self.EXPLICIT_MAIN:
                with self.subTest(branch=branch, cmd=cmd):
                    self.denied(cmd)

    def test_denies_bare_push_when_current_branch_is_main(self):
        """R3.3 'a bare git push or git push origin when the current branch is main'.
        Fails if the hook ignores the current branch and lets a bare push through on main."""
        self.on("main")
        for cmd in self.BARE + ("git add -A && git commit -m x && git push", "git commit -m x; git push origin"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_denies_main_push_inside_compound_commands(self):
        """R3.3 'Deny the push wherever it sits in a compound command (a && git push origin main)'.
        Generated: every wrapper (&&, ;, ||, |, subshell, newline, after an allowed push) around a sample of
        denied pushes. Fails if the hook only inspects the first command or the whole string's start."""
        self.on("claude/foo")
        rng = random.Random(20261208)
        combos = [(c, w) for c in self.EXPLICIT_MAIN for w in self.WRAPPERS]
        for cmd, wrapper in rng.sample(combos, 40) + [("git push origin main", w) for w in self.WRAPPERS]:
            with self.subTest(cmd=cmd, wrapper=wrapper):
                self.denied(wrapper.format(c=cmd))
        self.on("main")
        for wrapper in self.WRAPPERS:
            with self.subTest(bare_on_main=wrapper):
                self.denied(wrapper.format(c="git push"))

    def test_allows_session_branch_pushes(self):
        """R3.3 'Allow git push origin claude/foo and git push -u origin HEAD while on a session branch.'
        Also in a compound command and with the word main elsewhere in the line. Fails if the hook denies
        every push, or matches the word main anywhere in the command."""
        self.on("claude/foo")
        for cmd in ("git push origin claude/foo", "git push -u origin HEAD",
                    "git add -A && git commit -m x && git push -u origin HEAD",
                    "git push origin claude/foo && echo main", "git fetch origin main && git push origin claude/foo"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)

    def test_allows_bare_push_on_session_branch(self):
        """R3.3 denies a bare push 'when the current branch is main': on claude/foo a bare push or
        git push origin is allowed. Fails if bare pushes are denied regardless of the branch."""
        self.on("claude/foo")
        for cmd in self.BARE:
            with self.subTest(cmd=cmd):
                self.allowed(cmd)

    def test_allows_commands_that_are_not_pushes(self):
        """R3.3 only pushes that update main are denied. Fails if the hook denies git fetch/pull/log/checkout
        on main, or non-Bash tools whose input mentions a push."""
        self.on("main")
        for cmd in ("git status", "git fetch origin main", "git pull origin main", "git log main --oneline",
                    "git checkout main", "ls -la"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)
        self.allowed("git push origin main", tool="Write")

    def test_everything_is_allowed_outside_cloud(self):
        """R3.4 'Outside a cloud session, the R3.3 hook allows everything (it has no effect).'
        For unset, 'True', '1' and '' the denied pushes of R3.3 are allowed. Fails if the hook denies
        outside cloud mode, or compares CLAUDE_CODE_REMOTE loosely."""
        self.on("main")
        cmds = ("git push origin main", "git push -f origin main", "git push --all", "git push --mirror",
                "git push", "git push origin", "echo a && git push origin HEAD:main")
        for value in (None, "True", "1", ""):
            for cmd in cmds:
                with self.subTest(value=value, cmd=cmd):
                    self.allowed(cmd, remote=value)


# ---------------------------------------------------------------------------
class AcceptanceCloudCatchUpTests(unittest.TestCase):
    """R5.1-R5.7: a cloud session merges earlier origin/claude/* branches into its own session branch.

    Fixture: the fixture brain is a git repo whose main holds shared.md ("base"); origin is a bare repo.
    The session runs on claude/mine, which changed shared.md to "mine" and is pushed. Other branches are
    published from a second clone, based on origin/main: a clean one adds a file, a conflicting one sets
    shared.md to "theirs". Commit dates give the 'oldest tip first' order."""

    OLD = "2020-01-01T00:00:00+0000"
    NEW = "2022-01-01T00:00:00+0000"
    NOW = th.T_MORNING

    def setUp(self):
        self.b = th.Brain()
        self.addCleanup(self.b.cleanup)
        self.root = self.b.root
        (self.root / "shared.md").write_text("base\n", encoding="utf-8")
        self.remote = self.b.tmp / "origin.git"
        self.g(self.b.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.g(self.root, "init", "-q", "-b", "main")
        self.g(self.root, "remote", "add", "origin", str(self.remote))
        self.g(self.root, "add", "-A")
        self.g(self.root, "commit", "-q", "-m", "fixture")
        self.g(self.root, "push", "-q", "origin", "main")
        self.other = self.b.tmp / "other"
        self.g(self.b.tmp, "clone", "-q", str(self.remote), str(self.other))

    # -- helpers --
    def g(self, cwd, *args, when=None, check=True):
        env = dict(os.environ, **GITENV)
        if when:
            env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
        if check:
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout.strip()
        return p.returncode

    def session_branch(self):
        self.g(self.root, "checkout", "-q", "-b", "claude/mine")
        (self.root / "shared.md").write_text("mine\n", encoding="utf-8")
        self.g(self.root, "commit", "-q", "-am", "my work")
        self.g(self.root, "push", "-q", "origin", "claude/mine")
        return self.g(self.root, "rev-parse", "HEAD")

    def publish(self, name, files, when):
        o = self.other
        self.g(o, "fetch", "-q", "origin")
        self.g(o, "checkout", "-q", "--detach", "origin/main")
        for rel, text in files.items():
            (o / rel).write_text(text, encoding="utf-8")
        self.g(o, "add", "-A")
        self.g(o, "commit", "-q", "-m", f"work of {name}", when=when)
        sha = self.g(o, "rev-parse", "HEAD")
        self.g(o, "push", "-q", "origin", f"{sha}:refs/heads/{name}")
        return sha

    def start(self, remote="true", branch_env=None):
        e = self.b.env(self.NOW)
        e.update(GITENV)
        e.pop("CLAUDE_CODE_REMOTE", None)
        e.pop("BRAIN_UNATTENDED", None)
        if remote is not None:
            e["CLAUDE_CODE_REMOTE"] = remote
        p = subprocess.run([PY, str(self.root / ".claude" / "hooks" / "journal-auto.py")],
                           input=json.dumps({"session_id": "sess-A", "hook_event_name": "SessionStart",
                                             "source": "startup", "cwd": str(self.root)}),
                           capture_output=True, text=True, env=e, timeout=90)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out, p.stderr

    def head(self):
        return self.g(self.root, "rev-parse", "HEAD")

    def contains(self, sha):
        return self.g(self.root, "merge-base", "--is-ancestor", sha, "HEAD", check=False) == 0

    def merge_parents(self):
        """Second parents of the merge commits on the current branch, oldest merge first."""
        rows = self.g(self.root, "log", "--merges", "--reverse", "--format=%P").splitlines()
        return [r.split()[1] for r in rows if len(r.split()) > 1]

    def message(self, out):
        self.assertIsInstance(out, dict)
        self.assertEqual(set(out), {"systemMessage"}, out)
        return out["systemMessage"]

    # -- tests --
    def test_merges_every_unmerged_branch_oldest_tip_first(self):
        """R5.1 'merges into the current session branch every origin/claude/* branch whose tip it does not
        already contain, oldest tip commit first, with git merge --no-edit; a merge commit is allowed'.
        The branches are named so that alphabetical order is the reverse of age. Fails if the hook
        merges nothing, merges in name order, rebases/resets instead of merging, or leaves the tree dirty."""
        mine = self.session_branch()
        old = self.publish("claude/z-old", {"old.md": "old\n"}, self.OLD)
        new = self.publish("claude/a-new", {"new.md": "new\n"}, self.NEW)
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.contains(old) and self.contains(new))
        self.assertEqual(self.merge_parents(), [old, new], "oldest tip first")
        self.assertTrue(self.contains(mine))
        self.assertEqual((self.root / "old.md").read_text(encoding="utf-8"), "old\n")
        self.assertEqual(self.g(self.root, "symbolic-ref", "--short", "HEAD"), "claude/mine")
        self.assertEqual(self.g(self.root, "status", "--porcelain", "--untracked-files=no"), "")
        self.message(out)

    def test_branch_already_contained_is_not_merged_again(self):
        """R5.1 'whose tip it does not already contain'. The session's own pushed ref origin/claude/mine and a
        branch merged before are contained: no new merge commit on a second start. Fails if the hook merges
        contained branches again (empty merge commits) or merges its own branch."""
        self.session_branch()
        self.publish("claude/a", {"a.md": "a\n"}, self.OLD)
        self.assertEqual(self.start()[0], 0)
        head = self.head()
        merges = self.g(self.root, "rev-list", "--merges", "--count", "HEAD")
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.head(), head)
        self.assertEqual(self.g(self.root, "rev-list", "--merges", "--count", "HEAD"), merges)

    def test_conflict_is_aborted_and_the_rest_still_merged(self):
        """R5.2 'A merge that conflicts is aborted, which leaves the branch exactly as it was before that merge.
        The remaining branches are still tried.' Conflicting branch first (older), clean one after.
        Fails if the hook leaves conflict markers or MERGE_HEAD, stops at the first conflict, or loses the
        clean branch."""
        mine = self.session_branch()
        bad = self.publish("claude/b-conflict", {"shared.md": "theirs\n"}, self.OLD)
        good = self.publish("claude/a-clean", {"a.md": "a\n"}, self.NEW)
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertFalse(self.contains(bad))
        self.assertTrue(self.contains(good))
        self.assertEqual((self.root / "shared.md").read_text(encoding="utf-8"), "mine\n")
        self.assertFalse((self.root / ".git" / "MERGE_HEAD").exists())
        self.assertEqual(self.g(self.root, "status", "--porcelain", "--untracked-files=no"), "")
        parents = self.g(self.root, "rev-list", "--parents", "-n", "1", "HEAD").split()
        self.assertEqual(parents[1:], [mine, good], "one merge on top of the original branch")

    def test_conflict_after_a_clean_merge_leaves_branch_as_it_was(self):
        """R5.2 'exactly as it was before that merge': the clean branch (older) merges, the conflicting one
        (newer) is aborted, HEAD stays on the first merge commit. Fails if the abort resets further back
        (git reset --hard to the start) or a half merge remains."""
        mine = self.session_branch()
        good = self.publish("claude/a-clean", {"a.md": "a\n"}, self.OLD)
        bad = self.publish("claude/b-conflict", {"shared.md": "theirs\n"}, self.NEW)
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.merge_parents(), [good])
        self.assertFalse(self.contains(bad))
        self.assertTrue((self.root / "a.md").is_file())
        self.assertEqual(self.g(self.root, "status", "--porcelain", "--untracked-files=no"), "")

    def test_message_lists_merged_and_conflicting_branches(self):
        """R5.3 'The single systemMessage of R2.1 also lists the branches merged and the ones skipped because
        of a conflict ... the earlier session's notes are on that branch, and it can read them with git show
        <branch>:<path>.' Fails if the message omits a branch, adds a second JSON output, or omits the
        git show hint for the conflicting branch."""
        self.session_branch()
        self.publish("claude/b-conflict", {"shared.md": "theirs\n"}, self.OLD)
        self.publish("claude/a-clean", {"a.md": "a\n"}, self.NEW)
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        msg = self.message(out)
        low = msg.lower()
        self.assertIn("claude/a-clean", msg)
        self.assertIn("claude/b-conflict", msg)
        self.assertIn("git show", msg)
        self.assertIn("cloud", low)
        self.assertIn("mac", low)

    def test_on_main_nothing_is_merged_and_message_says_use_a_session_branch(self):
        """R5.4 'When the current branch is main in a cloud session, nothing is merged. The R2.1 message says
        the session should work on a session branch.' Fails if the hook merges claude/* branches into main
        or does not tell the model to use a session branch."""
        self.publish("claude/a", {"a.md": "a\n"}, self.OLD)
        head = self.head()
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.head(), head)
        self.assertFalse((self.root / "a.md").exists())
        self.assertEqual(self.g(self.root, "rev-list", "--merges", "--count", "HEAD"), "0")
        msg = self.message(out)
        self.assertIn("session branch", msg.lower())
        self.assertIn("mac", msg.lower())

    def test_fetch_failure_does_not_fail_the_hook(self):
        """R5.5 'A fetch failure (for example no network) does not fail the hook. The message says the catch-up
        was not possible.' origin points to a path that does not exist. Fails if the hook exits non-zero,
        prints nothing/garbage, changes HEAD, or does not say the catch-up was not possible."""
        self.session_branch()
        self.g(self.root, "remote", "set-url", "origin", str(self.b.tmp / "no-such-remote.git"))
        head = self.head()
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.head(), head)
        msg = self.message(out)
        self.assertRegex(msg.lower(), r"catch.?up")
        self.assertIn("cloud", msg.lower())

    def test_outside_cloud_nothing_is_merged(self):
        """R5.6 'Outside a cloud session, nothing here runs.' On a session branch with claude/* branches on
        origin, unset, 'True', '1' and '' leave HEAD alone, merge nothing and fetch no claude/* ref.
        Fails if the catch-up is not gated on is_cloud() (or gated loosely)."""
        self.session_branch()
        self.publish("claude/a", {"a.md": "a\n"}, self.OLD)
        head = self.head()
        for value in (None, "True", "1", ""):
            with self.subTest(value=value):
                rc, out, err = self.start(remote=value)
                self.assertEqual(rc, 0, err)
                self.assertEqual(self.head(), head)
                self.assertFalse((self.root / "a.md").exists())
                self.assertNotEqual(self.g(self.root, "rev-parse", "--verify", "-q", "refs/remotes/origin/claude/a",
                                           check=False), 0, "no fetch of claude/* outside the cloud")

    def test_session_branch_with_earlier_branches_is_still_a_fast_forward_of_main(self):
        """R5.7 'a session branch that contains earlier session branches is still a fast-forward of main, as
        long as main has not moved, so the Mac brings in all of them at once.' After the catch-up the
        session branch is pushed; main on a second clone fast-forwards to it and then contains every
        merged branch. Fails if the hook rebases, resets or merges main in a way that makes the session
        branch a non-fast-forward of main."""
        self.session_branch()
        a = self.publish("claude/a", {"a.md": "a\n"}, self.OLD)
        b = self.publish("claude/b", {"b.md": "b\n"}, self.NEW)
        rc, out, err = self.start()
        self.assertEqual(rc, 0, err)
        self.g(self.root, "push", "-q", "origin", "claude/mine")
        o = self.other
        self.g(o, "fetch", "-q", "origin")
        self.g(o, "checkout", "-q", "-B", "main", "origin/main")
        self.assertEqual(self.g(o, "merge", "--ff-only", "origin/claude/mine", check=False), 0)
        for sha in (a, b):
            self.assertEqual(self.g(o, "merge-base", "--is-ancestor", sha, "HEAD", check=False), 0)


if __name__ == "__main__":
    unittest.main()
