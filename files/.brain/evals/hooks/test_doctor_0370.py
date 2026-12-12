"""Acceptance tests for Pangea 0.3.70 R6: doctor.py names the night mode, an unborn git, a missing claude.

Requirement: projects/brain-system/init-prompt-v0/proposals/self-maintenance-on-0370-requirement.md § R6.
Written before the code, from the requirement only. The doctor runs on a synthetic temp root, with a PATH that
holds only `git` (and a stub `claude` when the test wants one) and a temp HOME. No network.

Run from the brain root:
    python3 -m unittest .brain/evals/hooks/test_doctor_0370.py -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC  # noqa: E402


class AcceptanceDoctorNightTests(unittest.TestCase):
    DOCTOR = SRC / ".claude/skills/brain-lint/scripts/doctor.py"
    ID = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    UNSET = object()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="doctor0370-"))
        self.root = self.tmp / "brain"
        self.bin = self.tmp / "bin"
        self.home = self.tmp / "home"
        for d in (self.root / ".brain", self.bin, self.home):
            d.mkdir(parents=True)
        real_git = shutil.which("git")
        self.assertTrue(real_git, "git is needed for these tests")
        (self.bin / "git").symlink_to(real_git)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers -------------------------------------------------------------------------------
    def config(self, night=UNSET):
        cfg = {"timezone": "Europe/Rome"}
        if night is not self.UNSET:
            cfg["night"] = night
        (self.root / ".brain" / "config.md").write_text(
            "# Config\n\n```json brain-config\n" + json.dumps(cfg, indent=2) + "\n```\n", encoding="utf-8")

    def stub_claude(self, where=None, executable=True):
        p = Path(where) if where else self.bin / "claude"
        p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        p.chmod(0o755 if executable else 0o644)
        return p

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *self.ID, *args], check=True, capture_output=True,
                       env={"PATH": str(self.bin), "HOME": str(self.home), "GIT_CONFIG_GLOBAL": os.devnull,
                            "GIT_CONFIG_NOSYSTEM": "1"})

    def init_git(self, commit):
        self.git("init", "-q", "-b", "main")
        if commit:
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "first")

    def run_doctor(self, *extra):
        env = {"PATH": str(self.bin), "HOME": str(self.home)}
        return subprocess.run([PY, str(self.DOCTOR), "--root", str(self.root), *extra], capture_output=True,
                              text=True, timeout=120, env=env)

    def report(self):
        p = self.run_doctor("--json")
        return p.returncode, json.loads(p.stdout)

    def rows(self, check, report=None):
        report = report or self.report()[1]
        return [r for r in report["results"] if r["check"] == check]

    def claude_warnings(self, report=None):
        report = report or self.report()[1]
        return [r for r in report["results"] if r["level"] == "WARN" and "night.claude" in r.get("fix", "")]

    # R6.1: the night line ------------------------------------------------------------------
    def test_night_line_is_ok_with_the_effective_mode_when_it_is_shadow_or_live(self):
        """Breaks if there is no `night` line, if an absent mode (default shadow) is shown as off or not at
        all, or if the line does not name the effective mode."""
        self.stub_claude()
        cases = [(self.UNSET, "shadow"), (None, "shadow"), ({}, "shadow"), ({"prompt_audit": False}, "shadow"),
                 ({"mode": "shadow"}, "shadow"), ({"mode": "live"}, "live")]
        for night, mode in cases:
            with self.subTest(night=night if night is not self.UNSET else "absent"):
                self.config(night)
                rows = self.rows("night")
                self.assertEqual(len(rows), 1, rows)
                self.assertEqual(rows[0]["level"], "OK")
                self.assertIn(mode, rows[0]["detail"])

    def test_night_line_warns_when_off_and_says_how_to_turn_it_on(self):
        """Breaks if an explicit `off` is reported OK, or the WARN has no `fix` naming `night.mode` and
        one of the modes the owner can set."""
        self.stub_claude()
        self.config({"mode": "off"})
        (row,) = self.rows("night")
        self.assertEqual(row["level"], "WARN")
        fix = row.get("fix", "")
        self.assertIn("night.mode", fix)
        self.assertTrue("shadow" in fix or "live" in fix, fix)

    def test_night_line_is_printed_in_the_plain_output_too(self):
        """Breaks if the line exists only in the --json output (the owner reads the plain text)."""
        self.stub_claude()
        self.config({"mode": "off"})
        out = self.run_doctor().stdout
        self.assertRegex(out, r"(?m)^WARN\s+night: ")
        self.assertRegex(out, r"(?m)^\s+fix: .*night\.mode")

    # R6.2: git ------------------------------------------------------------------------------
    def test_unborn_head_gives_a_git_warning_with_a_fix(self):
        """Breaks if a repository with no commit is not reported as `WARN git: no commit yet` with a fix."""
        self.stub_claude()
        self.config()
        self.init_git(commit=False)
        (row,) = self.rows("git")
        self.assertEqual(row["level"], "WARN")
        self.assertTrue(row["detail"].startswith("no commit yet"), row)
        self.assertTrue(row.get("fix"), row)

    def test_unborn_head_warning_in_the_plain_output(self):
        """Breaks if the plain text lacks the `WARN  git: no commit yet` line or its `fix:` line."""
        self.stub_claude()
        self.config()
        self.init_git(commit=False)
        out = self.run_doctor().stdout
        self.assertRegex(out, r"(?m)^WARN\s+git: no commit yet.*\n\s+fix: \S")

    def test_a_committed_brain_has_no_git_warning(self):
        """Breaks if the git warning is printed for a brain that has a commit (a false alarm for everyone)."""
        self.stub_claude()
        self.config()
        self.init_git(commit=True)
        self.assertEqual([r for r in self.rows("git") if r["level"] != "OK"], [])

    # R6.3: claude ---------------------------------------------------------------------------
    def test_missing_claude_warns_when_the_mode_is_not_off(self):
        """Breaks if a brain whose night job would run (default shadow, shadow, live) but has no `claude` on
        PATH and no `night.claude` is not warned, or the WARN has no fix naming `night.claude`."""
        for night, label in ((self.UNSET, "absent"), ({"mode": "shadow"}, "shadow"), ({"mode": "live"}, "live")):
            with self.subTest(night=label):
                self.config(night)
                warnings = self.claude_warnings()
                self.assertEqual(len(warnings), 1, warnings)

    def test_configured_path_that_is_missing_or_not_executable_warns(self):
        """Breaks if a `night.claude` that points nowhere, or at a non-executable file, passes unnoticed
        (even when another `claude` is on PATH it is the configured path that the job would use)."""
        self.stub_claude()  # a good claude on PATH: the configured path still decides
        self.config({"mode": "shadow", "claude": str(self.tmp / "no-such-claude")})
        self.assertEqual(len(self.claude_warnings()), 1)
        bad = self.stub_claude(self.tmp / "claude-not-exec", executable=False)
        self.config({"mode": "shadow", "claude": str(bad)})
        self.assertEqual(len(self.claude_warnings()), 1)

    def test_a_broken_configured_path_says_whether_the_job_still_runs(self):
        """Breaks if the WARN says the job cannot run while it falls back to the `claude` on PATH."""
        self.config({"mode": "shadow", "claude": str(self.tmp / "no-such-claude")})
        self.assertIn("cannot run", self.claude_warnings()[0]["detail"])
        self.stub_claude()
        (row,) = self.claude_warnings()
        self.assertNotIn("cannot run", row["detail"])
        self.assertIn("PATH", row["detail"])

    def test_an_unknown_mode_warns(self):
        """Breaks if a mistyped mode is reported OK: the night job fails on it every night."""
        self.stub_claude()
        for mode in ("Live", "on", True, ["live"]):
            with self.subTest(mode=mode):
                self.config({"mode": mode})
                (row,) = self.rows("night")
                self.assertEqual(row["level"], "WARN")
                self.assertIn("night.mode", row["fix"])

    def test_no_claude_warning_when_it_resolves(self):
        """Breaks if the warning is printed although `claude` is on PATH, or the configured path is an
        executable file."""
        self.config({"mode": "shadow"})
        self.assertEqual(len(self.claude_warnings()), 1, "precondition: no claude anywhere")
        self.stub_claude()
        self.assertEqual(self.claude_warnings(), [])
        (self.bin / "claude").unlink()
        good = self.stub_claude(self.tmp / "my-claude")
        self.config({"mode": "shadow", "claude": str(good)})
        self.assertEqual(self.claude_warnings(), [])

    def test_no_claude_warning_when_the_job_is_off(self):
        """Breaks if the missing claude is reported for a brain whose night job is off (nothing would run)."""
        self.config({"mode": "off"})
        self.assertEqual(self.claude_warnings(), [])

    # R6.4: never a FAIL ---------------------------------------------------------------------
    def test_the_new_lines_are_never_a_fail_and_do_not_change_the_failures(self):
        """Breaks if a night, git or claude line is a FAIL, or if their warnings add a failure: the set of
        FAIL rows must be the same for a healthy setup and for one that triggers every new warning.
        (A bare synthetic root fails other checks, so the comparison is on the FAIL sets.)"""
        self.stub_claude()
        self.config({"mode": "shadow"})
        self.init_git(commit=True)
        code_a, rep_a = self.report()
        (self.bin / "claude").unlink()
        shutil.rmtree(self.root / ".git")
        self.config({"mode": "off"})
        self.init_git(commit=False)
        code_b, rep_b = self.report()
        for rep in (rep_a, rep_b):
            for r in rep["results"]:
                if r["check"] in ("night", "git") or "night.claude" in r.get("fix", ""):
                    self.assertNotEqual(r["level"], "FAIL", r)
        fails = lambda rep: sorted((r["check"], r["detail"]) for r in rep["results"] if r["level"] == "FAIL")  # noqa: E731
        self.assertEqual(fails(rep_a), fails(rep_b))
        self.assertEqual(code_a, code_b)
        self.assertEqual(rep_b["ok"], rep_a["ok"])
        # and the warnings really are there in the second run (the test is not vacuous)
        self.assertTrue(self.rows("git", rep_b) and self.rows("night", rep_b))


if __name__ == "__main__":
    unittest.main()
