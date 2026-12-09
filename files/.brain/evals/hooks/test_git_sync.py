"""Tests for the session-start pull (`_lib/git_sync.py`, called first by journal-auto.py).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_git_sync.py" -v

Two machines share one brain through a remote (the work-brain on the workstation and
the Mac, {{OWNER}} 2026-11-11): a bare repository plays GitHub, the fixture brain is
one machine and a clone is the other.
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
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / ".claude" / "hooks" / "_lib"))

from test_hooks import Brain, ctx  # noqa: E402
import git_sync  # noqa: E402
from brain_common import load_config  # noqa: E402

T_NEXT = "2026-09-26T08:15:00+02:00"
IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
         "GIT_COMMITTER_EMAIL": "t@t"}


def run(cwd, *args, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=check,
                          env={**os.environ, **IDENT})


class SyncBrain(Brain):
    """Machine A (this fixture) and machine B (a clone), sharing a bare origin."""

    def __init__(self):
        super().__init__()
        (self.root / ".gitignore").write_text(".brain/runtime.nosync/\n", encoding="utf-8")
        self.origin = self.tmp / "origin.git"
        run(self.tmp, "init", "--bare", "-b", "main", str(self.origin))
        run(self.root, "init", "-b", "main")
        run(self.root, "add", "-A")
        run(self.root, "commit", "-m", "base")
        run(self.root, "remote", "add", "origin", str(self.origin))
        run(self.root, "push", "origin", "main")
        self.other = self.tmp / "machine-b"
        run(self.tmp, "clone", str(self.origin), str(self.other))

    def env(self, now=T_NEXT):
        return {**super().env(now), **IDENT}

    def on_b(self, rel, text, msg="from b", push=True):
        p = self.other / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        run(self.other, "add", rel)
        run(self.other, "commit", "-m", msg)
        if push:
            run(self.other, "push", "origin", "main")

    def on_a(self, rel, text, msg="from a"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        run(self.root, "add", rel)
        run(self.root, "commit", "-m", msg)

    def pull(self):
        old = {k: os.environ.get(k) for k in IDENT}
        os.environ.update(IDENT)
        try:
            return git_sync.pull(self.root, load_config(self.root))
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def start(self, now=T_NEXT):
        return self.hook("journal-auto.py", {"session_id": "sess-A", "hook_event_name": "SessionStart",
                                             "source": "startup", "cwd": str(self.root)}, now)

    def head_files(self):
        return run(self.root, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()


class TestPull(unittest.TestCase):
    def setUp(self):
        self.b = SyncBrain()

    def tearDown(self):
        self.b.cleanup()

    def test_current_when_nothing_moved(self):
        self.assertEqual(self.b.pull()["state"], "current")

    def test_behind_fast_forwards(self):
        self.b.on_b("wiki/x.md", "from the other machine\n")
        res = self.b.pull()
        self.assertEqual((res["state"], res["commits"]), ("pulled", 1))
        self.assertEqual((self.b.root / "wiki/x.md").read_text(encoding="utf-8"), "from the other machine\n")

    def test_ahead_only_is_left_for_the_push(self):
        self.b.on_a("wiki/a.md", "local\n")
        self.assertEqual(self.b.pull()["state"], "ahead")

    def test_diverged_is_left_to_the_session_untouched(self):
        self.b.on_b("wiki/b.md", "b\n")
        self.b.on_a("wiki/a.md", "a\n")
        head = run(self.b.root, "rev-parse", "HEAD").stdout
        res = self.b.pull()
        self.assertEqual(res["state"], "diverged")
        self.assertIn("1 local and 1 remote", res["detail"])
        self.assertEqual(run(self.b.root, "rev-parse", "HEAD").stdout, head)
        self.assertFalse((self.b.root / "wiki/b.md").exists())
        gd = Path(run(self.b.root, "rev-parse", "--absolute-git-dir").stdout.strip())
        self.assertFalse((gd / "rebase-merge").exists() or (gd / "rebase-apply").exists())

    def test_uncommitted_file_in_the_way_is_never_overwritten(self):
        (self.b.root / "memory/working.md").write_text("a parallel session's edit\n", encoding="utf-8")
        self.b.on_b("memory/working.md", "the other machine's version\n")
        res = self.b.pull()
        self.assertEqual(res["state"], "blocked")
        self.assertIn("1 remote commits not applied", res["detail"])
        self.assertEqual((self.b.root / "memory/working.md").read_text(encoding="utf-8"),
                         "a parallel session's edit\n")

    def test_untracked_file_in_the_way_is_never_overwritten(self):
        (self.b.root / "wiki/new.md").write_text("local draft\n", encoding="utf-8")
        self.b.on_b("wiki/new.md", "remote page\n")
        self.assertEqual(self.b.pull()["state"], "blocked")
        self.assertEqual((self.b.root / "wiki/new.md").read_text(encoding="utf-8"), "local draft\n")

    def test_ignored_file_in_the_way_is_never_overwritten(self):
        (self.b.root / ".gitignore").write_text(".brain/runtime.nosync/\nlocal.dat\n", encoding="utf-8")
        run(self.b.root, "commit", "-am", "ignore local.dat")
        run(self.b.root, "push", "origin", "main")
        run(self.b.other, "pull", "origin", "main")
        (self.b.root / "local.dat").write_text("machine-local data\n", encoding="utf-8")
        p = self.b.other / "local.dat"
        p.write_text("forced from the other machine\n", encoding="utf-8")
        run(self.b.other, "add", "-f", "local.dat")
        run(self.b.other, "commit", "-m", "force-add")
        run(self.b.other, "push", "origin", "main")
        self.assertEqual(self.b.pull()["state"], "blocked")
        self.assertEqual((self.b.root / "local.dat").read_text(encoding="utf-8"), "machine-local data\n")

    def test_fetch_head_is_left_alone(self):
        gd = Path(run(self.b.root, "rev-parse", "--absolute-git-dir").stdout.strip())
        (gd / "FETCH_HEAD").write_text("a session's own fetch\n", encoding="utf-8")
        self.b.on_b("wiki/x.md", "x\n")
        self.assertEqual(self.b.pull()["state"], "pulled")
        self.assertEqual((gd / "FETCH_HEAD").read_text(encoding="utf-8"), "a session's own fetch\n")

    def test_uncommitted_unrelated_file_does_not_block_the_fast_forward(self):
        (self.b.root / "memory/working.md").write_text("a parallel session's edit\n", encoding="utf-8")
        self.b.on_b("wiki/x.md", "x\n")
        self.assertEqual(self.b.pull()["state"], "pulled")
        self.assertEqual((self.b.root / "memory/working.md").read_text(encoding="utf-8"),
                         "a parallel session's edit\n")

    def test_switch_off(self):
        c = self.b.root / ".brain/config.md"
        c.write_text(c.read_text(encoding="utf-8").replace('"git": {', '"git": {\n    "pull_on_start": false,', 1),
                     encoding="utf-8")
        self.b.on_b("wiki/x.md", "x\n")
        self.assertEqual(self.b.pull()["state"], "off")
        self.assertFalse((self.b.root / "wiki/x.md").exists())

    def test_no_origin_is_off(self):
        run(self.b.root, "remote", "remove", "origin")
        self.assertEqual(self.b.pull(), {"state": "off", "detail": "no origin remote", "commits": 0})

    def test_unreachable_origin_fails_without_change(self):
        run(self.b.root, "remote", "set-url", "origin", str(self.b.tmp / "missing.git"))
        res = self.b.pull()
        self.assertEqual(res["state"], "failed")
        self.assertIn("fetch", res["detail"])

    def test_other_branch_is_off(self):
        run(self.b.root, "checkout", "-b", "feature")
        self.assertEqual(self.b.pull()["state"], "off")

    def test_rebase_in_progress_is_skipped(self):
        gd = Path(run(self.b.root, "rev-parse", "--absolute-git-dir").stdout.strip())
        (gd / "rebase-merge").mkdir()
        self.assertEqual(self.b.pull(), {"state": "skipped", "detail": "rebase in progress", "commits": 0})

    def test_git_lock_held_is_off(self):
        import lock
        self.b.on_b("wiki/x.md", "x\n")
        with lock.held(lock.locks_dir(self.b.root), "git", owner="brain-sync"):
            self.assertEqual(self.b.pull()["state"], "skipped")
        self.assertFalse((self.b.root / "wiki/x.md").exists())


class TestSessionStart(unittest.TestCase):
    """journal-auto pulls before it opens the day: the other machine's page is used, not duplicated."""

    def setUp(self):
        self.b = SyncBrain()

    def tearDown(self):
        self.b.cleanup()

    def test_other_machines_day_page_is_pulled_not_recreated(self):
        page = ("---\ndate: 2026-09-26\ntimezone: Europe/Rome\nstatus: open\nopened_at: 2026-09-26T07:00:00+02:00\n"
                "closed_at: null\nprevious_day: null\nnext_day: null\nschema_version: 1\n---\n\n# 2026-09-26\n\n"
                "## Log\n\n- opened on the workstation\n")
        self.b.on_b("journal/2026/09/2026-09-26.md", page)
        code, out, _ = self.b.start()
        self.assertEqual(code, 0)
        self.assertEqual(self.b.journal("2026-09-26").read_text(encoding="utf-8"), page)
        self.assertIn("scaricati 1 commit", out["systemMessage"])
        self.assertNotIn("aperto", out["systemMessage"])
        self.assertIn("git sync: 1 commits from origin", ctx(out))

    def test_failed_sync_is_said_and_the_day_still_opens(self):
        run(self.b.root, "remote", "set-url", "origin", str(self.b.tmp / "missing.git"))
        code, out, _ = self.b.start()
        self.assertIn("allineamento con GitHub non fatto", out["systemMessage"])
        self.assertIn("aperto", out["systemMessage"])
        self.assertTrue(self.b.journal("2026-09-26").is_file())

    def test_sync_crash_never_stops_the_day_from_opening(self):
        bad = self.b.root / ".claude/hooks/_lib/git_sync.py"
        bad.write_text("def pull(root, cfg):\n    raise RuntimeError('boom')\n\n"
                       "def machine_line(root):\n    return None\n", encoding="utf-8")
        code, out, _ = self.b.start()
        self.assertEqual(code, 0)
        self.assertIn("allineamento con GitHub non fatto", out["systemMessage"])
        self.assertIn("internal error (RuntimeError)", ctx(out))
        self.assertTrue(self.b.journal("2026-09-26").is_file())

    def test_nothing_to_report_when_current_and_day_open(self):
        self.b.start()
        run(self.b.root, "add", "-A")
        run(self.b.root, "commit", "-m", "day opened")
        code, out, _ = self.b.start("2026-09-26T09:00:00+02:00")
        self.assertIsNone(out)


