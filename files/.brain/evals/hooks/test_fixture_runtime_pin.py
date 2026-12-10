"""Lint fixtures are hermetic about the runtime folder (2026-12-10).

Requirement: a brain that keeps the older runtime folder name (personal-brain: `paths.runtime` is
`.brain/runtime`) must run the kernel tests exactly as a brain on the default name does. Tests write
runtime state under `.brain/runtime.nosync`; scripts read `paths.runtime` from the config. The fixture
therefore pins `paths.runtime` to the kernel default in its copy of the config, and touches nothing else.
Found when personal-brain could not update to Pangea 0.3.66 (test_model_move_stages failed there only).
"""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_lints import RUNTIME_DEFAULT, Fixture, pin_runtime

CONFIG = ".brain/config.md"


def config_of(root: Path) -> dict:
    text = (root / CONFIG).read_text(encoding="utf-8")
    return json.loads(re.search(r"```json brain-config[ \t]*\n(.*?)\n```", text, re.S).group(1))


def host(paths: dict | None, extra: str = "") -> Path:
    root = Path(tempfile.mkdtemp(prefix="pin runtime "))
    data = {"brain_id": "x", "night": {"mode": "live"}}
    if paths is not None:
        data["paths"] = paths
    (root / ".brain").mkdir()
    (root / CONFIG).write_text("# Config\n\nIntro.\n\n```json brain-config\n" + json.dumps(data, indent=2)
                               + "\n```\n\n## Controls\n" + extra, encoding="utf-8")
    return root


class PinRuntimeTest(unittest.TestCase):
    def tearDown(self):
        for root in getattr(self, "roots", []):
            shutil.rmtree(root, ignore_errors=True)

    def make(self, *a, **k):
        root = host(*a, **k)
        self.roots = getattr(self, "roots", []) + [root]
        return root

    def test_an_older_runtime_name_is_pinned_to_the_default(self):
        root = self.make({"runtime": ".brain/runtime", "wiki": "wiki"})
        pin_runtime(root)
        cfg = config_of(root)
        self.assertEqual(cfg["paths"], {"runtime": RUNTIME_DEFAULT, "wiki": "wiki"})
        self.assertEqual(cfg["night"], {"mode": "live"})  # nothing else changes

    def test_the_default_name_leaves_the_file_byte_for_byte(self):
        root = self.make({"runtime": RUNTIME_DEFAULT}, extra="| a | b |\n")
        before = (root / CONFIG).read_bytes()
        pin_runtime(root)
        self.assertEqual((root / CONFIG).read_bytes(), before)

    def test_text_around_the_block_is_kept(self):
        root = self.make({"runtime": ".brain/runtime"}, extra="| keep | me |\n")
        pin_runtime(root)
        text = (root / CONFIG).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Config\n\nIntro.\n\n```json brain-config\n"))
        self.assertTrue(text.endswith("\n```\n\n## Controls\n| keep | me |\n"))

    def test_no_paths_key_or_no_config_never_raises(self):
        root = self.make(None)
        before = (root / CONFIG).read_bytes()
        pin_runtime(root)
        self.assertEqual((root / CONFIG).read_bytes(), before)
        empty = Path(tempfile.mkdtemp(prefix="pin runtime "))
        self.roots.append(empty)
        pin_runtime(empty)  # no .brain/config.md at all

    def test_the_lint_fixture_uses_the_default_runtime(self):
        f = Fixture()
        try:
            self.assertEqual(config_of(f.root)["paths"]["runtime"], RUNTIME_DEFAULT)
        finally:
            f.cleanup()


class PinRuntimeFormatTest(unittest.TestCase):
    """The rewritten block keeps the file's own formatting: 2-space indent, non-ASCII text unescaped."""

    def test_block_is_rewritten_with_indent_two_and_raw_non_ascii(self):
        root = Path(tempfile.mkdtemp(prefix="pin runtime "))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / ".brain").mkdir()
        (root / CONFIG).write_text(
            '# C\n\n```json brain-config\n{"owner": "Owner è", "paths": {"runtime": ".brain/runtime"}}\n```\n',
            encoding="utf-8")
        pin_runtime(root)
        expected = ('# C\n\n```json brain-config\n{\n  "owner": "Owner è",\n  "paths": {\n'
                    '    "runtime": ".brain/runtime.nosync"\n  }\n}\n```\n')
        self.assertEqual((root / CONFIG).read_text(encoding="utf-8"), expected)

    def test_invalid_json_or_non_dict_leaves_file_and_never_raises(self):
        for body in ("{not json", "[1, 2]"):
            root = Path(tempfile.mkdtemp(prefix="pin runtime "))
            self.addCleanup(shutil.rmtree, root, ignore_errors=True)
            (root / ".brain").mkdir()
            (root / CONFIG).write_text("```json brain-config\n" + body + "\n```\n", encoding="utf-8")
            before = (root / CONFIG).read_bytes()
            pin_runtime(root)
            self.assertEqual((root / CONFIG).read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
