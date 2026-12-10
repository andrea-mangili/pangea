"""Pangea 0.3.68 self-healing update: cases from the code review (rounds 1 and 2).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_pangea_update_selfheal_review.py -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pangea_update as tpu  # noqa: E402
import test_pangea_update_selfheal as ts  # noqa: E402

pu = tpu.pu


class JsonMergeGuardTests(unittest.TestCase):
    def merge(self, o, b, k):
        settled = []
        return pu._jmerge(o, b, k, (), settled), settled

    def test_a_parent_key_the_kernel_dropped_keeps_its_deny_list(self):
        base = {"permissions": {"deny": ["D1"]}, "x": 1}
        out, _ = self.merge(dict(base, own=1), base, {"x": 1})
        self.assertEqual(out["permissions"], {"deny": ["D1"]})

    def test_a_dropped_hooks_event_with_a_guard_entry_stays(self):
        guard = {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 h/agent-guard.py"}]}
        base = {"hooks": {"PreToolUse": [guard]}, "x": 1}
        out, _ = self.merge(dict(base), base, {"hooks": {}, "x": 1})
        self.assertEqual(out["hooks"]["PreToolUse"], [guard])

    def test_a_dropped_hooks_event_without_a_guard_goes(self):
        fmt = {"matcher": "Edit", "hooks": [{"type": "command", "command": "python3 h/fmt.py"}]}
        base = {"hooks": {"PostToolUse": [fmt]}, "x": 1}
        out, _ = self.merge(dict(base), base, {"hooks": {}, "x": 1})
        self.assertEqual(out["hooks"], {})

    def test_a_dropped_plain_key_goes(self):
        base = {"a": 1, "b": 2}
        out, _ = self.merge(dict(base), base, {"a": 1})
        self.assertEqual(out, {"a": 1})

    def test_a_key_both_sides_added_with_different_values_keeps_the_owners_and_reports(self):
        out, settled = self.merge({"n": 1}, {}, {"n": 2})
        self.assertEqual(out, {"n": 1})
        self.assertEqual(settled, [{"path": "n", "owner": 1, "kernel": 2}])


class ReplaceableTests(unittest.TestCase):
    def test_guard_scripts_are_never_replaced(self):
        for rel in (".claude/hooks/agent-guard.py", ".claude/hooks/_lib/shell_guard.py",
                    ".claude/hooks/memory-write-guard.py"):
            self.assertFalse(pu.replaceable(rel), rel)

    def test_security_modules_are_never_replaced(self):
        """Round 2: REVIEW.md's security boundaries without "guard" in the name, and the push pre-checks."""
        for rel in (".claude/hooks/_lib/secret_patterns.py", ".claude/hooks/_lib/approvals.py",
                    ".claude/hooks/approval-grant.py", ".claude/hooks/tools/codex_box.py",
                    ".claude/skills/daily-journal/scripts/brain_push.py", ".github/workflows/ci.sh"):
            self.assertFalse(pu.replaceable(rel), rel)

    def test_no_hook_is_replaced(self):
        """Round 3: hooks are the enforcement layer; redaction and the guards' shared _lib carry no telling name."""
        for rel in (".claude/hooks/a.py", ".claude/hooks/_lib/transcripts.py", ".claude/hooks/_lib/brain_common.py",
                    ".claude/hooks/_lib/agent_memory.py"):
            self.assertFalse(pu.replaceable(rel), rel)

    def test_code_outside_user_data_is_replaceable(self):
        self.assertTrue(pu.replaceable(".claude/skills/s/scripts/a.py"))
        self.assertTrue(pu.replaceable("tools/run.sh"))

    def test_text_that_handles_secrets_marks_security_code(self):
        for text in ("def redact(s):\n", b"SECRET_RE = 1\n", "# never print a Credential\n"):
            self.assertTrue(pu.security_text(text), text)
        for text in ("x = 1\n", b"", None):
            self.assertFalse(pu.security_text(text), text)

    def test_prose_settings_and_user_data_are_not(self):
        for rel in ("AGENTS.md", ".claude/settings.json", ".brain/config.md", "memory/x.py", "wiki/x.sh",
                    "journal/x.py", "raw/x.py"):
            self.assertFalse(pu.replaceable(rel), rel)

    def test_local_copy_names_skip_planned_and_existing(self):
        import datetime as dt
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.py.local-20261210").write_text("x")
            name = pu.local_copy(root, "a.py", dt.date(2026, 12, 10), {"a.py.local-20261210-2": b""})
            self.assertEqual(name, "a.py.local-20261210-3")


