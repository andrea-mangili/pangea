"""Tests for memory_merge.py (merge near-duplicate memories in place; memory-layout plan after 2a).

Why: the decision panel of 2026-11-26 dropped "topic rows as the source" and
kept growth control by merging near-duplicate insight files: one survivor
keeps every statement verbatim, the others become superseded and go to the
archive. The guard is a text check, not a count: no statement may be lost,
and an inference is never filed under the owner's words.

Run from the brain root:
    python3 .brain/evals/hooks/test_memory_merge.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import MEM_LINT, SRC, TODAY, LintCase  # noqa: E402

MERGE = SRC / ".claude/skills/brain-memory/scripts/memory_merge.py"
ARCHIVE = SRC / ".claude/skills/brain-memory/scripts/memory_archive.py"


def note(stem, body, *, type_="preference", trust="user-said", status="confirmed", supersedes="null",
         sensitivity="internal", title=None):
    return (f"---\nid: {stem}\ntype: {type_}\nstatus: {status}\ntrust: {trust}\nscope: global\n"
            f"confidence: medium\nsources: [user-explicit:2026-09-26/session-x]\ncreated_at: 2026-09-01\n"
            f"reviewed_at: 2026-09-20\nreview_due_at: 2027-03-01\nsensitivity: {sensitivity}\n"
            f"supersedes: {supersedes}\nsuperseded_by: null\n---\n\n# {title or stem}\n\n{body}\n")


A_BODY = "Replies are short.\n\n**How to apply:** two lines at most, \"quoted words\" kept."
B_BODY = "Keep answers brief; detail goes in the file.\n\n- one point per line"
C_BODY = "No walls of text."


class MergeCase(LintCase):
    def setUp(self):
        super().setUp()
        self.f.empty_kernel()
        w = self.f.w
        w("memory/insights/p-short.md", note("p-short", A_BODY, title="Short replies"))
        w("memory/insights/p-brief.md", note("p-brief", B_BODY, title="Brief answers"))
        w("memory/insights/p-walls.md", note("p-walls", C_BODY))

    def read(self, stem, sub="insights"):
        return (self.f.root / f"memory/{sub}/{stem}.md").read_text(encoding="utf-8")

    def merge(self, merges, *extra):
        ans = self.f.root.parent / "answer.json"
        ans.write_text(json.dumps({"merges": merges}), encoding="utf-8")
        rc, out = self.f.run(MERGE, "merge", "--from", str(ans), *extra)
        return rc, (json.loads(out) if out.strip().startswith("{") else out)

    def group(self, survivor="p-short", merged=("p-brief",)):
        return {"survivor": survivor, "merged": list(merged), "reason": "same rule"}


class TestFacts(MergeCase):
    def test_facts_list_live_memories_with_an_excerpt(self):
        self.f.w("memory/insights/p-dead.md", note("p-dead", "gone", status="superseded")
                 .replace("superseded_by: null", "superseded_by: p-short"))
        rc, out = self.f.run(MERGE, "facts")
        self.assertEqual(rc, 0, out)
        rows = {r["id"]: r for r in json.loads(out)}
        self.assertEqual(sorted(rows), ["p-brief", "p-short", "p-walls"])
        self.assertEqual(rows["p-short"]["title"], "Short replies")
        self.assertTrue(rows["p-short"]["excerpt"].startswith("Replies are short."))
        self.assertNotIn("# Short replies", rows["p-short"]["excerpt"])


class TestMergeApply(MergeCase):
    def test_dry_run_writes_nothing(self):
        before = {s: self.read(s) for s in ("p-short", "p-brief")}
        rc, out = self.merge([self.group()])
        self.assertEqual(rc, 0, out)
        self.assertFalse(out["applied"])
        self.assertEqual(len(out["merges"]), 1)
        self.assertEqual(out["paths"], ["memory/insights/p-brief.md", "memory/insights/p-short.md"])
        self.assertEqual({s: self.read(s) for s in before}, before)

    def test_survivor_keeps_every_statement_verbatim(self):
        rc, out = self.merge([self.group(merged=("p-brief", "p-walls"))], "--apply")
        self.assertEqual(rc, 0, out)
        text = self.read("p-short")
        for body in (A_BODY, B_BODY, C_BODY):
            self.assertIn(body, text)
        self.assertIn(f"## Merged from p-brief ({TODAY}): Brief answers", text)
        self.assertIn(f"## Merged from p-walls ({TODAY}): p-walls", text)
        self.assertEqual(text.count("\n# "), 1, "only the survivor's own title stays a level-1 heading")
        self.assertIn("supersedes: [p-brief, p-walls]\n", text)
        self.assertIn("status: confirmed\n", text)

    def test_merged_files_are_superseded_by_the_survivor_body_unchanged(self):
        before = self.read("p-brief")
        self.merge([self.group()], "--apply")
        after = self.read("p-brief")
        self.assertIn("status: superseded\n", after)
        self.assertIn("superseded_by: p-short\n", after)
        self.assertEqual(after.split("\n---\n", 1)[1], before.split("\n---\n", 1)[1])

    def test_memory_lint_passes_and_archive_moves_the_merged_file(self):
        self.merge([self.group()], "--apply")
        rc, out = self.f.run(MEM_LINT)
        self.assertEqual(rc, 0, out)
        rc, out = self.f.run(ARCHIVE, "--apply")
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.f.root / "memory/archive/p-brief.md").is_file())
        rc, out = self.f.run(MEM_LINT)
        self.assertEqual(rc, 0, out)

    def test_existing_supersedes_is_kept(self):
        self.f.w("memory/insights/p-old.md", note("p-old", "old", status="superseded")
                 .replace("superseded_by: null", "superseded_by: p-short"))
        self.f.w("memory/insights/p-short.md", note("p-short", A_BODY, supersedes="p-old"))
        self.merge([self.group()], "--apply")
        self.assertIn("supersedes: [p-old, p-brief]\n", self.read("p-short"))

    def test_block_style_supersedes_is_replaced_whole(self):
        self.f.w("memory/insights/p-old.md", note("p-old", "old", status="superseded")
                 .replace("superseded_by: null", "superseded_by: p-short"))
        self.f.w("memory/insights/p-short.md", note("p-short", A_BODY, supersedes="\n  - p-old"))
        rc, out = self.merge([self.group()], "--apply")
        self.assertEqual(len(out["merges"]), 1, out)
        text = self.read("p-short")
        self.assertIn("supersedes: [p-old, p-brief]\nsuperseded_by: null\n", text)
        self.assertNotIn("  - p-old", text)

    def test_a_different_scope_is_kept_as_the_merged_trigger(self):
        self.f.w("memory/insights/p-brief.md",
                 note("p-brief", B_BODY, title="Brief answers")
                 .replace("scope: global", "scope: status replies in the personal-brain brain"))
        self.merge([self.group(merged=("p-brief", "p-walls"))], "--apply")
        text = self.read("p-short")
        self.assertIn(": Brief answers\n\nWhen it applies: status replies in the personal-brain brain\n\n" + B_BODY, text)
        self.assertNotIn("When it applies: global", text)  # same scope as the survivor: no line

    def test_a_body_without_title_and_with_odd_lines_survives(self):
        body = "First line.\n\n```\ncode  kept   as is\n```\n\n> quoted \"words\"\n## Sub heading\n- item"
        self.f.w("memory/insights/p-brief.md", note("p-brief", body).replace("# p-brief\n\n", ""))
        rc, out = self.merge([self.group()], "--apply")
        self.assertEqual(len(out["merges"]), 1, out)
        text = self.read("p-short")
        self.assertIn(f"## Merged from p-brief ({TODAY})\n\n" + body, text)
        self.assertNotIn("p-brief):", text)

    def test_merged_front_matter_otherwise_unchanged(self):
        self.merge([self.group()], "--apply")
        old = note("p-brief", B_BODY, title="Brief answers").split("\n")
        new = self.read("p-brief").split("\n")
        diff = [(a, b) for a, b in zip(old, new) if a != b]
        self.assertEqual(diff, [("status: confirmed", "status: superseded"),
                                ("superseded_by: null", "superseded_by: p-short")])

    def test_second_run_is_refused(self):
        self.merge([self.group()], "--apply")
        rc, out = self.merge([self.group()], "--apply")
        self.assertEqual(out["merges"], [])
        self.assertIn("not a live memory: p-brief", out["refused"][0]["reason"])


class TestMergeRefusals(MergeCase):
    def refused(self, merges):
        before = {s: self.read(s) for s in ("p-short", "p-brief", "p-walls")}
        rc, out = self.merge(merges, "--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual({s: self.read(s) for s in before}, before, "a refused group writes nothing")
        return [r["reason"] for r in out["refused"]]

    def test_different_trust(self):
        self.f.w("memory/insights/p-brief.md", note("p-brief", B_BODY, trust="agent-written"))
        self.assertEqual(self.refused([self.group()]), ["different trust labels"])

    def test_different_type(self):
        self.f.w("memory/insights/p-brief.md", note("p-brief", B_BODY, type_="constraint"))
        self.assertEqual(self.refused([self.group()]), ["different types"])

    def test_unknown_id(self):
        self.assertEqual(self.refused([self.group(merged=("p-none",))]), ["not a live memory: p-none"])

    def test_no_merged(self):
        self.assertEqual(self.refused([self.group(merged=())]), ["no merged memory"])

    def test_survivor_also_merged(self):
        self.assertIn("twice", self.refused([self.group(merged=("p-short",))])[0])

    def test_one_memory_in_two_groups_refuses_both(self):
        reasons = self.refused([self.group(), self.group(survivor="p-walls", merged=("p-brief",))])
        self.assertEqual(len(reasons), 2)

    def test_too_many_merged(self):
        for i in range(4):
            self.f.w(f"memory/insights/p-x{i}.md", note(f"p-x{i}", f"x{i}"))
        reasons = self.refused([self.group(merged=("p-brief", "p-x0", "p-x1", "p-x2", "p-x3"))])
        self.assertEqual(reasons, ["more than 4 merged memories"])

    def test_merged_memory_linked_from_the_index(self):
        idx = self.f.root / "memory/MEMORY.md"
        idx.write_text(idx.read_text(encoding="utf-8")
                       + "- [p-brief](insights/p-brief.md) — preference · user-said — b — 2027-03-01\n",
                       encoding="utf-8")
        self.assertEqual(self.refused([self.group()]), ["p-brief: linked from MEMORY.md"])

    def test_restricted(self):
        self.f.w("memory/insights/p-brief.md", note("p-brief", B_BODY, sensitivity="restricted"))
        self.assertEqual(self.refused([self.group()]), ["not a live memory: p-brief"])

    def test_different_sensitivity(self):
        self.f.w("memory/insights/p-brief.md", note("p-brief", B_BODY, sensitivity="private"))
        self.assertEqual(self.refused([self.group()]), ["different sensitivity labels"])

    def test_merged_memory_linked_from_a_wiki_page(self):
        self.f.w("wiki/notes/page.md", "# Page\n\nSee [b](../../memory/insights/p-brief.md).\n")
        self.assertEqual(self.refused([self.group()]), ["p-brief: linked from a wiki page"])

    def test_ids_with_path_characters(self):
        self.f.w("memory/outside.md", note("outside", "x"))
        for bad in ("../outside", "../../wiki/index", "/etc/passwd", "p-brief.md"):
            with self.subTest(bad=bad):
                self.assertEqual(self.refused([self.group(merged=(bad,))]), [f"not a live memory: {bad}"])

    def test_cap_per_run(self):
        merges = []
        for i in range(6):
            self.f.w(f"memory/insights/s{i}.md", note(f"s{i}", f"s{i}"))
            self.f.w(f"memory/insights/m{i}.md", note(f"m{i}", f"m{i}"))
            merges.append(self.group(survivor=f"s{i}", merged=(f"m{i}",)))
        rc, out = self.merge(merges, "--apply")
        self.assertEqual(len(out["merges"]), 5)
        self.assertEqual([r["reason"] for r in out["refused"]], ["over the cap of 5 merges per run"])
        self.assertIn("status: confirmed", self.read("m5"))

    def test_bad_answer(self):
        ans = self.f.root.parent / "answer.json"
        ans.write_text('{"other": 1}', encoding="utf-8")
        rc, out = self.f.run(MERGE, "merge", "--from", str(ans), "--apply")
        self.assertEqual(json.loads(out)["refused"][0]["reason"], "answer has no merges list")


class TestMergeGit(MergeCase):
    def git(self, *a):
        subprocess.run(["git", "-C", str(self.f.root), *a], check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", "memory")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base")

    def test_uncommitted_file_is_refused(self):
        p = self.f.root / "memory/insights/p-brief.md"
        p.write_text(p.read_text(encoding="utf-8") + "edited\n", encoding="utf-8")
        rc, out = self.merge([self.group()], "--apply")
        self.assertEqual(out["merges"], [])
        self.assertEqual(out["refused"][0]["reason"], "p-brief: uncommitted changes (a session's work)")

    def test_untracked_file_is_not_live(self):
        self.f.w("memory/insights/p-new.md", note("p-new", "new"))
        rc, out = self.merge([self.group(merged=("p-new",))], "--apply")
        self.assertEqual(out["refused"][0]["reason"], "not a live memory: p-new")

    def test_committed_files_merge(self):
        rc, out = self.merge([self.group()], "--apply")
        self.assertEqual(len(out["merges"]), 1, out)


if __name__ == "__main__":
    unittest.main()
