"""Tests for doctor.py (brain-lint): one read-only health report for a brain.

the news digest rb-032 (LifeOS `lifeos doctor`), kernel 0.3.49: one command that runs
the brain's existing checks (brain_lint with wiki and memory lints, brain_check,
Pangea update status), prints OK / WARN / FAIL with a fix for each problem, and
changes nothing.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_doctor.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC  # noqa: E402

DOCTOR = SRC / ".claude/skills/brain-lint/scripts/doctor.py"


_STUB = None


def setUpModule():
    """brain_check calls `claude --version` and `claude plugin ...`: a stub answers, never the real CLI."""
    global _STUB
    _STUB = (tempfile.TemporaryDirectory(), os.environ.get("PATH", ""))
    stub = Path(_STUB[0].name) / "claude"
    stub.write_text("#!/bin/sh\n[ \"$1\" = --version ] && echo '2.1.0 (stub)' && exit 0\nexit 1\n", encoding="utf-8")
    stub.chmod(0o755)
    os.environ["PATH"] = _STUB[0].name + os.pathsep + _STUB[1]


def tearDownModule():
    os.environ["PATH"] = _STUB[1]
    _STUB[0].cleanup()


def run(root: Path) -> tuple[int, dict]:
    p = subprocess.run([PY, str(DOCTOR), "--root", str(root), "--json"],
                       capture_output=True, text=True, timeout=120)
    return p.returncode, json.loads(p.stdout)


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def by_check(report: dict, name: str) -> list[dict]:
    return [r for r in report["results"] if r["check"].startswith(name)]


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_folder_fails_with_a_fix(self):
        code, rep = run(self.root)
        self.assertEqual(code, 1)
        self.assertFalse(rep["ok"])
        lint = by_check(rep, "brain_lint")
        self.assertTrue(lint and lint[0]["level"] == "FAIL")
        self.assertIn("fix", lint[0])
        self.assertTrue(all("fix" in r for r in rep["results"] if r["level"] != "OK"))

    def test_python_version_reported(self):
        _, rep = run(self.root)
        py = by_check(rep, "python")
        self.assertEqual(py[0]["level"], "OK")

    def test_not_connected_to_pangea_is_a_warning(self):
        _, rep = run(self.root)
        pg = by_check(rep, "pangea")
        self.assertEqual(pg[0]["level"], "WARN")
        self.assertIn("connect --dry-run", pg[0]["fix"])

    def test_failed_update_is_a_failure_with_its_reason(self):
        (self.root / ".brain/runtime.nosync/pangea").mkdir(parents=True)
        (self.root / ".brain/kernel-lock.json").write_text("{}", encoding="utf-8")
        (self.root / ".brain/runtime.nosync/pangea/last.json").write_text(
            json.dumps({"result": "failed", "reason": "signature not valid"}), encoding="utf-8")
        _, rep = run(self.root)
        pg = by_check(rep, "pangea")[0]
        self.assertEqual(pg["level"], "FAIL")
        self.assertIn("signature not valid", pg["detail"])

    def test_up_to_date_is_ok(self):
        (self.root / ".brain/runtime.nosync/pangea").mkdir(parents=True)
        (self.root / ".brain/kernel-lock.json").write_text("{}", encoding="utf-8")
        (self.root / ".brain/runtime.nosync/pangea/last.json").write_text(
            json.dumps({"result": "up-to-date", "to": "0.3.49"}), encoding="utf-8")
        _, rep = run(self.root)
        self.assertEqual(by_check(rep, "pangea")[0]["level"], "OK")

    def test_changes_nothing(self):
        (self.root / ".brain").mkdir()
        (self.root / ".brain/config.md").write_text("x\n", encoding="utf-8")
        before = snapshot(self.root)
        run(self.root)
        self.assertEqual(snapshot(self.root), before)

    def test_default_root_is_the_brain_holding_the_script(self):
        p = subprocess.run([PY, str(DOCTOR), "--json"], capture_output=True, text=True,
                           timeout=300, cwd=self.root)
        rep = json.loads(p.stdout)
        self.assertEqual(rep["root"], str(SRC.resolve()))
        self.assertFalse(any("could not run" in r["detail"] for r in by_check(rep, "brain_lint")))

    # Plan 0.3.64 item 5 (work-brain on the Mac, 2026-11-11): a fresh `git clone` on a second
    # computer has no settings.local.json and no runtime folder, and never ran a session, so it
    # never pulled or updated. Doctor names each missing piece with its one command.
    def _brain(self):
        (self.root / "memory/auto").mkdir(parents=True, exist_ok=True)
        (self.root / ".claude").mkdir(exist_ok=True)

    def _local(self, data):
        (self.root / ".claude").mkdir(exist_ok=True)
        (self.root / ".claude/settings.local.json").write_text(
            data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def _session_ran(self):
        (self.root / ".brain/runtime.nosync/audit").mkdir(parents=True)

    def test_clone_without_local_settings_names_attach(self):
        self._brain()
        self._session_ran()
        _, rep = run(self.root)
        row = by_check(rep, "machine settings")[0]
        self.assertEqual(row["level"], "WARN")
        self.assertIn("missing", row["detail"])
        self.assertIn("python3 .claude/skills/brain-lint/scripts/attach_machine.py", row["fix"])
        self.assertIn("Terminal", row["fix"])

    def test_local_settings_pointing_elsewhere_names_attach(self):
        # A moved or copied brain keeps the old folder's path: auto memory lands in the old brain.
        self._brain()
        self._session_ran()
        self._local({"autoMemoryDirectory": "/somewhere/else/memory/auto"})
        _, rep = run(self.root)
        row = by_check(rep, "machine settings")[0]
        self.assertEqual(row["level"], "WARN")
        self.assertIn("another folder", row["detail"])
        self.assertIn("attach_machine.py", row["fix"])

    def test_placeholder_or_broken_local_settings_names_attach(self):
        # work-brain on Linux: the sandbox leaves 0-byte placeholders at protected paths (plan 16c).
        for data in ("", "{not json", "[]", {"other": 1}):
            with self.subTest(data=data):
                self._brain()
                self._local(data)
                _, rep = run(self.root)
                row = by_check(rep, "machine settings")[0]
                self.assertEqual(row["level"], "WARN", row)
                self.assertIn("attach_machine.py", row["fix"])

    def test_local_settings_for_this_clone_are_ok(self):
        self._brain()
        self._session_ran()
        self._local({"autoMemoryDirectory": str(self.root / "memory/auto"), "env": {"X": "1"}})
        _, rep = run(self.root)
        self.assertEqual(by_check(rep, "machine settings")[0]["level"], "OK")
        self.assertEqual(by_check(rep, "machine session")[0]["level"], "OK")

    def test_home_relative_path_to_this_clone_is_ok(self):
        self._brain()
        home = self.root.resolve().parent
        self._local({"autoMemoryDirectory": f"~/{self.root.resolve().name}/memory/auto"})
        p = subprocess.run([PY, str(DOCTOR), "--root", str(self.root), "--json"], capture_output=True,
                           text=True, timeout=120, env={**os.environ, "HOME": str(home)})
        rep = json.loads(p.stdout)
        self.assertEqual(by_check(rep, "machine settings")[0]["level"], "OK")

    def test_clone_that_never_ran_a_session_says_so(self):
        # Without a session the brain never pulls, never updates from Pangea, never journals.
        for make_empty in (False, True):
            with self.subTest(runtime_folder_exists=make_empty):
                if make_empty:
                    (self.root / ".brain/runtime.nosync").mkdir(parents=True, exist_ok=True)
                _, rep = run(self.root)
                row = by_check(rep, "machine session")[0]
                self.assertEqual(row["level"], "WARN")
                self.assertIn("never", row["detail"])
                self.assertIn("open Claude Code in this folder", row["fix"])

    def test_clone_shaped_brain_changes_nothing(self):
        (self.root / ".brain").mkdir()
        (self.root / ".brain/config.md").write_text("x\n", encoding="utf-8")
        self._local("")
        before = snapshot(self.root)
        run(self.root)
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse((self.root / ".brain/runtime.nosync").exists())

    # Plan 0.3.63 § To do item 3: after a migration's swap, files left behind as secret by name (.env, keys)
    # are listed in .brain/retired.nosync/secrets-to-copy.json; the owner copies them by hand. Neutral names
    # stand in for secret ones (the test sandbox denies reading real ones); the doctor goes by the list.
    def _secrets(self, paths, old="/old/life"):
        (self.root / ".brain/retired.nosync").mkdir(parents=True, exist_ok=True)
        (self.root / ".brain/retired.nosync/secrets-to-copy.json").write_text(
            json.dumps({"from": old, "paths": paths}), encoding="utf-8")

    def test_secrets_not_copied_yet_are_named_with_the_command(self):
        self._secrets(["api-token.txt", "keys/a b.cred"])
        (self.root / "api-token.txt").write_text("x", encoding="utf-8")
        _, rep = run(self.root)
        row = by_check(rep, "migration secrets")[0]
        self.assertEqual(row["level"], "WARN")
        self.assertIn("keys/a b.cred", row["detail"])
        self.assertNotIn("api-token.txt", row["detail"])
        self.assertIn("cp -p '/old/life/keys/a b.cred'", row["fix"])
        self.assertIn("mkdir -p", row["fix"])

    def test_a_secret_folder_not_copied_gets_cp_r(self):
        self._secrets(["conf/vault.d/"])
        _, rep = run(self.root)
        row = by_check(rep, "migration secrets")[0]
        self.assertEqual(row["level"], "WARN")
        self.assertIn("cp -pR /old/life/conf/vault.d ", row["fix"])
        (self.root / "conf/vault.d").mkdir(parents=True)
        _, rep = run(self.root)
        self.assertEqual(by_check(rep, "migration secrets")[0]["level"], "OK")

    def test_secrets_all_in_place_are_ok(self):
        self._secrets(["api-token.txt"])
        (self.root / "api-token.txt").write_text("x", encoding="utf-8")
        _, rep = run(self.root)
        self.assertEqual(by_check(rep, "migration secrets")[0]["level"], "OK")

    def test_no_list_no_secrets_row(self):
        _, rep = run(self.root)
        self.assertEqual(by_check(rep, "migration secrets"), [])

    def test_an_unreadable_list_is_a_warning(self):
        (self.root / ".brain/retired.nosync").mkdir(parents=True)
        (self.root / ".brain/retired.nosync/secrets-to-copy.json").write_text("{bad", encoding="utf-8")
        _, rep = run(self.root)
        self.assertEqual(by_check(rep, "migration secrets")[0]["level"], "WARN")

    def test_a_path_outside_the_brain_is_ignored(self):
        self._secrets(["../escape.txt", "/etc/hosts"])
        _, rep = run(self.root)
        row = by_check(rep, "migration secrets")[0]
        self.assertEqual(row["level"], "WARN")
        self.assertIn("not a path inside", row["detail"])

    def test_plain_output_names_each_fix(self):
        p = subprocess.run([PY, str(DOCTOR), "--root", str(self.root)],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 1)
        self.assertIn("FAIL", p.stdout)
        self.assertIn("fix:", p.stdout)


def load_doctor():
    import importlib.util
    spec = importlib.util.spec_from_file_location("doctor_under_test", DOCTOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SandboxGlobTest(unittest.TestCase):
    """Plan 0.3.64 item 15: Linux's sandbox ignores globs in denyWrite; the doctor names what only a glob covers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".brain/sub").mkdir(parents=True)
        for rel in (".brain/config.md", ".brain/mine.md", ".brain/sub/deep.md", ".brain/notes.txt"):
            (self.root / rel).write_text("x")
        (self.root / ".claude").mkdir()
        (self.root / ".claude/settings.json").write_text(json.dumps({"sandbox": {"filesystem": {
            "denyWrite": ["./.brain/*.md", "./.brain/config.md", "./AGENTS.md"]}}}))
        self.doctor = load_doctor()
        self.doctor.results.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def test_on_linux_a_file_only_a_glob_covers_is_named(self):
        self.doctor.check_sandbox_globs(self.root, "linux")
        rows = [r for r in self.doctor.results if r["check"] == "sandbox globs"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["level"], "WARN")
        self.assertIn(".brain/mine.md", rows[0]["detail"])
        self.assertNotIn("config.md", rows[0]["detail"])
        self.assertNotIn("deep.md", rows[0]["detail"])
        self.assertIn("denyWrite", rows[0]["fix"])

    def test_on_linux_all_covered_is_ok(self):
        (self.root / ".brain/mine.md").unlink()
        self.doctor.check_sandbox_globs(self.root, "linux")
        rows = [r for r in self.doctor.results if r["check"] == "sandbox globs"]
        self.assertEqual([r["level"] for r in rows], ["OK"])

    def test_local_settings_count_as_covering(self):
        (self.root / ".claude/settings.local.json").write_text(json.dumps({"sandbox": {"filesystem": {
            "denyWrite": ["./.brain/mine.md"]}}}))
        self.doctor.check_sandbox_globs(self.root, "linux")
        self.assertEqual([r["level"] for r in self.doctor.results if r["check"] == "sandbox globs"], ["OK"])

    def test_on_macos_nothing_is_reported(self):
        self.doctor.check_sandbox_globs(self.root, "darwin")
        self.assertEqual(self.doctor.results, [])

    def test_unreadable_settings_are_silent(self):
        (self.root / ".claude/settings.json").write_text("{not json")
        self.doctor.check_sandbox_globs(self.root, "linux")
        self.assertEqual(self.doctor.results, [])


class SandboxGlobExtraTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / ".brain").mkdir()
        (self.root / ".brain/mine.md").write_text("x")
        (self.root / ".claude").mkdir()
        self.doctor = load_doctor()
        self.doctor.results.clear()

    def _settings(self, deny):
        (self.root / ".claude/settings.json").write_text(
            json.dumps({"sandbox": {"filesystem": {"denyWrite": deny}}}))

    def test_file_matched_by_two_globs_is_listed_once(self):
        # Requirement: the warning names each unprotected file, and its count is the number of files.
        self._settings(["./.brain/*.md", "./.brain/m*.md"])
        self.doctor.check_sandbox_globs(self.root, "linux")
        row = [r for r in self.doctor.results if r["check"] == "sandbox globs"][0]
        self.assertEqual(row["level"], "WARN")
        self.assertIn("1 protected file(s): .brain/mine.md", row["detail"])
        self.assertEqual(row["detail"].count("mine.md"), 1)

    def test_recursive_glob_is_not_expanded(self):
        # `**` is out of scope for the segment matcher: it must not be reported as uncovered files.
        self._settings(["./**/*.md"])
        self.doctor.check_sandbox_globs(self.root, "linux")
        self.assertEqual([r["level"] for r in self.doctor.results if r["check"] == "sandbox globs"], ["OK"])


