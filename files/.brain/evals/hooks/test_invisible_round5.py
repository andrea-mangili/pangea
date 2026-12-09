"""Round-5 review R11 (Pangea 0.3.64): the emit filter also removes the invisible characters
brain_move refuses in names (INVISIBLE_RANGES), the braille blank, private-use, surrogate and
unassigned code points. Variation selectors stay only right after a symbol or emoji, where they
choose its look; anywhere else they can carry hidden bytes.

Run from the brain root: python3 -m unittest .brain/evals/hooks/test_invisible_round5.py -v
"""
from __future__ import annotations

import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import LIB  # noqa: E402,F401  (puts _lib on sys.path)

import invisible  # noqa: E402

S = invisible.strip_invisible


class NamedRangesTest(unittest.TestCase):
    def test_brain_move_ranges_and_braille_blank_removed(self):
        for cp in (0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180F, 0x3164, 0xFFA0, 0x2800,
                   0xE0080, 0xE00FF, 0xE0FFF):
            with self.subTest(cp=hex(cp)):
                self.assertEqual(S("a" + chr(cp) + "b"), "ab")

    def test_private_use_removed(self):
        for cp in (0xE000, 0xF8FF, 0xF0000, 0xFFFFD, 0x100000, 0x10FFFD):
            with self.subTest(cp=hex(cp)):
                self.assertEqual(S("a" + chr(cp) + "b"), "ab")

    def test_lone_surrogate_removed(self):
        self.assertEqual(S("a\ud800b"), "ab")

    def test_unassigned_removed(self):
        for cp in (0x0378, 0x2FFFF, 0x10FFFF):
            self.assertEqual(unicodedata.category(chr(cp)), "Cn")
            with self.subTest(cp=hex(cp)):
                self.assertEqual(S("a" + chr(cp) + "b"), "ab")


class VariationSelectorTest(unittest.TestCase):
    def test_selectors_between_letters_removed(self):
        for cp in range(0xFE00, 0xFE10):
            with self.subTest(cp=hex(cp)):
                self.assertEqual(S("a" + chr(cp) + "b"), "ab")

    def test_selector_run_after_a_symbol_keeps_only_presentation(self):
        # a run of selectors after one emoji would still carry bytes: only one FE0E/FE0F survives
        s = "❤" + "".join(chr(c) for c in range(0xFE00, 0xFE10)) + "x"
        out = S(s)
        self.assertEqual(len(out), 3, [hex(ord(c)) for c in out])
        self.assertIn(out[1], "︎️")
        self.assertEqual(S("❤️️️x"), "❤️x")

    def test_emoji_presentation_kept(self):
        for s in ("❤️", "✅️", "☎︎", "🏳️‍🌈", "1️⃣"):
            with self.subTest(s=s):
                self.assertEqual(S(s), s)

    def test_selector_at_start_removed(self):
        self.assertEqual(S("️a"), "a")


class NewEmojiTest(unittest.TestCase):
    def test_unassigned_in_emoji_blocks_survives(self):
        # an emoji newer than this interpreter's Unicode tables reads as Cn: it must not vanish
        for cp in range(0x1F000, 0x1FB00):
            if unicodedata.category(chr(cp)) == "Cn":
                with self.subTest(cp=hex(cp)):
                    self.assertEqual(S("a" + chr(cp) + "b"), "a" + chr(cp) + "b")
                break
        else:
            self.skipTest("no unassigned code point left in U+1F000-1FAFF")

    def test_recent_emoji_survive(self):
        for s in ("🫠", "🪿", "🫎", "🫨", "🐦‍🔥", "🙂‍↔️"):
            with self.subTest(s=s):
                self.assertEqual(S(s), s)


class VisibleTextUntouchedTest(unittest.TestCase):
    def test_scripts_and_symbols_kept(self):
        s = "Perché è così? 中文 Ελληνικά ㄱ 한국어 ॐ ← ⌘ ∑ ♥ ★ ⠁⠃\n\tfine"
        self.assertEqual(S(s), s)


if __name__ == "__main__":
    unittest.main()
