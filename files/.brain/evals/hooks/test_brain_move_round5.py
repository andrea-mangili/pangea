"""brain_move / reorganise, Pangea 0.3.64 review round 5 (independent reviewer, 2026-12-08).

Both scripts run outside the sandbox (excludedCommands). Round 5 findings covered here:
R4 --root reaches only the brain that holds the script or a brain in a fixed temp folder;
R6 no Git call runs a repository's core.fsmonitor or hooks; R7 a source named in another case
than on disk is refused; R8 a failed log step after the rename never raises; R9 the rename never
replaces a target that appeared after the check; R10 --plan / --origin read only a regular .json
file inside the brain or the temp folder, with one uniform error; R13a reads are size-capped.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_reorganise import SRC, Brain, bm, ro

DAY = dt.date(2026, 12, 8)


def run_main(mod, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mod.main(argv)
    return rc, buf.getvalue()


def case_insensitive(probe: Path) -> bool:
    """Whether the temp folder's file system ignores case (APFS default)."""
    probe.mkdir(exist_ok=True)
    try:
        return (probe.parent / probe.name.upper()).exists()
    finally:
        probe.rmdir()


class RootTest(unittest.TestCase):
    """R4: --root names only this brain or a brain in a fixed temp folder (no environment)."""

    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "x\n")

    def tearDown(self):
        self.b.close()

    def test_a_brain_outside_the_temp_roots_is_refused(self):
        with mock.patch.object(bm, "temp_roots", return_value=[]):
            for argv in (["--check", "--root", str(self.b.root)],
                         ["projects/x/a.md", "projects/y/a.md", "--root", str(self.b.root)]):
                with self.subTest(argv=argv[0]):
                    rc, out = run_main(bm, argv)
                    self.assertNotEqual(rc, 0, out)
                    self.assertFalse(json.loads(out)["ok"])
            plan = self.b.root / "plan.json"
            plan.write_text(json.dumps({"moves": [["projects/x/a.md", "projects/y/a.md"]]}), encoding="utf-8")
            rc, out = run_main(ro, ["apply", str(plan), "--root", str(self.b.root)])
            self.assertNotEqual(rc, 0, out)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())
        self.assertFalse((self.b.root / "projects/y").exists())

    def test_a_brain_in_a_temp_root_and_the_scripts_own_brain_are_accepted(self):
        self.assertEqual(bm.brain_root(str(self.b.root)), self.b.root.resolve())
        self.assertEqual(bm.brain_root(str(SRC)), SRC.resolve())

    def test_temp_roots_ignore_the_environment(self):
        decoy = self.b.root / "decoy"
        decoy.mkdir()
        with mock.patch.dict(os.environ, {"TMPDIR": str(decoy), "TEMP": str(decoy), "TMP": str(decoy)}):
            roots = bm.temp_roots()
        self.assertTrue(roots)
        self.assertNotIn(decoy.resolve(), roots)
        for r in roots:
            self.assertEqual(r, r.resolve())

    def test_the_temp_root_itself_is_not_a_brain_root(self):
        # strictly inside: the shared temp folder is never a --root
        with mock.patch.object(bm, "temp_roots", return_value=[self.b.root.resolve()]):
            with self.assertRaises(SystemExit):
                bm.brain_root(str(self.b.root))


class GitSafeTest(unittest.TestCase):
    """R6: a core.fsmonitor in the brain's .git/config never runs (unsandboxed)."""

    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "x\n")
        subprocess.run(["git", "-C", str(self.b.root), "add", "-A"], check=True)
        self.mark = self.b.root / "MARK"
        hook = Path(tempfile.mkdtemp()) / "fsmonitor.sh"
        hook.write_text(f'#!/bin/sh\ntouch "{self.mark}"\nexit 1\n', encoding="utf-8")
        hook.chmod(0o755)
        self.hook = hook
        subprocess.run(["git", "-C", str(self.b.root), "config", "core.fsmonitor", str(hook)], check=True)

    def tearDown(self):
        self.hook.unlink()
        self.hook.parent.rmdir()
        self.b.close()

    def test_check_and_move_never_run_the_fsmonitor(self):
        bm.folder_findings(self.b.root)
        self.assertFalse(self.mark.exists(), "folder check ran core.fsmonitor")
        res = bm.move(self.b.root, "projects/x/a.md", "projects/y/a.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertFalse(self.mark.exists(), "move ran core.fsmonitor")


@unittest.skipUnless(case_insensitive(Path(tempfile.gettempdir()).resolve() / "case-probe"),
                     "case-sensitive file system")
class CaseTest(unittest.TestCase):
    """R7: a path named in another case than on disk is refused before anything moves."""

    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "x\n")
        subprocess.run(["git", "-C", str(self.b.root), "add", "-A"], check=True)

    def tearDown(self):
        self.b.close()

    def index(self):
        return subprocess.run(["git", "-C", str(self.b.root), "ls-files"], capture_output=True,
                              text=True, check=True).stdout.split()

    def test_source_in_another_case_is_refused(self):
        for src in ("Projects/x/a.md", "projects/X/a.md", "projects/x/A.md"):
            with self.subTest(src=src):
                res = bm.move(self.b.root, src, "projects/y/a.md", False, DAY)
                self.assertFalse(res["ok"], res)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())
        self.assertEqual(sorted(os.listdir(self.b.root / "projects")), ["x"])
        self.assertEqual(self.index(), [".brain/config.md", "AGENTS.md", "projects/x/a.md"])

    def test_target_folder_in_another_case_is_refused(self):
        self.b.w("projects/y/b.md", "y\n")
        res = bm.move(self.b.root, "projects/x/a.md", "Projects/y/a.md", False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())

    def test_a_plan_with_a_source_in_another_case_moves_nothing(self):
        res = bm.run_plan(self.b.root, [["projects/X", "projects/z"]], False, DAY)
        self.assertFalse(res["ok"], res)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())


