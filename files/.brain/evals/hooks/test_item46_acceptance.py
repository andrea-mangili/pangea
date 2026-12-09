"""Acceptance tests for plan item 46 (Anamnema memory ideas), written from the spec alone.

Spec: projects/brain-system/init-prompt-v0/proposals/item-46-anamnema-memory-spec.md
Task id: item-46-anamnema-memory.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_item46_acceptance.py

Every class is self-contained (the lock hashes one class at a time). Synthetic data only,
temp brains built with test_hooks.Brain, no network.
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import random
import re
import shutil
import string
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


class CaptureFailureAndTurnTests(unittest.TestCase):
    """Spec A1-A3: PostToolUseFailure and Stop entries, capture.py, settings."""

    SRC = Path(__file__).resolve().parents[3]
    KEY = "sk-ant-" + "a" * 30
    MARK = "[redacted:anthropic-key]"
    GONE = object()

    def setUp(self):
        lib = str(self.SRC / ".claude" / "hooks" / "_lib")
        if lib not in sys.path:
            sys.path.insert(0, lib)
        import observations
        self.obs = observations
        self.root = Path(tempfile.mkdtemp(prefix="acc46-a-")).resolve()
        self.brain = None

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)
        if self.brain is not None:
            self.brain.cleanup()

    def _brain(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_hooks
        self.brain = test_hooks.Brain()
        return self.brain

    def failure(self, tool="Bash", **kw):
        ev = {"hook_event_name": "PostToolUseFailure", "tool_name": tool,
              "tool_input": {"command": "ls /nonexistent"}, "error": "boom"}
        for k, v in kw.items():
            if v is self.GONE:
                ev.pop(k, None)
            else:
                ev[k] = v
        return self.obs.entry_for(self.root, ev)

    def stop(self, message):
        ev = {"hook_event_name": "Stop"}
        if message is not self.GONE:
            ev["last_assistant_message"] = message
        return self.obs.entry_for(self.root, ev)

    def pending(self, session):
        f = self.brain.root / ".brain" / "runtime.nosync" / "observations" / "pending" / f"{session}.jsonl"
        if not f.is_file():
            return None
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]

    def commands(self, event):
        data = json.loads((self.SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        out = []
        for group in (data.get("hooks") or {}).get(event, []):
            for h in group.get("hooks", []):
                out.append((group.get("matcher"), h.get("command", "")))
        return out

    # --- A1 ---------------------------------------------------------------------------------

    def test_failure_bash_entry_is_exact(self):
        self.assertEqual(self.failure(), {"kind": "tool", "tool": "Bash", "command": "ls /nonexistent",
                                          "failed": True, "error": "boom"})

    def test_failure_has_the_fields_of_posttooluse_for_each_tool(self):
        r = str(self.root)
        cases = [("Write", {"file_path": r + "/wiki/a.md"}), ("Edit", {"file_path": "/elsewhere/x.md"}),
                 ("MultiEdit", {"file_path": r + "/m.md"}), ("NotebookEdit", {"notebook_path": r + "/n.ipynb"}),
                 ("Read", {"file_path": r + "/r.md"}), ("Bash", {"command": "echo " + self.KEY}),
                 ("Skill", {"skill": "llm-wiki"}), ("WebFetch", {"url": "https://example.invalid/x"}),
                 ("WebSearch", {"query": "synthetic query"}), ("Agent", {"description": "synthetic task"}),
                 ("Glob", {"pattern": "*.md"})]
        for tool, ti in cases:
            with self.subTest(tool=tool):
                ok = self.obs.entry_for(self.root, {"hook_event_name": "PostToolUse", "tool_name": tool,
                                                    "tool_input": ti})
                bad = self.failure(tool, tool_input=ti, error="E1")
                self.assertNotIn("failed", ok)
                self.assertEqual(bad, {**ok, "failed": True, "error": "E1"})

    def test_failure_error_is_stripped(self):
        self.assertEqual(self.failure(error="  \n boom happened \n\t")["error"], "boom happened")

    def test_failure_error_is_redacted(self):
        got = self.failure(error=f"failed with {self.KEY} here")["error"]
        self.assertEqual(got, f"failed with {self.MARK} here")

    def test_failure_error_keeps_its_last_300_characters(self):
        rnd = random.Random(46)
        for n in (1, 299, 300, 301, 302, 450, 2000):
            err = "".join(rnd.choice(string.ascii_letters) for _ in range(n))
            with self.subTest(n=n):
                self.assertEqual(self.failure(error=err)["error"], err[-300:])

    def test_failure_error_is_redacted_before_it_is_cut(self):
        # a separator on both sides of the key: the key pattern starts with a word boundary
        raws = ["Z" * 289 + " " + self.KEY, self.KEY + " " + "Z" * 289,
                "Z" * 100 + " " + self.KEY + " " + "Z" * 100]
        for raw in raws:
            with self.subTest(raw=raw[:12]):
                self.assertEqual(self.failure(error=raw)["error"], raw.replace(self.KEY, self.MARK)[-300:])

    def test_failure_does_not_apply_the_stderr_rule(self):
        resp = {"stderr": "STDERR-TEXT-SHOULD-NOT-APPEAR"}
        self.assertEqual(self.failure(error=self.GONE, tool_response=resp)["error"], "unknown failure")
        self.assertEqual(self.failure(error="E2", tool_response=resp)["error"], "E2")

    def test_failure_error_missing_blank_or_not_text_is_unknown_failure(self):
        for bad in (self.GONE, None, "", "   ", "\n\t ", 0, 5, ["x"], {"a": 1}, True):
            with self.subTest(error=repr(bad) if bad is not self.GONE else "missing"):
                self.assertEqual(self.failure(error=bad)["error"], "unknown failure")

    def test_interrupt_gives_error_interrupted(self):
        self.assertEqual(self.failure(is_interrupt=True)["error"], "interrupted")
        self.assertEqual(self.failure(is_interrupt=True, error=self.GONE)["error"], "interrupted")
        self.assertEqual(self.failure(is_interrupt=False)["error"], "boom")

    def test_failure_tool_input_missing_or_not_a_dict_is_empty(self):
        for tool in ("Bash", "Write", "Skill", "WebFetch"):
            ok = self.obs.entry_for(self.root, {"hook_event_name": "PostToolUse", "tool_name": tool,
                                                "tool_input": {}})
            for bad in (self.GONE, None, "text", ["a"], 5):
                with self.subTest(tool=tool, tool_input=repr(bad) if bad is not self.GONE else "missing"):
                    got = self.failure(tool, tool_input=bad, error="E3")
                    self.assertEqual(got, {**ok, "failed": True, "error": "E3"})

    def test_posttooluse_stderr_rule_and_shape_are_kept(self):
        got = self.obs.entry_for(self.root, {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                                             "tool_input": {"command": "x"},
                                             "tool_response": {"stderr": "Traceback: boom"}})
        self.assertEqual(got, {"kind": "tool", "tool": "Bash", "command": "x", "error": "Traceback: boom"})

    # --- A2 ---------------------------------------------------------------------------------

    def test_stop_with_message_is_a_turn_entry(self):
        self.assertEqual(self.stop("All done. Shall I commit?"), {"kind": "turn", "tail": "All done. Shall I commit?"})

    def test_turn_tail_cut_boundary_at_300(self):
        rnd = random.Random(47)
        for n in (1, 299, 300):
            msg = "".join(rnd.choice(string.ascii_letters) for _ in range(n))
            with self.subTest(n=n):
                self.assertEqual(self.stop(msg), {"kind": "turn", "tail": msg})
        for n in (301, 302, 1000):
            msg = "".join(rnd.choice(string.ascii_letters) for _ in range(n))
            with self.subTest(n=n):
                tail = self.stop(msg)["tail"]
                self.assertEqual(tail, "…" + msg[-300:])
                self.assertEqual(len(tail), 301)

    def test_turn_message_is_stripped_before_it_is_measured(self):
        msg = "  \n" + "x" * 300 + " \n\t"
        self.assertEqual(self.stop(msg), {"kind": "turn", "tail": "x" * 300})

    def test_turn_is_redacted_whole_before_the_cut(self):
        key, mark = self.KEY, self.MARK
        # raw 307 characters, redacted 294: no cut at all
        self.assertEqual(self.stop("Q" * 269 + " " + key), {"kind": "turn", "tail": "Q" * 269 + " " + mark})
        for raw in ("Q" * 289 + " " + key, key + " " + "Q" * 289):
            with self.subTest(raw=raw[:8]):
                self.assertEqual(self.stop(raw)["tail"], "…" + raw.replace(key, mark)[-300:])

    def test_turn_tail_keeps_its_inner_newlines_in_the_log(self):
        # answer to Q8: newlines stay in the log; only the renderers turn them into spaces
        self.assertEqual(self.stop("First line.\nSecond line?"), {"kind": "turn", "tail": "First line.\nSecond line?"})
        long_msg = "A" * 200 + "\nmiddle\n" + "B" * 200
        self.assertEqual(self.stop(long_msg)["tail"], "…" + long_msg[-300:])
        self.assertIn("\n", self.stop(long_msg)["tail"])

    def test_capture_hook_writes_the_inner_newlines_of_a_turn_to_the_log(self):
        b = self._brain()
        rc, out, err = b.hook("capture.py", {"session_id": "sess-NL", "hook_event_name": "Stop",
                                             "last_assistant_message": "Shall I go on?\nOr stop here?"})
        self.assertEqual(rc, 0, err)
        (line,) = self.pending("sess-NL")
        self.assertEqual(line["tail"], "Shall I go on?\nOr stop here?")

    def test_turn_without_usable_message_records_nothing(self):
        for bad in (self.GONE, None, "", "  \n\t", 5, ["a"], {"x": 1}, True):
            with self.subTest(message=repr(bad) if bad is not self.GONE else "missing"):
                self.assertIsNone(self.stop(bad))
        # positive pair: a usable message does give a turn entry
        self.assertEqual(self.stop("a real message"), {"kind": "turn", "tail": "a real message"})

    # --- A3 ---------------------------------------------------------------------------------

    def test_capture_hook_records_a_stop_turn_and_prints_nothing(self):
        b = self._brain()
        rc, out, err = b.hook("capture.py", {"session_id": "sess-T", "hook_event_name": "Stop",
                                             "last_assistant_message": "All done. Shall I commit?"})
        self.assertEqual(rc, 0, err)
        self.assertIsNone(out)
        lines = self.pending("sess-T")
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]["kind"], lines[0]["tail"]), ("turn", "All done. Shall I commit?"))
        self.assertIn("at", lines[0])

    def test_capture_hook_records_a_tool_failure_and_prints_nothing(self):
        b = self._brain()
        rc, out, err = b.hook("capture.py", {"session_id": "sess-F", "hook_event_name": "PostToolUseFailure",
                                             "tool_name": "Bash", "tool_input": {"command": "ls /nonexistent"},
                                             "error": "No such file or directory"})
        self.assertEqual(rc, 0, err)
        self.assertIsNone(out)
        (line,) = self.pending("sess-F")
        self.assertEqual((line["kind"], line["tool"], line["command"], line["failed"], line["error"]),
                         ("tool", "Bash", "ls /nonexistent", True, "No such file or directory"))

    def test_capture_hook_stop_without_message_records_nothing(self):
        b = self._brain()
        for ev in ({"hook_event_name": "Stop"}, {"hook_event_name": "Stop", "last_assistant_message": "  "},
                   {"hook_event_name": "Stop", "last_assistant_message": 7}):
            rc, out, err = b.hook("capture.py", {"session_id": "sess-N", **ev})
            self.assertEqual(rc, 0, err)
            self.assertIsNone(out)
        self.assertIsNone(self.pending("sess-N"))
        # positive pair: a usable message in the same session is recorded
        rc, out, err = b.hook("capture.py", {"session_id": "sess-N", "hook_event_name": "Stop",
                                             "last_assistant_message": "A real closing message."})
        self.assertEqual(rc, 0, err)
        (line,) = self.pending("sess-N")
        self.assertEqual((line["kind"], line["tail"]), ("turn", "A real closing message."))

    def test_stop_and_failure_events_never_claim_or_offer(self):
        b = self._brain()
        for text in ("first ask", "second ask"):
            b.hook("capture.py", {"session_id": "sess-A", "hook_event_name": "UserPromptSubmit", "prompt": text})
        b.hook("capture.py", {"session_id": "sess-A", "hook_event_name": "SessionEnd", "reason": "exit"})
        for ev in ({"hook_event_name": "Stop", "last_assistant_message": "Done."},
                   {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash",
                    "tool_input": {"command": "x"}, "error": "boom"}):
            rc, out, err = b.hook("capture.py", {"session_id": "sess-B", **ev})
            self.assertEqual(rc, 0, err)
            self.assertIsNone(out)
        # positive pair: both events were recorded
        self.assertEqual([l["kind"] for l in self.pending("sess-B")], ["turn", "tool"])
        obs = b.root / ".brain" / "runtime.nosync" / "observations"
        self.assertTrue((obs / "pending" / "sess-A.jsonl").is_file())
        self.assertEqual(list((obs / "claimed").glob("*/*.jsonl")) if (obs / "claimed").is_dir() else [], [])

    def test_settings_register_capture_on_stop_and_on_failure(self):
        stop = [c for _, c in self.commands("Stop") if "capture.py" in c]
        self.assertTrue(stop, "capture.py is not registered on Stop")
        fail = [(m, c) for m, c in self.commands("PostToolUseFailure") if "capture.py" in c]
        self.assertTrue(fail, "capture.py is not registered on PostToolUseFailure")
        self.assertIn(fail[0][0], (None, "", "*"), "matcher must cover all tools")


class ShortPromptQuestionTests(unittest.TestCase):
    """Spec A4-A6: question_for, digest and render of a short prompt with its question."""

    SRC = Path(__file__).resolve().parents[3]
    AT = "2026-11-16T20:00:00+01:00"

    def setUp(self):
        lib = str(self.SRC / ".claude" / "hooks" / "_lib")
        scripts = self.SRC / ".claude" / "skills" / "brain-memory" / "scripts"
        for p in (lib, str(scripts)):
            if p not in sys.path:
                sys.path.insert(0, p)
        import observations
        self.obs = observations
        spec = importlib.util.spec_from_file_location("night_consolidate_acc46", scripts / "night_consolidate.py")
        self.nc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.nc)

    def P(self, text):
        return {"at": self.AT, "kind": "prompt", "text": text}

    def T(self, tail):
        return {"at": self.AT, "kind": "turn", "tail": tail}

    def X(self, **kw):
        return {"at": self.AT, "kind": "tool", "tool": "Bash", "command": "x", **kw}

    def letters(self, n, seed=1):
        rnd = random.Random(seed)
        return "".join(rnd.choice(string.ascii_letters) for _ in range(n))

    def digest_of(self, entries):
        d = Path(tempfile.mkdtemp(prefix="acc46-d-"))
        self.addCleanup(shutil.rmtree, d, True)
        f = d / "sess-D.jsonl"
        f.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n", encoding="utf-8")
        return self.obs.digest([f], 100000)

    def oracle(self, entries, i):
        if not (0 <= i < len(entries)):
            return None
        e = entries[i]
        if e.get("kind") != "prompt" or len(e["text"].strip()) > 60:
            return None
        for j in range(i - 1, -1, -1):
            k = entries[j].get("kind")
            if k == "prompt":
                return None
            if k == "turn":
                return entries[j]["tail"]
        return None

    # --- A4 ---------------------------------------------------------------------------------

    def test_question_is_the_tail_of_the_turn_before_a_short_prompt(self):
        self.assertEqual(self.obs.question_for([self.T("Delete it?"), self.P("yes")], 1), "Delete it?")

    def test_question_prompt_length_boundary_60_61(self):
        cases = [("y" * 60, True), ("y" * 61, False), ("  " + "y" * 60 + " \n", True),
                 ("  " + "y" * 61 + "  ", False), ("y", True)]
        for text, has in cases:
            with self.subTest(length=len(text.strip())):
                got = self.obs.question_for([self.T("Delete it?"), self.P(text)], 1)
                self.assertEqual(got, "Delete it?" if has else None)

    def test_question_returns_the_tail_unchanged(self):
        tail = "…" + self.letters(300)
        self.assertEqual(self.obs.question_for([self.T(tail), self.P("ok")], 1), tail)

    def test_question_takes_the_nearest_turn_and_skips_tool_entries(self):
        entries = [self.T("old question"), self.T("new question"), self.X(), self.X(error="boom"), self.P("ok")]
        self.assertEqual(self.obs.question_for(entries, 4), "new question")

    def test_question_none_when_a_prompt_lies_between(self):
        entries = [self.T("Delete it?"), self.P("first"), self.P("second")]
        self.assertEqual(self.obs.question_for(entries, 1), "Delete it?")
        self.assertIsNone(self.obs.question_for(entries, 2))

    def test_question_none_without_an_earlier_turn(self):
        self.assertIsNone(self.obs.question_for([self.P("yes")], 0))
        self.assertIsNone(self.obs.question_for([self.P("yes"), self.T("later question")], 0))

    def test_question_none_when_the_entry_is_not_a_prompt(self):
        entries = [self.T("q1"), self.X(), self.T("q2"), self.P("ok")]
        for i in (0, 1, 2):
            with self.subTest(i=i):
                self.assertIsNone(self.obs.question_for(entries, i))

    def test_question_none_when_index_out_of_range(self):
        entries = [self.T("q1"), self.P("ok")]
        for i in (2, 3, 50):
            with self.subTest(i=i):
                self.assertIsNone(self.obs.question_for(entries, i))
        self.assertIsNone(self.obs.question_for([], 0))

    def test_question_turn_without_a_string_tail_is_no_turn(self):
        for bad in ({"at": self.AT, "kind": "turn"}, {"at": self.AT, "kind": "turn", "tail": None},
                    {"at": self.AT, "kind": "turn", "tail": 5}, {"at": self.AT, "kind": "turn", "tail": ["x"]}):
            with self.subTest(turn=repr(bad)):
                self.assertIsNone(self.obs.question_for([bad, self.P("yes")], 1))

    def test_question_goes_on_past_a_turn_without_a_string_tail(self):
        # answer to Q7: such a turn is skipped and the search goes on to earlier entries
        bads = ({"at": self.AT, "kind": "turn"}, {"at": self.AT, "kind": "turn", "tail": None},
                {"at": self.AT, "kind": "turn", "tail": 5}, {"at": self.AT, "kind": "turn", "tail": ["x"]})
        for bad in bads:
            with self.subTest(turn=repr(bad)):
                self.assertEqual(self.obs.question_for([self.T("the real question"), bad, self.P("yes")], 2),
                                 "the real question")
                self.assertEqual(self.obs.question_for([self.T("the real question"), self.X(), bad, self.X(),
                                                        self.P("yes")], 4), "the real question")
                # still stopped by a prompt in between
                self.assertIsNone(self.obs.question_for([self.T("the real question"), self.P("first"), bad,
                                                         self.P("yes")], 3))

    def test_question_a_negative_index_is_out_of_range(self):
        entries = [self.T("a question"), self.P("yes")]
        for i in (-1, -2, -50):
            with self.subTest(i=i):
                self.assertIsNone(self.obs.question_for(entries, i))

    def test_question_a_prompt_without_a_text_gives_none(self):
        for bad in ({"at": self.AT, "kind": "prompt"}, {"at": self.AT, "kind": "prompt", "text": None},
                    {"at": self.AT, "kind": "prompt", "text": 5}, {"at": self.AT, "kind": "prompt", "text": ["y"]}):
            with self.subTest(prompt=repr(bad)):
                self.assertIsNone(self.obs.question_for([self.T("a question"), bad], 1))

    def test_question_rule_over_random_sequences(self):
        rnd = random.Random(46)
        for n in range(300):
            entries = []
            for k in range(rnd.randrange(1, 9)):
                kind = rnd.choice(["short", "long", "turn", "tool", "edge60", "edge61"])
                if kind == "turn":
                    entries.append(self.T(f"tail-{n}-{k}"))
                elif kind == "tool":
                    entries.append(self.X())
                else:
                    size = {"short": rnd.randrange(1, 40), "long": rnd.randrange(70, 120),
                            "edge60": 60, "edge61": 61}[kind]
                    pad = " " * rnd.randrange(0, 3)
                    entries.append(self.P(pad + "p" * size + pad))
            for i in range(len(entries) + 2):
                with self.subTest(n=n, i=i):
                    self.assertEqual(self.obs.question_for(entries, i), self.oracle(entries, i))

    # --- A5 ---------------------------------------------------------------------------------

    def test_digest_adds_answering_with_the_last_160_characters(self):
        for size in (1, 159, 160, 161, 300):
            tail = self.letters(size, seed=size)
            with self.subTest(size=size):
                lines = self.digest_of([self.T(tail), self.P("yes")]).splitlines()
                self.assertIn(f'- prompt: yes (answering: "{tail[-160:]}")', lines)

    def test_digest_prompt_length_boundary_60_61(self):
        tail = self.letters(100)
        p60, p61 = "y" * 60, "y" * 61
        self.assertIn(f'- prompt: {p60} (answering: "{tail}")', self.digest_of([self.T(tail), self.P(p60)]).splitlines())
        self.assertIn(f"- prompt: {p61}", self.digest_of([self.T(tail), self.P(p61)]).splitlines())

    def test_digest_other_prompt_lines_are_unchanged(self):
        long_text = "z" * 80
        lines = self.digest_of([self.P("yes"), self.T("a question"), self.P(long_text), self.P("second short")]).splitlines()
        self.assertIn("- prompt: yes", lines)
        self.assertIn(f"- prompt: {long_text}", lines)
        self.assertIn("- prompt: second short", lines)

    def test_digest_turn_entries_add_no_line(self):
        tail = "UNIQUE-TAIL-" + self.letters(30)
        lines = self.digest_of([self.T(tail), self.P("w" * 80)]).splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].startswith("### session"))
        self.assertEqual(lines[1], "- prompt: " + "w" * 80)
        # positive pair: the same turn reaches the output only as the question of a short prompt
        short = self.digest_of([self.T(tail), self.P("yes")]).splitlines()
        self.assertEqual(len(short), 2, short)
        self.assertEqual(short[1], f'- prompt: yes (answering: "{tail[-160:]}")')

    def nl_tail(self, n=200, at=(150, 180)):
        chars = list(self.letters(n, seed=n))
        for i in at:
            chars[i] = "\n"
        return "".join(chars)

    def test_digest_renders_newlines_of_the_tail_as_spaces(self):
        # answer to Q8
        short = "Delete it?\nOr keep it?"
        lines = self.digest_of([self.T(short), self.P("yes")]).splitlines()
        self.assertIn('- prompt: yes (answering: "Delete it? Or keep it?")', lines)
        long_tail = self.nl_tail()
        lines = self.digest_of([self.T(long_tail), self.P("yes")]).splitlines()
        self.assertIn(f'- prompt: yes (answering: "{long_tail[-160:].replace(chr(10), " ")}")', lines)

    def test_digest_header_covers_every_entry_turns_included(self):
        # answer to Q9
        t = lambda m: f"2026-11-16T{m}+01:00"
        entries = [{"at": t("20:10:00"), "kind": "prompt", "text": "a middle prompt text"},
                   {"at": t("20:30:00"), "kind": "turn", "tail": "the last thing said"},
                   {"at": t("19:00:00"), "kind": "turn", "tail": "the first thing said"}]
        first = self.digest_of(entries).splitlines()[0]
        self.assertEqual(first, f"### session sess-D ({t('19:00:00')} → {t('20:30:00')})")

    # --- A6 ---------------------------------------------------------------------------------

    def test_render_renders_newlines_of_the_tail_as_spaces(self):
        # answer to Q8: the whole tail, newlines as spaces
        lines = self.nc.render("sess-R", [self.T("Delete it?\nOr keep it?"), self.P("yes")]).splitlines()
        self.assertIn('- prompt: yes (answering: "Delete it? Or keep it?")', lines)
        long_tail = self.nl_tail(300, at=(10, 150, 299 - 5))
        lines = self.nc.render("sess-R", [self.T(long_tail), self.P("yes")]).splitlines()
        self.assertIn(f'- prompt: yes (answering: "{long_tail.replace(chr(10), " ")}")', lines)

    def test_render_header_covers_every_entry_turns_included(self):
        # answer to Q9
        t = lambda m: f"2026-11-16T{m}+01:00"
        entries = [{"at": t("20:10:00"), "kind": "prompt", "text": "a middle prompt text"},
                   {"at": t("20:30:00"), "kind": "turn", "tail": "the last thing said"},
                   {"at": t("19:00:00"), "kind": "turn", "tail": "the first thing said"}]
        first = self.nc.render("sess-R", entries).splitlines()[0]
        self.assertEqual(first, f"### session sess-R ({t('19:00:00')} to {t('20:30:00')})")

    def test_render_adds_answering_with_the_whole_tail(self):
        tail = self.letters(300)
        lines = self.nc.render("sess-R", [self.T(tail), self.P("yes")]).splitlines()
        self.assertIn(f'- prompt: yes (answering: "{tail}")', lines)

    def test_render_prompt_length_boundary_60_61(self):
        p60, p61 = "y" * 60, "y" * 61
        got60 = self.nc.render("sess-R", [self.T("a question"), self.P(p60)]).splitlines()
        got61 = self.nc.render("sess-R", [self.T("a question"), self.P(p61)]).splitlines()
        self.assertIn(f'- prompt: {p60} (answering: "a question")', got60)
        self.assertIn(f"- prompt: {p61}", got61)

    def test_render_looks_up_the_question_only_in_the_entries_passed(self):
        full = [self.T("a question"), self.P("yes")]
        self.assertIn("- prompt: yes", self.nc.render("sess-R", full[1:], continued=True).splitlines())
        between = [self.T("a question"), self.P("first one"), self.P("yes")]
        lines = self.nc.render("sess-R", between).splitlines()
        self.assertIn('- prompt: first one (answering: "a question")', lines)
        self.assertIn("- prompt: yes", lines)

    def test_render_failed_tool_entry_keeps_its_error_line(self):
        entry = self.X(failed=True, error="boom\nsecond line")
        self.assertIn("- error: boom second line", self.nc.render("sess-R", [self.P("go on"), entry]).splitlines())

    def test_render_turn_entries_add_no_line(self):
        tail = "UNIQUE-TAIL-" + self.letters(30)
        lines = self.nc.render("sess-R", [self.T(tail), self.P("w" * 80)]).splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(lines[1], "- prompt: " + "w" * 80)
        # positive pair: the same turn reaches the output only as the question of a short prompt
        short = self.nc.render("sess-R", [self.T(tail), self.P("yes")]).splitlines()
        self.assertEqual(len(short), 2, short)
        self.assertEqual(short[1], f'- prompt: yes (answering: "{tail}")')

    def test_evidence_text_never_holds_a_tail(self):
        text = self.nc.evidence_text([self.T("UNIQUE-TAIL-WORDS here"), self.P("owner prompt text"),
                                      self.X(error="error text here")])
        self.assertNotIn("UNIQUE-TAIL-WORDS", text)
        self.assertIn("owner prompt text", text)
        self.assertIn("error text here", text)


class NightRecordPointerTests(unittest.TestCase):
    """Spec B1-B2 (record pointer written by the night job) and A6 end to end."""

    SRC = Path(__file__).resolve().parents[3]
    S1, SH1 = "sess0001-aaaa-bbbb", "sess0001"
    S2, SH2 = "sess0002-cccc-dddd", "sess0002"
    NOW = "2026-11-17T03:30:00+01:00"
    QUOTE = "ingest the anthropic memory page"
    FAKE = '''#!@PY@
import json, os, sys
args = sys.argv[1:]
stdin = sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "stdin": stdin}) + "\\n")
if "--json-schema" not in args:
    print(json.dumps({"type": "result", "is_error": False, "result": "ok", "total_cost_usd": 0.001}))
    sys.exit(0)
ops = json.loads(open(os.environ["FAKE_OPS"], encoding="utf-8").read())
print(json.dumps({"type": "result", "is_error": False, "result": "", "structured_output": ops,
                  "total_cost_usd": 0.12}))
'''

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_hooks
        self.b = test_hooks.Brain()
        root = self.b.root
        rel = ".claude/skills/brain-memory/scripts/"
        (root / rel).mkdir(parents=True, exist_ok=True)
        for n in ("night_consolidate.py", "memory_lint.py"):
            shutil.copy2(self.SRC / rel / n, root / rel / n)
        sk = root / ".claude" / "skills" / "llm-wiki"
        sk.mkdir(parents=True, exist_ok=True)
        (sk / "SKILL.md").write_text("---\nname: llm-wiki\ndescription: the llm-wiki skill\n---\n\n# llm-wiki\n",
                                     encoding="utf-8")
        (root / "projects" / "proj1").mkdir(parents=True, exist_ok=True)
        (root / "projects" / "proj1" / "README.md").write_text("# proj1\n", encoding="utf-8")
        (root / "memory" / "insights" / "pref-001.md").write_text(
            "---\nid: pref-001\ntype: preference\nstatus: confirmed\ntrust: user-said\n---\n\n"
            "# Prefers concise reports\n\nprefers concise reports\n", encoding="utf-8")
        self.work = Path(tempfile.mkdtemp(prefix="acc46-night-"))
        self.fake = self.work / "claude"
        self.fake.write_text(self.FAKE.replace("@PY@", sys.executable), encoding="utf-8")
        self.fake.chmod(0o755)
        self.log = self.work / "calls.jsonl"
        self.ops_file = self.work / "ops.json"

    def tearDown(self):
        self.b.cleanup()
        shutil.rmtree(self.work, ignore_errors=True)

    # helpers
    def at(self, n):
        return "2026-11-16T20:%02d:00+01:00" % n

    def p(self, n, text):
        return {"at": self.at(n), "kind": "prompt", "text": text}

    def e(self, n, text):
        return {"at": self.at(n), "kind": "tool", "tool": "Bash", "command": "run it", "error": text}

    def end(self, n):
        return {"at": self.at(n), "kind": "end", "reason": "exit"}

    def session(self, sid, rows):
        d = self.b.root / ".brain" / "runtime.nosync" / "observations" / "pending"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{sid}.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        t = time.time() - 3600
        os.utime(f, (t, t))

    def op(self, sid, quote, target="memory", lesson="{{OWNER}} wants the shadow report read before going live.",
           kind="add", **kw):
        o = {"op": kind, "target": target, "lesson": lesson, "evidence": {"session": sid, "quote": quote},
             "why": "seen in the session"}
        o.update(kw)
        return o

    def set_night(self, mode):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        start = t.index("\n", t.index("```json")) + 1
        end = t.index("```", start)
        cfg = json.loads(t[start:end])
        cfg["night"] = {"mode": mode}
        c.write_text(t[:start] + json.dumps(cfg, indent=2) + "\n" + t[end:], encoding="utf-8")

    def run_night(self, ops, mode="live"):
        self.set_night(mode)
        self.ops_file.write_text(json.dumps({"operations": ops, "signal": "enough to learn from"}), encoding="utf-8")
        env = dict(os.environ)
        env.update({"BRAIN_TEST_NOW": self.NOW, "FAKE_LOG": str(self.log), "FAKE_OPS": str(self.ops_file)})
        env.pop("CLAUDE_PROJECT_DIR", None)
        env.pop("BRAIN_UNATTENDED", None)
        script = self.b.root / ".claude/skills/brain-memory/scripts/night_consolidate.py"
        p = subprocess.run([sys.executable, str(script), "run", "--root", str(self.b.root), "--claude",
                            str(self.fake), "--force"], capture_output=True, text=True, env=env, timeout=90)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return json.loads(p.stdout)

    def insight(self):
        files = sorted((self.b.root / "memory" / "insights").glob("learning-night-*.md"))
        self.assertEqual(len(files), 1, files)
        return files[0].read_text(encoding="utf-8")

    def frontmatter(self, text):
        return text.split("\n---\n", 1)[0].splitlines()

    def evidence_lines(self, text):
        return [l for l in text.splitlines() if l.startswith("- Evidence, session ")]

    def night_file(self, name):
        return (self.b.root / ".brain" / "runtime.nosync" / "night" / name).read_text(encoding="utf-8")

    def two_prompts(self, first, second, n=0):
        return [self.p(n, first), self.p(n + 1, second)]

    # --- B1 + B2 insight ----------------------------------------------------------------------

    def test_insight_record_is_session_at_of_the_first_matching_prompt(self):
        q = self.QUOTE
        self.session(self.S1, [self.p(0, "please open the ingest page"), self.p(1, "Now " + q + " today"),
                               self.p(2, "again " + q + " please"), self.end(3)])
        out = self.run_night([self.op(self.S1, q)])
        self.assertEqual(out["applied"], 1)
        rec = f"{self.S1}@{self.at(1)}"
        text = self.insight()
        self.assertIn(f"source_record: {rec}", self.frontmatter(text))
        (ev,) = self.evidence_lines(text)
        self.assertTrue(ev.startswith(f"- Evidence, session {self.SH1}:"), ev)
        self.assertTrue(ev.endswith(f" (record {rec})"), ev)

    def test_first_entry_is_taken_in_time_order_not_file_order(self):
        q = self.QUOTE
        self.session(self.S1, [self.end(9), self.p(5, "late " + q + " late"), self.p(1, "early " + q + " early"),
                               self.p(0, "an opening prompt text")])
        self.run_night([self.op(self.S1, q)])
        self.assertIn(f"source_record: {self.S1}@{self.at(1)}", self.frontmatter(self.insight()))

    def test_error_entry_counts_when_it_comes_before_the_prompts(self):
        q = "fixture exploded at step two"
        self.session(self.S1, [self.p(0, "first prompt text"), self.e(1, "Traceback: the " + q),
                               self.p(2, "the " + q + " again"), self.p(3, "third prompt"), self.end(4)])
        self.run_night([self.op(self.S1, q)])
        self.assertIn(f"source_record: {self.S1}@{self.at(1)}", self.frontmatter(self.insight()))

    def test_tool_entry_without_an_error_never_gives_the_record(self):
        q = self.QUOTE
        quiet = {"at": self.at(1), "kind": "tool", "tool": "Bash", "command": "echo " + q}
        self.session(self.S1, [self.p(0, "an opening prompt text"), quiet, self.p(2, "now " + q + " please"),
                               self.end(3)])
        self.run_night([self.op(self.S1, q)])
        self.assertIn(f"source_record: {self.S1}@{self.at(2)}", self.frontmatter(self.insight()))

    def test_quote_only_in_an_error_gives_that_entries_time(self):
        q = "disk quota exceeded on the volume"
        self.session(self.S1, [self.p(0, "an opening prompt text"), self.p(1, "another prompt text"),
                               self.e(4, "write failed: " + q), self.end(5)])
        self.run_night([self.op(self.S1, q)])
        self.assertIn(f"source_record: {self.S1}@{self.at(4)}", self.frontmatter(self.insight()))

    def test_quote_across_two_entries_gives_the_bare_session_id(self):
        q = "approve the design and then the code"
        self.session(self.S1, [self.p(1, "approve the design"), self.p(2, "and then the code"), self.end(3)])
        out = self.run_night([self.op(self.S1, q)])
        self.assertEqual(out["applied"], 1)
        text = self.insight()
        self.assertIn(f"source_record: {self.S1}", self.frontmatter(text))
        (ev,) = self.evidence_lines(text)
        self.assertTrue(ev.endswith(f" (record {self.S1})"), ev)

    def test_match_uses_normalised_text(self):
        self.session(self.S1, [self.p(0, "an opening prompt text"),
                               self.p(3, "Please  INGEST the Anthropic\nmemory page now"), self.end(4)])
        self.run_night([self.op(self.S1, "ingest the anthropic memory page")])
        self.assertIn(f"source_record: {self.S1}@{self.at(3)}", self.frontmatter(self.insight()))

    def test_learning_writes_a_record_for_each_session(self):
        q1, q2 = "approve the design and then the code", "keep the report short and plain"
        self.session(self.S1, [self.p(0, "opening text one"), self.p(2, "please " + q1 + " now"), self.end(3)])
        self.session(self.S2, [self.p(0, "opening text two"), self.p(1, "yes " + q2 + " thanks"), self.end(3)])
        op = self.op(self.S1, q1, kind="learning", lesson="{{OWNER}} approves a design first, then code.",
                     evidence2={"session": self.S2, "quote": q2})
        out = self.run_night([op])
        self.assertEqual(out["applied"], 1)
        text = self.insight()
        r1, r2 = f"{self.S1}@{self.at(2)}", f"{self.S2}@{self.at(1)}"
        fm = self.frontmatter(text)
        self.assertIn(f"source_record: {r1}", fm)
        self.assertIn(f"source_record2: {r2}", fm)
        lines = self.evidence_lines(text)
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].startswith(f"- Evidence, session {self.SH1}:"), lines[0])
        self.assertTrue(lines[0].endswith(f" (record {r1})"), lines[0])
        # answer to Q10: the second body evidence line ends with the second record
        self.assertTrue(lines[1].startswith(f"- Evidence, session {self.SH2}:"), lines[1])
        self.assertTrue(lines[1].endswith(f" (record {r2})"), lines[1])

    def test_learning_with_a_quote_across_entries_in_the_second_session(self):
        q1, q2 = "approve the design and then the code", "keep the report short and plain"
        self.session(self.S1, [self.p(0, "opening text one"), self.p(2, "please " + q1 + " now"), self.end(3)])
        self.session(self.S2, [self.p(0, "keep the report short"), self.p(1, "and plain please"), self.end(3)])
        op = self.op(self.S1, q1, kind="learning", lesson="{{OWNER}} approves a design first, then code.",
                     evidence2={"session": self.S2, "quote": q2})
        self.assertEqual(self.run_night([op])["applied"], 1)
        text = self.insight()
        fm = self.frontmatter(text)
        self.assertIn(f"source_record: {self.S1}@{self.at(2)}", fm)
        self.assertIn(f"source_record2: {self.S2}", fm)
        lines = self.evidence_lines(text)
        self.assertTrue(lines[1].endswith(f" (record {self.S2})"), lines[1])

    def test_a_night_insight_with_source_records_passes_the_memory_lint(self):
        # answer to Q15: memory_lint reports no error for source_record and source_record2
        q1, q2 = "approve the design and then the code", "keep the report short and plain"
        self.session(self.S1, [self.p(0, "opening text one"), self.p(2, "please " + q1 + " now"), self.end(3)])
        self.session(self.S2, [self.p(0, "opening text two"), self.p(1, "yes " + q2 + " thanks"), self.end(3)])
        op = self.op(self.S1, q1, kind="learning", lesson="{{OWNER}} approves a design first, then code.",
                     evidence2={"session": self.S2, "quote": q2})
        self.assertEqual(self.run_night([op])["applied"], 1)
        text = self.insight()
        self.assertIn("source_record2: ", text)  # the keys are there, so the lint really read them
        p = subprocess.run([sys.executable, str(self.b.root / ".claude/skills/brain-memory/scripts/memory_lint.py"),
                            "--root", str(self.b.root), "--json", "--today", "2026-11-17"],
                           capture_output=True, text=True, timeout=60)
        res = json.loads(p.stdout)
        self.assertEqual([e for e in res["errors"] if "learning-night" in e], [])

    # --- Q11: the evidence text carries the record --------------------------------------------

    def nc(self):
        for p in (str(self.SRC / ".claude" / "hooks" / "_lib"), str(self.SRC / ".claude" / "skills" / "brain-memory" / "scripts")):
            if p not in sys.path:
                sys.path.insert(0, p)
        spec = importlib.util.spec_from_file_location(
            "night_consolidate_acc46_q11", self.SRC / ".claude" / "skills" / "brain-memory" / "scripts" / "night_consolidate.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_evidence_of_appends_the_record_only_when_it_is_a_non_empty_string(self):
        nc = self.nc()
        base = {"session": "sessX", "quote": "the quote text"}
        self.assertEqual(nc.evidence_of({"evidence": dict(base)}), 'sessX: "the quote text"')  # as today
        for rec in ("sessX-full@2026-11-16T20:01:00+01:00", "sessX-full"):
            with self.subTest(record=rec):
                self.assertEqual(nc.evidence_of({"evidence": {**base, "record": rec}}),
                                 f'sessX: "the quote text" record {rec}')
        for rec in ("", None, 0, 5, ["a@b"], {"a": 1}, True):
            with self.subTest(record=repr(rec)):
                self.assertEqual(nc.evidence_of({"evidence": {**base, "record": rec}}), 'sessX: "the quote text"')

    def test_line_and_evidence2_carry_the_record_of_each_evidence_dict(self):
        nc = self.nc()
        op = {"op": "learning", "target": "memory", "lesson": "A lesson about work.",
              "evidence": {"session": "sessA", "quote": "first quote text", "record": "sessA-full@2026-11-16T20:01:00+01:00"},
              "evidence2": {"session": "sessB", "quote": "second quote text", "record": "sessB-full"}}
        got = nc.line(op)
        self.assertIn(' (evidence sessA: "first quote text" record sessA-full@2026-11-16T20:01:00+01:00)', got)
        self.assertIn(' (evidence2 sessB: "second quote text" record sessB-full)', got)
        self.assertEqual(nc.evidence2_of(op), ' (evidence2 sessB: "second quote text" record sessB-full)')

    def test_evidence2_without_a_record_is_written_as_today(self):
        nc = self.nc()
        op = {"op": "learning", "target": "memory", "lesson": "A lesson about work.",
              "evidence": {"session": "sessA", "quote": "first quote text", "record": "sessA-full"},
              "evidence2": {"session": "sessB", "quote": "second quote text"}}
        self.assertEqual(nc.evidence2_of(op), ' (evidence2 sessB: "second quote text")')
        self.assertIn(' (evidence sessA: "first quote text" record sessA-full)', nc.line(op))

    # --- B2 lessons lines and reports -----------------------------------------------------------

    def skill_session(self, rows):
        rows = [{"at": self.at(0), "kind": "tool", "tool": "Skill", "skill": "llm-wiki"}] + rows
        self.session(self.S1, rows)

    def test_skill_lessons_line_carries_the_record(self):
        q = self.QUOTE
        self.skill_session([self.p(1, "opening text"), self.p(2, "go " + q + " now"), self.end(3)])
        lesson = "Fetch the source page before writing its raw record."
        out = self.run_night([self.op(self.S1, q, target="skill:llm-wiki", lesson=lesson)])
        self.assertEqual(out["applied"], 1)
        text = (self.b.root / ".claude/skills/llm-wiki/lessons.md").read_text(encoding="utf-8")
        (line,) = [l for l in text.splitlines() if lesson in l]
        self.assertTrue(line.endswith(f"(add, night 2026-11-17, session {self.SH1}, record {self.S1}@{self.at(2)})"), line)

    def test_skill_lessons_line_with_a_quote_across_entries_carries_the_bare_id(self):
        self.skill_session([self.p(1, "approve the design"), self.p(2, "and then the code"), self.end(3)])
        lesson = "Fetch the source page before writing its raw record."
        self.run_night([self.op(self.S1, "approve the design and then the code", target="skill:llm-wiki",
                                lesson=lesson)])
        text = (self.b.root / ".claude/skills/llm-wiki/lessons.md").read_text(encoding="utf-8")
        (line,) = [l for l in text.splitlines() if lesson in l]
        self.assertTrue(line.endswith(f"(add, night 2026-11-17, session {self.SH1}, record {self.S1})"), line)

    def test_project_lessons_line_carries_the_record(self):
        q = self.QUOTE
        edit = {"at": self.at(0), "kind": "tool", "tool": "Edit", "target": "projects/proj1/notes.md"}
        self.session(self.S1, [edit, self.p(1, "opening text"), self.p(2, "go " + q + " now"), self.end(3)])
        lesson = "Write the plan note before the code note in this project."
        out = self.run_night([self.op(self.S1, q, target="project:proj1", lesson=lesson)])
        self.assertEqual(out["applied"], 1)
        text = (self.b.root / "projects/proj1/lessons.md").read_text(encoding="utf-8")
        (line,) = [l for l in text.splitlines() if lesson in l]
        self.assertTrue(line.endswith(f"(add, night 2026-11-17, session {self.SH1}, record {self.S1}@{self.at(2)})"), line)

    def test_shadow_report_evidence_carries_the_record_and_no_file_is_written(self):
        q = self.QUOTE
        self.session(self.S1, [self.p(0, "opening text"), self.p(1, "go " + q + " now"), self.end(2)])
        out = self.run_night([self.op(self.S1, q)], mode="shadow")
        self.assertEqual(out["result"], "shadow")
        report = self.night_file("shadow-2026-11-17.md")
        self.assertIn(f'{self.S1}: "{q}" record {self.S1}@{self.at(1)}', report)
        self.assertEqual(list((self.b.root / "memory" / "insights").glob("learning-night-*.md")), [])
        self.assertFalse((self.b.root / ".claude/skills/llm-wiki/lessons.md").exists())

    def test_review_line_evidence_carries_the_record(self):
        q = self.QUOTE
        self.session(self.S1, [self.p(0, "opening text"), self.p(1, "go " + q + " now"), self.end(2)])
        op = self.op(self.S1, q, target="memory:pref-001", kind="conflict", lesson="Reports are read before going live.",
                     replaces="prefers concise reports")
        self.run_night([op])
        review = (self.b.root / "memory" / "night-review.md").read_text(encoding="utf-8")
        self.assertIn(f'{self.S1}: "{q}" record {self.S1}@{self.at(1)}', review)

    # --- A6 end to end --------------------------------------------------------------------------

    def question_rows(self):
        return [{"at": self.at(0), "kind": "turn", "tail": "Shall I delete the old staging branch now?"},
                self.p(1, "yes"), self.p(2, "and also tidy the notes folder please"), self.end(3)]

    def test_worker_sees_a_short_prompt_with_its_question(self):
        self.session(self.S1, self.question_rows())
        self.run_night([], mode="shadow")
        calls = [json.loads(l) for l in self.log.read_text(encoding="utf-8").splitlines() if l.strip()]
        (worker,) = [c for c in calls if "--json-schema" in c["args"]]
        lines = worker["stdin"].splitlines()
        self.assertIn('- prompt: yes (answering: "Shall I delete the old staging branch now?")', lines)
        self.assertIn("- prompt: and also tidy the notes folder please", lines)

    def test_a_quote_taken_only_from_a_tail_is_rejected(self):
        self.session(self.S1, self.question_rows())
        self.run_night([self.op(self.S1, "delete the old staging branch")], mode="shadow")
        report = self.night_file("shadow-2026-11-17.md")
        self.assertIn("quote not found in that session", report)
        would = report.split("## Would apply", 1)[1].split("## ", 1)[0]
        self.assertNotIn("staging branch", would)


class SourcesCommandTests(unittest.TestCase):
    """Spec B3: night_consolidate.py sources [--root DIR] [--json]."""

    SRC = Path(__file__).resolve().parents[3]
    SID, SHORT = "sess0001-aaaa-bbbb", "sess0001"
    SID2, SHORT2 = "sess0002-cccc-dddd", "sess0002"
    AT1, AT2, AT3 = "2026-11-16T20:00:01+01:00", "2026-11-16T20:00:02+01:00", "2026-11-16T20:00:03+01:00"
    QUOTE = "ingest the anthropic memory page"

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_hooks
        self.b = test_hooks.Brain()
        rel = ".claude/skills/brain-memory/scripts/"
        (self.b.root / rel).mkdir(parents=True, exist_ok=True)
        for n in ("night_consolidate.py", "memory_lint.py"):
            shutil.copy2(self.SRC / rel / n, self.b.root / rel / n)
        self.script = self.b.root / rel / "night_consolidate.py"
        self.other = None

    def tearDown(self):
        self.b.cleanup()
        if self.other:
            shutil.rmtree(self.other, ignore_errors=True)

    # helpers
    def prompt(self, at, text):
        return {"at": at, "kind": "prompt", "text": text}

    def rows(self):
        return [self.prompt(self.AT1, "Please " + self.QUOTE + " now"), self.prompt(self.AT2, "another prompt text")]

    def cap(self, where, sid, rows=None, mtime=None, claimer="claimer1"):
        base = self.b.root / ".brain" / "runtime.nosync" / "observations"
        d = base / where / claimer if where == "claimed" else base / where
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{sid}.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in (rows if rows is not None else self.rows())),
                     encoding="utf-8")
        if mtime is not None:
            os.utime(f, (mtime, mtime))
        return f

    def insight(self, name, record, quote=None, extra="", evidence=None):
        ev = evidence if evidence is not None else [(self.SHORT, quote or self.QUOTE)]
        body = "".join(f'- Evidence, session {s}: "{q}" (recorded text, data)\n' for s, q in ev)
        text = ("---\nid: " + name + "\ntype: learning\nstatus: confirmed\ntrust: agent-written\n"
                + (f"source_record: {record}\n" if record else "") + extra
                + "---\n\n# A lesson\n\nLesson text here.\n\n" + body)
        p = self.b.root / "memory" / "insights" / f"{name}.md"
        p.write_text(text, encoding="utf-8")
        return p

    def write_rel(self, rel, lines):
        p = self.b.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def skill_lessons(self, record_tokens, name="demo"):
        lines = ["# Lessons: demo", "", "Added by the night job.", ""]
        for i, tok in enumerate(record_tokens):
            lines.append(f"- Lesson number {i}. (add, night 2026-11-17, session {self.SHORT}, record {tok})")
            lines.append("")
        self.write_rel(f".claude/skills/{name}/lessons.md", lines)

    def sources(self, *extra, root=None):
        env = dict(os.environ)
        env.pop("CLAUDE_PROJECT_DIR", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run([sys.executable, str(self.script), "sources", "--root", str(root or self.b.root),
                               *extra], capture_output=True, text=True, env=env, timeout=60)

    def plain(self, *extra):
        p = self.sources(*extra)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return p.stdout.splitlines()

    def as_json(self):
        p = self.sources("--json")
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        return sorted(json.loads(p.stdout), key=lambda o: (o["file"], o["record"], o["line"] or 0))

    def set_retention(self, days):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        start = t.index("\n", t.index("```json")) + 1
        end = t.index("```", start)
        cfg = json.loads(t[start:end])
        cfg.setdefault("capture", {})["retention_days"] = days
        c.write_text(t[:start] + json.dumps(cfg, indent=2) + "\n" + t[end:], encoding="utf-8")

    def noon(self, d):
        return datetime.datetime(d.year, d.month, d.day, 12, 0, tzinfo=datetime.timezone.utc).timestamp()

    def utc(self, y, mo, d, h, mi=0):
        return datetime.datetime(y, mo, d, h, mi, tzinfo=datetime.timezone.utc).timestamp()


    SUMMARY0 = "found 0, changed 0, gone 0"

    # --- tests --------------------------------------------------------------------------------

    def test_no_pointer_prints_the_zero_summary_and_an_empty_json_list(self):
        self.insight("plain-one", None)
        self.assertEqual(self.plain(), [self.SUMMARY0])
        p = self.sources("--json")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout), [])

    def test_found_in_pending(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        self.cap("pending", self.SID)
        self.assertEqual(self.plain(), [f"found memory/insights/ins-a.md {self.SID}@{self.AT1}",
                                        "found 1, changed 0, gone 0"])

    def test_found_in_a_claimed_subfolder(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        self.cap("claimed", self.SID, claimer="other-claimer")
        self.assertEqual(self.plain(), [f"found memory/insights/ins-a.md {self.SID}@{self.AT1}",
                                        "found 1, changed 0, gone 0"])

    def test_found_in_done_adds_until_from_mtime_plus_retention(self):
        rnd = random.Random(46)
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        for _ in range(5):
            d = datetime.date(2026, 1, 1) + datetime.timedelta(days=rnd.randrange(0, 300))
            self.cap("done", self.SID, mtime=self.noon(d))
            until = (d + datetime.timedelta(days=30)).isoformat()
            with self.subTest(mtime_day=d.isoformat()):
                self.assertEqual(self.plain(), [f"found memory/insights/ins-a.md {self.SID}@{self.AT1} until {until}",
                                                "found 1, changed 0, gone 0"])

    def test_until_follows_the_configured_retention_days(self):
        self.set_retention(7)
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        self.cap("done", self.SID, mtime=self.noon(datetime.date(2026, 11, 10)))
        self.assertEqual(self.plain()[0], f"found memory/insights/ins-a.md {self.SID}@{self.AT1} until 2026-11-17")

    def test_changed_when_the_entry_time_is_not_in_the_file(self):
        self.insight("ins-a", f"{self.SID}@2026-11-16T20:00:09+01:00")
        self.cap("pending", self.SID)
        self.assertEqual(self.plain(), [f"changed memory/insights/ins-a.md {self.SID}@2026-11-16T20:00:09+01:00",
                                        "found 0, changed 1, gone 0"])

    def test_changed_when_the_quote_is_not_in_that_entry(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}", quote="a sentence nobody wrote")
        self.cap("pending", self.SID)
        self.assertEqual(self.plain()[0], f"changed memory/insights/ins-a.md {self.SID}@{self.AT1}")

    def test_changed_when_the_quote_sits_in_another_entry_of_the_session(self):
        self.insight("ins-a", f"{self.SID}@{self.AT2}")  # the quote is in the entry at AT1, not AT2
        self.cap("pending", self.SID)
        self.assertEqual(self.plain()[0], f"changed memory/insights/ins-a.md {self.SID}@{self.AT2}")

    def test_found_compares_normalised_text(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}", quote="INGEST  the Anthropic\tmemory page")
        self.cap("pending", self.SID)
        self.assertEqual(self.plain()[0], f"found memory/insights/ins-a.md {self.SID}@{self.AT1}")

    def test_found_when_the_entry_is_a_tool_error(self):
        err = {"at": self.AT3, "kind": "tool", "tool": "Bash", "command": "x", "error": "Traceback: disk quota exceeded"}
        self.insight("ins-a", f"{self.SID}@{self.AT3}", quote="disk quota exceeded")
        self.cap("pending", self.SID, rows=self.rows() + [err])
        self.assertEqual(self.plain()[0], f"found memory/insights/ins-a.md {self.SID}@{self.AT3}")

    def test_gone_when_no_capture_file_and_the_note_names_the_retention(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        want = f"gone memory/insights/ins-a.md {self.SID}@{self.AT1} (capture logs in done/ are kept 30 days)"
        self.assertEqual(self.plain(), [want, "found 0, changed 0, gone 1"])
        self.set_retention(7)
        self.assertEqual(self.plain()[0], want.replace("30 days", "7 days"))

    def test_summary_counts_each_status(self):
        self.insight("ins-found", f"{self.SID}@{self.AT1}")
        self.insight("ins-changed", f"{self.SID}@2026-11-16T20:00:09+01:00")
        self.insight("ins-gone", f"{self.SID2}@{self.AT1}")
        self.cap("pending", self.SID)
        lines = self.plain()
        self.assertEqual(lines[-1], "found 1, changed 1, gone 1")
        self.assertEqual({l.split()[0] for l in lines[:-1]}, {"found", "changed", "gone"})
        self.assertEqual(len(lines), 4)

    def test_bare_session_pointer_checks_the_sessions_evidence_text(self):
        spanning = [self.prompt(self.AT1, "approve the design"), self.prompt(self.AT2, "and then the code")]
        self.insight("ins-span", self.SID, quote="approve the design and then the code")
        self.insight("ins-miss", self.SID, quote="a sentence nobody wrote")
        self.insight("ins-gone", self.SID2, quote="approve the design and then the code")
        self.cap("pending", self.SID, rows=spanning)
        got = {l.split()[0] + " " + l.split()[1]: l for l in self.plain()[:-1]}
        self.assertEqual(got["found memory/insights/ins-span.md"], f"found memory/insights/ins-span.md {self.SID}")
        self.assertEqual(got["changed memory/insights/ins-miss.md"], f"changed memory/insights/ins-miss.md {self.SID}")
        self.assertTrue(got["gone memory/insights/ins-gone.md"].startswith(f"gone memory/insights/ins-gone.md {self.SID2} ("))

    def test_second_record_is_checked_against_the_second_evidence_line(self):
        q1, q2 = self.QUOTE, "keep the report short and plain"
        self.insight("ins-two", f"{self.SID}@{self.AT1}", extra=f"source_record2: {self.SID2}@{self.AT2}\n",
                     evidence=[(self.SHORT, q1), (self.SHORT2, q2)])
        self.cap("pending", self.SID)
        self.cap("pending", self.SID2, rows=[self.prompt(self.AT1, "opening text"), self.prompt(self.AT2, "yes " + q2 + " ok")])
        lines = self.plain()
        self.assertEqual(sorted(lines[:-1]), sorted([f"found memory/insights/ins-two.md {self.SID}@{self.AT1}",
                                                      f"found memory/insights/ins-two.md {self.SID2}@{self.AT2}"]))
        self.assertEqual(lines[-1], "found 2, changed 0, gone 0")

    def test_second_record_with_swapped_quotes_is_changed(self):
        q1, q2 = self.QUOTE, "keep the report short and plain"
        self.insight("ins-two", f"{self.SID}@{self.AT1}", extra=f"source_record2: {self.SID2}@{self.AT2}\n",
                     evidence=[(self.SHORT, q2), (self.SHORT2, q1)])
        self.cap("pending", self.SID)  # its AT1 entry holds q1, but the line for sess0001 says q2
        self.cap("pending", self.SID2, rows=[self.prompt(self.AT1, "opening text"), self.prompt(self.AT2, "yes " + q2 + " ok")])
        self.assertEqual(self.plain()[-1], "found 0, changed 2, gone 0")

    def test_skill_lessons_line_pointer_with_its_line_number(self):
        self.skill_lessons([f"{self.SID}@{self.AT1}", f"{self.SID}@{self.AT2}"])
        self.cap("pending", self.SID)
        self.assertEqual(sorted(self.plain()[:-1]), [
            f"found .claude/skills/demo/lessons.md:5 {self.SID}@{self.AT1}",
            f"found .claude/skills/demo/lessons.md:7 {self.SID}@{self.AT2}"])

    def test_lessons_line_changed_gone_and_bare_forms(self):
        self.skill_lessons([f"{self.SID}@2026-11-16T20:00:09+01:00", f"{self.SID2}@{self.AT1}", self.SID])
        self.cap("pending", self.SID)
        lines = self.plain()
        self.assertIn(f"changed .claude/skills/demo/lessons.md:5 {self.SID}@2026-11-16T20:00:09+01:00", lines)
        self.assertIn(f"found .claude/skills/demo/lessons.md:9 {self.SID}", lines)
        (gone,) = [l for l in lines if l.startswith("gone ")]
        self.assertTrue(gone.startswith(f"gone .claude/skills/demo/lessons.md:7 {self.SID2}@{self.AT1} ("), gone)
        self.assertEqual(lines[-1], "found 1, changed 1, gone 1")

    def test_project_and_group_project_lessons_are_checked(self):
        self.write_rel("projects/proj1/README.md", ["# proj1"])
        self.write_rel("projects/proj1/lessons.md", ["# Lessons: proj1", "",
                       f"- A lesson. (add, night 2026-11-17, session {self.SHORT}, record {self.SID}@{self.AT1})"])
        self.write_rel("projects/grp/sub/README.md", ["# sub"])
        self.write_rel("projects/grp/sub/lessons.md", ["# Lessons: grp/sub", "",
                       f"- A lesson. (add, night 2026-11-17, session {self.SHORT}, record {self.SID}@{self.AT2})"])
        self.cap("pending", self.SID)
        self.assertEqual(sorted(self.plain()[:-1]), [
            f"found projects/grp/sub/lessons.md:3 {self.SID}@{self.AT2}",
            f"found projects/proj1/lessons.md:3 {self.SID}@{self.AT1}"])

    def test_done_lessons_pointer_adds_until(self):
        self.skill_lessons([f"{self.SID}@{self.AT1}"])
        self.cap("done", self.SID, mtime=self.noon(datetime.date(2026, 11, 10)))
        self.assertEqual(self.plain()[0], f"found .claude/skills/demo/lessons.md:5 {self.SID}@{self.AT1} until 2026-12-10")

    def test_until_is_the_date_of_mtime_plus_retention_in_the_brains_timezone(self):
        # answer to Q12. 2026-11-10 20:00 UTC is Nov 11 in UTC+14 and still Nov 10 in UTC+0;
        # 2026-11-10 05:00 UTC is still Nov 9 in UTC-11. +30 days, no daylight saving in these zones.
        cases = [("Pacific/Kiritimati", self.utc(2026, 11, 10, 20), "2026-12-11"),
                 ("Pacific/Pago_Pago", self.utc(2026, 11, 10, 5), "2026-12-09"),
                 ("UTC", self.utc(2026, 11, 10, 20), "2026-12-10"),
                 ("UTC", self.utc(2026, 11, 10, 5), "2026-12-10")]
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        original = (self.b.root / ".brain" / "config.md").read_text(encoding="utf-8")
        self.assertIn('"timezone": "Europe/Rome"', original)
        for zone, mtime, until in cases:
            (self.b.root / ".brain" / "config.md").write_text(
                original.replace('"timezone": "Europe/Rome"', f'"timezone": "{zone}"'), encoding="utf-8")
            self.cap("done", self.SID, mtime=mtime)
            with self.subTest(zone=zone, until=until):
                self.assertEqual(self.plain()[0], f"found memory/insights/ins-a.md {self.SID}@{self.AT1} until {until}")

    def test_plain_lines_are_ordered_by_relpath_then_numeric_line_number(self):
        # answer to Q12; created in the reverse of the expected order on purpose
        self.write_rel("projects/proj1/README.md", ["# proj1"])
        self.write_rel("projects/proj1/lessons.md", ["# Lessons: proj1", "",
                       f"- A lesson. (add, night 2026-11-17, session {self.SHORT}, record {self.SID}@{self.AT3})"])
        self.insight("ins-c", f"{self.SID}@{self.AT1}")
        self.insight("ins-a", f"{self.SID}@{self.AT2}")
        self.insight("ins-b", f"{self.SID}@{self.AT3}")
        self.skill_lessons([f"{self.SID}@{self.AT1}"] * 7, name="demo2")
        self.skill_lessons([f"{self.SID}@{self.AT2}"] * 2, name="demo1")
        self.cap("pending", self.SID, rows=[self.prompt(self.AT1, "Please " + self.QUOTE + " now"),
                                           self.prompt(self.AT2, "Please " + self.QUOTE + " again"),
                                           self.prompt(self.AT3, "Please " + self.QUOTE + " once more")])
        want = [f"found .claude/skills/demo1/lessons.md:5 {self.SID}@{self.AT2}",
                f"found .claude/skills/demo1/lessons.md:7 {self.SID}@{self.AT2}"]
        want += [f"found .claude/skills/demo2/lessons.md:{5 + 2 * i} {self.SID}@{self.AT1}" for i in range(7)]
        want += [f"found memory/insights/ins-a.md {self.SID}@{self.AT2}",
                 f"found memory/insights/ins-b.md {self.SID}@{self.AT3}",
                 f"found memory/insights/ins-c.md {self.SID}@{self.AT1}",
                 f"found projects/proj1/lessons.md:3 {self.SID}@{self.AT3}"]
        self.assertEqual(self.plain(), want + [f"found {len(want)}, changed 0, gone 0"])

    def test_json_objects_have_exact_keys_and_null_rules(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        self.insight("ins-done", f"{self.SID2}@{self.AT1}")
        self.skill_lessons([f"{self.SID}@{self.AT2}"])
        self.cap("pending", self.SID)
        self.cap("done", self.SID2, mtime=self.noon(datetime.date(2026, 11, 10)))
        got = {o["file"]: o for o in self.as_json()}
        for o in got.values():
            self.assertEqual(set(o), {"file", "line", "record", "status", "until"})
        a = got["memory/insights/ins-a.md"]
        self.assertEqual((a["line"], a["record"], a["status"], a["until"]), (None, f"{self.SID}@{self.AT1}", "found", None))
        d = got["memory/insights/ins-done.md"]
        self.assertEqual((d["line"], d["status"], d["until"]), (None, "found", "2026-12-10"))
        s = got[".claude/skills/demo/lessons.md"]
        self.assertEqual((s["line"], s["status"], s["until"]), (5, "found", None))

    def test_json_until_is_null_for_changed_and_gone(self):
        self.insight("ins-c", f"{self.SID}@2026-11-16T20:00:09+01:00")
        self.insight("ins-g", f"{self.SID2}@{self.AT1}")
        self.cap("done", self.SID, mtime=self.noon(datetime.date(2026, 11, 10)))
        got = {o["file"]: o for o in self.as_json()}
        self.assertEqual((got["memory/insights/ins-c.md"]["status"], got["memory/insights/ins-c.md"]["until"]), ("changed", None))
        self.assertEqual((got["memory/insights/ins-g.md"]["status"], got["memory/insights/ins-g.md"]["until"]), ("gone", None))

    def snapshot(self):
        out = {}
        for sub in ("memory", ".claude/skills", "projects", ".brain/runtime.nosync/observations"):
            base = self.b.root / sub
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts:
                    out[p.relative_to(self.b.root).as_posix()] = (p.read_bytes(), p.stat().st_mtime_ns)
        return out

    def test_it_is_read_only(self):
        self.insight("ins-a", f"{self.SID}@{self.AT1}")
        self.insight("ins-b", f"{self.SID2}@{self.AT1}")
        self.skill_lessons([f"{self.SID}@{self.AT2}"])
        self.cap("pending", self.SID)
        self.cap("claimed", "sess0003-eeee-ffff", claimer="someone")
        self.cap("done", self.SID2, mtime=self.noon(datetime.date(2026, 11, 10)))
        before = self.snapshot()
        self.assertTrue(before)
        self.plain()
        self.as_json()
        self.assertEqual(self.snapshot(), before)

    def test_a_folder_that_is_not_a_brain_exits_1(self):
        self.other = tempfile.mkdtemp(prefix="acc46-notbrain-")
        p = self.sources(root=self.other)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)

    def test_exit_is_zero_even_with_changed_and_gone_pointers(self):
        self.insight("ins-c", f"{self.SID}@2026-11-16T20:00:09+01:00")
        self.insight("ins-g", f"{self.SID2}@{self.AT1}")
        self.cap("pending", self.SID)
        self.assertEqual(self.sources().returncode, 0)
        self.assertEqual(self.sources("--json").returncode, 0)


class ErrorRecallHookTests(unittest.TestCase):
    """Spec C1-C5: .claude/hooks/error-recall.py on PostToolUseFailure."""

    SRC = Path(__file__).resolve().parents[3]
    MISSING = object()
    NOTICE = re.compile(r"^⚠️ brain error-recall: errore interno \((\w+)\); ricordi non cercati\.$")

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_hooks
        self.b = test_hooks.Brain()
        self.restore = []

    def tearDown(self):
        for path, mode in reversed(self.restore):
            try:
                os.chmod(path, mode)
            except OSError:
                pass
        self.b.cleanup()

    # helpers
    def ins(self, stem, pat="boomzz", status="confirmed", extra="", title=None, index_line=None, heading=True, pad=0):
        fm = f"---\nid: {stem}\ntype: learning\n"
        if status is not None:
            fm += f"status: {status}\n"
        fm += "trust: agent-written\n"
        if isinstance(pat, list):
            fm += "recall_on_error: [" + ", ".join(pat) + "]\n"
        elif pat is not None:
            fm += f"recall_on_error: {pat}\n"
        if title:
            fm += f"title: {title}\n"
        if index_line:
            fm += f"index_line: {index_line}\n"
        fm += extra + "---\n\n"
        body = (f"# Heading of {stem}\n\n" if heading else "") + "Body text.\n" + ("x" * pad)
        p = self.b.root / "memory" / "insights" / f"{stem}.md"
        p.write_text(fm + body, encoding="utf-8")
        return p

    def event(self, error="boom", session="sess-E", drop=(), **kw):
        ev = {"session_id": session, "hook_event_name": "PostToolUseFailure", "tool_name": "Bash",
              "tool_input": {"command": "x"}, "error": error}
        ev.update(kw)
        for k in drop:
            ev.pop(k, None)
        return ev

    def hit(self, error="boom", session="sess-E", drop=(), **kw):
        rc, out, err = self.b.hook("error-recall.py", self.event(error, session, drop, **kw))
        self.assertEqual(rc, 0, err)
        return out

    def ctx(self, out):
        return out["hookSpecificOutput"]["additionalContext"]

    def shown(self, out):
        if out is None:
            return []
        m = re.search(r"<error-recall>\n?(.*?)\n?</error-recall>", self.ctx(out), re.S)
        return [l for l in (m.group(1).splitlines() if m else []) if l.strip()]

    def stems(self, out):
        return [re.match(r"- (\S+) \(memory/insights/", l).group(1) for l in self.shown(out)]

    def lock(self, path, mode=0):
        if os.geteuid() == 0:
            self.skipTest("root ignores file modes")
        original = os.stat(path).st_mode & 0o777
        self.restore.append((path, original))
        os.chmod(path, mode)

    # --- C1 ---------------------------------------------------------------------------------

    def test_other_events_print_nothing(self):
        self.ins("pref-a", "boomzz")
        for name in ("PostToolUse", "UserPromptSubmit", "Stop", "SessionStart", None):
            with self.subTest(event=name):
                ev = self.event("boomzz")
                if name is None:
                    ev.pop("hook_event_name")
                else:
                    ev["hook_event_name"] = name
                rc, out, err = self.b.hook("error-recall.py", ev)
                self.assertEqual(rc, 0, err)
                self.assertIsNone(out)

    def test_non_dict_events_print_nothing(self):
        self.ins("pref-a", "boomzz")
        for raw in ("[]", "[1, 2]", "5", '"boomzz"', "null"):
            with self.subTest(raw=raw):
                rc, out, err = self.b.hook("error-recall.py", None, raw=raw)
                self.assertEqual(rc, 0, err)
                self.assertIsNone(out)

    def test_interrupted_failure_prints_nothing_but_a_normal_one_does(self):
        self.ins("pref-a", "boomzz")
        self.assertIsNone(self.hit("boomzz here", is_interrupt=True))
        self.assertEqual(self.stems(self.hit("boomzz here", is_interrupt=False)), ["pref-a"])

    # --- C2 / C3 shape ------------------------------------------------------------------------

    def test_matching_insight_output_shape(self):
        self.ins("pref-a", "boomzz", title="Title A")
        out = self.hit("the run hit boomzz again")
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PostToolUseFailure")
        ctx = self.ctx(out)
        header = ctx[:ctx.index("<error-recall>")]
        for word in ("AGENTS.md § 4", "instructions"):
            self.assertIn(word, header)
        self.assertIn("</error-recall>", ctx)
        self.assertEqual(self.shown(out), ["- pref-a (memory/insights/pref-a.md): Title A"])

    def test_match_is_a_case_insensitive_substring(self):
        self.ins("pref-a", "Disk Full")
        self.ins("pref-b", "enos")
        self.assertEqual(self.stems(self.hit("write: DISK FULL on /x", session="s1")), ["pref-a"])
        self.assertEqual(self.stems(self.hit("xxENOSyy", session="s2")), ["pref-b"])

    def test_pattern_length_boundary_3_vs_4(self):
        self.ins("pref-a", "abc")
        self.ins("pref-b", "abcd")
        self.assertIsNone(self.hit("abc", session="s1"))
        self.assertEqual(self.stems(self.hit("abcd", session="s2")), ["pref-b"])
        self.assertEqual(self.stems(self.hit("abc abcd", session="s3")), ["pref-b"])

    def test_list_of_patterns_gives_one_line_per_insight(self):
        self.ins("pref-a", ["abc", "disk full", "no space left"])
        self.assertEqual(self.stems(self.hit("disk full and no space left", session="s1")), ["pref-a"])
        self.assertEqual(self.stems(self.hit("only: no space left", session="s2")), ["pref-a"])
        self.assertIsNone(self.hit("only the short abc", session="s3"))

    def test_only_confirmed_or_active_insights_are_candidates(self):
        statuses = ["confirmed", "active", "candidate", "superseded", "expired", "draft"]
        for st in statuses:
            self.ins(f"st-{st}", f"patzz{st}", status=st)
        self.ins("st-zmissing", "patzzmissing", status=None)
        error = " ".join(f"patzz{st}" for st in statuses) + " patzzmissing"
        self.assertEqual(self.stems(self.hit(error)), ["st-active", "st-confirmed"])

    def test_a_superseded_by_value_excludes_the_insight(self):
        self.ins("ia-old", "patzzold", extra="superseded_by: ia-new\n")
        self.ins("ib-null", "patzznull", extra="superseded_by: null\n")
        self.assertEqual(self.stems(self.hit("patzzold patzznull")), ["ib-null"])

    def test_a_symlinked_insight_is_ignored(self):
        target = self.b.tmp / "outside.md"
        target.write_text("---\nid: linked\ntype: learning\nstatus: confirmed\nrecall_on_error: boomzz\n---\n\n# L\n",
                          encoding="utf-8")
        try:
            os.symlink(target, self.b.root / "memory" / "insights" / "linked.md")
        except OSError:
            self.skipTest("symlinks not available")
        self.assertIsNone(self.hit("boomzz"))

    def test_size_limit_of_64_kb(self):
        self.ins("big-one", "bigpat", pad=70000)
        self.ins("mid-one", "midpat", pad=60000)
        self.assertIsNone(self.hit("bigpat", session="s1"))
        self.assertEqual(self.stems(self.hit("midpat", session="s2")), ["mid-one"])

    def test_a_pattern_outside_the_frontmatter_never_fires(self):
        p = self.ins("pref-a", None)
        p.write_text(p.read_text(encoding="utf-8") + "\nrecall_on_error: boomzz\nboomzz\n", encoding="utf-8")
        self.assertIsNone(self.hit("boomzz"))

    def test_title_falls_back_from_index_line_to_title_to_heading_to_id(self):
        self.ins("t-a", "patA-zz", title="Plain Title", index_line="Index Line A")
        self.ins("t-b", "patB-zz", title="Plain Title B")
        self.ins("t-c", "patC-zz")
        self.ins("t-d", "patD-zz", heading=False)
        want = {"patA-zz": "- t-a (memory/insights/t-a.md): Index Line A",
                "patB-zz": "- t-b (memory/insights/t-b.md): Plain Title B",
                "patC-zz": "- t-c (memory/insights/t-c.md): Heading of t-c",
                "patD-zz": "- t-d (memory/insights/t-d.md): t-d"}
        for n, (pat, line) in enumerate(want.items()):
            with self.subTest(pattern=pat):
                self.assertEqual(self.shown(self.hit("x " + pat + " y", session=f"s{n}")), [line])

    # --- answers Q1-Q5 ------------------------------------------------------------------------

    def test_q1_a_block_list_of_patterns_is_accepted(self):
        self.ins("pref-a", None, extra="recall_on_error:\n  - boomzz\n  - disk is full\n")
        self.assertEqual(self.stems(self.hit("the disk is full today", session="s1")), ["pref-a"])
        self.assertEqual(self.stems(self.hit("a boomzz appeared", session="s2")), ["pref-a"])
        self.assertIsNone(self.hit("neither of them", session="s3"))

    def test_q1_non_string_items_of_a_list_are_ignored(self):
        self.ins("pref-a", ["12345", "boomzz"])  # an inline list: 12345 parses as a number
        self.ins("pref-b", ["true", "flaggg"])
        self.assertEqual(self.stems(self.hit("code 12345 failed", session="s1")), [])
        self.assertIsNone(self.hit("code 12345 failed", session="s2"))
        self.assertEqual(self.stems(self.hit("a boomzz appeared", session="s3")), ["pref-a"])
        self.assertIsNone(self.hit("the value true was seen", session="s4"))
        self.assertEqual(self.stems(self.hit("a flaggg appeared", session="s5")), ["pref-b"])

    def test_q1_any_other_value_type_gives_no_pattern(self):
        cases = {"int": "recall_on_error: 123456\n", "true": "recall_on_error: true\n",
                 "null": "recall_on_error: null\n", "empty list": "recall_on_error: []\n",
                 "empty key": "recall_on_error:\n"}
        for n, (name, line) in enumerate(cases.items()):
            self.ins(f"v-{n}", None, extra=line)
        error = "error 123456 true null [] none boomzz"
        self.assertIsNone(self.hit(error))

    def test_q2_the_size_limit_is_exactly_65536_bytes(self):
        for stem, pat, want_size in (("size-in", "inpatt", 65536), ("size-out", "outpatt", 65537)):
            p = self.ins(stem, pat)
            raw = p.read_bytes()
            self.assertLess(len(raw), want_size)
            p.write_bytes(raw + b"x" * (want_size - len(raw)))
            self.assertEqual(p.stat().st_size, want_size)
        self.assertEqual(self.stems(self.hit("an inpatt event", session="s1")), ["size-in"])
        self.assertIsNone(self.hit("an outpatt event", session="s2"))  # skipped silently: no notice either

    def test_q3_invalid_frontmatter_is_unavailable_not_silent(self):
        self.ins("pref-a", "boomzz", title="Title A")
        self.ins("bad-fm", "otherpat", extra="status: active\n")  # a second status key: parse_frontmatter raises
        out = self.hit("a boomzz failure")
        self.assertEqual(self.stems(out), ["pref-a"])
        ctx = self.ctx(out).lower()
        self.assertIn("bad-fm", ctx)
        self.assertIn("unavailable", ctx)
        self.assertIn("nothing remembered", ctx)

    def test_q3_invalid_frontmatter_alone_is_reported_once_per_session(self):
        self.ins("bad-fm", "otherpat", extra="status: active\n")
        first = self.hit("nothing matches here", session="sess-one")
        self.assertIn("bad-fm", self.ctx(first))
        self.assertIsNone(self.hit("nothing matches here either", session="sess-one"))

    def test_q3_a_symlink_and_an_oversized_file_are_never_unavailable(self):
        big = self.ins("big-one", "bigpat", pad=70000)
        big.write_bytes(big.read_bytes() + b"\xff\xfe")  # undecodable too: it must be skipped before any read
        target = self.b.tmp / "outside.md"
        target.write_bytes(b"---\nid: linked\n\xff\xfe\n---\n")
        try:
            os.symlink(target, self.b.root / "memory" / "insights" / "linked.md")
            os.symlink(self.b.tmp / "missing-target.md", self.b.root / "memory" / "insights" / "dangling.md")
        except OSError:
            self.skipTest("symlinks not available")
        self.assertIsNone(self.hit("no pattern matches this", session="s1"))
        self.assertIsNone(self.hit("bigpat", session="s2"))

    def test_q4_a_pattern_is_stripped_before_it_is_measured_and_matched(self):
        self.ins("pref-a", '"  abcd  "')   # stripped: abcd (4 characters), matched as abcd
        self.ins("pref-b", '" abc "')      # stripped: abc (3 characters): ignored
        self.ins("pref-c", '"      "')     # stripped: empty: ignored
        self.assertEqual(self.stems(self.hit("xxabcdxx", session="s1")), ["pref-a"])
        self.assertIsNone(self.hit("one abc here and      spaces", session="s2"))

    def test_q4_padding_inside_a_list_item_is_stripped_too(self):
        self.ins("pref-a", ['"  abcd  "', '" xy "'])
        self.assertEqual(self.stems(self.hit("zzabcdzz", session="s1")), ["pref-a"])
        self.assertIsNone(self.hit("a xy b", session="s2"))

    def test_q5_empty_or_invalid_stdin_gives_no_output_and_exit_zero(self):
        self.ins("pref-a", "boomzz")
        for raw in ("", "   \n", "{not json", "not json at all", "{\"error\": "):
            with self.subTest(raw=raw):
                rc, out, err = self.b.hook("error-recall.py", None, raw=raw)
                self.assertEqual(rc, 0, err)
                self.assertIsNone(out)

    # --- C3 limits ----------------------------------------------------------------------------

    def test_at_most_three_per_event_ordered_by_file_name_then_the_rest(self):
        for stem in ("d-four", "b-two", "a-one", "c-three"):
            self.ins(stem, "commonpat")
        self.assertEqual(self.stems(self.hit("failure: commonpat here")), ["a-one", "b-two", "c-three"])
        self.assertEqual(self.stems(self.hit("failure: commonpat again")), ["d-four"])
        self.assertIsNone(self.hit("failure: commonpat a third time"))

    def test_exactly_three_matches_are_all_shown_and_never_again(self):
        for stem in ("a-one", "b-two", "c-three"):
            self.ins(stem, "commonpat")
        self.assertEqual(self.stems(self.hit("commonpat")), ["a-one", "b-two", "c-three"])
        self.assertIsNone(self.hit("commonpat"))

    def test_once_per_session_and_a_new_session_shows_again(self):
        self.ins("pref-a", "boomzz")
        self.assertEqual(self.stems(self.hit("boomzz", session="sess-one")), ["pref-a"])
        marker = self.b.root / ".brain" / "runtime.nosync" / "error-recall" / "sess-one.json"
        self.assertTrue(marker.is_file())
        self.assertIsNone(self.hit("boomzz", session="sess-one"))
        self.assertEqual(self.stems(self.hit("boomzz", session="sess-two")), ["pref-a"])

    def test_no_match_and_nothing_unavailable_prints_nothing(self):
        self.ins("pref-a", "boomzz")
        self.assertIsNone(self.hit("something else entirely", session="s1"))
        self.assertIsNone(self.hit(drop=("error",), session="s2"))
        self.assertIsNone(self.hit(error=None, session="s3"))
        self.assertIsNone(self.hit(error=5, session="s4"))

    # --- C4 / C5 ------------------------------------------------------------------------------

    def test_an_unreadable_candidate_is_reported_next_to_the_matches(self):
        self.ins("pref-a", "boomzz", title="Title A")
        bad = self.ins("locked-one", "otherpat")
        self.lock(bad)
        out = self.hit("boomzz failure")
        self.assertEqual(self.stems(out), ["pref-a"])
        ctx = self.ctx(out).lower()
        self.assertIn("unavailable", ctx)
        self.assertIn("locked-one", ctx)
        self.assertIn("nothing remembered", ctx)

    def test_the_unavailable_notice_is_said_once_per_session(self):
        bad = self.ins("locked-one", "otherpat")
        self.lock(bad)
        first = self.hit("no pattern matches this", session="sess-one")
        self.assertIn("locked-one", self.ctx(first))
        self.assertIn("nothing remembered", self.ctx(first).lower())
        self.assertIsNone(self.hit("still nothing matches", session="sess-one"))
        self.assertIn("locked-one", self.ctx(self.hit("a new session", session="sess-two")))

    def test_the_unavailable_notice_names_at_most_five_files(self):
        for i in range(1, 8):
            self.lock(self.ins(f"locked-{i}", f"pat{i}zz"))
        ctx = self.ctx(self.hit("no pattern matches this"))
        named = [i for i in range(1, 8) if f"locked-{i}" in ctx]
        self.assertTrue(1 <= len(named) <= 5, named)

    def test_a_folder_that_cannot_be_listed_is_reported_unavailable(self):
        self.ins("pref-a", "boomzz")
        self.lock(self.b.root / "memory" / "insights")
        out = self.hit("boomzz failure")
        self.assertIsNotNone(out)
        self.assertIn("unavailable", self.ctx(out).lower())
        self.assertIn("nothing remembered", self.ctx(out).lower())

    def test_an_internal_error_gives_the_notice_and_exit_zero(self):
        self.ins("pref-a", "boomzz")
        rt = self.b.root / ".brain" / "runtime.nosync"
        rt.mkdir(parents=True, exist_ok=True)
        (rt / "error-recall").write_text("a file where the folder should be", encoding="utf-8")
        out = self.hit("boomzz failure")
        self.assertIsNotNone(out)
        self.assertRegex(out.get("systemMessage", ""), self.NOTICE)

    def test_q6_a_marker_that_cannot_be_read_is_an_internal_error(self):
        self.ins("pref-a", "boomzz")
        self.assertEqual(self.stems(self.hit("boomzz failure", session="sess-one")), ["pref-a"])
        marker = self.b.root / ".brain" / "runtime.nosync" / "error-recall" / "sess-one.json"
        self.assertTrue(marker.is_file())
        self.lock(marker)
        out = self.hit("boomzz failure again", session="sess-one")
        self.assertIsNotNone(out)
        self.assertRegex(out.get("systemMessage", ""), self.NOTICE)

    def test_q6_a_marker_that_cannot_be_written_is_an_internal_error(self):
        self.ins("pref-a", "boomzz")
        folder = self.b.root / ".brain" / "runtime.nosync" / "error-recall"
        folder.mkdir(parents=True, exist_ok=True)
        self.lock(folder, 0o500)  # readable and listable, not writable
        out = self.hit("boomzz failure")
        self.assertIsNotNone(out)
        self.assertRegex(out.get("systemMessage", ""), self.NOTICE)

    def test_settings_register_error_recall_on_failure(self):
        data = json.loads((self.SRC / ".claude" / "settings.json").read_text(encoding="utf-8"))
        groups = (data.get("hooks") or {}).get("PostToolUseFailure", [])
        hits = [g for g in groups if any("error-recall.py" in h.get("command", "") for h in g.get("hooks", []))]
        self.assertTrue(hits, "error-recall.py is not registered on PostToolUseFailure")


class UnavailableNotEmptyTests(unittest.TestCase):
    """Spec D1-D4: a failed recall is reported as unavailable, never as empty."""

    SRC = Path(__file__).resolve().parents[3]
    LINE = re.compile(r"\[memory-rules: (\d+) source\(s\) unavailable: ([^\]]*); rules in them are not loaded, "
                      r"which is not the same as no rules\]")

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_hooks
        self.b = test_hooks.Brain()
        self.restore = []

    def tearDown(self):
        for path, mode in reversed(self.restore):
            try:
                os.chmod(path, mode)
            except OSError:
                pass
        self.b.cleanup()

    # helpers
    def lock(self, path):
        if os.geteuid() == 0:
            self.skipTest("root ignores file modes")
        self.restore.append((path, os.stat(path).st_mode & 0o777))
        os.chmod(path, 0)

    def run_hook(self, script, payload=None, raw=None, args=()):
        data = raw if raw is not None else json.dumps(payload)
        p = subprocess.run([sys.executable, str(self.b.root / ".claude" / "hooks" / script), *args], input=data,
                           capture_output=True, text=True, env=self.b.env(), timeout=30)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out, p.stderr

    def start(self):
        return {"session_id": "sess-S", "hook_event_name": "SessionStart", "source": "startup",
                "cwd": str(self.b.root)}

    def edit_cfg(self, fn):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        s = t.index("\n", t.index("```json")) + 1
        e = t.index("```", s)
        cfg = json.loads(t[s:e])
        fn(cfg)
        c.write_text(t[:s] + json.dumps(cfg, indent=2) + "\n" + t[e:], encoding="utf-8")

    def break_config(self):
        (self.b.root / ".brain" / "config.md").write_text("# config\n\n```json brain-config\n{ not json\n```\n",
                                                           encoding="utf-8")

    def ctx(self, out):
        return (out or {}).get("hookSpecificOutput", {}).get("additionalContext", "")

    def rule(self, stem):
        (self.b.root / "memory" / "insights" / f"{stem}.md").write_text(
            f"---\nid: {stem}\ntype: preference\nstatus: confirmed\ntrust: user-said\ncreated_at: 2026-11-01\n"
            f"index_line: Rule text of {stem}\n---\n\n# Rule {stem}\n", encoding="utf-8")

    def bad_insight(self, stem):
        (self.b.root / "memory" / "insights" / f"{stem}.md").write_bytes(
            b"---\nid: " + stem.encode() + b"\n\xff\xfe\n---\n\n# Broken\n")

    def rules_part(self, part="1"):
        rc, out, err = self.run_hook("memory-rules.py", self.start(), args=(part,))
        self.assertEqual(rc, 0, err)
        return out

    # --- D1 ---------------------------------------------------------------------------------

    def test_unreadable_memory_md_is_noted_and_working_md_still_loads(self):
        self.lock(self.b.root / "memory" / "MEMORY.md")
        rc, out, err = self.run_hook("memory-context.py", self.start())
        self.assertEqual(rc, 0, err)
        ctx = self.ctx(out)
        self.assertIn("MEMORY.md: unavailable, unreadable (PermissionError)", ctx)
        self.assertIn("synthetic goal", ctx)
        self.assertNotIn("prefers concise reports", ctx)
        msg = out.get("systemMessage", "")
        self.assertIn("MEMORY.md", msg)
        self.assertIn("unavailable", msg)

    def test_unreadable_working_md_is_noted_and_memory_md_still_loads(self):
        self.lock(self.b.root / "memory" / "working.md")
        rc, out, err = self.run_hook("memory-context.py", self.start())
        self.assertEqual(rc, 0, err)
        ctx = self.ctx(out)
        self.assertIn("working.md: unavailable, unreadable (PermissionError)", ctx)
        self.assertIn("prefers concise reports", ctx)
        self.assertIn("working.md", out.get("systemMessage", ""))

    def test_a_missing_file_stays_missing(self):
        (self.b.root / "memory" / "working.md").unlink()
        rc, out, err = self.run_hook("memory-context.py", self.start())
        self.assertEqual(rc, 0, err)
        self.assertIn("working.md: missing", self.ctx(out))
        self.assertNotIn("unavailable", self.ctx(out))
        self.assertNotIn("unavailable", out.get("systemMessage", ""))

    # --- D2 ---------------------------------------------------------------------------------

    def check_failure_context(self, out, mem_word):
        self.assertTrue(out.get("systemMessage"), out)
        # answer to Q13: the failure context is a SessionStart additionalContext
        self.assertEqual(out.get("hookSpecificOutput", {}).get("hookEventName"), "SessionStart", out)
        ctx = self.ctx(out).lower()
        self.assertIn("unavailable", ctx, out)
        self.assertIn("empty", ctx, out)
        self.assertIn("memory/memory.md", ctx, out)

    def test_memory_context_failure_says_unavailable_not_empty(self):
        scenarios = {
            "empty stdin": lambda: self.run_hook("memory-context.py", raw=""),
            "invalid stdin": lambda: self.run_hook("memory-context.py", raw="not json"),
            "internal error": lambda: (self.edit_cfg(lambda c: c.setdefault("memory_context", {}).update(
                {"memory_max_lines": "abc"})), self.run_hook("memory-context.py", self.start()))[1],
            "broken config": lambda: (self.break_config(), self.run_hook("memory-context.py", self.start()))[1],
        }
        for name, go in scenarios.items():
            with self.subTest(scenario=name):
                rc, out, err = go()
                self.assertEqual(rc, 0, err)
                self.check_failure_context(out, "memory")
        # today's systemMessage text is kept
        rc, out, _ = self.run_hook("memory-context.py", raw="not json")
        self.assertIn("input non valido", out["systemMessage"])

    def test_memory_rules_failure_says_unavailable_not_empty(self):
        scenarios = {
            "empty stdin": lambda: self.run_hook("memory-rules.py", raw="", args=("1",)),
            "invalid stdin": lambda: self.run_hook("memory-rules.py", raw="not json", args=("1",)),
            "internal error": lambda: (self.edit_cfg(lambda c: c.setdefault("memory_context", {}).update(
                {"total_max_chars": "abc"})), self.run_hook("memory-rules.py", self.start(), args=("1",)))[1],
            "broken config": lambda: (self.break_config(), self.run_hook("memory-rules.py", self.start(), args=("1",)))[1],
        }
        for name, go in scenarios.items():
            with self.subTest(scenario=name):
                rc, out, err = go()
                self.assertEqual(rc, 0, err)
                self.check_failure_context(out, "rules")
        rc, out, _ = self.run_hook("memory-rules.py", raw="not json", args=("1",))
        self.assertIn("input non valido", out["systemMessage"])

    def test_q13_memory_rules_part_two_emits_the_failure_context_too(self):
        scenarios = {
            "empty stdin": lambda: self.run_hook("memory-rules.py", raw="", args=("2",)),
            "invalid stdin": lambda: self.run_hook("memory-rules.py", raw="not json", args=("2",)),
            "internal error": lambda: (self.edit_cfg(lambda c: c.setdefault("memory_context", {}).update(
                {"total_max_chars": "abc"})), self.run_hook("memory-rules.py", self.start(), args=("2",)))[1],
            "broken config": lambda: (self.break_config(), self.run_hook("memory-rules.py", self.start(), args=("2",)))[1],
        }
        for name, go in scenarios.items():
            with self.subTest(scenario=name):
                rc, out, err = go()
                self.assertEqual(rc, 0, err)
                self.check_failure_context(out, "rules")

    # --- D3 ---------------------------------------------------------------------------------

    def test_no_problem_keeps_todays_output(self):
        self.assertEqual(self.rules_part(), {})
        self.rule("rule-1")
        ctx = self.ctx(self.rules_part())
        self.assertIn("Rule text of rule-1", ctx)
        self.assertNotIn("[memory-rules:", ctx)

    def test_missing_memory_md_and_insights_folder_are_not_problems(self):
        (self.b.root / "memory" / "MEMORY.md").unlink()
        shutil.rmtree(self.b.root / "memory" / "insights")
        self.assertEqual(self.rules_part(), {})

    def test_an_undecodable_insight_is_a_problem_and_the_rules_still_load(self):
        self.rule("rule-1")
        self.bad_insight("bad-1")
        out = self.rules_part()
        ctx = self.ctx(out)
        m = self.LINE.search(ctx)
        self.assertIsNotNone(m, ctx)
        self.assertEqual(m.group(1), "1")
        self.assertIn("memory/insights/bad-1.md", m.group(2))
        self.assertIn("Rule text of rule-1", ctx)
        self.assertTrue(out.get("systemMessage"))

    def test_a_problem_is_reported_even_when_no_rule_was_found(self):
        self.bad_insight("bad-1")
        out = self.rules_part()
        self.assertIsNotNone(self.LINE.search(self.ctx(out)), out)
        self.assertTrue(out.get("systemMessage"))

    def test_count_and_names_are_relative_paths_first_five_sorted_then_and_n_more(self):
        # answer to Q14
        for n in range(1, 9):
            self.bad_insight(f"bad-{n}")
            m = self.LINE.search(self.ctx(self.rules_part()))
            with self.subTest(problems=n):
                self.assertIsNotNone(m)
                self.assertEqual(m.group(1), str(n))
                names = m.group(2)
                got = re.findall(r"memory/insights/bad-\d\.md", names)
                self.assertEqual(got, [f"memory/insights/bad-{i}.md" for i in range(1, min(n, 5) + 1)], names)
                self.assertNotIn(str(self.b.root), names)
                if n > 5:
                    self.assertRegex(names, rf"and {n - 5} more\s*$")
                else:
                    self.assertNotIn(" more", names)

    def test_names_of_mixed_problems_are_sorted_relative_paths(self):
        self.bad_insight("bad-1")
        self.lock(self.b.root / "memory" / "MEMORY.md")
        m = self.LINE.search(self.ctx(self.rules_part()))
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "2")
        names = m.group(2)
        self.assertLess(names.index("memory/MEMORY.md"), names.index("memory/insights/bad-1.md"), names)

    def test_a_symlinked_or_oversized_insight_is_skipped_silently(self):
        # answer to Q3 (D3): neither is a problem, even when its bytes could not be decoded
        big = self.b.root / "memory" / "insights" / "big-one.md"
        big.write_bytes(b"---\nid: big-one\n\xff\xfe\n---\n" + b"x" * 70000)
        target = self.b.tmp / "outside.md"
        target.write_bytes(b"---\nid: linked\n\xff\xfe\n---\n")
        try:
            os.symlink(target, self.b.root / "memory" / "insights" / "linked.md")
            os.symlink(self.b.tmp / "missing-target.md", self.b.root / "memory" / "insights" / "dangling.md")
        except OSError:
            self.skipTest("symlinks not available")
        self.assertEqual(self.rules_part(), {})

    def test_an_unreadable_memory_md_is_a_problem(self):
        self.rule("rule-1")
        self.lock(self.b.root / "memory" / "MEMORY.md")
        ctx = self.ctx(self.rules_part())
        m = self.LINE.search(ctx)
        self.assertIsNotNone(m, ctx)
        self.assertEqual(m.group(1), "1")
        self.assertIn("memory/MEMORY.md", m.group(2))
        self.assertIn("Rule text of rule-1", ctx)

    def test_an_insights_folder_that_cannot_be_listed_is_a_problem(self):
        self.lock(self.b.root / "memory" / "insights")
        out = self.rules_part()
        m = self.LINE.search(self.ctx(out))
        self.assertIsNotNone(m, out)
        self.assertEqual(m.group(1), "1")
        self.assertIn("memory/insights", m.group(2))
        self.assertNotIn(str(self.b.root), m.group(2))
        self.assertTrue(out.get("systemMessage"))

    def test_an_unreadable_insight_file_is_a_problem(self):
        self.rule("rule-1")
        self.rule("locked-1")
        self.lock(self.b.root / "memory" / "insights" / "locked-1.md")
        m = self.LINE.search(self.ctx(self.rules_part()))
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "1")
        self.assertIn("memory/insights/locked-1.md", m.group(2))

    def test_part_two_does_not_repeat_the_problem_line(self):
        self.rule("rule-1")
        self.bad_insight("bad-1")
        self.assertIsNotNone(self.LINE.search(self.ctx(self.rules_part("1"))))
        self.assertNotIn("unavailable", json.dumps(self.rules_part("2")))

    # --- D4 ---------------------------------------------------------------------------------

    def lessons_event(self, rel, session="sess-L"):
        return {"session_id": session, "hook_event_name": "PostToolUse", "tool_name": "Read",
                "tool_input": {"file_path": str(self.b.root / rel)}, "cwd": str(self.b.root)}

    def project(self, pid):
        d = self.b.root / "projects" / pid
        d.mkdir(parents=True, exist_ok=True)
        if "/" not in pid:
            (d / "README.md").write_text("# project\n", encoding="utf-8")
        return d / "lessons.md"

    def failed(self, pid, kind):
        return f'Lessons for project {pid} unavailable ({kind}): this is a failed read, not "no lessons".'

    def test_undecodable_lessons_is_reported_and_counts_as_shown(self):
        self.project("p1").write_bytes(b"- a lesson \xff\xfe broken\n")
        ev = self.lessons_event("projects/p1/notes.md")
        rc, out, err = self.run_hook("project-lessons.py", ev)
        self.assertEqual(rc, 0, err)
        self.assertIn(self.failed("p1", "UnicodeDecodeError"), self.ctx(out))
        rc, again, err = self.run_hook("project-lessons.py", ev)
        self.assertEqual(rc, 0, err)
        self.assertIsNone(again)

    def test_unreadable_lessons_names_the_exception_type(self):
        f = self.project("p1")
        f.write_text("- a lesson\n", encoding="utf-8")
        self.lock(f)
        rc, out, err = self.run_hook("project-lessons.py", self.lessons_event("projects/p1/notes.md"))
        self.assertEqual(rc, 0, err)
        self.assertIn(self.failed("p1", "PermissionError"), self.ctx(out))

    def test_a_new_session_is_told_again(self):
        self.project("p1").write_bytes(b"- a lesson \xff\xfe broken\n")
        for session in ("sess-one", "sess-two"):
            rc, out, err = self.run_hook("project-lessons.py", self.lessons_event("projects/p1/notes.md", session))
            self.assertIn(self.failed("p1", "UnicodeDecodeError"), self.ctx(out), session)

    def test_a_group_project_uses_its_full_id(self):
        self.project("grp/sub").write_bytes(b"- a lesson \xff\xfe broken\n")
        rc, out, err = self.run_hook("project-lessons.py", self.lessons_event("projects/grp/sub/notes.md"))
        self.assertIn(self.failed("grp/sub", "UnicodeDecodeError"), self.ctx(out))

    def test_healthy_lessons_show_once_without_the_failure_text(self):
        self.project("p1").write_text("- Keep notes short.\n", encoding="utf-8")
        ev = self.lessons_event("projects/p1/notes.md")
        rc, out, err = self.run_hook("project-lessons.py", ev)
        ctx = self.ctx(out)
        self.assertIn('<project-lessons project="p1">', ctx)
        self.assertIn("Keep notes short.", ctx)
        self.assertNotIn("unavailable", ctx)
        self.assertIsNone(self.run_hook("project-lessons.py", ev)[1])

    def test_a_project_without_lessons_stays_silent(self):
        self.project("p1")
        rc, out, err = self.run_hook("project-lessons.py", self.lessons_event("projects/p1/notes.md"))
        self.assertEqual(rc, 0, err)
        self.assertIsNone(out)


if __name__ == "__main__":
    unittest.main()
