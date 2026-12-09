"""Tests for drift_lint.py, mutate.py, the memory-agent tools rule and the
mutation-tester guard policy (migration 0062).

Run: python3 -m unittest discover -s .brain/evals/hooks -p test_drift_mutate.py -v
Synthetic repositories under the temp folder only.
"""
from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
PY = sys.executable
DRIFT = SRC / ".claude/skills/brain-lint/scripts/drift_lint.py"
MUTATE = SRC / ".claude/skills/brain-lint/scripts/mutate.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


class DriftLintTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="drift-")).resolve()
        write(self.root, ".brain/capability-map.md", "| cap-alpha | `alpha` skill |\n")
        write(self.root, ".claude/skills/alpha/SKILL.md", "---\nname: alpha\n---\n\nRun `scripts/a.py`.\n")
        write(self.root, ".claude/skills/alpha/scripts/a.py", "")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_lint(self, today="2026-11-09"):
        r = subprocess.run([PY, "-B", str(DRIFT), "--root", str(self.root), "--today", today, "--json"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["warnings"]

    def test_clean_fixture_has_no_warnings(self):
        self.assertEqual(self.run_lint(), [])

    def test_duplicate_lines_outside_code_and_frontmatter(self):
        rule = "- Always run the lint before committing any change to the hooks.\n"
        write(self.root, "AGENTS.md", "---\nid: x\nnote: " + rule + "---\n\n" + rule + "text\n" + rule
              + "```\n" + rule + "```\n" + "| --- | --- |\n| --- | --- |\nshort\nshort\n")
        w = [x for x in self.run_lint() if "repeated" in x]
        self.assertEqual(len(w), 1, w)
        self.assertIn("AGENTS.md: line repeated 2 times (lines 6, 8)", w[0])

    def test_wiki_index_and_log_skipped(self):
        line = "- [page](concepts/page.md) — a long enough summary line for the check\n"
        write(self.root, "wiki/index.md", line * 2)
        self.assertEqual(self.run_lint(), [])

    def test_oversized_skill_and_insight(self):
        write(self.root, ".claude/skills/alpha/SKILL.md", "---\nname: alpha\n---\n" + "".join(
            f"line {i}\n" for i in range(520)))
        write(self.root, "memory/insights/big.md", "x" * 6001)
        w = self.run_lint()
        self.assertTrue(any("alpha/SKILL.md: 523 lines, above 500" in x for x in w), w)
        self.assertTrue(any("big.md: 6001 chars, above 6000" in x for x in w), w)

    def test_unregistered_skill_agent_and_missing_script(self):
        write(self.root, ".claude/skills/beta/SKILL.md",
              "Run `scripts/gone.py`, `.claude/skills/alpha/scripts/a.py`, `~/.claude/skills/h/scripts/h.py`, "
              "`.claude/skills/alpha/scripts/nope.py`, and `scripts/a.py` of alpha.\n")
        write(self.root, ".claude/agents/helper.md", "---\nname: helper\n---\n")
        w = self.run_lint()
        self.assertIn("drift: skill beta not registered in .brain/capability-map.md", w)
        self.assertIn("drift: agent helper not registered in .brain/capability-map.md", w)
        self.assertIn("drift: .claude/skills/beta/SKILL.md names a missing script scripts/gone.py", w)
        self.assertIn("drift: .claude/skills/beta/SKILL.md names a missing script "
                      ".claude/skills/alpha/scripts/nope.py", w)
        self.assertFalse(any("h.py" in x or "scripts/a.py" in x.split("script ")[-1] and "alpha/scripts/a.py"
                             not in x and "nope" not in x and "gone" not in x for x in w), w)
        self.assertEqual(len([x for x in w if "missing script" in x]), 2, w)

    def test_check_dates(self):
        write(self.root, "CLAUDE.md", "- Run `x.py` (checked 2026-08-11).\n"   # 90 days: not due
              "- Run `y.py` (checked 2026-08-10).\n"                           # 91 days: due
              "- Bad (checked 2026-13-01) and (checked soon).\n"
              "- Future (checked 2026-12-01). Format: `(checked YYYY-MM-DD)`.\n"
              "```\n(checked 2020-01-01)\n```\n")
        w = self.run_lint()
        self.assertFalse(any("CLAUDE.md:1:" in x for x in w), w)
        self.assertIn("drift: CLAUDE.md:2: rule checked 91 days ago (2026-08-10), due for a read-only re-check "
                      "(instruction-prune § Check dates)", w)
        self.assertIn("drift: CLAUDE.md:3: check date '2026-13-01' is not YYYY-MM-DD", w)
        self.assertIn("drift: CLAUDE.md:3: check date 'soon' is not YYYY-MM-DD", w)
        self.assertIn("drift: CLAUDE.md:4: check date 2026-12-01 is in the future", w)
        self.assertEqual(len(w), 4, w)

    def test_project_state_files(self):
        """Pangea plan item 29 G4: map/latest/history together; latest.md within 15 non-empty lines."""
        for f in ("map.md", "latest.md", "history.md"):
            write(self.root, f"projects/full/{f}", "x\n")
        write(self.root, "projects/group/part/latest.md", "# latest\n" + "line\n" * 14 + "\n\n")  # 15 non-empty
        write(self.root, "projects/group/part/map.md", "m\n")
        write(self.root, "projects/long/map.md", "m\n")
        write(self.root, "projects/long/history.md", "h\n")
        write(self.root, "projects/long/latest.md", "# latest\n" + "line\n" * 15)  # 16
        write(self.root, "projects/study/notes.md", "no state\n")
        write(self.root, "wiki/x/latest.md", "outside projects/\n")
        write(self.root, "projects/vendored/.git/x/history.md", "h\n")  # dot-folder: skipped
        write(self.root, "projects/app/node_modules/pkg/map.md", "m\n")  # node_modules: skipped
        (self.root / "projects/linked").symlink_to(self.root / "projects/group/part", target_is_directory=True)
        (self.root / "projects/lone").mkdir()
        (self.root / "projects/lone/map.md").symlink_to(self.root / "projects/full/map.md")  # symlinked file: skipped
        w = self.run_lint()
        self.assertIn("drift: projects/group/part/: project state without history.md "
                      "(copy from projects/project-template/)", w)
        self.assertIn("drift: projects/long/latest.md: 16 lines, above 15 (rewrite it: last point, next step, "
                      "blockers; history goes to history.md)", w)
        self.assertEqual(len(w), 2, w)
        write(self.root, "projects/only/history.md", "h\n")
        self.assertIn("drift: projects/only/: project state without map.md, latest.md "
                      "(copy from projects/project-template/)", self.run_lint())

    def test_symlinked_projects_folder_is_skipped(self):
        write(self.root, "elsewhere/lone/map.md", "m\n")  # incomplete project state
        (self.root / "projects").symlink_to(self.root / "elsewhere", target_is_directory=True)
        self.assertEqual([f for f in self.run_lint() if "project state" in f], [])


CALC = "def adult(age):\n    return age >= 18\n\n\ndef total(a, b):\n    return a + b\n"
WEAK = ("import unittest\nfrom calc import adult\n\n\nclass T(unittest.TestCase):\n"
        "    def test_far(self):\n        self.assertTrue(adult(30))\n        self.assertFalse(adult(5))\n")
STRONG = WEAK + "\n    def test_edge(self):\n        self.assertTrue(adult(18))\n        self.assertFalse(adult(17))\n"


class MutateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mutate-repo-")).resolve()
        write(self.root, "calc.py", CALC)
        write(self.root, "test_calc.py", WEAK)
        for c in (["init", "-q"], ["add", "."], ["-c", "user.email=t@example.invalid", "-c", "user.name=t",
                                                 "commit", "-qm", "base"]):
            subprocess.run(["git", *c], cwd=self.root, check=True, capture_output=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_mutate(self, *args):
        r = subprocess.run([PY, "-B", str(MUTATE), "--root", str(self.root), "--file", "calc.py",
                            "--test", "test_calc.py", "--copy", ".", *args],
                           capture_output=True, text=True, timeout=300)
        return r.returncode, json.loads(r.stdout)

    def test_weak_test_leaves_boundary_survivors_and_repo_untouched(self):
        rc, out = self.run_mutate("--lines", "2")
        self.assertEqual(rc, 1, out)
        kinds = {s["kind"] for s in out["survived"]}
        self.assertIn("cmp", kinds)       # >= -> >
        self.assertIn("int", kinds)       # 18 -> 19
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), CALC)

    def test_reports_the_budgets_it_used(self):
        rc, out = self.run_mutate("--lines", "2", "--max", "3", "--jobs", "1", "--budget", "300")
        self.assertEqual(out["budgets"], {"max": 3, "jobs": 1, "budget_s": 300})
        self.assertFalse((self.root / ".brain/runtime.nosync/compute/profile.json").exists(),
                         "mutate.py never writes the repository")

    def test_overlay_with_requirement_tests_kills_them(self):
        ov = Path(tempfile.mkdtemp(prefix="mutation-overlay-")).resolve()
        try:
            write(ov, "test_calc.py", STRONG)
            rc, out = self.run_mutate("--lines", "2", "--overlay", str(ov))
            self.assertEqual(rc, 0, out)
            self.assertEqual(out["survived"], [])
            self.assertEqual(out["score"], 100.0)
            self.assertEqual((self.root / "test_calc.py").read_text(encoding="utf-8"), WEAK)
        finally:
            shutil.rmtree(ov, ignore_errors=True)

    def test_base_scopes_to_changed_lines(self):
        write(self.root, "calc.py", CALC.replace("a + b", "a + b + 0"))
        rc, out = self.run_mutate("--base", "HEAD")  # only line 6 changed; WEAK never calls total()
        self.assertEqual(rc, 1, out)
        self.assertEqual(out["scoped_lines"], 1)
        self.assertEqual({s["line"] for s in out["survived"]}, {6}, out)
        self.assertEqual(out["mutants_tested"], 4, out)  # return, two +, the 0

    def test_parallel_jobs_find_the_same_survivors_as_one(self):
        """Speed (2026-11-09): mutants run at once, each in its own copy; the verdicts do not change."""
        rc1, one = self.run_mutate("--lines", "2", "--jobs", "1")
        rc3, three = self.run_mutate("--lines", "2", "--jobs", "3")
        self.assertEqual((rc1, rc3), (1, 1))
        self.assertEqual(three["jobs"], 3)
        self.assertEqual(one["survived"], three["survived"])
        self.assertEqual(one["killed"], three["killed"])
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), CALC)

    def test_k_runs_only_the_matching_tests(self):
        ov = Path(tempfile.mkdtemp(prefix="mutation-overlay-")).resolve()
        try:
            write(ov, "test_calc.py", STRONG)
            rc, out = self.run_mutate("--lines", "2", "--overlay", str(ov), "-k", "test_far")
            self.assertEqual(rc, 1, out)  # the edge test that kills the boundary mutants is not run
            self.assertIn("cmp", {s["kind"] for s in out["survived"]})
        finally:
            shutil.rmtree(ov, ignore_errors=True)

    def test_a_spent_budget_reports_the_rest_untested(self):
        rc, out = self.run_mutate("--lines", "2", "--budget", "0")
        self.assertEqual(rc, 1, out)
        self.assertEqual(out["mutants_tested"], 0)
        self.assertEqual(len(out["untested"]), out["mutants_found"])
        self.assertIsNone(out["score"])

    def test_red_baseline_is_an_error(self):
        write(self.root, "test_calc.py", WEAK.replace("adult(5)", "adult(50)"))
        rc, out = self.run_mutate()
        self.assertEqual(rc, 2, out)
        self.assertIn("tests fail before any mutation", out["error"])

    def _spawner(self, then_hang: bool) -> Path:
        """A test file that starts a long background script (as the night-job tests do)."""
        pid_file = self.root / "child.pid"
        body = ("import subprocess, sys, time, unittest\n\n\nclass T(unittest.TestCase):\n"
                "    def test_spawn(self):\n"
                "        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
                f"        open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
                + ("        time.sleep(600)\n" if then_hang else ""))
        write(self.root, "test_spawn.py", body)
        return pid_file

    def _assert_gone(self, pid_file: Path):
        import os
        import time
        pid = int(pid_file.read_text())
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
        os.kill(pid, 9)
        self.fail(f"process {pid} started by the test outlived the test run")

    def test_timeout_kills_what_the_test_started(self):
        """2026-11-25: a hung mutant's orphan kept a CPU at 87% for two hours."""
        mod = self._mutate_mod()
        pid_file = self._spawner(then_hang=True)
        ok, detail = mod.run_tests(self.root, ["test_spawn.py"], 3)
        self.assertFalse(ok)
        self.assertIn("timeout", detail)
        self._assert_gone(pid_file)
        pid_file = self._spawner(then_hang=False)  # passed, but left a child running
        ok, detail = mod.run_tests(self.root, ["test_spawn.py"], 30)
        self.assertTrue(ok, detail)
        self._assert_gone(pid_file)

    def _mutate_mod(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mutate_mod", MUTATE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_mutant_limit_follows_the_unmutated_run_unless_capped(self):
        """2026-12-06, M6: a fixed 120 s cap sat below 3x a whole-file run under load, so slow
        mutants were cut off and counted as killed. Unset --timeout: no fixed cap."""
        limit = self._mutate_mod().mutant_limit
        self.assertEqual(limit(5.0, None), 15.0)
        self.assertEqual(limit(1.0, None), 10.0)        # the 10 s floor stays
        self.assertEqual(limit(100.0, None), 300.0)     # above the old 120 s cap
        self.assertEqual(limit(100.0, 120), 120)        # an explicit --timeout still caps
        self.assertEqual(limit(1.0, 120), 10.0)

    def test_default_run_reports_its_limit_and_no_timeouts(self):
        rc, out = self.run_mutate("--lines", "2")
        self.assertGreaterEqual(out["mutant_timeout_s"], 10.0)
        self.assertEqual(out["killed_by_timeout"], 0, out)

    def test_a_hanging_mutant_is_reported_as_killed_by_timeout(self):
        write(self.root, "calc.py", "def steps(n):\n    i = 0\n    while i != n:\n        i += 2\n    return i\n")
        write(self.root, "test_calc.py", "import unittest\nfrom calc import steps\n\n\nclass T(unittest.TestCase):\n"
              "    def test_steps(self):\n        self.assertEqual(steps(4), 4)\n")
        rc, out = self.run_mutate("--lines", "4", "--timeout", "3")  # 2 -> 3 never reaches 4
        self.assertEqual(out["killed_by_timeout"], 1, out)
        self.assertEqual(out["killed"], 1, "a timeout still kills the mutant")
        self.assertEqual(out["survived"], [])

    def test_unmutated_run_is_capped_by_explicit_timeout(self):
        write(self.root, "test_calc.py", "import time\nimport unittest\nfrom calc import *\n\n\n"
              "class T(unittest.TestCase):\n    def test_slow(self):\n        time.sleep(8)\n")
        rc, out = self.run_mutate("--lines", "2", "--timeout", "2")
        self.assertEqual(rc, 2, out)
        self.assertIn("tests fail before any mutation", out["error"])
        self.assertIn("timeout", out["error"])

    def test_default_mutant_limit_is_the_floor_for_a_fast_run(self):
        rc, out = self.run_mutate("--lines", "2")
        self.assertEqual(out["mutant_timeout_s"], 10.0, out)

    def test_explicit_timeout_caps_the_reported_mutant_limit(self):
        rc, out = self.run_mutate("--lines", "2", "--timeout", "4")
        self.assertEqual(out["mutant_timeout_s"], 4.0, out)

    def test_timeout_below_one_second_is_refused(self):
        """A 0 s limit would time out, so count as killed, every mutant: a false 100 %."""
        rc, out = self.run_mutate("--lines", "2", "--timeout", "0")
        self.assertEqual(rc, 2, out)
        self.assertIn("--timeout", out["error"])

    def test_file_outside_root_refused(self):
        r = subprocess.run([PY, "-B", str(MUTATE), "--root", str(self.root), "--file", "../x.py",
                            "--test", "test_calc.py"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("inside the root", json.loads(r.stdout)["error"])


class MemoryAgentToolsTests(unittest.TestCase):
    """personal-brain ob-015: an agent with `memory:` lists Write and Edit, or brain_lint errors."""

    def test_rule(self):
        from test_lints import BRAIN_LINT, Fixture
        f = Fixture()
        try:
            card = ("---\nagent_id: reader\nstatus: active\nagent_memory: project\n"
                    "evals: .brain/evals/golden/reader.md\nguard: none — test\n---\n")
            f.w(".brain/agents/reader.md", card)
            f.w(".claude/agents/reader.md", "---\nname: reader\ndescription: \"R.\"\ntools: Read, Grep\n"
                "model: sonnet\nmemory: project\n---\nBody.\n")
            rc, out = f.run(BRAIN_LINT)
            self.assertIn("agent memory needs Write in tools", out)
            f.w(".claude/agents/reader.md", "---\nname: reader\ndescription: \"R.\"\ntools: Read, Grep, Write\n"
                "model: sonnet\nmemory: project\n---\nBody.\n")
            rc, out = f.run(BRAIN_LINT)
            self.assertNotIn("agent memory needs Write", out)
        finally:
            f.cleanup()

    def test_kernel_agents_comply(self):
        """The kernel's own agents only: an owner's agents are the migration's and brain_lint's (0.3.60)."""
        from test_lints import kernel_paths
        kernel = kernel_paths(SRC)
        for p in sorted((SRC / ".claude/agents").glob("*.md")):
            if kernel is not None and f".claude/agents/{p.name}" not in kernel:
                continue
            head = p.read_text(encoding="utf-8").split("---", 2)[1]
            if "\nmemory:" in head:
                tools = next(l for l in head.splitlines() if l.startswith("tools:"))
                self.assertIn("Write", tools, p.name)
                self.assertIn("Edit", tools, p.name)


class MutationTesterGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_agent_guard import GuardFixture
        cls.f = GuardFixture()
        write(cls.f.root, ".claude/skills/brain-lint/scripts/mutate.py", "synthetic\n")
        write(cls.f.root, ".claude/agents/mutation-tester.md", "---\nname: mutation-tester\nmemory: project\n---\n")

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def test_bash_forms(self):
        script = shlex.quote(f"{self.f.root}/.claude/skills/brain-lint/scripts/mutate.py")
        ok = [f"python3 -B {script} --file a.py --test t.py",
              "python3 .claude/skills/brain-lint/scripts/mutate.py --file a.py --test t.py --base HEAD",
              "git diff -- a.py", "grep -n x a.py"]
        for c in ok:
            self.assertIsNone(self.f.run("mutation-tester", "Bash", {"command": c}), c)
        bad = {"python3 other.py": "only this brain's",
               "python3 .claude/skills/brain-lint/scripts/mutate.py --file a.py; rm -rf x": "no pipes",
               "git commit -m x": "git: only", "rm a.py": "Bash runs one",
               "python3 .claude/skills/brain-lint/scripts/mutate.py --test .env": "secret-named"}
        for c, why in bad.items():
            r = self.f.run("mutation-tester", "Bash", {"command": c})
            self.assertIsNotNone(r, c)
            self.assertIn(why, r)

    def test_writes_only_in_temp_and_own_memory(self):
        tmp = Path(tempfile.gettempdir()).resolve() / "mutation-overlay" / "test_x.py"
        self.assertIsNone(self.f.run("mutation-tester", "Write", {"file_path": str(tmp), "content": "x"}))
        self.assertIsNone(self.f.run("mutation-tester", "Write", {
            "file_path": ".claude/agent-memory/mutation-tester/MEMORY.md", "content": "- lesson\n"}))
        from test_agent_guard import OUTSIDE  # a brain outside the temp roots (the fixture is inside them)
        r = self.f.run("mutation-tester", "Edit", {"file_path": str(OUTSIDE / "calc.py"),
                                                    "old_string": "a", "new_string": "b"})
        self.assertIn("writes only inside a temp folder", r)
        r = self.f.run("mutation-tester", "Write", {"file_path": str(tmp.parent / ".env"), "content": "x"})
        self.assertIn("secret-named", r)

    def test_other_agents_still_cannot_write_outside_memory(self):
        r = self.f.run("code-reviewer", "Write", {"file_path": str(self.f.root / "wiki/index.md"), "content": "x"})
        self.assertIn("not in this agent's policy", r)


if __name__ == "__main__":
    unittest.main()
