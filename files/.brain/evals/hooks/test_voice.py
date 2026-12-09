"""Tests for the voice skill's scripts (Pangea plan item 29, G12).

Why: a voice file quotes the owner's own writing; its excerpts must carry no
email, phone number, link or handle (personal_data.py), and the LinkedIn export
reader must give only the owner's posts with text, newest first.

Run from the brain root:
    python3 .brain/evals/hooks/test_voice.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
SCRIPTS = SRC / ".claude/skills/voice/scripts"
PY = sys.executable


class VoiceScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="voice-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_it(self, script, *args):
        p = subprocess.run([PY, "-B", str(SCRIPTS / script), *args], capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def test_personal_data_flags_each_kind_and_skips_front_matter(self):
        f = self.tmp / "voice.md"
        f.write_text("---\nchannel: email\nsource: me@example.com\n---\n# Voice\n"
                     "Write to someone@example.it today.\n"
                     "Call +39 333 123 4567 after lunch.\n"
                     "See https://example.org/page for more.\n"
                     "Thanks @reviewer_b for the review.\n"
                     "A clean line, with 2026-11-24 and 3 of 5.\n", encoding="utf-8")
        rc, out = self.run_it("personal_data.py", str(f))
        self.assertEqual(rc, 1, out)
        for n, kind in ((6, "email"), (7, "phone"), (8, "link"), (9, "handle")):
            self.assertIn(f"{f}:{n}  {kind}", out)
        self.assertNotIn(":3  ", out)   # front matter
        self.assertNotIn(":10  ", out)  # dates and counts are not phones
        self.assertNotIn(":6  handle", out)  # the email already names it

    def test_personal_data_clean_and_unreadable(self):
        f = self.tmp / "clean.md"
        f.write_text("# Voice\n\n## How I open\n- With the result (5 of 6)\n", encoding="utf-8")
        self.assertEqual(self.run_it("personal_data.py", str(f))[0], 0)
        self.assertEqual(self.run_it("personal_data.py", str(self.tmp / "missing.md"))[0], 2)

    def test_linkedin_posts_newest_first_text_only(self):
        f = self.tmp / "Shares.csv"
        f.write_text('﻿Date,ShareLink,ShareCommentary,SharedUrl\n'
                     '2026-10-01 09:00:00,x,"Older post, with a comma",\n'
                     '2026-11-20 10:00:00,y,"Newer ""quoted"" post",\n'
                     '2026-11-21 10:00:00,z,,https://example.org\n', encoding="utf-8")
        rc, out = self.run_it("linkedin_posts.py", str(f), "-n", "5")
        self.assertEqual(rc, 0, out)
        self.assertLess(out.index("## 2026-11-20"), out.index("## 2026-10-01"))
        self.assertIn('Newer "quoted" post', out)
        self.assertNotIn("2026-11-21", out)
        self.assertIn("2 posts", out)
        rc, out = self.run_it("linkedin_posts.py", str(f), "-n", "1")
        self.assertNotIn("2026-10-01", out)

    def test_linkedin_posts_refuses_another_csv(self):
        f = self.tmp / "other.csv"
        f.write_text("a,b\n1,2\n", encoding="utf-8")
        rc, out = self.run_it("linkedin_posts.py", str(f))
        self.assertEqual(rc, 2, out)
        self.assertIn("not a LinkedIn Shares.csv", out)


if __name__ == "__main__":
    unittest.main()
