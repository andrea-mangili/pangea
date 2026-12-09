"""Tests for turn-scoped approval grants (migration 0006).

Classifier (pure), grant lifecycle through the approval-grant hook, and the
write guard in "deny-unless-approved" mode. Synthetic fixture brain only.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / ".claude" / "hooks" / "_lib"))

from test_hooks import T_MORNING, Brain  # noqa: E402
import approvals  # noqa: E402

CFG = {"approvals": {}}
T_LATER = "2026-09-26T14:30:00+02:00"   # 5 h after T_MORNING: past the 240-minute TTL


class TestClassifier(unittest.TestCase):
    def ok(self, text):
        return approvals.classify_approval(text, CFG)["approved"]

    def test_approvals_seen_today(self):
        for text in ("approvo", "Via", "procedi", "ok", "1. approvo\n2. cioè?\n3. procedi",
                     "approvo tutto, procedi", "non ho capito cosa devo fare io. per il resto ok",
                     "ho avviato lo script, intanto parti con KR1", "confermo", "sì", "ora committa"):
            with self.subTest(text=text):
                self.assertTrue(self.ok(text))

    def test_not_approvals(self):
        for text in ("Ok ma prima serve indagare su come dovrebbe essere un brain di reference",
                     "Aspetta, prima ti incollo il report del Passo 2", "cosa devo fare?",
                     "si può fare in un altro modo secondo te o conviene cambiare approccio",
                     "buongiorno, apriamo il giornale", ""):
            with self.subTest(text=text):
                self.assertFalse(self.ok(text))

    def test_pasted_command_output_is_not_an_answer(self):
        # learn-033: {{OWNER}} pasted Terminal output; unittest's "OK" line granted.
        out = ("warning: .claude/hooks/journal-trigger.py has type 100755, expected 100644\n"
               "Ran 3 tests in 0.693s\n\nOK\n"
               "examined: 165 checks · passed 165 · failed 0\n"
               "[main a71ac2c] journal-trigger: ignore background-task notifications\n"
               " 2 files changed, 108 insertions(+), 1 deletion(-)")
        self.assertFalse(self.ok(out))
        self.assertFalse(self.ok(" M .brain/config.md\n?? .claude/hooks/x.py\nok"))
        res = approvals.classify_approval(out + "\n\napprovo, procedi", CFG)
        self.assertTrue(res["approved"])
        self.assertTrue(res["strong"])

    def test_one_output_like_line_keeps_short_words(self):
        for text in ("warning: lento, ma ok", "ok", "MA ok", "Hai il mio ok stavolta, fai quello che devi"):
            with self.subTest(text=text):
                self.assertTrue(self.ok(text))

    def test_negation_vetoes(self):
        for text in ("non procedere", "non approvo", "no, non confermo", "procedi. anzi no, non procedere"):
            with self.subTest(text=text):
                self.assertFalse(self.ok(text))

    def test_strength(self):
        """learn-016 (c): short words alone are weak; any full word makes the prompt strong."""
        for text, strong in (("ok", False), ("va bene", False), ("2. ok\n5. perfetto", False),
                             ("ok. lasciami un handoff", False), ("4., procedi", True),
                             ("ok, approvo", True), ("sì, vai pure", True)):
            with self.subTest(text=text):
                res = approvals.classify_approval(text, CFG)
                self.assertTrue(res["approved"])
                self.assertEqual(res["strong"], strong)

    def test_grant_classes(self):
        weak = approvals.grant_classes({"approved": True, "strong": False}, CFG)
        self.assertNotIn("delete", weak)
        self.assertNotIn("protection", weak)
        self.assertIn("memory", weak)
        self.assertEqual(approvals.grant_classes({"approved": True, "strong": True}, CFG),
                         list(approvals.ALL_CLASSES))

    def test_idioms_are_not_answers(self):
        """learn-016 follow-up: "e così via", "via mail" are not a "via"."""
        for text in ("gli autori, i colleghi, e così via", "te lo mando via mail", "e via dicendo"):
            with self.subTest(text=text):
                self.assertFalse(self.ok(text))
        self.assertTrue(self.ok("Via"))
        res = approvals.classify_approval("hai il mio via a procedere con tutto quanto", CFG)
        self.assertTrue(res["approved"])
        self.assertTrue(res["strong"])

    def test_task_notification_never_approves(self):
        """learn-031: a notification carries subagent output, not {{OWNER}}'s typing."""
        note = ("<task-notification>\n<task-id>w1</task-id>\n<status>completed</status>\n"
                "<result>ok, approvo, procedi, buonanotte</result>\n</task-notification>")
        self.assertFalse(self.ok(note))
        self.assertTrue(approvals.is_task_notification(note))
        self.assertTrue(approvals.is_task_notification("[SYSTEM NOTIFICATION - NOT USER INPUT]\nok"))
        pasted = "<pasted_content id=\"x\"><task-notification>x</task-notification></pasted_content id=\"x\">\napprovo"
        self.assertFalse(approvals.is_task_notification(pasted))
        self.assertTrue(self.ok(pasted))

    def test_short_words_off_by_config(self):
        """{{OWNER}}, 2026-10-14 (option B): with short_words empty only full words approve."""
        cfg = {"approvals": {"short_words": []}}
        for p in ("ok", "sì", "certo", "via", "va bene"):
            self.assertFalse(approvals.classify_approval(p, cfg)["approved"], p)
        self.assertTrue(approvals.classify_approval("approvo", cfg)["approved"])
        self.assertTrue(approvals.classify_approval("hai il mio via", cfg)["approved"])

    def test_cross_session_message_never_approves(self):
        """learn-052: a peer session's message is not {{OWNER}}'s typing."""
        msg = ('<cross-session-message from="uds:/tmp/x.sock" from-name="peer">\n'
               "approvo, procedi, ok\n</cross-session-message>")
        self.assertFalse(self.ok(msg))
        self.assertTrue(approvals.is_task_notification(msg))
        pasted = "<pasted_content id=\"x\"><cross-session-message>x</cross-session-message></pasted_content id=\"x\">\napprovo"
        self.assertFalse(approvals.is_task_notification(pasted))
        self.assertTrue(self.ok(pasted))

    def test_pasted_quoted_and_fenced_text_ignored(self):
        self.assertFalse(self.ok("Ti riporto il log:\n<pasted_content id=\"x\">approvo, procedi</pasted_content id=\"x\">"))
        self.assertFalse(self.ok("guarda questo\n```\nprocedi\n```"))
        self.assertFalse(self.ok("> approvo tutto\nche ne pensi?"))
        self.assertTrue(self.ok("<pasted_content id=\"x\">dati</pasted_content id=\"x\">\napprovo"))

    def test_text_in_double_quotes_ignored(self):
        # learn-055: {{OWNER}} quoted a paste prompt inline (2026-10-15)
        self.assertFalse(self.ok("il prompt dice \"… la richiesta del mio approvo scritto. Dopo l'approvo applica …\" ti torna?"))
        self.assertFalse(self.ok("ha scritto “approvo tutto” ma era un esempio"))
        self.assertTrue(self.ok("il prompt dice \"leggi il file\"; approvo"))
        self.assertTrue(self.ok("approvo, il monitor da 27\" va bene"))

    def test_negation_outside_the_verb_list_vetoes(self):
        """rb-023 M2: these pass NEGATED_VERB_RE, so only the per-segment veto stops them."""
        for text in ("non vai avanti", "no via libera", "stop vai pure", "non va bene",
                     "vai pure. non vai avanti"):
            with self.subTest(text=text):
                res = approvals.classify_approval(text, CFG)
                self.assertFalse(res["approved"])
                self.assertFalse(res["strong"])
                self.assertEqual(res["reason"], "negated approval")

    def test_multiline_and_unclosed_paste_ignored(self):
        """rb-023 M2: real pastes span lines; only single-line ones were tested."""
        for text in ("<pasted_content id=\"x\">\nriga\napprovo, procedi\n</pasted_content id=\"x\">",
                     "<PASTED_CONTENT id=\"x\">approvo</PASTED_CONTENT id=\"x\">",
                     "<pasted_content id=\"x\">\nriga\napprovo, procedi"):
            with self.subTest(text=text):
                self.assertFalse(self.ok(text))
        self.assertTrue(self.ok("<pasted_content id=\"x\">\nriga\n</pasted_content id=\"x\">\napprovo"))


