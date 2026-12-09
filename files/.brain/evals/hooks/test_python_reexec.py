"""Tests for the old-Python re-exec in `_lib/brain_common.py` (kernel 0.3.63).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p "test_python_reexec.py" -v

On the workstation, a VS Code session started without the conda env ran every
hook under a system `python3` older than 3.9 (2026-11-11). A hook then runs
itself again under a newer Python. The tests drive `_reexec_with_newer_python`
with stand-in interpreters: one that says it is too old, one that is the
current (new) Python.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parents[2].parent / ".claude" / "hooks" / "_lib"

SCRIPT = textwrap.dedent("""\
    import os, sys
    sys.path.insert(0, {lib!r})
    import brain_common as b
    b._python_candidates = lambda: {cands!r}
    if os.environ.get("CALL_REEXEC"):  # as on import, before the hook reads its event
        os.environ.pop("CALL_REEXEC")
        b._reexec_with_newer_python()
        print("not re-executed", flush=True)
    print("run", os.environ.get(b.REEXEC_ENV, "-"), sys.argv[1:], sys.stdin.read().strip(), flush=True)
""")


class TestReexec(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = self.tmp / "old-python"
        self.old.write_text("#!/bin/sh\necho False\n", encoding="utf-8")
        self.old.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, cands, env_extra=None, name="hook.py"):
        s = self.tmp / name
        s.write_text(SCRIPT.format(lib=str(LIB), cands=cands), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "BRAIN_PY_REEXEC"}
        env.update(env_extra or {"CALL_REEXEC": "1"})
        return subprocess.run([sys.executable, str(s), "--flag"], input='{"event": 1}', capture_output=True,
                              text=True, env=env, timeout=30)

    def test_reruns_once_under_a_new_python_with_args_and_stdin(self):
        p = self.run_script([str(self.old), sys.executable])
        self.assertEqual(p.stdout.splitlines(), ["run 1 ['--flag'] {\"event\": 1}"])

    def test_too_old_candidates_are_skipped(self):
        p = self.run_script([str(self.old)])
        self.assertIn("not re-executed", p.stdout)

    def test_candidate_that_does_not_start_is_skipped(self):
        # FSL's ~/fsl/bin/python3 on the workstation: on PATH, executable, but it fails to start.
        broken = self.tmp / "broken-python"
        broken.write_text("#!/bin/sh\necho 'cannot start' >&2\nexit 127\n", encoding="utf-8")
        broken.chmod(0o755)
        missing = self.tmp / "gone-python"  # vanished between the search and the probe
        p = self.run_script([str(broken), str(missing), sys.executable])
        self.assertEqual(p.stdout.splitlines(), ["run 1 ['--flag'] {\"event\": 1}"])

    def test_never_twice(self):
        p = self.run_script([sys.executable], {"CALL_REEXEC": "1", "BRAIN_PY_REEXEC": "1"})
        self.assertIn("not re-executed", p.stdout)

    def test_not_for_inline_code(self):
        code = (f"import sys; sys.path.insert(0, {str(LIB)!r}); import brain_common as b; "
                f"b._python_candidates = lambda: [{sys.executable!r}]; b._reexec_with_newer_python(); print('kept')")
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.stdout.strip(), "kept")

    def test_candidates_are_executable_files(self):
        sys.path.insert(0, str(LIB))
        import brain_common as b
        for c in b._python_candidates():
            self.assertTrue(os.path.isfile(c) and os.access(c, os.X_OK), c)

    def test_versioned_names_searched_are_python3_9_up_to_3_20(self):
        # Requirement: any interpreter >= 3.9 qualifies, newest first; nothing below 3.9.
        sys.path.insert(0, str(LIB))
        import brain_common as b
        asked = []

        def which(name):
            asked.append(name)
            return None

        with mock.patch("shutil.which", which):
            b._python_candidates()
        self.assertEqual(asked, [f"python3.{m}" for m in range(20, 8, -1)])


if __name__ == "__main__":
    unittest.main()
