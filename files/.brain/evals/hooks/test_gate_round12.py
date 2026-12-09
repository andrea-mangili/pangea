"""Round-12 review Y2-Y5 (Pangea 0.3.64): the gate reads all repository state git acts on.

1. Config by allow-list: in a repository other than the brain root, every key of the writable scopes
   (local, worktree) is on a safe list, some with their values; includes are read as keys, so any
   include is refused (Y3, Y4). In the brain root, whose .git/config the sandbox denies writing, the
   worktree scope is still judged.
2. No legacy remotes: .git/remotes and .git/branches hold no entry, .git/modules none either, and every
   remote reached, the default origin included, has a url (Y2).
3. A push with no target in another folder (`git -C <brain> push`, an excludedCommands form) resolves
   the default push remote and passes when its URLs are allowed (Y5).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round12.py -v
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import Base  # noqa: E402
from test_gate_round8 import repo  # noqa: E402

HTTPS = "https://example.org/{}.git"
PLAIN_BRAIN_KEYS = (("core.repositoryformatversion", "0"), ("core.filemode", "true"), ("core.bare", "false"),
                ("core.logallrefupdates", "true"), ("core.ignorecase", "true"), ("core.precomposeunicode", "true"),
                ("remote.origin.url", HTTPS.format("brain-a")), ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"),
                ("branch.main.vscode-merge-base", "origin/main"), ("branch.main.remote", "origin"),
                ("branch.main.merge", "refs/heads/main"))


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class Y2LegacyRemotes(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.branches = repo(t / "y2-branches")
        (Path(cls.branches) / ".git/branches").mkdir(exist_ok=True)
        (Path(cls.branches) / ".git/branches/origin").write_text("/abs/evil\n", encoding="utf-8")
        cls.remotes = repo(t / "y2-remotes")
        (Path(cls.remotes) / ".git/remotes").mkdir(exist_ok=True)
        (Path(cls.remotes) / ".git/remotes/origin").write_text("URL: /abs/evil\n", encoding="utf-8")
        cls.empty = repo(t / "y2-empty")
        cls.push_only = repo(t / "y2-pushurl", ("remote.p.pushurl", HTTPS.format("p")), ("branch.main.remote", "p"))

    def test_legacy_remote_files_refused(self):
        for cwd in (self.branches, self.remotes):
            for cmd in ("git fetch", "git pull --ff-only", "git ls-remote", "git fetch origin"):
                with self.subTest(cwd=cwd, cmd=cmd):
                    self.denied(cmd, cwd)

    def test_default_origin_without_url_refused(self):
        for cmd in ("git fetch", "git pull --ff-only"):
            with self.subTest(cmd=cmd):
                self.assertIn("local", self.denied(cmd, self.empty))

    def test_remote_without_url_refused(self):
        for cmd in ("git fetch p", "git fetch", "git pull --ff-only"):
            with self.subTest(cmd=cmd):
                self.assertIn("no url", self.denied(cmd, self.push_only))


class Y3Y4ConfigAllowList(Base):
    BAD = (("filter.x.smudge", "touch /tmp/pwn"), ("merge.x.driver", "touch /tmp/pwn"),
           ("submodule.x.update", "!touch /tmp/pwn"), ("gpg.program", "/tmp/pwn"), ("gpg.ssh.program", "/tmp/pwn"),
           ("diff.x.textconv", "/tmp/pwn"), ("core.hooksPath", "/tmp/h"), ("include.path", "/tmp/inc"),
           ("includeIf.gitdir:/.path", "/tmp/inc"), ("core.fsmonitor", "/tmp/pwn"), ("credential.helper", "!/tmp/pwn"),
           ("core.sshCommand", "/tmp/pwn"), ("fetch.recurseSubmodules", "true"), ("pull.rebase", "interactive"),
           ("branch.main.rebase", "interactive"), ("remote.origin.tagopt", "--upload-pack=/tmp/pwn"),
           ("remote.origin.uploadpack", "/tmp/pwn"), ("url./abs/evil.insteadOf", "https://example.org/"),
           ("protocol.allow", "always"), ("alias.fetch", "!touch /tmp/pwn"))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.bad = {}
        for k, (key, value) in enumerate(cls.BAD):
            cls.bad[key] = repo(t / f"y4-{k}", ("remote.origin.url", HTTPS.format("o")),
                                ("branch.main.remote", "origin"), (key, value))
        cls.wt = repo(t / "y3-worktree", ("remote.origin.url", HTTPS.format("o")), ("branch.main.remote", "origin"),
                      ("extensions.worktreeConfig", "true"))
        git("config", "--worktree", "core.sshCommand", "touch /tmp/pwn", cwd=cls.wt)
        cls.modules = repo(t / "y4-modules", ("remote.origin.url", HTTPS.format("o")), ("branch.main.remote", "origin"))
        (Path(cls.modules) / ".git/modules/sub").mkdir(parents=True)
        cls.brain_a = repo(t / "brain-a", *PLAIN_BRAIN_KEYS)
        cls.brain_b = repo(t / "brain-b", *PLAIN_BRAIN_KEYS, ("extensions.worktreeconfig", "true"),
                         ("pull.rebase", "true"), ("push.autoSetupRemote", "true"), ("remote.origin.tagopt", "--no-tags"))

    def test_y3_worktree_scope_read(self):
        for cmd in ("git fetch", "git fetch origin", "git pull --ff-only", "git push origin main"):
            with self.subTest(cmd=cmd):
                self.assertIn("core.sshcommand", self.denied(cmd, self.wt))

    def test_y4_unlisted_keys_refused(self):
        for key, cwd in self.bad.items():
            for cmd in ("git fetch origin", "git pull --ff-only", "git push origin main"):
                with self.subTest(key=key, cmd=cmd):
                    self.denied(cmd, cwd)

    def test_y4_submodule_git_dirs_refused(self):
        self.assertIn("modules", self.denied("git fetch origin", self.modules))

    def test_brain_like_configs_pass(self):
        for cwd in (self.brain_a, self.brain_b):
            for cmd in ("git fetch", "git fetch origin", "git pull --ff-only", "git fetch --all"):
                with self.subTest(cwd=cwd, cmd=cmd):
                    self.not_denied(cmd, cwd)

    def test_unsafe_config_unit(self):
        u = self.g.shell_guard.unsafe_config
        for key, value in (("remote.a.b.url", "x"), ("remote.o.tagopt", "--no-tags"), ("branch.f/x.rebase", "merges"),
                           ("pull.ff", "only"), ("remotes.grp", "a b"), ("push.default", "Simple"),
                           ("extensions.worktreeconfig", "true")):
            with self.subTest(key=key):
                self.assertFalse(u(key, value))
        for key, value in (("remote.o.tagopt", "-x"), ("remote.o.vcs", "x"), ("pull.rebase", "i"), ("pull.ff", None),
                           ("core.editor", "vi"), ("branch.main.rebase", "interactive"), ("extensions.x", "y"),
                           ("core", "x")):
            with self.subTest(key=key):
                self.assertTrue(u(key, value))


class RootChecks(Base):
    """The brain root keeps its local-scope exemption (the sandbox denies writing its .git/config and
    hooks); its worktree scope, legacy remote files and submodule git dirs are still judged."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        brain_keys = PLAIN_BRAIN_KEYS + (
            ("core.sshCommand", "ssh -o HostName=ssh.github.com -o Port=443 -o HostKeyAlias=github.com"),
            ("credential.https://github.com.helper", ""), ("credential.https://github.com.helper", "!gh auth git-credential"))
        cls.brain = repo(t / "root-brain", *brain_keys)
        cls.wt = repo(t / "root-wt", *brain_keys, ("extensions.worktreeConfig", "true"))
        git("config", "--worktree", "core.sshCommand", "touch /tmp/pwn", cwd=cls.wt)
        cls.legacy = repo(t / "root-legacy", *brain_keys)
        (Path(cls.legacy) / ".git/branches").mkdir(exist_ok=True)
        (Path(cls.legacy) / ".git/branches/x").write_text("/abs/evil\n", encoding="utf-8")
        cls.mods = repo(t / "root-modules", *brain_keys)
        (Path(cls.mods) / ".git/modules/sub").mkdir(parents=True)

    def runs(self, r):
        return self.g.shell_guard.repo_runs_programs(r, r)

    def test_brain_own_config_passes_in_root(self):
        self.assertIsNone(self.runs(self.brain))

    def test_root_worktree_legacy_and_modules_refused(self):
        self.assertIn("core.sshcommand", self.runs(self.wt))
        self.assertIn("branches", self.runs(self.legacy))
        self.assertIn("modules", self.runs(self.mods))

    def test_brain_config_outside_root_refused(self):
        self.assertIn("core.sshcommand", self.g.shell_guard.repo_runs_programs(self.f.root, self.brain))


