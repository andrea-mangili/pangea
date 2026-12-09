"""Tests for the reply-language check in journal-checkpoint.py (Stop hook).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_reply_language.py" -v

The hook reads this turn's visible assistant text from the transcript and blocks once when
it is not in the brain's `conversation_language` ({{OWNER}}, 2026-11-06: third English slip).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / ".claude" / "hooks" / "_lib"))

from test_hooks import Brain  # noqa: E402
import reply_language as rl  # noqa: E402

NOW = "2026-09-26T10:00:00+02:00"


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def tool_result():
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "The command ran and the file is there."}]}}


def assistant(*texts, tool=False):
    content = [{"type": "text", "text": t} for t in texts]
    if tool:
        content.append({"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}})
    return {"type": "assistant", "message": {"role": "assistant", "content": content}}


EN = "The forced run is under way; I'll get a notification when its line lands in the log."
IT = "Il giro forzato è partito: mi arriva una notifica quando la sua riga compare nel log."


class LangBrain(Brain):
    def set_language(self, lang):
        c = self.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        t = t.replace('"conversation_language": "it",\n', "")
        if lang:
            t = t.replace('"timezone":', f'"conversation_language": "{lang}",\n  "timezone":', 1)
        c.write_text(t, encoding="utf-8")

    def stop(self, entries, active=False):
        tp = self.tmp / "transcript.jsonl"
        tp.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        return self.hook("journal-checkpoint.py", {
            "session_id": "sess-L", "hook_event_name": "Stop", "stop_hook_active": active,
            "cwd": str(self.root), "transcript_path": str(tp)}, NOW)


class TestReplyLanguage(unittest.TestCase):
    def setUp(self):
        self.b = LangBrain()
        self.b.set_language("it")

    def tearDown(self):
        self.b.cleanup()

    def test_english_turn_is_blocked_once(self):
        rc, out, _ = self.b.stop([user("riprendi"), assistant(EN)])
        self.assertEqual(out["decision"], "block")
        self.assertIn("Italian", out["reason"])
        self.assertIn("forced run", out["reason"])
        rc, out, _ = self.b.stop([user("riprendi"), assistant(EN)], active=True)
        self.assertIsNone(out)

    def test_english_after_another_stop_block_is_caught_once(self):
        # 2026-11-11: the checkpoint block was answered in English and nothing caught it.
        turn = [user("vai"), assistant(IT), user("Stop hook feedback: append Log lines"), assistant(EN)]
        rc, out, _ = self.b.stop(turn, active=True)
        self.assertEqual(out["decision"], "block")
        self.assertIn("forced run", out["reason"])
        rc, out, _ = self.b.stop(turn, active=True)
        self.assertIsNone(out)
        rc, out, _ = self.b.stop([user("ok"), assistant(EN)], active=False)
        self.assertEqual(out["decision"], "block")

    def test_italian_after_another_stop_block_passes(self):
        rc, out, _ = self.b.stop([user("vai"), assistant(IT), user("Stop hook feedback: x"), assistant(IT)],
                                 active=True)
        self.assertIsNone(out)

    def test_no_session_id_never_blocks_twice(self):
        tp = self.b.tmp / "transcript.jsonl"
        tp.write_text(json.dumps(user("vai")) + "\n" + json.dumps(assistant(EN)) + "\n", encoding="utf-8")
        rc, out, _ = self.b.hook("journal-checkpoint.py", {
            "hook_event_name": "Stop", "stop_hook_active": True,
            "cwd": str(self.b.root), "transcript_path": str(tp)}, NOW)
        self.assertIsNone(out)

    def test_italian_turn_passes(self):
        rc, out, _ = self.b.stop([user("riprendi"), assistant(IT)])
        self.assertIsNone(out)

    def test_english_narration_between_tool_calls_is_caught(self):
        rc, out, _ = self.b.stop([user("vai"), assistant("Ora controllo il log.", tool=True), tool_result(),
                                  assistant("Now I write the tests first, then the code for the hook.",
                                            tool=True), tool_result(), assistant(IT)])
        self.assertEqual(out["decision"], "block")
        self.assertIn("Now I write", out["reason"])

    def test_only_the_current_turn_counts(self):
        rc, out, _ = self.b.stop([user("vai"), assistant(EN), user("scrivi in italiano"), assistant(IT)])
        self.assertIsNone(out)

    def test_code_paths_and_commands_do_not_count(self):
        text = ("Ho aggiornato il file. Comando:\n\n```sh\npython3 the_script.py --add-status "
                "# this is the step that adds the columns\n```\n\nPercorso `the/path/to/the/file.md`.")
        rc, out, _ = self.b.stop([user("vai"), assistant(text)])
        self.assertIsNone(out)

    def test_off_without_the_config_key(self):
        self.b.set_language(None)
        rc, out, _ = self.b.stop([user("go"), assistant(EN)])
        self.assertIsNone(out)

    def test_missing_or_broken_transcript_never_blocks(self):
        rc, out, _ = self.b.hook("journal-checkpoint.py", {
            "session_id": "sess-L", "hook_event_name": "Stop", "cwd": str(self.b.root),
            "transcript_path": str(self.b.tmp / "nope.jsonl")}, NOW)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        (self.b.tmp / "bad.jsonl").write_text("{not json\n", encoding="utf-8")
        rc, out, _ = self.b.hook("journal-checkpoint.py", {
            "session_id": "sess-L", "hook_event_name": "Stop", "cwd": str(self.b.root),
            "transcript_path": str(self.b.tmp / "bad.jsonl")}, NOW)
        self.assertIsNone(out)

    # --- added by the mutation audit ---

    def markers(self):
        return list(self.b.root.rglob("lang-sess-L.flag"))

    def test_chain_ends_with_exit_zero_and_consumes_the_marker(self):
        turn = [user("vai"), assistant(IT), user("Stop hook feedback: x"), assistant(EN)]
        rc, out, _ = self.b.stop(turn, active=True)
        self.assertEqual((rc, out["decision"]), (0, "block"))
        self.assertEqual(len(self.markers()), 1)
        rc, out, _ = self.b.stop(turn, active=True)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        self.assertEqual(self.markers(), [])

    def test_marker_is_private_to_the_owner(self):
        rc, out, _ = self.b.stop([user("riprendi"), assistant(EN)])
        self.assertEqual(out["decision"], "block")
        (marker,) = self.markers()
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)

    def test_stale_marker_is_cleared_by_the_next_normal_turn(self):
        # a block whose follow-up Stop never came must not silence a later chain
        rc, out, _ = self.b.stop([user("riprendi"), assistant(EN)])
        self.assertEqual(out["decision"], "block")
        rc, out, _ = self.b.stop([user("ok"), assistant(IT)], active=False)
        self.assertIsNone(out)
        self.assertEqual(self.markers(), [])
        turn = [user("vai"), assistant(IT), user("Stop hook feedback: x"), assistant(EN)]
        rc, out, _ = self.b.stop(turn, active=True)
        self.assertEqual(out["decision"], "block")

    def test_clean_chain_turn_exits_zero(self):
        rc, out, _ = self.b.stop([user("vai"), assistant(IT), user("Stop hook feedback: x"), assistant(IT)],
                                 active=True)
        self.assertEqual(rc, 0)
        self.assertIsNone(out)

    def test_no_session_id_normal_turn_is_still_checked(self):
        tp = self.b.tmp / "transcript.jsonl"
        tp.write_text(json.dumps(user("vai")) + "\n" + json.dumps(assistant(EN)) + "\n", encoding="utf-8")
        rc, out, _ = self.b.hook("journal-checkpoint.py", {
            "hook_event_name": "Stop", "stop_hook_active": False,
            "cwd": str(self.b.root), "transcript_path": str(tp)}, NOW)
        self.assertEqual(rc, 0)
        self.assertEqual(out["decision"], "block")


class TestClassifier(unittest.TestCase):
    def test_short_lines_are_not_judged(self):
        self.assertEqual(rl.english_blocks(["Done.", "OK", "Fatto."]), [])

    def test_italian_with_english_terms_passes(self):
        self.assertEqual(rl.english_blocks([
            "Ho fatto il commit e il push su GitHub; la code review ha trovato due finding, "
            "il workflow è a posto e il test della pull request passa."]), [])

    def test_plain_english_is_caught(self):
        self.assertEqual(len(rl.english_blocks([EN])), 1)


if __name__ == "__main__":
    unittest.main()
