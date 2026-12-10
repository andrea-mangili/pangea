"""Pangea auto-update ({{OWNER}}, 2026-11-04): every brain updates its kernel by
itself, once a day, from the tagged releases of the Pangea repository.

Synthetic releases in a local git repository, each with a stub install.py that
honours the installer contract the updater relies on (--check, version(),
render(), is_seed(), write_lock()). No network."""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / ".claude/skills/daily-journal/scripts/pangea_update.py"
spec = importlib.util.spec_from_file_location("pangea_update", SCRIPT)
pu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pu)

# Built at runtime: install.py fills every literal key in shipped files, this one included.
OWNER, KV = pu.ph("OWNER"), pu.ph("KERNEL_VERSION")

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

STUB_INSTALL = textwrap.dedent('''\
    import hashlib, json, re, sys
    from pathlib import Path
    HERE = Path(__file__).resolve().parent
    SEED = ("journal/",)
    LOCK = ".brain/kernel-lock.json"

    def version():
        return re.search(r"^# Brain kernel (\\S+)", (HERE / "KERNEL.md").read_text(), re.M).group(1)

    def profiles():
        return []

    def is_seed(rel):
        return any(rel.startswith(s) for s in SEED)

    def render(values, profile=None):
        out = {}
        for p in sorted((HERE / "files").rglob("*")):
            if p.is_file():
                text = p.read_text(encoding="utf-8")
                for k, v in values.items():
                    text = text.replace(k, v)
                out[p.relative_to(HERE / "files").as_posix()] = text.encode("utf-8")
        return out, []

    def write_lock(target, values, profile, files):
        lock = {"version": values["{{" "KERNEL_VERSION" "}}"], "profile": profile,
                "values": {k: v for k, v in values.items() if k != "{{" "KERNEL_VERSION" "}}"},
                "seed": sorted(r for r in files if is_seed(r)),
                "files": {r: hashlib.sha256(d).hexdigest() for r, d in sorted(files.items())}}
        (Path(target) / LOCK).write_text(json.dumps(lock, indent=1) + "\\n", encoding="utf-8")

    if __name__ == "__main__":
        ok = "--check" in sys.argv and "BROKEN" not in (HERE / "KERNEL.md").read_text()
        print(json.dumps({"ok": ok}))
        sys.exit(0 if ok else 2)
''')

CONFIG = textwrap.dedent('''\
    # Config

    ```json brain-config
    {CONF}
    ```
''')

DOC_V1 = "".join(f"line {i}\n" for i in range(1, 11))
PASSING_TEST = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n"
FAILING_TEST = "import unittest\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.fail('x')\n"
# Fails only with the owner's doc.md (an owner line carries "(mine)"): with the pure release texts
# (Pangea 0.3.68 R3) it passes, so the failure is the owner's and still blocks the update.
OWNER_TRIPS_TEST = ("import unittest\nfrom pathlib import Path\nclass T(unittest.TestCase):\n"
                    "    def test_bad(self):\n"
                    "        doc = Path(__file__).resolve().parents[3] / 'doc.md'\n"
                    "        self.assertNotIn('(mine)', doc.read_text(encoding='utf-8'))\n")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, check=True).stdout


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_signing_key(folder: Path, name: str) -> tuple:
    """A throwaway SSH key: (private key path, allowed-signers line)."""
    key = folder / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(key)], check=True)
    pub = key.with_suffix(".pub").read_text().split()
    return key, f'pangea-release namespaces="git" {pub[0]} {pub[1]}\n'


class PangeaBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = Path(tempfile.mkdtemp(prefix="pangea-keys-"))
        cls.key, cls.signers = make_signing_key(cls.keys, "release")
        cls.other_key, _ = make_signing_key(cls.keys, "stranger")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.keys, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp / "pangea"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        self.brain = self.tmp / "brain"
        self.now = dt.datetime(2026, 11, 5, 9, 0)
        self.v1 = {
            ".claude/hooks/a.py": "x = 1\n",
            "doc.md": DOC_V1,
            "owner.md": f"owner: {OWNER}\n",
            "journal/index.md": "# Journal\n",
            "old.md": "to be removed\n",
            ".brain/evals/hooks/test_k.py": PASSING_TEST,
        }

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers ------------------------------------------------------------
    def release(self, version, files, age_hours=100, broken=False, key="release", install_text=None, profiles=None,
                message=None):
        """key: "release" signs with the trusted key, "stranger" with another one, None leaves it unsigned.
        profiles: {name: {"files": {...}, "append": {...}}}, read by PROFILE_INSTALL.
        message: the tag message (default: the version)."""
        for p in list(self.repo.iterdir()):
            if p.name != ".git":
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        (self.repo / "install.py").write_text(install_text or STUB_INSTALL, encoding="utf-8")
        (self.repo / "KERNEL.md").write_text(f"# Brain kernel {version}\n" + ("BROKEN\n" if broken else ""),
                                             encoding="utf-8")
        for rel, text in files.items():
            p = self.repo / "files" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        for name, parts in (profiles or {}).items():
            for part, layer in parts.items():
                for rel, text in layer.items():
                    p = self.repo / "profiles" / name / part / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(text, encoding="utf-8")
        when = (self.now - dt.timedelta(hours=age_hours)).strftime("%Y-%m-%dT%H:%M:%S")
        env = {**GIT_ENV, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when}
        subprocess.run(["git", "add", "-A"], cwd=self.repo, env=env, check=True)
        subprocess.run(["git", "commit", "-q", "-m", version], cwd=self.repo, env=env, check=True)
        self.tag(f"v{version}", message or version, env, key)

    def tag(self, name, message, env=GIT_ENV, key="release", target="HEAD"):
        if key is None:
            subprocess.run(["git", "tag", "-a", "-m", message, name, target], cwd=self.repo, env=env, check=True)
            return
        path = self.key if key == "release" else self.other_key
        subprocess.run(["git", "-c", "gpg.format=ssh", "-c", f"user.signingkey={path}", "tag", "-s", "-m", message,
                        name, target], cwd=self.repo, env=env, check=True)

    def install(self, version="1.0.0", conf=None, profile=None):
        """Install the tagged release into a fresh brain, as install.py would."""
        rel_dir = self.tmp / f"rel-{version}"
        if not rel_dir.exists():
            pu.extract(self.repo, f"v{version}", rel_dir)
        inst = pu.load_installer(rel_dir)
        values = {OWNER: "Tester", KV: version}
        files, _ = inst.render(values, profile)
        for rel, data in files.items():
            p = self.brain / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        inst.write_lock(self.brain, values, profile, files)
        signers = self.brain / pu.SIGNERS
        signers.parent.mkdir(parents=True, exist_ok=True)
        signers.write_text(self.signers, encoding="utf-8")
        c = {"timezone": "Europe/Rome", "pangea": {"auto_update": True, "repo": str(self.repo), "delay_hours": 0}}
        c.update(conf or {})
        (self.brain / ".brain/config.md").write_text(CONFIG.replace("{CONF}", json.dumps(c)), encoding="utf-8")
        (self.brain / ".gitignore").write_text(".brain/runtime.nosync/\n", encoding="utf-8")  # as in every brain
        git(self.brain, "init", "-q", "-b", "main")
        git(self.brain, "add", "-A")
        git(self.brain, "commit", "-q", "-m", "install")

    def commit_brain(self, msg="owner edit"):
        git(self.brain, "add", "-A")
        git(self.brain, "commit", "-q", "-m", msg)

    def update(self, **kw):
        return pu.update(self.brain, now=self.now, env=GIT_ENV, **kw)

    def text(self, rel):
        return (self.brain / rel).read_text(encoding="utf-8")

    def lock(self):
        return json.loads(self.text(".brain/kernel-lock.json"))


