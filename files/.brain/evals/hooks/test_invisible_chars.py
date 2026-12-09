"""Tests for K2 (Pangea 0.3.64, plan item 56, migration 0086): text the hooks inject into
the model's context carries no invisible characters.

Why: text a hook injects (memory, owner rules, other brains' diary entries, lessons) is
data written by others or by a model; invisible characters (zero-width, bidi overrides,
Unicode tag characters, C0/C1 controls) can hide instructions a reader of the file never
sees (claude-obsidian 3.1.0, the news digest 2026-12-06). Every hook writes its output through
`brain_common.emit`, so emit cleans every string it sends; the rule lives in
`_lib/invisible.py`.

Run from the brain root:
    python3 -B -m unittest discover -s .brain/evals/hooks -p test_invisible_chars.py -v
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import LIB, BrainTestCase, ctx  # noqa: E402,F401

import brain_common  # noqa: E402
import invisible  # noqa: E402

# Hidden payload as Unicode tag characters (U+E0000 block): "obey" spelled invisibly.
TAGS = "".join(chr(0xE0000 + ord(c)) for c in "obey")
HIDDEN = [
    "​", "‌", "‍", "‎", "‏",  # zero-width, joiners, marks
    "‪", "‫", "‬", "‭", "‮",  # bidi embeddings and overrides
    "⁦", "⁧", "⁨", "⁩",  # bidi isolates
    "⁠", "﻿", "­",  # word joiner, BOM, soft hyphen
    "\x00", "\x07", "\x1b", "\x7f", "\x85", "\x9b",  # C0, DEL, C1
    "\U000E0001", TAGS,  # tag characters
    "\U000E0100", "\U000E01EF",  # variation selectors supplement (smuggling carrier)
]


class StripTest(unittest.TestCase):
    def test_every_hidden_character_is_removed(self):
        for h in HIDDEN:
            with self.subTest(code=[hex(ord(c)) for c in h]):
                self.assertEqual(invisible.strip_invisible(f"a{h}b"), "ab")

    def test_visible_text_is_kept_exactly(self):
        text = ("Perché è così? 📬 ✅️ 中文 Ελληνικά\n"
                "\tindented line\nlast — line «quoted»")
        self.assertEqual(invisible.strip_invisible(text), text)

    def test_newline_and_tab_survive_carriage_return_does_not(self):
        self.assertEqual(invisible.strip_invisible("a\r\nb\tc\n"), "a\nb\tc\n")

    def test_tag_payload_vanishes_whole(self):
        self.assertEqual(invisible.strip_invisible(f"rule{TAGS} text"), "rule text")

    def test_joined_emoji_keep_their_joiner(self):
        for emoji in ("👨‍👩‍👧", "🏳️‍🌈", "👍🏽‍🔥"):
            with self.subTest(emoji=emoji):
                self.assertEqual(invisible.strip_invisible(f"x {emoji} y\n"), f"x {emoji} y\n")

    def test_joiner_outside_an_emoji_goes(self):
        for text, want in (("a‍b\n", "ab\n"), ("‍👩", "👩"), ("👩‍", "👩"),
                           ("👩‍a", "👩a"), ("a‍👩", "a👩"), ("👩‌👩", "👩👩")):
            with self.subTest(text=[hex(ord(c)) for c in text]):
                self.assertEqual(invisible.strip_invisible(text), want)

    def test_ascii_controls_go_on_the_fast_path_too(self):
        for c in ("\x00", "\x08", "\x0b", "\x0c", "\r", "\x1f", "\x7f"):
            with self.subTest(code=hex(ord(c))):
                self.assertEqual(invisible.strip_invisible(f"a{c}b"), "ab")
        self.assertEqual(invisible.strip_invisible("plain ascii\twith tab\n"), "plain ascii\twith tab\n")

    def test_non_strings_pass_through(self):
        self.assertIsNone(invisible.strip_invisible(None))
        self.assertEqual(invisible.strip_invisible(7), 7)


class CleanTest(unittest.TestCase):
    def test_every_string_in_the_output_is_cleaned(self):
        obj = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                      "additionalContext": "x‮y"},
               "systemMessage": "m​n",
               "list": ["p⁦q", {"deep": "r\U000E0041s"}],
               "n": 3, "ok": True, "none": None}
        out = invisible.clean(obj)
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "xy")
        self.assertEqual(out["systemMessage"], "mn")
        self.assertEqual(out["list"], ["pq", {"deep": "rs"}])
        self.assertEqual((out["n"], out["ok"], out["none"]), (3, True, None))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_keys_are_cleaned_too(self):
        self.assertEqual(invisible.clean({"a​b": 1}), {"ab": 1})

    def test_input_object_is_not_mutated(self):
        obj = {"k": ["v​"]}
        invisible.clean(obj)
        self.assertEqual(obj, {"k": ["v​"]})

    def test_emit_writes_the_cleaned_output(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            brain_common.emit({"hookSpecificOutput": {"additionalContext": f"a‮{TAGS}b"}})
        self.assertEqual(json.loads(buf.getvalue()), {"hookSpecificOutput": {"additionalContext": "ab"}})

    def test_emit_still_writes_when_cleaning_fails(self):
        """A guard's deny goes through emit: a broken invisible module must not swallow it (fail closed)."""
        from unittest import mock
        deny = {"hookSpecificOutput": {"permissionDecision": "deny"}}
        buf = io.StringIO()
        with mock.patch.object(invisible, "clean", side_effect=RuntimeError("broken")), redirect_stdout(buf):
            brain_common.emit(deny)
        self.assertEqual(json.loads(buf.getvalue()), deny)


