"""Cloud mode, mutation-tester round 1 (2026-12-09): tests written from requirement.md (R3.3, R5) to kill
survivors on cloud-push-guard.py and _lib/cloud_catchup.py. Locked acceptance classes are not edited."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest import mock

SRC = next(p for p in Path(__file__).resolve().parents
           if (p / "AGENTS.md").is_file() and (p / ".brain" / "config.md").is_file())
sys.path.insert(0, str(SRC / ".brain" / "evals" / "hooks"))
sys.path.insert(0, str(SRC / ".claude" / "hooks" / "_lib"))

import test_cloud_mode_hooks as acc  # noqa: E402
import test_cloud_mode_review1 as rev  # noqa: E402
import cloud_catchup as cc  # noqa: E402

GITENV = acc.GITENV


EN = {"conversation_language": "en"}


class PushGuardMutationTests(rev._helpers_only(acc.AcceptanceCloudPushGuardTests)):
    """R3.3: more shell shapes that update main; and shapes that do not."""

    DENY_ON_SESSION = (
        "git -C . push origin main",
        "git -c user.name=x push origin main",
        "git --no-pager push origin main",
        "git push -o skip origin main",
        "git push --push-option=x origin main",
        "git push >/dev/null origin main",
        "git push 2>/dev/null origin main",
        "git && git push origin main",
        "git --version; git push origin main",
        "git --no-pager; git push origin main",
        "eval \"git push origin main\"",
        "sh -c; git push origin main",
        "env -S; git push origin main",
        "env -S 'git push origin main'",
        "env --split-string 'git push origin main'",
        "env --split-string='X=1 git push origin main'",
        "env -S'git push origin main'",
        "echo \"$(echo $(git push origin main))\"",
        "echo \"unterminated; git push origin main",
    )
    DENY_ON_MAIN = (
        "git push origin HEAD",
        "git push origin @",
        "git push origin 2>&1",
        "git push 2>&1",
    )
    ALLOW_ON_SESSION = (
        "git push origin claude/foo > main",
        "env A=1 echo \"git push origin main\"",
        "eval eval eval eval git push origin claude/foo",
    )

    def test_denies_more_shapes_on_a_session_branch(self):
        self.on("claude/foo")
        for command in self.DENY_ON_SESSION:
            with self.subTest(command=command):
                self.denied(command)

    def test_denies_head_pushes_and_bare_pushes_with_redirects_on_main(self):
        self.on("main")
        for command in self.DENY_ON_MAIN:
            with self.subTest(command=command):
                self.denied(command)

    def test_allows_session_branch_pushes_on_main_and_non_pushes(self):
        """R3.3: only pushes that update main are denied; an explicit session-branch refspec does not,
        even when the current branch is main."""
        self.on("main")
        self.allowed("git push origin claude/foo")
        self.allowed("git push -u origin claude/foo:claude/foo")

    def test_allows_things_that_only_mention_main(self):
        self.on("claude/foo")
        for command in self.ALLOW_ON_SESSION:
            with self.subTest(command=command):
                self.allowed(command)

    def test_deeply_nested_unreadable_push_is_denied(self):
        """Docstring rule (fail closed): a push nested five evals deep cannot be read and is denied."""
        self.on("claude/foo")
        self.denied("eval eval eval eval eval git push origin claude/foo")

    def raw(self, payload_obj=None, stdin=None):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.b.root), CLAUDE_CODE_REMOTE="true")
        text = stdin if stdin is not None else json.dumps(payload_obj)
        p = subprocess.run([acc.PY, str(self.b.root / ".claude" / "hooks" / self.HOOK)], input=text,
                           capture_output=True, text=True, env=env, cwd=str(self.b.root), timeout=60)
        return p.returncode, p.stdout.strip()

    def test_never_fails_the_tool_call_on_odd_input(self):
        """Docstring: the hook never blocks on its own error; it exits 0 with no deny."""
        for obj in ({"tool_name": "Bash", "tool_input": {"command": 123}, "cwd": str(self.b.root)},
                    {"tool_name": "Bash", "tool_input": {"command": ["git", "push", "origin", "main"]}},
                    {"tool_name": "Bash", "tool_input": "git push origin main"},
                    [1, 2]):
            with self.subTest(obj=obj):
                rc, out = self.raw(obj)
                self.assertEqual(rc, 0)
                self.assertNotIn("deny", out)
        rc, out = self.raw(stdin="not json at all")
        self.assertEqual(rc, 0)
        self.assertNotIn("deny", out)


# ---------------------------------------------------------------------------
class CatchUpUnitTests(unittest.TestCase):
    """R5.1-R5.5 on cloud_catchup directly, with a bare origin and a session clone."""

    def g(self, cwd, *args, when=None):
        env = dict(os.environ, **GITENV)
        if when:
            env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="catchup unit "))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.dict(os.environ, GITENV)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.origin = self.tmp / "origin.git"
        self.g(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.seed = self.tmp / "seed"
        self.g(self.tmp, "init", "-q", "-b", "main", str(self.seed))
        self.g(self.seed, "remote", "add", "origin", str(self.origin))
        (self.seed / "shared.md").write_text("base\n")
        self.g(self.seed, "add", "-A")
        self.g(self.seed, "commit", "-q", "-m", "base", when="2019-01-01T00:00:00+0000")
        self.g(self.seed, "push", "-q", "origin", "main")
        self.root = self.tmp / "root"
        self.g(self.tmp, "clone", "-q", str(self.origin), str(self.root))
        self.g(self.root, "checkout", "-q", "-b", "claude/mine")

    def publish(self, name, files, when):
        self.g(self.seed, "checkout", "-q", "-B", name, "main")
        for rel, text in files.items():
            (self.seed / rel).write_text(text)
        self.g(self.seed, "add", "-A")
        self.g(self.seed, "commit", "-q", "-m", f"work {name}", when=when)
        sha = self.g(self.seed, "rev-parse", "HEAD")
        self.g(self.seed, "push", "-q", "origin", name)
        self.g(self.seed, "checkout", "-q", "main")
        return sha

    def test_session_refs_names_refs_and_order(self):
        sha_b = self.publish("claude/b", {"b.md": "b\n"}, "2020-01-01T00:00:00+0000")
        sha_a = self.publish("claude/a", {"a.md": "a\n"}, "2021-01-01T00:00:00+0000")
        self.g(self.root, "fetch", "-q", "origin", "+refs/heads/claude/*:refs/remotes/origin/claude/*")
        rows = cc.session_refs(self.root)
        self.assertEqual([r["branch"] for r in rows], ["claude/b", "claude/a"])
        self.assertEqual([r["ref"] for r in rows], ["origin/claude/b", "origin/claude/a"])
        self.assertEqual([r["sha"] for r in rows], [sha_b, sha_a])

    def test_detached_head_is_reported_not_crashed(self):
        self.g(self.root, "checkout", "-q", "--detach")
        out = cc.catch_up(self.root)
        self.assertIsInstance(out, dict)
        self.assertEqual(out["state"], "no-branch")
        self.assertEqual(out["merged"], [])

    def test_time_left_counts_down_from_the_deadline(self):
        with mock.patch.object(cc, "_deadline", [1000.0]), mock.patch.object(cc.time, "monotonic", return_value=990.0):
            self.assertEqual(cc._time_left(), 10.0)

    def test_merge_starts_at_the_reserve_and_not_below(self):
        self.publish("claude/older", {"older.md": "x\n"}, "2020-01-01T00:00:00+0000")
        with mock.patch.object(cc, "_time_left", return_value=float(cc.MERGE_RESERVE)):
            out = cc.catch_up(self.root)
        self.assertEqual(out["merged"], ["origin/claude/older"])
        self.assertEqual(out["late"], [])

    def test_below_the_reserve_nothing_merges_and_the_branches_are_late(self):
        self.publish("claude/older", {"older.md": "x\n"}, "2020-01-01T00:00:00+0000")
        with mock.patch.object(cc, "_time_left", return_value=cc.MERGE_RESERVE - 0.5):
            out = cc.catch_up(self.root)
        self.assertEqual(out["merged"], [])
        self.assertEqual(out["late"], ["origin/claude/older"])

    def test_after_a_git_timeout_later_branches_are_late_not_tried(self):
        self.publish("claude/one", {"one.md": "1\n"}, "2020-01-01T00:00:00+0000")
        self.publish("claude/two", {"two.md": "2\n"}, "2021-01-01T00:00:00+0000")
        calls = []

        def boom(root, sha):
            calls.append(sha)
            raise subprocess.TimeoutExpired("git", 1)

        with mock.patch.object(cc, "contains", side_effect=boom):
            out = cc.catch_up(self.root)
        self.assertEqual(len(calls), 1)
        self.assertEqual([f["ref"] for f in out["failed"]], ["origin/claude/one"])
        self.assertIn("timed out", out["failed"][0]["reason"])
        self.assertEqual(out["late"], ["origin/claude/two"])

    def test_a_refused_merge_is_a_failure_with_git_first_line(self):
        self.publish("claude/older", {"older.md": "theirs\n"}, "2020-01-01T00:00:00+0000")
        (self.root / "older.md").write_text("untracked local file\n")
        out = cc.catch_up(self.root)
        self.assertEqual(out["conflicts"], [])
        self.assertEqual(out["merged"], [])
        self.assertEqual(len(out["failed"]), 1)
        reason = out["failed"][0]["reason"]
        self.assertEqual(out["failed"][0]["ref"], "origin/claude/older")
        self.assertIn("untracked", reason.lower())
        self.assertNotIn("\n", reason)
        self.assertLessEqual(len(reason), 160)

    def test_branch_already_contained_is_skipped_silently(self):
        """R5.1 'whose tip it does not already contain': a contained branch is not listed as merged."""
        sha = self.publish("claude/older", {"older.md": "x\n"}, "2020-01-01T00:00:00+0000")
        self.g(self.root, "fetch", "-q", "origin")
        self.g(self.root, "merge", "-q", "--no-edit", sha)
        out = cc.catch_up(self.root)
        self.assertEqual((out["merged"], out["conflicts"], out["failed"], out["late"]), ([], [], [], []))

    def test_conflict_is_aborted_listed_and_leaves_the_branch_as_it_was(self):
        """R5.2."""
        self.publish("claude/older", {"shared.md": "theirs\n"}, "2020-01-01T00:00:00+0000")
        (self.root / "shared.md").write_text("mine\n")
        self.g(self.root, "commit", "-q", "-am", "mine")
        head = self.g(self.root, "rev-parse", "HEAD")
        out = cc.catch_up(self.root)
        self.assertEqual(out["conflicts"], ["origin/claude/older"])
        self.assertEqual(out["failed"], [])
        self.assertEqual(out["merged"], [])
        self.assertEqual(self.g(self.root, "rev-parse", "HEAD"), head)
        self.assertEqual(self.g(self.root, "status", "--porcelain"), "")

    def test_on_main_nothing_is_merged_and_state_is_reported(self):
        """R5.4."""
        self.publish("claude/older", {"older.md": "x\n"}, "2020-01-01T00:00:00+0000")
        self.g(self.root, "checkout", "-q", "main")
        head = self.g(self.root, "rev-parse", "HEAD")
        out = cc.catch_up(self.root)
        self.assertEqual(out["state"], "on-main")
        self.assertEqual(out["merged"], [])
        self.assertEqual(self.g(self.root, "rev-parse", "HEAD"), head)

    def test_fetch_failure_is_reported_not_raised(self):
        """R5.5."""
        self.g(self.root, "remote", "set-url", "origin", str(self.tmp / "does-not-exist.git"))
        out = cc.catch_up(self.root)
        self.assertEqual(out["state"], "fetch-failed")
        self.assertIn("Catch-up not possible", cc.message(out, EN))

    def test_message_reports_each_outcome_and_the_empty_case_only_when_empty(self):
        base = {"state": "done", "merged": [], "conflicts": [], "failed": [], "late": []}
        empty = cc.message(dict(base), EN)
        self.assertIn("No earlier session branch", empty)
        cases = {
            "late": ({"late": ["origin/claude/x"]}, ["origin/claude/x", "lack of time"]),
            "merged": ({"merged": ["origin/claude/y"]}, ["origin/claude/y", "Merged"]),
            "conflicts": ({"conflicts": ["origin/claude/z"]}, ["origin/claude/z", "git show"]),
            "failed": ({"failed": [{"ref": "origin/claude/w", "reason": "boom"}]},
                       ["origin/claude/w", "boom", "refused"]),
        }
        for name, (extra, needles) in cases.items():
            with self.subTest(case=name):
                msg = cc.message(dict(base, **extra), EN)
                for needle in needles:
                    self.assertIn(needle, msg)
                self.assertNotIn("No earlier session branch", msg)


if __name__ == "__main__":
    unittest.main()
