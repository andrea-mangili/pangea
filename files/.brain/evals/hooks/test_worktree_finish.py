"""Tests for git-work's worktree_finish.py (Pangea item 32): parallel work in a git worktree is
merged back into main only when it rebases clean and, if it touches tested code, a full suite
passed on exactly its files.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_worktree_finish.py" -v

Each test builds a throwaway repository with `git worktree add` in a temp folder (the brain
itself never runs that: Claude Code creates its worktrees).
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

HERE = Path(__file__).resolve().parent
BRAIN = HERE.parents[1].parent
sys.path.insert(0, str(BRAIN / ".claude" / "skills" / "git-work" / "scripts"))
sys.path.insert(0, str(BRAIN / ".claude" / "skills" / "brain-lint" / "scripts"))

import worktree_finish as wf  # noqa: E402
import test_run  # noqa: E402

IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
         "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args, check=True):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=check,
                          env={**os.environ, **IDENT})


class Repo:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wt-finish-"))
        self.main = self.tmp / "brain"
        self.main.mkdir()
        (self.main / ".gitignore").write_text(".brain/runtime.nosync/\n.claude/worktrees/\n", encoding="utf-8")
        (self.main / "wiki").mkdir()
        (self.main / "wiki" / "a.md").write_text("a\n", encoding="utf-8")
        (self.main / ".claude").mkdir()
        (self.main / ".claude" / "tool.py").write_text("x = 1\n", encoding="utf-8")
        git(self.main, "init", "-b", "main")
        git(self.main, "add", "-A")
        git(self.main, "commit", "-m", "base")

    def worktree(self, name="task"):
        path = self.main / ".claude" / "worktrees" / name
        git(self.main, "worktree", "add", "-b", f"worktree-{name}", str(path), "main")
        return path

    def commit(self, where, rel, text, msg="change"):
        p = where / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        git(where, "add", "--", rel)
        git(where, "commit", "-m", msg)

    def tip(self, ref):
        return git(self.main, "rev-parse", ref).stdout.strip()

    def suite_pass(self, wt, ok=True):
        """Record a full suite run of the worktree's files, as test_run.py would."""
        conf = test_run.read_conf(wt)
        ledger = wt / test_run.LEDGER
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"full": True, "ok": ok, "hash": test_run.content_hash(wt, conf)}) + "\n")

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.r = Repo()
        self.addCleanup(self.r.close)


