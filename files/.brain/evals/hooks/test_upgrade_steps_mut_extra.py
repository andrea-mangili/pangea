"""Extra tests for upgrade_steps.py, written from migration 0071 and the module docstring
(mutation-tester, Pangea 0.3.64 release pass). Unit level: the module is loaded in
process; the memory scripts are fakes whose behaviour a control file sets, so every
argument, message and path the step handles can be checked exactly.

Run from the brain root:
    python3 .brain/evals/hooks/test_upgrade_steps_mut_extra.py
"""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / ".claude/skills/daily-journal/scripts/upgrade_steps.py"
sys.path.insert(0, str(REPO / ".claude/hooks/_lib"))
_spec = importlib.util.spec_from_file_location("upgrade_steps_under_test", SCRIPT)
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)
import lock  # noqa: E402

FAKE = '''import json, os, sys
from pathlib import Path
name = Path(__file__).name
root = Path(sys.argv[sys.argv.index("--root") + 1])
ctl = root / ".ctl"
with open(ctl / "calls.log", "a", encoding="utf-8") as f:
    f.write(json.dumps([name, sys.argv[1:], os.path.realpath(os.getcwd())]) + "\\n")
cp = ctl / (name + ".json")
c = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {}
dry = name == "memory_archive.py" and "--apply" not in sys.argv
if not dry:
    for a, b in c.get("rename", []):
        (root / b).parent.mkdir(parents=True, exist_ok=True)
        os.rename(root / a, root / b)
    for rel, t in c.get("write", {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(t, encoding="utf-8")
sys.stdout.write(c.get("dry_out", c.get("out", "")) if dry else c.get("out", ""))
sys.stderr.write(c.get("err", ""))
sys.exit(c.get("rc", 0))
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="upg mut ")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        env.start()
        self.addCleanup(env.stop)
        self.root = self.tmp / "b"
        (self.root / ".brain").mkdir(parents=True)
        shutil.copy2(REPO / ".brain/config.md", self.root / ".brain/config.md")
        self.w(".gitignore", ".brain/runtime.nosync/\n.ctl/\n__pycache__/\n")
        self.g("init", "-q")
        self.commit("base")

    def g(self, *args, root=None):
        return subprocess.run(["git", "-C", str(root or self.root), *args], check=True, capture_output=True,
                              text=True, timeout=60).stdout

    def w(self, rel, text=""):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def commit(self, msg):
        self.g("add", "-A")
        self.g("commit", "-q", "-m", msg, "--allow-empty")

    def head(self):
        return self.g("rev-parse", "HEAD").strip()

    def head_files(self):
        return set(self.g("ls-tree", "-r", "--name-only", "HEAD").split("\n")) - {""}

    def staged(self):
        return sorted(x for x in self.g("diff", "--cached", "--no-renames", "--name-only").split("\n") if x)

    def gpg_fails(self, on=True):
        self.g("config", "commit.gpgsign", "true" if on else "false")
        self.g("config", "gpg.program", "/usr/bin/false")


class ChangedUnderTest(Base):
    def test_every_kind_of_change_is_listed_with_both_sides_of_a_rename(self):
        for rel in ("a.txt", "c.txt", "d.txt", "dir/old.txt", "z.txt"):
            self.w(rel, rel)
        self.commit("files")
        self.w("a.txt", "changed")
        (self.root / "c.txt").unlink()
        self.g("mv", "d.txt", "e.txt")
        self.w("new/b.txt", "n")
        self.w("sp ace.txt", "s")
        self.w("z.txt", "changed too")
        self.assertEqual(M.changed_under(self.root, "."),
                         sorted(["a.txt", "c.txt", "d.txt", "e.txt", "new/b.txt", "sp ace.txt", "z.txt"]))

    def test_only_the_asked_folder_is_looked_at_and_nested_untracked_files_are_named(self):
        self.w("keep/x.txt", "x")
        self.w("keep/deep/y.txt", "y")
        self.w("other.txt", "o")
        self.assertEqual(M.changed_under(self.root, "keep"), ["keep/deep/y.txt", "keep/x.txt"])

    def test_a_clean_tree_gives_nothing(self):
        self.assertEqual(M.changed_under(self.root, "."), [])

    def test_the_result_is_sorted_and_unique(self):
        self.w("b.txt", "b")
        self.w("a.txt", "a")
        self.assertEqual(M.changed_under(self.root, "."), ["a.txt", "b.txt"])


class SmallHelpersTest(Base):
    def test_in_head_is_true_only_for_committed_files(self):
        self.w("t.txt", "t")
        self.commit("t")
        self.w("u.txt", "u")
        self.assertIs(M.in_head(self.root, "t.txt"), True)
        self.assertIs(M.in_head(self.root, "u.txt"), False)
        self.assertIs(M.in_head(self.root, "nope.txt"), False)

    def test_git_raises_by_default_and_returns_when_told_not_to(self):
        with self.assertRaises(subprocess.CalledProcessError):
            M.git(self.root, "cat-file", "-e", "HEAD:nope")
        self.assertNotEqual(M.git(self.root, "cat-file", "-e", "HEAD:nope", check=False).returncode, 0)
        self.assertEqual(M.git(self.root, "rev-parse", "HEAD").stdout.strip(), self.head())

    def test_mem_rel_follows_the_config_and_drops_trailing_slashes(self):
        self.assertEqual(M.mem_rel(self.root), "memory")
        cfg = self.root / ".brain/config.md"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace('"memory": "memory"', '"memory": "notes//"'),
                       encoding="utf-8")
        self.assertEqual(M.mem_rel(self.root), "notes")

    def test_read_done_survives_missing_broken_and_wrong_shaped_files(self):
        self.assertEqual(M.read_done(self.root), {"steps": []})
        for text in ("{not json", "[]", '{"steps": "x"}', '{"other": 1}', '"str"', ""):
            self.w(M.DONE, text)
            self.assertEqual(M.read_done(self.root), {"steps": []}, text)
        self.w(M.DONE, '{"steps": [{"id": "a"}], "extra": 1}')
        self.assertEqual(M.read_done(self.root), {"steps": [{"id": "a"}], "extra": 1})

    def test_read_done_does_not_swallow_a_directory(self):
        (self.root / M.DONE).mkdir(parents=True)
        self.assertEqual(M.read_done(self.root), {"steps": []})


class UndoTest(Base):
    def test_generated_files_go_back_and_the_rest_stays(self):
        self.w("memory/README.md", "committed map\n")
        self.w("memory/topics/old.md", "committed topic\n")
        self.w(M.DONE, '{"steps": [{"id": "old"}]}\n')
        self.w("memory/candidates/.gitkeep", "")
        self.commit("state")
        self.w("memory/README.md", "edited\n")
        self.w("memory/topics/old.md", "edited\n")
        self.w("memory/topics/new.md", "new\n")
        self.w(M.DONE, '{"steps": [{"id": "old"}, {"id": "x"}]}\n')
        (self.root / "memory/candidates/.gitkeep").unlink()
        self.w("memory/archive/m.md", "moved\n")
        self.w("other.txt", "keep me\n")
        self.g("add", "-A")
        M.undo(self.root, ["memory/archive/m.md", "other.txt", "memory/candidates/.gitkeep", M.DONE,
                           "memory/README.md"])
        self.assertEqual(self.staged(), [])
        self.assertEqual((self.root / "memory/README.md").read_text(), "committed map\n")
        self.assertEqual((self.root / "memory/topics/old.md").read_text(), "committed topic\n")
        self.assertFalse((self.root / "memory/topics/new.md").exists())
        self.assertEqual(json.loads((self.root / M.DONE).read_text())["steps"], [{"id": "old"}])
        self.assertTrue((self.root / "memory/candidates/.gitkeep").exists())
        self.assertEqual((self.root / "memory/archive/m.md").read_text(), "moved\n")  # moves stay for `pending`
        self.assertEqual((self.root / "other.txt").read_text(), "keep me\n")

    def test_a_new_generated_file_is_removed(self):
        self.w("memory/README.md", "new map\n")
        self.w(M.DONE, "{}\n")
        M.undo(self.root, ["memory/README.md", M.DONE])
        self.assertFalse((self.root / "memory/README.md").exists())
        self.assertFalse((self.root / M.DONE).exists())

    def test_files_written_by_a_killed_script_are_found_even_if_never_reported(self):
        self.w("memory/topics/stray.md", "half written\n")
        self.w("memory/README.md", "half\n")
        M.undo(self.root, [])
        self.assertFalse((self.root / "memory/topics/stray.md").exists())
        self.assertFalse((self.root / "memory/README.md").exists())

    def test_a_brain_without_readable_config_falls_back_to_memory(self):
        self.w("memory/README.md", "committed\n")
        self.commit("readme")
        (self.root / ".brain/config.md").unlink()
        self.w("memory/README.md", "edited\n")
        self.w("memory/topics/t.md", "t\n")
        M.undo(self.root, ["memory/README.md", "memory/topics/t.md"])
        self.assertEqual((self.root / "memory/README.md").read_text(), "committed\n")
        self.assertFalse((self.root / "memory/topics/t.md").exists())

    def test_it_never_raises_outside_a_git_repository(self):
        d = self.tmp / "plain"
        (d / "memory").mkdir(parents=True)
        (d / "memory/README.md").write_text("x")
        M.undo(d, ["memory/README.md"])
        self.assertFalse((d / "memory/README.md").exists())


class RunTest(Base):
    def steps(self, *pairs):
        p = mock.patch.object(M, "STEPS", list(pairs))
        p.start()
        self.addCleanup(p.stop)

    def test_a_step_is_committed_with_its_paths_and_the_record_only(self):
        self.w("other.txt", "v1")
        self.commit("other")
        self.w("other.txt", "v2 uncommitted")
        self.w("stranger.txt", "untracked")
        calls = []

        def fn(root, dry, touched):
            calls.append((root, dry, list(touched)))
            (root / "x.txt").write_text("x")
            return {"paths": ["x.txt"], "notes": ["a", "b"]}

        self.steps(("s1", fn))
        before = self.head()
        out = M.run(str(self.root))
        self.assertEqual(out, {"ran": [{"id": "s1", "paths": ["x.txt"], "notes": ["a", "b"]}],
                               "waiting": [], "deferred": [], "failed": []})
        self.assertEqual(calls, [(self.root, False, [])])
        self.assertNotEqual(self.head(), before)
        self.assertEqual(self.g("rev-list", "--count", "HEAD").strip(), "3")
        self.assertEqual(self.g("log", "-1", "--format=%s").strip(), "upgrade: s1 (one-time step)")
        self.assertEqual(self.g("log", "-1", "--format=%b").strip(), "a; b")
        self.assertEqual(sorted(self.g("show", "--name-only", "--format=", "HEAD").split()),
                         [M.DONE, "x.txt"])
        text = (self.root / M.DONE).read_text(encoding="utf-8")
        data = json.loads(text)
        self.assertEqual(text, json.dumps(data, indent=1) + "\n")
        self.assertEqual([s["id"] for s in data["steps"]], ["s1"])
        at = data["steps"][0]["at"]
        self.assertRegex(at, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertIsNotNone(dt.datetime.fromisoformat(at).tzinfo)
        self.assertEqual((self.root / "other.txt").read_text(), "v2 uncommitted")
        self.assertIn("other.txt", self.g("status", "--porcelain"))
        self.assertIn("stranger.txt", self.g("status", "--porcelain"))
        # recorded: the next run does nothing
        out = M.run(self.root)
        self.assertEqual(out, {"ran": [], "waiting": [], "deferred": [], "failed": []})
        self.assertEqual(len(calls), 1)

    def test_a_deleted_tracked_file_is_committed_as_a_deletion(self):
        self.w("gone1.txt", "1")
        self.w("gone2.txt", "2")
        self.commit("two")

        def fn(root, dry, touched):
            (root / "gone1.txt").unlink()  # unstaged deletion
            self.g("rm", "-q", "gone2.txt")  # staged deletion
            return {"paths": ["gone1.txt", "gone2.txt"], "notes": ["del"]}

        self.steps(("s1", fn))
        out = M.run(self.root)
        self.assertEqual(len(out["ran"]), 1, out)
        self.assertNotIn("gone1.txt", self.head_files())
        self.assertNotIn("gone2.txt", self.head_files())
        self.assertIn(M.DONE, self.head_files())

    def test_a_recorded_step_is_skipped_whatever_else_the_file_holds(self):
        self.w(M.DONE, json.dumps({"steps": ["junk", 5, {"id": "s1"}, {"nid": "s2"}]}))
        self.commit("rec")
        calls = []

        def fn(root, dry, touched):
            calls.append(1)
            return {"paths": [], "notes": []}

        self.steps(("s1", fn), ("s2", fn))
        out = M.run(self.root)
        self.assertEqual(len(calls), 1)
        self.assertEqual([r["id"] for r in out["ran"]], ["s2"])

    def test_the_lock_is_held_during_the_step_and_released_after(self):
        seen = {}

        def fn(root, dry, touched):
            seen.update(json.loads((lock.locks_dir(root) / "git.lock/owner.json").read_text()))
            return {"paths": [], "notes": ["n"]}

        self.steps(("s1", fn))
        M.run(self.root)
        self.assertEqual(seen["owner"], f"upgrade-steps-{os.getpid()}")
        self.assertIs(seen["pid_bound"], True)
        self.assertFalse((lock.locks_dir(self.root) / "git.lock").exists())

    def test_a_held_lock_defers_and_runs_nothing(self):
        calls = []
        self.steps(("s1", lambda r, d, t: calls.append(1)))
        held = lock.acquire(lock.locks_dir(self.root), "git", owner="someone-else", ttl_min=60)
        try:
            out = M.run(self.root)
        finally:
            lock.release(lock.locks_dir(self.root), "git", held["owner"])
        self.assertEqual(out, {"ran": [], "waiting": [], "deferred":
                               [{"id": "s1", "why": "git lock held by someone-else"}], "failed": []})
        self.assertEqual(calls, [])
        self.assertFalse((self.root / M.DONE).exists())

    def test_a_waiting_step_is_not_recorded_and_frees_the_lock(self):
        def fn(root, dry, touched):
            raise M.Wait("prereq missing")

        self.steps(("s1", fn))
        before = self.head()
        out = M.run(self.root)
        self.assertEqual(out, {"ran": [], "waiting": [{"id": "s1", "why": "prereq missing"}], "deferred": [],
                               "failed": []})
        self.assertEqual(self.head(), before)
        self.assertFalse((self.root / M.DONE).exists())
        again = lock.acquire(lock.locks_dir(self.root), "git", owner="me")
        lock.release(lock.locks_dir(self.root), "git", again["owner"])

    def test_a_failing_step_is_reported_with_type_and_message_cut_at_400(self):
        def fn(root, dry, touched):
            raise ValueError("boom " + "x" * 1000)

        self.steps(("s1", fn))
        out = M.run(self.root)
        self.assertEqual(out["ran"], [])
        self.assertEqual(len(out["failed"]), 1)
        why = out["failed"][0]["why"]
        self.assertEqual(out["failed"][0]["id"], "s1")
        self.assertEqual(len(why), 400)
        self.assertTrue(why.startswith("ValueError: boom xxx"))
        self.assertFalse((lock.locks_dir(self.root) / "git.lock").exists())

    def test_a_commit_failure_unstages_restores_and_keeps_the_old_record(self):
        self.w(M.DONE, json.dumps({"steps": [{"id": "old", "at": "t"}]}, indent=1) + "\n")
        self.w("memory/README.md", "committed map\n")
        self.commit("old record")
        old_done = (self.root / M.DONE).read_text()

        def fn(root, dry, touched):
            (root / "x.txt").write_text("x")
            (root / "memory/topics").mkdir(parents=True, exist_ok=True)
            (root / "memory/topics/t.md").write_text("t")
            (root / "memory/README.md").write_text("new map\n")
            touched += ["x.txt", "memory/topics/t.md", "memory/README.md"]
            return {"paths": list(touched), "notes": ["n"]}

        self.steps(("s1", fn))
        self.gpg_fails()
        before = self.head()
        out = M.run(self.root)
        self.assertEqual(len(out["failed"]), 1, out)
        self.assertEqual(out["ran"], [])
        self.assertEqual(self.head(), before)
        self.assertEqual(self.staged(), [])
        self.assertEqual((self.root / M.DONE).read_text(), old_done)
        self.assertEqual((self.root / "memory/README.md").read_text(), "committed map\n")
        self.assertFalse((self.root / "memory/topics/t.md").exists())
        self.assertTrue((self.root / "x.txt").is_file())  # not a generated file: left for its owner
        self.assertFalse((lock.locks_dir(self.root) / "git.lock").exists())
        self.gpg_fails(False)
        out = M.run(self.root)
        self.assertEqual(len(out["ran"]), 1, out)
        self.assertEqual([s["id"] for s in json.loads((self.root / M.DONE).read_text())["steps"]], ["old", "s1"])

    def test_a_failed_step_does_not_leak_into_the_record_of_the_next_one(self):
        def bad(root, dry, touched):
            return {"paths": ["ghost.txt"], "notes": ["n"]}  # a pathspec git cannot commit

        def good(root, dry, touched):
            (root / "x.txt").write_text("x")
            return {"paths": ["x.txt"], "notes": ["n"]}

        self.steps(("bad", bad), ("good", good))
        out = M.run(self.root)
        self.assertEqual([f["id"] for f in out["failed"]], ["bad"], out)
        self.assertEqual([r["id"] for r in out["ran"]], ["good"], out)
        data = json.loads(self.g("show", "HEAD:" + M.DONE))
        self.assertEqual([s["id"] for s in data["steps"]], ["good"])
        self.assertIn("x.txt", self.head_files())

    def test_two_steps_run_in_order_each_in_its_own_commit(self):
        order = []

        def mk(n):
            def fn(root, dry, touched):
                order.append(n)
                (root / f"{n}.txt").write_text(n)
                return {"paths": [f"{n}.txt"], "notes": [n]}
            return fn

        self.steps(("a", mk("a")), ("b", mk("b")))
        out = M.run(self.root)
        self.assertEqual(order, ["a", "b"])
        self.assertEqual([r["id"] for r in out["ran"]], ["a", "b"])
        self.assertEqual(self.g("log", "-2", "--format=%s").split("\n")[:2],
                         ["upgrade: b (one-time step)", "upgrade: a (one-time step)"])

    def test_dry_run_calls_the_step_dry_writes_nothing_and_reports(self):
        calls = []

        def ok(root, dry, touched):
            calls.append((root, dry, list(touched)))
            return {"paths": ["p"], "notes": ["n"]}

        def wait(root, dry, touched):
            raise M.Wait("later")

        def bad(root, dry, touched):
            raise KeyError("k" * 600)

        self.steps(("ok", ok), ("wait", wait), ("bad", bad))
        before = self.head()
        out = M.run(self.root, True)
        self.assertEqual(calls, [(self.root, True, [])])
        self.assertEqual(out["ran"], [{"id": "ok", "paths": ["p"], "notes": ["n"]}])
        self.assertEqual(out["waiting"], [{"id": "wait", "why": "later"}])
        self.assertEqual(out["deferred"], [])
        self.assertEqual(len(out["failed"]), 1)
        self.assertEqual(out["failed"][0]["id"], "bad")
        self.assertEqual(len(out["failed"][0]["why"]), 400)
        self.assertTrue(out["failed"][0]["why"].startswith("KeyError: "))
        self.assertEqual(self.head(), before)
        self.assertFalse((self.root / M.DONE).exists())
        self.assertFalse((lock.locks_dir(self.root) / "git.lock").exists())

    def test_dry_run_skips_recorded_steps_and_ignores_a_held_lock(self):
        self.w(M.DONE, json.dumps({"steps": [{"id": "a"}]}))
        self.commit("rec")
        calls = []
        self.steps(("a", lambda r, d, t: calls.append("a")), ("b", lambda r, d, t: calls.append("b") or
                                                              {"paths": [], "notes": []}))
        held = lock.acquire(lock.locks_dir(self.root), "git", owner="someone-else", ttl_min=60)
        try:
            out = M.run(self.root, True)
        finally:
            lock.release(lock.locks_dir(self.root), "git", held["owner"])
        self.assertEqual(calls, ["b"])
        self.assertEqual(out["deferred"], [])
        self.assertEqual(len(out["ran"]), 1)

    def test_the_real_step_list_has_the_memory_layout_step(self):
        self.assertEqual([s[0] for s in M.STEPS],
                         ["0.3.64-memory-layout", "0.3.70-conversation-language"])
        self.assertIs(M.STEPS[0][1], M.memory_layout)


class MainTest(Base):
    def test_main_prints_one_json_object_and_returns_zero(self):
        def fn(root, dry, touched):
            raise M.Wait("è non ora")

        with mock.patch.object(M, "STEPS", [("s1", fn)]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = M.main(["run", "--dry-run", "--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("è non ora", buf.getvalue())  # not \u-escaped
        self.assertEqual(json.loads(buf.getvalue())["waiting"], [{"id": "s1", "why": "è non ora"}])
        self.assertEqual(buf.getvalue().count("\n"), 1)

    def test_dry_run_is_off_unless_asked_and_root_defaults_to_the_brain(self):
        seen = []
        with mock.patch.object(M, "run", side_effect=lambda r, d: seen.append((r, d)) or {"ran": []}):
            with contextlib.redirect_stdout(io.StringIO()):
                M.main(["run", "--root", str(self.root)])
                M.main(["run", "--dry-run"])
        self.assertEqual(seen[0], (Path(str(self.root)), False))
        self.assertEqual(seen[1][1], True)
        self.assertEqual(seen[1][0].resolve(), SCRIPT.resolve().parents[4])

    def test_a_wrong_command_exits_with_two(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as c:
                M.main(["bogus"])
        self.assertEqual(c.exception.code, 2)


class LayoutBase(Base):
    """memory_layout against fake memory scripts steered by <root>/.ctl/<script>.json."""

    def setUp(self):
        super().setUp()
        self.today = dt.date.today().isoformat()
        (self.root / ".ctl").mkdir()
        for name in ("memory_archive.py", "memory_readme.py", "memory_topics.py"):
            self.install(name)
        self.ctl("memory_archive.py", out="{}")  # a quiet archive unless a test says otherwise
        self.w("memory/insights/p-old.md", "old\n")
        self.w("memory/insights/p-pend.md", "pend\n")
        self.w("memory/candidates/.gitkeep", "")
        self.commit("memory")

    def install(self, name):
        self.w(f"{M.MEM_SCRIPTS}/{name}", FAKE)

    def ctl(self, name, **c):
        (self.root / ".ctl" / f"{name}.json").write_text(json.dumps(c), encoding="utf-8")

    def calls(self):
        p = self.root / ".ctl/calls.log"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    def real_ctl(self):
        self.ctl("memory_topics.py", write={"memory/topics/general.md": "# general\n"})
        self.ctl("memory_archive.py", rename=[["memory/insights/p-old.md", "memory/archive/p-old.md"]],
                 out=json.dumps({"moves": [{"src": "memory/insights/p-old.md", "dst": "memory/archive/p-old.md"}],
                                 "pending": ["memory/insights/p-pend.md", "memory/archive/p-pend.md"],
                                 "held": ["h1"]}))
        self.ctl("memory_readme.py", write={"memory/README.md": "# map\n"})
        # a move made earlier and never committed: archive reports it as pending
        (self.root / "memory/archive").mkdir(exist_ok=True)
        os.rename(self.root / "memory/insights/p-pend.md", self.root / "memory/archive/p-pend.md")


class MemoryLayoutRealRunTest(LayoutBase):
    def test_paths_notes_staging_calls_and_the_empty_candidates_folder(self):
        self.real_ctl()
        touched = []
        res = M.memory_layout(self.root, False, touched)
        self.assertEqual(res["paths"], ["memory/README.md", "memory/archive/p-old.md", "memory/archive/p-pend.md",
                                        "memory/candidates/.gitkeep", "memory/insights/p-old.md",
                                        "memory/insights/p-pend.md", "memory/topics/general.md"])
        self.assertEqual(res["notes"], ["1 dead memories archived", "held: 1"])
        self.assertEqual(sorted(set(touched)), res["paths"])
        self.assertEqual(self.staged(), ["memory/archive/p-old.md", "memory/archive/p-pend.md",
                                         "memory/insights/p-old.md", "memory/insights/p-pend.md"])
        self.assertFalse((self.root / "memory/candidates").exists())
        calls = self.calls()
        r = str(self.root)
        self.assertEqual([c[0] for c in calls], ["memory_topics.py", "memory_archive.py", "memory_readme.py"])
        self.assertEqual(calls[0][1], ["--root", r, "build"])
        self.assertEqual(calls[1][1], ["--root", r, "--today", self.today, "--apply"])
        self.assertEqual(calls[2][1], ["--root", r])
        self.assertTrue(all(c[2] == r for c in calls))

    def test_a_folder_that_holds_more_than_the_keep_file_is_kept_and_named(self):
        self.w("memory/candidates/cand-b.md", "b")
        self.w("memory/candidates/cand-a.md", "a")
        self.commit("cands")
        self.ctl("memory_archive.py", out="{}")
        res = M.memory_layout(self.root, False, [])
        self.assertEqual(res["notes"], ["0 dead memories archived",
                                        "memory/candidates kept, it holds: cand-a.md, cand-b.md"])
        self.assertNotIn("memory/candidates/.gitkeep", res["paths"])
        self.assertTrue((self.root / "memory/candidates/.gitkeep").is_file())
        self.assertEqual(res["paths"], [])

    def test_at_most_ten_kept_names_are_listed(self):
        for i in range(12):
            self.w(f"memory/candidates/c{i:02d}.md", "x")
        self.ctl("memory_archive.py", out="{}")
        res = M.memory_layout(self.root, False, [])
        self.assertEqual(res["notes"][1], "memory/candidates kept, it holds: "
                         + ", ".join(f"c{i:02d}.md" for i in range(10)))

    def test_an_untracked_keep_file_is_not_ours_to_remove(self):
        self.g("rm", "-q", "--cached", "memory/candidates/.gitkeep")
        self.g("commit", "-q", "-m", "untrack")
        self.ctl("memory_archive.py", out="{}")
        touched = []
        res = M.memory_layout(self.root, False, touched)
        self.assertTrue((self.root / "memory/candidates/.gitkeep").is_file())
        self.assertNotIn("memory/candidates/.gitkeep", res["paths"])
        self.assertNotIn("memory/candidates/.gitkeep", touched)

    def test_a_brain_without_a_candidates_folder_is_fine(self):
        self.g("rm", "-rq", "memory/candidates")
        self.commit("no cands")
        self.ctl("memory_archive.py", out="{}")
        res = M.memory_layout(self.root, False, [])
        self.assertEqual(res, {"paths": [], "notes": ["0 dead memories archived"]})

    def test_a_null_or_empty_archive_answer_means_no_moves_and_no_held_note(self):
        self.ctl("memory_archive.py", out='{"moves": null, "pending": null, "held": []}')
        res = M.memory_layout(self.root, False, [])
        self.assertEqual(res["notes"], ["0 dead memories archived"])
        self.assertEqual(res["paths"], ["memory/candidates/.gitkeep"])

    def test_the_other_memory_folder_name_is_used_everywhere(self):
        self.g("mv", "memory", "notes")
        cfg = self.root / ".brain/config.md"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace('"memory": "memory"', '"memory": "notes"'),
                       encoding="utf-8")
        self.commit("renamed")
        self.ctl("memory_archive.py", out="{}")
        res = M.memory_layout(self.root, False, [])
        self.assertEqual(res["paths"], ["notes/candidates/.gitkeep"])


class MemoryLayoutFailureTest(LayoutBase):
    def test_a_topics_failure_names_the_script_cuts_at_300_and_stops(self):
        self.ctl("memory_topics.py", rc=3, out="o" * 200, err="e" * 200,
                 write={"memory/topics/half.md": "h"})
        touched = []
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, touched)
        self.assertEqual(str(c.exception), "memory_topics: " + ("o" * 200 + "e" * 200)[:300])
        self.assertEqual([x[0] for x in self.calls()], ["memory_topics.py"])
        self.assertEqual(touched, ["memory/topics/half.md"])

    def test_an_archive_answer_that_is_not_json_is_an_error_with_both_streams(self):
        self.ctl("memory_archive.py", out="oops ", err=" E")
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, [])
        self.assertEqual(str(c.exception), "memory_archive: oops  E")
        self.assertIsNone(c.exception.__cause__)
        self.assertEqual([x[0] for x in self.calls()], ["memory_topics.py", "memory_archive.py"])

    def test_the_archive_error_text_is_preferred_and_its_moves_are_reported_touched(self):
        self.ctl("memory_archive.py", rc=1, rename=[["memory/insights/p-old.md", "memory/archive/p-old.md"]],
                 out=json.dumps({"error": "bad thing", "moves": [{"src": "memory/insights/p-old.md",
                                                                   "dst": "memory/archive/p-old.md"}]}))
        touched = []
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, touched)
        self.assertEqual(str(c.exception), "memory_archive: bad thing")
        self.assertEqual(touched, ["memory/insights/p-old.md", "memory/archive/p-old.md"])
        self.assertEqual([x[0] for x in self.calls()], ["memory_topics.py", "memory_archive.py"])

    def test_without_an_error_key_the_archive_stderr_is_used_cut_at_300(self):
        self.ctl("memory_archive.py", rc=1, out="{}", err="  " + "s" * 400 + "  ")
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, [])
        self.assertEqual(str(c.exception), "memory_archive: " + "s" * 300)

    def test_a_readme_failure_names_the_script_and_keeps_its_file_in_touched(self):
        self.ctl("memory_readme.py", rc=1, out="O", err="E", write={"memory/README.md": "half"})
        touched = []
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, touched)
        self.assertEqual(str(c.exception), "memory_readme: OE")
        self.assertIn("memory/README.md", touched)
        self.assertTrue((self.root / "memory/candidates/.gitkeep").exists())  # the folder goes last

    def test_a_readme_failure_message_is_cut_at_300(self):
        self.ctl("memory_readme.py", rc=1, out="O" * 500)
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, [])
        self.assertEqual(str(c.exception), "memory_readme: " + "O" * 300)


class MemoryLayoutWaitTest(LayoutBase):
    def test_each_missing_script_names_itself(self):
        for name in ("memory_archive.py", "memory_readme.py", "memory_topics.py"):
            (self.root / M.MEM_SCRIPTS / name).unlink()
            with self.assertRaises(M.Wait) as c:
                M.memory_layout(self.root, False, [])
            self.assertEqual(str(c.exception), f"{name} not in this kernel yet")
            self.install(name)

    def test_nothing_is_run_when_a_script_is_missing(self):
        (self.root / M.MEM_SCRIPTS / "memory_topics.py").unlink()
        with self.assertRaises(M.Wait):
            M.memory_layout(self.root, True, [])
        self.assertEqual(self.calls(), [])

    def test_a_sessions_topic_files_make_it_wait_and_name_five_of_them(self):
        for i in range(1, 7):
            self.w(f"memory/topics/t{i}.md", "x")
        for dry in (True, False):
            with self.assertRaises(M.Wait) as c:
                M.memory_layout(self.root, dry, [])
            self.assertEqual(str(c.exception), "uncommitted changes in " + ", ".join(
                f"memory/topics/t{i}.md" for i in range(1, 6)) + " (a session's work)")
        self.assertEqual(self.calls(), [])

    def test_an_edited_readme_makes_it_wait(self):
        self.w("memory/README.md", "committed\n")
        self.commit("readme")
        self.w("memory/README.md", "edited\n")
        with self.assertRaises(M.Wait) as c:
            M.memory_layout(self.root, False, [])
        self.assertEqual(str(c.exception), "uncommitted changes in memory/README.md (a session's work)")

    def test_topics_and_readme_changes_are_counted_together(self):
        self.w("memory/README.md", "r\n")
        self.w("memory/topics/a.md", "a\n")
        with self.assertRaises(M.Wait) as c:
            M.memory_layout(self.root, False, [])
        self.assertEqual(str(c.exception), "uncommitted changes in memory/topics/a.md, memory/README.md "
                                           "(a session's work)")


class MemoryLayoutDryRunTest(LayoutBase):
    def test_dry_run_reports_paths_and_notes_without_running_anything_else(self):
        self.ctl("memory_archive.py", dry_out=json.dumps({"moves": [{"src": "a", "dst": "b"}, {"src": "c", "dst": "d"}],
                                                          "pending": ["e"]}),
                 rename=[["memory/insights/p-old.md", "memory/archive/p-old.md"]])
        touched = []
        res = M.memory_layout(self.root, True, touched)
        self.assertEqual(res["paths"], ["a", "b", "c", "d", "e", "memory/candidates/.gitkeep"])
        self.assertEqual(res["notes"], ["2 dead memories to archive",
                                        "README and topic pages rebuilt on the real run"])
        self.assertEqual(touched, [])
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "memory_archive.py")
        self.assertEqual(calls[0][1], ["--root", str(self.root), "--today", self.today])
        self.assertEqual(calls[0][2], str(self.root))
        self.assertTrue((self.root / "memory/insights/p-old.md").exists())
        self.assertEqual(self.g("status", "--porcelain").strip(), "")

    def test_dry_run_names_what_is_kept_and_leaves_the_keep_file_out(self):
        self.w("memory/candidates/cand-x.md", "x")
        self.commit("cand")
        self.ctl("memory_archive.py", dry_out=" \n" + json.dumps({"moves": []}))
        res = M.memory_layout(self.root, True, [])
        self.assertEqual(res["paths"], [])
        self.assertEqual(res["notes"], ["0 dead memories to archive",
                                        "memory/candidates kept, it holds: cand-x.md",
                                        "README and topic pages rebuilt on the real run"])

    def test_dry_run_with_an_unreadable_archive_answer_reports_no_moves(self):
        self.ctl("memory_archive.py", dry_out="not json")
        res = M.memory_layout(self.root, True, [])
        self.assertEqual(res["notes"][0], "0 dead memories to archive")
        self.assertEqual(res["paths"], ["memory/candidates/.gitkeep"])

    def test_dry_run_does_not_list_an_untracked_keep_file(self):
        self.g("rm", "-q", "--cached", "memory/candidates/.gitkeep")
        self.g("commit", "-q", "-m", "untrack")
        self.ctl("memory_archive.py", dry_out="{}")
        self.assertEqual(M.memory_layout(self.root, True, [])["paths"], [])


class Round2Test(Base):
    def test_a_one_letter_file_name_is_listed(self):
        self.w("x", "1")
        self.assertEqual(M.changed_under(self.root, "."), ["x"])

    def test_a_truncated_rename_record_without_its_source_does_not_crash_or_invent_a_path(self):
        for raw in ("R  new", "R  new\0", "R  new\0\0"):
            fake = subprocess.CompletedProcess([], 0, stdout=raw, stderr="")
            with mock.patch.object(M, "git", return_value=fake):
                self.assertEqual(M.changed_under(self.root, "."), ["new"], repr(raw))

    def test_a_rename_record_gives_destination_and_source(self):
        fake = subprocess.CompletedProcess([], 0, stdout="R  new\0old\0?? other\0", stderr="")
        with mock.patch.object(M, "git", return_value=fake):
            self.assertEqual(M.changed_under(self.root, "."), ["new", "old", "other"])

    def test_undo_never_raises_when_git_cannot_restore_a_file(self):
        self.w("memory/README.md", "committed\n")
        self.commit("readme")
        self.w("memory/README.md", "edited\n")
        (self.root / ".git/index.lock").write_text("")  # every git write now fails
        M.undo(self.root, ["memory/README.md"])  # must not raise

    def test_a_failure_keeps_the_records_of_earlier_steps_in_the_next_commit(self):
        def ok(n):
            def fn(root, dry, touched):
                (root / f"{n}.txt").write_text(n)
                return {"paths": [f"{n}.txt"], "notes": [n]}
            return fn

        def bad(root, dry, touched):
            return {"paths": ["ghost.txt"], "notes": ["n"]}

        p = mock.patch.object(M, "STEPS", [("a", ok("a")), ("bad", bad), ("c", ok("c"))])
        p.start()
        self.addCleanup(p.stop)
        self.w(M.DONE, json.dumps({"steps": ["junk", {"id": "old"}]}))
        self.commit("rec")
        out = M.run(self.root)
        self.assertEqual([r["id"] for r in out["ran"]], ["a", "c"], out)
        self.assertEqual([f["id"] for f in out["failed"]], ["bad"], out)
        data = json.loads(self.g("show", "HEAD:" + M.DONE))
        self.assertEqual(["junk", "old", "a", "c"],
                         [s if isinstance(s, str) else s["id"] for s in data["steps"]])

    def test_an_archive_answer_that_is_not_json_is_cut_at_300(self):
        self.w(f"{M.MEM_SCRIPTS}/memory_archive.py", FAKE)
        self.w(f"{M.MEM_SCRIPTS}/memory_readme.py", FAKE)
        self.w(f"{M.MEM_SCRIPTS}/memory_topics.py", FAKE)
        (self.root / ".ctl").mkdir()
        (self.root / ".ctl/memory_archive.py.json").write_text(json.dumps({"out": "z" * 500}))
        self.commit("scripts")
        with self.assertRaises(RuntimeError) as c:
            M.memory_layout(self.root, False, [])
        self.assertEqual(str(c.exception), "memory_archive: " + "z" * 300)


class CommandLineTest(Base):
    """The script run as a program, as pangea_update.py runs it."""

    def cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], capture_output=True, text=True,
                              timeout=120, cwd=str(self.tmp), env=env)

    def test_it_runs_standalone_and_prints_one_json_object(self):
        r = self.cli("run", "--dry-run", "--root", str(self.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual([x["id"] for x in out.pop("ran")], ["0.3.70-conversation-language"])
        self.assertEqual(out, {
            "waiting": [{"id": "0.3.64-memory-layout",
                                    "why": "memory_archive.py not in this kernel yet"}],
            "deferred": [], "failed": []})

    def test_the_help_shows_the_first_line_of_the_module_docstring(self):
        r = self.cli("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("One-time upgrade steps", " ".join(r.stdout.split()))

    def test_wrong_arguments_exit_with_two(self):
        self.assertEqual(self.cli("bogus").returncode, 2)


if __name__ == "__main__":
    unittest.main()