class ReleaseSignatureTest(PangeaBase):
    """Migration 0049: a release runs only if it carries the signature the brain trusts."""
    NEW = {".claude/hooks/a.py": "x = 2\n"}

    def marker_install(self):
        """An installer that leaves a trace as soon as any of its code runs."""
        return f"from pathlib import Path\nPath({str(self.tmp / 'RAN')!r}).write_text('x')\n" + STUB_INSTALL

    def assert_not_run(self, result):
        self.assertFalse((self.tmp / "RAN").exists(), "the release's code ran")
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertEqual(self.lock()["version"], "1.0.0")
        self.assertEqual(result["result"], "failed", result)
        self.assertIn("signature", result["reason"])

    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.install()

    def test_signed_release_is_applied(self):
        self.release("1.0.1", {**self.v1, **self.NEW})
        self.assertEqual(self.update()["result"], "updated")
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")

    def test_unsigned_release_never_runs(self):
        self.release("1.0.1", {**self.v1, **self.NEW}, key=None, install_text=self.marker_install())
        self.assert_not_run(self.update())

    def test_release_signed_with_another_key_never_runs(self):
        self.release("1.0.1", {**self.v1, **self.NEW}, key="stranger", install_text=self.marker_install())
        self.assert_not_run(self.update())

    def test_lightweight_tag_never_runs(self):
        self.release("1.0.1", {**self.v1, **self.NEW}, key=None, install_text=self.marker_install())
        git(self.repo, "tag", "-d", "v1.0.1")
        git(self.repo, "tag", "v1.0.1")
        self.assert_not_run(self.update())

    def test_old_signature_moved_onto_a_new_version_never_runs(self):
        """A genuine signed tag object republished under a higher version name."""
        self.release("1.0.1", {**self.v1, **self.NEW}, install_text=self.marker_install())
        obj = git(self.repo, "rev-parse", "refs/tags/v1.0.1").strip()
        git(self.repo, "tag", "-d", "v1.0.1")
        git(self.repo, "update-ref", "refs/tags/v9.9.9", obj)
        self.assert_not_run(self.update())

    def test_missing_signers_file_fails_closed(self):
        (self.brain / pu.SIGNERS).unlink()
        self.commit_brain("signers gone")
        self.release("1.0.1", {**self.v1, **self.NEW}, install_text=self.marker_install())
        self.assert_not_run(self.update())

    def test_empty_signers_file_fails_closed(self):
        (self.brain / pu.SIGNERS).write_text("# no key yet\n", encoding="utf-8")
        self.commit_brain("no key")
        self.release("1.0.1", {**self.v1, **self.NEW}, install_text=self.marker_install())
        self.assert_not_run(self.update())

    def test_forged_newest_tag_does_not_block_the_older_signed_one(self):
        self.release("1.0.1", {**self.v1, **self.NEW})
        self.release("1.0.2", {**self.v1, ".claude/hooks/a.py": "x = 3\n"}, key=None,
                     install_text=self.marker_install())
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        self.assertEqual(r["rejected"], ["v1.0.2"])
        self.assertFalse((self.tmp / "RAN").exists())

    def test_unsigned_base_release_is_not_run_for_a_merge(self):
        """The owner edited a file and the base tag was swapped for an unsigned one."""
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n")})
        git(self.repo, "tag", "-d", "v1.0.0")
        self.release("0.0.9", self.v1, key=None, install_text=self.marker_install())
        git(self.repo, "tag", "-d", "v0.0.9")
        self.tag("v1.0.0", "swapped", key=None)
        r = self.update()
        self.assertFalse((self.tmp / "RAN").exists())
        self.assertEqual(r["merged"], ["doc.md"], r)  # base from the brain's own history (0.3.67)
        self.assertIn("line 1 (mine)", self.text("doc.md"))


class UrgentReleaseTest(PangeaBase):
    """0.3.64 item 18 ({{OWNER}}, 2026-11-11: urgent releases "servono subito perchè devono tappezzare
    bug gravi"): a signed `Urgent: <why>` line in the tag message skips delay_hours and the
    once-a-day check."""
    NEW = {".claude/hooks/a.py": "x = 2\n"}
    WHY = "journal close loses the day's page"

    def setUp(self):
        super().setUp()
        self.release("1.0.0", self.v1)
        self.install(conf={"pangea": {"auto_update": True, "repo": str(self.repo), "delay_hours": 48}})

    def urgent(self, version="1.0.1", files=None, **kw):
        self.release(version, files or {**self.v1, **self.NEW}, age_hours=1,
                     message=f"Kernel {version}: fix\n\nUrgent: {self.WHY}\n", **kw)

    def journal_page(self):
        page = self.brain / "journal/2026/11/2026-11-05.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("# Day\n\n## Log\n\n- start\n", encoding="utf-8")
        return page

    def test_urgent_tag_inside_the_delay_applies(self):
        page = self.journal_page()
        self.urgent()
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["urgent"], self.WHY)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        self.assertIn(f"urgent fix applied: {self.WHY}", page.read_text(encoding="utf-8"))

    def test_normal_tag_inside_the_delay_still_waits(self):
        self.release("1.0.1", {**self.v1, **self.NEW}, age_hours=1, message="Kernel 1.0.1: fix\n")
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_unsigned_urgent_line_is_ignored(self):
        self.urgent(key=None)
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_urgent_line_signed_with_another_key_is_ignored(self):
        self.urgent(key="stranger")
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_urgent_word_not_at_line_start_does_not_count(self):
        self.release("1.0.1", {**self.v1, **self.NEW}, age_hours=1, message="Kernel 1.0.1: Not Urgent: x\n")
        self.assertEqual(self.update()["result"], "up-to-date")

    def test_second_run_the_same_day_picks_up_an_urgent_tag(self):
        self.assertEqual(self.update()["result"], "up-to-date")
        self.urgent()
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["urgent"], self.WHY)

    def test_second_run_the_same_day_with_nothing_urgent_is_skipped_and_not_recorded(self):
        """brain-sync runs the updater every hour: a quiet run must not rewrite last.json, which the
        doctor reads as the day's update health."""
        self.assertEqual(self.update()["result"], "up-to-date")
        last = (self.brain / pu.RUNTIME / "last.json").read_text(encoding="utf-8")
        self.release("1.0.1", {**self.v1, **self.NEW}, age_hours=100)  # due, but normal: waits for tomorrow
        r = self.update()
        self.assertEqual(r["result"], "skipped", r)
        self.assertEqual((self.brain / pu.RUNTIME / "last.json").read_text(encoding="utf-8"), last)

    def test_unreachable_repository_in_a_same_day_run_is_skipped(self):
        self.assertEqual(self.update()["result"], "up-to-date")
        shutil.rmtree(self.brain / pu.RUNTIME / "repo.git")
        shutil.move(str(self.repo), str(self.tmp / "gone"))
        self.assertEqual(self.update()["result"], "skipped")

    def owner_line(self):
        """An owner edit that OWNER_TRIPS_TEST rejects: the failure is the owner's, not the release's."""
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()

    def test_failed_urgent_release_is_not_retried_the_same_day(self):
        page = self.journal_page()
        self.assertEqual(self.update()["result"], "up-to-date")
        self.owner_line()
        self.urgent(files={**self.v1, **self.NEW, ".brain/evals/hooks/test_k.py": OWNER_TRIPS_TEST})
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(self.update()["result"], "skipped")
        self.assertEqual(page.read_text(encoding="utf-8").count("not applied"), 1)

    def test_newer_urgent_tag_after_a_failed_one_is_tried(self):
        self.assertEqual(self.update()["result"], "up-to-date")
        self.owner_line()
        self.urgent(files={**self.v1, **self.NEW, ".brain/evals/hooks/test_k.py": OWNER_TRIPS_TEST})
        self.assertEqual(self.update()["result"], "failed")
        self.urgent("1.0.2")
        r = self.update()
        self.assertEqual((r["result"], r["to"]), ("updated", "1.0.2"), r)

    def test_due_normal_release_above_an_urgent_one_is_taken_whole(self):
        self.urgent()
        self.release("1.0.2", {**self.v1, ".claude/hooks/a.py": "x = 3\n"}, age_hours=100)
        r = self.update()
        self.assertEqual((r["result"], r["to"]), ("updated", "1.0.2"), r)

    def test_urgent_reason_is_trimmed_and_capped_at_200_chars(self):
        self.release("1.0.1", {**self.v1, **self.NEW}, age_hours=1,
                     message="Kernel 1.0.1: fix\n\nUrgent:    spaced out why  \n")
        self.assertEqual(pu.urgent_reason(self.repo, "v1.0.1", env=GIT_ENV), "spaced out why")
        self.release("1.0.2", {**self.v1, **self.NEW}, age_hours=1,
                     message="Kernel 1.0.2: fix\n\nUrgent: " + "w" * 300 + "\n")
        self.assertEqual(pu.urgent_reason(self.repo, "v1.0.2", env=GIT_ENV), "w" * 200)

    def test_a_run_in_progress_makes_the_next_one_skip_without_touching_state(self):
        """Code review 0.3.64 item 18: overlapping runs (two session starts) must not rewrite
        state.json from a stale copy or last.json with "deferred"."""
        self.urgent()
        held = pu.lock.acquire(pu.lock.locks_dir(self.brain.resolve()), "pangea-update", owner="other-run")
        try:
            r = self.update()
        finally:
            pu.lock.release(pu.lock.locks_dir(self.brain.resolve()), "pangea-update", held["owner"])
        self.assertEqual(r["result"], "skipped", r)
        self.assertFalse((self.brain / pu.RUNTIME / "state.json").exists())
        self.assertFalse((self.brain / pu.RUNTIME / "last.json").exists())
        self.assertEqual(self.update()["result"], "updated")  # released: the next run works

    def test_checks_read_the_pinned_tag_object_not_the_name(self):
        """Code review 0.3.64 item 18: a concurrent fetch may repoint the name between the
        signature check and the read; the pinned oid keeps reading what was verified."""
        self.urgent()
        oid = pu.tag_oid(self.repo, "v1.0.1", env=GIT_ENV)
        self.assertTrue(pu.tag_trusted(self.brain, self.repo, "v1.0.1", GIT_ENV, oid))
        git(self.repo, "tag", "-d", "v1.0.1")
        self.tag("v1.0.1", "Kernel 1.0.1\n\nUrgent: forged\n", key=None)
        self.assertFalse(pu.tag_trusted(self.brain, self.repo, "v1.0.1", GIT_ENV))
        self.assertTrue(pu.tag_trusted(self.brain, self.repo, "v1.0.1", GIT_ENV, oid))
        self.assertEqual(pu.urgent_reason(self.repo, "v1.0.1", GIT_ENV, oid), self.WHY)
        self.assertIsNone(pu.tag_oid(self.repo, "v9.9.9", env=GIT_ENV))

    def test_urgent_reason_reads_only_the_tag_message(self):
        """An Urgent line in the commit message does not count: only the signed tag message."""
        self.release("1.0.2", {**self.v1, **self.NEW}, age_hours=1, message="Kernel 1.0.2\n")
        git(self.repo, "commit", "-q", "--amend", "-m", "Kernel 1.0.2\n\nUrgent: from the commit")
        git(self.repo, "tag", "-d", "v1.0.2")
        self.tag("v1.0.2", "Kernel 1.0.2\n")
        self.assertIsNone(pu.urgent_reason(self.repo, "v1.0.2", env=GIT_ENV))
        self.urgent()
        self.assertEqual(pu.urgent_reason(self.repo, "v1.0.1", env=GIT_ENV), self.WHY)
        self.assertIsNone(pu.urgent_reason(self.repo, "v1.0.0", env=GIT_ENV))


