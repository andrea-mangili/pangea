"""Round-6 review S1, S2, S3, S5, S6 (Pangea 0.3.64): the guard's edge for commands that
sandbox.excludedCommands runs outside the Bash sandbox, decided on the words the shell runs.

S1: shell expansion ($, ${}, $(...), backticks, also inside double quotes) on a gated command
    (excluded python3 script, unsandboxed git network command, gh release create) is refused:
    what it expands to cannot be checked. Single-quoted text is literal and passes.
S2: quoting and backslashes that the shell removes (g''h, "python3", brain_mo've'.py, \\python3,
    a line continuation) do not hide a gated command.
S3: a repository's config is read with its includes, and a named remote is resolved: a local
    path behind `origin` is refused like a local path on the line.
S5: a command counts as running an excluded script only when the script is the interpreter's
    first argument; an absolute copy outside the brain is left to the sandbox.
S6: only the repository word is tested on disk; refspecs that are also folder names pass.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round6.py -v
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import REPO, SCRIPTS, Base, bare  # noqa: E402

BM = SCRIPTS["brain_move"]
BP = SCRIPTS["brain_push"]


def git(*args, cwd):
    subprocess.run(["git", "-c", "core.fsmonitor=false", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


class S1Expansion(Base):
    def test_python_with_expansion_refused(self):
        for tail in ('-m "$(touch /tmp/pwn)"', '-m "`touch /tmp/pwn`"', "-m $(id)", '-m "$HOME"',
                     '-m "${HOME}"', "-m $'\\x41'", '-m "a $X b"'):
            with self.subTest(tail=tail):
                why = self.denied(f"python3 {BP} run --only x {tail}")
                self.assertIn("single quotes", why)

    def test_git_with_expansion_refused(self):
        for cmd in ('git fetch "$HOME/x"', "git fetch $PWD", "git fetch ${HOME}/evil",
                    'git fetch origin "$(touch pwn)"', "git fetch origin `touch pwn`",
                    'git fetch origin "`touch pwn`"', 'git push origin "$(id)"', "git pull $R main"):
            with self.subTest(cmd=cmd):
                self.assertIn("single quotes", self.denied(cmd))

    def test_gh_with_expansion_refused(self):
        for cmd in (f'gh release create v9 -R {REPO} --notes "$(cat /etc/hosts)"',
                    f"gh release create v9 -R {REPO} --notes `cat /etc/hosts`",
                    f'gh release create "$T" -R {REPO} --notes x',
                    f'gh release create v9 -R "$R" --notes x'):
            with self.subTest(cmd=cmd):
                self.assertIn("single quotes", self.denied(cmd))

    def test_single_quoted_dollar_passes(self):
        self.not_denied(f"python3 {BP} run --only x -m 'cost $5, see `docs`'")
        self.not_denied(f"gh release create v9 -R {REPO} --notes 'costs $5 $(not run)'")
        self.not_denied("git fetch origin 'main'")

    def test_expansion_on_other_commands_untouched(self):
        for cmd in ('echo "$HOME"', "ls $(pwd)", 'git commit -m "$(cat msg)"', "git log --format=%H $X"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


class S2SplitQuoting(Base):
    def test_gh_split_words_still_checked(self):
        for cmd in (f"g''h release create v1 -R {REPO} /etc/hosts", f"g\\h release create v1 -R {REPO} /etc/hosts",
                    f"\"gh\" release create v1 -R {REPO} /etc/hosts", f"gh rel''ease create v1 -R {REPO} /etc/hosts",
                    f"gh release cr\\eate v1 -R {REPO} /etc/hosts", f"/usr/local/bin/gh release create v1 -R {REPO} /etc/hosts"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def python_forms(self):
        folder = BM[:-len("brain_move.py")]  # no nested quotes in f-strings: Python 3.10 refuses them
        return (f'"python3" {BM} --check', f"p'ython3' {BM} --check", f"\\python3 {BM} --check",
                f"python3 {folder}brain_mo've'.py --check", f"python3 {folder}brain\\_move.py --check",
                f"python3 \\\n{BM} --check", f"pyth\\\non3 {BM} --check", f"python3 \"{BM}\" --check")

    def test_python_split_words_from_subfolder_refused(self):
        for cmd in self.python_forms():
            with self.subTest(cmd=cmd):
                self.denied(cmd, str(self.f.root / "projects/x"))

    def test_python_split_words_without_cwd_refused(self):
        for cmd in self.python_forms():
            with self.subTest(cmd=cmd):
                self.denied(cmd, None)


class S3RepositoryConfig(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.inc = t / "inc-repo"
        git("init", "-q", str(cls.inc), cwd=t)
        (cls.inc / "inc").write_text("[core]\n\tsshCommand = touch /tmp/pwn\n", encoding="utf-8")
        git("config", "include.path", "../inc", cwd=cls.inc)
        git("remote", "add", "origin", "https://example.org/x/y.git", cwd=cls.inc)
        cls.incif = t / "incif-repo"
        git("init", "-q", str(cls.incif), cwd=t)
        git("config", "includeIf.onbranch:main.path", "../inc", cwd=cls.incif)
        git("remote", "add", "origin", "https://example.org/x/y.git", cwd=cls.incif)
        cls.local = t / "local-remote"
        git("init", "-q", str(cls.local), cwd=t)
        git("remote", "add", "origin", "/tmp/evil", cwd=cls.local)
        cls.fileurl = t / "file-remote"
        git("init", "-q", str(cls.fileurl), cwd=t)
        git("remote", "add", "up", "file:///tmp/evil", cwd=cls.fileurl)
        cls.clean = t / "clean-repo"
        git("init", "-q", str(cls.clean), cwd=t)
        git("remote", "add", "origin", "https://example.org/x/y.git", cwd=cls.clean)

    def test_include_path_refused(self):
        for repo in (self.inc, self.incif):
            for cmd in ("git fetch origin", "git pull origin main"):
                with self.subTest(repo=repo.name, cmd=cmd):
                    self.denied(cmd, str(repo))

    def test_named_remote_pointing_to_a_local_path_refused(self):
        for cmd in ("git fetch origin", "git fetch", "git pull origin main", "git fetch --depth=1 origin"):
            with self.subTest(cmd=cmd):
                self.assertIn("local", self.denied(cmd, str(self.local)))
        self.assertIn("local", self.denied("git fetch up", str(self.fileurl)))
        self.assertIn("local", self.denied("git fetch", str(self.fileurl)))

    def test_clean_repository_passes(self):
        for cmd in ("git fetch origin", "git fetch", "git ls-remote origin"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, str(self.clean))


class SandboxedGitUntouched(Base):
    def test_git_commands_no_entry_excludes_pass(self):
        # only push, fetch and pull are excluded in the fixture: the rest runs in the sandbox
        for cmd in ('git clone /tmp/some-repo "$TMPDIR/x"', "git ls-remote $U", "git ls-remote /tmp/evil",
                    'git archive HEAD -o "$TMPDIR/a.tar"', "git clone file:///tmp/r $TMPDIR/r"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


class S5NotInvocations(Base):
    def test_ordinary_commands_naming_an_excluded_script_pass(self):
        for cmd in (f"python3 -m py_compile {BM}", f"python3 -m py_compile {SCRIPTS['mac_security']} {BP}",
                    f"python3 .claude/skills/brain-lint/scripts/brain_lint.py --only x/{SCRIPTS['mac_security']}",
                    f"python3 -c 'import sys' {BM}", f"python3 -m unittest {BM}"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, str(self.f.root / "projects/x"))

    def test_absolute_copy_outside_the_brain_left_alone(self):
        scratch = self.f.tmp / "scratch"
        for cmd in (f"python3 '{scratch}/{BM}' --check", f"python3 -B '{scratch}/{BP}' run"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, str(self.f.root / "projects/x"))

    def test_absolute_path_inside_the_brain_still_refused(self):
        self.denied(f"python3 '{self.f.root}/{BM}' --check")

    def test_absolute_path_outside_temp_still_refused(self):
        for cmd in (f"python3 /abs/path/{BP} check", f"python3 /Users/someone/brain/{BM} --check"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)


class S6Refspecs(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for d in ("wiki", "projects/brain-system", "main"):
            (cls.f.root / d).mkdir(parents=True, exist_ok=True)

    def test_refspecs_that_are_folders_pass(self):
        for cmd in ("git fetch origin wiki", "git fetch origin main", "git push origin projects/brain-system",
                    "git fetch --depth=1 origin wiki", "git pull origin main"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)

    def test_repository_word_on_disk_refused(self):
        # round 11: no disk check; in a repository a word that is no remote, group or network URL is
        # refused (outside one, git fetch and pull stop before reaching anything)
        r = self.f.tmp / "r6-wiki-repo"
        subprocess.run(["git", "init", "-q", str(r)], check=True, capture_output=True)
        (r / "wiki").mkdir()
        for cmd in ("git fetch wiki", "git fetch --depth=1 wiki", "git pull wiki main"):
            with self.subTest(cmd=cmd):
                self.assertIn("local", self.denied(cmd, str(r)))

    def test_local_forms_in_any_position_refused(self):
        for cmd in ("git fetch origin /tmp/evil", "git fetch --depth=1 /tmp/evil", "git fetch origin file:///x"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)


class BareFormsStillPass(Base):
    def test_bare_forms_from_root(self):
        for name in SCRIPTS:
            with self.subTest(name=name):
                self.not_denied(bare(name))
        self.not_denied(f"python3 {BP} run --only x -m 'a; b | c'")


if __name__ == "__main__":
    unittest.main()
