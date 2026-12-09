"""Round-11 review X1-X3, X5 (Pangea 0.3.64): the gate closes the classes, not the inputs.

1. Options of fetch, pull, push and ls-remote on a line that runs outside the sandbox are an
   allow-list by exact spelling; a value is attached with `=`; -m/--multiple is refused (X1).
2. Remote URLs, push URLs and repository words pass only in a network form (https://, ssh://,
   user@host:), host and user starting with a letter or digit; no disk heuristics (X2).
3. Fail closed: git output read as bytes; a name, member or URL that is not printable ASCII is
   refused; an exception while judging a gated Bash line denies it (X3).
4. A group member is expanded only when it is a group of two or more (X5).

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round11.py -v
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import Base  # noqa: E402
from test_gate_round8 import repo  # noqa: E402

HTTPS = "https://example.org/{}.git"


class Options(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.r = repo(cls.f.tmp / "x1", ("remote.origin.url", HTTPS.format("o")), ("remote.evil.url", "/abs/evil"),
                     ("branch.main.remote", "origin"))

    def test_x1_multiple_refused(self):
        for cmd in ("git fetch -m origin evil", "git fetch -qm origin evil", "git fetch --multiple origin evil",
                    "git fetch -mq origin evil"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.r)

    def test_unlisted_options_refused(self):
        for cmd in ("git fetch --mult origin", "git fetch --upload-pack=x origin", "git fetch -j 4 origin",
                    "git fetch --depth 3 origin", "git fetch -qx origin", "git pull -s ort origin main",
                    "git pull -X ours origin main", "git pull -S origin main", "git pull --gpg-sign origin main",
                    "git pull --rebase=interactive origin main", "git pull --strategy=evil origin main",
                    "git pull -j -sevil origin main", "git pull -rmerges origin main", "git pull -rq origin main",
                    "git pull --recurse-submodules origin main", "git push -o x origin main",
                    "git push --repo=origin", "git fetch --jobs=0 origin", "git fetch -j0 origin"):
            with self.subTest(cmd=cmd):
                self.assertIn("not on the guard's list", self.denied(cmd))

    def test_ordinary_forms_pass(self):
        for cmd in ("git fetch", "git pull --rebase origin main", "git pull -j4 origin main", "git pull -r origin main",
                    "git fetch -qvj4 origin", "git fetch --all -p", "git pull --ff-only", "git push",
                    "git push -u origin main", "git pull --strategy=ort origin main", "git fetch --depth=3 origin",
                    "git pull --strategy-option=theirs origin main", "git push --force-with-lease=main:abc123 origin main",
                    "git fetch origin -- main", "git pull --rebase=merges origin main"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)


class NetworkForms(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.sub = repo(t / "x2", ("remote.origin.url", "sub/d:x"))
        cls.rel = repo(t / "x2-rel", ("remote.origin.url", "../other"))
        cls.dash_ssh = repo(t / "x2-dash", ("remote.origin.url", "ssh://-oProxyCommand=touch/x"))
        cls.dash_scp = repo(t / "x2-scp", ("remote.origin.url", "-oProxyCommand=x@host:p"))
        cls.dash_host = repo(t / "x2-host", ("remote.origin.url", "git@-host:p"))
        cls.push = repo(t / "x2-push", ("remote.origin.url", HTTPS.format("o")), ("remote.origin.pushurl", "x/y:z"))
        cls.ok = repo(t / "x2-ok", ("remote.origin.url", "git@github.com:x/y.git"),
                      ("remote.s.url", "ssh://git@host.example:22/x.git"), ("remote.h.url", HTTPS.format("h")))

    def test_x2_non_network_urls_refused(self):
        for cwd in (self.sub, self.rel, self.dash_ssh, self.dash_scp, self.dash_host, self.push):
            for cmd in ("git fetch origin", "git fetch", "git pull --ff-only"):
                with self.subTest(cwd=cwd, cmd=cmd):
                    self.assertIn("local repository", self.denied(cmd, cwd))

    def test_dash_host_or_user_words_refused(self):
        for cmd in ("git fetch ssh://-oProxyCommand=touch/x", "git fetch -oProxyCommand=x@host:p",
                    "git fetch git@-host:p", "git fetch ssh://git@-host/x"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.ok)

    def test_network_forms_pass(self):
        for cmd in ("git fetch origin", "git fetch s", "git fetch h", "git fetch", "git fetch --all",
                    "git fetch https://example.org/q.git main", "git fetch ssh://git@host.example/q.git",
                    "git fetch git@github.com:q/r.git"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd, self.ok)

    def test_network_url_unit(self):
        sg = self.g.shell_guard
        for u in ("https://github.com/a/b.git", "https://h", "ssh://h/x", "ssh://u@h:22/x", "git@github.com:a/b"):
            with self.subTest(u=u):
                self.assertTrue(sg.network_url(u))
        for u in ("sub/d:x", "/abs", "file:///x", "../x", "ssh://-o/x", "-o@h:p", "u@-h:p", "u@h:/x",
                  "http://h/x", "git://h/x", "ssh://h", "https://h/é", "ext::sh -c x", "u@h:"):
            with self.subTest(u=u):
                self.assertFalse(sg.network_url(u))


class FailClosed(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.ff = repo(t / "x3", ("remote.origin.url", HTTPS.format("o")), ("remote.a.url", HTTPS.format("a")))
        # a group value that is not UTF-8 (git config stores bytes)
        cfg = Path(cls.ff) / ".git" / "config"
        cfg.write_bytes(cfg.read_bytes() + b"[remotes]\n\th = a origin \xff\n")
        cls.nonascii = repo(t / "x3-na", ("remote.origin.url", HTTPS.format("o")),
                            ("remote.caf\u00e9.url", "/abs/evil"))

    def test_x3_non_utf8_group_refused_not_raised(self):
        self.assertIn("printable ASCII", self.denied("git fetch h", self.ff))

    def test_non_ascii_remote_name_refused(self):
        self.denied("git fetch", self.nonascii)

    def test_exception_in_the_judge_denies_a_gated_line(self):
        g = self.g
        out = []
        saved = (g.decide_bash, g.read_stdin_json, g.respond, g.emit)
        try:
            def boom(*a, **k):
                raise ValueError("planted")
            g.decide_bash = boom
            g.respond = lambda ev, d, r: out.append((d, r))
            g.emit = lambda obj: out.append(("emit", obj))
            for cmd, want in (("git fetch origin", "deny"), ("gh release view v1", "deny"),
                              ("python3 .claude/skills/daily-journal/scripts/brain_push.py check", "deny"),
                              ("ls -la", "emit")):
                out.clear()
                g.read_stdin_json = lambda: {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                             "tool_input": {"command": cmd}, "cwd": str(self.f.root)}
                with self.subTest(cmd=cmd):
                    g.main()
                    self.assertEqual(out[0][0], want, out)
        finally:
            g.decide_bash, g.read_stdin_json, g.respond, g.emit = saved


class X5MemberGroups(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.r = repo(cls.f.tmp / "x5", ("remote.origin.url", HTTPS.format("o")), ("remote.a.url", HTTPS.format("a")),
                     ("remotes.a", "origin"), ("remotes.g", "origin a"),
                     ("remotes.big", "origin a"), ("remotes.outer", "origin big"))

    def test_one_member_group_member_is_a_plain_remote(self):
        self.not_denied("git fetch g", self.r)

    def test_member_that_is_a_bigger_group_refused(self):
        self.assertIn("group", self.denied("git fetch outer", self.r))


if __name__ == "__main__":
    unittest.main()
