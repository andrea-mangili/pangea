"""Tests for automatic capture and claim-once consolidation (migration 0040).

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_capture.py -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC, BrainTestCase  # noqa: E402

CLI = SRC / ".claude/skills/brain-memory/scripts/observations.py"


class TestCapture(BrainTestCase):
    def obs(self, *sub):
        return self.b.root / ".brain" / "runtime.nosync" / "observations" / Path(*sub)

    def prompt(self, text, session="sess-A"):
        return self.b.hook("capture.py", {"session_id": session, "hook_event_name": "UserPromptSubmit",
                                          "cwd": str(self.b.root), "prompt": text})

    def tool(self, tool, ti, session="sess-A", resp=None):
        return self.b.hook("capture.py", {"session_id": session, "hook_event_name": "PostToolUse",
                                          "tool_name": tool, "tool_input": ti, "tool_response": resp or {}})

    def end(self, session="sess-A"):
        return self.b.hook("capture.py", {"session_id": session, "hook_event_name": "SessionEnd", "reason": "exit"})

    def start(self, session):
        """A session's first prompt claims ended sessions (ob-007: never at SessionStart)."""
        rc, out, err = self.prompt("opening ask", session=session)
        if out is None:
            out = {"hookSpecificOutput": {"additionalContext": ""}}
        return rc, out, err

    def lines(self, session="sess-A", where="pending"):
        f = self.obs(where, f"{session}.jsonl")
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()]

    def test_records_prompt_tool_and_end_privately(self):
        self.prompt("fix the journal hook")
        self.tool("Edit", {"file_path": str(self.b.root / "wiki" / "a.md")})
        self.tool("Bash", {"command": "python3 x.py"}, resp={"stderr": "Traceback: boom"})
        self.end()
        got = self.lines()
        self.assertEqual([e["kind"] for e in got], ["prompt", "tool", "tool", "end"])
        self.assertEqual(got[1]["target"], "wiki/a.md")
        self.assertIn("boom", got[2]["error"])
        self.assertEqual(os.stat(self.obs("pending", "sess-A.jsonl")).st_mode & 0o777, 0o600)

    def test_secrets_redacted_before_storage(self):
        key = "sk-ant-" + "a" * 30
        self.prompt(f"use {key} please")
        self.tool("Bash", {"command": f"export K={key}"})
        raw = self.obs("pending", "sess-A.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(key, raw)
        self.assertIn("[redacted:anthropic-key]", raw)

    def test_patient_codes_redacted_when_company_module_present(self):
        src = SRC / "projects/brain-system/init-prompt-v0/kernel/profiles/company/files/.claude/hooks/_lib/patient_patterns.py"
        if not src.is_file():
            self.skipTest("company profile not in this brain")
        import shutil
        shutil.copy2(src, self.b.root / ".claude/hooks/_lib/patient_patterns.py")
        sys.path.insert(0, str(src.parent))
        import patient_patterns
        body = "RSSMRA85T10A562"
        cf = body + patient_patterns.cf_check_char(body)
        self.prompt(f"paziente {cf} da richiamare")
        raw = self.obs("pending", "sess-A.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(cf, raw)
        self.assertIn(patient_patterns.REDACTION, raw)

    def test_disabled_records_nothing(self):
        c = self.b.root / ".brain" / "config.md"
        c.write_text(c.read_text(encoding="utf-8").replace(
            '"capture": {\n    "enabled": true', '"capture": {\n    "enabled": false'), encoding="utf-8")
        self.prompt("hello")
        self.assertFalse(self.obs("pending", "sess-A.jsonl").exists())

    def test_next_session_claims_once_and_digests(self):
        self.prompt("first ask")
        self.prompt("second ask")
        self.tool("Write", {"file_path": str(self.b.root / "memory" / "x.md")})
        self.end()
        rc, out, _ = self.start("sess-B")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("<brain-observations", ctx)
        self.assertIn("prompt: second ask", ctx)
        self.assertIn("wrote: memory/x.md", ctx)
        self.assertTrue(self.obs("claimed", "sess-B", "sess-A.jsonl").exists())
        # a parallel session starting later gets nothing: claim-once
        rc, out, _ = self.start("sess-C")
        self.assertNotIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])

    def test_live_session_not_claimed(self):
        self.prompt("one")
        self.prompt("two")
        rc, out, _ = self.start("sess-B")  # sess-A has no end and is fresh
        self.assertNotIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(self.obs("pending", "sess-A.jsonl").exists())

    def test_resumed_session_not_claimed(self):
        self.prompt("one")
        self.prompt("two")
        self.end()
        self.prompt("resumed: three")  # same session id after a resume
        rc, out, _ = self.start("sess-B")
        self.assertNotIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(self.obs("pending", "sess-A.jsonl").exists())

    def test_trivial_session_goes_straight_to_done(self):
        self.prompt("only one")
        self.end()
        rc, out, _ = self.start("sess-B")
        self.assertNotIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(self.obs("done", "sess-A.jsonl").exists())

    def test_done_cli_and_stale_claim_release(self):
        self.prompt("a")
        self.prompt("b")
        self.end()
        self.start("sess-B")
        env = self.b.env()
        p = subprocess.run([PY, str(CLI), "done", "--session", "sess-B", "--root", str(self.b.root)],
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(json.loads(p.stdout)["done"], 1)
        self.assertTrue(self.obs("done", "sess-A.jsonl").exists())
        # a claim abandoned for over a day returns to pending
        self.prompt("c", session="sess-D")
        self.prompt("d", session="sess-D")
        self.end(session="sess-D")
        self.start("sess-E")
        d = self.obs("claimed", "sess-E")
        old = time.time() - 2 * 86400
        os.utime(d, (old, old))
        self.start("sess-F")
        self.assertTrue(self.obs("claimed", "sess-F", "sess-D.jsonl").exists())

    def test_stale_claim_with_leftover_folders_does_not_break_capture(self):
        # 2026-12-07: Claude Code left an empty .claude/.cc-writes inside a stale claim;
        # rmdir raised OSError at every first prompt ("errore interno (OSError)")
        self.prompt("c", session="sess-D")
        self.prompt("d", session="sess-D")
        self.end(session="sess-D")
        self.start("sess-E")
        d = self.obs("claimed", "sess-E")
        (d / ".claude" / ".cc-writes").mkdir(parents=True)
        old = time.time() - 2 * 86400
        os.utime(d, (old, old))
        rc, out, _ = self.start("sess-F")
        self.assertEqual(rc, 0)
        self.assertNotIn("errore interno", json.dumps(out))
        self.assertTrue(self.obs("claimed", "sess-F", "sess-D.jsonl").exists())
        self.assertFalse(d.exists())
        # a stale claim holding a file that is not a record is left alone, never fails the hook
        keep = self.obs("claimed", "sess-G")
        keep.mkdir(parents=True)
        (keep / "notes.txt").write_text("x", encoding="utf-8")
        os.utime(keep, (old, old))
        rc, out, _ = self.start("sess-H")
        self.assertEqual(rc, 0)
        self.assertNotIn("errore interno", json.dumps(out))
        self.assertTrue((keep / "notes.txt").exists())

    def test_session_start_claims_nothing(self):
        # ob-007: a session that opens and closes without a prompt never takes the work
        self.prompt("a")
        self.prompt("b")
        self.end()
        rc, out, _ = self.b.hook("memory-context.py", {"session_id": "ghost", "hook_event_name": "SessionStart",
                                                       "source": "startup"})
        self.assertNotIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(self.obs("pending", "sess-A.jsonl").exists())

    def test_only_first_prompt_claims(self):
        self.prompt("a")
        self.prompt("b")
        self.end()
        rc, out, _ = self.start("sess-B")
        self.assertIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])
        rc, out, _ = self.prompt("second prompt of sess-B", session="sess-B")
        self.assertIsNone(out)

    def test_unconsolidated_claim_released_at_end(self):
        # ob-007 (a): a claimer that ends without `done` gives the work back at once
        self.prompt("a")
        self.prompt("b")
        self.end()
        self.start("sess-B")
        self.assertTrue(self.obs("claimed", "sess-B", "sess-A.jsonl").exists())
        self.end(session="sess-B")
        self.assertTrue(self.obs("pending", "sess-A.jsonl").exists())
        self.assertFalse(self.obs("claimed", "sess-B").exists())
        rc, out, _ = self.start("sess-C")
        self.assertIn("prompt: b", out["hookSpecificOutput"]["additionalContext"])

    def test_release_keeps_records_of_a_resumed_session(self):
        # personal-brain/ob-007 (1): a session resumed after its file was claimed starts a new pending file;
        # release merges into it, never overwrites
        self.prompt("a")
        self.prompt("b")
        self.end()
        self.start("sess-B")
        self.prompt("resumed: c")
        self.end(session="sess-B")
        texts = [e.get("text") for e in self.lines()]
        self.assertIn("resumed: c", texts)
        self.assertIn("a", texts)
        self.assertNotEqual(self.lines()[-1]["kind"], "end")  # the old end is dropped: sess-A is live again
        self.assertFalse(self.obs("claimed", "sess-B").exists())

    def test_release_keeps_an_ended_resumed_session_ended(self):
        self.prompt("a")
        self.prompt("b")
        self.end()
        self.start("sess-B")
        self.prompt("resumed: c")
        self.end()
        self.end(session="sess-B")
        self.assertEqual(self.lines()[-1]["kind"], "end")
        rc, out, _ = self.start("sess-C")
        self.assertIn("prompt: resumed: c", out["hookSpecificOutput"]["additionalContext"])

    def test_empty_prompt_is_not_the_first_prompt(self):
        # personal-brain/ob-007 (2): an empty prompt records nothing, so it must not count as the first
        self.prompt("a")
        self.prompt("b")
        self.end()
        rc, out, _ = self.prompt("   ", session="sess-B")
        self.assertEqual((rc, out), (0, None))
        rc, out, _ = self.prompt("real first prompt", session="sess-B")
        self.assertIn("<brain-observations", out["hookSpecificOutput"]["additionalContext"])
        rc, out, _ = self.prompt("second", session="sess-B")
        self.assertIsNone(out)


