"""Tests for the session-title hook (session-title.py).

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_session_title.py -v
(also picked up by `unittest discover -s .brain/evals/hooks`).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import BrainTestCase  # noqa: E402


class TestSessionTitle(BrainTestCase):
    def submit(self, session="sess-A", **extra):
        payload = {"session_id": session, "hook_event_name": "UserPromptSubmit",
                   "cwd": str(self.b.root), "prompt": "x"}
        payload.update(extra)
        return self.b.hook("session-title.py", payload)

    def write_title(self, text, session="sess-A"):
        d = self.b.root / ".brain/runtime.nosync/session-title"
        d.mkdir(parents=True, exist_ok=True)
        (d / session).write_text(text, encoding="utf-8")

    def test_no_file_no_output(self):
        rc, out, _ = self.submit()
        self.assertEqual((rc, out), (0, None))

    def test_applies_title(self):
        self.write_title("brain: titoli sessioni\n")
        rc, out, _ = self.submit()
        self.assertEqual(rc, 0)
        self.assertEqual(out, {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                      "sessionTitle": "brain: titoli sessioni"}})

    def test_same_title_is_silent(self):
        self.write_title("brain: titoli sessioni")
        rc, out, _ = self.submit(session_title="brain: titoli sessioni")
        self.assertEqual((rc, out), (0, None))

    def test_first_line_only_control_chars_stripped_and_capped(self):
        self.write_title("a\x07b " + "x" * 200 + "\nsecond line")
        _, out, _ = self.submit()
        title = out["hookSpecificOutput"]["sessionTitle"]
        self.assertTrue(title.startswith("ab "))
        self.assertEqual(len(title), 80)
        self.assertNotIn("second", title)

    def test_blank_title_is_silent(self):
        self.write_title("  \x07 \nsecond line")
        rc, out, _ = self.submit()
        self.assertEqual((rc, out), (0, None))

    def test_non_utf8_file_fails_open(self):
        d = self.b.root / ".brain/runtime.nosync/session-title"
        d.mkdir(parents=True, exist_ok=True)
        (d / "sess-A").write_bytes(b"\xff\xfe brain")
        rc, out, _ = self.submit()
        self.assertEqual((rc, out), (0, None))

    def test_other_session_untouched(self):
        self.write_title("brain: altro", session="sess-B")
        rc, out, _ = self.submit()
        self.assertEqual((rc, out), (0, None))

    def test_bad_inputs_fail_open(self):
        for raw in ("notjson", "", "[]"):
            p = self.b.hook("session-title.py", None, raw=raw)
            self.assertEqual((p[0], p[1]), (0, None))
        rc, out, _ = self.submit(session="../etc")
        self.assertEqual((rc, out), (0, None))
        rc, out, _ = self.b.hook("session-title.py", {"session_id": "sess-A", "hook_event_name": "Stop",
                                                      "cwd": str(self.b.root)})
        self.assertEqual((rc, out), (0, None))


if __name__ == "__main__":
    unittest.main()
