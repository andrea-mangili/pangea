"""Extra prompt-audit scan cases from the rb-133 requirement (mutation-tester overlay)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_upkeep_scan as T  # noqa: E402


class TestPromptAuditScanExtra(unittest.TestCase):
    def setUp(self):
        self.b = T.ScanBrain()
        self.b.stubs()

    def tearDown(self):
        self.b.cleanup()

    def set_runtime(self, runtime):
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        start = t.index("\n", t.index("```json")) + 1
        end = t.index("```", start)
        cfg = json.loads(t[start:end])
        if runtime is None:
            cfg.pop("paths", None)
        else:
            cfg.setdefault("paths", {})["runtime"] = runtime
        c.write_text(t[:start] + json.dumps(cfg, indent=2) + "\n" + t[end:], encoding="utf-8")

    def due(self):
        return {d["id"]: d for d in self.b.scan("2026-11-23")["due"]}

    def test_reports_follow_a_configured_runtime_folder_sorted(self):
        self.set_runtime(".brain/other-runtime")
        night = self.b.root / ".brain" / "other-runtime" / "night"
        night.mkdir(parents=True)
        (night / "prompt-audit-2026-11-22.md").write_text("b\n", encoding="utf-8")
        (night / "prompt-audit-2026-11-15.md").write_text("a\n", encoding="utf-8")
        (night / "notes.md").write_text("x\n", encoding="utf-8")
        # a default-folder report must NOT be picked up when the runtime is configured elsewhere
        dflt = self.b.root / ".brain" / "runtime.nosync" / "night"
        dflt.mkdir(parents=True)
        (dflt / "prompt-audit-2026-11-01.md").write_text("z\n", encoding="utf-8")
        item = self.due()["prompt-audit"]
        self.assertEqual(item["reports"], [".brain/other-runtime/night/prompt-audit-2026-11-15.md",
                                           ".brain/other-runtime/night/prompt-audit-2026-11-22.md"])

    def test_default_runtime_when_paths_missing(self):
        self.set_runtime(None)
        night = self.b.root / ".brain" / "runtime.nosync" / "night"
        night.mkdir(parents=True)
        (night / "prompt-audit-2026-11-22.md").write_text("a\n", encoding="utf-8")
        self.assertEqual(self.due()["prompt-audit"]["reports"],
                         [".brain/runtime.nosync/night/prompt-audit-2026-11-22.md"])

    def test_no_item_without_matching_files_and_no_folder_created(self):
        self.set_runtime(".brain/other-runtime")
        self.assertNotIn("prompt-audit", self.due())
        self.assertFalse((self.b.root / ".brain" / "other-runtime").exists())


if __name__ == "__main__":
    unittest.main()