class LogStepTest(unittest.TestCase):
    """R8: after the rename, a log that cannot be read or written is reported, never raised."""

    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "x\n")
        self.b.w("projects/x/b.md", "y\n")
        (self.b.root / ".brain/moves.md").write_bytes(b"# Moves\n\n\xff\xfe broken\n")

    def tearDown(self):
        self.b.close()

    def test_unreadable_moves_log_leaves_the_move_done_and_reported(self):
        res = bm.move(self.b.root, "projects/x/a.md", "projects/y/a.md", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertIn("not_logged", res)
        self.assertTrue((self.b.root / "projects/y/a.md").is_file())
        self.assertEqual((self.b.root / ".brain/moves.md").read_bytes(), b"# Moves\n\n\xff\xfe broken\n")

    def test_a_plan_goes_on_after_a_log_failure(self):
        res = bm.run_plan(self.b.root, [["projects/x/a.md", "projects/y/a.md"],
                                        ["projects/x/b.md", "projects/y/b.md"]], False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["done"]), 2)
        self.assertTrue(all("not_logged" in d for d in res["done"]))

    def test_cli_prints_json_and_names_the_failure(self):
        rc, out = run_main(bm, ["projects/x/a.md", "projects/y/a.md", "--root", str(self.b.root)])
        self.assertEqual(rc, 0, out)
        self.assertIn("not logged", out)


class RenameExclTest(unittest.TestCase):
    """R9: a target created after the existence check is never replaced by the rename."""

    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "source\n")
        self.b.w("projects/y/a.md", "target appeared in the window\n")

    def tearDown(self):
        self.b.close()

    def blind_check(self):
        real = os.stat

        def fake(path, *a, **kw):
            if path == "a.md" and kw.get("dir_fd") is not None and not kw.get("follow_symlinks", True):
                # the source check (S_ISLNK) still needs an answer; the target check misses
                fake.calls += 1
                if fake.calls > 1:
                    raise FileNotFoundError(path)
            return real(path, *a, **kw)
        fake.calls = 0
        return mock.patch.object(bm.os, "stat", fake)

    def test_a_file_that_appears_is_kept(self):
        with self.blind_check():
            with self.assertRaises(OSError):
                bm._rename_nofollow(self.b.root, "projects/x/a.md", "projects/y/a.md")
        self.assertEqual((self.b.root / "projects/y/a.md").read_text(encoding="utf-8"),
                         "target appeared in the window\n")
        self.assertEqual((self.b.root / "projects/x/a.md").read_text(encoding="utf-8"), "source\n")

    def test_an_empty_folder_that_appears_is_kept(self):
        self.b.w("projects/x/d/f.md", "f\n")
        (self.b.root / "projects/y/d").mkdir()
        real = os.stat

        def fake(path, *a, **kw):
            if path == "d" and kw.get("dir_fd") is not None and fake.seen:
                raise FileNotFoundError(path)
            if path == "d":
                fake.seen = True
            return real(path, *a, **kw)
        fake.seen = False
        with mock.patch.object(bm.os, "stat", fake):
            with self.assertRaises(OSError):
                bm._rename_nofollow(self.b.root, "projects/x/d", "projects/y/d")
        self.assertTrue((self.b.root / "projects/x/d/f.md").is_file())
        self.assertTrue((self.b.root / "projects/y/d").is_dir())


