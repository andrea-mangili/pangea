"""Extra tests for git_sync (plan 0.3.64 item 25b): the cut of the protected list, `now` with a config
that has no git section or a broken config, and a tracked symlink to a read-only file."""
from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path

from test_git_sync import TestProtectedAndNow, run


class TestProtectedExtra(unittest.TestCase):
    # the fixture of TestProtectedAndNow, not its tests (a subclass would run them twice in the suite)
    setUp, tearDown = TestProtectedAndNow.setUp, TestProtectedAndNow.tearDown
    lock, head, now = TestProtectedAndNow.lock, TestProtectedAndNow.head, TestProtectedAndNow.now
    def locked_files(self, n):
        for i in range(n):
            self.b.on_b(f"locked/f{i}.md", "v1\n", push=i == n - 1)
        self.b.pull()
        self.lock("locked")
        for i in range(n):
            self.b.on_b(f"locked/f{i}.md", "v2\n", push=i == n - 1)

    def test_extra_exactly_three_are_listed_without_ellipsis(self):
        self.locked_files(3)
        res = self.b.pull()
        self.assertEqual(res["state"], "protected", res)
        self.assertIn("f0.md", res["detail"])
        self.assertIn("f1.md", res["detail"])
        self.assertIn("f2.md)", res["detail"])
        self.assertNotIn("…", res["detail"])

    def test_extra_exactly_four_are_cut_to_three_with_ellipsis(self):
        self.locked_files(4)
        res = self.b.pull()
        self.assertEqual(res["state"], "protected", res)
        self.assertIn("f2.md, …)", res["detail"])
        self.assertNotIn("f3.md", res["detail"])

    def test_extra_now_prints_the_ellipsis_unescaped_and_exits_1(self):
        self.locked_files(4)
        p = self.now("now")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("…", p.stdout)
        self.assertNotIn("\\u2026", p.stdout)
        self.assertEqual(json.loads(p.stdout)["state"], "protected")

    def set_config(self, edit):
        c = self.b.root / ".brain/config.md"
        text = c.read_text(encoding="utf-8")
        m = re.search(r"(```json brain-config\n)(.*?)(\n```)", text, re.S)
        conf = json.loads(m.group(2))
        edit(conf)
        c.write_text(text[:m.start(2)] + json.dumps(conf, indent=2, ensure_ascii=False) + text[m.end(2):],
                     encoding="utf-8")

    def test_extra_now_with_a_config_without_a_git_section_pulls(self):
        self.set_config(lambda conf: conf.pop("git", None))
        self.b.on_b("wiki/z.md", "z\n")
        p = self.now("now")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["state"], "pulled")
        self.assertTrue((self.b.root / "wiki/z.md").is_file())

    def test_extra_now_with_a_broken_config_says_failed_and_exits_1(self):
        (self.b.root / ".brain/config.md").write_text("no config block here\n", encoding="utf-8")
        p = self.now("now")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual(res["state"], "failed")
        self.assertEqual(res["commits"], 0)
        self.assertTrue(res["detail"].startswith("config:"), res)

    def test_extra_tracked_symlink_to_a_read_only_file_is_not_protected(self):
        # changing a tracked symlink replaces the link, never its target: only the folder must be writable
        ro = self.b.root / "ro-target.txt"
        ro.write_text("fixed\n", encoding="utf-8")
        os.chmod(ro, 0o444)
        self.locked.append(ro)  # tearDown restores it before the fixture is removed
        link = self.b.other / "wiki" / "ln"
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink("../ro-target.txt", link)
        run(self.b.other, "add", "wiki/ln")
        run(self.b.other, "commit", "-m", "link")
        run(self.b.other, "push", "origin", "main")
        self.assertEqual(self.b.pull()["state"], "pulled")
        self.assertTrue(os.path.islink(self.b.root / "wiki/ln"))
        os.unlink(link)
        os.symlink("../elsewhere.txt", link)
        run(self.b.other, "add", "wiki/ln")
        run(self.b.other, "commit", "-m", "link2")
        run(self.b.other, "push", "origin", "main")
        res = self.b.pull()
        self.assertEqual(res["state"], "pulled", res)
        self.assertEqual(os.readlink(self.b.root / "wiki/ln"), "../elsewhere.txt")


class TestReviewFixes(unittest.TestCase):
    """code-reviewer 2026-11-22: the guard never fast-forwards blind; the Terminal command survives a quote."""
    setUp, tearDown = TestProtectedAndNow.setUp, TestProtectedAndNow.tearDown
    lock, head = TestProtectedAndNow.lock, TestProtectedAndNow.head

    def test_diff_failure_stops_before_the_fast_forward(self):
        import git_sync
        from unittest import mock
        self.b.on_b("wiki/y.md", "y\n")
        before = self.head()
        with mock.patch.object(git_sync, "_incoming", return_value=None):
            res = self.b.pull()
        self.assertEqual(res["state"], "failed", res)
        self.assertEqual(self.head(), before)
        self.assertFalse((self.b.root / "wiki/y.md").exists())

    def test_incoming_lists_names_as_git_gives_them(self):
        import git_sync
        self.b.on_b(" lead.md", "x\n")
        run(self.b.root, "fetch", "origin", "+refs/heads/main:refs/remotes/origin/main")
        self.assertEqual(git_sync._incoming(self.b.root), [" lead.md"])

    def test_quote_in_the_root_is_escaped_for_the_shell(self):
        import git_sync
        import shlex
        cmd = git_sync.terminal_pull(Path("/tmp/it's here"))
        self.assertEqual(cmd, "git -C '/tmp/it'\\''s here' pull --ff-only")
        self.assertEqual(shlex.split(cmd), ["git", "-C", "/tmp/it's here", "pull", "--ff-only"])