class Ready(Base):
    def test_content_only_change_is_ready_without_suite(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "ready", res)
        self.assertEqual(res["suite"], "not-needed")
        stamp = json.loads((wt / wf.STAMP).read_text(encoding="utf-8"))
        self.assertEqual(stamp["tip"], self.r.tip("worktree-task"))
        self.assertEqual(stamp["branch"], "worktree-task")
        self.assertEqual(stamp["base"], self.r.tip("main"))

    def test_main_checkout_is_not_a_worktree(self):
        self.assertEqual(wf.ready(self.r.main)["state"], "not-worktree")

    def test_uncommitted_change_refused(self):
        wt = self.r.worktree()
        (wt / "wiki" / "a.md").write_text("dirty\n", encoding="utf-8")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "dirty")
        self.assertIn("wiki/a.md", res["detail"])
        self.assertFalse((wt / wf.STAMP).exists())

    def test_untracked_file_counts_as_dirty(self):
        wt = self.r.worktree()
        (wt / "wiki" / "new.md").write_text("n\n", encoding="utf-8")
        self.assertEqual(wf.ready(wt)["state"], "dirty")

    def test_rebases_onto_moved_main(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        self.r.commit(self.r.main, "wiki/c.md", "c\n")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "ready", res)
        base = self.r.tip("main")
        self.assertEqual(git(wt, "merge-base", "--is-ancestor", base, "HEAD", check=False).returncode, 0)

    def test_conflict_aborts_rebase_and_keeps_branch(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/a.md", "from worktree\n")
        before = self.r.tip("worktree-task")
        self.r.commit(self.r.main, "wiki/a.md", "from main\n")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "conflict", res)
        self.assertEqual(self.r.tip("worktree-task"), before)
        self.assertEqual(git(wt, "status", "--porcelain").stdout, "")
        self.assertFalse((wt / ".git").is_dir() and (wt / ".git" / "rebase-merge").exists())
        self.assertFalse((wt / wf.STAMP).exists())

    def test_tested_code_needs_a_full_pass(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "tests", res)
        self.assertFalse((wt / wf.STAMP).exists())

    def test_tested_code_with_full_pass_is_ready(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        self.r.suite_pass(wt)
        res = wf.ready(wt)
        self.assertEqual(res["state"], "ready", res)
        self.assertEqual(res["suite"], "passed")

    def test_failed_full_run_is_not_enough(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        self.r.suite_pass(wt, ok=False)
        self.assertEqual(wf.ready(wt)["state"], "tests")

    def test_pass_on_older_files_is_not_enough(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        self.r.suite_pass(wt)
        self.r.commit(wt, ".claude/tool.py", "x = 3\n")
        self.assertEqual(wf.ready(wt)["state"], "tests")

    def test_rebase_that_changes_tested_files_needs_a_new_pass(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        self.r.suite_pass(wt)
        self.r.commit(self.r.main, ".claude/other.py", "y = 1\n")
        self.assertEqual(wf.ready(wt)["state"], "tests")

    def test_moving_a_tested_file_out_of_scope_needs_a_pass(self):
        wt = self.r.worktree()
        (wt / "archive").mkdir()
        git(wt, "mv", ".claude/tool.py", "archive/tool.py")
        git(wt, "commit", "-m", "move")
        self.assertEqual(wf.ready(wt)["state"], "tests")

    def test_no_commits_is_nothing_to_merge(self):
        wt = self.r.worktree()
        self.assertEqual(wf.ready(wt)["state"], "empty")


class Merge(Base):
    def ready_wt(self, rel="wiki/b.md"):
        wt = self.r.worktree()
        self.r.commit(wt, rel, "b\n")
        self.assertEqual(wf.ready(wt)["state"], "ready")
        return wt

    def test_fast_forward_merge(self):
        wt = self.ready_wt()
        tip = self.r.tip("worktree-task")
        res = wf.merge(self.r.main, wt)
        self.assertEqual(res["state"], "merged", res)
        self.assertEqual(self.r.tip("main"), tip)
        self.assertEqual((self.r.main / "wiki" / "b.md").read_text(encoding="utf-8"), "b\n")

    def test_never_a_merge_commit(self):
        wt = self.ready_wt()
        wf.merge(self.r.main, wt)
        parents = git(self.r.main, "rev-list", "--parents", "-n", "1", "main").stdout.split()
        self.assertEqual(len(parents), 2)

    def test_without_stamp_not_ready(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        before = self.r.tip("main")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "not-ready")
        self.assertEqual(self.r.tip("main"), before)

    def test_commit_after_ready_is_refused(self):
        wt = self.ready_wt()
        self.r.commit(wt, "wiki/d.md", "d\n")
        before = self.r.tip("main")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "changed")
        self.assertEqual(self.r.tip("main"), before)

    def test_dirty_worktree_refused(self):
        wt = self.ready_wt()
        (wt / "wiki" / "b.md").write_text("edited\n", encoding="utf-8")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "dirty")

    def test_main_moved_after_ready_is_stale(self):
        wt = self.ready_wt()
        self.r.commit(self.r.main, "wiki/c.md", "c\n")
        before = self.r.tip("main")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "stale")
        self.assertEqual(self.r.tip("main"), before)

    def test_parallel_session_uncommitted_file_blocks(self):
        wt = self.ready_wt()
        (self.r.main / "wiki" / "b.md").write_text("peer is writing this\n", encoding="utf-8")
        before = self.r.tip("main")
        res = wf.merge(self.r.main, wt)
        self.assertEqual(res["state"], "blocked", res)
        self.assertEqual(self.r.tip("main"), before)
        self.assertEqual((self.r.main / "wiki" / "b.md").read_text(encoding="utf-8"), "peer is writing this\n")

    def test_parallel_session_other_files_left_alone(self):
        wt = self.ready_wt()
        (self.r.main / "wiki" / "a.md").write_text("peer edit\n", encoding="utf-8")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "merged")
        self.assertEqual((self.r.main / "wiki" / "a.md").read_text(encoding="utf-8"), "peer edit\n")

    def test_main_checkout_on_another_branch_blocks(self):
        wt = self.ready_wt()
        git(self.r.main, "checkout", "-b", "side")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "blocked")
        self.assertNotEqual(self.r.tip("main"), self.r.tip("worktree-task"))

    def test_stamp_from_another_branch_refused(self):
        wt = self.ready_wt()
        stamp = json.loads((wt / wf.STAMP).read_text(encoding="utf-8"))
        stamp["branch"] = "worktree-other"
        (wt / wf.STAMP).write_text(json.dumps(stamp), encoding="utf-8")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "changed")

    def test_merges_the_checked_commit_not_a_same_named_tag(self):
        wt = self.ready_wt()
        tip = self.r.tip("worktree-task")
        git(self.r.main, "checkout", "-q", "-b", "other", tip)
        self.r.commit(self.r.main, "wiki/evil.md", "unchecked\n")
        git(self.r.main, "tag", "worktree-task")
        git(self.r.main, "checkout", "-q", "main")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "merged")
        self.assertEqual(self.r.tip("main"), tip)
        self.assertFalse((self.r.main / "wiki" / "evil.md").exists())

    def test_hand_written_stamp_without_tests_refused(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        tip = self.r.tip("worktree-task")
        p = wt / wf.STAMP
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"branch": "worktree-task", "tip": tip}), encoding="utf-8")
        before = self.r.tip("main")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "tests")
        self.assertEqual(self.r.tip("main"), before)

    def test_tested_change_with_pass_merges(self):
        wt = self.r.worktree()
        self.r.commit(wt, ".claude/tool.py", "x = 2\n")
        self.r.suite_pass(wt)
        self.assertEqual(wf.ready(wt)["state"], "ready")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "merged")

    def test_merge_twice_is_harmless(self):
        wt = self.ready_wt()
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "merged")
        self.assertEqual(wf.merge(self.r.main, wt)["state"], "done")


