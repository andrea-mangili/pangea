"""Mutation-tester additions for code_size_log.py and brain_push.size_log_detail (0.3.64 release pass, 2026-12-07)."""
import importlib.util
import json
import subprocess
import unittest
from pathlib import Path

import test_code_size_log as _csl

Base = _csl.AcceptanceCodeSizeLogTests  # module import: unittest does not collect the locked class twice


class CodeSizeLogMutationExtraTests(unittest.TestCase):
    """Overlay copy of tests for code_size_log.py survivors; helpers borrowed from the base class."""
    HEADER, SEP, LOG, LOGREL, REVIEW, SKIPPED = Base.HEADER, Base.SEP, Base.LOG, Base.LOGREL, Base.REVIEW, Base.SKIPPED
    (script, sh, w, fn, mk, blocker_env, run_s, report, need_radon, row_cells, last_line,
     add_ok, new_code_root) = (Base.script, Base.sh, Base.w, Base.fn, Base.mk, Base.blocker_env, Base.run_s,
                               Base.report, Base.need_radon, Base.row_cells, Base.last_line, Base.add_ok,
                               Base.new_code_root)

    # --- is_test: complexity is judged on production code only
    def test_complex_function_in_test_files_is_no_hit_but_in_production_is(self):
        self.need_radon()
        root = self.mk({"src/ok.py": "a = 1\n"})
        big = self.fn("big", 25)
        self.w(root, "src/test_big.py", big)
        self.w(root, "src/tests/big2.py", big)
        self.w(root, "src/tests/deep/big3.py", big)
        self.assertEqual(self.report(root)["complexity"], [])
        self.w(root, "src/prod_big.py", big)
        cx = self.report(root)["complexity"]
        self.assertEqual([h["path"] for h in cx], ["src/prod_big.py"])

    # --- deleted files are skipped by the complexity pass (status D)
    def test_deleted_code_file_does_not_break_the_complexity_pass(self):
        self.need_radon()
        root = self.mk({"src/gone.py": self.fn("old", 25), "src/keep.py": "a = 1\n"})
        (root / "src/gone.py").unlink()
        self.w(root, "src/keep.py", "a = 2\n")
        r = self.report(root)
        self.assertEqual(r["complexity"], [])
        self.assertIn("src/gone.py", r["files"])

    # --- numstat: a binary file counts no lines; a tab in a path does not break the parse
    def test_binary_code_file_counts_zero_lines(self):
        root = self.mk({"src/bin.py": "a = 1\n"})
        (root / "src/bin.py").write_bytes(b"\x00\x01\x02binary\x00")
        r = self.report(root, noradon=True)
        self.assertEqual((r["added"], r["removed"]), (0, 0))

    def test_path_with_a_tab_is_counted(self):
        root = self.mk({"src/a\tb.py": "a = 1\n"})
        self.w(root, "src/a\tb.py", "a = 1\nb = 2\nc = 3\n")
        r = self.report(root, noradon=True)
        self.assertEqual((r["added"], r["removed"]), (2, 0))

    # --- last_header: header directly before the last line, and header must be followed by a separator
    def test_add_works_when_the_log_ends_with_the_separator_line(self):
        root = self.new_code_root(log="# Log\n\n" + self.HEADER + "\n" + self.SEP + "\n")
        cells = self.add_ok(root, "--change", "c", "--deletable", "0", "--deleted", "0")
        self.assertEqual(cells[1], "c")

    def test_add_rejects_a_header_line_not_followed_by_a_separator(self):
        root = self.new_code_root(log=self.SEP + "\n" + self.HEADER)
        log0 = (root / self.LOGREL).read_bytes()
        cp = self.run_s("add", "--change", "c", "--deletable", "0", "--deleted", "0", root=root, noradon=True)
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertEqual((root / self.LOGREL).read_bytes(), log0)

    # --- size_log not a string
    def test_non_string_size_log_is_a_clean_error(self):
        root = self.new_code_root(review={"size_log": 5, "code_paths": ["src"]})
        cp = self.run_s("add", "--change", "c", "--deletable", "0", "--deleted", "0", root=root, noradon=True)
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertNotIn("Traceback", cp.stderr)
        self.assertIn("size_log", cp.stderr)

    # --- CLI: a subcommand is required; description is the module's first doc line; main returns 0
    def test_no_subcommand_is_an_argparse_usage_error(self):
        cp = self.run_s(root=None, cwd=str(Path(self.mk(git=False))))
        self.assertEqual(cp.returncode, 2)
        self.assertIn("usage", cp.stderr.lower())

    def test_help_shows_the_first_doc_line(self):
        cp = self.run_s("--help")
        self.assertIn("Measure a code change and record it in the size log", cp.stdout)

    def test_main_returns_zero_on_success(self):
        spec = importlib.util.spec_from_file_location("csl_under_test", self.script())
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        root = self.new_code_root()
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = mod.main(["report", "--root", str(root)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["files"], ["src/a.py"])





class SizeLogUntrackedLogTests(unittest.TestCase):
    """Overlay copy of the proposed methods; helpers borrowed from the base class."""
    HEADER, SEP, LOG, LOGREL, REVIEW = Base.HEADER, Base.SEP, Base.LOG, Base.LOGREL, Base.REVIEW
    mk, w, sh, pre, bp, size_entry = Base.mk, Base.w, Base.sh, Base.pre, Base.bp, Base.size_entry
    prod_root = Base.prod_root

    def untracked_log_root(self, log_text):
        root = self.mk({"src/p.py": "a = 1\n"}, log=None)  # committed without any log
        self.w(root, self.LOGREL, log_text)                  # the log appears untracked
        self.w(root, "src/p.py", "a = 2\n")
        return root

    def test_precheck_untracked_log_with_a_dated_row_passes(self):
        root = self.untracked_log_root(self.LOG)  # one dated row, all of it new
        e = self.size_entry(self.pre(root))
        self.assertTrue(e and e["ok"], e)
        self.assertIn("1 new size-log row", e["detail"])

    def test_precheck_untracked_log_without_a_dated_row_fails(self):
        root = self.untracked_log_root("# Code size log\n\n" + self.HEADER + "\n" + self.SEP + "\n")
        e = self.size_entry(self.pre(root))
        self.assertIsNotNone(e)
        self.assertFalse(e["ok"])
        self.assertIn("code_size_log.py add", e["detail"])


del Base  # keep the locked class out of this module's collected tests


if __name__ == "__main__":
    unittest.main()
