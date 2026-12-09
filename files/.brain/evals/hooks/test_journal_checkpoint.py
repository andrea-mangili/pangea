"""Tests for journal-checkpoint.py (event-journal design A, step 4).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_journal_checkpoint.py" -v

Reuses the fixture brain of .brain/evals/hooks/test_hooks.py; writes
synthetic action-audit lines and dated git commits.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_hooks import Brain  # noqa: E402

DAY = "2026-09-26"
T0 = "2026-09-26T10:00:00+02:00"
T10 = "2026-09-26T10:10:00+02:00"
T40 = "2026-09-26T10:40:00+02:00"
T45 = "2026-09-26T10:45:00+02:00"
T80 = "2026-09-26T11:20:00+02:00"


class CkBrain(Brain):
    def __init__(self):
        super().__init__()
        p = self.journal(DAY)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"---\ndate: {DAY}\ntimezone: Europe/Rome\nstatus: open\n"
                     f"opened_at: {T0}\nclosed_at: null\nprevious_day: null\nnext_day: null\n"
                     f"schema_version: 1\n---\n\n# {DAY}\n\n## Log\n", encoding="utf-8")

    def stop(self, now, session="sess-A", active=False):
        return self.hook("journal-checkpoint.py", {"session_id": session, "hook_event_name": "Stop",
                                                   "stop_hook_active": active, "cwd": str(self.root)}, now)

    def audit(self, at, layer="wiki", session="sess-A", n=1):
        d = self.root / ".brain" / "runtime.nosync" / "audit"
        d.mkdir(parents=True, exist_ok=True)
        with (d / f"{DAY}.jsonl").open("a", encoding="utf-8") as f:
            for _ in range(n):
                f.write(json.dumps({"at": at, "session_id": session, "tool": "Edit",
                                    "action_class": "local-write-governed-layer", "layer": layer,
                                    "target": f"{layer}/x.md"}) + "\n")

    def git(self, *args, when=T0):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t", GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True,
                       env=env, check=True)

    def commit(self, rel, when):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(when, encoding="utf-8")
        self.git("add", rel, when=when)
        self.git("commit", "-q", "-m", f"change {rel}", when=when)


def blocked(out):
    return bool(out) and out.get("decision") == "block"


class TestJournalCheckpoint(unittest.TestCase):
    def setUp(self):
        self.b = CkBrain()

    def tearDown(self):
        self.b.cleanup()

    def test_first_stop_only_sets_baseline(self):
        self.b.audit(T0, n=5)
        code, out, _ = self.b.stop(T10)
        self.assertEqual((code, out), (0, None))

    def test_asks_once_after_interval_with_writes(self):
        self.b.stop(T0)
        self.b.audit(T10, n=3)
        code, out, _ = self.b.stop(T40)
        self.assertTrue(blocked(out))
        self.assertIn("journal/2026/09/2026-09-26.md", out["reason"])
        self.assertIn("3 governed writes", out["reason"])
        code, out, _ = self.b.stop(T45)
        self.assertIsNone(out)

    def test_asks_for_one_session_block(self):
        """item 29 G5 (a public session blocks): one block per checkpoint, headed by the session."""
        self.b.stop(T0, session="0123456789abcdef")
        self.b.audit(T10, n=3, session="0123456789abcdef")
        code, out, _ = self.b.stop(T40, session="0123456789abcdef")
        self.assertTrue(blocked(out))
        self.assertIn("### Session 01234567, ", out["reason"])
        for part in ("Scope:", "Done:", "Decisions:", "Carries:", "new block"):
            self.assertIn(part, out["reason"])

    def test_extra_heading_has_sanitised_short_id_time_and_topic(self):
        sid = "ab/cd.ef-gh12345"
        self.b.stop(T0, session=sid)
        self.b.audit(T10, n=3, session=sid)
        code, out, _ = self.b.stop(T40, session=sid)
        self.assertTrue(blocked(out))
        self.assertIn("'### Session ab_cd_ef, 10:40, <topic>'", out["reason"])
        for line in ("'- Scope: ...'", "'- Done: ...'", "'- Decisions: ...'", "'- Carries: ...'"):
            self.assertIn(line, out["reason"])
        self.assertIn("never editing earlier lines", out["reason"])

    def test_not_before_interval(self):
        self.b.stop(T0)
        self.b.audit(T10, n=5)
        self.assertIsNone(self.b.stop(T10)[1])

    def test_too_few_writes_and_journal_writes_do_not_count(self):
        self.b.stop(T0)
        self.b.audit(T10, n=2)
        self.b.audit(T10, layer="journal", n=5)
        self.assertIsNone(self.b.stop(T40)[1])

    def test_other_session_writes_do_not_count(self):
        self.b.stop(T0)
        self.b.audit(T10, session="sess-B", n=5)
        self.assertIsNone(self.b.stop(T40)[1])

    def test_commit_outside_journal_triggers(self):
        self.b.git("init", "-q")
        self.b.commit("README.md", T0)
        self.b.stop(T0)
        self.b.commit("wiki/page.md", T10)
        code, out, _ = self.b.stop(T40)
        self.assertTrue(blocked(out))
        self.assertIn("1 commits", out["reason"])

    def test_names_shared_diary_only_when_on(self):
        self.b.stop(T0)
        self.b.audit(T10, n=3)
        out = self.b.stop(T40)[1]
        self.assertTrue(blocked(out))
        self.assertNotIn("diary_entry.py", out["reason"])
        on = self.b.root / ".brain" / "runtime.nosync" / "diary" / "on"
        on.parent.mkdir(parents=True, exist_ok=True)
        on.write_text("on\n", encoding="utf-8")
        self.b.audit(T45, n=3)
        out = self.b.stop(T80)[1]
        self.assertTrue(blocked(out))
        self.assertIn("diary_entry.py", out["reason"])

    def test_journal_only_commit_does_not_trigger(self):
        self.b.git("init", "-q")
        self.b.commit("README.md", T0)
        self.b.stop(T0)
        self.b.commit("journal/2026/09/note.md", T10)
        self.assertIsNone(self.b.stop(T40)[1])

    def test_stop_hook_active_never_blocks(self):
        self.b.stop(T0)
        self.b.audit(T10, n=5)
        self.assertIsNone(self.b.stop(T40, active=True)[1])
        self.assertTrue(blocked(self.b.stop(T80)[1]))

    def test_closed_or_missing_journal_does_nothing(self):
        p = self.b.journal(DAY)
        p.write_text(p.read_text(encoding="utf-8").replace("status: open", "status: closed"), encoding="utf-8")
        self.b.stop(T0)
        self.b.audit(T10, n=5)
        self.assertIsNone(self.b.stop(T40)[1])

    def test_invalid_input_never_blocks(self):
        code, out, _ = self.b.hook("journal-checkpoint.py", None, T40, raw="not json")
        self.assertEqual(code, 0)
        self.assertFalse(blocked(out))


if __name__ == "__main__":
    unittest.main()
