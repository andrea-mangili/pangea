"""Mutation-audit extra tests for the English approval words (approvals.py, Pangea 0.3.70 R4)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SRC / ".claude/hooks/_lib"))
import approvals  # noqa: E402


def approved(p):
    return approvals.classify_approval(p, {})["approved"]


class EnglishApprovalExtra(unittest.TestCase):
    def test_a_mark_glued_to_the_next_word_is_a_file_name_not_a_sentence_end(self):
        """`confirm.py` names a file: no approval. A comma glued to the next word is still a clause end."""
        self.assertFalse(approved("confirm.py"))
        self.assertTrue(approved("go ahead,thanks"))

    def test_only_the_glued_word_is_refused_not_the_whole_clause(self):
        """A file name at the end of the clause does not cancel an approval earlier in the same clause."""
        self.assertTrue(approved("go ahead and run confirm.py"))

    def test_a_word_followed_by_a_quote_or_backtick_is_not_an_instruction(self):
        for p in ("approve' is the word", "approve` is the word", "approve'", "approve`"):
            with self.subTest(prompt=p):
                self.assertFalse(approved(p))

    def test_a_request_with_please_is_refused_whatever_comes_before(self):
        """`please confirm the backup exists` is a request to the agent; a lead word before it changes nothing."""
        self.assertFalse(approved("please confirm the backup exists"))
        self.assertFalse(approved("ok please confirm the backup exists"))


if __name__ == "__main__":
    unittest.main()
