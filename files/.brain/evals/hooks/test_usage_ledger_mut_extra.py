"""Round-2 extra tests for _lib/usage.py (R4.2-R4.5), written from the requirement.
New class; the locked AcceptanceUsageLedgerTests is not edited. Synthetic data only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_usage_ledger import AcceptanceUsageLedgerTests as _Base  # noqa: E402
from test_hooks import PY  # noqa: E402


class UsageLedgerMutExtraTests(_Base):
    DIRECT = (
        "import sys, json\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import brain_common, usage\n"
        "root = brain_common.find_root()\n"
        "cfg = brain_common.load_config(root)\n"
        "w = [] if sys.argv[2] == 'list' else None\n"
        "usage.record(root, cfg, {'session_id': 's', 'transcript_path': sys.argv[3]}, w)\n"
        "sys.stdout.write('\\n@@WARN@@' + json.dumps(w))\n")

    def direct(self, mode, transcript):
        env = self.b.env()
        env.pop("BRAIN_TEST_NOW", None)
        env.pop("CLAUDE_CODE_REMOTE", None)
        p = subprocess.run([PY, "-c", self.DIRECT, str(self.b.root / ".claude" / "hooks" / "_lib"), mode,
                            str(transcript)], input="", capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        before, _, after = p.stdout.partition("\n@@WARN@@")
        return before, json.loads(after)

    def break_ledger_folder(self):
        self.runtime.mkdir(parents=True, exist_ok=True)
        (self.runtime / "usage").write_text("a file where the folder should be", encoding="utf-8")

    # R4.5: with a caller-supplied warnings list the message is collected, not printed
    def test_warning_is_appended_to_the_callers_list_not_printed(self):
        self.break_ledger_folder()
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 1)])
        printed, warnings = self.direct("list", t)
        self.assertEqual(printed.strip(), "")
        self.assertEqual(len(warnings), 1)
        self.assertRegex(warnings[0], r"^⚠️ brain usage: errore interno \(\w+\)\.$")

    # R4.5: without a list the usual message is emitted (one JSON object) and nothing is collected
    def test_warning_without_list_is_emitted(self):
        self.break_ledger_folder()
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 1)])
        printed, warnings = self.direct("none", t)
        self.assertIsNone(warnings)
        msg = json.loads(printed)
        self.assertRegex(msg["systemMessage"], r"^⚠️ brain usage: errore interno \(\w+\)\.$")

    # R4.4: an event without transcript_path gives a no-transcript line (not an error)
    def test_event_without_transcript_path_is_no_transcript(self):
        rc, out, err = self.run_hook(None)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "")
        rows = self.ledger()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["models"], rows[0]["subagents"]), ("no-transcript", {}, 0))

    # R4.4: a transcript_path that is not a string is "no-transcript" too, with no warning
    def test_non_string_transcript_path_is_no_transcript(self):
        for bad in (123, ["x"], "", {"a": 1}):
            self.setUp()
            payload = {"session_id": self.SID, "hook_event_name": "SessionEnd", "reason": "exit",
                       "cwd": str(self.b.root), "transcript_path": bad}
            env = self.b.env()
            env.pop("BRAIN_TEST_NOW", None)
            env.pop("CLAUDE_CODE_REMOTE", None)
            p = subprocess.run([PY, str(self.b.root / ".claude" / "hooks" / self.HOOK)], input=json.dumps(payload),
                               capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.strip(), "", bad)
            rows = self.ledger()
            self.assertEqual(len(rows), 1, bad)
            self.assertEqual((rows[0]["status"], rows[0]["models"], rows[0]["subagents"]),
                             ("no-transcript", {}, 0), bad)

    # R4.4: missing and unreadable transcripts record no subagents and no models
    def test_no_transcript_rows_have_zero_subagents(self):
        row = self.one(self.folder / "missing.jsonl")
        self.assertEqual((row["status"], row["models"], row["subagents"]), ("no-transcript", {}, 0))

    def test_unreadable_transcript_row_has_zero_subagents(self):
        if os.geteuid() == 0:
            self.skipTest("root can read mode 000 files")
        t = self.write_lines(self.tpath(), [self.msg("a", "m", 1)])
        self.write_lines(self.sub_dir() / "agent-1.jsonl", [self.msg("s1", "m", 5)])
        os.chmod(t, 0)
        self.addCleanup(os.chmod, t, 0o600)
        row = self.one(t)
        self.assertEqual((row["status"], row["models"], row["subagents"]), ("no-transcript", {}, 0))

    # R4.5: an unreadable subagents folder is skipped quietly, the main transcript still counts
    def test_unreadable_subagents_folder_is_skipped(self):
        if os.geteuid() == 0:
            self.skipTest("root can read mode 000 folders")
        t = self.write_lines(self.tpath(), [self.msg("m1", "m", 7)])
        self.write_lines(self.sub_dir() / "agent-1.jsonl", [self.msg("s1", "m", 100)])
        os.chmod(self.sub_dir(), 0)
        self.addCleanup(os.chmod, self.sub_dir(), 0o700)
        rc, out, err = self.run_hook(t)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "")
        rows = self.ledger()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["subagents"]), ("ok", 0))
        self.assertEqual(rows[0]["models"], {"m": self.totals(input=7, turns=1)})

    # R4.2: a non-string model is "unknown", and an odd message.id never aborts the ledger
    def test_non_string_model_is_unknown(self):
        t = self.write_lines(self.tpath(), [
            json.dumps({"message": {"id": "a", "model": 5, "usage": {"input_tokens": 1}}}),
            json.dumps({"message": {"id": "b", "model": ["x"], "usage": {"input_tokens": 2}}})])
        rc, out, err = self.run_hook(t)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "")
        rows = self.ledger()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["models"], {"unknown": self.totals(input=3, turns=2)})

    def test_non_string_message_id_is_counted_each_time_and_never_aborts(self):
        t = self.write_lines(self.tpath(), [
            json.dumps({"message": {"id": ["x"], "model": "m", "usage": {"input_tokens": 1}}}),
            json.dumps({"message": {"id": ["x"], "model": "m", "usage": {"input_tokens": 1}}}),
            json.dumps({"message": {"id": {"k": 1}, "model": "m", "usage": {"input_tokens": 1}}}),
            self.msg("real", "m", 10)])
        rc, out, err = self.run_hook(t)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "")
        rows = self.ledger()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["models"], {"m": self.totals(input=13, turns=4)})

    # R4.2/R4.3 (reading of "missing"): an empty-string model or id counts as missing
    def test_empty_string_model_and_id_count_as_missing(self):
        t = self.write_lines(self.tpath(), [
            json.dumps({"message": {"id": "", "model": "", "usage": {"input_tokens": 1}}}),
            json.dumps({"message": {"id": "", "model": "", "usage": {"input_tokens": 2}}})])
        row = self.one(t)
        self.assertEqual(row["models"], {"unknown": self.totals(input=3, turns=2)})


for _n in dir(_Base):
    if _n.startswith("test_"):
        setattr(UsageLedgerMutExtraTests, _n, None)
del _Base, _n

if __name__ == "__main__":
    unittest.main()
