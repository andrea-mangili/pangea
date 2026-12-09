"""Secret patterns: real key shapes match, hyphenated slugs that contain `sk-` do not.

personal-brain diary 2026-11-23 (raw_add ids ending -sk-v1 trip brain_lint): a raw source
id slug such as `...-2026-11-23-sk-v1-...` is a word inside a hyphenated name, not
a key. Synthetic values only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".claude" / "hooks" / "_lib"))

from secret_patterns import scan_secrets  # noqa: E402

BODY = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"  # 36 synthetic chars


class SkStyleKeyTest(unittest.TestCase):
    def test_key_alone_matches(self):
        self.assertEqual(scan_secrets("sk-" + BODY), "sk-style-key")

    def test_project_key_matches(self):
        self.assertEqual(scan_secrets("sk-" + "proj-" + BODY), "sk-style-key")

    def test_key_after_assignment_quote_or_space_matches(self):
        for prefix in ("OPENAI=", "key: ", '"', "'", "Bearer ", "(", "\n"):
            with self.subTest(prefix=prefix):
                self.assertEqual(scan_secrets(prefix + "sk-" + BODY), "sk-style-key")

    def test_slug_word_after_hyphen_does_not_match(self):
        slug = "src-20261123-user-declaration-2026-11-23-sk-v1-" + "decl-20261123-almanac-answers-x"
        self.assertIsNone(scan_secrets(slug))
        self.assertIsNone(scan_secrets("id: " + slug))
        self.assertIsNone(scan_secrets("raw/x/" + slug + "/SOURCE.meta.md"))

    def test_removed_diff_line_still_matches(self):
        # observations.py redacts with these patterns: a `git diff` removed line must stay redacted
        for text in ("-sk-" + BODY, "context\n-sk-" + BODY, " -sk-" + BODY):
            with self.subTest(text=text[:12]):
                self.assertEqual(scan_secrets(text), "sk-style-key")

    def test_exactly_32_chars_matches(self):
        self.assertEqual(scan_secrets("sk-" + BODY[:32]), "sk-style-key")

    def test_word_char_before_prefix_does_not_match(self):
        for prefix in ("x", "_", "9"):
            with self.subTest(prefix=prefix):
                self.assertIsNone(scan_secrets(prefix + "sk-" + BODY))

    def test_short_body_does_not_match(self):
        self.assertIsNone(scan_secrets("sk-" + BODY[:31]))

    def test_anthropic_key_still_named_first(self):
        self.assertEqual(scan_secrets("sk-" + "ant-" + BODY), "anthropic-key")


if __name__ == "__main__":
    unittest.main()
