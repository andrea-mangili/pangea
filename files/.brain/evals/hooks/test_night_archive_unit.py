"""Unit tests for night_consolidate push / tracked_clean / archive_dead / new_id (overlay)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_hooks import PY, SRC  # noqa: E402

SCRIPT_REL = ".claude/skills/brain-memory/scripts/night_consolidate.py"
ARCHIVE_REL = ".claude/skills/brain-memory/scripts/memory_archive.py"
README_REL = ".claude/skills/brain-memory/scripts/memory_readme.py"
sys.path.insert(0, str(SRC / ".claude/skills/brain-memory/scripts"))
sys.path.insert(0, str(SRC / ".claude/skills/daily-journal/scripts"))
_spec = importlib.util.spec_from_file_location("nc_under_test", SRC / SCRIPT_REL)
NC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(NC)

PUSH_LOGGER = (f"#!{PY}\nimport json, os, sys\n"
               "open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'log.json'), 'w').write("
               "json.dumps({'argv': sys.argv[1:], 'env': os.environ.get('BRAIN_UNATTENDED'), 'cwd': os.getcwd()}))\n")


class Tmp(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.root = Path(self._t.name).resolve()

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       check=True, capture_output=True, text=True)


class TestPushUnit(Tmp):
    def test_missing_script(self):
        ok, note = NC.push(self.root, {"push_script": "nope.py"}, ["a"], ["m"])
        self.assertFalse(ok)
        self.assertEqual(note, "not committed: nope.py not found")

    def test_arguments_environment_and_cwd(self):
        self.put("push.py", PUSH_LOGGER)
        ok, note = NC.push(self.root, {"push_script": "push.py"}, ["a/x.md", "b/y.md"], ["m1", "m2"])
        self.assertTrue(ok)
        log = json.loads((self.root / "log.json").read_text())
        self.assertEqual(log["argv"], ["--root", str(self.root), "run", "--only", "a/x.md", "--only", "b/y.md",
                                       "-m", "m1", "-m", "m2"])
        self.assertEqual(log["env"], "1")
        self.assertEqual(os.path.realpath(log["cwd"]), str(self.root))

    def test_success_returns_stdout(self):
        self.put("push.py", f"#!{PY}\nprint('all   good')\n")
        self.assertEqual(NC.push(self.root, {"push_script": "push.py"}, [], []), (True, "all good"))

    def test_failure_notes(self):
        self.put("push.py", f"#!{PY}\nimport sys\nprint('refused  now')\nsys.stderr.write('E')\nsys.exit(3)\n")
        self.assertEqual(NC.push(self.root, {"push_script": "push.py"}, [], []), (False, "not committed: refused now"))
        self.put("push.py", f"#!{PY}\nimport sys\nsys.stderr.write('only err')\nsys.exit(3)\n")
        self.assertEqual(NC.push(self.root, {"push_script": "push.py"}, [], []), (False, "not committed: only err"))
        self.put("push.py", f"#!{PY}\nimport sys\nsys.exit(3)\n")
        self.assertEqual(NC.push(self.root, {"push_script": "push.py"}, [], []), (False, "not committed: exit 3"))

    def test_timeout(self):
        self.put("push.py", f"#!{PY}\nimport time\ntime.sleep(5)\n")
        with mock.patch.object(NC, "PUSH_TIMEOUT_S", 1):
            ok, note = NC.push(self.root, {"push_script": "push.py"}, [], [])
        self.assertFalse(ok)
        self.assertTrue(note.startswith("not committed: "))


class TestTrackedCleanUnit(Tmp):
    def test_states(self):
        self.assertTrue(NC.tracked_clean(self.root, "f.md"))  # not a git repo: nothing to commit
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        self.put("f.md", "one\n")
        self.assertFalse(NC.tracked_clean(self.root, "f.md"))  # untracked
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.assertTrue(NC.tracked_clean(self.root, "f.md"))
        self.put("f.md", "two\n")
        self.assertFalse(NC.tracked_clean(self.root, "f.md"))  # modified
        self.put("other.md", "x\n")
        self.git("checkout", "--", "f.md")
        self.assertTrue(NC.tracked_clean(self.root, "f.md"))  # someone else's dirt does not count

    def test_git_missing_counts_as_clean(self):
        with mock.patch.object(NC.subprocess, "run", side_effect=OSError("no git")):
            self.assertTrue(NC.tracked_clean(self.root, "f.md"))


class TestArchiveDeadUnit(Tmp):
    S = {"push_script": "push.py"}

    def setUp(self):
        super().setUp()
        self.put("push.py", PUSH_LOGGER)
        p = mock.patch.object(NC, "load_config", return_value={"paths": {"memory": "memory/"}})
        p.start()
        self.addCleanup(p.stop)

    def archive_prints(self, payload, rc=0):
        self.put(ARCHIVE_REL, f"#!{PY}\nimport json, sys\n"
                 f"open('{self.root}/arch_argv.json','w').write(json.dumps(sys.argv[1:]))\n"
                 f"print({payload!r})\nsys.exit({rc})\n")

    def readme_prints(self, text, rc=0):
        self.put(README_REL, f"#!{PY}\nimport sys\nprint({text!r})\nsys.exit({rc})\n")

    def log(self):
        f = self.root / "log.json"
        return json.loads(f.read_text()) if f.exists() else None

    MOVE = {"moves": [{"src": "memory/insights/a.md", "dst": "memory/archive/a.md", "id": "a"}],
            "pending": ["memory/insights/b.md"]}

    def test_no_script(self):
        self.assertEqual(NC.archive_dead(self.root, self.S, "2026-11-26"), {"moved": 0, "error": None})
        self.assertIsNone(self.log())

    def test_moves_pending_and_messages(self):
        self.archive_prints(json.dumps(self.MOVE))
        out = NC.archive_dead(self.root, self.S, "2026-11-26")
        self.assertEqual(out, {"moved": 1, "error": None})
        self.assertEqual(json.loads((self.root / "arch_argv.json").read_text()),
                         ["--root", str(self.root), "--today", "2026-11-26", "--apply"])
        argv = self.log()["argv"]
        only = [argv[i + 1] for i, a in enumerate(argv) if a == "--only"]
        self.assertEqual(only, ["memory/archive/a.md", "memory/insights/a.md", "memory/insights/b.md"])
        msgs = [argv[i + 1] for i, a in enumerate(argv) if a == "-m"]
        self.assertEqual(msgs[0], "memory: 1 dead memories archived (2026-11-26)")
        self.assertIn("(a)", msgs[1])

    def test_id_falls_back_to_file_stem_and_pending_only(self):
        self.archive_prints(json.dumps({"moves": [{"src": "memory/insights/zed.md", "dst": "memory/archive/zed.md"}]}))
        NC.archive_dead(self.root, self.S, "2026-11-26")
        argv = self.log()["argv"]
        self.assertIn("(zed)", argv[argv.index("-m", argv.index("-m") + 1) + 1])
        (self.root / "log.json").unlink()
        self.archive_prints(json.dumps({"pending": ["memory/insights/b.md"]}))
        out = NC.archive_dead(self.root, self.S, "2026-11-26")
        self.assertEqual(out, {"moved": 0, "error": None})
        argv = self.log()["argv"]
        self.assertIn("memory: 0 dead memories archived (2026-11-26)", argv)
        self.assertIn("(earlier moves)", " ".join(argv))

    def test_nothing_to_commit_means_no_push(self):
        self.archive_prints(json.dumps({"moves": []}))
        self.assertEqual(NC.archive_dead(self.root, self.S, "2026-11-26"), {"moved": 0, "error": None})
        self.assertIsNone(self.log())

    def test_archive_failure_reports_error_and_does_not_push(self):
        self.archive_prints(json.dumps({"error": "boom  bad", "moves": self.MOVE["moves"]}), rc=2)
        self.assertEqual(NC.archive_dead(self.root, self.S, "2026-11-26"), {"moved": 0, "error": "boom bad"})
        self.assertIsNone(self.log())

    def test_unparsable_output_is_an_error(self):
        self.archive_prints("not json")
        out = NC.archive_dead(self.root, self.S, "2026-11-26")
        self.assertEqual(out["moved"], 0)
        self.assertTrue(out["error"])
        self.assertIsNone(self.log())

    def test_readme_written_joins_the_commit_without_trailing_slash_issue(self):
        self.archive_prints(json.dumps(self.MOVE))
        self.readme_prints("written memory/README.md")
        NC.archive_dead(self.root, self.S, "2026-11-26")
        argv = self.log()["argv"]
        self.assertIn("memory/README.md", argv)

    def test_readme_alone_is_committed_when_written(self):
        self.archive_prints(json.dumps({"moves": []}))
        self.readme_prints("written")
        out = NC.archive_dead(self.root, self.S, "2026-11-26")
        self.assertEqual(out, {"moved": 0, "error": None})
        argv = self.log()["argv"]
        self.assertEqual([argv[i + 1] for i, a in enumerate(argv) if a == "--only"], ["memory/README.md"])

    def test_readme_unchanged_and_clean_is_not_committed(self):
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        self.put("memory/README.md", "r\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.archive_prints(json.dumps({"moves": []}))
        self.readme_prints("unchanged")
        NC.archive_dead(self.root, self.S, "2026-11-26")
        self.assertIsNone(self.log())

    def test_readme_unchanged_but_dirty_is_committed(self):
        subprocess.run(["git", "-C", str(self.root), "init", "-q"], check=True)
        self.put("memory/README.md", "r\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.put("memory/README.md", "r2\n")  # left uncommitted by a failed night
        self.archive_prints(json.dumps({"moves": []}))
        self.readme_prints("unchanged")
        NC.archive_dead(self.root, self.S, "2026-11-26")
        argv = self.log()["argv"]
        self.assertEqual([argv[i + 1] for i, a in enumerate(argv) if a == "--only"], ["memory/README.md"])

    def test_readme_failure_is_ignored(self):
        self.archive_prints(json.dumps(self.MOVE))
        self.readme_prints("written", rc=1)
        NC.archive_dead(self.root, self.S, "2026-11-26")
        self.assertNotIn("memory/README.md", self.log()["argv"])

    def test_push_failure_is_reported_with_the_move_count(self):
        self.archive_prints(json.dumps(self.MOVE))
        self.put("push.py", f"#!{PY}\nimport sys\nprint('refused')\nsys.exit(1)\n")
        self.assertEqual(NC.archive_dead(self.root, self.S, "2026-11-26"),
                         {"moved": 1, "error": "not committed: refused"})


class TestNewIdUnit(Tmp):
    def test_unique_across_insights_and_archive(self):
        base = "learning-night-x"
        self.assertEqual(NC.new_id(self.root, "x"), base)
        self.put(f"memory/archive/{base}.md", "a")
        self.assertEqual(NC.new_id(self.root, "x"), base + "-2")
        self.put(f"memory/insights/{base}-2.md", "a")
        self.assertEqual(NC.new_id(self.root, "x"), base + "-3")
        self.put(f"memory/archive/{base}-3.md", "a")
        self.assertEqual(NC.new_id(self.root, "x"), base + "-4")

    def test_only_insights_present(self):
        self.put("memory/insights/learning-night-y.md", "a")
        self.assertEqual(NC.new_id(self.root, "y"), "learning-night-y-2")


if __name__ == "__main__":
    unittest.main()
