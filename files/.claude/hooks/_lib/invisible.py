"""Remove invisible characters from text a hook injects into the model's context.

Why (Pangea 0.3.64, plan item 56 K2, migration 0086): hooks inject text written by others
or by a model (memory, owner rules, other brains' diary entries, lessons). Invisible
characters (zero-width, bidi overrides, Unicode tag characters, C0/C1 controls, the
variation selectors supplement used to smuggle bytes) can carry instructions a reader of
the file never sees. `brain_common.emit` passes every hook output through `clean`.

Also removed (round-5 review R11): the blank-looking letters and marks `brain_move` refuses
in names (INVISIBLE_RANGES: Hangul fillers, combining grapheme joiner, Khmer and Mongolian
invisibles), the braille blank U+2800, private-use, surrogate and unassigned code points.
Unassigned code points inside the emoji blocks U+1F000-U+1FAFF stay: an emoji newer than the
interpreter's Unicode tables reads as unassigned there.

Kept: tab, newline, every visible character, and one text or emoji presentation selector
(U+FE0E, U+FE0F) right after a character that has such a variant (EMOJI_OTHER, a symbol So,
an emoji), where it chooses the look (U+FE0F turns a symbol into its emoji form). Every other
variation selector goes: a run of them between letters can carry hidden bytes. Line and
paragraph separators (U+2028, U+2029) become newlines (round-6 review S7).
Stdlib only.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any

_KEEP = frozenset("\t\n")
# Blank-looking characters that are letters or marks to Unicode; brain_move.py's list plus U+2800.
INVISIBLE_RANGES = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
                    (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0),
                    (0xE0000, 0xE0FFF))
EMOJI_BLOCKS = (0x1F000, 0x1FAFF)
PRESENTATION = frozenset("︎️")  # text, emoji presentation
ZWJ = "‍"
# Round-6 review S7: the characters outside category So that have an emoji variant (Unicode
# emoji-variation-sequences, read from the PyPI `emoji` 2.16 data, 2026-12-08): digits, # and *
# (keycaps), ‼ ⁉ 〽 〰 ℹ, and the math-symbol (Sm) bases ↔ ◻ ◼ ◽ ◾ ⤴ ⤵.
EMOJI_SM = frozenset("↔◻◼◽◾⤴⤵")
EMOJI_OTHER = EMOJI_SM | frozenset("0123456789#*‼⁉〽〰ℹ")
LINE_BREAKS = frozenset("  ")  # line and paragraph separators: shown as a newline


@lru_cache(maxsize=4096)
def _hidden(ch: str) -> bool:
    if ch in _KEEP:
        return False
    cp = ord(ch)
    if any(lo <= cp <= hi for lo, hi in INVISIBLE_RANGES) or 0xE0100 <= cp <= 0xE01EF:
        return True  # named blanks, selectors, tag characters; variation selectors supplement
    cat = unicodedata.category(ch)
    if cat == "Cn":
        return not EMOJI_BLOCKS[0] <= cp <= EMOJI_BLOCKS[1]
    # C0, DEL, C1; format chars (zero-width, bidi, BOM); private use; lone surrogates
    return cat in ("Cc", "Cf", "Co", "Cs")


_ASCII_HIDDEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _in_emoji_blocks(ch: str) -> bool:
    return EMOJI_BLOCKS[0] <= ord(ch) <= EMOJI_BLOCKS[1]


def _emoji_part(ch: str) -> bool:
    """A character a zero-width joiner may glue into one emoji (👨‍👩‍👧, 🏳️‍🌈, 🙂‍↔️): a symbol So,
    an emoji base among the math symbols (↔), a skin tone, U+FE0F or an emoji-block character;
    not any math symbol (round-6 review S7: ∑‍∑ carried a bit)."""
    return (unicodedata.category(ch) == "So" or ch in EMOJI_SM or ch == "️"
            or 0x1F3FB <= ord(ch) <= 0x1F3FF or _in_emoji_blocks(ch))


def _takes_presentation(ch: str) -> bool:
    """A character a presentation selector may follow: one with an emoji or text variant, i.e. a
    symbol So, an emoji-block character or EMOJI_OTHER (❤️, ‼️, 1️⃣); not any punctuation or digit."""
    return unicodedata.category(ch) == "So" or ch in EMOJI_OTHER or _in_emoji_blocks(ch)


def strip_invisible(text: Any) -> Any:
    """`text` without invisible characters; anything that is not a string comes back unchanged.
    Exceptions: a zero-width joiner between two emoji parts stays, so joined emoji keep their
    look (code-reviewer 2026-12-07), and one presentation selector stays right after a symbol,
    punctuation or digit. Zero-width non-joiners and tag characters always go (subdivision flags
    fall back to a plain black flag): kept between letters they would reopen the channel."""
    if not isinstance(text, str):
        return text
    if text.isascii() and not _ASCII_HIDDEN.search(text):
        return text  # fast path: ASCII without controls holds nothing to remove
    out = []
    for i, ch in enumerate(text):
        if ch == ZWJ:
            if out and i + 1 < len(text) and _emoji_part(out[-1]) and _emoji_part(text[i + 1]):
                out.append(ch)
        elif ch in PRESENTATION:
            if out and out[-1] not in PRESENTATION and out[-1] != ZWJ and _takes_presentation(out[-1]):
                out.append(ch)
        elif ch in LINE_BREAKS:
            out.append("\n")
        elif not _hidden(ch):
            out.append(ch)
    return "".join(out)


def clean(obj: Any) -> Any:
    """A copy of `obj` with every string cleaned, dictionary keys included; the input is not changed."""
    if isinstance(obj, str):
        return strip_invisible(obj)
    if isinstance(obj, dict):
        return {clean(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return obj
