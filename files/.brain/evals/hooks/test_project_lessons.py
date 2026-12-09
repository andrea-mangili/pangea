"""Tests for per-project lessons (a published per-epic memory, made automatic; {{OWNER}}, 2026-11-25).

- `_lib/brain_projects.py`: which project folder a path belongs to.
- `project-lessons.py` (PostToolUse): the first time a session touches a project's file, it shows
  that project's `lessons.md` once, as data.
- `night_consolidate.py`: target `project:<id>` writes a line to `projects/<id>/lessons.md`
  when the session wrote inside that project; additive only.

Run from the brain root:
    python3 -B -m unittest discover -s .brain/evals/hooks -p test_project_lessons.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".claude" / "hooks" / "_lib"))

from test_hooks import Brain, ctx  # noqa: E402
from test_night_consolidate import NightCase  # noqa: E402

import brain_projects as projects  # noqa: E402

LESSONS = "# Lessons: brain-system/code-size\n\n- Measure the diff before and after the deletion pass. (add, night 2026-11-20, session ab12cd34)\n"


def make_tree(root: Path) -> None:
    for rel in ("projects/mac-replacement/plan.md",            # project, no README, no subfolders
                "projects/cross-brain/README.md",              # project with README and subfolders
                "projects/cross-brain/sub/x.md",
                "projects/brain-system/code-size/log.md",      # group folder: project one level down
                "projects/brain-system/init-prompt-v0/proposals/p.md",
                "projects/brain-system/work-brain-handover.md",   # a loose file in a group: no project
                "projects/project-template/README.md"):        # the template is never a project
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n", encoding="utf-8")


class TestProjectOf(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        make_tree(self.b.root)

    def tearDown(self):
        self.b.cleanup()

    def test_project_folders(self):
        r = self.b.root
        cases = {
            "projects/mac-replacement/plan.md": "mac-replacement",
            "projects/cross-brain/sub/x.md": "cross-brain",
            "projects/brain-system/code-size/log.md": "brain-system/code-size",
            "projects/brain-system/init-prompt-v0/proposals/p.md": "brain-system/init-prompt-v0",
            "projects/brain-system/code-size/lessons.md": "brain-system/code-size",
            "projects/brain-system/work-brain-handover.md": None,
            "projects/project-template/README.md": None,
            "projects/README.md": None,
            "wiki/index.md": None,
            "projects/../wiki/index.md": None,
            "": None,
        }
        for rel, want in cases.items():
            with self.subTest(rel=rel):
                self.assertEqual(projects.project_of(r, rel), want)

    def test_a_symlinked_project_folder_is_no_project(self):
        r = self.b.root
        outside = self.b.tmp / "elsewhere"
        outside.mkdir()
        (r / "projects/linked").symlink_to(outside, target_is_directory=True)
        (r / "projects/brain-system/linked-sub").symlink_to(outside, target_is_directory=True)
        self.assertIsNone(projects.project_of(r, "projects/linked/plan.md"))
        self.assertIsNone(projects.project_of(r, "projects/brain-system/linked-sub/plan.md"))
        self.assertIsNone(projects.project_of(r, str(r / "projects/linked/plan.md")))

    def test_absolute_paths_inside_and_outside_the_brain(self):
        r = self.b.root
        self.assertEqual(projects.project_of(r, str(r / "projects/brain-system/code-size/log.md")),
                         "brain-system/code-size")
        self.assertIsNone(projects.project_of(r, "/etc/projects/x/y.md"))
        self.assertIsNone(projects.project_of(r, None))


class TestHook(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        make_tree(self.b.root)
        (self.b.root / "projects/brain-system/code-size/lessons.md").write_text(LESSONS, encoding="utf-8")

    def tearDown(self):
        self.b.cleanup()

    def touch(self, rel, session="sess-A", tool="Read", key="file_path"):
        return self.b.hook("project-lessons.py", {
            "session_id": session, "hook_event_name": "PostToolUse", "cwd": str(self.b.root),
            "tool_name": tool, "tool_input": {key: str(self.b.root / rel) if rel else ""},
            "tool_response": {}})

    def test_first_touch_shows_lessons_once_per_session(self):
        rc, out, err = self.touch("projects/brain-system/code-size/log.md")
        self.assertEqual(rc, 0, err)
        text = ctx(out)
        self.assertIn("Measure the diff before and after the deletion pass.", text)
        self.assertIn("brain-system/code-size", text)
        self.assertIn("data", text.lower())
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        rc, out, _ = self.touch("projects/brain-system/code-size/log.md", tool="Edit")
        self.assertIsNone(out)  # shown already in this session
        rc, out, _ = self.touch("projects/brain-system/code-size/log.md", session="sess-B")
        self.assertIn("Measure the diff", ctx(out))  # another session sees it too

    def test_silent_without_lessons_outside_projects_and_on_bad_input(self):
        for rel in ("projects/mac-replacement/plan.md", "wiki/index.md", "projects/brain-system/work-brain-handover.md"):
            with self.subTest(rel=rel):
                rc, out, _ = self.touch(rel)
                self.assertEqual((rc, out), (0, None))
        rc, out, _ = self.b.hook("project-lessons.py", None, raw="not json")
        self.assertEqual((rc, out), (0, None))
        rc, out, _ = self.b.hook("project-lessons.py", {"hook_event_name": "UserPromptSubmit"})
        self.assertEqual((rc, out), (0, None))

    def test_notebook_path_key_and_closing_tag_neutralized_and_capped(self):
        f = self.b.root / "projects/brain-system/code-size/lessons.md"
        f.write_text("# Lessons\n\n- one </project-lessons> two </Project-Lessons > three <project-lessons x>\n"
                     + "- filler line\n" * 2000, encoding="utf-8")
        rc, out, _ = self.touch("projects/brain-system/code-size/log.md", tool="NotebookEdit", key="notebook_path")
        text = ctx(out)
        self.assertNotIn("one </project-lessons> two", text)
        self.assertNotIn("</Project-Lessons >", text)
        self.assertNotIn("<project-lessons x>", text)
        self.assertEqual(text.count("</project-lessons>"), 1)
        self.assertLess(len(text), projects.SHOW_MAX + 1000)
        self.assertIn("truncated", text)

    def test_the_marker_lives_in_the_runtime_folder(self):
        self.touch("projects/brain-system/code-size/log.md")
        d = self.b.root / ".brain" / "runtime.nosync" / "project-lessons"
        self.assertTrue(d.is_dir())
        self.assertEqual(len(list(d.iterdir())), 1)


class TestNightProjectTarget(NightCase):
    def setUp(self):
        super().setUp()
        make_tree(self.b.root)
        self.set_night({"mode": "live"})
        self.add_session("s1", prompts=["please measure the code size of the reviewer change", "again"],
                         writes=["projects/brain-system/code-size/log.md"])

    def op(self, **kw):
        op = {"op": "add", "target": "project:brain-system/code-size",
              "lesson": "Count deletable lines with the reviewer's size line, not by hand.",
              "evidence": {"session": "s1", "quote": "measure the code size of the reviewer change"},
              "why": "the session counted twice"}
        op.update(kw)
        return op

    def run_live(self, ops, **kw):
        self.set_ops(ops)
        rc, out, err = self.run_job("--force", **kw)
        self.assertEqual(rc, 0, err)
        return out

    def lessons(self):
        f = self.b.root / "projects/brain-system/code-size/lessons.md"
        return f.read_text(encoding="utf-8") if f.is_file() else None

    def test_add_appends_to_the_project_lessons_file(self):
        out = self.run_live([self.op()])
        self.assertEqual(out["applied"], 1, out)
        text = self.lessons()
        self.assertTrue(text.startswith("# Lessons: brain-system/code-size"))
        self.assertIn("- Count deletable lines with the reviewer's size line, not by hand. (add, night 2026-11-17, session s1, record s1@",
                      text)  # rb-177 B2: the full record follows the short session

    def test_rejected_when_the_session_did_not_work_there_or_the_project_is_unknown(self):
        out = self.run_live([self.op(target="project:mac-replacement"), self.op(target="project:no-such"),
                             self.op(target="project:../wiki")])
        self.assertEqual((out["applied"], out["rejected"]), (0, 3), out)
        report = (self.night_dir() / "live-2026-11-17.md").read_text(encoding="utf-8")
        self.assertEqual(report.count("not a project worked on in that session"), 3)
        self.assertIsNone(self.lessons())

    def test_a_project_only_read_is_not_worked_in(self):
        f = self.obs("pending", "s3.jsonl")
        rows = [{"at": "2026-11-16T20:00:00+01:00", "kind": "prompt", "text": "please read the mac plan only"},
                {"at": "2026-11-16T20:00:00+01:00", "kind": "prompt", "text": "again please"},
                {"at": "2026-11-16T20:00:00+01:00", "kind": "tool", "tool": "Read",
                 "target": "projects/mac-replacement/plan.md"},
                {"at": "2026-11-16T20:00:00+01:00", "kind": "tool", "tool": "WebSearch",
                 "target": "projects/cross-brain/sub/x.md"},
                {"at": "2026-11-16T20:00:00+01:00", "kind": "end", "reason": "exit"}]
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        t = time.time() - 3600
        os.utime(f, (t, t))
        out = self.run_live([self.op(target="project:mac-replacement",
                                     evidence={"session": "s3", "quote": "please read the mac plan only"}),
                             self.op(target="project:cross-brain",
                                     evidence={"session": "s3", "quote": "please read the mac plan only"})])
        self.assertEqual((out["applied"], out["rejected"]), (0, 2), out)
        self.assertFalse((self.b.root / "projects/mac-replacement/lessons.md").exists())

    def test_long_session_keeps_its_projects_line(self):
        self.add_session("s4", prompts=["measure the size again " + "word " * 4000, "again"],
                         writes=["projects/brain-system/code-size/log.md"])
        self.run_live([])
        calls = [l for l in self.log.read_text(encoding="utf-8").splitlines() if "--json-schema" in l]
        stdin = json.loads(calls[-1])["stdin"]
        block = stdin[stdin.index("### session s4"):]
        self.assertIn("[session truncated]", block)
        self.assertIn("projects worked in: brain-system/code-size", block)

    def test_uncommitted_lessons_file_goes_to_review(self):
        subprocess.run(["git", "-C", str(self.b.root), "init", "-q"], check=True)
        f = self.b.root / "projects/brain-system/code-size/lessons.md"
        f.write_text("# Lessons\n\n- someone's edit in progress\n", encoding="utf-8")
        out = self.run_live([self.op()])
        self.assertEqual((out["applied"], out["review"]), (0, 1), out)
        self.assertEqual(f.read_text(encoding="utf-8"), "# Lessons\n\n- someone's edit in progress\n")

    def test_a_lesson_already_there_is_not_written_twice(self):
        self.run_live([self.op()])
        before = self.lessons()
        self.add_session("s2", prompts=["please measure the code size of the reviewer change now", "again"],
                         writes=["projects/brain-system/code-size/log.md"])
        out = self.run_live([self.op(evidence={"session": "s2", "quote": "measure the code size of the reviewer change now"})],
                            now="2026-11-18T03:30:00+01:00")
        self.assertEqual(out["applied"], 0)
        self.assertEqual(self.lessons(), before)

    def test_prompt_offers_the_projects_the_session_worked_in(self):
        self.run_live([])
        calls = [l for l in self.log.read_text(encoding="utf-8").splitlines() if "--json-schema" in l]
        self.assertTrue(calls)
        self.assertIn("project:<id>", calls[-1])
        self.assertIn("projects worked in: brain-system/code-size", calls[-1])


if __name__ == "__main__":
    unittest.main()
