"""Round-8 review U1-U3 (Pangea 0.3.64): the gate on lines the sandbox runs outside the sandbox
becomes an allow-list.

U1: a gated line passes only as one simple command of plain bytes: outside single quotes only
    [A-Za-z0-9 _./:@=+,%~-] and spaces, single-quoted spans closed and on one line, ASCII only.
    Everything else gets one message. A chained git push is refused too (round-7 pin changed).
U2: long options of fetch, pull and push are known options, expanded by unique prefix like git;
    unknown or ambiguous ones are refused.
U3: remotes are read with -z and split on newlines only; a repository word is a configured remote,
    a group of plain remotes, or a https://, ssh:// or user@host: URL; anything else is refused.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round8.py -v
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import REPO, SCRIPTS, Base, bare  # noqa: E402

BP = SCRIPTS["brain_push"]
GATED = "run the gated command alone, with plain words; quote text in single quotes"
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


class U1AllowList(Base):
    def test_tricks_on_gated_lines_refused_with_one_message(self):
        for cmd in ("git push origin main *(e:'touch /tmp/pwn':)", "git push origin =(touch x)",
                    "git fetch origin > ~/.zshrc", "git fetch origin 'x;cmd' 2>~/.zshenv",
                    "touch ~/x && git push origin main", "touch ~/x; gi\\t push origin main",
                    "git push origin maïn", HEREDOC_COMMIT_PUSH, 'git commit -m "x" && git push',
                    "git push origin {main,dev}", "git fetch origin ma?n", "git fetch origin 'a\nb'",
                    "git fetch origin \"main\"", "git fetch origin ma\\in", "git fetch origin !x",
                    "git fetch origin main # c", "git fetch 'unclosed",
                    f"python3 {BP} run --only x -m y <(touch /tmp/pwn)", f"python3 {BP} run -m \"a\"",
                    f"python3 {BP} run -m 'café'", f"python3 {BP} check 2>&1",
                    f"gh release create v1 -R {REPO} --notes \"x\"", f"gh release create v1 -R {REPO} --notes x;ls"):
            with self.subTest(cmd=cmd):
                self.assertIn(GATED, self.denied(cmd))

    def test_ordinary_forms_pass(self):
        for cmd in ("git push", "git push origin main", "git fetch origin", "git pull --ff-only",
                    "git fetch --no-tags https://github.com/x/y.git main",
                    f"python3 {BP} run --only a/b.md -m 'text, with: punctuation (ok)'",
                    f"gh release create v0.3.64 -R {REPO} --title 'Pangea 0.3.64' --notes 'a; b (c) $5'",
                    "git fetch origin refs/heads/main:refs/remotes/origin/main", "git push origin +main:main"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)
        for name in SCRIPTS:
            with self.subTest(name=name):
                self.not_denied(bare(name))

    def test_sandboxed_and_ungated_lines_untouched(self):
        for cmd in ('git ls-remote "$U"', "git clone /tmp/r $TMPDIR/r && ls", "echo $(date); git status",
                    "gh pr create --title 'r (x)' && echo ok", "diff <(ls a) <(ls b)"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


class U2LongOptions(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.mixed = repo(t / "u2-mixed", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("remote.evil.url", "/tmp/evil"))

    def test_unknown_or_ambiguous_long_options_refused(self):
        for cmd in ("git fetch --frobnicate origin", "git fetch --no-frob origin", "git pull --ff-onl --x origin",
                    "git fetch --p origin", "git pull --strat=evil origin main", "git push --frobnicate origin main", "git fetch --s origin"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)

    def test_prefixes_refused(self):
        """Round 11: options by exact spelling only; a prefix git would expand is refused."""
        for cmd in ("git fetch --mult origin evil", "git fetch --multi origin evil", "git fetch --multip origin evil",
                    "git fetch --upload-p=touch origin", "git fetch --no-ta origin", "git fetch --prune-t origin",
                    "git pull --ff-o", "git fetch --dep=1 origin"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.mixed)
        for cmd in ("git pull --rebase origin main", "git push --force-with-lease origin main"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


class U2MergeStrategy(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.twohead = repo(cls.f.tmp / "u2-twohead", ("remote.origin.url", "https://example.org/x/y.git"),
                           ("pull.twohead", "evil"))

    def test_only_builtin_strategies_pass(self):
        for cmd in ("git pull --strategy=evil origin main", "git pull --strategy-option=x -s evil origin main",
                    "git pull -s evil origin main", "git pull -sevil origin main", "git pull -qs evil origin main",
                    "git pull --strategy evil origin main"):
            with self.subTest(cmd=cmd):
                self.assertIn("strategy", self.denied(cmd))
        for s in ("ort", "recursive", "resolve", "octopus", "ours", "subtree"):
            with self.subTest(s=s):
                self.not_denied(f"git pull --strategy={s} origin main")
                self.denied(f"git pull -s {s} origin main")  # round 11: short -s not on the list
        self.denied("git pull -X ours origin main")  # round 11: short -X not on the list
        self.not_denied("git pull --strategy-option=theirs origin main")

    def test_strategy_set_in_repository_config_refused(self):
        self.denied("git pull --ff-only origin main", self.twohead)


class U3Resolution(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.r = repo(t / "u3", ("remote.origin.url", "https://example.org/x/y.git"),
                     ("remote.gh.url", "git@github.com:x/y.git"), ("remote.sshr.url", "ssh://host/x.git"),
                     ("remote.http.url", "https://example.org/a/b.git"), ("remotes.both", "origin gh"))
        cls.spaced = repo(t / "u3-spaced", ("remote.origin.url", "https://example.org/x/y.git"),
                          ("remote.a b.url", "https://example.org/z.git"))
        cls.dotted = repo(t / "u3-dotted", ("remote.origin.url", "https://example.org/x/y.git"),
                          ("remote.my.remote.url", "/tmp/evil"))
        cls.colon = repo(t / "u3-colon", ("remote.origin.url", "https://example.org/x/y.git"),
                         ("remote.x:y.url", "/tmp/evil"))
        cls.push = repo(t / "u3-push", ("remote.origin.url", "https://example.org/x/y.git"),
                        ("remote.origin.pushurl", "/tmp/evil"), ("branch.main.remote", "origin"))

    def test_unknown_words_fail_closed(self):
        for cmd in ("git fetch nosuch", "git fetch --multiple origin nosuch", "git pull --ff-only nosuch main",
                    "git fetch http://example.org/x.git", "git fetch git://example.org/x.git", "git fetch ext::sh"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.r)

    def test_known_forms_pass(self):
        for cmd in ("git fetch origin", "git fetch gh", "git fetch sshr", "git fetch both", "git fetch --all",
                    "git fetch https://example.org/q.git main", "git fetch ssh://host/q.git", "git fetch git@host:q.git",
                    "git fetch", "git pull --ff-only"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, self.r)

    def test_remote_name_with_whitespace_refused(self):
        for cmd in ("git fetch --all", "git fetch"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.spaced)
        self.denied("git fetch 'a b'", self.spaced)

    def test_names_with_dots_or_colons_resolved(self):
        self.assertIn("local", self.denied("git fetch my.remote", self.dotted))
        self.assertIn("local", self.denied("git fetch x:y", self.colon))

    def test_push_url_resolved_for_default_push(self):
        self.assertIn("local", self.denied("git push", self.push))


if __name__ == "__main__":
    unittest.main()