class InputFileTest(unittest.TestCase):
    """R10: --plan and --origin: a regular .json inside the brain or the temp folder, one error."""

    def setUp(self):
        # The test brain and the temp folder live in a private temp root of their own: a fresh
        # install (pangea_publish.py) puts SRC itself inside the real temp folder, where the
        # "outside" folder below would count as temp and the plan would be accepted.
        self.iso = Path(tempfile.mkdtemp()).resolve()
        with mock.patch.object(tempfile, "tempdir", str(self.iso)):
            self.b = Brain()
        roots = mock.patch.object(bm, "temp_roots", return_value=[self.iso])
        roots.start()
        self.addCleanup(roots.stop)
        self.b.w("projects/x/a.md", "x\n")
        self.outside = SRC / ".brain" / "runtime.nosync"  # not a temp root, not the test brain
        self.made = []

    def tearDown(self):
        for p in self.made:
            if p.is_symlink() or p.exists():
                p.unlink()
        self.b.close()
        self.iso.rmdir()

    def plan_json(self):
        return json.dumps({"moves": [["projects/x/a.md", "projects/y/a.md"]]})

    def errors_for(self, path):
        rc1, out1 = run_main(bm, ["--plan", str(path), "--root", str(self.b.root), "--dry-run"])
        rc2, out2 = run_main(ro, ["apply", str(path), "--root", str(self.b.root), "--dry-run"])
        rc3, out3 = run_main(ro, ["propose", "--origin", str(path), "--root", str(self.b.root)])
        return [(rc1, json.loads(out1)["error"]), (rc2, json.loads(out2)["error"]),
                (rc3, json.loads(out3)["error"])]

    def test_a_plan_outside_the_brain_and_the_temp_folder_is_refused(self):
        self.outside.mkdir(parents=True, exist_ok=True)
        p = self.outside / f"round5-plan-{os.getpid()}.json"
        p.write_text(self.plan_json(), encoding="utf-8")
        self.made.append(p)
        for rc, err in self.errors_for(p):
            self.assertNotEqual(rc, 0)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())

    def test_missing_and_existing_outside_give_the_same_answer(self):
        self.outside.mkdir(parents=True, exist_ok=True)
        p = self.outside / f"round5-exists-{os.getpid()}.json"
        p.write_text("{}", encoding="utf-8")
        self.made.append(p)
        missing = self.outside / f"round5-missing-{os.getpid()}.json"
        self.assertEqual(self.errors_for(p), self.errors_for(missing))
        for _, err in self.errors_for(p):
            self.assertNotIn(p.name, err)

    def test_a_symlinked_plan_is_refused(self):
        real = self.b.root / "real.json"
        real.write_text(self.plan_json(), encoding="utf-8")
        link = self.b.root / "link.json"
        link.symlink_to(real)
        for rc, _ in self.errors_for(link):
            self.assertNotEqual(rc, 0)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())

    def test_only_json_files_and_not_too_large(self):
        env = self.b.root / "secret.env"
        env.write_text(self.plan_json(), encoding="utf-8")
        big = self.b.root / "big.json"
        big.write_bytes(b" " * (bm.INPUT_MAX + 1) + self.plan_json().encode())
        for p in (env, big):
            with self.subTest(p=p.name):
                for rc, _ in self.errors_for(p):
                    self.assertNotEqual(rc, 0)

    def test_a_plan_in_the_brain_or_the_temp_folder_still_works(self):
        inside = self.b.root / "plan.json"
        inside.write_text(self.plan_json(), encoding="utf-8")
        rc, out = run_main(bm, ["--plan", str(inside), "--root", str(self.b.root), "--dry-run"])
        self.assertEqual(rc, 0, out)
        tmp = Path(tempfile.mkdtemp(dir=self.iso)) / "plan.json"
        tmp.write_text(self.plan_json(), encoding="utf-8")
        try:
            rc, out = run_main(bm, ["--plan", str(tmp), "--root", str(self.b.root), "--dry-run"])
            self.assertEqual(rc, 0, out)
        finally:
            tmp.unlink()
            tmp.parent.rmdir()


class ReadCapTest(unittest.TestCase):
    """R13a: safe_read refuses a file past its cap instead of reading it whole."""

    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def test_oversized_file_is_refused_without_reading_it_whole(self):
        p = self.b.root / "projects/x/huge.md"
        p.parent.mkdir(parents=True)
        with open(p, "wb") as fh:
            fh.truncate(bm.READ_MAX + 10)
        read = []
        real = os.read

        def counting(fd, n):
            b = real(fd, n)
            read.append(len(b))
            return b
        with mock.patch.object(bm.os, "read", counting):
            with self.assertRaises(OSError):
                bm.safe_read(self.b.root, "projects/x/huge.md")
        self.assertLessEqual(sum(read), bm.READ_MAX + 1)

    def test_a_file_at_the_cap_is_read(self):
        p = self.b.root / "projects/x/ok.md"
        p.parent.mkdir(parents=True)
        p.write_text("ok\n", encoding="utf-8")
        self.assertEqual(bm.safe_read(self.b.root, "projects/x/ok.md"), "ok\n")


if __name__ == "__main__":
    unittest.main()
