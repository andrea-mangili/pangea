"""Mutation-audit additions for per-project lessons (requirement of 2026-11-25)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_project_lessons as T  # noqa: E402
from test_night_consolidate import SUNDAY  # noqa: E402

projects = T.projects


class TestProjectOfExtra(unittest.TestCase):
    def test_a_non_text_path_is_no_project(self):
        b = T.Brain()
        try:
            T.make_tree(b.root)
            self.assertIsNone(projects.project_of(b.root, 5))
            self.assertIsNone(projects.project_of(b.root, ["projects/mac-replacement/plan.md"]))
        finally:
            b.cleanup()


class TestHookExtra(T.TestHook):
    """Inherited tests are filtered out by -k test_extra."""

    def lessons_file(self, text):
        (self.b.root / "projects/brain-system/code-size/lessons.md").write_text(text, encoding="utf-8")

    def test_extra_only_post_tool_use_events_show_lessons(self):
        rc, out, _ = self.b.hook("project-lessons.py", {
            "session_id": "sess-A", "hook_event_name": "PreToolUse", "cwd": str(self.b.root),
            "tool_name": "Read",
            "tool_input": {"file_path": str(self.b.root / "projects/brain-system/code-size/log.md")}})
        self.assertEqual((rc, out), (0, None))

    def test_extra_exit_code_zero_when_already_shown(self):
        self.touch("projects/brain-system/code-size/log.md")
        rc, out, err = self.touch("projects/brain-system/code-size/log.md")
        self.assertEqual((rc, out), (0, None), err)

    def test_extra_exit_code_zero_and_silent_on_a_broken_marker(self):
        self.touch("projects/brain-system/code-size/log.md")
        d = self.b.root / ".brain" / "runtime.nosync" / "project-lessons"
        (d / "sess-A.json").write_text("{not json", encoding="utf-8")
        rc, out, err = self.touch("projects/brain-system/code-size/log.md")
        self.assertEqual((rc, out), (0, None), err)

    def test_extra_cap_is_4000_characters_exactly(self):
        self.lessons_file("a" * 4000)
        rc, out, _ = self.touch("projects/brain-system/code-size/log.md")
        self.assertNotIn("truncated", ctx(out))
        self.assertIn("a" * 4000, ctx(out))
        self.lessons_file("a" * 4000 + "b")
        rc, out, _ = self.touch("projects/brain-system/code-size/log.md", session="sess-B")
        text = ctx(out)
        self.assertIn("truncated", text)
        self.assertNotIn("a" * 4000 + "b", text)


ctx = T.ctx


class TestNightExtra(T.TestNightProjectTarget):
    def rows(self, sid, tool, target, quote, also=None):
        f = self.obs("pending", f"{sid}.jsonl")
        at = "2026-11-16T20:00:00+01:00"
        rows = [{"at": at, "kind": "prompt", "text": quote}, {"at": at, "kind": "prompt", "text": "again please"},
                {"at": at, "kind": "tool", "tool": tool, "target": target}]
        if also:
            rows.append({"at": at, "kind": "tool", "tool": "Write", "target": also})
        rows.append({"at": at, "kind": "end", "reason": "exit"})
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        import os
        import time
        t = time.time() - 3600
        os.utime(f, (t, t))

    def test_extra_every_write_tool_counts(self):
        ops = []
        for i, tool in enumerate(("Write", "MultiEdit", "NotebookEdit")):
            sid = f"w{i}"
            self.rows(sid, tool, "projects/mac-replacement/plan.md", f"please use {tool} on the mac plan")
            ops.append(self.op(target="project:mac-replacement", lesson=f"Lesson number {i} about the mac plan {tool}.",
                               evidence={"session": sid, "quote": f"please use {tool} on the mac plan"}))
        out = self.run_live(ops)
        self.assertEqual((out["applied"], out["rejected"]), (3, 0), out)

    def test_extra_weekly_pass_sends_project_lessons_to_review(self):
        self.set_night({"mode": "live", "weekly_day": 6})
        self.set_ops([self.op()])
        rc, out, err = self.run_job(now=SUNDAY)
        self.assertEqual(rc, 0, err)
        self.assertEqual((out["applied"], out["review"]), (0, 1), out)
        self.assertIsNone(self.lessons())
        self.assertIn("weekly pass", (self.b.root / "memory" / "night-review.md").read_text(encoding="utf-8"))

    def test_extra_two_lessons_one_header_and_same_lesson_twice_once(self):
        out = self.run_live([self.op(), self.op(lesson="Keep the deletion pass in its own commit."),
                             self.op()])
        self.assertEqual(out["applied"], 2, out)
        text = self.lessons()
        self.assertEqual(text.count("# Lessons: brain-system/code-size"), 1)
        self.assertEqual(text.count("Count deletable lines"), 1)
        self.assertIn("Keep the deletion pass in its own commit.", text)
        self.assertIn("agent-written", text)
        self.assertEqual(text.count("\n- "), 2)

    def test_extra_session_id_is_cut_to_eight(self):
        self.rows("abcdefgh1234", "Edit", "projects/mac-replacement/plan.md", "please edit the mac plan now")
        self.run_live([self.op(op="extend", target="project:mac-replacement",
                               evidence={"session": "abcdefgh1234", "quote": "please edit the mac plan now"})])
        text = (self.b.root / "projects/mac-replacement/lessons.md").read_text(encoding="utf-8")
        self.assertIn("(extend, night 2026-11-17, session abcdefgh, record abcdefgh1234@", text)  # rb-177 B2: full id only in the record

    def test_extra_update_is_checked_against_the_project_lessons_and_goes_to_review(self):
        self.run_live([self.op()])
        self.add_session("s2", prompts=["please measure the code size of the reviewer change now", "again"],
                         writes=["projects/brain-system/code-size/log.md"])
        ev = {"session": "s2", "quote": "measure the code size of the reviewer change now"}
        out = self.run_live([self.op(op="update", lesson="Use the reviewer size line only.",
                                     replaces="Count deletable lines with the reviewer's size line", evidence=ev),
                             self.op(op="update", lesson="Another rule entirely for this.",
                                     replaces="a sentence that is nowhere in the file", evidence=ev)],
                            now="2026-11-18T03:30:00+01:00")
        self.assertEqual((out["accepted"], out["rejected"], out["review"]), (1, 1, 1), out)

    def test_extra_a_long_unknown_project_id_is_cut_to_80_in_the_report(self):
        out = self.run_live([self.op(target="project:" + "x" * 100)])
        self.assertEqual(out["rejected"], 1, out)
        report = (self.night_dir() / "live-2026-11-17.md").read_text(encoding="utf-8")
        self.assertIn("x" * 80, report)
        self.assertNotIn("x" * 81, report)

    def test_extra_prompt_lists_several_projects_sorted_and_none_without_writes(self):
        self.rows("m1", "Edit", "projects/mac-replacement/plan.md", "please edit the mac plan now",
                  also="projects/brain-system/code-size/new.md")
        self.rows("r1", "Read", "projects/mac-replacement/plan.md", "please only read the mac plan")
        self.run_live([])
        calls = [l for l in self.log.read_text(encoding="utf-8").splitlines() if "--json-schema" in l]
        stdin = json.loads(calls[-1])["stdin"]
        blocks = {b.split()[0]: b for b in stdin.split("### session ")[1:]}
        self.assertIn("m1", blocks, stdin[-1500:])
        self.assertIn("projects worked in: brain-system/code-size, mac-replacement", blocks["m1"])
        self.assertNotIn("projects worked in", blocks["r1"])


def load_tests(loader, tests, pattern):
    """Only this file's own tests: the subclasses inherit the base tests for their helpers,
    which test_project_lessons.py already runs."""
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TestProjectOfExtra))
    for cls in (TestHookExtra, TestNightExtra):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n.startswith("test_extra"))
    return suite


if __name__ == "__main__":
    unittest.main()
