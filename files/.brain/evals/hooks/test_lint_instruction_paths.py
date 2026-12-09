"""Tests for K1 (Pangea 0.3.64, plan item 56, migration 0086): brain_lint warns when a path or
script named in an always-loaded instruction file no longer exists (instruction drift).

Why: CLAUDE.md, AGENTS.md and the memory files load into every session; a path there that
was moved or deleted sends the model to a file that is not there (the news digest 06/12, mex).
A warning only: an error would block every push.

Run from the brain root:
    python3 -B -m unittest discover -s .brain/evals/hooks -p test_lint_instruction_paths.py -v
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
sys.path.insert(0, str(Path(__file__).resolve().parent))

import brain_lint  # noqa: E402


class PathsCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="k1 ")).resolve()
        for rel in ("CLAUDE.md", "AGENTS.md", "memory/MEMORY.md", "memory/working.md"):
            self.w(rel, "# x\n")
        self.w(".claude/skills/demo/scripts/run_demo.py", "")
        self.w(".brain/config.md", "")
        (self.root / "wiki" / "topics").mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def w(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def findings(self):
        return brain_lint.instruction_path_findings(self.root)

    def flagged(self):
        """The backticked tokens the lint flagged, read back from its messages."""
        return [f.split("`")[1] for f in self.findings()]


class TestMissingPaths(PathsCase):
    def test_existing_paths_are_quiet(self):
        self.w("CLAUDE.md", "Run `.claude/skills/demo/scripts/run_demo.py`, see `.brain/config.md` "
                            "and `wiki/topics/`.\n")
        self.assertEqual(self.findings(), [])

    def test_missing_path_is_flagged_with_file_and_token(self):
        self.w("AGENTS.md", "Policy in `.brain/gone.md`.\n")
        out = self.findings()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("AGENTS.md: "), out)
        self.assertIn("`.brain/gone.md`", out[0])

    def test_every_always_loaded_file_is_read(self):
        for rel in ("CLAUDE.md", "AGENTS.md", "memory/MEMORY.md", "memory/working.md"):
            self.w(rel, f"see `.brain/missing-{rel.replace('/', '-')}`\n")
        files = sorted(f.split(":")[0] for f in self.findings())
        self.assertEqual(files, ["AGENTS.md", "CLAUDE.md", "memory/MEMORY.md", "memory/working.md"])

    def test_imported_file_is_read_too(self):
        self.w("CLAUDE.md", "@local-rules.md\n")
        self.w("local-rules.md", "Use `scripts/nowhere.sh`.\n")
        out = self.findings()
        self.assertEqual(len(out), 1, out)
        self.assertTrue(out[0].startswith("local-rules.md: "), out)

    def test_missing_directory_is_flagged(self):
        self.w("CLAUDE.md", "Folder `wiki/old-topic/`.\n")
        self.assertEqual(self.flagged(), ["wiki/old-topic/"])

    def test_missing_bare_script_is_flagged_existing_one_is_not(self):
        self.w("CLAUDE.md", "Run `run_demo.py`, then `vanished_tool.py`.\n")
        self.assertEqual(self.flagged(), ["vanished_tool.py"])

    def test_partial_path_resolves_against_the_tree(self):
        self.w("CLAUDE.md", "See `scripts/run_demo.py` and `scripts/run_gone.py`.\n")
        self.assertEqual(self.flagged(), ["scripts/run_gone.py"])

    def test_extensionless_path_under_an_existing_folder_is_checked(self):
        self.w("CLAUDE.md", "See `wiki/topics` and `wiki/gone-topic`.\n")
        self.assertEqual(self.flagged(), ["wiki/gone-topic"])

    def test_line_suffix_is_ignored(self):
        self.w("CLAUDE.md", "At `.brain/config.md:12`.\n")
        self.assertEqual(self.findings(), [])

    def test_anchor_and_symbol_suffixes_are_ignored(self):
        self.w("CLAUDE.md", "`.brain/config.md#timezone`, `run_demo.py:main`, `run_demo.py::Demo`, "
                            "`.brain/config.md:12-20`, `.brain/config.md:12:3`.\n")
        self.assertEqual(self.findings(), [])

    def test_vendor_slug_is_skipped_even_when_a_nested_folder_has_its_name(self):
        (self.root / "raw" / "openai").mkdir(parents=True)
        self.w("CLAUDE.md", "Models `openai/codex` and `anthropic/claude-model`; repo `vercel/next.js`.\n")
        self.assertEqual(self.findings(), [])

    def test_deeper_path_under_a_missing_top_folder_is_flagged(self):
        self.w("CLAUDE.md", "See `oldfolder/sub/notes.md`.\n")
        self.assertEqual(self.flagged(), ["oldfolder/sub/notes.md"])

    def test_git_ignored_local_path_passes(self):
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.w(".gitignore", "memory/auto/\n")
        self.w("CLAUDE.md", "Auto memory in `memory/auto/`; gone: `memory/old/`.\n")
        self.assertEqual(self.flagged(), ["memory/old/"])

    def test_one_finding_per_token_per_file(self):
        self.w("CLAUDE.md", "`.brain/b.md` and again `.brain/b.md`.\n")
        self.assertEqual(len(self.findings()), 1)


class TestNotPaths(PathsCase):
    """Tokens that are not repository paths are never flagged."""

    def test_skipped_tokens(self):
        tokens = [
            "journal/YYYY/MM/YYYY-MM-DD.md",       # date placeholder
            "insights/<id>.md",                      # angle placeholder
            "cs-<project>-YYYYMMDD-HHMMSS.md",
            ".brain/migrations/0NNN-x.md",           # NNN placeholder
            ".claude/skills/*/SKILL.md",             # glob
            "https://example.com/a/b.md",            # URL
            "~/.claude/settings.json",               # home path: machine-specific
            "/usr/local/bin/python3",                # absolute path
            "$CLAUDE_PROJECT_DIR/x.py",              # variable
            "brain_push.py run --only <path>",       # command with spaces
            ".brain/runtime.nosync/diary/on",        # runtime state, appears on demand
            ".claude/settings.local.json",           # local file, not in every install
            "git.push_on_close",                     # config key
            "--only",                                # flag
            "a/b…",                                  # elided
            "pref-x",                                # plain word
            "some-owner/some-repo",             # GitHub owner/repo: first part is no folder here
            "anthropic/claude-model",                # vendor/model id
        ]
        self.w("CLAUDE.md", "".join(f"- `{t}`\n" for t in tokens))
        self.assertEqual(self.findings(), [])

    def test_unreadable_or_missing_files_do_not_crash(self):
        (self.root / "memory" / "working.md").unlink()
        self.w("AGENTS.md", "`.brain/gone.md`\n")
        self.assertEqual(len(self.findings()), 1)


class TestWiring(unittest.TestCase):
    def test_check_reports_drift_as_warning_not_error(self):
        from test_lints import Fixture
        f = Fixture()
        try:
            f.w("CLAUDE.md", (f.root / "CLAUDE.md").read_text(encoding="utf-8")
                + "\nSee `.brain/k1-probe-missing.md`.\n")
            import datetime as dt
            errors, warnings = brain_lint.check(f.root, False, dt.date(2026, 9, 26))
            self.assertTrue(any("`.brain/k1-probe-missing.md`" in w for w in warnings), warnings)
            self.assertFalse(any("k1-probe-missing" in e for e in errors), errors)
        finally:
            f.cleanup()


if __name__ == "__main__":
    unittest.main()