class TestProtectedAndNow(unittest.TestCase):
    """Plan 0.3.64 item 25b (work-brain ob-002): a fast-forward that would write where this process may not
    (a sandbox keeps .claude/ read-only) stops before the first write and names the Terminal command;
    `git_sync.py now` runs the same sync mid-session."""

    def setUp(self):
        self.b = SyncBrain()
        self.locked = []

    def tearDown(self):
        for p in self.locked:
            os.chmod(p, 0o755 if p.is_dir() else 0o644)
        self.b.cleanup()

    def lock(self, rel):
        p = self.b.root / rel
        os.chmod(p, 0o555 if p.is_dir() else 0o444)
        self.locked.insert(0, p)

    def head(self):
        return run(self.b.root, "rev-parse", "HEAD").stdout.strip()

    def test_changed_file_in_a_read_only_folder_stops_before_any_write(self):
        self.b.on_b("locked/a.md", "v1\n")
        self.assertEqual(self.b.pull()["state"], "pulled")
        self.lock("locked/a.md")
        self.lock("locked")
        self.b.on_b("wiki/y.md", "y\n")
        self.b.on_b("locked/a.md", "v2\n")
        before = self.head()
        res = self.b.pull()
        self.assertEqual(res["state"], "protected", res)
        self.assertIn("locked/a.md", res["detail"])
        self.assertNotIn("wiki/y.md", res["detail"])
        self.assertIn(f"git -C '{self.b.root}' pull --ff-only", res["detail"])
        self.assertEqual(self.head(), before)
        self.assertFalse((self.b.root / "wiki/y.md").exists())
        self.assertEqual((self.b.root / "locked/a.md").read_text(encoding="utf-8"), "v1\n")

    def test_new_file_below_a_read_only_folder_is_protected(self):
        self.b.on_b("locked/a.md", "v1\n")
        self.b.pull()
        self.lock("locked")
        self.b.on_b("locked/sub/deep/b.md", "b\n")
        res = self.b.pull()
        self.assertEqual(res["state"], "protected", res)
        self.assertIn("locked/sub/deep/b.md", res["detail"])

    def test_read_only_file_in_a_writable_folder_is_protected(self):
        self.b.on_b("wiki/r.md", "v1\n")
        self.b.pull()
        self.lock("wiki/r.md")
        self.b.on_b("wiki/r.md", "v2\n")
        self.assertEqual(self.b.pull()["state"], "protected")

    def test_untouched_read_only_folder_does_not_block(self):
        self.b.on_b("locked/a.md", "v1\n")
        self.b.pull()
        self.lock("locked")
        self.b.on_b("wiki/y.md", "y\n")
        self.assertEqual(self.b.pull()["state"], "pulled")

    def test_more_than_three_are_cut(self):
        for n in range(5):
            self.b.on_b(f"locked/f{n}.md", "v1\n", push=n == 4)
        self.b.pull()
        self.lock("locked")
        for n in range(5):
            self.b.on_b(f"locked/f{n}.md", "v2\n", push=n == 4)
        res = self.b.pull()
        self.assertIn("f2.md, …)", res["detail"])
        self.assertNotIn("f3.md", res["detail"])

    def now(self, *args):
        script = self.b.root / ".claude/hooks/_lib/git_sync.py"
        return subprocess.run([sys.executable, "-B", str(script), *args], capture_output=True, text=True,
                              env={**os.environ, **IDENT}, timeout=120)

    def test_now_pulls_mid_session(self):
        self.b.on_b("wiki/z.md", "z\n")
        p = self.now("now")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["state"], "pulled")
        self.assertTrue((self.b.root / "wiki/z.md").is_file())

    def test_now_runs_even_when_the_start_switch_is_off(self):
        c = self.b.root / ".brain/config.md"
        c.write_text(c.read_text(encoding="utf-8").replace('"git": {', '"git": {\n    "pull_on_start": false,', 1),
                     encoding="utf-8")
        self.b.on_b("wiki/z.md", "z\n")
        p = self.now("now")
        self.assertEqual(json.loads(p.stdout)["state"], "pulled", p.stdout + p.stderr)

    def test_now_exits_1_when_left_to_the_session(self):
        self.b.on_b("wiki/x.md", "b\n")
        self.b.on_a("wiki/w.md", "a\n")
        p = self.now("now")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["state"], "diverged")

    def test_now_needs_its_one_argument(self):
        for args in ((), ("pull",), ("now", "x")):
            p = self.now(*args)
            self.assertEqual(p.returncode, 2, args)
            self.assertEqual(p.stdout, "")


