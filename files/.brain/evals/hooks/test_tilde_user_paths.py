"""A path that starts with `~user` for a user that does not exist (rb-176,
found by a property-based pass, 2026-12-02).

`Path.expanduser()` raises RuntimeError on such a path, where
`os.path.expanduser()` leaves it unchanged. The containment helpers promise
a path inside the root or BrainError / False / None, and the write guard
must decide (deny), never crash: a crashed PreToolUse hook is a
non-blocking error, so the tool call would go through unguarded.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_tilde_user_paths.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import brain_common as bc  # noqa: E402
import agent_memory  # noqa: E402
from test_hooks import Brain  # noqa: E402

UNKNOWN = "~no-such-user-rb176"


class TestHelpers(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tilde ")).resolve()
        self.root = self.tmp / "brain"
        self.root.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_confine_never_runtime_error(self):
        for raw in (UNKNOWN, UNKNOWN + "/AGENTS.md", "wiki/" + UNKNOWN):
            try:
                out = bc.confine(self.root, raw)
            except bc.BrainError:
                continue
            out.relative_to(self.root)

    def test_is_inside_and_rel_inside_answer(self):
        for raw in (UNKNOWN, UNKNOWN + "/AGENTS.md"):
            self.assertIn(bc.is_inside(self.root, raw), (True, False))
            rel = bc.rel_inside(self.root, raw)
            self.assertTrue(rel is None or isinstance(rel, str))

    def test_known_home_still_expands(self):
        # `~/x` is the owner's home, outside a temp root
        self.assertFalse(bc.is_inside(self.root, "~/x"))
        self.assertIsNone(bc.rel_inside(self.root, "~/x"))
        with self.assertRaises(bc.BrainError):
            bc.confine(self.root, "~/x")

    def test_agent_memory_resolve(self):
        p = agent_memory._resolve(UNKNOWN + "/m.md", self.root, None)
        self.assertTrue(p.is_absolute())


class TestScripts(unittest.TestCase):
    def test_instruction_scan_exists_answers(self):
        sys.path.insert(0, str(SRC / ".claude/skills/instruction-prune/scripts"))
        import instruction_scan
        self.assertFalse(instruction_scan.exists(UNKNOWN + "/x.md", SRC, SRC))


class TestWriteGuardDecides(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.b.set_approvals_mode("ask")

    def tearDown(self):
        self.b.cleanup()

    def test_tilde_unknown_user_denied_not_crashed(self):
        # Before the fix the guard died with exit 1 (a non-blocking error: no
        # decision at all); then it allowed the write, because write_outside
        # read the unexpanded path against the hook's cwd. It must deny.
        for raw in (UNKNOWN + "/AGENTS.md", UNKNOWN + "/wiki/x.md", UNKNOWN + "/../AGENTS.md"):
            rc, out, err = self.b.hook("memory-write-guard.py", {
                "session_id": "s", "hook_event_name": "PreToolUse", "cwd": str(self.b.root),
                "tool_name": "Write", "tool_input": {"file_path": raw, "content": "x"}})
            self.assertEqual(rc, 0, err)
            self.assertNotIn("Traceback", err)
            self.assertNotIn("errore interno", json.dumps(out or {}))
            self.assertEqual((out or {}).get("hookSpecificOutput", {}).get("permissionDecision"), "deny", raw)

    def test_tilde_unknown_user_in_bash_args(self):
        rc, out, err = self.b.hook("memory-write-guard.py", {
            "session_id": "s", "hook_event_name": "PreToolUse", "cwd": str(self.b.root),
            "tool_name": "Bash", "tool_input": {"command": f"echo x > {UNKNOWN}/AGENTS.md"}})
        self.assertEqual(rc, 0, err)
        self.assertNotIn("Traceback", err)


class TestAgentGuardDecides(unittest.TestCase):
    def test_agent_guard_no_crash(self):
        b = Brain()
        try:
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(b.root))
            event = {"hook_event_name": "PreToolUse", "tool_name": "Write",
                     "tool_input": {"file_path": UNKNOWN + "/x.md", "content": "x"}, "cwd": str(b.root)}
            r = subprocess.run([sys.executable, "-B", str(b.root / ".claude/hooks/agent-guard.py"), "researcher"],
                               input=json.dumps(event), capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
        finally:
            b.cleanup()


if __name__ == "__main__":
    unittest.main()
