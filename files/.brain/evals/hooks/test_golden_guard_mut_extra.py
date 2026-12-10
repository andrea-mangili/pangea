"""Extra tests for the golden-grader branch of agent-guard.py (evals-observability R9), found by mutation."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class GoldenGraderGuardExtraTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[3]
    GUARD = ROOT / ".claude/hooks/agent-guard.py"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mut-golden-grader-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def judge(self, ti, root=None, tool="Read"):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root or self.ROOT))
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti, "cwd": str(root or self.ROOT)}
        r = subprocess.run([sys.executable, "-B", str(self.GUARD), "golden-grader"], input=json.dumps(event),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def test_secret_named_files_in_temp_denied(self):
        for name in (".env", "id_rsa", "credentials.json", "server.pem"):
            f = self.tmp / name
            f.write_text("synthetic\n", encoding="utf-8")
            reason = self.judge({"file_path": str(f)})
            self.assertIsNotNone(reason, name)
            self.assertIn("secret", reason, name)

    def test_empty_or_non_string_path_denied_with_explicit_path_message(self):
        for ti in ({}, {"file_path": ""}, {"file_path": 5}, {"file_path": None}):
            reason = self.judge(ti)
            self.assertIsNotNone(reason, str(ti))
            self.assertIn("explicit file_path", reason, str(ti))

    def test_brain_inside_a_temp_folder_is_still_never_readable(self):
        root = self.tmp / "brain"
        (root / ".brain").mkdir(parents=True)
        (root / "AGENTS.md").write_text("synthetic\n", encoding="utf-8")
        (root / ".brain" / "config.md").write_text("synthetic\n", encoding="utf-8")
        reason = self.judge({"file_path": str(root / "AGENTS.md")}, root=root)
        self.assertIsNotNone(reason)
        self.assertIn("never the brain", reason)

    def test_plain_temp_file_outside_brain_allowed(self):
        f = self.tmp / "run-x" / "out.md"
        f.parent.mkdir()
        f.write_text("synthetic\n", encoding="utf-8")
        self.assertIsNone(self.judge({"file_path": str(f)}))

    def test_outside_temp_denied_with_blinded_copy_message(self):
        reason = self.judge({"file_path": "/etc/hosts"})
        self.assertIsNotNone(reason)
        self.assertIn("blinded copy", reason)

    def test_relative_path_resolves_against_cwd_and_is_denied_in_brain(self):
        reason = self.judge({"file_path": "AGENTS.md"})
        self.assertIsNotNone(reason)
        self.assertIn("never the brain", reason)


if __name__ == "__main__":
    unittest.main()