class TestMachineLine(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / ".brain").mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_no_file_no_line(self):
        self.assertIsNone(git_sync.machine_line(self.tmp))

    def test_known_host_names_its_section(self):
        h = git_sync.host()
        (self.tmp / ".brain/machines.md").write_text(f"# Machines\n\n## {h} (Mac)\n\n- no data\n\n## other-ws\n",
                                                     encoding="utf-8")
        line = git_sync.machine_line(self.tmp)
        self.assertIn(f"## {h} (Mac)", line)
        self.assertNotIn("which has no", line)

    def test_host_name_inside_a_longer_heading_does_not_match(self):
        h = git_sync.host()
        (self.tmp / ".brain/machines.md").write_text(f"# Machines\n\n## {h}-mini\n\n## x{h}\n", encoding="utf-8")
        self.assertIn("no `##", git_sync.machine_line(self.tmp))

    def test_unknown_host_says_paths_are_absent(self):
        (self.tmp / ".brain/machines.md").write_text("# Machines\n\n## some-other-host\n", encoding="utf-8")
        line = git_sync.machine_line(self.tmp)
        self.assertIn("which has no `##", line)
        self.assertIn(f"`alias: {git_sync.host()}`", line)

    def write(self, text):
        (self.tmp / ".brain/machines.md").write_text(text, encoding="utf-8")

    def test_alias_line_names_the_section(self):
        """Plan 0.3.64 item 25c (work-brain ob-002): work-brain calls its Mac `## Mac personale`."""
        h = git_sync.host()
        self.write(f"# Machines\n\n## Workstation\n\n- alias: ws-1\n\n## Mac personale\n\n- alias: other, `{h}.local`\n"
                   "- data: none\n\n## Last\n")
        line = git_sync.machine_line(self.tmp)
        self.assertIn("section `## Mac personale`", line)
        self.assertNotIn("which has no", line)

    def test_alias_case_and_plain_form(self):
        h = git_sync.host()
        self.write(f"## Laptop\n\nAliases: {h.upper()}\n")
        self.assertIn("section `## Laptop`", git_sync.machine_line(self.tmp))

    def test_alias_belongs_to_its_own_section_only(self):
        h = git_sync.host()
        self.write(f"## First\n\n- data: none\n\n## Second\n\n- alias: {h}\n")
        self.assertIn("section `## Second`", git_sync.machine_line(self.tmp))

    def test_alias_for_another_host_does_not_match(self):
        h = git_sync.host()
        self.write(f"## Mac personale\n\n- alias: {h}-mini, x{h}\n\nNotes mention {h} in prose.\n")
        self.assertIn("which has no", git_sync.machine_line(self.tmp))

    def test_heading_match_wins_over_a_later_alias(self):
        h = git_sync.host()
        self.write(f"## {h}\n\n## Other\n\n- alias: {h}\n")
        self.assertIn(f"section `## {h}`", git_sync.machine_line(self.tmp))

    def test_session_start_carries_the_machine_line(self):
        b = SyncBrain()
        try:
            (b.root / ".brain/machines.md").write_text(f"# Machines\n\n## {git_sync.host()}\n", encoding="utf-8")
            code, out, _ = b.start()
            self.assertIn(f"runs on host `{git_sync.host()}`", ctx(out))
        finally:
            b.cleanup()


