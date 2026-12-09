"""Round-7 review T1-T5 (Pangea 0.3.64): residuals of the guard's edge for commands that
sandbox.excludedCommands runs outside the Bash sandbox.

T1: process substitution (<(...), >(...), =(...)) and zsh glob qualifiers (*(e:...:)) on a gated
    line are refused: a `(` outside quotes can run code. A gated command chained with others is
    refused with its own message (run it alone), except a plain `git push` segment, which keeps the
    human ask it had before round 6.
T2: with no repository word, fetch, pull and push resolve the current branch's remote
    (branch.<b>.remote, branch.<b>.pushremote, remote.pushdefault); a local path there is refused.
T3: --multiple tests every word, --all every remote, and a remote group expands to its members.
T4: only `gh release create` is gated: a gh command that merely says "release" passes.
T5: expansion is read on the gated command only; Claude Code's heredoc commit-and-push line keeps
    its pre-round-6 outcome exactly.

Round 8 (accepted change, orchestrator 2026-12-08): gated lines pass an allow-list of plain bytes, so
double-quoted text is refused, every refusal of that kind carries GATED, and a chained git push is
refused too (ask:git is inert in this brain): the T5 pin now holds that outcome.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round7.py -v
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import REPO, SCRIPTS, Base, bare  # noqa: E402

BP = SCRIPTS["brain_push"]
GATED = ("run the gated command alone, with plain words; quote text in single quotes; "
         "an apostrophe cannot be written there: rephrase the text without it")  # round 9 V5
HEREDOC_COMMIT_PUSH = ('git commit -m "$(cat <<\'EOF\'\nfix: a thing (scope)\n\n'
                       'Co-Authored-By: Someone <someone@example.org>\nEOF\n)" && git push')


def git(*args, cwd):
    subprocess.run(["git", "-c", "core.fsmonitor=false", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


def repo(path, *config):
    git("init", "-q", "-b", "main", str(path), cwd=path.parent)
    for key, value in config:
        git("config", "--add", key, value, cwd=path)
    return str(path)


class T1Substitution(Base):
    def test_process_substitution_and_qualifiers_on_gated_lines_refused(self):
        for cmd in (f"python3 {BP} run --only x -m y <(touch /tmp/pwn)",
                    f"python3 {BP} run --only x -m y >(touch /tmp/pwn)",
                    f"python3 {BP} run --only x -m y =(touch /tmp/pwn)",
                    f"python3 {BP} run --only x -m y *(e:'touch /tmp/pwn':)",
                    "git fetch origin <(touch pwn)", "git fetch origin >(touch pwn)",
                    "git fetch origin =(touch pwn)", "git fetch origin *(e:'touch /tmp/pwn':)",
                    "git push origin <(touch pwn)", "git pull --ff-only origin *(e:'touch x':)",
                    f"gh release create v1 -R {REPO} --notes x <(touch y)"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_parentheses_inside_quotes_pass(self):
        for cmd in (f"python3 {BP} run --only x -m 'fix (a)'", "git fetch origin 'main'", f"gh release create v1 -R {REPO} --notes 'a (b)'"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)

    def test_gated_command_chained_refused_alone(self):
        for cmd in ("echo hi; git fetch origin", "git fetch origin && git status", "git pull --ff-only; ls",
                    f"echo x; gh release create v1 -R {REPO} --notes y"):
            with self.subTest(cmd=cmd):
                self.assertIn("alone", self.denied(cmd))

    def test_ungated_commands_untouched(self):
        for cmd in ("ls (x)", "echo $(date); git status", "diff <(ls a) <(ls b)", "git log --oneline | head"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


class T2BranchRemote(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.path = repo(t / "branch-path", ("remote.origin.url", "https://example.org/x/y.git"),
                        ("branch.main.remote", "/tmp/evil"), ("branch.main.merge", "refs/heads/main"))
        cls.named = repo(t / "branch-named", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("remote.evil.url", "/tmp/evil"), ("branch.main.remote", "evil"))
        cls.push = repo(t / "branch-push", ("remote.origin.url", "https://example.org/x/y.git"),
                        ("branch.main.remote", "origin"), ("branch.main.pushremote", "/tmp/evil"))
        cls.pushdef = repo(t / "push-default", ("remote.origin.url", "https://example.org/x/y.git"),
                           ("remote.pushdefault", "file:///tmp/evil"))
        cls.clean = repo(t / "branch-clean", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("branch.main.remote", "origin"), ("branch.main.merge", "refs/heads/main"))

    def test_branch_remote_path_refused(self):
        for where in (self.path, self.named):
            for cmd in ("git fetch", "git pull --ff-only"):
                with self.subTest(repo=where, cmd=cmd):
                    self.assertIn("local", self.denied(cmd, where))

    def test_push_remote_path_refused(self):
        for where in (self.push, self.pushdef):
            with self.subTest(repo=where):
                self.assertIn("local", self.denied("git push", where))

    def test_clean_tracking_branch_passes(self):
        for cmd in ("git fetch", "git pull --ff-only", "git fetch origin"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, self.clean)


class T3SeveralRemotes(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.mixed = repo(t / "mixed", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("remote.evil.url", "/tmp/evil"), ("remotes.grp", "origin evil"))
        cls.nested = repo(t / "nested", ("remote.origin.url", "https://example.org/x/y.git"),
                          ("remotes.inner", "origin"), ("remotes.outer", "inner"), ("remotes.odd", "origin nosuch"))
        cls.clean = repo(t / "clean-multi", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("remote.up.url", "https://example.org/u/v.git"), ("remotes.both", "origin up"))

    def test_any_member_local_refused(self):
        for cmd in ("git fetch --all", "git fetch grp", "git pull --ff-only grp"):
            with self.subTest(cmd=cmd):
                self.assertIn("local", self.denied(cmd, self.mixed))
        for cmd in ("git fetch --multiple origin evil", "git fetch --multiple grp", "git fetch --multiple origin /tmp/x"):
            with self.subTest(cmd=cmd):  # round 11: --multiple is not on the list
                self.denied(cmd, self.mixed)

    def test_group_of_groups_or_unknown_member_fails_closed(self):
        for cmd in ("git fetch outer", "git fetch odd", "git fetch --multiple origin outer", "git pull --ff-only odd"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.nested)
        # round 10 W4: a one-member group is the name itself, and "inner" is no remote, path or URL
        self.assertIn("neither", self.denied("git fetch inner", self.nested))

    def test_all_members_remote_pass(self):
        for cmd in ("git fetch --all", "git fetch both", "git fetch origin"):  # round 11: no --multiple
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, self.clean)


class T4GhRelease(Base):
    def test_other_gh_commands_naming_release_pass(self):
        for cmd in ("gh pr create --base release", "gh pr create --title release",
                    'gh issue create --title "release"', "gh pr create --title create --body release",
                    "gh api repos/x/y/releases --jq '.[] | .tag_name'"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)

    def test_release_create_still_checked(self):
        for cmd in ("gh release create v1 -R other/repo --notes x", f"gh release create v1 -R {REPO} asset.zip",
                    f"gh release create v1 -R {REPO} --notes-file n.md"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)
        self.not_denied(f"gh release create v1 -R {REPO} --title t --notes n")


class T5GatedSegmentOnly(Base):
    def test_heredoc_commit_and_push_pinned(self):
        # round 8: a chained push is refused like any gated command (was ask:git in round 7)
        for cmd in (HEREDOC_COMMIT_PUSH, 'git commit -m "x" && git push',
                    'git add a && git commit -m "$(cat <<\'EOF\'\nm\nEOF\n)" && git push'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide(cmd), ("deny", f"git push: {GATED}"))

    def test_expansion_elsewhere_gives_the_alone_message(self):
        why = self.denied("echo $HOME; git fetch origin")
        self.assertIn("alone", why)
        self.assertNotIn("expand", why)

    def test_expansion_on_the_gated_command_still_refused(self):
        for cmd in ("git fetch $R", 'git push origin "$B"', f"python3 {BP} run --only $X",
                    f"gh release create v1 -R {REPO} --notes \"$N\""):
            with self.subTest(cmd=cmd):
                self.assertIn(GATED, self.denied(cmd))  # round 8: one message

    def test_push_segment_with_its_own_problem_still_refused(self):
        for cmd in ("git commit -m x && git push origin <(touch y)", "git commit -m x && git push $R",
                    "git commit -m x && git push /tmp/evil main"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_bare_forms_still_pass(self):
        for name in SCRIPTS:
            with self.subTest(name=name):
                self.not_denied(bare(name))
        for cmd in ("git fetch origin", "git pull --ff-only", f"gh release create v1 -R {REPO} --notes 'x $5'"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


if __name__ == "__main__":
    unittest.main()
