"""Tests for the test-author guard policy and the code-reviewer's acceptance_lock verify
(agent-guard 0.5.0, migration 0075).

Run: python3 -m unittest discover -s .brain/evals/hooks -p test_test_author_guard.py -v
Synthetic git repository under the temp folder only.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agent_guard import GuardFixture  # noqa: E402

LOCK = ".claude/skills/brain-lint/scripts/acceptance_lock.py"


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=root, check=True, capture_output=True)


class TestAuthorGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        r = cls.f.root
        for rel, text in {"lib/done.py": "x = 1\n", "lib/wip.py": "y = 1\n", "docs/spec.md": "spec\n",
                          "other/stable.py": "z = 1\n", LOCK: "# lock\n"}.items():
            (r / rel).parent.mkdir(parents=True, exist_ok=True)
            (r / rel).write_text(text, encoding="utf-8")
        git(r, "init", "-q")
        git(r, "add", "-A")
        git(r, "commit", "-q", "-m", "base")
        (r / "lib/wip.py").write_text("y = 2\n", encoding="utf-8")       # modified code
        (r / "lib/new.py").write_text("n = 1\n", encoding="utf-8")       # untracked code
        (r / "docs/spec.md").write_text("spec v2\n", encoding="utf-8")   # uncommitted prose

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def run_ta(self, tool, ti):
        return self.f.run("test-author", tool, ti)

    def test_committed_code_and_prose_readable(self):
        for rel in ("lib/done.py", "docs/spec.md", "other/stable.py"):
            self.assertIsNone(self.run_ta("Read", {"file_path": str(self.f.root / rel)}), rel)
        self.assertIsNone(self.run_ta("Grep", {"pattern": "z", "path": str(self.f.root / "other")}))

    def test_uncommitted_code_hidden(self):
        for rel in ("lib/wip.py", "lib/new.py"):
            r = self.run_ta("Read", {"file_path": str(self.f.root / rel)})
            self.assertIn("hidden from the test author", r or "", rel)
        for path in (self.f.root / "lib", self.f.root):
            r = self.run_ta("Grep", {"pattern": "y", "path": str(path)})
            self.assertIn("uncommitted code", r or "", path)
        r = self.run_ta("Grep", {"pattern": "y"})  # no path: the root
        self.assertIn("uncommitted code", r or "")

    def test_case_variant_of_uncommitted_code_hidden(self):
        """code-reviewer 2026-12-03: macOS disks ignore case; git status does not."""
        for rel in ("LIB/WIP.py", "Lib/Wip.py", "lib/NEW.PY"):
            r = self.run_ta("Read", {"file_path": str(self.f.root / rel)})
            self.assertIn("hidden from the test author", r or "", rel)
        r = self.run_ta("Grep", {"pattern": "y", "path": str(self.f.root / "LIB")})
        self.assertIn("uncommitted code", r or "")

    def test_glob_lists_names(self):
        self.assertIsNone(self.run_ta("Glob", {"pattern": "**/*.py", "path": str(self.f.root)}))

    def test_no_bash_and_writes_only_in_temp(self):
        self.assertIn("not in this agent's policy", self.run_ta("Bash", {"command": "ls"}) or "")
        tmp = Path(tempfile.gettempdir()).resolve() / "acceptance" / "t" / "test_x.py"
        self.assertIsNone(self.run_ta("Write", {"file_path": str(tmp), "content": "x"}))
        from test_agent_guard import OUTSIDE
        r = self.run_ta("Write", {"file_path": str(OUTSIDE / "test_x.py"), "content": "x"})
        self.assertIn("writes only inside a temp folder", r or "")

    def test_git_failure_fails_closed(self):
        git_dir = self.f.root / ".git"
        moved = self.f.root / ".git-away"
        git_dir.rename(moved)
        try:
            r = self.run_ta("Read", {"file_path": str(self.f.root / "lib/done.py")})
            self.assertIn("git failed", r or "")
        finally:
            moved.rename(git_dir)

    def test_code_reviewer_may_verify_locks_only(self):
        ok = [f"python3 {LOCK} verify", f"python3 -B {LOCK} verify --task item-50",
              f'python3 "{self.f.root / LOCK}" verify']
        for c in ok:
            self.assertIsNone(self.f.run("code-reviewer", "Bash", {"command": c}), c)
        bad = [f"python3 {LOCK} lock --task a --rubric r.md --test t.py::A",
               f"python3 {LOCK} verify --task Bad_Id", f"python3 {LOCK} verify --task a extra",
               f"python3 {LOCK}", f"python3 {LOCK} verify --relock"]
        for c in bad:
            self.assertIn("only verify", self.f.run("code-reviewer", "Bash", {"command": c}) or "", c)
        self.assertIsNotNone(self.f.run("test-author", "Bash", {"command": f"python3 {LOCK} verify"}))


class TestAuthorGuardSubfolderTests(unittest.TestCase):
    """code-reviewer 2026-12-03: git paths are relative to the top level, which may sit above the brain root."""

    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        r = cls.f.root
        (r / "lib").mkdir(parents=True, exist_ok=True)
        (r / "lib/wip.py").write_text("y = 1\n", encoding="utf-8")
        (r / "lib/done.py").write_text("x = 1\n", encoding="utf-8")
        git(cls.f.tmp, "init", "-q")
        git(cls.f.tmp, "add", "-A")
        git(cls.f.tmp, "commit", "-q", "-m", "base")
        (r / "lib/wip.py").write_text("y = 2\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def test_uncommitted_code_hidden_when_repo_top_is_above_the_root(self):
        r = self.f.run("test-author", "Read", {"file_path": str(self.f.root / "lib/wip.py")})
        self.assertIn("hidden from the test author", r or "")
        self.assertIsNone(self.f.run("test-author", "Read", {"file_path": str(self.f.root / "lib/done.py")}))


class CodeReviewerPythonGateTests(unittest.TestCase):
    """code-reviewer's python3 is acceptance_lock verify or codex_box, nothing else (agent-guard 0.5.0)."""

    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / "other.py").write_text("print(1)\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def bash(self, cmd):
        return self.f.run("code-reviewer", "Bash", {"command": cmd}) or ""

    def test_other_script_is_denied(self):
        """Breaks if a python3 command that is not the lock script falls through to allowed."""
        other = self.f.root / "other.py"
        for c in (f'python3 "{other}"', "python3 other.py", "python3 -B other.py verify"):
            self.assertIn("python3 runs only this brain's", self.bash(c), c)

    def test_bare_python3_is_denied_not_crashed(self):
        """Breaks if an empty argument list is indexed (guard crash) or treated as the lock script."""
        for c in ("python3", "python3 -B"):
            self.assertIn("codex: missing script", self.bash(c), c)

    def test_lock_script_lookalike_name_is_not_the_lock(self):
        """Breaks if any python3 command with a `verify` argument is allowed."""
        self.assertIn("python3 runs only", self.bash("python3 other.py verify --task a"))
        self.assertIn("only verify", self.bash(f"python3 {LOCK} verify extra"))


class TestAuthorStatusFailureTests(unittest.TestCase):
    """The test author stays blind when git finds the repository but cannot list its status."""

    @classmethod
    def setUpClass(cls):
        cls.f = GuardFixture()
        (cls.f.root / "lib").mkdir()
        (cls.f.root / "lib/done.py").write_text("x = 1\n", encoding="utf-8")
        git(cls.f.root, "init", "-q")
        git(cls.f.root, "add", "-A")
        git(cls.f.root, "commit", "-q", "-m", "base")
        (cls.f.root / ".git/index").write_bytes(b"not an index\n")  # rev-parse still works, status fails

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def test_status_failure_denies(self):
        """Breaks if the deny needs both git calls to fail (a failed status list is then used as empty)."""
        r = self.f.run("test-author", "Read", {"file_path": str(self.f.root / "lib/done.py")})
        self.assertIn("git failed", r or "")


if __name__ == "__main__":
    unittest.main()