class Pending(Base):
    def test_lists_unmerged_worktrees(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        b = self.r.worktree("beta")
        self.r.commit(b, "wiki/y.md", "y\n")
        self.r.commit(b, "wiki/z.md", "z\n")
        wf.ready(b)
        self.r.worktree("gamma")  # no commits: not listed
        rows = {p["branch"]: p for p in wf.pending(self.r.main)}
        self.assertEqual(set(rows), {"worktree-alpha", "worktree-beta"})
        self.assertEqual(rows["worktree-alpha"]["ahead"], 1)
        self.assertFalse(rows["worktree-alpha"]["ready"])
        self.assertEqual(rows["worktree-beta"]["ahead"], 2)
        self.assertTrue(rows["worktree-beta"]["ready"])
        self.assertEqual(Path(rows["worktree-beta"]["path"]).resolve(), b.resolve())

    def test_merged_worktree_drops_out(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        wf.ready(wt)
        wf.merge(self.r.main, wt)
        self.assertEqual(wf.pending(self.r.main), [])

    def test_ready_only_when_stamp_matches_tip(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        wf.ready(wt)
        self.r.commit(wt, "wiki/c.md", "c\n")
        self.assertFalse(wf.pending(self.r.main)[0]["ready"])


class Auto(Base):
    def test_merges_ready_keeps_others_with_reason(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        b = self.r.worktree("beta")
        self.r.commit(b, "wiki/y.md", "y\n")
        merged, kept = wf.auto(self.r.main, {})
        self.assertEqual(merged, ["worktree-alpha"])
        self.assertEqual([k["branch"] for k in kept], ["worktree-beta"])
        self.assertEqual(kept[0]["state"], "not-ready")
        self.assertEqual(self.r.tip("main"), self.r.tip("worktree-alpha"))

    def test_second_ready_branch_goes_stale_after_first_merge(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        b = self.r.worktree("beta")
        self.r.commit(b, "wiki/y.md", "y\n")
        wf.ready(b)
        merged, kept = wf.auto(self.r.main, {})
        self.assertEqual(merged, ["worktree-alpha"])
        self.assertEqual([(k["branch"], k["state"]) for k in kept], [("worktree-beta", "stale")])

    def test_switch_off_merges_nothing(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        before = self.r.tip("main")
        merged, kept = wf.auto(self.r.main, {"worktrees": {"auto_merge": False}})
        self.assertEqual(merged, [])
        self.assertEqual(kept[0]["state"], "auto-merge off")
        self.assertEqual(self.r.tip("main"), before)

    def test_session_inside_a_worktree_merges_nothing(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        b = self.r.worktree("beta")
        before = self.r.tip("main")
        self.assertEqual(wf.auto(b, {}), ([], []))
        self.assertEqual(self.r.tip("main"), before)

    def test_no_worktrees_nothing_to_say(self):
        self.assertEqual(wf.auto(self.r.main, {}), ([], []))

    def test_summary_line(self):
        self.assertIsNone(wf.summary([], []))
        line = wf.summary(["worktree-alpha"], [{"branch": "worktree-beta", "state": "stale", "ahead": 1}])
        self.assertIn("worktree-alpha", line)
        self.assertIn("worktree-beta", line)
        self.assertIn("stale", line)


def _journal_auto():
    import importlib.util
    spec = importlib.util.spec_from_file_location("journal_auto_wt", BRAIN / ".claude" / "hooks" / "journal-auto.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HookBase(Base):
    """A throwaway brain with the git-work script, and journal-auto loaded."""

    def setUp(self):
        super().setUp()
        self.ja = _journal_auto()
        scripts = self.r.main / ".claude" / "skills" / "git-work" / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy(BRAIN / ".claude" / "skills" / "git-work" / "scripts" / "worktree_finish.py", scripts)


class SessionStart(HookBase):
    """journal-auto.merge_worktrees: the session-start wiring."""

    def test_merges_and_says_so_in_italian(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        b = self.r.worktree("beta")
        self.r.commit(b, "wiki/y.md", "y\n")
        note, line = self.ja.merge_worktrees(self.r.main, {})
        self.assertEqual(note, "1 lavori paralleli riuniti, 1 lavori paralleli in attesa")
        self.assertIn("worktree-alpha", line)
        self.assertIn("worktree-beta", line)
        self.assertEqual(self.r.tip("main"), self.r.tip("worktree-alpha"))

    def test_nothing_pending_says_nothing(self):
        self.assertIsNone(self.ja.merge_worktrees(self.r.main, {}))

    def test_brain_without_the_script_is_skipped(self):
        shutil.rmtree(self.r.main / ".claude" / "skills")
        self.assertIsNone(self.ja.merge_worktrees(self.r.main, {}))

    def test_failure_never_stops_session_start(self):
        from unittest import mock
        with mock.patch.object(wf, "auto", side_effect=RuntimeError("boom")):
            note, line = self.ja.merge_worktrees(self.r.main, {})
        self.assertEqual(note, "lavori paralleli non controllati")
        self.assertIn("RuntimeError", line)

    def test_switch_off_from_config(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        before = self.r.tip("main")
        note, _ = self.ja.merge_worktrees(self.r.main, {"worktrees": {"auto_merge": False}})
        self.assertEqual(note, "1 lavori paralleli in attesa")
        self.assertEqual(self.r.tip("main"), before)


class Cli(Base):
    def test_cli_ready_and_merge(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        script = BRAIN / ".claude" / "skills" / "git-work" / "scripts" / "worktree_finish.py"
        p = subprocess.run([sys.executable, str(script), "ready"], cwd=str(wt), capture_output=True, text=True,
                           env={**os.environ, **IDENT})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["state"], "ready")
        p = subprocess.run([sys.executable, str(script), "merge", str(wt)], cwd=str(self.r.main),
                           capture_output=True, text=True, env={**os.environ, **IDENT})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["state"], "merged")

    def test_cli_refusal_exits_nonzero(self):
        wt = self.r.worktree()
        script = BRAIN / ".claude" / "skills" / "git-work" / "scripts" / "worktree_finish.py"
        p = subprocess.run([sys.executable, str(script), "ready"], cwd=str(wt), capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["state"], "empty")


class MutationGaps(Base):
    """Tests from the mutation-tester run (2026-11-26), written from the design, not the output."""

    def test_detached_head_is_not_a_worktree(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        git(wt, "checkout", "--detach")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "not-worktree")
        self.assertIn("detached", res["detail"])

    def test_git_status_failure_counts_as_dirty(self):
        from unittest import mock
        wt = self.r.worktree()
        real = wf._git

        def fake(cwd, *args):
            if args and args[0] == "status":
                return subprocess.CompletedProcess(args, 128, "", "boom")
            return real(cwd, *args)

        with mock.patch.object(wf, "_git", fake):
            self.assertTrue(wf._dirty(wt))
            self.r.commit(wt, "wiki/b.md", "b\n")
            res = wf.ready(wt)
        self.assertEqual(res["state"], "dirty")
        self.assertFalse((wt / wf.STAMP).exists())

    def test_dirty_detail_names_at_most_ten_files(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        for i in range(11):
            (wt / f"u{i:02d}.txt").write_text("x\n", encoding="utf-8")
        res = wf.ready(wt)
        self.assertEqual(res["state"], "dirty")
        named = res["detail"].split(": ", 1)[1].split(", ")
        self.assertEqual(len(named), 10)

    def test_failed_rebase_abort_reports_conflict_mid_rebase(self):
        from unittest import mock
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        real = wf._git

        def fake(cwd, *args):
            if args[:1] == ("rebase",):
                return subprocess.CompletedProcess(args, 1, "", "no")
            return real(cwd, *args)

        with mock.patch.object(wf, "_git", fake):
            res = wf.ready(wt)
        self.assertEqual(res["state"], "conflict")
        self.assertIn("mid-rebase", res["detail"])

    def test_is_linked_false_when_only_git_dir_is_known(self):
        from unittest import mock
        wt = self.r.worktree()
        real = wf._out

        def fake(cwd, *args):
            return "" if args[-1] == "--git-common-dir" else real(cwd, *args)

        with mock.patch.object(wf, "_out", fake):
            self.assertIs(wf._is_linked(wt), False)

    def test_usage_exit_64_and_pending_cli(self):
        script = BRAIN / ".claude" / "skills" / "git-work" / "scripts" / "worktree_finish.py"
        env = {**os.environ, **IDENT}
        for args in ([], ["ready", "x"], ["merge"], ["pending", "x"], ["bogus"]):
            p = subprocess.run([sys.executable, str(script), *args], cwd=str(self.r.main),
                               capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 64, args)
            self.assertIn("usage", p.stderr)
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        p = subprocess.run([sys.executable, str(script), "pending"], cwd=str(self.r.main),
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)
        rows = json.loads(p.stdout)
        self.assertEqual([r["branch"] for r in rows], ["worktree-task"])
        self.assertEqual(rows[0]["ahead"], 1)

    def test_pending_from_inside_a_worktree_lists_the_others(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        b = self.r.worktree("beta")
        self.r.commit(b, "wiki/y.md", "y\n")
        self.assertEqual([r["branch"] for r in wf.pending(a)], ["worktree-beta"])

    def test_summary_exact_pieces(self):
        line = wf.summary(["worktree-a", "worktree-b"], [{"branch": "worktree-c", "state": "stale", "ahead": 3}])
        self.assertIn("worktree-a, worktree-b", line)
        self.assertIn("worktree-c (stale, 3 commits ahead)", line)
        self.assertIn("not pushed", line)
        only_kept = wf.summary([], [{"branch": "worktree-c", "state": "stale"}])
        self.assertIn("worktree-c (stale, ? commits ahead)", only_kept)
        self.assertNotIn("merged into main", only_kept)

    def test_only_false_switches_auto_merge_off(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        merged, kept = wf.auto(self.r.main, {"worktrees": {"auto_merge": 0}})
        self.assertEqual((merged, kept), (["worktree-alpha"], []))

    def test_stamp_that_is_not_a_proper_object_is_not_ready(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        p = wt / wf.STAMP
        p.parent.mkdir(parents=True, exist_ok=True)
        for text in ("[1]", "not json", json.dumps({"branch": "worktree-task", "tip": 5})):
            p.write_text(text, encoding="utf-8")
            self.assertEqual(wf.merge(self.r.main, wt)["state"], "not-ready", text)

    def test_scope_matching_is_by_folder(self):
        self.assertTrue(wf._in_scope(".claude/x.py", [".claude/"]))
        self.assertTrue(wf._in_scope(".claude", [".claude"]))
        self.assertFalse(wf._in_scope(".claudex/x.py", [".claude"]))
        self.assertFalse(wf._in_scope("wiki/a.md", [".claude", ".brain/evals"]))

    def test_ready_removes_old_stamp_on_refusal(self):
        wt = self.r.worktree()
        self.r.commit(wt, "wiki/b.md", "b\n")
        self.assertEqual(wf.ready(wt)["state"], "ready")
        (wt / "wiki" / "a.md").write_text("dirty\n", encoding="utf-8")
        self.assertEqual(wf.ready(wt)["state"], "dirty")
        self.assertFalse((wt / wf.STAMP).exists())


class SessionStartGaps(HookBase):
    """merge_worktrees cases the mutation-tester named but could not reach."""

    def test_merged_only_note(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        note, _ = self.ja.merge_worktrees(self.r.main, {})
        self.assertEqual(note, "1 lavori paralleli riuniti")

    def test_config_that_is_not_a_mapping_counts_as_empty(self):
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        wf.ready(a)
        note, _ = self.ja.merge_worktrees(self.r.main, None)
        self.assertEqual(note, "1 lavori paralleli riuniti")

    def test_summary_failure_is_caught_too(self):
        from unittest import mock
        a = self.r.worktree("alpha")
        self.r.commit(a, "wiki/x.md", "x\n")
        with mock.patch.object(wf, "summary", side_effect=ValueError("boom")):
            note, line = self.ja.merge_worktrees(self.r.main, {})
        self.assertEqual(note, "lavori paralleli non controllati")
        self.assertIn("ValueError", line)


if __name__ == "__main__":
    unittest.main()