def guard_module():
    import importlib.util
    sys.path.insert(0, str(SRC / ".claude" / "hooks" / "_lib"))
    spec = importlib.util.spec_from_file_location("mwg", SRC / ".claude" / "hooks" / "memory-write-guard.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestDeleteGate(BrainTestCase):
    # The fixture brain lives in TMPDIR (already exempt), so the in-brain rule is
    # checked at function level against a root outside every temp root.
    ROOT = Path("/Users/nobody/brains/demo")

    def test_rm_rf_inside_brain_allowed(self):
        g = guard_module()
        self.assertTrue(g.temp_only_delete(f"rm -rf {self.ROOT}/projects/old-draft", self.ROOT))
        self.assertTrue(g.temp_only_delete(f"rm -rf {self.ROOT}/projects/a-*", self.ROOT))

    def test_rm_rf_brain_root_git_relative_or_outside_denied(self):
        g = guard_module()
        for cmd in (f"rm -rf {self.ROOT}", f"rm -rf {self.ROOT}/.git", f"rm -rf {self.ROOT}/.git/objects",
                    "rm -rf /Users/someone/x", "rm -rf projects/x", f"rm -rf {self.ROOT}/../other",
                    f"rm -rf {self.ROOT}/x; rm -rf /"):
            self.assertFalse(g.temp_only_delete(cmd, self.ROOT), cmd)
        self.assertFalse(g.temp_only_delete(f"rm -rf {self.ROOT}/projects/x"), "no root given")

    def test_hooks_and_settings_writes_ungated(self):
        rc, out, _ = self.b.hook("memory-write-guard.py", {
            "session_id": "s", "hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {"file_path": str(self.b.root / ".claude" / "hooks" / "x.py"), "content": "x"}})
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
