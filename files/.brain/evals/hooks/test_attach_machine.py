"""Tests for attach_machine.py (brain-lint): attach a brain folder to this computer.

Plan 0.3.64 item 5 (work-brain cloned on the Mac, 2026-11-11): a fresh `git clone` has no
`.claude/settings.local.json`, `memory/auto/` or `.brain/runtime.nosync/`. One command
writes that local, untracked state; install.py uses the same code. It never touches a
tracked file and runs no tests (doctor is the check afterwards).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_attach_machine.py
"""
from __future__ import annotations

import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import PY, SRC  # noqa: E402

ATTACH = SRC / ".claude/skills/brain-lint/scripts/attach_machine.py"


def make_brain(root: Path) -> None:
    (root / ".brain").mkdir(parents=True)
    (root / ".brain/config.md").write_text("x\n", encoding="utf-8")
    (root / "AGENTS.md").write_text("x\n", encoding="utf-8")
    (root / ".claude").mkdir()


def run(root: Path) -> tuple[int, dict]:
    p = subprocess.run([PY, str(ATTACH), "--root", str(root)], capture_output=True, text=True, timeout=60)
    return p.returncode, json.loads(p.stdout)


def local(root: Path) -> dict:
    return json.loads((root / ".claude/settings.local.json").read_text(encoding="utf-8"))


class AttachMachineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "brain"
        self.root.mkdir()
        make_brain(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_clone_gets_local_state(self):
        code, rep = run(self.root)
        self.assertEqual(code, 0, rep)
        self.assertTrue(rep["ok"])
        self.assertEqual(local(self.root)["autoMemoryDirectory"], str(self.root.resolve() / "memory/auto"))
        self.assertTrue((self.root / "memory/auto").is_dir())
        rt = self.root / ".brain/runtime.nosync"
        self.assertTrue(rt.is_dir())
        self.assertEqual(stat.S_IMODE(rt.stat().st_mode), 0o700)
        self.assertEqual(list(rt.iterdir()), [], "an empty runtime still tells doctor no session ran")
        self.assertIn("doctor.py", rep["next"])

    def test_other_keys_kept_and_old_path_replaced(self):
        (self.root / ".claude/settings.local.json").write_text(
            json.dumps({"autoMemoryDirectory": "/old/brain/memory/auto", "env": {"A": "1"}}), encoding="utf-8")
        code, rep = run(self.root)
        self.assertEqual(code, 0, rep)
        cfg = local(self.root)
        self.assertEqual(cfg["env"], {"A": "1"})
        self.assertEqual(cfg["autoMemoryDirectory"], str(self.root.resolve() / "memory/auto"))
        self.assertIn("settings.local.json", " ".join(rep["changed"]))

    def test_second_run_changes_nothing(self):
        run(self.root)
        before = (self.root / ".claude/settings.local.json").read_bytes()
        code, rep = run(self.root)
        self.assertEqual(code, 0)
        self.assertEqual(rep["changed"], [])
        self.assertEqual((self.root / ".claude/settings.local.json").read_bytes(), before)

    def test_empty_placeholder_is_replaced(self):
        # Linux sandbox placeholder (plan 16c): a 0-byte file at the protected path.
        (self.root / ".claude/settings.local.json").write_text("", encoding="utf-8")
        code, rep = run(self.root)
        self.assertEqual(code, 0, rep)
        self.assertIn("autoMemoryDirectory", local(self.root))

    def test_broken_json_is_left_alone(self):
        p = self.root / ".claude/settings.local.json"
        for text in ("{not json", "[1, 2]"):
            with self.subTest(text=text):
                p.write_text(text, encoding="utf-8")
                code, rep = run(self.root)
                self.assertEqual(code, 2)
                self.assertFalse(rep["ok"])
                self.assertIn("by hand", rep["error"])
                self.assertEqual(p.read_text(encoding="utf-8"), text)

    def test_device_node_or_link_is_refused(self):
        # Linux sandbox placeholders (plan 16c) can be device nodes: writing there loses the settings
        # while saying ok. A FIFO stands in for the char device; a link would write elsewhere.
        import os
        p = self.root / ".claude/settings.local.json"
        os.mkfifo(p)
        code, rep = run(self.root)
        self.assertEqual(code, 2, rep)
        self.assertIn("not a regular file", rep["error"])
        p.unlink()
        target = Path(self.tmp.name) / "elsewhere.json"
        target.write_text("{}", encoding="utf-8")
        p.symlink_to(target)
        code, rep = run(self.root)
        self.assertEqual(code, 2, rep)
        self.assertEqual(target.read_text(encoding="utf-8"), "{}")

    def test_not_a_brain_is_refused(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        code, rep = run(other)
        self.assertEqual(code, 2)
        self.assertFalse(rep["ok"])
        self.assertEqual(list(other.iterdir()), [])

    def test_half_a_brain_is_refused(self):
        # mutation-tester: both AGENTS.md and .brain/config.md are needed, not either.
        a = Path(self.tmp.name) / "only_agents"
        a.mkdir()
        (a / "AGENTS.md").write_text("x\n", encoding="utf-8")
        b = Path(self.tmp.name) / "only_config"
        (b / ".brain").mkdir(parents=True)
        (b / ".brain/config.md").write_text("x\n", encoding="utf-8")
        for d in (a, b):
            with self.subTest(folder=d.name):
                before = sorted(p.relative_to(d).as_posix() for p in d.rglob("*"))
                code, rep = run(d)
                self.assertEqual(code, 2)
                self.assertFalse(rep["ok"])
                self.assertEqual(sorted(p.relative_to(d).as_posix() for p in d.rglob("*")), before)

    def test_clone_without_claude_folder_gets_it_created(self):
        (self.root / ".claude").rmdir()
        code, rep = run(self.root)
        self.assertEqual(code, 0, rep)
        self.assertEqual(local(self.root)["autoMemoryDirectory"], str(self.root.resolve() / "memory/auto"))

    def test_report_keeps_non_ascii_path_readable(self):
        root = Path(self.tmp.name) / "café"
        root.mkdir()
        make_brain(root)
        p = subprocess.run([PY, str(ATTACH), "--root", str(root)], capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 0)
        self.assertIn("café".encode("utf-8"), p.stdout)

    def test_tracked_files_untouched(self):
        before = {p.relative_to(self.root).as_posix(): p.read_bytes()
                  for p in self.root.rglob("*") if p.is_file()}
        run(self.root)
        after = {p.relative_to(self.root).as_posix(): p.read_bytes()
                 for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual({k: v for k, v in after.items() if k != ".claude/settings.local.json"}, before)

    def test_default_root_is_the_brain_holding_the_script(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("attach_m", ATTACH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.DEFAULT_ROOT, SRC.resolve())

    def test_attach_function_reused(self):
        # install.py and attach_machine.py share one implementation (one place, no duplicates).
        import importlib.util
        spec = importlib.util.spec_from_file_location("attach_m2", ATTACH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        changed = mod.attach(self.root)
        self.assertTrue(any("settings.local.json" in c for c in changed))
        self.assertEqual(mod.attach(self.root), [])


if __name__ == "__main__":
    unittest.main()