class PangeaUpdateTest(PangeaBase):
    # tests --------------------------------------------------------------
    def test_unchanged_kernel_file_takes_new_text_and_commits(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        self.assertEqual(self.lock()["version"], "1.0.1")
        self.assertIn("1.0.0 → 1.0.1", git(self.brain, "log", "-1", "--format=%s"))
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")
        self.assertIn("pangea-before-v1.0.1", git(self.brain, "tag", "-l"))

    def test_owner_edit_and_kernel_change_are_merged(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n")})
        r = self.update()
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))
        self.assertEqual(self.lock()["files"]["doc.md"],
                         sha(DOC_V1.replace("line 10\n", "line 10 (kernel)\n").encode()))

    def test_conflict_keeps_owner_text_and_updates_the_rest(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 5\n", "line 5 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 5\n", "line 5 (kernel)\n"),
                               ".claude/hooks/a.py": "x = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["conflicts"], ["doc.md"])
        self.assertIn("line 5 (mine)", self.text("doc.md"))
        self.assertNotIn("<<<<<<<", self.text("doc.md"))
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        # the lock keeps the old kernel text for the conflicted file, so the next release retries the merge
        self.assertEqual(self.lock()["files"]["doc.md"], sha(DOC_V1.encode()))

    def test_comment_only_difference_takes_the_release_text(self):
        # work-brain 2026-11-17: the owner's local fix and the release's fix of the same thing differed in comments.
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".claude/hooks/a.py").write_text("# my fix\nx = 2  # placeholder skip\n", encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "# kernel fix\n\nx = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["conflicts"], [], r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "# kernel fix\n\nx = 2\n")
        self.assertEqual(self.lock()["files"][".claude/hooks/a.py"], sha(b"# kernel fix\n\nx = 2\n"))

    def test_code_difference_is_still_a_conflict(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".claude/hooks/a.py").write_text("x = 3  # mine\n", encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2  # kernel\n"})
        r = self.update()
        self.assertEqual(r["conflicts"], [".claude/hooks/a.py"], r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 3  # mine\n")

    def test_markdown_differing_only_in_blank_lines_takes_the_release_text(self):
        self.release("1.0.0", self.v1)
        self.install()
        mine = DOC_V1.replace("line 5\n", "line 5 (fixed)\n\n")
        (self.brain / "doc.md").write_text(mine, encoding="utf-8")
        self.commit_brain()
        theirs = DOC_V1.replace("line 5\n", "  line 5 (fixed)\n")
        self.release("1.0.1", {**self.v1, "doc.md": theirs})
        r = self.update()
        self.assertEqual(r["conflicts"], [], r)
        self.assertEqual(self.text("doc.md"), theirs)

    def test_failing_tests_after_a_conflict_name_the_conflict_first(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 5\n", "line 5 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 5\n", "line 5 (kernel)\n"),
                               ".brain/evals/hooks/test_k.py": OWNER_TRIPS_TEST})
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertTrue(r["reason"].startswith("local edits kept the old version of doc.md; tests fail"), r)

    def test_failing_tests_without_conflicts_keep_the_plain_reason(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, ".brain/evals/hooks/test_k.py": OWNER_TRIPS_TEST})
        r = self.update()
        self.assertTrue(r["reason"].startswith("tests fail with v1.0.1"), r)

    def test_unwritable_kernel_file_defers_and_applies_nothing(self):
        # work-brain 2026-11-17: from a Linux Bash session the sandbox mounts .claude/ read-only.
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        orig = pu.writable
        pu.writable = lambda p: ".claude" not in p.parts
        self.addCleanup(setattr, pu, "writable", orig)
        r = self.update()
        self.assertEqual(r["result"], "deferred", r)
        self.assertIn(".claude/hooks/a.py", r["reason"])
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertEqual(self.lock()["version"], "1.0.0")

    def test_writable_walks_up_to_the_nearest_existing_folder(self):
        d = self.tmp / "w"
        d.mkdir()
        self.assertTrue(pu.writable(d / "new/deeper/file.py"))
        os.chmod(d, 0o500)
        try:  # restored before tearDown removes the folder
            self.assertFalse(pu.writable(d / "new/file.py"))
            self.assertFalse(pu.writable(d))
        finally:
            os.chmod(d, 0o700)

    def test_same_code_rules(self):
        self.assertTrue(pu.same_code("a.py", b"x = 1  # a\n", b"# b\nx = 1\n"))
        self.assertFalse(pu.same_code("a.py", b"x = 1\n", b"x = 2\n"))
        self.assertFalse(pu.same_code("a.py", b"if x:\n    y = 1\n", b"if x:\ny = 1\n"))  # INDENT differs
        self.assertIsNone(pu.code_of("a.py", b'x = """open\n'))  # untokenizable: nothing taken for granted
        self.assertFalse(pu.same_code("a.py", b'x = """open\n', b'x = """open\n'))
        self.assertFalse(pu.same_code("a.py", b"s = '# not a comment'\n", b"s = ''\n"))
        self.assertFalse(pu.same_code("a.md", b"\xff\xfe", b"\xff\xfe"))
        self.assertTrue(pu.same_code("a.md", b"a\n\n  b\n", b"a\nb  \n"))
        self.assertFalse(pu.same_code("a.md", b"a b\n", b"ab\n"))

    # Which path the writability preflight asks about (mutation run, plan 0.3.64 item 16)
    def _setup_release(self, v2):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", v2)

    def _unwritable_only(self, match):
        orig = pu.writable
        pu.writable = lambda p: not match(Path(os.path.realpath(p)))
        self.addCleanup(setattr, pu, "writable", orig)

    def _assert_deferred_untouched(self, r, name):
        self.assertEqual(r["result"], "deferred", r)
        self.assertIn(name, r["reason"])
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertTrue((self.brain / "old.md").exists())
        self.assertEqual(self.lock()["version"], "1.0.0")

    def test_deletion_checks_the_parent_folder(self):
        v2 = {k: v for k, v in self.v1.items() if k != "old.md"}
        self._setup_release(v2)
        root = Path(os.path.realpath(self.brain))
        self._unwritable_only(lambda p: p == root)  # old.md itself stays writable; its folder does not
        r = self.update()
        self._assert_deferred_untouched(r, "old.md")

    def test_changed_file_itself_is_checked_not_its_folder(self):
        self._setup_release({**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self._unwritable_only(lambda p: p.parts[-3:] == (".claude", "hooks", "a.py"))
        r = self.update()
        self._assert_deferred_untouched(r, ".claude/hooks/a.py")

    def test_lock_file_itself_is_checked_not_its_folder(self):
        self._setup_release({**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self._unwritable_only(lambda p: p.parts[-2:] == (".brain", "kernel-lock.json"))
        r = self.update()
        self._assert_deferred_untouched(r, "kernel-lock.json")

    def test_git_worktrees_folder_is_checked(self):
        self._setup_release({**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self._unwritable_only(lambda p: p.parts[-2:] == (".git", "worktrees"))
        r = self.update()
        self._assert_deferred_untouched(r, ".git/worktrees")

    def test_seed_files_are_never_touched(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "journal/index.md").write_text("# Journal\n- my day\n", encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "journal/index.md": "# Journal (new template)\n"})
        self.update()
        self.assertEqual(self.text("journal/index.md"), "# Journal\n- my day\n")

    def test_a_seed_new_in_the_release_arrives_once(self):
        """code-reviewer on 0.3.52: `journal/rules.md` never reached connected brains, since
        seeds were never written by an update. A new seed arrives; the owner's copy, or a seed the
        owner deleted after it arrived, stays as it is."""
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, "journal/rules.md": "# Local rules\n"})
        r = self.update()
        self.assertIn("journal/rules.md", r["added"], r)
        self.assertEqual(self.text("journal/rules.md"), "# Local rules\n")
        (self.brain / "journal/rules.md").unlink()
        self.commit_brain()
        self.release("1.0.2", {**self.v1, "journal/rules.md": "# Local rules v2\n"})
        r = self.update(force=True)
        self.assertEqual(r["result"], "updated", r)
        self.assertNotIn("journal/rules.md", r["added"], r)
        self.assertFalse((self.brain / "journal/rules.md").exists())

    def test_a_new_seed_never_overwrites_the_owners_file(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "journal/rules.md").write_text("# Mine\n", encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "journal/rules.md": "# Local rules\n"})
        r = self.update()
        self.assertNotIn("journal/rules.md", r["added"], r)
        self.assertEqual(self.text("journal/rules.md"), "# Mine\n")

    def test_new_file_added_and_dropped_file_removed(self):
        self.release("1.0.0", self.v1)
        self.install()
        v2 = {k: v for k, v in self.v1.items() if k != "old.md"}
        v2[".claude/hooks/b.py"] = "y = 1\n"
        self.release("1.0.1", v2)
        r = self.update()
        self.assertEqual(r["added"], [".claude/hooks/b.py"], r)
        self.assertEqual(r["removed"], ["old.md"], r)
        self.assertFalse((self.brain / "old.md").exists())
        self.assertNotIn("old.md", self.lock()["files"])

    def test_placeholders_are_filled_with_the_brain_values(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, "owner.md": f"owner: {OWNER}\nversion: {KV}\n"})
        self.update()
        self.assertEqual(self.text("owner.md"), "owner: Tester\nversion: 1.0.1\n")

    def test_failing_tests_apply_nothing(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        head = git(self.brain, "rev-parse", "HEAD")
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n",
                               ".brain/evals/hooks/test_k.py": OWNER_TRIPS_TEST})
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("tests", r["reason"])
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")

    def test_failures_already_present_do_not_block(self):
        self.v1[".brain/evals/hooks/test_k.py"] = FAILING_TEST
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self.assertEqual(self.update()["result"], "updated")

    def test_broken_manifest_applies_nothing(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"}, broken=True)
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("manifest", r["reason"])
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_uncommitted_kernel_file_is_left_alone(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".claude/hooks/a.py").write_text("x = 'wip'\n", encoding="utf-8")
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n", "doc.md": DOC_V1 + "line 11\n"})
        r = self.update()
        self.assertEqual(r["conflicts"], [".claude/hooks/a.py"], r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 'wip'\n")
        self.assertIn("line 11", self.text("doc.md"))

    def test_up_to_date(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.assertEqual(self.update()["result"], "up-to-date")

    def test_once_a_day_unless_forced(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.update()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self.assertEqual(self.update()["result"], "skipped")
        self.assertEqual(self.update(force=True)["result"], "updated")

    def test_release_younger_than_delay_waits(self):
        self.release("1.0.0", self.v1)
        self.install(conf={"pangea": {"auto_update": True, "repo": str(self.repo), "delay_hours": 48}})
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"}, age_hours=2)
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_off_switch(self):
        self.release("1.0.0", self.v1)
        self.install(conf={"pangea": {"auto_update": False, "repo": str(self.repo)}})
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self.assertEqual(self.update()["result"], "off")
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_master_brain_never_pulls(self):
        self.release("1.0.0", self.v1)
        self.install()
        p = self.brain / "projects/brain-system/init-prompt-v0/kernel/kernel_export.py"
        p.parent.mkdir(parents=True)
        p.write_text("", encoding="utf-8")
        self.assertEqual(self.update()["result"], "off")

    def test_one_journal_line_when_today_page_exists(self):
        self.release("1.0.0", self.v1)
        self.install()
        page = self.brain / "journal/2026/11/2026-11-05.md"
        page.parent.mkdir(parents=True)
        page.write_text("# Day\n\n## Goal\n\n- g\n\n## Log\n\n- first (observed).\n\n## Closing\n", encoding="utf-8")
        self.commit_brain("journal")
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self.update()
        text = page.read_text(encoding="utf-8")
        log = text.split("## Log")[1].split("## Closing")[0]
        self.assertEqual(log.count("Pangea"), 1, text)
        self.assertIn("1.0.0 → 1.0.1", log)

    # review fixes (2026-11-04) -------------------------------------------
    def during_verify(self, action):
        """Run action() while the updater verifies in its worktree (between snapshot and apply)."""
        orig = pu.failing_tests

        def hooked(tree, env=None):
            action()
            return orig(tree, env)
        pu.failing_tests = hooked
        self.addCleanup(setattr, pu, "failing_tests", orig)

    def test_edit_during_verification_aborts_and_retries(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        self.during_verify(lambda: (self.brain / ".claude/hooks/a.py").write_text("x = 'live'\n"))
        r = self.update()
        self.assertEqual(r["result"], "deferred", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 'live'\n")
        self.assertEqual(self.lock()["version"], "1.0.0")
        self.assertNotEqual(self.update()["result"], "skipped")  # last_check cleared: it retries

    def test_commit_during_verification_aborts(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})

        def commit():
            (self.brain / "notes.md").write_text("n\n")
            self.commit_brain("live session commit")
        self.during_verify(commit)
        r = self.update()
        self.assertEqual(r["result"], "deferred", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.assertIn("live session commit", git(self.brain, "log", "-1", "--format=%s"))

    def test_git_lock_held_defers(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        base = pu.lock.locks_dir(self.brain.resolve())
        pu.lock.acquire(base, "git", owner="brain_push-test")
        self.addCleanup(pu.lock.release, base, "git", "brain_push-test")
        r = self.update()
        self.assertEqual(r["result"], "deferred", r)
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_write_failure_restores_every_file(self):
        self.release("1.0.0", self.v1)
        self.install()
        v2 = {k: v for k, v in self.v1.items() if k != "old.md"}
        v2.update({".claude/hooks/a.py": "x = 2\n", ".claude/hooks/b.py": "y = 1\n", "doc.md": DOC_V1 + "more\n"})
        self.release("1.0.1", v2)
        orig = pu.write_file
        calls = []

        def flaky(path, data):
            calls.append(path)
            if Path(path).resolve().is_relative_to(self.brain.resolve()) and len(
                    [c for c in calls if Path(c).resolve().is_relative_to(self.brain.resolve())]) == 2:
                raise OSError("disk full")
            return orig(path, data)
        pu.write_file = flaky
        self.addCleanup(setattr, pu, "write_file", orig)
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")
        self.assertTrue((self.brain / "old.md").exists())
        self.assertFalse((self.brain / ".claude/hooks/b.py").exists())

    def test_commit_failure_restores_every_file(self):
        self.release("1.0.0", self.v1)
        self.install()
        v2 = {k: v for k, v in self.v1.items() if k != "old.md"}
        v2.update({".claude/hooks/a.py": "x = 2\n", ".claude/hooks/b.py": "y = 1\n"})
        self.release("1.0.1", v2)
        orig = pu.git

        def no_commit(cwd, *args, **kw):
            if args and args[0] == "commit":
                raise RuntimeError("git commit: refused")
            return orig(cwd, *args, **kw)
        pu.git = no_commit
        self.addCleanup(setattr, pu, "git", orig)
        head = git(self.brain, "rev-parse", "HEAD")
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")
        self.assertFalse((self.brain / ".claude/hooks/b.py").exists())
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")

    def test_second_release_after_conflict_merges_from_held_base(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 5\n", "line 5 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 5\n", "line 5 (kernel)\n")})
        self.assertEqual(self.update()["conflicts"], ["doc.md"])
        self.assertEqual(self.lock()["held"], {"doc.md": "1.0.0"})
        v3 = DOC_V1.replace("line 10\n", "line 10 (kernel)\n")
        self.release("1.0.2", {**self.v1, "doc.md": v3})
        r = self.update(force=True)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertIn("line 5 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))
        self.assertNotIn("held", self.lock())

    def test_missing_base_tag_merges_from_the_brains_history(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        git(self.repo, "tag", "-d", "v1.0.0")
        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1 + "line 11\n", ".claude/hooks/a.py": "x = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["merged"], ["doc.md"], r)
        self.assertEqual(r["conflicts"], [], r)
        self.assertTrue(self.text("doc.md").startswith("line 1 (mine)"))
        self.assertIn("line 11", self.text("doc.md"))
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")

    def test_paths_with_spaces_and_unicode(self):
        self.v1["docs/my notes è.md"] = "one\n"
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "docs/other è.md").write_text("x\n")
        git(self.brain, "add", "-A")
        git(self.brain, "commit", "-q", "-m", "x")
        git(self.brain, "mv", "docs/other è.md", "docs/renamed è.md")  # staged rename: two -z fields
        self.release("1.0.1", {**self.v1, "docs/my notes è.md": "two\n"})
        r = self.update()
        self.assertEqual(r["updated"], ["docs/my notes è.md"], r)
        self.assertEqual(self.text("docs/my notes è.md"), "two\n")

    def test_dirty_rename_entries_are_parsed(self):
        out = "R  new name.md\0old name.md\0 M a.py\0"
        self.assertEqual(pu.parse_porcelain(out.encode()), {"new name.md", "old name.md", "a.py"})

    def test_delay_uses_the_tag_date_not_the_commit_date(self):
        self.release("1.0.0", self.v1)
        self.install(conf={"pangea": {"auto_update": True, "repo": str(self.repo), "delay_hours": 48}})
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"}, age_hours=100)
        when = (self.now - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")
        env = {**GIT_ENV, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "tag", "-f", "-a", "-m", "retag", "v1.0.1"], cwd=self.repo, env=env, check=True)
        self.assertEqual(self.update()["result"], "up-to-date")

    def test_unknown_profile_fails_with_reason(self):
        self.release("1.0.0", self.v1)
        self.install()
        lock = self.lock()
        lock["profile"] = "gone"
        (self.brain / ".brain/kernel-lock.json").write_text(json.dumps(lock))
        self.commit_brain()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("profile", r["reason"])

    def test_corrupt_state_is_recorded_not_raised(self):
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".brain/kernel-lock.json").write_text("{not json")
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertTrue((self.brain / ".brain/runtime.nosync/pangea/last.json").is_file())

    def test_only_scripts_under_claude_become_executable(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/b.py": "y = 1\n", "tools/c.py": "z = 1\n"})
        self.update()
        self.assertTrue(os.access(self.brain / ".claude/hooks/b.py", os.X_OK))
        self.assertFalse(os.access(self.brain / "tools/c.py", os.X_OK))

    # second review (2026-11-04) ------------------------------------------
    def test_reverted_release_is_not_applied_again(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        commit = self.update()["commit"]
        git(self.brain, "revert", "--no-edit", commit)
        self.assertEqual(self.update(force=True)["result"], "up-to-date")
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 1\n")
        self.release("1.0.2", {**self.v1, ".claude/hooks/a.py": "x = 3\n"})
        self.assertEqual(self.update(force=True)["result"], "updated")  # the next release still comes

    def test_dirty_kernel_lock_fails_with_reason(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        lock = self.lock()
        lock["note"] = "hand edit"
        (self.brain / ".brain/kernel-lock.json").write_text(json.dumps(lock))
        r = self.update()
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("kernel-lock.json", r["reason"])

    def test_pre_release_tags_are_ignored(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.1.0-rc1", {**self.v1, ".claude/hooks/a.py": "x = 'rc'\n"})
        self.assertEqual(self.update()["result"], "up-to-date")

    def test_worktree_rename_entries_are_parsed(self):
        out = " R new.md\0old.md\0 M a.py\0"
        self.assertEqual(pu.parse_porcelain(out.encode()), {"new.md", "old.md", "a.py"})

    def test_non_object_pangea_config_is_off_not_a_crash(self):
        self.release("1.0.0", self.v1)
        self.install(conf={"pangea": "x"})
        self.assertEqual(self.update()["result"], "off")

    def test_glob_characters_in_paths_are_literal(self):
        self.v1["docs/[x].md"] = "one\n"
        self.v1["docs/x.md"] = "mine\n"
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / "docs/x.md").write_text("mine, edited\n")  # uncommitted: must not be committed
        self.release("1.0.1", {**self.v1, "docs/[x].md": "two\n"})
        self.update()
        self.assertIn("docs/x.md", git(self.brain, "status", "--porcelain"))


STUB_STEPS = """import json, sys
from pathlib import Path
root = Path(sys.argv[sys.argv.index('--root') + 1])
n = root / 'calls.txt'
n.write_text((n.read_text() if n.exists() else '') + 'x')
print(json.dumps({"ran": [{"id": "stub", "paths": [], "notes": ["ok"]}], "waiting": [], "deferred": [],
                  "failed": []}))
"""


class UpgradeStepsHookTest(PangeaBase):
    """Item 42: the update runs the brain's own upgrade_steps.py once a day, also with no release."""

    def test_steps_run_on_a_day_with_no_release(self):
        self.release("1.0.0", {**self.v1, pu.UPGRADE_REL: STUB_STEPS})
        self.install()
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(r["upgrade"]["ran"][0]["id"], "stub")
        self.assertEqual((self.brain / "calls.txt").read_text(), "x")

    def test_steps_run_once_a_day_not_at_every_session_start(self):
        self.release("1.0.0", {**self.v1, pu.UPGRADE_REL: STUB_STEPS})
        self.install()
        self.update()
        self.update()  # the same day: urgent releases only
        self.assertEqual((self.brain / "calls.txt").read_text(), "x")

    def test_a_kernel_without_the_steps_script_records_none(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.assertIsNone(self.update()["upgrade"])

    def test_a_crashing_steps_script_is_recorded_and_the_update_stands(self):
        self.release("1.0.0", {**self.v1, pu.UPGRADE_REL: "raise SystemExit('boom')\n"})
        self.install()
        r = self.update()
        self.assertEqual(r["result"], "up-to-date", r)
        self.assertEqual(len(r["upgrade"]["failed"]), 1)

    def test_steps_brought_by_todays_release_run_the_same_day(self):
        self.release("1.0.0", self.v1)
        self.install()
        self.release("1.0.1", {**self.v1, pu.UPGRADE_REL: STUB_STEPS})
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["upgrade"]["ran"][0]["id"], "stub")


class ShippedTextTest(unittest.TestCase):
    def test_updater_and_its_tests_have_no_placeholder_literal(self):
        # install.py fills every placeholder in shipped .py files: a literal key in the
        # updater would become the owner's value in a kit brain (code review 2026-11-04),
        # and in this file it broke the fresh install of 0.3.45 (Pangea CI, 2026-11-04)
        import re
        for path in (SCRIPT, Path(__file__)):
            self.assertIsNone(re.search(r"\{\{[A-Z_]+\}\}", path.read_text(encoding="utf-8")), path)


class PangeaConnectTest(PangeaBase):
    """`connect` (plan step 4): a brain installed before Pangea gets a kernel-lock.json
    built from the release it matches, so the next update merges its local edits."""

    def pre_pangea(self, conf=None):
        """A brain as the Mac brains are: kernel files, local edits, no lock, no pangea config."""
        self.release("1.0.0", self.v1)
        self.install()
        (self.brain / ".brain/kernel-lock.json").unlink()
        (self.brain / ".brain/config.md").write_text(
            CONFIG.replace("{CONF}", json.dumps({"timezone": "Europe/Rome", **(conf or {})})), encoding="utf-8")
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 1\n", "line 1 (mine)\n"), encoding="utf-8")
        (self.brain / "old.md").unlink()  # the owner dropped a kernel file
        self.commit_brain("pre-Pangea brain")

    def connect(self, **kw):
        kw.setdefault("values", {OWNER: "Tester"})
        kw.setdefault("repo", str(self.repo))
        return pu.connect(self.brain, env=GIT_ENV, **kw)

    def test_connect_without_the_signers_file_names_the_cause(self):
        self.pre_pangea()
        (self.brain / pu.SIGNERS).unlink()
        self.commit_brain("no signers, as the Mac brains are today")
        r = self.connect()
        self.assertIn(pu.SIGNERS, r["reason"])
        self.assertFalse((self.brain / pu.LOCK).exists())

    def test_connect_warns_when_nothing_starts_the_updater(self):
        self.pre_pangea()
        r = self.connect(dry_run=True)
        self.assertIn("migrate.py", " ".join(r["warnings"]), r)
        hook = self.brain / pu.START_HOOK
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("subprocess.Popen(['pangea_update.py', 'run'])\n", encoding="utf-8")
        self.commit_brain("the hook starts it")
        self.assertEqual(self.connect(dry_run=True)["warnings"], [])

    def test_connect_takes_the_newest_signed_release(self):
        self.pre_pangea()
        self.release("1.0.1", self.v1, key=None)
        r = self.connect(dry_run=True)
        self.assertEqual(r["version"], "1.0.0", r)

    def test_connect_refuses_an_unsigned_release_without_running_it(self):
        self.pre_pangea()
        marker = f"from pathlib import Path\nPath({str(self.tmp / 'RAN')!r}).write_text('x')\n" + STUB_INSTALL
        self.release("1.0.1", self.v1, key=None, install_text=marker)
        r = self.connect(version="1.0.1")
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("signature", r["reason"])
        self.assertFalse((self.tmp / "RAN").exists())
        self.assertFalse((self.brain / ".brain/kernel-lock.json").exists())

    def test_absent_kernel_file_is_added_unless_named_dropped(self):
        # Mac brains lack kernel files the master never applied (e.g. pangea_update.py itself)
        self.pre_pangea()
        r = self.connect(delay_hours=0)
        self.assertEqual(r["absent"], ["old.md"])
        self.assertNotIn("old.md", self.lock()["files"])
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        u = self.update()
        self.assertIn("old.md", u["added"], u)
        self.assertEqual(self.text("old.md"), "to be removed\n")

    def test_dropped_path_must_be_absent(self):
        self.pre_pangea()
        r = self.connect(dropped=["doc.md"])
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("doc.md", r["reason"])

    def test_a_seed_absent_at_connect_arrives_with_the_next_update(self):
        """Second review of 0.3.52: connect wrote a lock row for an absent seed, so the update took it
        for one the owner deleted and `journal/rules.md` never arrived."""
        self.pre_pangea()
        r = self.connect(delay_hours=0, dropped=["old.md"])
        self.assertEqual(r["result"], "connected", r)
        self.release("1.0.1", {**self.v1, "journal/rules.md": "# Local rules\n"})
        self.connect_and_update_seed_check()

    def connect_and_update_seed_check(self):
        u = self.update()
        self.assertEqual(u["result"], "updated", u)
        self.assertIn("journal/rules.md", u["added"], u)

    def test_a_seed_absent_at_connect_to_its_own_release_still_arrives(self):
        self.v1 = {**self.v1, "journal/rules.md": "# Local rules\n"}
        self.pre_pangea()
        (self.brain / "journal/rules.md").unlink()
        self.commit_brain("no local rules yet")
        r = self.connect(delay_hours=0, dropped=["old.md"])
        self.assertEqual(r["result"], "connected", r)
        self.assertNotIn("journal/rules.md", self.lock()["files"])
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 3\n"})
        self.connect_and_update_seed_check()

    def test_connect_writes_lock_then_update_merges_local_edits(self):
        self.pre_pangea()
        head0 = git(self.brain, "rev-parse", "HEAD")
        r = self.connect(delay_hours=0, dropped=["old.md"])
        self.assertEqual(r["result"], "connected", r)
        self.assertEqual(r["version"], "1.0.0")
        self.assertEqual(r["differs"], ["doc.md"])
        self.assertEqual(r["absent"], ["old.md"])
        lock = self.lock()
        self.assertEqual(lock["version"], "1.0.0")
        self.assertEqual(lock["values"][OWNER], "Tester")
        self.assertEqual(lock["values"][pu.ph("TIMEZONE")], "Europe/Rome")  # detected from the config
        self.assertNotIn(KV, lock["values"])
        self.assertEqual(lock["files"]["doc.md"], sha(DOC_V1.encode()))  # the release's text: an edit
        self.assertEqual(lock["seed"], ["journal/index.md"])
        pconf = pu.read_conf(self.brain)["pangea"]
        self.assertEqual(pconf, {"auto_update": True, "repo": str(self.repo), "delay_hours": 0})
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")
        self.assertNotEqual(git(self.brain, "rev-parse", "HEAD"), head0)
        self.assertIn("connected to Pangea 1.0.0", git(self.brain, "log", "-1", "--format=%s"))

        self.release("1.0.1", {**self.v1, "doc.md": DOC_V1.replace("line 10\n", "line 10 (kernel)\n"),
                               ".claude/hooks/a.py": "x = 2\n", "new.md": "new kernel file\n"})
        u = self.update()
        self.assertEqual(u["result"], "updated", u)
        self.assertEqual(u["merged"], ["doc.md"])
        self.assertIn("line 1 (mine)", self.text("doc.md"))
        self.assertIn("line 10 (kernel)", self.text("doc.md"))
        self.assertEqual(self.text(".claude/hooks/a.py"), "x = 2\n")
        self.assertIn("new.md", u["added"])
        self.assertFalse((self.brain / "old.md").exists())  # dropped by the owner: never re-added

    def test_dry_run_writes_nothing(self):
        self.pre_pangea()
        head0 = git(self.brain, "rev-parse", "HEAD")
        r = self.connect(dry_run=True)
        self.assertEqual(r["result"], "dry-run", r)
        self.assertEqual(r["differs"], ["doc.md"])
        self.assertFalse((self.brain / ".brain/kernel-lock.json").exists())
        self.assertNotIn("pangea", pu.read_conf(self.brain))
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head0)
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")

    def test_refused_when_connected_master_or_dirty(self):
        self.release("1.0.0", self.v1)
        self.install()
        r = self.connect()
        self.assertEqual(r["result"], "refused", r)
        self.assertIn("already connected", r["reason"])
        (self.brain / ".brain/kernel-lock.json").unlink()
        self.commit_brain("drop lock")
        cfg = self.brain / ".brain/config.md"
        cfg.write_text(cfg.read_text(encoding="utf-8") + "\nuncommitted\n", encoding="utf-8")
        r = self.connect()
        self.assertEqual(r["result"], "refused", r)
        self.assertIn("uncommitted", r["reason"])
        git(self.brain, "checkout", "-q", "--", ".brain/config.md")
        (self.brain / "doc.md").write_text("another session's edit\n", encoding="utf-8")
        r = self.connect()  # other paths do not block, and stay out of the commit
        self.assertEqual(r["result"], "connected", r)
        self.assertIn("doc.md", git(self.brain, "status", "--porcelain"))
        (self.brain / ".brain/kernel-lock.json").unlink()
        self.commit_brain("drop lock again")
        mark = self.brain / pu.MASTER_MARK
        mark.parent.mkdir(parents=True)
        mark.write_text("", encoding="utf-8")
        r = self.connect()
        self.assertEqual(r["result"], "refused", r)
        self.assertIn("master", r["reason"])

    def test_missing_placeholder_value_fails(self):
        self.pre_pangea()
        r = self.connect(values={})
        self.assertEqual(r["result"], "failed", r)
        self.assertIn(OWNER, r["reason"])
        self.assertFalse((self.brain / ".brain/kernel-lock.json").exists())

    def test_newest_release_by_default_or_the_one_asked(self):
        self.pre_pangea()
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"})
        r = self.connect(dry_run=True)
        self.assertEqual(r["version"], "1.0.1", r)
        self.assertEqual(sorted(r["differs"]), [".claude/hooks/a.py", "doc.md"])
        r = self.connect(version="1.0.0")
        self.assertEqual(r["result"], "connected", r)
        self.assertEqual(self.lock()["version"], "1.0.0")
        self.assertNotIn("delay_hours", pu.read_conf(self.brain)["pangea"])  # the kernel default applies

    def test_existing_pangea_keys_are_kept(self):
        self.pre_pangea(conf={"pangea": {"delay_hours": 12, "auto_update": False}})
        r = self.connect()
        self.assertEqual(r["result"], "connected", r)
        self.assertEqual(pu.read_conf(self.brain)["pangea"],
                         {"delay_hours": 12, "auto_update": True, "repo": str(self.repo)})


# A stub installer with profiles, as install.py layers them: a profile's files/ replace or add
# kernel files, its append/ fragments go at the end of kernel files.
_D = textwrap.dedent
PROFILE_INSTALL = STUB_INSTALL.replace(_D('''\
    def profiles():
        return []
'''), _D('''\
    def profiles():
        d = HERE / "profiles"
        return sorted(p.name for p in d.iterdir() if p.is_dir()) if d.is_dir() else []
''')).replace(_D('''\
    def render(values, profile=None):
        out = {}
        for p in sorted((HERE / "files").rglob("*")):
            if p.is_file():
                text = p.read_text(encoding="utf-8")
                for k, v in values.items():
                    text = text.replace(k, v)
                out[p.relative_to(HERE / "files").as_posix()] = text.encode("utf-8")
        return out, []
'''), _D('''\
    def _fill(text, values):
        for k, v in values.items():
            text = text.replace(k, v)
        return text

    def render(values, profile=None):
        layers = [HERE / "files"] + ([HERE / "profiles" / profile / "files"] if profile else [])
        out = {}
        for layer in layers:
            for p in sorted(layer.rglob("*")) if layer.is_dir() else []:
                if p.is_file():
                    out[p.relative_to(layer).as_posix()] = _fill(p.read_text(encoding="utf-8"), values).encode("utf-8")
        app = HERE / "profiles" / str(profile) / "append"
        for p in sorted(app.rglob("*")) if profile and app.is_dir() else []:
            if p.is_file():
                rel = p.relative_to(app).as_posix()
                base = out.get(rel, b"").decode("utf-8")
                out[rel] = (base + _fill(p.read_text(encoding="utf-8"), values)).encode("utf-8")
        return out, []
'''))

AGENTS_V1 = "# Agents\nline a\nline b\nline c\n"


class ReprofileTest(PangeaBase):
    """0.3.64 item 3: change the profile of an installed brain in place (work-brain was installed
    as personal by mistake). Same path as an update, at the brain's own version."""

    def setUp(self):
        super().setUp()
        self.v1 = {**self.v1, "agents.md": AGENTS_V1}
        self.profiles = {
            "personal": {"files": {"skills/career.md": "career\n", "skills/edited.md": "kit text\n",
                                   "doc.md": DOC_V1.replace("line 3\n", "line 3 (personal)\n")},
                         "append": {"agents.md": "## Personal\nrule\n"}},
            "company": {"files": {"skills/website.md": f"web for {OWNER}\n"}},
        }
        self.assertNotEqual(PROFILE_INSTALL, STUB_INSTALL)  # the stub really changed
        self.release("1.0.0", self.v1, install_text=PROFILE_INSTALL, profiles=self.profiles)

    def reprofile(self, profile, **kw):
        return pu.reprofile(self.brain, profile, now=self.now, env=GIT_ENV, **kw)

    def render(self, profile):
        inst = pu.load_installer(self.tmp / "rel-1.0.0")
        return inst.render({OWNER: "Tester", KV: "1.0.0"}, profile)[0]

    def test_no_profile_removes_untouched_profile_files_and_lists_edited_ones(self):
        self.install(profile="personal")
        (self.brain / "skills/edited.md").write_text("my notes\n", encoding="utf-8")
        self.commit_brain()
        r = self.reprofile(None)
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertEqual((r["from"], r["to"]), ("personal", None))
        self.assertFalse((self.brain / "skills/career.md").exists())
        self.assertIn("skills/career.md", r["removed"])
        self.assertEqual(self.text("skills/edited.md"), "my notes\n")
        self.assertEqual(r["kept"], ["skills/edited.md"])
        self.assertEqual(self.text("doc.md"), DOC_V1)
        self.assertEqual(self.text("agents.md"), AGENTS_V1)
        lock = self.lock()
        self.assertIsNone(lock["profile"])
        self.assertEqual(lock["version"], "1.0.0")
        self.assertNotIn("skills/edited.md", lock["files"])
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")
        self.assertIn("profile personal → none", git(self.brain, "log", "-1", "--format=%s"))
        self.assertIn("pangea-before-reprofile-v1.0.0", git(self.brain, "tag", "-l"))

    def test_result_matches_a_fresh_install_of_the_new_profile(self):
        self.install(profile="personal")
        r = self.reprofile("company")
        self.assertEqual(r["result"], "reprofiled", r)
        fresh = self.render("company")
        for rel, data in fresh.items():
            self.assertEqual((self.brain / rel).read_bytes(), data, rel)
        for rel in ("skills/career.md", "skills/edited.md"):
            self.assertFalse((self.brain / rel).exists(), rel)
        self.assertEqual(self.text("skills/website.md"), "web for Tester\n")
        lock = self.lock()
        self.assertEqual(lock["profile"], "company")
        self.assertEqual(lock["files"], {k: sha(v) for k, v in sorted(fresh.items())})
        self.assertEqual(lock["seed"], ["journal/index.md"])
        self.assertNotIn("held", lock)

    def test_from_no_profile_to_a_profile(self):
        self.install(profile=None)
        r = self.reprofile("personal")
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertEqual(self.text("skills/career.md"), "career\n")
        self.assertIn("## Personal", self.text("agents.md"))
        self.assertEqual(self.lock()["profile"], "personal")

    def test_owner_edit_merges_against_the_old_profile_text(self):
        self.install(profile="personal")
        agents = self.text("agents.md").replace("line a\n", "line a (mine)\n")
        (self.brain / "agents.md").write_text(agents, encoding="utf-8")
        self.commit_brain()
        r = self.reprofile(None)
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertEqual(r["merged"], ["agents.md"])
        self.assertEqual(self.text("agents.md"), AGENTS_V1.replace("line a\n", "line a (mine)\n"))
        self.assertEqual(self.lock()["files"]["agents.md"], sha(AGENTS_V1.encode()))

    def test_a_conflict_applies_nothing(self):
        self.install(profile="personal")
        (self.brain / "doc.md").write_text(DOC_V1.replace("line 3\n", "line 3 (mine)\n"), encoding="utf-8")
        self.commit_brain()
        head = git(self.brain, "rev-parse", "HEAD")
        lock = self.text(".brain/kernel-lock.json")
        r = self.reprofile(None)
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("doc.md", r["reason"])
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)
        self.assertEqual(self.text(".brain/kernel-lock.json"), lock)
        self.assertTrue((self.brain / "skills/career.md").exists())
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")

    def test_an_uncommitted_kernel_file_applies_nothing(self):
        self.install(profile="personal")
        (self.brain / ".claude/hooks/a.py").write_text("x = 9\n", encoding="utf-8")
        head = git(self.brain, "rev-parse", "HEAD")
        r = self.reprofile(None)
        self.assertEqual(r["result"], "failed", r)
        self.assertIn(".claude/hooks/a.py", r["reason"])
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)
        self.assertTrue((self.brain / "skills/career.md").exists())

    def test_an_uncommitted_file_leaving_the_kernel_is_kept_and_listed(self):
        self.install(profile="personal")
        (self.brain / "skills/career.md").write_text("draft\n", encoding="utf-8")
        r = self.reprofile(None)
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertEqual(self.text("skills/career.md"), "draft\n")
        self.assertIn("skills/career.md", r["kept"])

    def test_failing_tests_with_the_new_profile_apply_nothing(self):
        self.profiles["company"]["files"][".brain/evals/hooks/test_c.py"] = OWNER_TRIPS_TEST
        git(self.repo, "tag", "-d", "v1.0.0")
        self.release("1.0.0", self.v1, install_text=PROFILE_INSTALL, profiles=self.profiles)
        self.install(profile="personal")
        doc = self.text("doc.md").replace("line 1\n", "line 1 (mine)\n")
        (self.brain / "doc.md").write_text(doc, encoding="utf-8")
        self.commit_brain()
        head = git(self.brain, "rev-parse", "HEAD")
        r = self.reprofile("company")
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("tests fail", r["reason"])
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)

    def test_same_profile_is_refused(self):
        self.install(profile="personal")
        self.assertEqual(self.reprofile("personal")["result"], "refused")

    def test_unknown_profile_fails_and_changes_nothing(self):
        self.install(profile="personal")
        head = git(self.brain, "rev-parse", "HEAD")
        r = self.reprofile("gone")
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("gone", r["reason"])
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)

    def test_not_connected_or_master_is_refused(self):
        self.install(profile="personal")
        p = self.brain / "projects/brain-system/init-prompt-v0/kernel/kernel_export.py"
        p.parent.mkdir(parents=True)
        p.write_text("", encoding="utf-8")
        self.assertEqual(self.reprofile(None)["result"], "refused")
        p.unlink()
        (self.brain / ".brain/kernel-lock.json").unlink()
        self.assertEqual(self.reprofile(None)["result"], "refused")

    def test_dirty_lock_is_refused(self):
        self.install(profile="personal")
        with open(self.brain / ".brain/kernel-lock.json", "a", encoding="utf-8") as f:
            f.write("\n")
        self.assertEqual(self.reprofile(None)["result"], "refused")

    def test_works_with_auto_update_off_and_leaves_update_state_alone(self):
        self.install(profile="personal", conf={"pangea": {"auto_update": False, "repo": str(self.repo)}})
        state = self.brain / pu.RUNTIME / "state.json"
        state.parent.mkdir(parents=True)
        state.write_text('{"last_check": "2026-11-04", "applied": ["1.0.0"]}\n', encoding="utf-8")
        r = self.reprofile(None)
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertEqual(state.read_text(encoding="utf-8"), '{"last_check": "2026-11-04", "applied": ["1.0.0"]}\n')

    def test_unsigned_lock_release_is_never_used(self):
        self.install(profile="personal")
        git(self.repo, "tag", "-d", "v1.0.0")
        self.tag("v1.0.0", "1.0.0", key=None)
        r = self.reprofile(None)
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("signature", r["reason"])
        self.assertTrue((self.brain / "skills/career.md").exists())

    def test_auto_update_restore_point_is_never_moved(self):
        self.install(profile="personal")
        git(self.brain, "tag", "pangea-before-v1.0.0", "HEAD")
        mark = git(self.brain, "rev-parse", "pangea-before-v1.0.0")
        (self.brain / "note.md").write_text("n\n", encoding="utf-8")
        self.commit_brain()
        orig = pu.git

        def no_commit(cwd, *args, **kw):
            if args and args[0] == "commit":
                raise RuntimeError("git commit: refused")
            return orig(cwd, *args, **kw)
        pu.git = no_commit
        try:
            r = self.reprofile(None)
        finally:
            pu.git = orig
        self.assertEqual(r["result"], "failed", r)
        self.assertEqual(git(self.brain, "status", "--porcelain"), "")
        self.assertTrue((self.brain / "skills/career.md").exists())
        self.assertNotIn("pangea-before-reprofile-v1.0.0", git(self.brain, "tag", "-l"))
        self.assertEqual(git(self.brain, "rev-parse", "pangea-before-v1.0.0"), mark)
        self.assertEqual(self.reprofile(None)["result"], "reprofiled")
        self.assertEqual(git(self.brain, "rev-parse", "pangea-before-v1.0.0"), mark)

    def test_revert_restores_the_old_profile_and_it_can_run_again(self):
        self.install(profile="personal")
        self.assertEqual(self.reprofile(None)["result"], "reprofiled")
        git(self.brain, "revert", "--no-edit", "HEAD")
        self.assertEqual(self.lock()["profile"], "personal")
        self.assertEqual(self.text("skills/career.md"), "career\n")
        self.assertEqual(self.reprofile(None)["result"], "reprofiled")
        self.assertFalse((self.brain / "skills/career.md").exists())

    def test_one_journal_line_when_today_page_exists(self):
        self.install(profile="personal")
        page = self.brain / "journal/2026/11/2026-11-05.md"
        page.parent.mkdir(parents=True)
        page.write_text("# Day\n\n## Goal\n\n- g\n\n## Log\n\n- first (observed).\n\n## Closing\n", encoding="utf-8")
        (self.brain / "skills/edited.md").write_text("my notes\n", encoding="utf-8")
        self.commit_brain("journal")
        r = self.reprofile(None)
        log = page.read_text(encoding="utf-8").split("## Log")[1].split("## Closing")[0]
        self.assertEqual(log.count("Pangea"), 1, log)
        self.assertIn("personal → none", log)
        self.assertIn("skills/edited.md", log)
        self.assertIn(r["commit"], log)

    # review and mutation fixes (2026-11-11) ---------------------------------
    def rerelease(self, **kw):
        git(self.repo, "tag", "-d", "v1.0.0")
        self.release("1.0.0", self.v1, install_text=PROFILE_INSTALL, profiles=self.profiles, **kw)

    def journal_page(self):
        page = self.brain / "journal/2026/11/2026-11-05.md"
        page.parent.mkdir(parents=True)
        page.write_text("# Day\n\n## Goal\n\n- g\n\n## Log\n\n- first (observed).\n\n## Closing\n", encoding="utf-8")
        self.commit_brain("journal")
        return page

    def log_of(self, page):
        return page.read_text(encoding="utf-8").split("## Log")[1].split("## Closing")[0]

    def test_last_json_is_neither_written_nor_changed_and_log_row_is_marked(self):
        self.install(profile="personal")
        last = self.brain / pu.RUNTIME / "last.json"
        r = self.reprofile(None)
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertFalse(last.exists())
        rows = [json.loads(x) for x in (self.brain / pu.RUNTIME / "log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["cmd"], "reprofile")
        self.assertEqual(rows[0]["result"], "reprofiled")
        git(self.brain, "revert", "--no-edit", "HEAD")
        last.write_text('{"result": "updated"}\n', encoding="utf-8")
        self.assertEqual(self.reprofile(None)["result"], "reprofiled")
        self.assertEqual(last.read_text(encoding="utf-8"), '{"result": "updated"}\n')

    def test_failed_manifest_check_applies_nothing_and_is_logged(self):
        self.install(profile="personal")
        self.rerelease(broken=True)
        page = self.journal_page()
        head = git(self.brain, "rev-parse", "HEAD")
        r = self.reprofile(None)
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("manifest check failed", r["reason"])
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)
        self.assertTrue((self.brain / "skills/career.md").exists())
        self.assertIn("reprofile", (self.brain / pu.RUNTIME / "log.jsonl").read_text(encoding="utf-8"))
        self.assertIn("Pangea profile personal → none not applied", self.log_of(page))

    def test_unfilled_placeholder_applies_nothing(self):
        lead = pu.ph("LEAD")
        self.profiles["company"]["files"]["skills/lead.md"] = f"lead {lead}\n"
        self.rerelease()
        self.install(profile="personal")
        head = git(self.brain, "rev-parse", "HEAD")
        r = self.reprofile("company")
        self.assertEqual(r["result"], "failed", r)
        self.assertIn(lead, r["reason"])
        self.assertEqual(git(self.brain, "rev-parse", "HEAD"), head)
        self.assertTrue((self.brain / "skills/career.md").exists())
        self.assertFalse((self.brain / "skills/lead.md").exists())

    def test_owner_deleted_old_profile_file_is_neither_removed_nor_kept(self):
        self.install(profile="personal")
        (self.brain / "skills/career.md").unlink()
        self.commit_brain()
        r = self.reprofile(None)
        self.assertEqual(r["result"], "reprofiled", r)
        self.assertNotIn("skills/career.md", r["kept"])
        self.assertNotIn("skills/career.md", r["removed"])
        self.assertFalse((self.brain / "skills/career.md").exists())
        self.assertNotIn("skills/career.md", self.lock()["files"])

    def test_failed_run_writes_one_reprofile_journal_line(self):
        self.install(profile="personal")
        page = self.journal_page()
        r = self.reprofile("gone")
        self.assertEqual(r["result"], "failed", r)
        log = self.log_of(page)
        self.assertEqual(log.count("Pangea"), 1, log)
        self.assertIn("Pangea profile personal → gone not applied", log)
        self.assertIn("brain unchanged", log)
        self.assertNotIn("auto-update", log)

    def test_refused_run_writes_no_journal_line(self):
        self.install(profile="personal")
        page = self.journal_page()
        self.assertEqual(self.reprofile("personal")["result"], "refused")
        self.assertNotIn("Pangea", self.log_of(page))

    def test_untrusted_release_is_still_logged(self):
        self.install(profile="personal")
        git(self.repo, "tag", "-d", "v1.0.0")
        self.tag("v1.0.0", "1.0.0", key=None)
        page = self.journal_page()
        r = self.reprofile(None)
        self.assertEqual(r["result"], "failed", r)
        rows = (self.brain / pu.RUNTIME / "log.jsonl").read_text(encoding="utf-8")
        self.assertIn("reprofile", rows)
        self.assertIn("Pangea profile", self.log_of(page))

    def test_lock_committed_while_the_release_is_fetched_defers(self):
        # an auto-update (or another reprofile) commits a new lock between reprofile's read and its baseline
        self.install(profile="personal")
        orig = pu.extract

        def racing(repo, tag, dest, env=None):
            lock = self.lock()
            lock["values"]["{{" "RACE" "}}"] = "x"
            (self.brain / ".brain/kernel-lock.json").write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
            self.commit_brain("kernel: concurrent update")
            return orig(repo, tag, dest, env)
        pu.extract = racing
        try:
            r = self.reprofile(None)
        finally:
            pu.extract = orig
        self.assertEqual(r["result"], "deferred", r)
        self.assertEqual(git(self.brain, "log", "-1", "--format=%s").strip(), "kernel: concurrent update")
        self.assertEqual(self.lock()["profile"], "personal")
        self.assertTrue((self.brain / "skills/career.md").exists())

    def test_a_second_reprofile_keeps_the_first_restore_point(self):
        self.install(profile="personal")
        first = git(self.brain, "rev-parse", "HEAD").strip()
        self.assertEqual(self.reprofile("company")["result"], "reprofiled")
        orig = pu.git

        def no_commit(cwd, *args, **kw):
            if args and args[0] == "commit":
                raise RuntimeError("git commit: refused")
            return orig(cwd, *args, **kw)
        pu.git = no_commit
        try:
            self.assertEqual(self.reprofile(None)["result"], "failed")
        finally:
            pu.git = orig
        tags = git(self.brain, "tag", "-l", "pangea-before-reprofile-*").split()
        self.assertEqual(len(tags), 1, tags)
        self.assertEqual(git(self.brain, "rev-parse", tags[0] + "^{commit}").strip(), first)
        self.assertEqual(self.reprofile(None)["result"], "reprofiled")
        self.assertEqual(len(git(self.brain, "tag", "-l", "pangea-before-reprofile-*").split()), 2)

    def test_unreadable_lock_fails_without_a_traceback(self):
        self.install(profile="personal")
        (self.brain / ".brain/kernel-lock.json").write_text("{not json", encoding="utf-8")
        self.commit_brain()
        r = self.reprofile(None)
        self.assertEqual(r["result"], "failed", r)
        self.assertIn("unreadable", r["reason"])

    def test_update_still_writes_last_json(self):
        self.install(profile="personal")
        self.release("1.0.1", {**self.v1, ".claude/hooks/a.py": "x = 2\n"}, install_text=PROFILE_INSTALL,
                     profiles=self.profiles)
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        last = (self.brain / pu.RUNTIME / "last.json").read_text(encoding="utf-8")
        self.assertTrue(last.endswith("\n"))
        self.assertEqual(json.loads(last)["to"], "1.0.1")
        self.assertEqual(self.lock()["profile"], "personal")  # update keeps the brain's profile
        self.assertEqual(self.text("skills/career.md"), "career\n")

    def test_update_lists_an_edited_file_the_kernel_drops(self):
        self.install(profile="personal")
        (self.brain / "old.md").write_text("my edit\n", encoding="utf-8")
        self.commit_brain()
        page = self.journal_page()
        v2 = {k: v for k, v in self.v1.items() if k != "old.md"}
        self.release("1.0.1", v2, install_text=PROFILE_INSTALL, profiles=self.profiles)
        r = self.update()
        self.assertEqual(r["result"], "updated", r)
        self.assertEqual(r["kept"], ["old.md"])
        self.assertEqual(self.text("old.md"), "my edit\n")
        self.assertNotIn("old.md", self.lock()["files"])
        self.assertIn("kept as edited by the owner", self.log_of(page))

    def test_command_line(self):
        self.install(profile="personal")
        with self.assertRaises(SystemExit):
            pu.main(["reprofile", "--root", str(self.brain)])  # one of --profile / --no-profile
        with self.assertRaises(SystemExit):
            pu.main(["reprofile", "--profile", "company", "--no-profile", "--root", str(self.brain)])
        orig = pu.reprofile
        seen = []
        pu.reprofile = lambda root, profile, **kw: seen.append(profile) or {"result": "reprofiled"}
        self.addCleanup(setattr, pu, "reprofile", orig)
        self.assertEqual(pu.main(["reprofile", "--no-profile", "--root", str(self.brain)]), 0)
        pu.reprofile = lambda root, profile, **kw: seen.append(profile) or {"result": "failed"}
        self.assertEqual(pu.main(["reprofile", "--profile", "company", "--root", str(self.brain)]), 1)
        self.assertEqual(seen, [None, "company"])


if __name__ == "__main__":
    unittest.main()