class GuardGivesNoWayTests(ts.AcceptanceReleaseFailureTests):
    """An owner's guard script that breaks a release test keeps the owner's text; the failure stands."""

    def test_an_owner_guard_that_breaks_the_tests_stands(self):
        rel = ".claude/hooks/x-guard.py"
        files = {**self.v1, rel: self.A_BASE}
        self.connected(files)
        self.owner_edit(rel, self.A_OWNER)
        head = self.head()
        self.release("1.0.1", {**files, rel: self.A_KERNEL_CLEAN, self.PROBE_REL: self.probe(rel)})
        self.assert_stands(self.update(), rel, self.A_OWNER, head)

    def test_an_owner_script_that_redacts_stands_whatever_its_name(self):
        """Round 3: a skill script that redacts is security code by its text; the owner's version stays."""
        rel = ".claude/skills/s/scripts/fetch.py"
        base = "# redact tokens before printing\n" + self.A_BASE
        owner = base.replace("l1 = 1\n", "l1 = 'OWNERBAD'\n")
        files = {**self.v1, rel: base}
        self.connected(files)
        self.owner_edit(rel, owner)
        head = self.head()
        self.release("1.0.1", {**files, rel: base.replace("l10 = 10\n", "l10 = 100\n"),
                               self.PROBE_REL: self.probe(rel)})
        self.assert_stands(self.update(), rel, owner, head)


