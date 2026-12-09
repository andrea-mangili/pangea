"""brain_move / reorganise, Pangea 0.3.64 review round 6 (2026-12-08).

S8: a text file past READ_MAX is not read, so the move cannot check it: it is listed under
check_by_hand instead of dropping silently out of the reports.
S10: --plan / --origin never read a file under the brain's runtime folders (read-denied in a
sandboxed session: transcripts), whatever the case; a file that is not a JSON object gets the
same answer as a missing or refused one.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import unittest

from test_reorganise import Brain, bm, ro

DAY = dt.date(2026, 12, 8)


def run_main(mod, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = mod.main(argv)
    return rc, buf.getvalue()


class OversizedTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "x\n")
        for rel in ("notes/huge.md", "tools/huge.py", ".claude/skills/s/huge.md"):
            p = self.b.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(b"see projects/x/a.md\n")
                fh.truncate(bm.READ_MAX + 1)

    def tearDown(self):
        self.b.close()

    def test_oversized_files_are_listed_for_a_hand_check(self):
        for dry in (True, False):
            with self.subTest(dry_run=dry):
                src, dst = ("projects/x/a.md", "projects/y/a.md") if dry else ("projects/x/a.md", "projects/z/a.md")
                res = bm.move(self.b.root, src, dst, dry, DAY)
                self.assertTrue(res["ok"], res)
                for rel in ("notes/huge.md", "tools/huge.py", ".claude/skills/s/huge.md"):
                    self.assertIn(rel, res["check_by_hand"])

    def test_a_small_file_is_not_listed(self):
        self.b.w("notes/small.md", "nothing here\n")
        res = bm.move(self.b.root, "projects/x/a.md", "projects/y/a.md", True, DAY)
        self.assertNotIn("notes/small.md", res["check_by_hand"])


class RuntimeInputTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        self.b.w("projects/x/a.md", "x\n")
        self.plan = json.dumps({"moves": [["projects/x/a.md", "projects/y/a.md"]]})

    def tearDown(self):
        self.b.close()

    def answers(self, path):
        out = []
        for mod, argv in ((bm, ["--plan", str(path), "--root", str(self.b.root), "--dry-run"]),
                          (ro, ["apply", str(path), "--root", str(self.b.root), "--dry-run"]),
                          (ro, ["propose", "--origin", str(path), "--root", str(self.b.root)])):
            rc, text = run_main(mod, argv)
            out.append((rc, json.loads(text)["error"]))
        return out

    def test_runtime_folders_are_refused_in_any_case(self):
        for rel in (".brain/runtime.nosync/transcripts/x.json", ".brain/runtime.nosync/p.json"):
            self.b.w(rel, self.plan)
        missing = self.answers(self.b.root / "projects/none.json")
        for rel in (".brain/runtime.nosync/transcripts/x.json", ".BRAIN/Runtime.nosync/p.json",
                    ".brain/RUNTIME.NOSYNC/transcripts/x.json"):
            with self.subTest(rel=rel):
                got = self.answers(self.b.root / rel)
                self.assertTrue(all(rc != 0 for rc, _ in got))
                self.assertEqual(got, missing)
        self.assertTrue((self.b.root / "projects/x/a.md").is_file())

    def test_bad_json_answers_like_a_missing_file(self):
        missing = self.answers(self.b.root / "projects/none.json")
        for name, text in (("broken.json", '{"moves": [['), ("list.json", "[1, 2]"), ("str.json", '"x"')):
            with self.subTest(name=name):
                self.b.w(name, text)
                self.assertEqual(self.answers(self.b.root / name), missing)

    def test_a_good_plan_in_the_brain_still_works(self):
        self.b.w("plan.json", self.plan)
        rc, out = run_main(bm, ["--plan", str(self.b.root / "plan.json"), "--root", str(self.b.root), "--dry-run"])
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()
