"""Security review of Pangea 0.3.64 (2026-12-07), findings 2 and 3.

- Finding 2: redaction (capture log, transcript archive, memory guard, lint) missed a JSON-quoted
  key (`"password": "..."`) and credentials inside a URL (scheme, user, `:`, password, `@`, host).
- Finding 3: `project-lessons.py` runs unsandboxed and followed a symlinked `lessons.md`, so a
  link could pull any file the user can read into the context.

Synthetic values only. Run from the brain root:
    python3 -B -m unittest discover -s .brain/evals/hooks -p test_security_0364.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".claude" / "hooks" / "_lib"))

from test_hooks import Brain, ctx  # noqa: E402
from test_project_lessons import LESSONS, make_tree  # noqa: E402

import transcripts  # noqa: E402
from secret_patterns import scan_secrets  # noqa: E402

VALUE = "Zq7xWv3pLm9kTr2bNc5d"  # 20 synthetic chars with digits
S = ":" + "//"  # URL literals are built, so brain_lint does not flag this file


class JsonQuotedKeyTest(unittest.TestCase):
    def test_json_quoted_keys_match(self):
        for key in ("password", "api_key", "client_secret", "access_token", "PASSWORD", "Api-Key"):
            for text in (f'{{"{key}": "{VALUE}"}}', f"{{'{key}': '{VALUE}'}}", f'"{key}":"{VALUE}"'):
                with self.subTest(text=text):
                    self.assertEqual(scan_secrets(text), "secret-assignment")

    def test_redaction_removes_the_json_value(self):
        out = transcripts.redact(f'{{"type":"tool_use","input":{{"password": "{VALUE}"}}}}')
        self.assertNotIn(VALUE, out)
        self.assertIn("[redacted:secret-assignment]", out)

    def test_prose_and_short_or_wordlike_values_still_pass(self):
        for text in ('"password": "required"', 'the "secret" is: patience', '"token_count": 1234',
                     '"api_key": "<your key here>"'):
            with self.subTest(text=text):
                self.assertIsNone(scan_secrets(text))


class UrlCredentialsTest(unittest.TestCase):
    def test_userinfo_with_password_matches(self):
        for url in ("postgres" + S + "admin:s3cretPw@db.local:5432/app", "https" + S + "bot:Tk9-xx_y@git.example.org/r.git",
                    "redis" + S + ":p4ss@cache:6379/0", "mongodb+srv" + S + "u:p@cluster0.example.net/x"):
            with self.subTest(url=url):
                self.assertEqual(scan_secrets("DSN=" + url), "url-credentials")

    def test_redaction_removes_the_password_and_keeps_the_host(self):
        out = transcripts.redact('"command": "psql postgres' + S + 'admin:s3cretPw@db.local:5432/app"')
        self.assertNotIn("s3cretPw", out)
        self.assertIn("db.local", out)

    def test_urls_without_a_password_do_not_match(self):
        for text in ("https" + S + "github.com/x/y", "ssh" + S + "git@github.com/x/y.git", "mailto:a@b.c",
                     "https" + S + "example.org/a:b@c", "see http" + S + "host:8080/path", "git@github.com:x/y.git"):
            with self.subTest(text=text):
                self.assertIsNone(scan_secrets(text))


class LessonsSymlinkTest(unittest.TestCase):
    def setUp(self):
        self.b = Brain()
        make_tree(self.b.root)
        self.lessons = self.b.root / "projects/brain-system/code-size/lessons.md"
        self.outside = Path(tempfile.mkdtemp())
        self.secret = self.outside / "private.txt"
        self.secret.write_text("PRIVATE-OUTSIDE-THE-BRAIN\n", encoding="utf-8")

    def tearDown(self):
        self.b.cleanup()
        self.secret.unlink(missing_ok=True)
        os.rmdir(self.outside)

    def touch(self):
        return self.b.hook("project-lessons.py", {
            "session_id": "sess-A", "hook_event_name": "PostToolUse", "cwd": str(self.b.root),
            "tool_name": "Read", "tool_input": {"file_path": str(self.b.root / "projects/brain-system/code-size/log.md")},
            "tool_response": {}})

    def test_the_read_never_passes_a_link_swapped_in_after_the_checks(self):
        # round 3 finding 2c: the read opens folder by folder without following a link
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "project_lessons_t", Path(__file__).resolve().parents[3] / ".claude/hooks/project-lessons.py")
        pl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pl)
        root = self.b.root
        self.lessons.write_text("LESSON\n", encoding="utf-8")
        self.assertEqual(pl.read_nofollow(root, self.lessons), b"LESSON\n")
        self.lessons.unlink()
        self.lessons.symlink_to(self.secret)
        with self.assertRaises(OSError):
            pl.read_nofollow(root, self.lessons)
        folder = self.lessons.parent
        self.lessons.unlink()
        moved = folder.with_name("code-size-real")
        folder.rename(moved)
        folder.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            pl.read_nofollow(root, folder / "private.txt")
        folder.unlink()
        moved.rename(folder)

    def test_a_symlinked_lessons_file_to_outside_is_not_read(self):
        self.lessons.symlink_to(self.secret)
        rc, out, _ = self.touch()
        self.assertEqual(rc, 0)
        self.assertNotIn("PRIVATE-OUTSIDE-THE-BRAIN", ctx(out) if out else "")

    def test_a_symlinked_lessons_file_inside_the_brain_is_not_read_either(self):
        other = self.b.root / "memory" / "x.md"
        other.parent.mkdir(parents=True, exist_ok=True)
        other.write_text("INSIDE-BUT-NOT-LESSONS\n", encoding="utf-8")
        self.lessons.symlink_to(other)
        rc, out, _ = self.touch()
        self.assertEqual(rc, 0)
        self.assertNotIn("INSIDE-BUT-NOT-LESSONS", ctx(out) if out else "")

    def test_a_symlinked_intermediate_folder_is_not_followed(self):
        # projects/brain-system/code-size itself a link: project_of already refuses it
        real = self.b.root / "projects/brain-system/code-size"
        for p in real.iterdir():
            p.unlink()
        real.rmdir()
        (self.outside / "lessons.md").write_text("PRIVATE-OUTSIDE-THE-BRAIN\n", encoding="utf-8")
        (self.outside / "log.md").write_text("x\n", encoding="utf-8")
        real.symlink_to(self.outside, target_is_directory=True)
        try:
            rc, out, _ = self.touch()
            self.assertNotIn("PRIVATE-OUTSIDE-THE-BRAIN", ctx(out) if out else "")
        finally:
            real.unlink()
            (self.outside / "lessons.md").unlink()
            (self.outside / "log.md").unlink()

    def test_a_hard_linked_lessons_file_is_not_read(self):
        os.link(self.secret, self.lessons)
        rc, out, _ = self.touch()
        self.assertNotIn("PRIVATE-OUTSIDE-THE-BRAIN", ctx(out) if out else "")

    def test_a_regular_lessons_file_still_shows(self):
        self.lessons.write_text(LESSONS, encoding="utf-8")
        rc, out, _ = self.touch()
        self.assertIn("Measure the diff", ctx(out))


class TranscriptArchiveClosedToAgentsTest(unittest.TestCase):
    """Finding 2: the redacted transcript archive is read by no agent (Read, Grep, Glob, Bash)."""

    @classmethod
    def setUpClass(cls):
        from test_agent_guard import GuardFixture
        cls.f = GuardFixture()
        arch = cls.f.root / ".brain/runtime.nosync/transcripts"
        arch.mkdir(parents=True)
        (arch / "s.jsonl").write_text("{}\n", encoding="utf-8")
        cls.arch = arch

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def test_every_reading_agent_is_refused_the_archive(self):
        for agent in ("researcher", "code-reviewer", "source-verifier", "mutation-tester"):
            for tool, ti in (("Read", {"file_path": str(self.arch / "s.jsonl")}),
                             ("Grep", {"pattern": "x", "path": str(self.arch)}),
                             ("Glob", {"pattern": "*.jsonl", "path": str(self.arch)}),
                             ("Read", {"file_path": ".brain/runtime.nosync/transcripts/s.jsonl"})):
                with self.subTest(agent=agent, tool=tool, ti=ti):
                    reason = self.f.run(agent, tool, ti)
                    self.assertIsNotNone(reason)
                    self.assertIn("transcript", reason)

    def test_a_bash_search_naming_the_archive_is_refused(self):
        reason = self.f.run("code-reviewer", "Bash", {"command": "grep -r x .brain/runtime.nosync/transcripts"})
        self.assertIsNotNone(reason)

    def test_other_runtime_files_stay_readable(self):
        other = self.f.root / ".brain/runtime.nosync/project-lessons"
        other.mkdir(parents=True, exist_ok=True)
        (other / "a.json").write_text("[]\n", encoding="utf-8")
        self.assertIsNone(self.f.run("researcher", "Read", {"file_path": str(other / "a.json")}))


class TestAuthorParentFolderTest(unittest.TestCase):
    """Finding 5: a test-author Grep on a folder above the repository reached its uncommitted code."""

    @classmethod
    def setUpClass(cls):
        from test_agent_guard import GuardFixture
        cls.f = GuardFixture()
        r = cls.f.root
        (r / "lib").mkdir()
        (r / "lib/done.py").write_text("x = 1\n", encoding="utf-8")
        env = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
            subprocess.run(["git", *env, *args], cwd=r, check=True, capture_output=True)
        (r / "lib/new.py").write_text("n = 1\n", encoding="utf-8")  # untracked code

    @classmethod
    def tearDownClass(cls):
        cls.f.cleanup()

    def test_grep_on_a_folder_above_the_repository_is_refused(self):
        for path in (self.f.tmp, self.f.root.parent):
            with self.subTest(path=path):
                reason = self.f.run("test-author", "Grep", {"pattern": "n", "path": str(path)})
                self.assertIn("uncommitted code", reason or "")

    def test_a_sibling_folder_outside_the_repository_stays_readable(self):
        other = self.f.tmp / "acceptance"
        other.mkdir(exist_ok=True)
        self.assertIsNone(self.f.run("test-author", "Grep", {"pattern": "n", "path": str(other)}))


import test_pangea_update as tpu  # noqa: E402
from test_pangea_update import GIT_ENV, PangeaBase, git, pu  # noqa: E402


class ReprofilePinsTheVerifiedTagTest(PangeaBase):
    """Finding 4: reprofile checked the tag's signature, then read the release by name; a fetch in
    between could repoint the name at an unsigned commit. It must read the object it verified."""

    reprofile = tpu.ReprofileTest.reprofile

    def setUp(self):  # ReprofileTest's fixture, without inheriting its tests
        super().setUp()
        self.v1 = {**self.v1, "agents.md": tpu.AGENTS_V1}
        self.profiles = {
            "personal": {"files": {"skills/career.md": "career\n", "skills/edited.md": "kit text\n",
                                   "doc.md": tpu.DOC_V1.replace("line 3\n", "line 3 (personal)\n")},
                         "append": {"agents.md": "## Personal\nrule\n"}},
            "company": {"files": {"skills/website.md": f"web for {tpu.OWNER}\n"}},
        }
        self.release("1.0.0", self.v1, install_text=tpu.PROFILE_INSTALL, profiles=self.profiles)

    def test_a_tag_repointed_after_the_check_is_not_what_gets_installed(self):
        self.install(profile="personal")
        # an unsigned release whose installer fails its own check: reading it shows the swap
        self.release("1.0.9", self.v1, key=None, install_text="import sys\nsys.exit(3)\n")
        orig = pu.tag_trusted

        def check_then_swap(root, repo, tag, env=None, oid=None):
            ok = orig(root, repo, tag, env, oid)
            if ok and tag == "v1.0.0":
                target = git(repo, "rev-parse", "v1.0.9^{commit}").strip()
                subprocess.run(["git", "tag", "-f", "-a", "-m", "forged", tag, target], cwd=repo,
                               env=GIT_ENV, check=True, capture_output=True)
            return ok
        pu.tag_trusted = check_then_swap
        self.addCleanup(setattr, pu, "tag_trusted", orig)
        r = self.reprofile("company")
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertEqual(self.text("skills/website.md"), "web for Tester\n")


if __name__ == "__main__":
    unittest.main()