class IgnoredKernelFileTests(tpu.PangeaBase):
    """A new kernel file the brain ignores is written but not committed; the update still applies."""

    def test_a_new_kernel_file_the_brain_ignores_does_not_block(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".git/info/exclude").write_text("/.mcp.json\n", encoding="utf-8")
        self.release("1.0.1", {**self.v1, ".mcp.json": "{}\n", ".claude/hooks/a.py": "x = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["ignored"], [".mcp.json"])
        self.assertEqual(self.text(".mcp.json"), "{}\n")
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        tracked = tpu.git(self.brain, "ls-files").split("\n")
        self.assertNotIn(".mcp.json", tracked)
        self.assertEqual(self.lock()["version"], "1.0.1")
        self.assertIn(".mcp.json", tpu.git(self.brain, "log", "-1", "--format=%B"))


class HookGroupMergeTests(unittest.TestCase):
    """Round 2: a hook group both sides extended is merged once, by matcher, never kept twice."""

    def cmd(self, name):
        return {"type": "command", "command": f"python3 .claude/hooks/{name}.py"}

    def test_a_group_both_sides_extended_is_merged_once(self):
        base = {"hooks": {"SessionStart": [{"hooks": [self.cmd("a"), self.cmd("journal-trigger")]}]}}
        ours = {"hooks": {"SessionStart": [{"hooks": [self.cmd("a"), self.cmd("journal-trigger"), self.cmd("mine")]}]}}
        theirs = {"hooks": {"SessionStart": [{"hooks": [self.cmd("a"), self.cmd("journal-trigger"), self.cmd("new")]}]}}
        out = pu._jmerge(ours, base, theirs, (), [])
        groups = out["hooks"]["SessionStart"]
        self.assertEqual(len(groups), 1, groups)
        self.assertEqual([h["command"].split("/")[-1] for h in groups[0]["hooks"]],
                         ["a.py", "journal-trigger.py", "mine.py", "new.py"])

    def test_a_hook_the_kernel_removed_from_an_extended_group_goes(self):
        base = {"hooks": {"Stop": [{"matcher": "", "hooks": [self.cmd("old"), self.cmd("keep")]}]}}
        ours = {"hooks": {"Stop": [{"matcher": "", "hooks": [self.cmd("old"), self.cmd("keep"), self.cmd("mine")]}]}}
        theirs = {"hooks": {"Stop": [{"matcher": "", "hooks": [self.cmd("keep")]}]}}
        out = pu._jmerge(ours, base, theirs, (), [])
        self.assertEqual([h["command"].split("/")[-1] for h in out["hooks"]["Stop"][0]["hooks"]],
                         ["keep.py", "mine.py"])

    def test_groups_by_matcher_keep_owner_order_and_add_kernel_groups(self):
        g = lambda m, *n: {"matcher": m, "hooks": [self.cmd(x) for x in n]}  # noqa: E731
        base = {"hooks": {"PreToolUse": [g("Bash", "b"), g("Edit", "e")]}}
        ours = {"hooks": {"PreToolUse": [g("Edit", "e", "mine"), g("Bash", "b")]}}
        theirs = {"hooks": {"PreToolUse": [g("Bash", "b", "b2"), g("Edit", "e"), g("Write", "w")]}}
        out = pu._jmerge(ours, base, theirs, (), [])["hooks"]["PreToolUse"]
        self.assertEqual([x["matcher"] for x in out], ["Edit", "Bash", "Write"])
        self.assertEqual(out[0], g("Edit", "e", "mine"))
        self.assertEqual(out[1], g("Bash", "b", "b2"))

    def test_a_group_the_kernel_dropped_goes_unless_it_holds_a_guard(self):
        g = lambda m, *n: {"matcher": m, "hooks": [self.cmd(x) for x in n]}  # noqa: E731
        base = {"hooks": {"PreToolUse": [g("Bash", "agent-guard"), g("Edit", "fmt"), g("Read", "r")]}}
        out = pu._jmerge(base, base, {"hooks": {"PreToolUse": [g("Read", "r")]}}, (), [])
        self.assertEqual([x["matcher"] for x in out["hooks"]["PreToolUse"]], ["Bash", "Read"])

    def test_a_repeated_matcher_falls_back_to_item_merge(self):
        dup = [{"matcher": "Bash", "hooks": [self.cmd("x")]}, {"matcher": "Bash", "hooks": [self.cmd("y")]}]
        self.assertIsNone(pu._hook_groups(dup, [], []))


class WithdrawnReleaseTests(tpu.PangeaBase):
    """Round 2: a release tag deleted on the remote is kept only as a merge base, never applied."""

    def test_a_tag_withdrawn_inside_the_delay_is_never_applied(self):
        self.release("1.0.0", self.v1)
        self.install(conf={"pangea": {"auto_update": True, "repo": str(self.repo), "delay_hours": 48}})
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"}, age_hours=1)  # not yet due
        self.assertEqual(self.update()["result"], "up-to-date")  # not due yet; the cache now holds v1.0.1
        self.assertTrue(pu.tag_oid(self.brain / pu.RUNTIME / "repo.git", "v1.0.1", tpu.GIT_ENV))
        tpu.git(self.repo, "tag", "-d", "v1.0.1")  # withdrawn: red CI
        self.now = self.now + tpu.dt.timedelta(days=5)  # past the delay
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertEqual(self.lock()["version"], "1.0.0")


class IgnoredOnAnotherCloneTests(tpu.PangeaBase):
    """Round 2: a locked kernel file the brain ignores, missing on a clone, comes back at the next update."""

    def test_an_ignored_locked_file_missing_here_is_written_again(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".git/info/exclude").write_text("/.mcp.json\n", encoding="utf-8")
        self.release("1.0.1", {**self.v1, ".mcp.json": "{}\n"})
        self.assertEqual(self.update()["result"], "updated")
        (self.brain / ".mcp.json").unlink()  # as on a fresh clone: never committed
        self.release("1.0.2", {**self.v1, ".mcp.json": "{}\n", ".claude/hooks/a.py": "x = 2\n"})
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertIn(".mcp.json", r["added"])
        self.assertEqual(self.text(".mcp.json"), "{}\n")

    def test_a_tracked_locked_file_the_owner_deleted_stays_deleted(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "old.md").unlink()
        self.commit_brain("owner deletes old.md")
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertFalse((self.brain / "old.md").exists())

    def test_a_git_error_in_check_ignore_raises(self):
        with tempfile.TemporaryDirectory() as d:  # not a repository: git exits 128
            env = {**tpu.GIT_ENV, "GIT_CEILING_DIRECTORIES": d}
            with self.assertRaises(RuntimeError):
                pu.ignored_paths(Path(d), ["x"], env)
            self.assertEqual(pu.ignored_paths(Path(d), [], env), set())


def load_tests(loader, tests, pattern):  # only this file's classes, not the imported ones
    suite = unittest.TestSuite()
    for cls in (JsonMergeGuardTests, ReplaceableTests, IgnoredKernelFileTests, HookGroupMergeTests,
                WithdrawnReleaseTests, IgnoredOnAnotherCloneTests):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    suite.addTest(GuardGivesNoWayTests("test_an_owner_guard_that_breaks_the_tests_stands"))
    return suite


if __name__ == "__main__":
    unittest.main()
