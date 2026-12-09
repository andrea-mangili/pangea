"""Extra mutation-derived tests for invisible.py and brain_common.emit."""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import LIB  # noqa: E402,F401  (puts _lib on sys.path)

import brain_common  # noqa: E402
import invisible  # noqa: E402


class RangeEdgesTest(unittest.TestCase):
    def test_tag_block_first_and_last_removed(self):
        for cp in (0xE0000, 0xE0001, 0xE007F):
            with self.subTest(cp=hex(cp)):
                self.assertEqual(invisible.strip_invisible("a" + chr(cp) + "b"), "ab")

    def test_variation_supplement_edges_removed(self):
        for cp in (0xE0100, 0xE01EF):
            with self.subTest(cp=hex(cp)):
                self.assertEqual(invisible.strip_invisible("a" + chr(cp) + "b"), "ab")

    def test_unassigned_code_points_beyond_the_ranges_are_removed(self):
        # Round-5 review R11: U+E0080-E00FF and other unassigned code points go too.
        for cp in (0xE0080, 0xE00FF, 0xE01F0):
            with self.subTest(cp=hex(cp)):
                self.assertEqual(invisible.strip_invisible("a" + chr(cp) + "b"), "ab")

    def test_ordinary_variation_selectors_removed_between_letters(self):
        # Round-5 review R11: a run of U+FE00-FE0F between letters can carry bytes.
        s = "x" + "".join(chr(c) for c in range(0xFE00, 0xFE10)) + "y"
        self.assertEqual(invisible.strip_invisible(s), "xy")

    def test_tabs_newlines_kept_in_non_ascii_text(self):
        self.assertEqual(invisible.strip_invisible("è\t\n"), "è\t\n")

    def test_tuple_becomes_list(self):
        self.assertEqual(invisible.clean(("a​", ("b",))), ["a", ["b"]])


class EmitTest(unittest.TestCase):
    def test_emit_keeps_non_ascii_raw(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            brain_common.emit({"k": "è 中"})
        self.assertIn("è 中", buf.getvalue())
        self.assertEqual(json.loads(buf.getvalue()), {"k": "è 中"})


if __name__ == "__main__":
    unittest.main()
