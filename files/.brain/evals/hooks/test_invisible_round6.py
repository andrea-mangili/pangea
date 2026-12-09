"""Round-6 review S7 (Pangea 0.3.64): the emit filter's last small channels.

- A presentation selector (U+FE0E, U+FE0F) stays only after a character that has an emoji or text
  variant (a symbol So, an emoji-block character, or one of the non-So bases: digits, # *, ‼ ⁉ 〽 〰
  ℹ ↔ ◻ ◼ ◽ ◾ ⤴ ⤵), not after any punctuation or digit-like character.
- A zero-width joiner joins emoji parts only: math symbols (Sm) other than the emoji bases no longer.
- U+2028 and U+2029 (line and paragraph separators) become plain newlines.

Run from the brain root: python3 -m unittest .brain/evals/hooks/test_invisible_round6.py -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_hooks import LIB  # noqa: E402,F401  (puts _lib on sys.path)

import invisible  # noqa: E402

S = invisible.strip_invisible
VS15, VS16, ZWJ = "︎", "️", "‍"


class PresentationTest(unittest.TestCase):
    def test_selector_after_plain_punctuation_or_math_goes(self):
        for base in ("!", ".", ",", "?", "+", "=", "(", "∑", "¿", "٣"):
            for sel in (VS15, VS16):
                with self.subTest(base=base, sel=hex(ord(sel))):
                    self.assertEqual(S(base + sel + "x"), base + "x")

    def test_selector_after_an_emoji_base_stays(self):
        for s in ("‼️", "⁉️", "1️⃣", "#️⃣", "*️⃣", "↔️", "ℹ️", "〰️", "〽️", "◻️", "⤴️",
                  "❤️", "✅️", "☎︎", "🏳️‍🌈"):
            with self.subTest(s=s):
                self.assertEqual(S(s), s)


class JoinerTest(unittest.TestCase):
    def test_joiner_between_math_symbols_goes(self):
        for a, b in (("∑", "∑"), ("+", "+"), ("∀", "∃"), ("≠", "≈")):
            with self.subTest(a=a, b=b):
                self.assertEqual(S(a + ZWJ + b), a + b)

    def test_joined_emoji_stay(self):
        for s in ("👨‍👩‍👧", "🏳️‍🌈", "👍🏽‍🔥", "🙂‍↔️", "🐦‍🔥", "❤️‍🔥"):
            with self.subTest(s=s):
                self.assertEqual(S(s), s)


class SeparatorTest(unittest.TestCase):
    def test_line_and_paragraph_separators_become_newlines(self):
        self.assertEqual(S("a b"), "a\nb")
        self.assertEqual(S("a b"), "a\nb")
        self.assertEqual(invisible.clean({"k ": ["x y"]}), {"k\n": ["x\ny"]})


if __name__ == "__main__":
    unittest.main()
