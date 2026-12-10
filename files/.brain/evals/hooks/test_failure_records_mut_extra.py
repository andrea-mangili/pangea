"""Round-2 extra tests for action-audit.py (R1.1-R1.3), written from the requirement.
New class; the locked AcceptanceFailureRecordsTests is not edited. Synthetic data only.
"""
from __future__ import annotations

import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_failure_records import AcceptanceFailureRecordsTests as _Base  # noqa: E402


class FailureRecordsMutExtraTests(_Base):

    # R1.2 (unchanged success path): a successful Read of an uncounted path writes nothing and exits 0
    def test_success_read_outside_counted_paths_exits_zero_and_writes_nothing(self):
        for path in (str(self.r / "README.md"), "/etc/hosts"):
            shutil.rmtree(self.rt / "audit", ignore_errors=True)
            p = self.run_hook(self.ev("PostToolUse", tool_name="Read", tool_input={"file_path": path}))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout, "")
            self.assertEqual(self.audit_lines(), [], path)

    # R1.1: a failed Read is recorded whatever its path, and the hook exits 0
    def test_failed_read_outside_brain_is_recorded_and_exits_zero(self):
        p = self.run_hook(self.fail_ev("Read", tool_input={"file_path": "/etc/hosts"}))
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = self.audit_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["tool"], lines[0]["outcome"]), ("Read", "failure"))

    # R1.1 / success path: a Skill call without a skill name is not a skill use: success not recorded,
    # failure recorded (any tool name) without a skill field
    def test_skill_without_name_success_skipped_failure_recorded(self):
        p = self.run_hook(self.ev("PostToolUse", tool_name="Skill", tool_input={}))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.audit_lines(), [])
        line = self.one(self.fail_ev("Skill", tool_input={}))
        self.assertEqual((line["tool"], line["outcome"]), ("Skill", "failure"))
        self.assertNotIn("skill", line)

    # R1.1: a failed Skill call that names its skill keeps the skill field
    def test_failed_skill_with_name_keeps_skill_field(self):
        line = self.one(self.fail_ev("Skill", tool_input={"skill": "brain-lint"}))
        self.assertEqual((line["outcome"], line.get("skill")), ("failure", "brain-lint"))

    # R1.3: agent_id must be a string; other types leave it absent and the line is still written
    def test_subagent_stop_non_string_agent_id_is_absent(self):
        for bad in (123, ["a"], {"k": 1}, None):
            line = self.one(self.ev("SubagentStop", agent_type="reviewer", agent_id=bad,
                                    last_assistant_message="four"))
            self.assertNotIn("agent_id", line, bad)
            self.assertEqual((line["tool"], line["agent"], line["report_chars"]), ("subagent-stop", "reviewer", 4), bad)


for _n in dir(_Base):
    if _n.startswith("test_"):
        setattr(FailureRecordsMutExtraTests, _n, None)
del _Base, _n

if __name__ == "__main__":
    unittest.main()