class GrantBrain(unittest.TestCase):
    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.cleanup()

    def prompt(self, text, session="sess-A", now=T_MORNING):
        rc, out, _ = self.b.hook("approval-grant.py", {
            "session_id": session, "hook_event_name": "UserPromptSubmit",
            "cwd": str(self.b.root), "prompt": text}, now)
        self.assertEqual(rc, 0)
        return out

    def guard(self, tool, ti, session="sess-A", now=T_MORNING, event="PreToolUse"):
        rc, out, _ = self.b.hook("memory-write-guard.py", {
            "session_id": session, "hook_event_name": event, "tool_name": tool, "tool_input": ti}, now)
        self.assertEqual(rc, 0)
        if out is None:
            return None
        return out.get("hookSpecificOutput", {}).get("permissionDecision")

    GATED_CMD = "rm -rf /Users/nobody/outside-brain"

    def edit_gated(self, **kw):
        """An action of the one class that stays gated (delete outside temp and
        the brain root, migration 0040; protection was ungated then)."""
        return self.guard("Bash", {"command": self.GATED_CMD}, **kw)

    def edit_agents(self, **kw):
        return self.guard("Edit", {"file_path": str(self.b.root / "AGENTS.md"),
                                   "old_string": "a", "new_string": "b"}, **kw)

    def grants(self):
        d = self.b.root / ".brain/runtime.nosync/grants"
        return sorted(d.glob("*.json")) if d.is_dir() else []