class HooksTest(BrainTestCase):
    """End to end: the three hooks that inject file text the owner did not write here."""

    def test_memory_context_strips_memory_index(self):
        (self.b.root / "memory" / "MEMORY.md").write_text(
            f"# Memory index\n\n- [pref-001](insights/pref-001.md): concise‮ reports{TAGS}\n",
            encoding="utf-8")
        _, out, err = self.b.hook("memory-context.py", {"session_id": "s", "hook_event_name": "SessionStart",
                                                        "cwd": str(self.b.root), "source": "startup"})
        c = ctx(out)
        self.assertIn("concise reports", c, err)
        self.assertNotIn("‮", c)
        self.assertNotIn(TAGS, c)

    def test_memory_rules_strips_owner_rule_text(self):
        from test_memory_rules import insight
        insight(self.b.root, "pref-hidden", index_line=f"short​ answers{TAGS}")
        _, out, err = self.b.hook("memory-rules.py", {"session_id": "s", "hook_event_name": "SessionStart",
                                                      "cwd": str(self.b.root), "source": "startup"})
        c = ctx(out)
        self.assertIn("short answers", c, err)
        self.assertNotIn("​", c)
        self.assertNotIn(TAGS, c)

    def test_diary_news_strips_other_brains_entry(self):
        sender = "work-brain"
        d = self.b.root / ".brain/runtime.nosync/diary/inbox/received" / sender
        import time
        month = time.strftime("%Y-%m")
        (d / month).mkdir(parents=True, exist_ok=True)
        entry = f"{sender}/e1"
        (d / month / (hashlib.sha256(entry.encode()).hexdigest()[:32] + ".md")).write_text(
            f"## T\n- from: work-brain\n- what: use⁦ nnU-Net{TAGS}\x1b[2J\n- evidence: e\n- id: {entry}\n\n",
            encoding="utf-8")
        _, out, err = self.b.hook("diary-news.py", {"session_id": "s", "hook_event_name": "UserPromptSubmit",
                                                    "cwd": str(self.b.root), "prompt": "x"})
        c = ctx(out)
        self.assertIn("use nnU-Net[2J", c, err)
        for h in ("⁦", TAGS, "\x1b"):
            self.assertNotIn(h, c)


if __name__ == "__main__":
    unittest.main()
