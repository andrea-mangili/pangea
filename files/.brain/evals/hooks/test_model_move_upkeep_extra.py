"""Extra tests for upkeep_scan.model_check / model_items (Pangea plan item 43)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_model_move_stages import UPKEEP, load  # noqa: E402


class UpkeepExtra(unittest.TestCase):
    def setUp(self):
        self.up = load(UPKEEP, "upkeep_extra_under_test")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def script(self, body):
        p = self.root / ".claude/skills/daily-journal/scripts/model_watch.py"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    def emit(self, text):
        self.script("import sys\nprint(" + repr(text) + ")\n")

    def test_script_absent_means_an_older_kit(self):
        self.assertEqual(self.up.model_check(self.root), {})

    def test_good_output_is_returned_with_check_args_and_root(self):
        self.script("import sys, json\n"
                    "print(json.dumps({'ok': True, 'moves': [{'family': 'opus', 'argv': sys.argv[1:]}], 'held': []}))\n")
        out = self.up.model_check(self.root)
        self.assertEqual(out["moves"][0]["argv"], ["check", "--root", str(self.root)])

    def test_unreadable_output_is_none(self):
        self.emit("not json")
        self.assertIsNone(self.up.model_check(self.root))

    def test_not_ok_is_none(self):
        self.emit('{"ok": false, "moves": []}')
        self.assertIsNone(self.up.model_check(self.root))
        self.emit('{"moves": []}')
        self.assertIsNone(self.up.model_check(self.root))
        self.emit('{"ok": "yes", "moves": []}')
        self.assertIsNone(self.up.model_check(self.root))

    def test_moves_must_be_a_list(self):
        self.emit('{"ok": true, "moves": "x"}')
        self.assertIsNone(self.up.model_check(self.root))
        self.emit('{"ok": true}')
        self.assertIsNone(self.up.model_check(self.root))

    def test_output_that_is_not_an_object_is_none(self):
        self.emit('[1, 2]')
        self.assertIsNone(self.up.model_check(self.root))

    def test_moves_with_empty_list(self):
        self.emit('{"ok": true, "moves": []}')
        self.assertEqual(self.up.model_check(self.root)["moves"], [])

    def test_items_carry_the_procedure_and_keep_order(self):
        out = {"moves": [{"family": "a", "due": "model-canary"}, {"family": "b", "due": "model-shadow"},
                         {"family": "c", "due": "model-move"}, "junk", None],
               "held": [{"family": "h"}, "junk"]}
        items = self.up.model_items(out)
        self.assertEqual([i["id"] for i in items], ["model-move", "model-shadow", "model-canary", "model-held"])
        for i in items:
            self.assertIn(".brain/evals/README.md", i["procedure"])
        self.assertIn("golden", items[0]["procedure"])
        self.assertIn("shadow", items[1]["procedure"])
        self.assertIn("canary", items[2]["procedure"])
        self.assertIn("briefing only", items[3]["procedure"])
        self.assertEqual(items[3]["moves"], [{"family": "h"}])
        self.assertEqual(items[0]["moves"], [{"family": "c", "due": "model-move"}])

    def test_held_only_and_missing_keys(self):
        self.assertEqual([i["id"] for i in self.up.model_items({"held": [{"family": "h"}]})], ["model-held"])
        self.assertEqual(self.up.model_items({}), [])
        self.assertEqual(self.up.model_items({"moves": None, "held": None}), [])
        self.assertEqual(self.up.model_items({"held": ["x"]}), [])
        self.assertEqual(self.up.model_items({"moves": [{"due": "other"}]}), [])


if __name__ == "__main__":
    unittest.main()