class ExcludedScriptsDoctorTest(unittest.TestCase):
    """Plan 0.3.64 item 20: the doctor warns about scripts run unsandboxed that a session can edit."""

    def setUp(self):
        from test_hooks import Brain
        self.b = Brain()
        self.addCleanup(self.b.cleanup)
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.home, True)
        self.doctor = load_doctor()
        self.doctor.results.clear()

    def rows(self):
        return [r for r in self.doctor.results if r["check"] == "excluded scripts"]

    def test_script_inside_the_brain_outside_claude_warns(self):
        (self.b.root / ".claude/settings.local.json").write_text(json.dumps(
            {"sandbox": {"excludedCommands": ["python3 projects/run.py *", "python3 .claude/x.py"]}}))
        self.doctor.check_excluded_scripts(self.b.root, str(self.home))
        rows = self.rows()
        self.assertEqual([r["level"] for r in rows], ["WARN"])
        self.assertIn("projects/run.py", rows[0]["detail"])
        self.assertIn("1 script(s)", rows[0]["detail"])
        self.assertNotIn(".claude/x.py", rows[0]["detail"])
        self.assertIn("excludedCommands", rows[0]["fix"])

    def test_nothing_exposed_is_ok(self):
        self.doctor.check_excluded_scripts(self.b.root, str(self.home))
        self.assertEqual([r["level"] for r in self.rows()], ["OK"])

    def test_broken_config_warns(self):
        (self.b.root / ".brain/config.md").write_text("no config")
        self.doctor.check_excluded_scripts(self.b.root, str(self.home))
        rows = self.rows()
        self.assertEqual([r["level"] for r in rows], ["WARN"])
        self.assertIn("config", rows[0]["detail"])

    def test_imports_helpers_without_prior_path_and_restores_sys_path(self):
        from test_hooks import Brain
        b = Brain()
        self.addCleanup(b.cleanup)
        doctor = load_doctor()
        doctor.results.clear()
        lib = str(Path(doctor.__file__).resolve().parents[2] / "hooks" / "_lib")
        saved_path = list(sys.path)
        saved_mods = {n: sys.modules.pop(n) for n in ("shell_guard", "brain_common") if n in sys.modules}
        sys.path[:] = [p for p in sys.path if os.path.realpath(p) != os.path.realpath(lib)]
        before = list(sys.path)

        def restore():
            sys.path[:] = saved_path
            for n in ("shell_guard", "brain_common"):
                sys.modules.pop(n, None)
            sys.modules.update(saved_mods)
        self.addCleanup(restore)
        doctor.check_excluded_scripts(b.root, tempfile.mkdtemp())
        rows = [r for r in doctor.results if r["check"] == "excluded scripts"]
        self.assertEqual([r["level"] for r in rows], ["OK"])
        self.assertEqual(sys.path, before)

    def test_sys_path_restored_when_config_is_broken(self):
        from test_hooks import Brain
        b = Brain()
        self.addCleanup(b.cleanup)
        (b.root / ".brain/config.md").write_text("no config")
        doctor = load_doctor()
        doctor.results.clear()
        lib = str(Path(doctor.__file__).resolve().parents[2] / "hooks" / "_lib")
        saved_path = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), saved_path))
        sys.path[:] = [p for p in sys.path if os.path.realpath(p) != os.path.realpath(lib)]
        before = list(sys.path)
        doctor.check_excluded_scripts(b.root, tempfile.mkdtemp())
        self.assertEqual(sys.path, before)


