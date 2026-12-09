"""Tests for K3 (Pangea 0.3.64, plan item 56, migration 0086): brain_lint warns about a code
file longer than the cap (default 1,750 lines, the news digest 05/12) unless the brain
declares it an exception, with a reason, in config `lint.code_file_exceptions`.

Why: a code file past that size stops being read whole by a model and hides defects; a
declared exception keeps a known large file from warning at every push. A warning only.

Run from the brain root:
    python3 -B -m unittest discover -s .brain/evals/hooks -p test_lint_code_size.py -v
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(SRC / ".claude" / "hooks" / "_lib"))
sys.path.insert(0, str(SRC / ".claude" / "skills" / "brain-lint" / "scripts"))

import brain_lint  # noqa: E402

CAP = brain_lint.CODE_FILE_MAX_LINES


class SizeCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="k3 ")).resolve()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def code(self, rel, lines):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n" * lines, encoding="utf-8")

    def run_lint(self, lint=None):
        cfg = {} if lint is None else {"lint": lint}
        return brain_lint.code_size_findings(self.root, cfg)


class TestCap(SizeCase):
    def test_default_cap_is_1750(self):
        self.assertEqual(CAP, 1750)

    def test_at_cap_is_quiet_one_over_warns(self):
        self.code("a/at.py", CAP)
        self.code("a/over.py", CAP + 1)
        out = self.run_lint()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("a/over.py: "), out)
        self.assertIn(f"{CAP + 1} lines", out[0])

    def test_every_code_extension_is_checked(self):
        for ext in ("py", "ts", "js", "mjs", "cjs", "sh", "tsx", "jsx"):
            self.code(f"src/f.{ext}", CAP + 1)
        self.assertEqual(len(self.run_lint()), 8)

    def test_prose_and_data_are_not_code(self):
        for name in ("notes.md", "data.json", "log.txt", "page.html"):
            self.code(f"d/{name}", CAP + 10)
        self.assertEqual(self.run_lint(), [])

    def test_generated_type_declarations_are_skipped(self):
        self.code("types/api.d.ts", CAP + 10)
        self.code("src/x.d.ts", CAP + 10)
        self.assertEqual(self.run_lint(), [])

    def test_skipped_folders(self):
        for d in (".git", "node_modules", "__pycache__", ".brain/runtime.nosync", ".claude/worktrees/w1",
                  ".venv/lib", "venv", "lib/site-packages/pkg"):
            self.code(f"{d}/big.py", CAP + 10)
        self.assertEqual(self.run_lint(), [])

    def test_config_may_set_another_cap(self):
        self.code("a/b.py", 120)
        self.assertEqual(len(self.run_lint({"code_file_max_lines": 100})), 1)
        self.assertEqual(self.run_lint({"code_file_max_lines": 200}), [])

    def test_bad_cap_value_falls_back_and_says_so(self):
        self.code("a/b.py", CAP + 1)
        for bad in ("many", 0, -5, True, 12.5):
            with self.subTest(bad=bad):
                out = self.run_lint({"code_file_max_lines": bad})
                self.assertTrue(any(f.startswith("a/b.py: ") for f in out), out)
                self.assertTrue(any("code_file_max_lines" in f for f in out), out)


class TestExceptions(SizeCase):
    def test_declared_exception_with_reason_is_quiet(self):
        self.code("kernel/migrate.py", CAP + 500)
        self.assertEqual(self.run_lint({"code_file_exceptions": {"kernel/migrate.py": "one-shot installer"}}), [])

    def test_glob_exception(self):
        self.code("tests/test_big.py", CAP + 1)
        self.assertEqual(self.run_lint({"code_file_exceptions": {"tests/test_*.py": "fixture-heavy tests"}}), [])

    def test_exception_without_reason_does_not_count_and_warns(self):
        self.code("a/b.py", CAP + 1)
        out = self.run_lint({"code_file_exceptions": {"a/b.py": "  "}})
        self.assertTrue(any(f.startswith("a/b.py: ") for f in out), out)
        self.assertTrue(any("needs a reason" in f for f in out), out)

    def test_stale_exception_is_reported(self):
        out = self.run_lint({"code_file_exceptions": {"gone/old.py": "was big"}})
        self.assertEqual(len(out), 1, out)
        self.assertIn("gone/old.py", out[0])
        self.assertIn("matches no file", out[0])

    def test_exception_for_a_file_now_under_the_cap_is_reported(self):
        self.code("a/split.py", CAP)
        out = self.run_lint({"code_file_exceptions": {"a/split.py": "was big before the split"}})
        self.assertEqual(len(out), 1, out)
        self.assertIn("a/split.py", out[0])
        self.assertIn("covers no file over the cap", out[0])

    def test_glob_exception_still_needed_while_one_file_is_over(self):
        self.code("t/test_small.py", 10)
        self.code("t/test_big.py", CAP + 1)
        self.assertEqual(self.run_lint({"code_file_exceptions": {"t/test_*.py": "fixture-heavy"}}), [])

    def test_exceptions_not_a_mapping_is_reported(self):
        self.code("a/b.py", CAP + 1)
        out = self.run_lint({"code_file_exceptions": ["a/b.py"]})
        self.assertTrue(any("code_file_exceptions" in f for f in out), out)
        self.assertTrue(any(f.startswith("a/b.py: ") for f in out), out)

    def test_message_names_the_way_out(self):
        self.code("a/b.py", CAP + 1)
        out = self.run_lint()
        self.assertIn("lint.code_file_exceptions", out[0])


class TestHostileFiles(SizeCase):
    """brain_lint runs unsandboxed inside every push, with no timeout: a file that is not a
    regular file, or is huge, must never hang it or fill memory (0.3.64 security re-check)."""

    def lint_in_thread(self, lint=None, wait=10):
        import threading
        box = {}
        t = threading.Thread(target=lambda: box.update(out=self.run_lint(lint)), daemon=True)
        t.start()
        t.join(wait)
        self.assertFalse(t.is_alive(), "code_size_findings hung")
        return box["out"]

    def test_fifo_named_like_code_is_skipped_without_hanging(self):
        import os
        os.mkfifo(self.root / "x.sh")
        self.assertEqual(self.lint_in_thread(), [])

    def test_symlink_to_a_big_file_is_skipped(self):
        other = Path(tempfile.mkdtemp(prefix="k3-target ")).resolve()
        self.addCleanup(shutil.rmtree, other, True)
        (other / "real.js").write_text("x\n" * (CAP + 10), encoding="utf-8")
        (self.root / "big.js").symlink_to(other / "real.js")
        self.assertEqual(self.lint_in_thread(), [])

    def test_symlink_inside_the_tree_is_not_counted_twice(self):
        self.code("a/real.py", CAP + 1)
        (self.root / "a" / "alias.py").symlink_to(self.root / "a" / "real.py")
        out = self.run_lint()
        self.assertEqual([f.split(":")[0] for f in out], ["a/real.py"], out)

    def test_file_over_5_mb_is_reported_without_counting_its_lines(self):
        with open(self.root / "huge.py", "wb") as f:  # sparse, no newline at all
            f.truncate(5 * 1024 * 1024 + 1)
        out = self.run_lint()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("huge.py: "), out)
        self.assertIn("5 MB", out[0])
        self.assertIn("lint.code_file_exceptions", out[0])

    def test_file_over_5_mb_with_an_exception_is_quiet(self):
        with open(self.root / "huge.py", "wb") as f:
            f.truncate(5 * 1024 * 1024 + 1)
        self.assertEqual(self.run_lint({"code_file_exceptions": {"huge.py": "vendored bundle"}}), [])

    def test_swap_after_lstat_to_a_fifo_is_caught_on_the_open_descriptor(self):
        import os
        from unittest import mock
        os.mkfifo(self.root / "x.sh")
        regular = os.lstat(__file__)
        with mock.patch.object(brain_lint.os, "lstat", return_value=regular):
            self.assertEqual(self.lint_in_thread(), [])

    def test_swap_after_lstat_to_a_symlink_is_refused_by_the_open(self):
        from unittest import mock
        import os
        other = Path(tempfile.mkdtemp(prefix="k3-target ")).resolve()
        self.addCleanup(shutil.rmtree, other, True)
        (other / "real.js").write_text("x\n" * (CAP + 10), encoding="utf-8")
        (self.root / "big.js").symlink_to(other / "real.js")
        regular = os.lstat(__file__)
        with mock.patch.object(brain_lint.os, "lstat", return_value=regular):
            self.assertEqual(self.lint_in_thread(), [])

    def test_read_error_skips_the_file_instead_of_crashing(self):
        from unittest import mock
        self.code("a/b.py", CAP + 1)
        with mock.patch.object(brain_lint.os, "fstat", side_effect=OSError(5, "I/O error")):
            self.assertEqual(self.run_lint(), [])

    def test_a_file_growing_past_the_cap_while_read_stops_at_the_cap(self):
        """The size cap bounds the bytes read, not only the size seen at open time."""
        import os
        from unittest import mock
        self.code("grow.py", 200)  # 1,200 bytes on disk
        real_fstat = os.fstat

        def small_fstat(fd):
            st = real_fstat(fd)
            return os.stat_result((st.st_mode,) + tuple(st)[1:6] + (0,) + tuple(st)[7:10])

        with mock.patch.object(brain_lint, "CODE_FILE_MAX_BYTES", 100), \
                mock.patch.object(brain_lint.os, "fstat", side_effect=small_fstat):
            self.assertEqual(brain_lint._count_lines(self.root / "grow.py"), -1)

    def test_file_of_exactly_5_mb_is_counted(self):
        with open(self.root / "edge.py", "wb") as f:
            f.truncate(5 * 1024 * 1024)
        self.assertEqual(self.run_lint(), [])  # zero newlines: under the cap


class TestKernelDefaults(SizeCase):
    """Kernel-shipped files over the cap carry built-in exceptions, so a fresh install (whose
    config has no `lint` key) does not get a warning it cannot clear (0.3.64 re-check, LOW)."""

    def test_every_default_has_a_reason(self):
        self.assertTrue(brain_lint.DEFAULT_CODE_FILE_EXCEPTIONS)
        for pat, why in brain_lint.DEFAULT_CODE_FILE_EXCEPTIONS.items():
            self.assertTrue(isinstance(why, str) and why.strip(), pat)

    def test_defaults_live_in_a_data_file_not_in_the_lint_code(self):
        """A .py path literal in brain_lint.py reads as a path-loaded module to the guard test
        (test_guard_protection_list), so the defaults stay data."""
        src = (SRC / ".claude/skills/brain-lint/scripts/brain_lint.py").read_text(encoding="utf-8")
        for rel in brain_lint.DEFAULT_CODE_FILE_EXCEPTIONS:
            self.assertNotIn(rel, src)

    def test_loader_is_fail_safe(self):
        cases = {"missing.json": None, "bad.json": "{not json", "list.json": "[1, 2]",
                 "nomap.json": '{"exceptions": ["a.py"]}'}
        for name, text in cases.items():
            with self.subTest(name=name):
                p = self.root / name
                if text is not None:
                    p.write_text(text, encoding="utf-8")
                self.assertEqual(brain_lint._load_code_size_defaults(p), {})

    def test_loader_reads_only_a_small_regular_file(self):
        import os
        import threading
        good = '{"exceptions": {"a.py": "why"}}'
        other = Path(tempfile.mkdtemp(prefix="k3-target ")).resolve()
        self.addCleanup(shutil.rmtree, other, True)
        (other / "real.json").write_text(good, encoding="utf-8")
        (self.root / "link.json").symlink_to(other / "real.json")
        self.assertEqual(brain_lint._load_code_size_defaults(self.root / "link.json"), {})
        big = self.root / "big.json"
        big.write_text('{"exceptions": {"a.py": "' + "x" * (64 * 1024) + '"}}', encoding="utf-8")
        self.assertEqual(brain_lint._load_code_size_defaults(big), {})
        os.mkfifo(self.root / "fifo.json")
        box = {}
        t = threading.Thread(target=lambda: box.update(
            out=brain_lint._load_code_size_defaults(self.root / "fifo.json")), daemon=True)
        t.start()
        t.join(10)
        self.assertFalse(t.is_alive(), "loader hung on a FIFO")
        self.assertEqual(box["out"], {})
        (self.root / "ok.json").write_text(good, encoding="utf-8")
        self.assertEqual(brain_lint._load_code_size_defaults(self.root / "ok.json"), {"a.py": "why"})

    def test_loader_survives_a_swap_after_lstat(self):
        import os
        from unittest import mock
        os.mkfifo(self.root / "fifo.json")
        with mock.patch.object(brain_lint.os, "lstat", return_value=os.lstat(__file__)):
            self.assertEqual(brain_lint._load_code_size_defaults(self.root / "fifo.json"), {})

    def test_loader_drops_entries_without_a_reason(self):
        p = self.root / "d.json"
        p.write_text('{"exceptions": {"a.py": "why", "b.py": " ", "c.py": 3}}', encoding="utf-8")
        self.assertEqual(brain_lint._load_code_size_defaults(p), {"a.py": "why"})

    def test_kernel_files_over_the_cap_are_quiet_without_config(self):
        for rel in brain_lint.DEFAULT_CODE_FILE_EXCEPTIONS:
            self.code(rel, CAP + 100)
        self.assertEqual(self.run_lint(), [])

    def test_defaults_never_report_as_stale_or_unneeded(self):
        self.assertEqual(self.run_lint(), [])  # no file at all
        for rel in brain_lint.DEFAULT_CODE_FILE_EXCEPTIONS:
            self.code(rel, 10)
        self.assertEqual(self.run_lint(), [])  # files under the cap

    def test_defaults_do_not_cover_other_files(self):
        self.code("a/b.py", CAP + 1)
        self.assertEqual([f.split(":")[0] for f in self.run_lint()], ["a/b.py"])

    def test_config_exception_still_reports_stale_beside_defaults(self):
        out = self.run_lint({"code_file_exceptions": {"gone/old.py": "was big"}})
        self.assertEqual(len(out), 1, out)
        self.assertIn("matches no file", out[0])

    def test_config_may_repeat_a_default_and_it_counts_as_needed(self):
        rel = next(iter(brain_lint.DEFAULT_CODE_FILE_EXCEPTIONS))
        self.code(rel, CAP + 1)
        self.assertEqual(self.run_lint({"code_file_exceptions": {rel: "also declared here"}}), [])


class TestWiring(unittest.TestCase):
    def test_check_reports_size_as_warning_not_error(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_lints import Fixture
        import datetime as dt
        f = Fixture()
        try:
            (f.root / "k3probe").mkdir()
            (f.root / "k3probe" / "huge.py").write_text("x = 1\n" * (CAP + 1), encoding="utf-8")
            errors, warnings = brain_lint.check(f.root, False, dt.date(2026, 9, 26))
            self.assertTrue(any(w.startswith("k3probe/huge.py: ") for w in warnings), warnings)
            self.assertFalse(any("k3probe" in e for e in errors), errors)
        finally:
            f.cleanup()


if __name__ == "__main__":
    unittest.main()
