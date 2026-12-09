"""The guard's PROTECTION_FILES covers every skill script that runs outside the Bash sandbox.

Why: code-reviewer 2026-11-24 (Pangea plan item 29 G3) found drift_lint.py, brain_move.py and
other scripts run by sandbox.excludedCommands, or imported by one, missing from
memory-write-guard.py's PROTECTION_FILES, so an edit to them was classed governance, not
protection. This test derives the set from .claude/settings.json and the scripts' imports, so a
new excluded script or import fails here until the list names it.

Run from the brain root:
    python3 .brain/evals/hooks/test_guard_protection_list.py
"""
from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / ".claude/skills"
GUARD = ROOT / ".claude/hooks/memory-write-guard.py"


def protection_files() -> set[str]:
    tree = ast.parse(GUARD.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "PROTECTION_FILES" for t in node.targets):
            return set(ast.literal_eval(node.value))
    raise AssertionError("PROTECTION_FILES not found")


CMD_RE = re.compile(r"python3(?:\s+-\S+)*\s+(\.claude/skills/\S+?\.py)\b")
PY_NAME_RE = re.compile(r"(?:^|/)([\w-]+)\.py$")


def excluded_skill_scripts() -> list[Path]:
    """Skill scripts in sandbox.excludedCommands of settings.json and settings.local.json."""
    out = []
    for name in ("settings.json", "settings.local.json"):
        f = ROOT / ".claude" / name
        if not f.is_file():
            continue
        s = json.loads(f.read_text(encoding="utf-8"))
        for cmd in s.get("sandbox", {}).get("excludedCommands", []):
            m = CMD_RE.match(cmd)
            if m:
                out.append(ROOT / m.group(1))
    return out


def reachable(starts: list[Path]) -> set[Path]:
    script_dirs = sorted({p.parent for p in SKILLS.glob("*/scripts/*.py")})
    seen, todo = set(), list(starts)
    while todo:
        f = todo.pop()
        if f in seen or not f.is_file():
            continue
        seen.add(f)
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = ([a.name for a in n.names] if isinstance(n, ast.Import)
                     else [n.module] if isinstance(n, ast.ImportFrom) and n.module and not n.level else [])
            # code loaded by path (importlib.util.spec_from_file_location(..., ".../wiki_lint.py"))
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                m = PY_NAME_RE.search(n.value)
                if m:
                    names.append(m.group(1))
            for name in names:
                for d in [f.parent, *script_dirs]:
                    c = d / f"{name.split('.')[0]}.py"
                    if c.is_file():
                        todo.append(c)
                        break
    return seen


class TestGuardProtectionList(unittest.TestCase):
    def test_every_unsandboxed_skill_script_is_protected(self):
        starts = excluded_skill_scripts()
        self.assertTrue(starts, "no python3 .claude/skills/... in sandbox.excludedCommands")
        needed = {p.relative_to(ROOT).as_posix() for p in reachable(starts)}
        missing = sorted(needed - protection_files())
        self.assertEqual(missing, [], "add these to PROTECTION_FILES in memory-write-guard.py")

    def test_excluded_scripts_exist(self):
        """An excluded path with no file is a hole: a file written there later runs unsandboxed."""
        for p in excluded_skill_scripts():
            self.assertTrue(p.is_file(), p.relative_to(ROOT).as_posix())

    def test_listed_scripts_exist_where_their_skill_ships(self):
        """Kit brains lack master-only skills (mac-security): their entries are inert there."""
        for rel in protection_files():
            if rel.startswith(".claude/skills/") and (ROOT / "/".join(rel.split("/")[:3])).is_dir():
                self.assertTrue((ROOT / rel).is_file(), rel)

    def test_dynamic_loads_are_followed(self):
        """reorganise.py loads brain_move and wiki_lint by path: both must be reached."""
        found = {p.name for p in reachable([SKILLS / "brain-lint/scripts/reorganise.py"])}
        if (SKILLS / "brain-lint/scripts/reorganise.py").is_file():
            self.assertTrue({"brain_move.py", "wiki_lint.py"} <= found, found)


if __name__ == "__main__":
    unittest.main()
