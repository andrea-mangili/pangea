"""Round-9 review V3-V5 (Pangea 0.3.64), on the round-8 allow-list gate.

V3: a name that is both a remote and a remote group: git fetch and pull take the group, so every
    member's url and pushurl is checked; a group that names itself ends.
V4: a short option with an optional value (pull -r, -S, -j) takes only an attached value, as git's
    PARSE_OPT_OPTARG does; it never swallows the next word (a hidden -s strategy or repository).
V5: an apostrophe cannot be written on a gated line; the refusal says so.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round9.py -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import SCRIPTS, Base  # noqa: E402
from test_gate_round8 import repo  # noqa: E402

BP = SCRIPTS["brain_push"]


class V3GroupBeforeRemote(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.shadow = repo(t / "v3-shadow", ("remote.origin.url", "https://example.org/x/y.git"),
                          ("remote.ev.url", "/abs/evil"), ("remotes.origin", "ev origin"))
        cls.shadow_ev = repo(t / "v3-shadow-ev", ("remote.origin.url", "https://example.org/x/y.git"),
                             ("remote.ev.url", "/abs/evil"), ("remote.ok.url", "https://example.org/ok.git"),
                             ("remotes.origin", "ev ok"))  # round 10 W4: two members
        cls.nested = repo(t / "v3-nested", ("remote.origin.url", "https://example.org/x/y.git"),
                          ("remote.gh.url", "git@github.com:x/y.git"), ("remotes.inner", "gh"),
                          ("remotes.outer", "origin inner"))
        cls.shadow_push = repo(t / "v3-pushurl", ("remote.origin.url", "https://example.org/x/y.git"),
                               ("remote.ev.url", "https://example.org/ev.git"),
                               ("remote.ev.pushurl", "/abs/evil"), ("remote.ok.url", "https://example.org/ok.git"),
                               ("remotes.origin", "ev ok"))  # round 10 W4: two members
        cls.self_group = repo(t / "v3-self", ("remote.origin.url", "https://example.org/x/y.git"),
                              ("remotes.origin", "origin origin"), ("remotes.loop", "loop origin"))  # round 10 W4: two members
        cls.clean = repo(t / "v3-clean", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("remote.gh.url", "git@github.com:x/y.git"), ("remotes.both", "origin gh"))

    def test_group_shadowing_a_remote_is_checked(self):
        for cmd in ("git fetch origin", "git pull --ff-only origin main"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.shadow)  # the spec setup: also a member that is a group
                self.assertIn("local", self.denied(cmd, self.shadow_ev))
        self.denied("git fetch --multiple origin", self.shadow_ev)  # round 11: --multiple not on the list

    def test_group_member_pushurl_is_checked(self):
        self.assertIn("local", self.denied("git fetch origin", self.shadow_push))

    def test_member_that_is_a_group_refused(self):
        """git runs a child fetch per member and expands a member group again: refused, own name included."""
        for cwd, cmd in ((self.self_group, "git fetch origin"), (self.self_group, "git fetch loop"),
                         (self.nested, "git fetch outer"), (self.shadow, "git fetch origin")):
            with self.subTest(cmd=cmd, cwd=cwd):
                self.assertIn("group", self.denied(cmd, cwd))
        # round 10 W4: a one-member group is the name itself, and "inner" is no remote, path or URL
        self.assertIn("neither", self.denied("git fetch inner", self.nested))

    def test_group_of_known_remotes_passes(self):
        for cmd in ("git fetch origin", "git fetch both", "git pull --ff-only both main", "git fetch"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, self.clean)


class V4OptionalValueShortOptions(Base):
    """Round 11 replaced the value tables with an allow-list: an option takes no next word, values
    go after '=' (or, for -j, attached), so no value can hide a strategy or a repository word."""

    def test_optional_value_short_option_hides_no_strategy(self):
        for cmd in ("git pull -j -sevil origin main", "git pull -j -s evil origin main",
                    "git pull -S -sevil origin main", "git pull -r -sevil origin main",
                    "git pull -jS -sevil origin main", "git pull --jobs -s evil origin main",
                    "git pull -q -j -s evil origin main"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_attached_values_and_builtin_strategies_pass(self):
        for cmd in ("git pull -j4 --strategy=ort origin main", "git pull --jobs=4 --strategy=ort origin main",
                    "git pull --rebase=merges origin main", "git pull -r origin main", "git fetch -j4 origin",
                    "git fetch --jobs=4 origin"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)
        for cmd in ("git pull -j4 -s ort origin main", "git pull -rmerges origin main", "git pull -S origin main",
                    "git pull -o x origin main", "git fetch -j 4 origin"):
            with self.subTest(cmd=cmd):  # round 11: not on the list
                self.denied(cmd)

    def test_optional_value_short_option_hides_no_repository(self):
        for cmd in ("git pull -j /abs/evil main", "git pull --jobs /abs/evil main", "git pull -S /abs/evil main"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)
        for cmd in ("git pull -j4 /abs/evil main", "git pull --jobs=4 /abs/evil main"):
            with self.subTest(cmd=cmd):
                self.assertIn("local", self.denied(cmd))

    def test_options_take_no_next_word(self):
        sg = self.g.shell_guard
        self.assertEqual(sg.git_words(["-j", "4", "origin"], "fetch"), ["4", "origin"])
        self.assertEqual(sg.git_words(["-j", "/abs/evil", "main"], "pull"), ["/abs/evil", "main"])
        self.assertEqual(sg.git_words(["--", "-x"], "fetch"), ["-x"])


class V5Apostrophe(Base):
    def test_refusal_names_the_apostrophe(self):
        for cmd in (f"python3 {BP} run --only a.md -m 'fix l'\\''audit'",
                    f'python3 {BP} run --only a.md -m "fix l\'audit"', "git fetch origin l\\'x"):
            with self.subTest(cmd=cmd):
                self.assertIn("apostrophe", self.denied(cmd))


if __name__ == "__main__":
    unittest.main()