class LibraryPathTest(unittest.TestCase):
    """Plan 0.3.64 item 28b (work-brain diary 2026-11-23): an excluded command inherits the caller's
    environment; on Linux an empty or relative LD_LIBRARY_PATH element makes ld.so search the current
    directory, so a library planted in the brain root loads into every unsandboxed command."""

    def setUp(self):
        self.doctor = load_doctor()
        self.doctor.results.clear()

    def rows(self):
        return [r for r in self.doctor.results if r["check"] == "library path"]

    def test_empty_element_warns_on_linux(self):
        for value in ("/opt/cuda/lib64:", ":/opt/cuda/lib64", "/a::/b", ":", "/opt/lib;", "/a;;/b"):
            with self.subTest(value=value):
                self.doctor.results.clear()
                self.doctor.check_library_path({"LD_LIBRARY_PATH": value}, "linux")
                rows = self.rows()
                self.assertEqual([r["level"] for r in rows], ["WARN"])
                self.assertIn("${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}", rows[0]["fix"])

    def test_relative_element_warns_on_linux(self):
        for value in ("/a:.", "lib:/a", "/a:./lib", "/opt/lib;lib"):
            with self.subTest(value=value):
                self.doctor.results.clear()
                self.doctor.check_library_path({"LD_LIBRARY_PATH": value}, "linux")
                self.assertEqual([r["level"] for r in self.rows()], ["WARN"])

    def test_absolute_elements_ok_on_linux(self):
        self.doctor.check_library_path({"LD_LIBRARY_PATH": "/opt/cuda/lib64:/usr/local/lib"}, "linux")
        self.assertEqual([r["level"] for r in self.rows()], ["OK"])

    def test_unset_ok_on_linux(self):
        self.doctor.check_library_path({}, "linux")
        self.assertEqual([r["level"] for r in self.rows()], ["OK"])

    def test_empty_value_ok_on_linux(self):
        # glibc reads the variable only when it is non-empty
        self.doctor.check_library_path({"LD_LIBRARY_PATH": ""}, "linux")
        self.assertEqual([r["level"] for r in self.rows()], ["OK"])

    def test_origin_elements_ok_on_linux(self):
        self.doctor.check_library_path({"LD_LIBRARY_PATH": "$ORIGIN/lib:${ORIGIN}/../lib:/usr/lib"}, "linux")
        self.assertEqual([r["level"] for r in self.rows()], ["OK"])

    def test_silent_off_linux(self):
        self.doctor.check_library_path({"LD_LIBRARY_PATH": "/a:"}, "darwin")
        self.assertEqual(self.doctor.results, [])

    def test_message_names_the_bad_elements(self):
        self.doctor.check_library_path({"LD_LIBRARY_PATH": "/ok::lib/x"}, "linux")
        rows = self.rows()
        self.assertEqual([r["level"] for r in rows], ["WARN"])
        detail = rows[0]["detail"]
        self.assertIn("(empty)", detail)
        self.assertIn("lib/x", detail)
        self.assertIn("2 empty or relative", detail)
        self.assertNotIn("/ok", detail)

    def test_main_runs_it(self):
        self.assertIn("check_library_path(", DOCTOR.read_text(encoding="utf-8").split("def main", 1)[1])


if __name__ == "__main__":
    unittest.main()