class TestPullGaps(unittest.TestCase):
    def setUp(self):
        self.b = SyncBrain()
        self.gd = Path(run(self.b.root, "rev-parse", "--absolute-git-dir").stdout.strip())

    def tearDown(self):
        self.b.cleanup()

    def test_index_lock_is_skipped(self):
        self.b.on_b("wiki/x.md", "x\n")
        (self.gd / "index.lock").write_text("", encoding="utf-8")
        self.assertEqual(self.b.pull(), {"state": "skipped", "detail": "index.lock present", "commits": 0})
        self.assertFalse((self.b.root / "wiki/x.md").exists())

    def test_merge_in_progress_is_skipped(self):
        self.b.on_b("wiki/x.md", "x\n")
        (self.gd / "MERGE_HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
        self.assertEqual(self.b.pull(), {"state": "skipped", "detail": "merge in progress", "commits": 0})

    def test_rebase_apply_is_skipped(self):
        (self.gd / "rebase-apply").mkdir()
        self.assertEqual(self.b.pull(), {"state": "skipped", "detail": "rebase in progress", "commits": 0})

    def test_config_without_a_git_section_still_pulls(self):
        self.b.on_b("wiki/x.md", "x\n")
        res = git_sync.pull(self.b.root, {})
        self.assertEqual((res["state"], res["commits"]), ("pulled", 1))

    def _timing_out(self, verb):
        real = git_sync._git

        def fake(root, *args, **kw):
            if args and args[0] == verb:
                raise subprocess.TimeoutExpired(["git", verb], 1)
            return real(root, *args, **kw)

        return mock.patch.object(git_sync, "_git", fake)

    def test_fetch_timeout_is_failed(self):
        self.b.on_b("wiki/x.md", "x\n")
        with self._timing_out("fetch"):
            res = self.b.pull()
        self.assertEqual(res["state"], "failed")
        self.assertIn("timed out", res["detail"])
        self.assertFalse((self.b.root / "wiki/x.md").exists())

    def test_fast_forward_timeout_is_failed_not_blocked(self):
        self.b.on_b("wiki/x.md", "x\n")
        with self._timing_out("merge"):
            res = self.b.pull()
        self.assertEqual(res["state"], "failed")
        self.assertIn("timed out", res["detail"])

    def test_git_not_runnable_for_the_fetch_is_failed(self):
        real = git_sync._git

        def fake(root, *args, **kw):
            if args and args[0] == "fetch":
                raise OSError("no git")
            return real(root, *args, **kw)

        with mock.patch.object(git_sync, "_git", fake):
            res = self.b.pull()
        self.assertEqual(res["state"], "failed")
        self.assertIn("not runnable", res["detail"])


class TestMachineLineHostNames(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / ".brain").mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def machines(self, text):
        (self.tmp / ".brain/machines.md").write_text(text, encoding="utf-8")

    def test_host_is_the_short_name_without_the_domain(self):
        with mock.patch("socket.gethostname", return_value="Work-WS.example.org"):
            self.assertEqual(git_sync.host(), "Work-WS")

    def test_fully_qualified_host_matches_a_short_heading_ignoring_case(self):
        self.machines("# Machines\n\n## mac\n\n## work-ws (Linux workstation)\n\n- data in /data\n")
        with mock.patch("socket.gethostname", return_value="Work-WS.example.org"):
            line = git_sync.machine_line(self.tmp)
        self.assertIn("host `Work-WS`", line)
        self.assertIn("## work-ws (Linux workstation)", line)
        self.assertNotIn("which has no", line)

    def test_only_the_matching_section_is_named(self):
        self.machines("# Machines\n\n## mac\n\n## work-ws\n")
        with mock.patch("socket.gethostname", return_value="mac"):
            line = git_sync.machine_line(self.tmp)
        self.assertIn("## mac`", line)
        self.assertNotIn("work-ws", line)

    def test_level_three_heading_is_not_a_machine_section(self):
        self.machines("# Machines\n\n### mac\n")
        with mock.patch("socket.gethostname", return_value="mac"):
            self.assertIn("which has no `## mac` section", git_sync.machine_line(self.tmp))

    def test_empty_host_name_never_matches(self):
        self.machines("# Machines\n\n## mac\n")
        with mock.patch("socket.gethostname", return_value=""):
            self.assertIn("which has no", git_sync.machine_line(self.tmp))


class TestSessionStartOrder(unittest.TestCase):
    def setUp(self):
        self.b = SyncBrain()

    def tearDown(self):
        self.b.cleanup()

    def test_sync_note_comes_before_the_day_opening_note(self):
        self.b.on_b("wiki/x.md", "x\n")  # a pull, and no day page on the other machine: the day opens too
        code, out, _ = self.b.start()
        msg = out["systemMessage"]
        self.assertIn("aperto", msg)
        self.assertTrue(msg.startswith("📓 scaricati 1 commit da GitHub; "), msg)

    def test_failed_sync_note_comes_before_the_day_opening_note(self):
        run(self.b.root, "remote", "set-url", "origin", str(self.b.tmp / "missing.git"))
        code, out, _ = self.b.start()
        msg = out["systemMessage"]
        self.assertIn("aperto", msg)
        self.assertTrue(msg.startswith("📓 allineamento con GitHub non fatto; "), msg)


if __name__ == "__main__":
    unittest.main()