class TestGuardWithoutGrant(GrantBrain):
    def test_session_temp_delete_needs_no_approval(self):
        """{{OWNER}}, 2026-10-23: test copies and scratch in temp are regenerable."""
        tmp = f"/tmp/claude-{os.getuid()}"
        # /private/tmp is macOS's real path of /tmp; on Linux it does not exist (2026-11-02)
        pre = "/private" if sys.platform == "darwin" else ""
        for cmd in (f"rm -rf {tmp}/x/brain-copy2", f'rm -rf "{pre}{tmp}/brain fixture"*',
                    f"rm -rf {pre}{tmp}/brain\\ fixture* {pre}{tmp}/probe*"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.guard("Bash", {"command": cmd}))
        for cmd in (f"rm -rf {tmp}", f"rm -rf {tmp}/", f"rm -rf {tmp}/../someone", f"rm -rf {tmp}/x; rm -rf wiki",
                    f"rm -rf {tmp}/x wiki", "rm -rf ~/Developer", "rm -rf x/../../wiki"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.guard("Bash", {"command": cmd}), "deny")

    def test_history_rewrite_is_gated_and_ordinary_git_is_not(self):
        """Migration 0054 (coach-brain adopt pilot): force push, history rewrite and ref deletion need
        the owner's approval in the turn, even when the config lists only `delete`; plain
        add/commit/push, pull --rebase and soft resets do not."""
        for cmd in ("git push --force origin main", "git push -f origin main", "git push origin +main",
                    "git push --force-with-lease origin main", "git push origin --delete old",
                    "git push origin :old", "git reset --hard HEAD~2", "git filter-branch --tree-filter x",
                    "git filter-repo --path x", "git branch -D topic", "git tag -d v1",
                    "git -C ../b reset --hard origin/main", "git reflog expire --expire=now --all",
                    "git update-ref -d refs/heads/x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.guard("Bash", {"command": cmd}), "deny")
        for cmd in ("git status", "git log --oneline -5", "git pull --rebase", "git reset --soft HEAD~1",
                    "git reset HEAD file", "git branch -d merged", "git tag -l", "git rebase --abort",
                    "git fetch --no-tags https://x/y.git refs/tags/v1"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.guard("Bash", {"command": cmd}), "deny")

    def test_history_rewrite_survives_quoting_operators_and_options(self):
        """code-reviewer on 0.3.52: a regex missed quoted flags, operators right after a flag,
        --mirror/--prune, global options with a separate value, clusters and other ref movers."""
        for cmd in ("git push --force;git log", "git push -f&&true", "git push -f|cat",
                    'git push origin main "--force"', 'git push origin "+main"',
                    "git push origin '+refs/heads/*:refs/heads/*'", "bash -c 'git push origin main --force'",
                    "git push --mirror origin", "git push --prune origin 'refs/heads/*:refs/heads/*'",
                    "git --work-tree /x reset --hard", "git --namespace n push -f",
                    "git -c alias.p=push p --force", "git config alias.fp 'push --force'",
                    "git branch -Dq x", "git branch --delete --force x", "git branch -f main HEAD~5",
                    "git tag -f v1", "git update-ref refs/heads/main abc123", "git reflog delete HEAD@{1}",
                    "git checkout -B main abc123", "git switch -C main abc123",
                    "echo $(git reset --hard)"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.guard("Bash", {"command": cmd}), "deny")

    def test_wrappers_and_abbreviations_do_not_hide_a_rewrite(self):
        """Second review of 0.3.52: wrapper options and git's abbreviated long options."""
        for cmd in ("git branch --merged | xargs -n1 git branch -D", "time -p git reset --hard HEAD~3",
                    "env -i git push --force origin main", "sudo -u me git reset --hard",
                    "nice git reset --hard", "timeout 60 git branch -D x", "git reset --har HEAD~3",
                    "git push -uvqf origin main", "git branch -qvvD x", "git reset --ha HEAD~3",
                    'git commit -m "x $(git reset --hard)"', "x=`git push -f origin main`",
                    "sh -c 'git branch -D x'",
                    "git tag --del v1", "git branch --del --forc x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.guard("Bash", {"command": cmd}), "deny")

    def test_ordinary_nested_and_read_only_git_passes(self):
        for cmd in ("git push -u origin $(git branch --show-current)", "git tag --sort -taggerdate",
                    "git config --get alias.st", "git config --list", "git switch --force main",
                    'cd "$(git rev-parse --show-toplevel)" && rm -f x', 'cd "$(git rev-parse --show-toplevel)" && ls -d x',
                    "git log $(git merge-base HEAD main)..HEAD --stat -M"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.guard("Bash", {"command": cmd}), "deny")

    def test_words_in_a_message_or_a_search_are_not_a_command(self):
        for cmd in ('git commit -m "guard: gate git reset --hard and git push -f origin"',
                    'grep -rn "git reset --hard" .claude', 'git log -S "git push --force" --oneline',
                    "git branch -a", "git checkout -b topic", "git switch -c topic", "git tag -a v1 -m x",
                    "git push origin HEAD:main", "git push -u origin topic"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.guard("Bash", {"command": cmd}), "deny")

    def test_history_rewrite_passes_with_a_turn_approval(self):
        self.prompt("approvo il force push")
        self.assertIsNone(self.guard("Bash", {"command": "git push --force origin main"}))

    def test_gated_classes_deny(self):
        self.assertEqual(self.edit_gated(), "deny")
        self.assertEqual(self.guard("Bash", {"command": "rm -rf wiki"}), "deny")  # relative: cwd unknown

    def test_protection_ungated_since_0040(self):
        """Hooks, settings and the unsandboxed scripts need no approval ({{OWNER}}, 2026-10-27)."""
        for rel in (".claude/settings.json", ".claude/hooks/x.py",
                    ".claude/skills/daily-journal/scripts/brain_push.py",
                    ".claude/skills/daily-journal/scripts/journal_state.py",
                    ".claude/skills/brain-lint/scripts/brain_lint.py"):
            self.assertIsNone(self.guard("Edit", {"file_path": str(self.b.root / rel),
                                                  "old_string": "a", "new_string": "b"}), rel)

    def test_ungated_classes_pass_and_are_logged(self):
        self.assertIsNone(self.edit_agents())                                   # governance
        self.assertIsNone(self.guard("Bash", {"command": "git commit -m x"}))  # git
        self.assertIsNone(self.guard("Bash", {"command": "git push origin main"}))
        self.assertIsNone(self.guard("Write", {"file_path": str(self.b.root / ".claude/skills/x/SKILL.md"),
                                               "content": "x"}))
        self.assertIsNone(self.guard("Bash", {"command": "python3 .claude/skills/daily-journal/scripts/"
                                                         "journal_state.py reopen 2026-09-26 --confirmed-by-user"}))
        log = self.b.root / ".brain/runtime.nosync/guard/approvals.jsonl"
        rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual({r["decision"] for r in rows}, {"ungated"})
        self.assertIn("AGENTS.md", {r["target"] for r in rows})

    def test_journal_state_by_edit_hard_denied(self):
        self.b.prompt("buongiorno")
        j = str(self.b.journal())
        self.assertEqual(self.guard("Edit", {"file_path": j, "old_string": "status: open",
                                             "new_string": "status: closed"}), "deny")
        self.prompt("approvo")                     # a grant does not open this path
        self.assertEqual(self.guard("Edit", {"file_path": j, "old_string": "status: open",
                                             "new_string": "status: closed"}), "deny")

    def test_ungated_decisions_unchanged(self):
        self.assertIsNone(self.guard("Write", {"file_path": str(self.b.root / "wiki/draft.md"), "content": "x"}))
        self.assertIsNone(self.guard("Bash", {"command": "echo hi > raw/a.md"}))  # heuristic removed (0009)
        self.assertEqual(self.guard("Bash", {"command": "cat " + ".env"}), "deny")

    def test_permission_request_not_denied_by_gate(self):
        self.assertIsNone(self.edit_gated(event="PermissionRequest"))

    def test_deny_message_explains_the_approval(self):
        rc, out, _ = self.b.hook("memory-write-guard.py", {
            "session_id": "sess-A", "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": self.GATED_CMD}})
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("no approval from {{OWNER}} in this turn", reason)
        self.assertIn("class delete", reason)
        self.assertIn("one bare `rm`", reason)  # a chained temp delete is refused: say why, not only "ask"


class TestGrantLifecycle(GrantBrain):
    def test_approval_grants_this_turn_only(self):
        out = self.prompt("approvo, procedi")
        self.assertIn("Approvazione registrata", out["systemMessage"])
        self.assertIsNone(self.edit_gated())
        self.prompt("grazie, ora spiegami il risultato")      # next prompt clears the grant
        self.assertEqual(self.edit_gated(), "deny")
        self.assertEqual(self.grants(), [])

    def test_short_word_grants_nothing(self):
        """{{OWNER}}, 2026-10-14: config short_words is empty, so "ok" alone grants no class."""
        self.assertIsNone(self.prompt("ok. lasciami un handoff"))
        self.assertEqual(self.grants(), [])
        self.assertEqual(self.edit_gated(), "deny")
        self.assertEqual(self.guard("Bash", {"command": "rm -rf wiki"}), "deny")
        self.prompt("va bene, procedi")                       # a full word grants all classes
        self.assertIsNone(self.edit_gated())

    def test_grant_bound_to_session(self):
        self.prompt("approvo", session="sess-A")
        self.assertEqual(self.edit_gated(session="sess-B"), "deny")
        self.assertIsNone(self.edit_gated(session="sess-A"))

    def test_grant_expires(self):
        self.prompt("approvo")
        self.assertEqual(self.edit_gated(now=T_LATER), "deny")

    def test_tampered_grant_rejected(self):
        self.prompt("approvo")
        (p,) = self.grants()
        g = json.loads(p.read_text(encoding="utf-8"))
        g["expires_at"] = "2099-01-01T00:00:00+00:00"
        p.write_text(json.dumps(g), encoding="utf-8")
        self.assertEqual(self.edit_gated(), "deny")

    def test_forged_grant_file_rejected(self):
        d = self.b.root / ".brain/runtime.nosync/grants"
        d.mkdir(parents=True, exist_ok=True)
        (d / "forged.json").write_text('{"classes": ["protection"]}', encoding="utf-8")
        self.assertEqual(self.edit_gated(), "deny")

    def reseal(self, changes, drop=()):
        """Change the session's grant and recompute its checksum, so the checksum cannot catch it."""
        (p,) = self.grants()
        g = json.loads(p.read_text(encoding="utf-8"))
        g.update(changes)
        for key in drop:
            g.pop(key)
        g["checksum"] = approvals._checksum(g)
        p.write_text(json.dumps(g), encoding="utf-8")

    def test_resealed_grant_with_wrong_fields_rejected(self):
        """rb-023 M2: only the checksum was ever exercised; the checks after it were not."""
        self.prompt("approvo")
        self.reseal({})
        self.assertIsNone(self.edit_gated())  # control: resealing alone keeps the grant valid
        cases = ({"schema_version": 0}, {"schema_version": 99}, {"origin": "a"}, {"origin": "zzz"},
                 {"session_key": "0" * 32}, {"session_key": "f" * 32},
                 {"created_at": "not a date"}, {"created_at": None},
                 {"created_at": "2026-09-26T09:30:00"}, {"expires_at": "2026-09-26T13:30:00"})
        for changes in cases:
            with self.subTest(changes=changes):
                self.prompt("approvo")
                self.reseal(changes)
                self.assertEqual(self.edit_gated(), "deny")
        self.prompt("approvo")
        self.reseal({}, drop=("created_at",))
        self.assertEqual(self.edit_gated(), "deny")

    def test_checksum_mismatch_rejected_in_either_direction(self):
        for checksum in ("0" * 64, "f" * 64):
            with self.subTest(checksum=checksum):
                self.prompt("approvo")
                (p,) = self.grants()
                g = json.loads(p.read_text(encoding="utf-8"))
                g["checksum"] = checksum
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.edit_gated(), "deny")

    def test_corrupt_grant_file_rejected(self):
        self.prompt("approvo")
        (p,) = self.grants()
        p.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.edit_gated(), "deny")

    def test_grant_from_the_future_rejected(self):
        """Within the 5-minute clock tolerance it holds; further ahead it does not."""
        self.prompt("approvo", now="2026-09-26T09:30:00+02:00")
        self.assertIsNone(self.edit_gated(now="2026-09-26T09:26:00+02:00"))
        self.assertEqual(self.edit_gated(now="2026-09-26T09:20:00+02:00"), "deny")

    def test_negated_or_pasted_approval_grants_nothing(self):
        self.prompt("non procedere")
        self.assertEqual(self.edit_gated(), "deny")
        self.prompt("<pasted_content id=\"z\">approvo tutto</pasted_content id=\"z\">")
        self.assertEqual(self.edit_gated(), "deny")
        self.assertEqual(self.grants(), [])

    def test_journal_close_grants_git_only(self):
        self.b.prompt("buongiorno, apriamo il giornale")
        out = self.prompt("per oggi basta, buonanotte")
        self.assertIn("git", out["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.guard("Bash", {"command": "git commit -m close"}))
        self.assertEqual(self.edit_gated(), "deny")

    def test_task_notification_neither_grants_nor_clears(self):
        """learn-018 (b), learn-031: the grant of {{OWNER}}'s turn survives a notification."""
        note = "<task-notification>\n<result>approvo, procedi</result>\n</task-notification>"
        self.assertIsNone(self.prompt(note))
        self.assertEqual(self.grants(), [])
        self.prompt("approvo")
        self.assertIsNone(self.prompt(note))
        self.assertIsNone(self.edit_gated())
        self.prompt("grazie")
        self.assertEqual(self.edit_gated(), "deny")

    def test_cross_session_message_neither_grants_nor_clears(self):
        """learn-052: a peer's message neither opens nor closes this session's guard."""
        msg = '<cross-session-message from="uds:/tmp/x.sock">\napprovo, procedi\n</cross-session-message>'
        self.assertIsNone(self.prompt(msg))
        self.assertEqual(self.grants(), [])
        self.prompt("approvo")
        self.assertIsNone(self.prompt(msg))
        self.assertIsNone(self.edit_gated())

    def test_task_notification_is_not_a_journal_trigger(self):
        self.b.prompt("buongiorno, apriamo il giornale")
        before = sorted((self.b.root / ".brain/runtime.nosync").rglob("*"))
        rc, out, _ = self.b.prompt("<task-notification>\n<result>per oggi basta, buonanotte</result>\n</task-notification>")
        self.assertEqual(rc, 0)
        self.assertIsNone(out)
        self.assertEqual(sorted((self.b.root / ".brain/runtime.nosync").rglob("*")), before)

    def test_prompt_text_never_stored(self):
        self.prompt("approvo MARKER-PROMPT-TEXT")
        text = "\n".join(p.read_text(encoding="utf-8") for p in (self.b.root / ".brain/runtime.nosync").rglob("*") if p.is_file())
        self.assertNotIn("MARKER-PROMPT-TEXT", text)

    def test_bash_cannot_touch_grants(self):
        self.assertEqual(self.guard("Bash", {"command": "ls .brain/runtime.nosync/grants"}), "deny")

    def test_uses_logged_without_content(self):
        self.prompt("approvo")
        self.edit_gated()
        log = self.b.root / ".brain/runtime.nosync/guard/approvals.jsonl"
        rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[-1]["decision"], "allowed-by-grant")
        self.assertEqual(rows[-1]["target"], "Bash: " + self.GATED_CMD)

    def test_ask_mode_disables_grants(self):
        self.b.set_approvals_mode("ask")
        self.assertIsNone(self.prompt("approvo"))
        self.assertEqual(self.grants(), [])
        self.assertEqual(self.edit_gated(), "ask")


if __name__ == "__main__":
    unittest.main()