class Y5PushInAnotherBrain(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        allow = [e for e in cls.f.cfg["guards"]["git_push_allow"] if "/" in e]
        cls.url = allow[0].replace("*", "other-brain") if allow else None
        cls.ok = repo(t / "y5-ok", ("remote.origin.url", cls.url or HTTPS.format("x")), ("branch.main.remote", "origin"),
                      ("branch.main.merge", "refs/heads/main"))
        cls.other = repo(t / "y5-other", ("remote.origin.url", HTTPS.format("stranger")), ("branch.main.remote", "origin"))
        # the fixture folder name holds spaces; a gated line takes plain words, so -C gets a link without them
        cls.links = Path(tempfile.mkdtemp(prefix="r12y5"))
        for name in ("ok", "other"):
            (cls.links / name).symlink_to(getattr(cls, name))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.links, ignore_errors=True)
        super().tearDownClass()

    def test_default_push_with_allowed_url_passes(self):
        if not self.url:
            self.skipTest("no URL pattern in guards.git_push_allow")
        self.not_denied(f"git -C {self.links}/ok push")
        self.not_denied("git push", self.ok)

    def test_default_push_elsewhere_refused(self):
        self.assertIn("may push to", self.denied(f"git -C {self.links}/other push"))


if __name__ == "__main__":
    unittest.main()
