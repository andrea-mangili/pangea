"""Acceptance tests for code_size_log.py and the size_log pre-check of brain_push.py.

Requirement: projects/studies/rb/rb-184-219-code-size-log-spec.md (task code-size-log).
Fixtures are throwaway git repos in temp folders with synthetic code.
Radon is simulated absent by a fake `radon` package that raises ImportError, placed
first on PYTHONPATH of the subprocess; tests of real hits skip when radon is missing.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path


class AcceptanceCodeSizeLogTests(unittest.TestCase):
    HEADER = "| date | change | added | removed | deletable | deleted | tokens | complexity | note |"
    SEP = "|---|---|---|---|---|---|---|---|---|"
    LOG = ("# Code size log\n\nRows below.\n\n" + HEADER + "\n" + SEP + "\n"
           "| 2026-11-01 | old | 1 | 1 | 1 | 1 | - | 0 | |\n")
    LOGREL = "projects/log.md"
    REVIEW = {"size_log": "projects/log.md", "code_paths": ["src", "tools/hooks"]}
    SKIPPED = "skipped: radon not installed"

    # ---------- helpers ----------
    def script(self):
        return Path(__file__).resolve().parents[3] / ".claude/skills/brain-lint/scripts/code_size_log.py"

    def sh(self, root, *args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout

    def w(self, root, rel, text):
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def fn(self, name, n, indent=""):
        """A function whose cyclomatic complexity is n + 1."""
        body = "".join(f"{indent}    if a == {k}:\n{indent}        return {k}\n" for k in range(n))
        return f"{indent}def {name}(a):\n{body}{indent}    return 0\n"

    def mk(self, files=None, review="default", log="default", git=True, cfg_extra=None):
        tmp = tempfile.mkdtemp(prefix="csl ")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp).resolve() / "brain"
        root.mkdir()
        cfg = {"timezone": "UTC", "git": {"commit_on_close": True, "require_private_remote": False}}
        if review == "default":
            cfg["review"] = dict(self.REVIEW)
        elif review is not None:
            cfg["review"] = review
        cfg.update(cfg_extra or {})
        self.w(root, ".brain/config.md", "# Config\n\n```json brain-config\n" + json.dumps(cfg, indent=2) + "\n```\n")
        if log == "default":
            self.w(root, self.LOGREL, self.LOG)
        elif log is not None:
            self.w(root, self.LOGREL, log)
        for rel, text in (files or {}).items():
            self.w(root, rel, text)
        if git:
            self.sh(root, "init", "-q", "-b", "main")
            for k, v in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                         ("commit.gpgsign", "false")):
                self.sh(root, "config", k, v)
            self.sh(root, "add", "-A")
            self.sh(root, "commit", "-q", "-m", "base")
        return root

    def blocker_env(self):
        d = Path(tempfile.mkdtemp(prefix="noradon "))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "radon").mkdir()
        (d / "radon" / "__init__.py").write_text("raise ImportError('radon blocked by test')\n")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(d)
        return env

    def run_s(self, *args, root=None, cwd=None, noradon=False):
        self.assertTrue(self.script().is_file(), f"script missing: {self.script()}")
        cmd = [sys.executable, "-B", str(self.script())]
        cmd += [args[0]] if args else []
        if root is not None:
            cmd += ["--root", str(root)]
        cmd += list(args[1:])
        env = None
        if noradon:
            env = self.blocker_env()
        elif getattr(self, "radon_path", None):
            env = dict(os.environ)
            env["PYTHONPATH"] = self.radon_path
        return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=env)

    def report(self, root, *extra, noradon=False):
        cp = self.run_s("report", *extra, root=root, noradon=noradon)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return json.loads(cp.stdout)

    def need_radon(self):
        probe = [sys.executable, "-c", "import radon.complexity"]
        if subprocess.run(probe, capture_output=True).returncode == 0:
            self.radon_path = None
            return
        pylib = Path(__file__).resolve().parents[3] / ".brain/runtime.nosync/pylib"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(pylib)
        if pylib.is_dir() and subprocess.run(probe, capture_output=True, env=env).returncode == 0:
            self.radon_path = str(pylib)
            return
        self.skipTest("radon not importable in this environment")

    def row_cells(self, line):
        self.assertTrue(line.startswith("|") and line.rstrip().endswith("|"), line)
        return [c.strip() for c in line.strip()[1:-1].split("|")]

    def last_line(self, root):
        return (Path(root) / self.LOGREL).read_text(encoding="utf-8").rstrip("\n").splitlines()[-1]

    def add_ok(self, root, *extra, noradon=True):
        """Run `add` and return (cells, printed stdout)."""
        before = date.today().isoformat()
        cp = self.run_s("add", *extra, root=root, noradon=noradon)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        after = date.today().isoformat()
        cells = self.row_cells(self.last_line(root))
        self.assertEqual(len(cells), 9, cells)
        self.assertIn(cells[0], {before, after})
        self.assertEqual(cp.stdout.strip(), self.last_line(root))
        return cells

    def new_code_root(self, **kw):
        root = self.mk(**kw)
        self.w(root, "src/a.py", "x = 1\ny = 2\nz = 3\nw = 4\n")
        return root

    def status(self, root):
        return self.sh(root, "status", "--porcelain=v1", "--untracked-files=all")

    # ---------- report: files, totals, scope ----------
    def test_report_keys_and_exit(self):
        root = self.new_code_root()
        rep = self.report(root, noradon=True)
        self.assertEqual(set(rep), {"files", "added", "removed", "complexity"})
        self.assertEqual(rep["files"], ["src/a.py"])
        self.assertEqual((rep["added"], rep["removed"]), (4, 0))

    def test_code_file_rules_and_sorted(self):
        root = self.mk({"tools/hooks/keep.txt": "x\n"})
        names = ["src/b.py", "src/a.py", "tools/hooks/y.py", "tools/hooks/x/c.py", "src/test_h.py",
                 "src/tests/t.py", "src/pkg/mod.py"]
        for n in names:
            self.w(root, n, "v = 1\n")
        for n in ("tools/hooksx/d.py", "src/__pycache__/e.py", "src/pkg/__pycache__/i.py", "src/f.txt",
                  "docs/g.py", "srcx/z.py", "src/m.pyc", "README.md"):
            self.w(root, n, "v = 1\n")
        rep = self.report(root, noradon=True)
        self.assertEqual(rep["files"], sorted(names))
        self.assertEqual(rep["added"], len(names))

    def test_totals_staged_unstaged_untracked_ignored(self):
        files = {"src/m.py": "a\nb\nc\n", "src/s.py": "p\n", "src/u.py": "q\n", ".gitignore": "src/ignored.py\n",
                 "docs/big.md": "1\n2\n3\n"}
        root = self.mk(files)
        self.w(root, "src/m.py", "a\nB\nc\nd\ne\n")          # unstaged: +3 -1
        self.w(root, "src/s.py", "p\nr\ns\n")                # staged: +2
        self.sh(root, "add", "src/s.py")
        self.w(root, "src/u.py", "q\nz\n")                   # unstaged: +1
        self.w(root, "src/n.py", "1\n2\n3\n4\n")             # untracked: +4
        self.w(root, "src/ignored.py", "x\ny\nz\n")          # ignored: not counted
        self.w(root, "docs/big.md", "1\n2\n3\n4\n5\n6\n7\n8\n")  # not code
        rep = self.report(root, noradon=True)
        self.assertEqual(rep["files"], ["src/m.py", "src/n.py", "src/s.py", "src/u.py"])
        self.assertEqual((rep["added"], rep["removed"]), (10, 1))

    def test_deleted_files_listed_and_counted(self):
        root = self.mk({"src/g1.py": "1\n2\n3\n4\n5\n", "src/g2.py": "1\n2\n3\n"})
        self.sh(root, "rm", "-q", "src/g1.py")
        (root / "src/g2.py").unlink()
        rep = self.report(root, noradon=True)
        self.assertEqual(rep["files"], ["src/g1.py", "src/g2.py"])
        self.assertEqual((rep["added"], rep["removed"]), (0, 8))

    def test_rename_is_deletion_plus_addition(self):
        root = self.mk({"src/old.py": "1\n2\n3\n4\n"})
        self.sh(root, "mv", "src/old.py", "src/new.py")
        rep = self.report(root, noradon=True)
        self.assertEqual(rep["files"], ["src/new.py", "src/old.py"])
        self.assertEqual((rep["added"], rep["removed"]), (4, 4))

    def test_base_ref_selects_the_comparison(self):
        root = self.mk({"src/a.py": "1\n"})
        self.w(root, "src/a.py", "1\n2\n3\n")
        self.sh(root, "add", "-A")
        self.sh(root, "commit", "-q", "-m", "second")
        head = self.report(root, noradon=True)
        self.assertEqual((head["files"], head["added"]), ([], 0))
        prev = self.report(root, "--base", "HEAD~1", noradon=True)
        self.assertEqual((prev["files"], prev["added"], prev["removed"]), (["src/a.py"], 2, 0))

    def test_default_root_is_git_toplevel_of_cwd(self):
        root = self.new_code_root()
        (root / "docs").mkdir()
        cp = self.run_s("report", cwd=root / "docs", noradon=True)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["files"], ["src/a.py"])

    def test_report_writes_nothing(self):
        root = self.new_code_root()
        before = (self.status(root), (root / self.LOGREL).read_bytes())
        self.report(root, noradon=True)
        self.assertEqual((self.status(root), (root / self.LOGREL).read_bytes()), before)

    def test_report_needs_no_size_log_key(self):
        root = self.new_code_root(review={"code_paths": ["src"]})
        self.assertEqual(self.report(root, noradon=True)["files"], ["src/a.py"])

    # ---------- exit 2 conditions ----------
    def check_exit2(self, cp, label):
        self.assertEqual(cp.returncode, 2, f"{label}: {cp.stdout} {cp.stderr}")
        self.assertEqual(len(cp.stderr.strip().splitlines()), 1, f"{label}: {cp.stderr!r}")

    def test_config_and_repo_errors_exit_2_report_and_add(self):
        variants = {
            "no review": dict(review=None),
            "review not object": dict(review="x"),
            "code_paths missing": dict(review={"size_log": self.LOGREL}),
            "code_paths string": dict(review={"size_log": self.LOGREL, "code_paths": "src"}),
            "code_paths empty": dict(review={"size_log": self.LOGREL, "code_paths": []}),
            "not a git repo": dict(git=False),
        }
        for label, kw in variants.items():
            for mode in ("report", "add"):
                with self.subTest(label=label, mode=mode):
                    root = self.mk(**kw)
                    self.w(root, "src/a.py", "x = 1\n")
                    log0 = (root / self.LOGREL).read_bytes()
                    st0 = None if kw.get("git") is False else self.status(root)
                    args = [mode] + (["--change", "c", "--unreviewed", "r"] if mode == "add" else [])
                    cp = self.run_s(*args, root=root, noradon=True)
                    self.check_exit2(cp, label)
                    self.assertEqual((root / self.LOGREL).read_bytes(), log0)
                    if st0 is not None:
                        self.assertEqual(self.status(root), st0)

    def test_unresolvable_or_non_commit_base_exits_2(self):
        root = self.new_code_root()
        for ref in ("no-such-ref", "HEAD^{tree}", "deadbeefdeadbeef"):
            for mode in ("report", "add"):
                with self.subTest(ref=ref, mode=mode):
                    extra = ["--change", "c", "--unreviewed", "r"] if mode == "add" else []
                    log0 = (root / self.LOGREL).read_bytes()
                    cp = self.run_s(mode, *extra, "--base", ref, root=root, noradon=True)
                    self.check_exit2(cp, ref)
                    self.assertEqual((root / self.LOGREL).read_bytes(), log0)

    def test_unknown_argument_exits_2(self):
        root = self.new_code_root()
        cp = self.run_s("report", "--bogus", "1", root=root, noradon=True)
        self.assertEqual(cp.returncode, 2)

    # ---------- radon absent ----------
    def test_radon_missing_gives_skipped_string_exit_0(self):
        root = self.new_code_root()
        rep = self.report(root, noradon=True)
        self.assertEqual(rep["complexity"], self.SKIPPED)
        self.assertEqual(rep["files"], ["src/a.py"])

    def test_radon_missing_with_empty_pylib_folder_never_installs(self):
        root = self.new_code_root()
        (root / ".brain/runtime.nosync/pylib").mkdir(parents=True)
        rep = self.report(root, noradon=True)
        self.assertEqual(rep["complexity"], self.SKIPPED)
        self.assertEqual(list((root / ".brain/runtime.nosync/pylib").iterdir()), [])

    def test_radon_missing_does_not_create_pylib(self):
        root = self.new_code_root()
        self.report(root, noradon=True)
        self.assertFalse((root / ".brain/runtime.nosync/pylib").exists())

    # ---------- complexity hits (need real radon) ----------
    def hits(self, root, *extra):
        self.need_radon()
        cp = self.run_s("report", *extra, root=root)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        c = json.loads(cp.stdout)["complexity"]
        self.assertIsInstance(c, list)
        return c

    def test_threshold_and_growth_rule_over_generated_pairs(self):
        rng = random.Random(184)
        pairs = [(rng.randint(0, 35), rng.randint(0, 35)) for _ in range(14)]
        pairs += [(15, 20), (16, 20), (5, 19), (30, 31), (20, 25), (25, 25), (0, 20), (None, 20), (None, 19)]
        base, work, exp = [], [], []
        for i, (b, a) in enumerate(pairs):
            name = f"f{i:02d}"
            if b is not None:
                base.append(self.fn(name, b))
            work.append(self.fn(name, a))
            if a + 1 > 20 and (b is None or (a + 1) - (b + 1) >= 5):
                exp.append({"path": "src/h.py", "block": name, "before": None if b is None else b + 1,
                            "after": a + 1})
        cls = "class K:\n" + self.fn("m", 10, "    ")
        cls2 = "class K:\n" + self.fn("m", 20, "    ")
        exp.append({"path": "src/h.py", "block": "K.m", "before": 11, "after": 21})
        root = self.mk({"src/h.py": "".join(base) + cls})
        self.w(root, "src/h.py", "".join(work) + cls2)
        exp.sort(key=lambda h: (h["path"], h["block"]))
        self.assertEqual(self.hits(root), exp)

    def test_new_file_boundary_20_vs_21(self):
        root = self.mk()
        self.w(root, "src/n.py", self.fn("ok", 19) + self.fn("big", 20))
        self.assertEqual(self.hits(root), [{"path": "src/n.py", "block": "big", "before": None, "after": 21}])

    def test_hits_sorted_by_path_then_block(self):
        root = self.mk()
        self.w(root, "src/b.py", self.fn("zz", 22) + self.fn("aa", 22))
        self.w(root, "src/a.py", self.fn("mm", 22))
        got = [(h["path"], h["block"]) for h in self.hits(root)]
        self.assertEqual(got, [("src/a.py", "mm"), ("src/b.py", "aa"), ("src/b.py", "zz")])

    def test_test_files_never_hit_but_lookalikes_do(self):
        self.need_radon()
        root = self.mk()
        big = self.fn("big", 25)
        for rel in ("src/test_big.py", "src/tests/big.py", "src/sub/tests/deep.py"):
            self.w(root, rel, big)
        for rel in ("src/contest.py", "src/tests_x.py"):
            self.w(root, rel, big)
        rep = self.report(root)
        self.assertEqual(len(rep["files"]), 5)
        self.need_radon()
        self.assertEqual(sorted(h["path"] for h in rep["complexity"]), ["src/contest.py", "src/tests_x.py"])

    def test_deleted_file_gives_no_hit(self):
        root = self.mk({"src/old.py": self.fn("big", 30)})
        (root / "src/old.py").unlink()
        self.assertEqual(self.hits(root), [])
        self.assertEqual(self.report(root)["files"], ["src/old.py"])

    def test_same_name_blocks_the_larger_counts(self):
        root = self.mk({"src/d.py": self.fn("dup", 30) + self.fn("dup", 1) + self.fn("dd", 1) + self.fn("dd", 1)})
        self.w(root, "src/d.py", self.fn("dup", 34) + self.fn("dup", 1) + self.fn("dd", 24) + self.fn("dd", 2))
        self.w(root, "src/e.py", self.fn("big", 2) + self.fn("big", 24))
        got = {(h["path"], h["block"]): (h["before"], h["after"]) for h in self.hits(root)}
        # dup: larger before is 31, larger after 35: growth 4, no hit; dd: 2 -> 25 hit; e.py new, 25
        self.assertEqual(got, {("src/d.py", "dd"): (2, 25), ("src/e.py", "big"): (None, 25)})

    def test_nested_functions_not_counted_on_their_own(self):
        inner = "".join(f"        if b == {k}:\n            return {k}\n" for k in range(25))
        root = self.mk()
        self.w(root, "src/o.py", "def outer(a):\n    def inner(b):\n" + inner + "        return 0\n    return inner\n")
        blocks = {h["block"] for h in self.hits(root)}
        self.assertFalse(blocks & {"inner", "outer.inner"}, blocks)

    def test_unparsed_files_reported_not_fatal(self):
        root = self.mk({"src/bb.py": "def (:\n"})
        self.w(root, "src/bb.py", self.fn("big", 22))            # base version broken
        self.w(root, "src/bad.py", "def (:\n")                   # working version broken
        self.w(root, "src/good.py", self.fn("big", 22))
        got = self.hits(root)
        self.assertIn({"path": "src/bad.py", "error": "unparsed"}, got)
        self.assertIn({"path": "src/bb.py", "error": "unparsed"}, got)
        self.assertIn({"path": "src/good.py", "block": "big", "before": None, "after": 23}, got)

    # ---------- add: row ----------
    def test_add_row_full_arguments_skipped_complexity(self):
        root = self.new_code_root()
        c = self.add_ok(root, "--change", "my change", "--deletable", "2", "--deleted", "1",
                        "--tokens", "500", "--note", "n1")
        self.assertEqual(c[1:], ["my change", "4", "0", "2", "1", "500", "skipped", "n1"])

    def test_add_appends_at_end_and_keeps_existing_content(self):
        root = self.new_code_root()
        self.add_ok(root, "--change", "c", "--unreviewed", "r")
        text = (root / self.LOGREL).read_text(encoding="utf-8")
        self.assertTrue(text.startswith(self.LOG))
        self.assertEqual(text[len(self.LOG):].count("\n"), 1)

    def test_add_adds_missing_final_newline(self):
        root = self.new_code_root(log=self.LOG.rstrip("\n"))
        self.add_ok(root, "--change", "c", "--unreviewed", "r")
        lines = (root / self.LOGREL).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-2], "| 2026-11-01 | old | 1 | 1 | 1 | 1 | - | 0 | |")
        self.assertEqual(len(lines), len(self.LOG.splitlines()) + 1)

    def test_two_adds_give_two_rows(self):
        root = self.new_code_root()
        self.add_ok(root, "--change", "one", "--unreviewed", "r")
        self.add_ok(root, "--change", "two", "--unreviewed", "r")
        lines = (root / self.LOGREL).read_text(encoding="utf-8").splitlines()
        self.assertEqual([self.row_cells(x)[1] for x in lines[-2:]], ["one", "two"])

    def test_unreviewed_row_dashes_and_note(self):
        root = self.new_code_root()
        c = self.add_ok(root, "--change", "c", "--unreviewed", "no time")
        self.assertEqual((c[4], c[5], c[6], c[8]), ("-", "-", "-", "not reviewed: no time"))
        c = self.add_ok(root, "--change", "c", "--unreviewed", "no time", "--note", "extra")
        self.assertEqual(c[8], "not reviewed: no time; extra")

    def test_reviewed_without_note_or_tokens(self):
        root = self.new_code_root()
        c = self.add_ok(root, "--change", "c", "--deletable", "0", "--deleted", "0")
        self.assertEqual((c[4], c[5], c[6], c[8]), ("0", "0", "-", ""))
        c = self.add_ok(root, "--change", "c", "--deletable", "3", "--deleted", "3", "--tokens", "0")
        self.assertEqual(c[6], "0")

    def test_change_of_exactly_80_characters_is_valid(self):
        root = self.new_code_root()
        c = self.add_ok(root, "--change", "x" * 80, "--unreviewed", "r")
        self.assertEqual(c[1], "x" * 80)

    def test_add_row_counts_match_report_for_modification_and_deletion(self):
        root = self.mk({"src/m.py": "a\nb\nc\n", "src/g.py": "1\n2\n"})
        self.w(root, "src/m.py", "a\nB\nc\nd\n")
        (root / "src/g.py").unlink()
        c = self.add_ok(root, "--change", "c", "--unreviewed", "r")
        self.assertEqual((c[2], c[3]), ("2", "3"))

    def test_add_complexity_cell_with_hits_and_none(self):
        self.need_radon()
        root = self.mk({"src/g.py": self.fn("grow", 15)})
        self.w(root, "src/g.py", self.fn("grow", 20))
        self.w(root, "src/n.py", self.fn("fresh", 22))
        c = self.add_ok(root, "--change", "c", "--unreviewed", "r", noradon=False)
        self.assertEqual(c[7], "2: src/g.py:grow 16->21; src/n.py:fresh new->23")
        root1 = self.mk()
        self.w(root1, "src/n.py", self.fn("fresh", 22))
        c1 = self.add_ok(root1, "--change", "c", "--unreviewed", "r", noradon=False)
        self.assertEqual(c1[7], "1: src/n.py:fresh new->23")
        root3 = self.mk()
        self.w(root3, "src/bad.py", "def (:\n")
        c3 = self.add_ok(root3, "--change", "c", "--unreviewed", "r", noradon=False)
        self.assertIn("src/bad.py unparsed", c3[7])
        root2 = self.mk()
        self.w(root2, "src/ok.py", self.fn("small", 3))
        self.assertEqual(self.add_ok(root2, "--change", "c", "--unreviewed", "r", noradon=False)[7], "0")

    # ---------- add: invalid arguments ----------
    def test_invalid_add_arguments_exit_2_and_log_unchanged(self):
        ok = ["--deletable", "1", "--deleted", "1"]
        cases = {
            "change missing": ok,
            "change empty": ["--change", ""] + ok,
            "change 81 chars": ["--change", "x" * 81] + ok,
            "change pipe": ["--change", "a|b"] + ok,
            "change newline": ["--change", "a\nb"] + ok,
            "note pipe": ["--change", "c", "--note", "a|b"] + ok,
            "note newline": ["--change", "c", "--note", "a\nb"] + ok,
            "unreviewed pipe": ["--change", "c", "--unreviewed", "a|b"],
            "unreviewed newline": ["--change", "c", "--unreviewed", "a\nb"],
            "unreviewed empty": ["--change", "c", "--unreviewed", ""],
            "deletable negative": ["--change", "c", "--deletable", "-1", "--deleted", "1"],
            "deleted negative": ["--change", "c", "--deletable", "1", "--deleted", "-1"],
            "deletable text": ["--change", "c", "--deletable", "x", "--deleted", "1"],
            "deleted float": ["--change", "c", "--deletable", "1", "--deleted", "1.5"],
            "only deletable": ["--change", "c", "--deletable", "1"],
            "only deleted": ["--change", "c", "--deleted", "1"],
            "both forms": ["--change", "c", "--unreviewed", "r"] + ok,
            "deletable with unreviewed": ["--change", "c", "--unreviewed", "r", "--deletable", "1"],
            "neither form": ["--change", "c"],
            "tokens negative": ["--change", "c", "--unreviewed", "r", "--tokens", "-1"],
            "tokens text": ["--change", "c", "--unreviewed", "r", "--tokens", "x"],
        }
        root = self.new_code_root()
        for label, args in cases.items():
            with self.subTest(label):
                log0 = (root / self.LOGREL).read_bytes()
                cp = self.run_s("add", *args, root=root, noradon=True)
                self.assertEqual(cp.returncode, 2, f"{cp.stdout} {cp.stderr}")
                self.assertEqual((root / self.LOGREL).read_bytes(), log0)

    def test_size_log_missing_in_config_or_file_exits_2(self):
        for label, kw in (("no key", dict(review={"code_paths": ["src"]})), ("no file", dict(log=None))):
            with self.subTest(label):
                root = self.new_code_root(**kw)
                cp = self.run_s("add", "--change", "c", "--unreviewed", "r", root=root, noradon=True)
                self.assertEqual(cp.returncode, 2, cp.stderr)
                if label == "no file":
                    self.assertFalse((root / self.LOGREL).exists())

    def test_wrong_last_table_header_exits_2(self):
        bad = {
            "column missing": self.LOG.replace(" | tokens", ""),
            "case": self.LOG.replace("| date |", "| Date |"),
            "extra spaces": self.LOG.replace("| change |", "| change  |"),
            "last table differs": self.LOG + "\ntext\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
            "no table": "# Code size log\n\nnothing\n",
        }
        for label, text in bad.items():
            with self.subTest(label):
                root = self.new_code_root(log=text)
                cp = self.run_s("add", "--change", "c", "--unreviewed", "r", root=root, noradon=True)
                self.assertEqual(cp.returncode, 2, cp.stderr)
                self.assertEqual((root / self.LOGREL).read_text(encoding="utf-8"), text)

    def test_wrong_earlier_table_is_ignored_when_last_table_is_right(self):
        text = "| a | b |\n|---|---|\n| 1 | 2 |\n\ntext\n\n" + self.LOG
        root = self.new_code_root(log=text)
        c = self.add_ok(root, "--change", "c", "--unreviewed", "r")
        self.assertEqual(c[1], "c")
        self.assertTrue((root / self.LOGREL).read_text(encoding="utf-8").startswith(text))

    def test_change_without_code_file_exits_2(self):
        root = self.mk()
        self.w(root, "docs/a.md", "text\n")
        self.w(root, "docs/b.py", "x = 1\n")      # outside code_paths
        self.w(root, "src/__pycache__/c.py", "x = 1\n")
        log0 = (root / self.LOGREL).read_bytes()
        cp = self.run_s("add", "--change", "c", "--unreviewed", "r", root=root, noradon=True)
        self.check_exit2(cp, "no code file")
        self.assertEqual((root / self.LOGREL).read_bytes(), log0)

    # ---------- brain_push pre-check size_log ----------
    def bp(self):
        d = str(Path(__file__).resolve().parents[3] / ".claude/skills/daily-journal/scripts")
        if d not in sys.path:
            sys.path.insert(0, d)
        import brain_push
        return brain_push

    def pre(self, root, only=None, review="default"):
        cfg = {"timezone": "UTC", "git": {"commit_on_close": True, "require_private_remote": False}}
        if review == "default":
            cfg["review"] = dict(self.REVIEW)
        elif review is not None:
            cfg["review"] = review
        checks, _ = self.bp().precheck(root, cfg, only=only)
        return checks

    def size_entry(self, checks):
        e = [c for c in checks if c["check"] == "size_log"]
        self.assertLessEqual(len(e), 1)
        return e[0] if e else None

    def prod_root(self):
        return self.mk({"src/p.py": "a = 1\n", "src/test_p.py": "t = 1\n", "docs/n.md": "n\n"})

    def add_row(self, root, row="| 2026-12-03 | x | 1 | 0 | - | - | - | 0 | |"):
        with open(root / self.LOGREL, "a", encoding="utf-8") as f:
            f.write(row + "\n")

    def test_precheck_fails_without_row_and_names_the_command(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        e = self.size_entry(self.pre(root))
        self.assertIsNotNone(e)
        self.assertFalse(e["ok"])
        self.assertIn("code_size_log.py add", e["detail"])

    def test_precheck_ok_with_row_added_to_log(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        self.add_row(root)
        e = self.size_entry(self.pre(root))
        self.assertTrue(e and e["ok"], e)

    def test_precheck_ok_with_staged_row_and_new_production_file(self):
        root = self.prod_root()
        self.w(root, "src/new.py", "a = 2\n")
        self.add_row(root)
        self.sh(root, "add", "-A")
        e = self.size_entry(self.pre(root))
        self.assertTrue(e and e["ok"], e)

    def test_precheck_log_change_without_added_row_fails(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        with open(root / self.LOGREL, "a", encoding="utf-8") as f:
            f.write("some prose\n")
        self.assertFalse(self.size_entry(self.pre(root))["ok"])

    def test_precheck_added_line_must_start_with_pipe_space_2(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        self.add_row(root, "| - | not a dated row | 1 | 0 | - | - | - | 0 | |")
        self.assertFalse(self.size_entry(self.pre(root))["ok"])

    def test_precheck_only_without_the_log_fails_and_with_the_log_passes(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        self.add_row(root)
        self.assertFalse(self.size_entry(self.pre(root, only=["src/p.py"]))["ok"])
        self.assertTrue(self.size_entry(self.pre(root, only=["src/p.py", self.LOGREL]))["ok"])

    def test_precheck_only_log_in_set_but_production_elsewhere_is_untouched(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        self.add_row(root)
        self.assertIsNone(self.size_entry(self.pre(root, only=[self.LOGREL])))

    def test_precheck_no_entry_for_docs_only(self):
        root = self.prod_root()
        self.w(root, "docs/n.md", "changed\n")
        self.assertIsNone(self.size_entry(self.pre(root)))

    def test_precheck_no_entry_for_test_only_commits(self):
        root = self.prod_root()
        self.w(root, "src/test_p.py", "t = 2\n")
        self.w(root, "src/tests/t2.py", "t = 3\n")
        self.assertIsNone(self.size_entry(self.pre(root)))

    def test_precheck_no_entry_for_code_outside_code_paths(self):
        root = self.prod_root()
        self.w(root, "other/x.py", "a = 1\n")
        self.w(root, "src/__pycache__/c.py", "a = 1\n")
        self.w(root, "srcx/z.py", "a = 1\n")
        self.assertIsNone(self.size_entry(self.pre(root)))

    def test_precheck_no_entry_when_only_production_file_is_deleted(self):
        root = self.prod_root()
        (root / "src/p.py").unlink()
        self.assertIsNone(self.size_entry(self.pre(root)))

    def test_precheck_entry_when_deletion_plus_new_production_file(self):
        root = self.prod_root()
        (root / "src/p.py").unlink()
        self.w(root, "src/q.py", "a = 1\n")
        self.assertFalse(self.size_entry(self.pre(root))["ok"])

    def test_precheck_no_entry_without_review_or_size_log_key(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        self.assertIsNone(self.size_entry(self.pre(root, review=None)))
        self.assertIsNone(self.size_entry(self.pre(root, review={"code_paths": ["src"]})))

    def test_precheck_no_entry_when_log_file_missing(self):
        root = self.mk({"src/p.py": "a = 1\n"}, log=None)
        self.w(root, "src/p.py", "a = 2\n")
        self.assertIsNone(self.size_entry(self.pre(root)))

    def test_precheck_size_log_comes_after_existing_checks(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        names = [c["check"] for c in self.pre(root)]
        self.assertIn("commit_set", names)
        self.assertGreater(names.index("size_log"), names.index("commit_set"))
        self.assertEqual(names.index("size_log"), len(names) - 1)

    def test_failed_size_log_blocks_run_without_commit(self):
        root = self.prod_root()
        self.w(root, "src/p.py", "a = 2\n")
        head = self.sh(root, "rev-parse", "HEAD")
        d = str(Path(__file__).resolve().parents[3] / ".claude/skills/daily-journal/scripts")
        code = ("import sys; sys.path.insert(0, %r); import brain_push; "
                "sys.exit(brain_push.main(['--root', %r, 'run', '-m', 'x']))" % (d, str(root)))
        cp = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
        res = json.loads(cp.stdout)
        self.assertFalse(res["ok"])
        self.assertTrue(any(p.startswith("size_log:") for p in res.get("problems", [])), res)
        self.assertEqual(self.sh(root, "rev-parse", "HEAD"), head)



class AcceptanceCodeSizeLogHeadTests(unittest.TestCase):
    """Acceptance tests for `--head REV` (spec section 6). Needs the module imports of the
    existing test file (json, os, shutil, subprocess, sys, tempfile, unittest, date, Path)."""
    HEADER = "| date | change | added | removed | deletable | deleted | tokens | complexity | note |"
    SEP = "|---|---|---|---|---|---|---|---|---|"
    LOG = ("# Code size log\n\nRows below.\n\n" + HEADER + "\n" + SEP + "\n"
           "| 2026-11-01 | old | 1 | 1 | 1 | 1 | - | 0 | |\n")
    LOGREL = "projects/log.md"
    REVIEW = {"size_log": "projects/log.md", "code_paths": ["src", "tools/hooks"]}
    SKIPPED = "skipped: radon not installed"

    # ---------- helpers ----------
    def script(self):
        return Path(__file__).resolve().parents[3] / ".claude/skills/brain-lint/scripts/code_size_log.py"

    def sh(self, root, *args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout

    def w(self, root, rel, text):
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def fn(self, name, n):
        """A function whose cyclomatic complexity is n + 1."""
        body = "".join(f"    if a == {k}:\n        return {k}\n" for k in range(n))
        return f"def {name}(a):\n{body}    return 0\n"

    def mk(self, files=None, review="default"):
        tmp = tempfile.mkdtemp(prefix="csl head ")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp).resolve() / "brain"
        root.mkdir()
        cfg = {"timezone": "UTC", "git": {"commit_on_close": True, "require_private_remote": False}}
        if review == "default":
            cfg["review"] = dict(self.REVIEW)
        elif review is not None:
            cfg["review"] = review
        self.w(root, ".brain/config.md", "# Config\n\n```json brain-config\n" + json.dumps(cfg, indent=2) + "\n```\n")
        self.w(root, self.LOGREL, self.LOG)
        for rel, text in (files or {}).items():
            self.w(root, rel, text)
        self.sh(root, "init", "-q", "-b", "main")
        for k, v in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                     ("commit.gpgsign", "false")):
            self.sh(root, "config", k, v)
        self.sh(root, "add", "-A")
        self.sh(root, "commit", "-q", "-m", "base")
        return root

    def commit(self, root, files=None, rm=(), when=None):
        """Commit the given file contents and removals; return the new commit id."""
        for rel, text in (files or {}).items():
            self.w(root, rel, text)
        for rel in rm:
            self.sh(root, "rm", "-q", rel)
        self.sh(root, "add", "-A")
        extra = ["--date", when] if when else []
        self.sh(root, "commit", "-q", "-m", "step", *extra)
        return self.sh(root, "rev-parse", "HEAD").strip()

    def history(self, when=None):
        """c1 -> c2 -> c3 (HEAD). Returns (root, c1, c2, c3).
        c2 vs c1: a.py +3 -1, b.py +2, test_t.py +1 (a test file), docs and other/ ignored.
        c3 vs c2: c.py +5."""
        root = self.mk({"src/a.py": "1\n2\n"})
        c1 = self.sh(root, "rev-parse", "HEAD").strip()
        c2 = self.commit(root, {"src/a.py": "1\nX\n3\n4\n", "src/b.py": "p\nq\n", "src/test_t.py": "t\n",
                                "docs/n.md": "x\ny\nz\n", "other/o.py": "o\no\n"}, when=when)
        self.sh(root, "tag", "t2")
        c3 = self.commit(root, {"src/c.py": "1\n2\n3\n4\n5\n"})
        return root, c1, c2, c3

    C2_FILES = ["src/a.py", "src/b.py", "src/test_t.py"]   # expected for c2 against c1: +6 -1

    def dirty(self, root):
        """Working-tree, index and untracked changes in code paths."""
        self.w(root, "src/a.py", "1\n" + "w\n" * 10)                      # modified, unstaged
        self.w(root, "src/b.py", "staged\n")                              # modified, staged
        self.sh(root, "add", "src/b.py")
        self.w(root, "src/u.py", "u\nu\nu\n")                             # untracked
        (root / "src/test_t.py").unlink()                                 # deleted in the tree

    def tree_state(self, root):
        out = {}
        for p in Path(root).rglob("*"):
            if p.is_file() and ".git" not in p.relative_to(root).parts:
                out[str(p.relative_to(root))] = p.read_bytes()
        return out, self.sh(root, "rev-parse", "HEAD"), self.sh(root, "status", "--porcelain=v1", "-uall")

    def blocker_env(self):
        d = Path(tempfile.mkdtemp(prefix="noradon "))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "radon").mkdir()
        (d / "radon" / "__init__.py").write_text("raise ImportError('radon blocked by test')\n")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(d)
        return env

    def need_radon(self):
        probe = [sys.executable, "-c", "import radon.complexity"]
        if subprocess.run(probe, capture_output=True).returncode == 0:
            self.radon_path = None
            return
        pylib = Path(__file__).resolve().parents[3] / ".brain/runtime.nosync/pylib"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(pylib)
        if pylib.is_dir() and subprocess.run(probe, capture_output=True, env=env).returncode == 0:
            self.radon_path = str(pylib)
            return
        self.skipTest("radon not importable in this environment")

    def run_s(self, mode, root, *extra, noradon=False):
        self.assertTrue(self.script().is_file(), f"script missing: {self.script()}")
        cmd = [sys.executable, "-B", str(self.script()), mode, "--root", str(root), *extra]
        env = None
        if noradon:
            env = self.blocker_env()
        elif getattr(self, "radon_path", None):
            env = dict(os.environ)
            env["PYTHONPATH"] = self.radon_path
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    def report(self, root, *extra, noradon=True):
        cp = self.run_s("report", root, *extra, noradon=noradon)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return json.loads(cp.stdout)

    def hits(self, root, *extra):
        self.need_radon()
        c = self.report(root, *extra, noradon=False)["complexity"]
        self.assertIsInstance(c, list)
        return c

    def last_cells(self, root):
        line = (Path(root) / self.LOGREL).read_text(encoding="utf-8").rstrip("\n").splitlines()[-1]
        return [c.strip() for c in line.strip()[1:-1].split("|")], line

    def add_ok(self, root, *extra, noradon=True):
        before = date.today().isoformat()
        cp = self.run_s("add", root, *extra, noradon=noradon)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        after = date.today().isoformat()
        cells, line = self.last_cells(root)
        self.assertEqual(len(cells), 9, cells)
        self.assertIn(cells[0], {before, after})
        self.assertEqual(cp.stdout.strip(), line)
        return cells

    # ---------- report: base, files, totals ----------
    def test_head_default_base_is_first_parent(self):
        root, c1, c2, c3 = self.history()
        for spelling in (c2, c2[:10], "HEAD~1", "main~1", "t2"):
            with self.subTest(rev=spelling):
                rep = self.report(root, "--head", spelling)
                self.assertEqual(set(rep), {"files", "added", "removed", "complexity"})
                self.assertEqual(rep["files"], self.C2_FILES)
                self.assertEqual((rep["added"], rep["removed"]), (6, 1))
        last = self.report(root, "--head", c3)
        self.assertEqual((last["files"], last["added"], last["removed"]), (["src/c.py"], 5, 0))

    def test_head_explicit_base_is_honoured(self):
        root, c1, c2, c3 = self.history()
        rep = self.report(root, "--head", c3, "--base", c1)
        self.assertEqual(rep["files"], self.C2_FILES[:2] + ["src/c.py", "src/test_t.py"])
        self.assertEqual((rep["added"], rep["removed"]), (11, 1))
        same = self.report(root, "--head", c3, "--base", c2)
        self.assertEqual((same["files"], same["added"]), (["src/c.py"], 5))

    def test_head_diff_runs_from_base_to_rev(self):
        root, c1, c2, c3 = self.history()
        rep = self.report(root, "--head", c1, "--base", c2)     # root commit is fine with --base
        self.assertEqual(rep["files"], self.C2_FILES)
        self.assertEqual((rep["added"], rep["removed"]), (1, 6))

    def test_head_ignores_working_tree_index_and_untracked(self):
        root, c1, c2, c3 = self.history()
        clean = self.report(root, "--head", c2)
        self.dirty(root)
        self.w(root, "src/z.py", "z\n")
        state = self.tree_state(root)
        rep = self.report(root, "--head", c2)
        self.assertEqual(rep, clean)
        self.assertEqual((rep["files"], rep["added"], rep["removed"]), (self.C2_FILES, 6, 1))
        self.assertEqual(self.tree_state(root), state)           # report writes nothing

    def test_head_restricts_to_code_files_and_counts_renames_as_delete_plus_add(self):
        root = self.mk({"src/old.py": "1\n2\n3\n4\n", "docs/d.md": "a\n", "other/x.py": "a\n"})
        c = self.commit(root, {"docs/d.md": "a\nb\nc\n", "other/x.py": "a\nb\n", "src/__pycache__/q.py": "q\n"})
        self.sh(root, "mv", "src/old.py", "src/new.py")
        c = self.commit(root)
        rep = self.report(root, "--head", c)
        self.assertEqual(rep["files"], ["src/new.py", "src/old.py"])
        self.assertEqual((rep["added"], rep["removed"]), (4, 4))

    # ---------- report: complexity ----------
    def test_head_complexity_after_from_rev_before_from_base(self):
        root = self.mk({"src/g.py": self.fn("grow", 15)})                 # 16
        c1 = self.sh(root, "rev-parse", "HEAD").strip()
        c2 = self.commit(root, {"src/g.py": self.fn("grow", 17)})         # 18
        c3 = self.commit(root, {"src/g.py": self.fn("grow", 21), "src/n.py": self.fn("fresh", 22)})  # 22, new 23
        self.w(root, "src/g.py", self.fn("grow", 40))                     # working tree must not matter
        self.w(root, "src/u.py", self.fn("huge", 40))
        fresh = {"path": "src/n.py", "block": "fresh", "before": None, "after": 23}
        grow = {"path": "src/g.py", "block": "grow", "before": 16, "after": 22}
        self.assertEqual(self.hits(root, "--head", c3), [fresh])                    # 18 -> 22: growth 4
        self.assertEqual(self.hits(root, "--head", c3, "--base", c1), [grow, fresh])  # 16 -> 22: growth 6
        self.assertEqual(self.hits(root, "--head", c2, "--base", c1), [])           # 16 -> 18: no hit

    def test_head_radon_missing_gives_skipped_string(self):
        root, c1, c2, c3 = self.history()
        rep = self.report(root, "--head", c2, noradon=True)
        self.assertEqual(rep["complexity"], self.SKIPPED)
        self.assertEqual(rep["files"], self.C2_FILES)

    def test_head_file_deleted_in_rev_gives_no_hit(self):
        root = self.mk({"src/old.py": self.fn("big", 30), "src/keep.py": "k = 1\n"})
        c2 = self.commit(root, rm=["src/old.py"])
        self.commit(root, {"src/keep.py": "k = 2\n"})
        self.w(root, "src/old.py", self.fn("big", 30))                    # back in the working tree, untracked
        self.assertEqual(self.hits(root, "--head", c2), [])
        rep = self.report(root, "--head", c2, noradon=False)
        self.assertEqual(rep["files"], ["src/old.py"])
        self.assertEqual((rep["added"], rep["removed"]), (0, len(self.fn("big", 30).splitlines())))

    def test_head_unparsed_files_reported_not_fatal(self):
        root = self.mk({"src/bb.py": "def (:\n"})
        c2 = self.commit(root, {"src/bb.py": self.fn("big", 22), "src/bad.py": "def (:\n",
                                "src/good.py": self.fn("big", 22)})
        got = self.hits(root, "--head", c2)
        self.assertIn({"path": "src/bad.py", "error": "unparsed"}, got)
        self.assertIn({"path": "src/bb.py", "error": "unparsed"}, got)
        self.assertIn({"path": "src/good.py", "block": "big", "before": None, "after": 23}, got)

    # ---------- add ----------
    def test_add_head_row_from_rev_dated_today_in_working_tree_log(self):
        root, c1, c2, c3 = self.history(when="2020-01-02T12:00:00")     # c2 has an old date
        self.dirty(root)
        log0 = (root / self.LOGREL).read_text(encoding="utf-8")
        others = {k: v for k, v in self.tree_state(root)[0].items() if k != self.LOGREL}
        cells = self.add_ok(root, "--head", c2, "--change", "past", "--deletable", "1", "--deleted", "0",
                            "--tokens", "7", "--note", "n1")
        self.assertEqual(cells[1:], ["past", "6", "1", "1", "0", "7", "skipped", "n1"])
        text = (root / self.LOGREL).read_text(encoding="utf-8")
        self.assertTrue(text.startswith(log0))
        self.assertEqual(text[len(log0):].count("\n"), 1)
        self.assertEqual({k: v for k, v in self.tree_state(root)[0].items() if k != self.LOGREL}, others)

    def test_add_head_explicit_base_and_unreviewed_note(self):
        root, c1, c2, c3 = self.history()
        cells = self.add_ok(root, "--head", c3, "--base", c1, "--change", "range", "--unreviewed", "r")
        self.assertEqual((cells[2], cells[3], cells[4], cells[5], cells[8]), ("11", "1", "-", "-", "not reviewed: r"))

    def test_add_head_complexity_cell_uses_rev(self):
        self.need_radon()
        root = self.mk({"src/g.py": self.fn("grow", 15)})
        c2 = self.commit(root, {"src/g.py": self.fn("grow", 20), "src/n.py": self.fn("fresh", 22)})
        self.commit(root, {"src/g.py": "g = 1\n"})
        self.w(root, "src/n.py", "n = 1\n")
        cells = self.add_ok(root, "--head", c2, "--change", "c", "--unreviewed", "r", noradon=False)
        self.assertEqual(cells[7], "2: src/g.py:grow 16->21; src/n.py:fresh new->23")

    # ---------- errors ----------
    def check_exit2_unchanged(self, root, mode, extra, label):
        state = self.tree_state(root)
        tail = ["--change", "c", "--unreviewed", "r"] if mode == "add" else []
        cp = self.run_s(mode, root, *extra, *tail, noradon=True)
        self.assertEqual(cp.returncode, 2, f"{label}: {cp.stdout} {cp.stderr}")
        self.assertEqual(len(cp.stderr.strip().splitlines()), 1, f"{label}: {cp.stderr!r}")
        self.assertEqual(self.tree_state(root), state, label)

    def test_head_errors_exit_2_one_line_nothing_changed(self):
        root, c1, c2, c3 = self.history()
        self.w(root, "src/u.py", "u\n")                           # untracked file must stay as it is
        cases = {
            "empty rev": ["--head", ""],
            "unknown rev": ["--head", "no-such-rev"],
            "unknown hex": ["--head", "deadbeefdeadbeef"],
            "tree rev": ["--head", "HEAD^{tree}"],
            "blob rev": ["--head", "HEAD:src/a.py"],
            "root commit without base": ["--head", c1],
            "unknown base": ["--head", c2, "--base", "no-such-ref"],
            "tree base": ["--head", c2, "--base", "HEAD^{tree}"],
            "blob base": ["--head", c2, "--base", "HEAD:src/a.py"],
        }
        for label, extra in cases.items():
            for mode in ("report", "add"):
                with self.subTest(case=label, mode=mode):
                    self.check_exit2_unchanged(root, mode, extra, label)

    def test_head_section_2_errors_still_apply(self):
        for label, review in (("no review", None), ("empty code_paths", {"size_log": self.LOGREL, "code_paths": []})):
            with self.subTest(label):
                root = self.mk({"src/a.py": "1\n"}, review=review)
                self.commit(root, {"src/a.py": "1\n2\n"})
                for mode in ("report", "add"):
                    self.check_exit2_unchanged(root, mode, ["--head", "HEAD"], label)

    def test_add_head_rev_without_code_file_exits_2_log_unchanged(self):
        root = self.mk({"src/a.py": "1\n"})
        c2 = self.commit(root, {"docs/a.md": "text\n", "other/b.py": "x = 1\n"})
        self.commit(root, {"src/a.py": "1\n2\n"})
        self.check_exit2_unchanged(root, "add", ["--head", c2], "no code file in REV")

    # ---------- regression ----------
    def test_without_head_behaviour_is_unchanged(self):
        """existing behaviour (section 2): working tree against --base, default HEAD."""
        root, c1, c2, c3 = self.history()
        self.w(root, "src/u.py", "u\nu\n")
        self.w(root, "src/c.py", "1\n2\n3\n4\n5\n6\n")
        rep = self.report(root)
        self.assertEqual((rep["files"], rep["added"], rep["removed"]), (["src/c.py", "src/u.py"], 3, 0))
        prev = self.report(root, "--base", c1)
        self.assertEqual(prev["files"], self.C2_FILES[:2] + ["src/c.py", "src/test_t.py", "src/u.py"])
        self.assertEqual((prev["added"], prev["removed"]), (14, 1))


class HeadReviewFixTests(unittest.TestCase):
    """Gaps found by mutation and review of `--head` (2026-12-05); spec section 6.
    Borrows the locked Head class's helpers without inheriting its tests."""
    _H = AcceptanceCodeSizeLogHeadTests
    REVIEW, LOG, LOGREL = _H.REVIEW, _H.LOG, _H.LOGREL
    script, sh, w, mk, commit = _H.script, _H.sh, _H.w, _H.mk, _H.commit
    history, blocker_env, run_s = _H.history, _H.blocker_env, _H.run_s

    def test_root_commit_message_says_root_or_no_parent(self):
        root, c1, _c2, _c3 = self.history()
        for mode in ("report", "add"):
            tail = ["--change", "c", "--unreviewed", "r"] if mode == "add" else []
            cp = self.run_s(mode, root, "--head", c1, *tail, noradon=True)
            self.assertEqual(cp.returncode, 2)
            msg = cp.stderr.lower()
            self.assertTrue("root" in msg or "parent" in msg, cp.stderr)

    def test_base_named_like_a_path_is_still_a_revision(self):
        root, _c1, c2, c3 = self.history()
        self.sh(root, "branch", "src", c2)  # branch named like the code folder src/
        cp = self.run_s("report", root, "--base", "src", "--head", c3, noradon=True)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["files"], ["src/c.py"])


if __name__ == "__main__":
    unittest.main()
