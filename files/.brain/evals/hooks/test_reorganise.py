"""reorganise.py (Pangea 0.3.64 item 7): a merged brain into wiki/<project>/, one index, one log."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
SCRIPT = SRC / ".claude/skills/brain-lint/scripts/reorganise.py"
spec = importlib.util.spec_from_file_location("reorganise_t", SCRIPT)
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)

NAMES = {"SPS-project": "sps", "study-src": "thesis"}
INDEX = """---
id: wiki-index
---

# Wiki index

Kernel preamble.

## From SPS-project

### decisions/

- [D1](decisions/d1.md) — one

## From study-src

## Concepts

- [C](concepts/c.md) — concept
"""


class Brain:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.w("AGENTS.md", "x\n")
        self.w(".brain/config.md", "x\n")
        self.origin = {}

    def w(self, rel, text, src=None):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        if src:
            self.origin[rel] = src

    def close(self):
        self.tmp.cleanup()


class ProposeTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        b = self.b
        b.w("wiki/index.md", INDEX)
        b.w("wiki/log.md", "# Wiki log\n\nHead.\n\n## [2026-11-11] bootstrap | kernel\n- x\n")
        b.w("wiki/decisions/d1.md", "---\nid: d1\n---\nsee [[c1]]\n", "SPS-project")
        b.w("wiki/decisions/d2.md", "x\n", "SPS-project")
        b.w("wiki/decisions/log.md", "x\n", "study-src")
        b.w("wiki/concepts/c.md", "---\nid: c1\n---\nx\n", "study-src")
        b.w("wiki/concepts/README.md", "x\n")  # no origin: follows its folder
        b.w("wiki/thesis/ch.md", "x\n", "study-src")  # already a project folder: stays
        b.w("wiki/open-items.md", "x\n", "study-src")
        b.w("projects/SPS-project/brain/wiki/log.md", "# old\n\n## [2026-09-01] ingest | a\nbody\n", "SPS-project")
        b.w("projects/study-src/brain/wiki/log.md", "# old\n\n## [2026-09-02] ingest | b\n", "study-src")
        b.w("projects/independent-test/run.py", "x\n", "SPS-project")
        b.w("deliverables/pkg/README.md", "x\n", "SPS-project")
        b.w("tools/a.py", "x\n", "SPS-project")
        b.w("tools/b.py", "x\n", "study-src")
        b.w("GUIDA.md", "x\n", "study-src")
        b.w("requirements.txt", "x\n", "SPS-project")  # root non-Markdown file: stays
        b.w("raw/s/x.md", "x\n", "SPS-project")
        b.w("journal/2026/11/2026-11-11.md", "x\n", "SPS-project")
        b.w("memory/insights/m.md", "x\n", "SPS-project")
        self.plan = ro.propose(b.root, {"names": NAMES, "files": b.origin})

    def tearDown(self):
        self.b.close()

    def test_moves_follow_origin_minority_first(self):
        self.assertTrue(self.plan["ok"], self.plan)
        moves = self.plan["moves"]
        self.assertEqual(moves.index(["wiki/decisions/log.md", "wiki/thesis/decisions/log.md"]) + 1,
                         moves.index(["wiki/decisions", "wiki/sps/decisions"]))
        for m in (["wiki/open-items.md", "wiki/thesis/open-items.md"], ["projects/SPS-project", "projects/sps"],
                  ["projects/study-src", "projects/thesis"],
                  ["projects/independent-test", "projects/sps/independent-test"],
                  ["deliverables", "projects/sps/deliverables"], ["GUIDA.md", "projects/thesis/GUIDA.md"]):
            self.assertIn(m, moves)
        moved = {m[0] for m in moves}
        for kept in ("wiki/thesis", "raw", "journal", "memory", "requirements.txt", "tools", "wiki/index.md"):
            self.assertFalse({s for s in moved if s == kept or s.startswith(kept + "/")}, kept)
        self.assertEqual(self.plan["review"], ["tools: files from sps, thesis; split by hand"])
        self.assertEqual(self.plan["logs"], {"sps": "projects/sps/brain/wiki/log.md",
                                             "thesis": "projects/thesis/brain/wiki/log.md"})

    def test_a_wiki_target_already_taken_goes_to_review(self):
        # review finding 6: apply would refuse an existing target; the entry is left for a hand move
        self.b.w("wiki/sps/decisions/old.md", "x\n")
        plan = ro.propose(self.b.root, {"names": NAMES, "files": self.b.origin})
        self.assertTrue(plan["ok"], plan)
        self.assertFalse([m for m in plan["moves"] if m[0].startswith("wiki/decisions")], plan["moves"])
        self.assertIn("wiki/decisions: wiki/sps/decisions already taken; move by hand", plan["review"])
        self.assertIn(["wiki/concepts", "wiki/shared/concepts"], plan["moves"])  # the rest still planned

    def test_a_folder_linked_from_two_projects_is_shared(self):
        self.assertIn(["wiki/concepts", "wiki/shared/concepts"], self.plan["moves"])  # [[c1]] from sps, owner thesis

    def test_two_sources_with_one_name_are_refused(self):
        res = ro.propose(self.b.root, {"names": {"a": "x", "b": "x"}, "files": {}})
        self.assertFalse(res["ok"])
        self.assertIn("share one project name", res["error"])

    def test_apply_moves_merges_index_and_log(self):
        res = ro.apply(self.b.root, self.plan, dt.date(2026, 11, 18), False)
        self.assertTrue(res["ok"], res)
        r = self.b.root
        self.assertTrue((r / "wiki/sps/decisions/d2.md").is_file())
        self.assertTrue((r / "wiki/thesis/decisions/log.md").is_file())
        self.assertTrue((r / "wiki/shared/concepts/README.md").is_file())
        index = (r / "wiki/index.md").read_text(encoding="utf-8")
        self.assertIn("## sps\n\n#### decisions/\n\n- [D1](sps/decisions/d1.md)", index)
        self.assertIn("## thesis\n\n### Concepts\n\n- [C](shared/concepts/c.md)", index)
        self.assertIn("Kernel preamble.", index)
        self.assertNotIn("## From", index)
        log = (r / "wiki/log.md").read_text(encoding="utf-8")
        heads = [l for l in log.splitlines() if l.startswith("## [")]
        self.assertEqual(heads[:3], ["## [2026-09-01] ingest | sps: a", "## [2026-09-02] ingest | thesis: b",
                                     "## [2026-11-11] bootstrap | kernel"])
        self.assertTrue(log.startswith("# Wiki log\n\nHead.\n\n"))
        self.assertIn(ro.MERGED_MARK, log)
        self.assertIn("\nbody\n", log)
        self.assertEqual((r / "projects/sps/brain/wiki/log.md").read_text(encoding="utf-8"),
                         "# old\n\n## [2026-09-01] ingest | a\nbody\n")  # history kept
        self.assertEqual(ro.merged_log(log, {"sps": "## [2026-01-01] x | y\n"}, "2026-11-19"), log)  # once only

    def test_apply_dry_run_and_cli(self):
        plan = Path(self.b.tmp.name) / ".plan.json"
        plan.write_text(json.dumps(self.plan), encoding="utf-8")
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), "apply", str(plan), "--root", str(self.b.root),
                            "--dry-run"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["planned"], len(self.plan["moves"]))
        self.assertTrue((self.b.root / "wiki/decisions/d1.md").is_file())
        self.assertIn("## From SPS-project", (self.b.root / "wiki/index.md").read_text(encoding="utf-8"))
        origin = Path(self.b.tmp.name) / ".origin.json"
        origin.write_text(json.dumps({"names": NAMES, "files": self.b.origin}), encoding="utf-8")
        p = subprocess.run([sys.executable, "-B", str(SCRIPT), "propose", "--origin", str(origin),
                            "--root", str(self.b.root)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["moves"], self.plan["moves"])


bm = ro.load_brain_move()
DAY = dt.date(2026, 11, 18)


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           *args], capture_output=True, text=True)


class BrainMoveFixesTest(unittest.TestCase):
    """brain_move review findings of 2026-11-18 (item 7 code part 1)."""

    def setUp(self):
        self.b = Brain()

    def tearDown(self):
        self.b.close()

    def read(self, rel):
        return (self.b.root / rel).read_text(encoding="utf-8")

    def test_one_word_folder_still_rewritten_in_code_and_config(self):
        # finding 1: the prose rule is for Markdown only; "deliverables" quoted in .py/.json moves
        b = self.b
        b.w("deliverables/pkg.zip.md", "x\n")
        b.w("tools/build.py", 'OUT = "deliverables"\nP = ROOT / "deliverables" / "pkg"\n')
        b.w("tools/cfg.json", '{"out": "deliverables", "keep": "deliverables-old"}\n')
        b.w("notes.md", 'The deliverables are late. "deliverables" in prose; path deliverables/pkg.zip.md\n')
        res = bm.move(b.root, "deliverables", "projects/sps/deliverables", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("tools/build.py"),
                         'OUT = "projects/sps/deliverables"\nP = ROOT / "projects/sps/deliverables" / "pkg"\n')
        self.assertEqual(self.read("tools/cfg.json"), '{"out": "projects/sps/deliverables", "keep": "deliverables-old"}\n')
        self.assertEqual(self.read("notes.md"), 'The deliverables are late. "deliverables" in prose; '
                                                'path projects/sps/deliverables/pkg.zip.md\n')

    def test_one_word_folder_in_claude_code_listed_for_hand_rewrite(self):
        b = self.b
        b.w("deliverables/a.md", "x\n")
        b.w(".claude/hooks/h.py", 'D = "deliverables"\n')
        b.w(".claude/skills/s/SKILL.md", "The deliverables are fine.\n")
        res = bm.move(b.root, "deliverables", "projects/sps/deliverables", True, DAY)
        self.assertEqual(res["rewrite_by_hand"], [".claude/hooks/h.py"])

    def test_link_forms_title_angle_and_reference_definitions(self):
        # finding 3: targets are re-aimed relative to their file, never path-rewritten as text
        b = self.b
        b.w("thesis/ch1.md", "x\n")
        b.w("wiki/thesis/a.md", "x\n")
        b.w("wiki/n.md", '[t](../thesis/ch1.md "Chapter") [u](<../thesis/ch1.md>) [w](thesis/a.md "same name")\n'
                         "[f](../thesis/ch1.md#sec)\n\n[r]: ../thesis/ch1.md\n[s]: thesis/a.md 'title'\n"
                         "  [q]: <../thesis/ch1.md#top>\n")
        res = bm.move(b.root, "thesis", "projects/thesis/manuscript", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("wiki/n.md"),
                         '[t](../projects/thesis/manuscript/ch1.md "Chapter") '
                         '[u](<../projects/thesis/manuscript/ch1.md>) [w](thesis/a.md "same name")\n'
                         "[f](../projects/thesis/manuscript/ch1.md#sec)\n\n"
                         "[r]: ../projects/thesis/manuscript/ch1.md\n[s]: thesis/a.md 'title'\n"
                         "  [q]: <../projects/thesis/manuscript/ch1.md#top>\n")

    def test_a_work_folder_named_brain_is_not_history(self):
        # finding 4: only projects/<x>/brain/ holding .brain/ or AGENTS.md is a merged brain
        b = self.b
        b.w("data/a.csv.md", "x\n")
        b.w("projects/sim/brain/model.md", "uses data/a.csv.md\n")       # a model of a brain: work
        b.w("projects/old/brain/AGENTS.md", "x\n")
        b.w("projects/old/brain/memory/working.md", "uses data/a.csv.md\n")  # merged brain: history
        res = bm.move(b.root, "data", "projects/sim/data", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("projects/sim/brain/model.md"), "uses projects/sim/data/a.csv.md\n")
        self.assertEqual(self.read("projects/old/brain/memory/working.md"), "uses data/a.csv.md\n")

    def test_plan_refuses_journal_and_git_sources_before_moving(self):
        # finding 2: refused up front, not halfway
        b = self.b
        b.w("wiki/a/x.md", "x\n")
        b.w("journal/2026/11/2026-11-01.md", "x\n")
        res = bm.run_plan(b.root, [["wiki/a", "wiki/b"], ["journal/2026", "projects/j"], [".git", "g"]], False, DAY)
        self.assertFalse(res["ok"])
        self.assertIn("move 2: journal/2026 is a journal page or Git's own", res["error"])
        self.assertIn("move 3: .git is a journal page or Git's own", res["error"])
        self.assertEqual(res["done"], [])
        self.assertTrue((b.root / "wiki/a/x.md").is_file())

    def test_plan_source_inside_an_earlier_target_needs_its_origin(self):
        # finding 2: [A -> B, B/x -> C] with no A/x is refused before anything moves
        b = self.b
        b.w("wiki/a/y.md", "x\n")
        res = bm.run_plan(b.root, [["wiki/a", "wiki/b"], ["wiki/b/x.md", "wiki/c.md"]], False, DAY)
        self.assertFalse(res["ok"])
        self.assertIn("move 2: wiki/b/x.md does not exist (its origin wiki/a/x.md is missing)", res["error"])
        self.assertTrue((b.root / "wiki/a/y.md").is_file())
        res = bm.run_plan(b.root, [["wiki/a", "wiki/b"], ["wiki/b/y.md", "wiki/c.md"]], False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertTrue((b.root / "wiki/c.md").is_file())

    def test_plan_probes_every_written_file_before_the_first_move(self):
        # finding 2: a read-only file a later move rewrites stops the batch before move 1
        b = self.b
        b.w("wiki/a/x.md", "x\n")
        b.w("wiki/z/y.md", "x\n")
        ro_file = b.w("notes.md", "see wiki/z/y.md\n") or (b.root / "notes.md")
        ro_file.chmod(0o444)
        try:
            res = bm.run_plan(b.root, [["wiki/a", "wiki/b"], ["wiki/z", "wiki/w"]], False, DAY)
        finally:
            ro_file.chmod(0o644)
        self.assertFalse(res["ok"])
        self.assertIn("move 2: not writable, nothing moved", res["error"])
        self.assertEqual(res["done"], [])
        self.assertTrue((b.root / "wiki/a/x.md").is_file())

    def test_tracked_and_partly_tracked_sources_move_with_git(self):
        # finding 7: git mv keeps tracked files tracked; untracked files inside move along
        b = self.b
        b.w("wiki/a/t.md", "x\n")
        b.w("wiki/a/u.md", "x\n")
        self.assertEqual(git(b.root, "add", "AGENTS.md", ".brain", "wiki/a/t.md").returncode, 0)
        self.assertEqual(git(b.root, "commit", "-qm", "init").returncode, 0)
        res = bm.move(b.root, "wiki/a", "wiki/sps/a", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertTrue((b.root / "wiki/sps/a/t.md").is_file())
        self.assertTrue((b.root / "wiki/sps/a/u.md").is_file())
        self.assertFalse((b.root / "wiki/a").exists())
        self.assertEqual(git(b.root, "ls-files", "wiki").stdout.split(), ["wiki/sps/a/t.md"])
        self.assertIn("R  wiki/a/t.md -> wiki/sps/a/t.md", git(b.root, "status", "--short").stdout)

    def test_review2_later_move_taking_a_source_away_wins(self):
        # re-review finding 1: [x -> a/b, a -> c, a/b/y -> w]: move 2 takes a/b/y away again
        b = self.b
        b.w("x/y.md", "x\n")
        b.w("a/k.md", "x\n")
        res = bm.run_plan(b.root, [["x", "a/b"], ["a", "c"], ["a/b/y.md", "w.md"]], False, DAY)
        self.assertFalse(res["ok"])
        self.assertIn("move 3: a/b/y.md was moved away by move 2", res["error"])
        self.assertEqual(res["done"], [])

    def test_review2_text_is_prose_code_rewrites_only_paths_and_quoted_names(self):
        b = self.b
        b.w("review/a.md", "x\n")
        b.w("notes.txt", "The review is late; see review/a.md\n")
        b.w("tools/r.py", 'def review(x):\n    return {"review": "review", "p": "review/a.md"}\n')
        b.w("wiki/f.md", "Text.[^1]\n\n[^1]: review/a.md is the source\n")
        res = bm.move(b.root, "review", "projects/thesis/review", False, DAY)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.read("notes.txt"), "The review is late; see projects/thesis/review/a.md\n")
        self.assertEqual(self.read("tools/r.py"), 'def review(x):\n    return {"projects/thesis/review": '
                                                  '"projects/thesis/review", "p": "projects/thesis/review/a.md"}\n')
        self.assertEqual(self.read("wiki/f.md"), "Text.[^1]\n\n[^1]: projects/thesis/review/a.md is the source\n")

    def test_review2_shared_by_a_reference_definition_link(self):
        self.b.w("wiki/p.md", '[a](<x/y.md>) [b](z/w.md "t")\n\n[r]: q/r.md#s\n')
        self.assertEqual(ro.page_links(self.b.root, "wiki/p.md", {}), {"wiki/x/y.md", "wiki/z/w.md", "wiki/q/r.md"})

    def test_a_failing_git_mv_is_reported_not_raised(self):
        # finding 2: a git error is a refusal with the reason, not a traceback after a partial apply
        b = self.b
        b.w("wiki/a/t.md", "x\n")
        git(b.root, "add", "wiki/a/t.md")
        (b.root / ".git/index.lock").write_text("", encoding="utf-8")
        try:
            res = bm.run_plan(b.root, [["wiki/a", "wiki/b"]], False, DAY)
        finally:
            (b.root / ".git/index.lock").unlink()
        self.assertFalse(res["ok"])
        self.assertIn("move 1 refused: git mv failed, nothing moved", res["error"])
        self.assertTrue((b.root / "wiki/a/t.md").is_file())
        self.assertFalse((b.root / ".brain/moves.md").exists())


class MergeUnitTest(unittest.TestCase):
    def test_index_headings_demoted_only_inside_from_blocks(self):
        text = "# T\n\n## Own\n\n### keep\n\n## From A\n\n### x\n\n#### y\n\n## From Z\n\n### z\n"
        out = ro.merged_index(text, {"A": "a"})
        self.assertEqual(out, "# T\n\n## Own\n\n### keep\n\n## a\n\n#### x\n\n##### y\n\n## From Z\n\n### z\n")

    def test_index_fenced_code_is_never_demoted(self):
        text = "## From A\n\n```md\n## not a heading\n```\n\n## real\n~~~\n### x\n~~~\n"
        self.assertEqual(ro.merged_index(text, {"A": "a"}),
                         "## a\n\n```md\n## not a heading\n```\n\n### real\n~~~\n### x\n~~~\n")

    def test_log_entries_without_a_dated_heading_stay_with_the_previous_one(self):
        pre, entries = ro.split_log("# L\n\n## [2026-01-02] a | b\nx\n## not dated\ny\n")
        self.assertEqual(pre, "# L\n\n")
        self.assertEqual(entries, [("2026-01-02", "## [2026-01-02] a | b\nx\n## not dated\ny\n")])


if __name__ == "__main__":
    unittest.main()
