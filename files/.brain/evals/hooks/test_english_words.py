"""English approval words and day triggers in ordinary text, and memory-context's visible messages (0.3.70).

Cases from the review of the neutral-text change: each one granted, closed the day or crashed before the fix.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))
import approvals  # noqa: E402
import cloud_catchup  # noqa: E402
import journal_triggers  # noqa: E402
import test_hooks  # noqa: E402
from brain_common import load_config  # noqa: E402


class EnglishApprovalTests(unittest.TestCase):
    def refused(self, *prompts):
        for p in prompts:
            with self.subTest(prompt=p):
                self.assertFalse(approvals.classify_approval(p, {})["approved"])

    def test_curly_apostrophe_negates(self):
        self.refused("Don’t do it", "don’t approve", "don’t proceed", "please don’t go ahead")

    def test_other_negations(self):
        self.refused("I can't approve this", "we cannot proceed", "I won't approve this", "I haven't approved it",
                     "it isn't approved", "before you proceed, show me the diff", "finish without approve")

    def test_inside_a_sentence_or_question(self):
        self.refused("why did you do it?", "should I proceed?", "is it approved?", "the confirm button is broken",
                     "confirm button is missing", "I'll do it myself", "proceed?", "I asked how you do it",
                     "where did it go", "is it fine")

    def test_italian_fine_is_not_the_english_word(self):
        """Review round 2 (R4.3): "fine" is also Italian; before the fix "fine giornata" granted the weak classes."""
        self.refused("fine giornata", "fine sessione", "fine settimana", "fine lavoro")
        for p in ("fine", "fine by me", "fine thanks", "Fine!"):
            with self.subTest(prompt=p):
                self.assertTrue(approvals.classify_approval(p, {})["approved"])

    def test_a_request_to_the_agent_is_not_an_approval(self):
        """Review round 2: before the fix these were strong grants (every class, delete and history included)."""
        self.refused("can you confirm the push went through", "please confirm the backup exists",
                     "can you do it", "will you proceed with the tests")

    def test_quoted_and_code(self):
        self.refused("the button says 'approve'", "'approve'", "`confirm`", "run `confirm now`", "open confirm.py")

    def test_plain_instructions_still_grant(self):
        for p in ("go ahead", "ok go ahead", "yes, do it", "let's do it", "please proceed", "you can proceed",
                  "1. approve", "I confirm", "go ahead with the plan", "Looks good, go ahead. Any questions?",
                  "Don’t worry about the name; go ahead"):
            with self.subTest(prompt=p):
                r = approvals.classify_approval(p, {})
                self.assertTrue(r["approved"] and r["strong"], r)

    def test_italian_question_and_sentence_unchanged(self):
        for p in ("procedi?", "il piano lo approvo"):
            with self.subTest(prompt=p):
                self.assertTrue(approvals.classify_approval(p, {})["strong"])


class EnglishCloseTests(unittest.TestCase):
    def kind(self, text):
        return journal_triggers.classify(text, load_config(SRC)["journal"])["kind"]

    def test_good_night_as_a_thing_or_a_report(self):
        for t in ("the baby finally had a good night", "I told them good night", "add a button that says good night",
                  "I won’t be saying good night", "I don’t want to say good night"):
            with self.subTest(text=t):
                self.assertEqual(self.kind(t), "none")

    def test_real_goodbyes_still_close(self):
        for t in ("good night", "done for today, good night!", "The tests pass. Good night", "thanks and good night"):
            with self.subTest(text=t):
                self.assertEqual(self.kind(t), "close")


class MemoryContextMessageTests(unittest.TestCase):
    def brain(self, lang):
        b = test_hooks.Brain()
        self.addCleanup(b.cleanup)
        p = b.root / ".brain/config.md"
        t = p.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config[ \t]*\n)(.*?)(\n```)", t, re.S)
        d = json.loads(m.group(2))
        d["conversation_language"] = lang
        p.write_text(t[:m.start(2)] + json.dumps(d, ensure_ascii=False) + t[m.end(2):], encoding="utf-8")
        return b

    def test_inbox_message_in_both_languages(self):
        for lang, want in (("it", "📥 inbox: 1 file da sistemare"), ("en", "📥 inbox: 1 files to sort")):
            with self.subTest(lang=lang):
                b = self.brain(lang)
                (b.root / "inbox").mkdir(exist_ok=True)
                (b.root / "inbox/report.pdf").write_text("x", encoding="utf-8")
                out = b.hook("memory-context.py", {"session_id": "s1", "hook_event_name": "SessionStart",
                                                   "source": "startup", "cwd": str(b.root)})[1]
                self.assertIn(want, out["systemMessage"])
                self.assertIn("additionalContext", out["hookSpecificOutput"])

    def start(self, b):
        return b.hook("memory-context.py", {"session_id": "s1", "hook_event_name": "SessionStart",
                                            "source": "startup", "cwd": str(b.root)})[1]

    def test_memory_warnings_follow_the_language_and_the_model_note_stays_english(self):
        def long(b, n, width):
            (b.root / "memory/MEMORY.md").write_text("\n".join("x" * width for _ in range(n)), encoding="utf-8")

        def link(b):
            p = b.root / "memory/MEMORY.md"
            p.rename(b.root / "memory/real.md")
            p.symlink_to(b.root / "memory/real.md")

        cases = (
            ("limits", lambda b: long(b, 400, 3), "truncated to limits",
             {"it": "MEMORY.md tagliato ai limiti (", "en": "MEMORY.md truncated to limits ("}),
            ("budget", lambda b: long(b, 190, 90), "truncated to the session budget",
             {"it": "MEMORY.md tagliato al limite di avvio di ", "en": "MEMORY.md truncated to the session budget of "}),
            ("symlink", link, "MEMORY.md: ", {"it": "MEMORY.md ", "en": "MEMORY.md "}),
        )
        for name, make, model, want in cases:
            for lang in ("it", "en"):
                with self.subTest(case=name, lang=lang):
                    b = self.brain(lang)
                    make(b)
                    out = self.start(b)
                    self.assertIn(want[lang], out["systemMessage"])
                    self.assertIn(model, out["hookSpecificOutput"]["additionalContext"])
                    if lang == "it":
                        self.assertNotRegex(out["systemMessage"], r"truncated|lines loaded|MEMORY\.md: ")

    def test_a_missing_file_alone_is_not_shown(self):
        b = self.brain("it")
        (b.root / "memory/working.md").unlink()
        self.assertNotIn("working.md", self.start(b).get("systemMessage", ""))

    def test_invalid_input_is_said_not_raised(self):
        b = self.brain("it")
        p = subprocess.run([sys.executable, str(b.root / ".claude/hooks/memory-context.py")], input="{ not json",
                           capture_output=True, text=True, cwd=b.root, timeout=60)
        self.assertNotIn("Traceback", p.stderr)
        self.assertIn("memoria non caricata", p.stdout.encode().decode("unicode_escape", "ignore") + p.stdout)


class CloudMessageTests(unittest.TestCase):
    """The cloud start message has one text per outcome in each language."""

    BASE = {"state": "done", "merged": [], "conflicts": [], "failed": [], "late": []}
    CASES = (
        ({"state": "on-main"}, "Questa sessione è su main", "This session is on main"),
        ({"state": "no-branch"}, "Nessun branch corrente", "No current branch"),
        ({"state": "fetch-failed"}, "Catch-up non possibile", "Catch-up not possible"),
        (dict(BASE), "Nessun branch di sessioni precedenti", "No earlier session branch"),
        (dict(BASE, merged=["origin/claude/a"]), "precedenti: origin/claude/a.", "branches: origin/claude/a."),
        (dict(BASE, late=["origin/claude/a"]), "mancanza di tempo", "lack of time"),
        (dict(BASE, conflicts=["origin/claude/a", "origin/claude/b"]), "un conflitto: origin/claude/a, origin/claude/b",
         "a conflict: origin/claude/a, origin/claude/b"),
        (dict(BASE, failed=[{"ref": "origin/claude/a", "reason": "boom {x}"}]), "rifiutato il merge: origin/claude/a (boom {x})",
         "refused the merge: origin/claude/a (boom {x})"),
        (dict(BASE, failed=[{"ref": "origin/claude/a", "reason": cloud_catchup.TIMED_OUT}]),
         "tempo scaduto; se git dice", "timed out; if git says"),
    )

    def test_each_outcome_in_both_languages(self):
        for result, it, en in self.CASES:
            with self.subTest(en=en):
                mit = cloud_catchup.message(result, {"conversation_language": "it"})
                men = cloud_catchup.message(result, {"conversation_language": "en"})
                self.assertIn(it, mit)
                self.assertIn("Sessione cloud", mit)
                self.assertNotIn(en, mit)
                self.assertIn(en, men)
                self.assertIn("Cloud session", men)
                self.assertNotIn(it, men)
                self.assertEqual(cloud_catchup.message(result, {}), mit)  # no key: Italian


class LanguageAfterUpdateTests(unittest.TestCase):
    """The updater merges the release config ("en") before the steps run; the step restores Italian."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        sys.path.insert(0, str(SRC / ".claude/skills/daily-journal/scripts"))
        import upgrade_steps
        self.steps = upgrade_steps
        self.git("init", "-q")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args], check=True,
                       capture_output=True, timeout=60)

    def config(self, lang, tag=None):
        p = self.root / ".brain/config.md"
        p.parent.mkdir(exist_ok=True)
        key = f'  "conversation_language": "{lang}",\n' if lang else ""
        p.write_text(f'```json brain-config\n{{\n{key}  "schema_version": 1\n}}\n```\n', encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "c")
        if tag:
            self.git("tag", tag)
        return p

    def run_step(self):
        return self.steps.conversation_language(self.root, False, [])

    def test_key_brought_by_the_update_becomes_italian(self):
        self.config(None, "pangea-before-v0.3.70")
        p = self.config("en")
        self.assertEqual(self.run_step()["paths"], [".brain/config.md"])
        self.assertIn('"conversation_language": "it"', p.read_text(encoding="utf-8"))

    def test_key_chosen_before_the_update_stays(self):
        self.config("en", "pangea-before-v0.3.71")
        p = self.config("en")
        self.assertEqual(self.run_step()["paths"], [])
        self.assertIn('"conversation_language": "en"', p.read_text(encoding="utf-8"))

    def test_newest_restore_tag_decides(self):
        self.config(None, "pangea-before-v0.3.9")
        self.config("en", "pangea-before-v0.3.70")
        p = self.config("en")
        self.run_step()
        self.assertIn('"conversation_language": "en"', p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
