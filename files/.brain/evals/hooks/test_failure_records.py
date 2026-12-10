"""Acceptance tests for P1 "Failure records" (rules R1, R2, R3) of
projects/brain-system/evals-observability/requirement.md.

Written before the code, from the requirement only. Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_failure_records.py
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC, Brain  # noqa: E402


class AcceptanceFailureRecordsTests(unittest.TestCase):
    NOW = "2026-09-26T08:15:00+02:00"
    DAY = "2026-09-26"
    PREFIX = "⚠️ brain "
    AUDIT_CMD = ('[ -f "$CLAUDE_PROJECT_DIR/.claude/hooks/action-audit.py" ] && '
                 'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/action-audit.py" || true')
    ERROR_TYPES = ("rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold",
                   "billing_error", "invalid_request", "model_not_found", "server_error",
                   "max_output_tokens", "cloud_credential_error", "unknown")
    EMIT_CODE = ("import sys, json; sys.path.insert(0, sys.argv[1]); import brain_common; "
                 "brain_common.emit(json.loads(sys.argv[2]))")
    FAKE_HOOK = ("import sys\nfrom pathlib import Path\n"
                 "sys.path.insert(0, str(Path(__file__).resolve().parent / '_lib'))\n"
                 "import brain_common  # noqa\n@@DEFS@@\n"
                 "def main():\n    @@BODY@@\n\n"
                 "if __name__ == '__main__':\n    sys.exit(main())\n")

    # ------------------------------------------------------------------ helpers

    def setUp(self):
        self.b = Brain()
        self.r = self.b.root
        self.rt = self.r / ".brain" / "runtime.nosync"

    def tearDown(self):
        try:
            os.chmod(self.rt, 0o700)
        except OSError:
            pass
        self.b.cleanup()

    def ev(self, name, **kw):
        d = {"session_id": "sess-F", "hook_event_name": name, "cwd": str(self.r),
             "permission_mode": "default"}
        d.update(kw)
        return d

    def fail_ev(self, tool="Bash", **kw):
        d = self.ev("PostToolUseFailure", tool_name=tool, tool_input={"command": "ls"},
                    error="boom", tool_use_id="t1")
        d.update(kw)
        return d

    def run_hook(self, payload=None, raw=None, env_extra=None):
        env = self.b.env(self.NOW)
        env.pop("CLAUDE_CODE_REMOTE", None)
        env.update(env_extra or {})
        data = raw if raw is not None else json.dumps(payload)
        return subprocess.run([PY, str(self.r / ".claude" / "hooks" / "action-audit.py")], input=data,
                              capture_output=True, text=True, env=env, timeout=30)

    def audit_text(self):
        d = self.rt / "audit"
        return "".join(p.read_text(encoding="utf-8") for p in sorted(d.glob("*.jsonl"))) if d.is_dir() else ""

    def audit_lines(self):
        return [json.loads(x) for x in self.audit_text().splitlines() if x.strip()]

    def one(self, payload):
        """Run the hook on a fresh audit folder; return the single line it wrote."""
        shutil.rmtree(self.rt / "audit", ignore_errors=True)
        p = self.run_hook(payload)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = self.audit_lines()
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def emit(self, obj, now=None, lib=None, project=True, cwd=None):
        env = dict(os.environ)
        env.pop("CLAUDE_CODE_REMOTE", None)
        env.pop("CLAUDE_PROJECT_DIR", None)
        if project:
            env["CLAUDE_PROJECT_DIR"] = str(self.r)
        env["BRAIN_TEST_NOW"] = now or self.NOW
        lib = lib or (self.r / ".claude" / "hooks" / "_lib")
        return subprocess.run([PY, "-c", self.EMIT_CODE, str(lib), json.dumps(obj)], capture_output=True,
                              text=True, env=env, cwd=cwd, timeout=30)

    def error_files(self):
        d = self.rt / "hook-errors"
        out = {}
        for p in sorted(d.glob("*.jsonl")) if d.is_dir() else []:
            out[p.name] = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
        return out

    def error_lines(self):
        return [x for v in self.error_files().values() for x in v]

    def run_fake(self, body, defs=""):
        shutil.rmtree(self.rt / "hook-errors", ignore_errors=True)
        text = self.FAKE_HOOK.replace("@@DEFS@@", defs).replace("@@BODY@@", "\n    ".join(body))
        path = self.r / ".claude" / "hooks" / "fake-hook.py"
        path.write_text(text, encoding="utf-8")
        env = self.b.env(self.NOW)
        env.pop("CLAUDE_CODE_REMOTE", None)
        return subprocess.run([PY, str(path)], input="{}", capture_output=True, text=True, env=env, timeout=30)

    def settings_groups(self, event):
        data = json.loads((SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        return data["hooks"].get(event, [])

    def audit_registrations(self, event):
        return [(g.get("matcher"), h) for g in self.settings_groups(event)
                for h in g.get("hooks", []) if h.get("command") == self.AUDIT_CMD]

    # --------------------------------------------------------------- R1.1

    def test_r1_1_failure_of_any_tool_is_recorded(self):
        """Fails if action-audit still returns early for tools outside its side-effect list (WebFetch,
        Grep, mcp tools) or ignores PostToolUseFailure."""
        for tool in ("WebFetch", "Grep", "Glob", "Agent", "WebSearch", "mcp__srv__do_it", "SomeFutureTool"):
            line = self.one(self.fail_ev(tool, tool_input={"q": "x"}))
            self.assertEqual(line["tool"], tool)
            self.assertEqual(line["outcome"], "failure")
            self.assertEqual(line["v"], 3)

    def test_r1_1_failure_keeps_base_fields(self):
        """Fails if the failure line drops session_id/agent/permission_mode/at or the agent default."""
        line = self.one(self.fail_ev("WebFetch"))
        self.assertEqual(line["session_id"], "sess-F")
        self.assertEqual(line["agent"], "main")
        self.assertEqual(line["permission_mode"], "default")
        datetime.fromisoformat(line["at"])
        line = self.one(self.fail_ev("WebFetch", agent_type="Explore"))
        self.assertEqual(line["agent"], "Explore")

    def test_r1_1_failure_of_known_tools_has_success_path_fields(self):
        """Fails if the failure path skips the tool-specific fields (Bash command_head/sha/skill_script,
        Write target/layer, Skill name) or drops Read failures whatever their path."""
        cmd = "python3 .claude/skills/alpha/scripts/run.py --x"
        line = self.one(self.fail_ev("Bash", tool_input={"command": cmd}))
        self.assertEqual(line["command_head"], "python3")
        self.assertEqual(line["command_sha256"], hashlib.sha256(cmd.encode("utf-8")).hexdigest()[:16])
        self.assertEqual(line["skill_script"], "alpha")
        self.assertEqual(line["action_class"], "shell")
        line = self.one(self.fail_ev("Write", tool_input={"file_path": str(self.r / "memory" / "x.md")}))
        self.assertEqual((line["target"], line["layer"], line["action_class"]),
                         ("memory/x.md", "memory", "local-write-governed-layer"))
        line = self.one(self.fail_ev("Write", tool_input={"file_path": "/tmp/elsewhere.txt"}))
        self.assertEqual((line["target"], line["layer"]), ("outside-brain-root", "external"))
        line = self.one(self.fail_ev("Skill", tool_input={"skill": "alpha"}))
        self.assertEqual((line["skill"], line["action_class"]), ("alpha", "skill"))
        line = self.one(self.fail_ev("Read", tool_input={"file_path": str(self.r / "memory" / "working.md")}))
        self.assertEqual((line["tool"], line["target"]), ("Read", "memory/working.md"))
        line = self.one(self.fail_ev("Read", tool_input={"file_path": "/etc/hosts"}))
        self.assertEqual((line["tool"], line["outcome"]), ("Read", "failure"))

    def test_r1_1_exit_code_parsed_from_first_line(self):
        """Fails if exit_code is not taken from a first line that is exactly `Exit code N` (negative N
        included), or is parsed from a later line, a near-miss or a non-string error."""
        rng = random.Random(1103)
        numbers = [0, 1, 2, 127, 255, -1, -9, -15] + [rng.randint(-400, 400) for _ in range(15)]
        for n in numbers:
            line = self.one(self.fail_ev(error=f"Exit code {n}\nsome stderr text"))
            self.assertEqual(line.get("exit_code"), n, n)
            self.assertIs(type(line["exit_code"]), int)
        self.assertEqual(self.one(self.fail_ev(error="Exit code 7"))["exit_code"], 7)
        for text in ("Exit code", "exit code 5", "Exit code 5 (killed)", "Exit code abc", "Exit code 1.5",
                     "boom\nExit code 3", "", "Command failed", "Exit code: 4"):
            line = self.one(self.fail_ev(error=text))
            self.assertNotIn("exit_code", line, text)
        for bad in (None, 5, ["Exit code 1"], {"a": 1}):
            line = self.one(self.fail_ev(error=bad))
            self.assertNotIn("exit_code", line)
            self.assertEqual(line["outcome"], "failure")

    def test_r1_1_interrupted_only_when_true(self):
        """Fails if interrupted is written for non-true values or missing when is_interrupt is true."""
        line = self.one(self.fail_ev(is_interrupt=True))
        self.assertIs(line.get("interrupted"), True)
        for val in (False, None, "true", 1, 0, []):
            self.assertNotIn("interrupted", self.one(self.fail_ev(is_interrupt=val)), repr(val))
        ev = self.fail_ev()
        self.assertNotIn("interrupted", self.one(ev))

    def test_r1_1_duration_ms_rule_on_failure(self):
        """Fails if duration_ms is not copied for non-negative integers or is written for negative,
        float, string or null values."""
        for ms in (0, 1, 1234, 10 ** 9):
            line = self.one(self.fail_ev(duration_ms=ms))
            self.assertEqual(line.get("duration_ms"), ms)
        for bad in (-1, -500, 1.5, "12", None, [], {}):
            self.assertNotIn("duration_ms", self.one(self.fail_ev(duration_ms=bad)), repr(bad))
        self.assertNotIn("duration_ms", self.one(self.fail_ev()))

    def test_r1_1_error_text_never_written(self):
        """Fails if the error string (or any part of it) is copied into the audit file."""
        marker = "LEAKMARKER-8f3a"
        self.one(self.fail_ev(error=f"Exit code 2\n{marker} stderr body",
                              tool_input={"command": f"echo {marker}"}))
        self.assertNotIn(marker, self.audit_text())
        self.one(self.fail_ev("WebFetch", error=f"{marker} timeout", tool_input={"url": "http://x"}))
        self.assertNotIn(marker, self.audit_text())

    def test_r1_1_file_mode_0600(self):
        """Fails if the audit file written for a failure is group/world accessible."""
        self.one(self.fail_ev())
        for p in (self.rt / "audit").glob("*.jsonl"):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    # --------------------------------------------------------------- R1.2

    def test_r1_2_success_unchanged_plus_duration(self):
        """Fails if a success line changes shape (outcome, fields), is not v 3, or duration_ms is
        missing or invalid-but-written."""
        base = {"at", "session_id", "actor", "agent", "tool", "permission_mode", "outcome", "v",
                "command_head", "command_sha256", "action_class"}
        ev = self.ev("PostToolUse", tool_name="Bash", tool_input={"command": "ls -l"}, tool_response={})
        line = self.one(ev)
        self.assertEqual(set(line), base)
        self.assertEqual(line["outcome"], "success")
        self.assertEqual(line["v"], 3)
        line = self.one(dict(ev, duration_ms=250))
        self.assertEqual(set(line), base | {"duration_ms"})
        self.assertEqual(line["duration_ms"], 250)
        self.assertEqual(line["outcome"], "success")
        for bad in (-3, 2.5, "9", None):
            self.assertNotIn("duration_ms", self.one(dict(ev, duration_ms=bad)), repr(bad))

    def test_r1_2_success_of_unlisted_tool_still_not_recorded(self):
        """existing: fails if the success path starts logging every tool (the any-tool rule is for
        failures only)."""
        shutil.rmtree(self.rt / "audit", ignore_errors=True)
        p = self.run_hook(self.ev("PostToolUse", tool_name="WebFetch", tool_input={}, tool_response={}))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(self.audit_lines(), [])

    # --------------------------------------------------------------- R1.3

    def test_r1_3_subagent_stop_line(self):
        """Fails if SubagentStop is not handled, report_chars is not the message length (0 when
        missing or not a string), or the message text is written."""
        rng = random.Random(2203)
        alphabet = "abc XYZ\né✓日本"
        for n in (0, 1, 5, 300, 5000):
            msg = "".join(rng.choice(alphabet) for _ in range(n))
            line = self.one(self.ev("SubagentStop", agent_type="Explore", agent_id="abc123",
                                    last_assistant_message=msg))
            self.assertEqual(line["tool"], "subagent-stop")
            self.assertEqual(line["agent"], "Explore")
            self.assertEqual(line["agent_id"], "abc123")
            self.assertEqual(line["report_chars"], n)
            self.assertEqual(line["outcome"], "success")
            self.assertEqual(line["v"], 3)
        for bad in (None, 123, ["x"], {"a": "b"}):
            self.assertEqual(self.one(self.ev("SubagentStop", agent_type="Explore",
                                              last_assistant_message=bad))["report_chars"], 0)
        self.assertEqual(self.one(self.ev("SubagentStop", agent_type="Explore"))["report_chars"], 0)
        marker = "REPORTMARKER-77"
        self.one(self.ev("SubagentStop", agent_type="Explore", last_assistant_message=marker * 20))
        self.assertNotIn(marker, self.audit_text())

    def test_r1_3_empty_agent_type_is_internal(self):
        """Fails if an empty agent_type is written as an empty string or as main."""
        line = self.one(self.ev("SubagentStop", agent_type="", last_assistant_message="x"))
        self.assertEqual(line["agent"], "internal")

    def test_r1_3_agent_id_limit_and_absence(self):
        """Fails if agent_id is written longer than 64 characters, shortened below 64, or invented when
        the event has none."""
        self.assertEqual(self.one(self.ev("SubagentStop", agent_type="A", agent_id="x" * 64))["agent_id"], "x" * 64)
        long_id = self.one(self.ev("SubagentStop", agent_type="A", agent_id="y" * 100)).get("agent_id", "")
        self.assertLessEqual(len(long_id), 64)
        self.assertNotIn("agent_id", self.one(self.ev("SubagentStop", agent_type="A")))

    # --------------------------------------------------------------- R1.4

    def test_r1_4_stop_failure_documented_error_types(self):
        """Fails if a documented error value is rewritten, or the line misses tool/outcome/v."""
        for et in self.ERROR_TYPES:
            line = self.one(self.ev("StopFailure", error=et))
            self.assertEqual(line["tool"], "stop-failure")
            self.assertEqual(line["outcome"], "failure")
            self.assertEqual(line["error_type"], et)
            self.assertEqual(line["v"], 3)

    def test_r1_4_unknown_error_values_become_unknown(self):
        """Fails if an undocumented, mis-cased, padded, non-string or missing error value is copied
        instead of being mapped to unknown."""
        for bad in ("bogus", "RATE_LIMIT", "rate_limit ", "", None, 5, ["rate_limit"]):
            self.assertEqual(self.one(self.ev("StopFailure", error=bad))["error_type"], "unknown", repr(bad))
        self.assertEqual(self.one(self.ev("StopFailure"))["error_type"], "unknown")

    def test_r1_4_no_details_or_message_text(self):
        """Fails if error_details or last_assistant_message of a StopFailure are written."""
        self.one(self.ev("StopFailure", error="server_error", error_details="DETAILSMARKER-1",
                         last_assistant_message="MSGMARKER-2"))
        text = self.audit_text()
        self.assertNotIn("DETAILSMARKER-1", text)
        self.assertNotIn("MSGMARKER-2", text)
        self.one(self.ev("StopFailure", error="DETAILSMARKER-3 not documented"))
        self.assertNotIn("DETAILSMARKER-3", self.audit_text())

    # --------------------------------------------------------------- R1.5

    def test_r1_5_every_new_line_is_v3(self):
        """Fails if AUDIT_V stays 2 on any line: success, slash command, failure, subagent-stop or
        stop-failure."""
        payloads = [
            self.ev("PostToolUse", tool_name="Skill", tool_input={"skill": "alpha"}, tool_response={}),
            self.ev("UserPromptSubmit", prompt="/alpha do it"),
            self.fail_ev(),
            self.ev("SubagentStop", agent_type="A", last_assistant_message="x"),
            self.ev("StopFailure", error="rate_limit"),
        ]
        for pl in payloads:
            self.assertEqual(self.one(pl)["v"], 3, pl["hook_event_name"])

    def test_r1_5_skill_usage_counts_unchanged_by_failure_lines(self):
        """Fails if skill_usage.py counts a failed Skill call, a failed Read of a skill file, a failed
        script run, a subagent-stop or a stop-failure as a use; or if the failures are not recorded."""
        for name in ("alpha", "beta"):
            sk = self.r / ".claude" / "skills" / name
            sk.mkdir(parents=True)
            (sk / "SKILL.md").write_text(f"---\nname: {name}\n---\nbody\n", encoding="utf-8")
        script = "python3 .claude/skills/alpha/scripts/run.py"
        beta_md = str(self.r / ".claude" / "skills" / "beta" / "SKILL.md")
        events = [
            self.ev("PostToolUse", tool_name="Skill", tool_input={"skill": "alpha"}, tool_response={}),
            self.ev("PostToolUse", tool_name="Bash", tool_input={"command": script}, tool_response={}),
            self.ev("PostToolUse", tool_name="Read", tool_input={"file_path": beta_md}, tool_response={}),
        ]
        events += [self.fail_ev("Skill", tool_input={"skill": "alpha"}) for _ in range(2)]
        events += [self.fail_ev("Bash", tool_input={"command": script}) for _ in range(2)]
        events += [self.fail_ev("Read", tool_input={"file_path": beta_md}) for _ in range(2)]
        events += [self.ev("SubagentStop", agent_type="A", last_assistant_message="x"),
                   self.ev("StopFailure", error="rate_limit")]
        for e in events:
            self.assertEqual(self.run_hook(e).returncode, 0)
        self.assertEqual(sum(1 for x in self.audit_lines() if x.get("outcome") == "failure"), 7)
        p = subprocess.run([PY, str(SRC / ".claude/skills/capability-assessment/scripts/skill_usage.py"),
                            "--root", str(self.r), "--today", self.DAY],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        uses = {s["name"]: s["uses"] for s in json.loads(p.stdout)["skills"]}
        self.assertEqual(uses["alpha"], 2)  # one Skill load + one script run
        self.assertEqual(uses["beta"], 1)   # one read

    def test_r1_5_prune_scan_read_counts_unchanged_by_failure_lines(self):
        """Fails if prune_scan.py counts failed Reads as reads, or the failed Reads are not recorded."""
        note = self.r / "projects" / "note.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("---\nreview_due_at: 2026-01-01\n---\n\nbody\n", encoding="utf-8")
        for _ in range(2):
            self.run_hook(self.ev("PostToolUse", tool_name="Read", tool_input={"file_path": str(note)},
                                  tool_response={}))
        for _ in range(3):
            self.run_hook(self.fail_ev("Read", tool_input={"file_path": str(note)}))
        lines = self.audit_lines()
        self.assertEqual(sum(1 for x in lines if x.get("outcome") == "failure" and x.get("tool") == "Read"), 3)
        p = subprocess.run([PY, str(SRC / ".claude/skills/brain-prune/scripts/prune_scan.py"),
                            "--root", str(self.r), "--today", self.DAY, "--top", "100"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        items = {i["path"]: i for i in json.loads(p.stdout)["suspects"]}
        self.assertEqual(items["projects/note.md"]["signals"]["reads"], 2)

    # --------------------------------------------------------------- R2.1

    def test_r2_1_emit_output_unchanged(self):
        """existing: fails if emit changes what it writes to stdout (e.g. logs first, adds a newline,
        or prints the log line)."""
        obj = {"systemMessage": self.PREFIX + "journal-guard: qualcosa non va."}
        p = self.emit(obj)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, json.dumps(obj, ensure_ascii=False))
        self.assertEqual(p.stderr, "")

    def test_r2_1_warning_is_logged(self):
        """Fails if emit does not append {at, hook, message} to <runtime>/hook-errors/YYYY-MM-DD.jsonl,
        or the file is not mode 0600."""
        msg = self.PREFIX + "journal-guard: qualcosa non va."
        self.assertEqual(self.emit({"systemMessage": msg}).returncode, 0)
        files = self.error_files()
        self.assertEqual(list(files), [f"{self.DAY}.jsonl"])
        (line,) = files[f"{self.DAY}.jsonl"]
        self.assertEqual(set(line), {"at", "hook", "message"})
        self.assertEqual(line["hook"], "journal-guard")
        self.assertEqual(line["message"], msg)
        datetime.fromisoformat(line["at"])
        mode = stat.S_IMODE((self.rt / "hook-errors" / f"{self.DAY}.jsonl").stat().st_mode)
        self.assertEqual(mode, 0o600)
        self.emit({"systemMessage": msg})
        self.assertEqual(len(self.error_files()[f"{self.DAY}.jsonl"]), 2)

    def test_r2_1_file_day_is_local_date_of_config_timezone(self):
        """Fails if the log file is named by the UTC date instead of the brain time zone's local date
        (23:30 UTC on 09-26 is 01:30 on 09-27 in Europe/Rome)."""
        self.emit({"systemMessage": self.PREFIX + "usage: x"}, now="2026-09-26T23:30:00+00:00")
        self.assertEqual(list(self.error_files()), ["2026-09-27.jsonl"])

    def test_r2_1_hook_name_is_word_before_first_colon(self):
        """Fails if the hook name is taken wrongly: not the word after the prefix up to the first
        colon, or not unknown when there is no colon."""
        for name in ("action-audit", "usage", "journal-guard", "memory-context", "x1"):
            shutil.rmtree(self.rt / "hook-errors", ignore_errors=True)
            self.emit({"systemMessage": f"{self.PREFIX}{name}: errore: altro: ancora"})
            self.assertEqual([x["hook"] for x in self.error_lines()], [name])
        shutil.rmtree(self.rt / "hook-errors", ignore_errors=True)
        self.emit({"systemMessage": self.PREFIX + "no colon in this message"})
        self.assertEqual([x["hook"] for x in self.error_lines()], ["unknown"])

    def test_r2_1_message_cut_to_300_but_output_whole(self):
        """Fails if the logged message is not cut to 300 characters (299/300 kept whole, 301+ cut), or
        if emit's own output is cut with it."""
        rng = random.Random(3301)
        for total in (299, 300, 301, 650):
            shutil.rmtree(self.rt / "hook-errors", ignore_errors=True)
            body = "".join(rng.choice("abcdefgh ") for _ in range(total - len(self.PREFIX)))
            msg = self.PREFIX + body
            self.assertEqual(len(msg), total)
            p = self.emit({"systemMessage": msg})
            self.assertEqual(json.loads(p.stdout)["systemMessage"], msg)
            (line,) = self.error_lines()
            self.assertEqual(line["message"], msg[:300])

    # --------------------------------------------------------------- R2.4

    def test_r2_4_other_messages_not_logged(self):
        """existing: fails if emit logs a systemMessage without the exact `⚠️ brain ` prefix, a
        non-string one, or any other output field."""
        for obj in ({"systemMessage": "brain x: y"},
                    {"systemMessage": "⚠️brain x: y"},
                    {"systemMessage": " " + self.PREFIX + "x: y"},
                    {"systemMessage": "⚠ brain x: y"},
                    {"systemMessage": 5},
                    {"systemMessage": [self.PREFIX + "x: y"]},
                    {"hookSpecificOutput": {"additionalContext": self.PREFIX + "x: y"}},
                    {"additionalContext": self.PREFIX + "x: y"},
                    {}):
            p = self.emit(obj)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout, json.dumps(obj, ensure_ascii=False))
            self.assertEqual(self.error_files(), {}, obj)

    # --------------------------------------------------------------- R2.2

    def test_r2_2_no_brain_root(self):
        """existing: fails if the log write raises, prints or alters stdout when no brain root can be
        found."""
        tmp = self.b.tmp / "no-root" / "a" / "b"
        shutil.copytree(self.r / ".claude" / "hooks" / "_lib", tmp / "_lib",
                        ignore=shutil.ignore_patterns("__pycache__"))
        obj = {"systemMessage": self.PREFIX + "usage: x"}
        p = self.emit(obj, lib=tmp / "_lib", project=False, cwd=str(self.b.tmp))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, json.dumps(obj, ensure_ascii=False))
        self.assertEqual(p.stderr, "")

    def test_r2_2_unwritable_runtime_folder(self):
        """existing: fails if emit raises, prints or alters stdout when the runtime folder is not
        writable."""
        self.rt.mkdir(parents=True, exist_ok=True)
        os.chmod(self.rt, 0o500)
        obj = {"systemMessage": self.PREFIX + "usage: x"}
        p = self.emit(obj)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, json.dumps(obj, ensure_ascii=False))
        self.assertEqual(p.stderr, "")

    def test_r2_2_unreadable_config(self):
        """existing: fails if emit raises, prints or alters stdout when .brain/config.md is broken."""
        (self.r / ".brain" / "config.md").write_text("no json block here\n", encoding="utf-8")
        obj = {"systemMessage": self.PREFIX + "usage: x"}
        p = self.emit(obj)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, json.dumps(obj, ensure_ascii=False))
        self.assertEqual(p.stderr, "")

    def test_r2_1_real_hook_error_is_logged_end_to_end(self):
        """Fails if a real hook's warning (action-audit on invalid input) reaches stdout but not the
        hook-errors log."""
        p = self.run_hook(raw="this is not json")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertTrue(out["systemMessage"].startswith(self.PREFIX + "action-audit"))
        (line,) = self.error_lines()
        self.assertEqual(line["hook"], "action-audit")
        self.assertTrue(line["message"].startswith(self.PREFIX + "action-audit"))
        self.assertLessEqual(len(line["message"]), 300)

    # --------------------------------------------------------------- R2.3

    def test_r2_3_uncaught_exception_logged_and_still_fails(self):
        """Fails if an exception escaping main is not logged as `uncaught <Class>`, if the message
        carries the exception text, or if the traceback/non-zero exit is lost."""
        cases = (("", ["raise ValueError('secret detail')"], "ValueError"),
                 ("", ["raise KeyError('secret detail')"], "KeyError"),
                 ("class MyBoom(Exception):\n    pass\n", ["raise MyBoom('secret detail')"], "MyBoom"))
        for defs, body, cls in cases:
            p = self.run_fake(body, defs)
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertIn("Traceback", p.stderr)
            self.assertIn(cls, p.stderr)
            (line,) = self.error_lines()
            self.assertEqual(set(line), {"at", "hook", "message"})
            self.assertEqual(line["hook"], "fake-hook")
            self.assertEqual(line["message"], f"uncaught {cls}")
            self.assertNotIn("secret detail", json.dumps(line))
            self.assertEqual(p.stdout, "")

    def test_r2_3_keyboard_interrupt_and_system_exit_not_logged(self):
        """Fails if KeyboardInterrupt or SystemExit escaping main is logged, or SystemExit's exit
        code is changed."""
        p = self.run_fake(["raise KeyboardInterrupt()"])
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.error_files(), {})
        p = self.run_fake(["sys.exit(3)"])
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual(self.error_files(), {})

    def test_r2_3_handled_exception_and_clean_run_not_logged(self):
        """existing: fails if a caught exception or a clean exit is logged as uncaught."""
        p = self.run_fake(["try:", "    raise ValueError('x')", "except ValueError:", "    return 0"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.error_files(), {})
        p = self.run_fake(["return 0"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.error_files(), {})

    # --------------------------------------------------------------- cloud rule

    def test_cloud_session_new_events_do_nothing(self):
        """Fails if action-audit writes or prints for the new events (or invalid input) in a cloud
        session; also fails if CLAUDE_CODE_REMOTE=1 (not exactly true) is treated as cloud."""
        cloud = {"CLAUDE_CODE_REMOTE": "true"}
        for payload in (self.fail_ev(), self.ev("SubagentStop", agent_type="A", last_assistant_message="x"),
                        self.ev("StopFailure", error="rate_limit")):
            p = self.run_hook(payload, env_extra=cloud)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), "")
        p = self.run_hook(raw="not json", env_extra=cloud)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, ""))
        self.assertEqual(self.audit_lines(), [])
        self.assertEqual(self.error_files(), {})
        self.run_hook(self.fail_ev(), env_extra={"CLAUDE_CODE_REMOTE": "1"})
        self.assertEqual(len(self.audit_lines()), 1)

    # --------------------------------------------------------------- R3

    def test_r3_registered_on_new_events(self):
        """Fails if settings.json lacks action-audit on PostToolUseFailure, SubagentStop or StopFailure
        (once each, any-tool matcher, same command form as the existing entries)."""
        for event in ("PostToolUseFailure", "SubagentStop", "StopFailure"):
            with self.subTest(event=event):
                regs = self.audit_registrations(event)
                self.assertEqual(len(regs), 1, regs)
                self.assertIn(regs[0][0], (None, "", "*"))
                self.assertIsInstance(regs[0][1].get("timeout"), int)
                self.assertEqual(regs[0][1].get("type"), "command")

    def test_r3_existing_registrations_kept(self):
        """existing: fails if the change drops action-audit from PostToolUse/UserPromptSubmit or the
        capture and error-recall hooks from PostToolUseFailure."""
        for event in ("PostToolUse", "UserPromptSubmit"):
            self.assertGreaterEqual(len(self.audit_registrations(event)), 1, event)
        cmds = [h.get("command", "") for g in self.settings_groups("PostToolUseFailure") for h in g.get("hooks", [])]
        self.assertTrue(any("capture.py" in c for c in cmds))
        self.assertTrue(any("error-recall.py" in c for c in cmds))


if __name__ == "__main__":
    unittest.main()
