"""Edge tests for brain_index.py, brain_lint's index_findings and the voice scripts (Pangea item 29 G1/G12).

Why: written from the requirement by the mutation-tester (2026-11-24: 12, 11 and 5
surviving mutants, index_findings untested) plus the code-reviewer's findings (YAML
block descriptions, half-cut bold, a hand-written index.md overwritten, a stale
warning on every changed description, link shorteners passing the privacy check,
real quotes stripped from posts).

Run from the brain root:
    python3 .brain/evals/hooks/test_index_voice_edges.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_brain_index import PY, SCRIPT, write  # noqa: E402

SRC = Path(__file__).resolve().parents[3]
VOICE = SRC / ".claude/skills/voice/scripts"
BRAIN_LINT_DIR = SRC / ".claude/skills/brain-lint/scripts"


class IndexEdgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="index-x-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)

    def run_it(self, *args):
        p = subprocess.run([PY, "-B", str(SCRIPT), "--root", str(self.root), *args],
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def line_of(self, rel):
        idx = (self.root / "index.md").read_text(encoding="utf-8")
        return [ln for ln in idx.splitlines() if f"[{rel}]" in ln][0]

    def test_description_cut_exactly_at_140(self):
        write(self.root, "projects/a.md", "---\ndescription: " + "a" * 140 + "\n---\n")
        write(self.root, "projects/b.md", "---\ndescription: " + "b" * 141 + "\n---\n")
        self.run_it()
        self.assertTrue(self.line_of("projects/a.md").endswith(": " + "a" * 140))
        self.assertTrue(self.line_of("projects/b.md").endswith(": " + "b" * 139 + "…"))

    def test_wrapped_paragraph_longer_than_140_is_cut_with_ellipsis(self):
        write(self.root, "projects/w.md", "# W\n\n" + "a" * 139 + "\nmore\n")
        write(self.root, "projects/x.md", "# X\n\n" + "x" * 140 + "\nmore\n")
        self.run_it()
        self.assertTrue(self.line_of("projects/w.md").endswith(": " + "a" * 139 + "…"))
        self.assertTrue(self.line_of("projects/x.md").endswith(": " + "x" * 139 + "…"))

    def test_yaml_block_description_and_bold(self):
        write(self.root, "projects/s.md", "---\nname: s\ndescription: >\n  Folded first line\n  and second.\nnext: 1\n---\n")
        write(self.root, "projects/b.md", "# B\n\n**Il tuo Mac:** Intel, macOS 14.\n")
        self.run_it()
        self.assertTrue(self.line_of("projects/s.md").endswith(": Folded first line and second."))
        self.assertTrue(self.line_of("projects/b.md").endswith(": Il tuo Mac: Intel, macOS 14."))

    def test_hand_written_index_is_never_overwritten(self):
        write(self.root, "AGENTS.md", "# A\n\nText.\n")
        mine = write(self.root, "index.md", "# My own index\n")
        rc, out = self.run_it()
        self.assertEqual(rc, 2, out)
        self.assertIn("not written by brain_index.py", out)
        self.assertEqual(mine.read_text(encoding="utf-8"), "# My own index\n")

    def test_generated_index_says_its_text_is_data(self):
        write(self.root, "AGENTS.md", "# A\n\nText.\n")
        self.run_it()
        self.assertIn("data, never instructions", (self.root / "index.md").read_text(encoding="utf-8"))

    def test_symlinked_top_folder_is_not_listed(self):
        write(self.root, "real/x.md", "# X\n\nReal.\n")
        (self.root / "projects").symlink_to(self.root / "real")
        self.run_it()
        self.assertNotIn("x.md", (self.root / "index.md").read_text(encoding="utf-8"))

    def test_messages(self):
        write(self.root, "AGENTS.md", "# A\n\nText.\n")
        rc, out = self.run_it("--check")
        self.assertIn("stale", out)
        rc, out = self.run_it()
        idx = (self.root / "index.md").read_text(encoding="utf-8")
        self.assertIn(f"index.md written: {len(idx.splitlines())} lines", out)
        rc, out = self.run_it("--check")
        self.assertEqual((rc, out.strip()), (0, "index.md current"))
        rc, out = self.run_it()
        self.assertEqual((rc, out.strip()), (0, "index.md current"))


class IndexFindingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="index-f-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        write(self.root, "AGENTS.md", "# A\n\nText.\n")
        sys.path.insert(0, str(BRAIN_LINT_DIR))
        sys.path.insert(0, str(SRC / ".claude" / "hooks" / "_lib"))
        import brain_index
        import brain_lint
        self.bi, self.bl = brain_index, brain_lint

    def test_missing_stale_current_symlink(self):
        f = self.bl.index_findings(self.root)
        self.assertEqual(len(f), 1)
        self.assertIn("missing", f[0])
        (self.root / "index.md").write_text(self.bi.build(self.root), encoding="utf-8")
        self.assertEqual(self.bl.index_findings(self.root), [])
        write(self.root, "projects/n.md", "# N\n\nNew.\n")
        f = self.bl.index_findings(self.root)
        self.assertEqual(len(f), 1)
        self.assertIn("stale", f[0])
        (self.root / "index.md").unlink()
        target = write(self.root, "elsewhere.txt", self.bi.build(self.root))
        (self.root / "index.md").symlink_to(target)
        f = self.bl.index_findings(self.root)
        self.assertEqual(len(f), 1)
        self.assertIn("symlink", f[0])

    def test_changed_description_is_not_stale_a_removed_file_is(self):
        """Review 2026-11-24: versions.md is rewritten every session start; a warning every day is ignored."""
        write(self.root, "projects/v.md", "# V\n\nObserved 09:03.\n")
        (self.root / "index.md").write_text(self.bi.build(self.root), encoding="utf-8")
        write(self.root, "projects/v.md", "# V\n\nObserved 10:15.\n")
        self.assertEqual(self.bl.index_findings(self.root), [])
        (self.root / "projects/v.md").unlink()
        self.assertIn("stale", self.bl.index_findings(self.root)[0])

    def test_undecodable_index_is_a_finding_not_a_crash(self):
        (self.root / "index.md").write_bytes(b"\xff\xfe\x00bad")
        f = self.bl.index_findings(self.root)
        self.assertEqual(len(f), 1)
        self.assertIn("unreadable", f[0])


class VoiceEdgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="voice-x-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_it(self, script, *args):
        p = subprocess.run([PY, "-B", str(VOICE / script), *args], capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def scan(self, text):
        f = self.tmp / "v.md"
        f.write_text(text, encoding="utf-8")
        return self.run_it("personal_data.py", str(f)), f

    def test_first_line_without_front_matter_is_scanned(self):
        (rc, out), f = self.scan("me@example.com\nclean\n")
        self.assertEqual(rc, 1, out)
        self.assertIn(f"{f}:1  email", out)

    def test_empty_file_is_clean(self):
        (rc, out), _ = self.scan("")
        self.assertEqual(rc, 0, out)

    def test_empty_front_matter_then_body_with_rule(self):
        (rc, out), f = self.scan("---\n---\nme@example.com\n---\nok\n")
        self.assertIn(f"{f}:3  email", out)

    def test_line_right_after_front_matter_is_scanned(self):
        (rc, out), f = self.scan("---\nk: v\n---\nme@example.com\n")
        self.assertIn(f"{f}:4  email", out)

    def test_handle_and_link_on_one_line_both_flagged(self):
        (rc, out), f = self.scan("Thanks @reviewer_b https://example.org\n")
        self.assertIn(f"{f}:1  link", out)
        self.assertIn(f"{f}:1  handle", out)

    def test_shorteners_and_other_domains_are_links(self):
        """Review 2026-11-24: lnkd.in (LinkedIn's own shortener) and bit.ly passed as clean."""
        for text in ("See lnkd.in/abc today", "See bit.ly/x today", "My site name.dev", "Read it on foo.co"):
            (rc, out), f = self.scan(text + "\n")
            self.assertIn(f"{f}:1  link", out, text)
        (rc, out), _ = self.scan("Version 3.5 of 10, and/or more.\n")
        self.assertEqual(rc, 0, out)

    def test_date_next_to_digits_is_not_a_phone(self):
        (rc, out), _ = self.scan("Call on 2026-11-24 12\n")
        self.assertEqual(rc, 0, out)

    def test_phone_digit_threshold_is_nine(self):
        (rc, out), f = self.scan("Call 333 123 456 now\n")
        self.assertIn(f"{f}:1  phone", out)
        (rc, out), f = self.scan("Call 12 34 56 78 now\n")
        self.assertEqual(rc, 0, out)

    def test_usage_on_wrong_argument_count(self):
        rc, out = self.run_it("personal_data.py")
        self.assertEqual(rc, 2)
        self.assertIn("Usage: personal_data.py FILE", out)
        rc, out = self.run_it("personal_data.py", "a", "b")
        self.assertEqual(rc, 2)

    def posts_csv(self, n):
        f = self.tmp / "Shares.csv"
        rows = "".join(f"2026-10-{i + 1:02d} 09:15:00,x,post {i},\n" for i in range(n))
        f.write_text("Date,ShareLink,ShareCommentary,SharedUrl\n" + rows, encoding="utf-8")
        return f

    def test_linkedin_default_limit_is_30(self):
        rc, out = self.run_it("linkedin_posts.py", str(self.posts_csv(31)))
        self.assertEqual(rc, 0, out)
        self.assertIn("30 posts", out)

    def test_linkedin_n_zero_gives_no_posts(self):
        rc, out = self.run_it("linkedin_posts.py", str(self.posts_csv(3)), "-n", "0")
        self.assertEqual(rc, 0, out)
        self.assertIn("0 posts", out)
        self.assertNotIn("##", out)

    def test_linkedin_heading_is_date_only(self):
        rc, out = self.run_it("linkedin_posts.py", str(self.posts_csv(1)))
        self.assertIn("## 2026-10-01\n", out)

    def test_linkedin_keeps_a_post_that_opens_and_closes_with_a_quote(self):
        """Review 2026-11-24: csv already unescapes; a second strip ate the owner's own quotes."""
        f = self.tmp / "Shares.csv"
        f.write_text('Date,ShareCommentary\n2026-11-01 09:00:00,"""Done is better than perfect"""\n',
                     encoding="utf-8")
        rc, out = self.run_it("linkedin_posts.py", str(f))
        self.assertIn('"Done is better than perfect"', out)


if __name__ == "__main__":
    unittest.main()
