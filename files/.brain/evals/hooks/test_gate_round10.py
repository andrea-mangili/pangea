"""Round-10 review W1, W2, W4, W5 (Pangea 0.3.64), on the remote resolution of the gate.

W1: group members split as git splits them, on " \\t\\n" only; a member holding other whitespace
    or a control character is refused.
W2: a name git takes by default (no repository word) is never expanded as a group: it is judged
    as a remote, else a path on disk, else a URL.
W4: a group expands only with two or more members, or under --multiple (git cmd_fetch); with one
    member git uses the name itself.
W5: a short-option cluster ending in a required-value option (fetch -vj 4) takes the next word.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_gate_round10.py -v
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


class W1GroupSplit(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.vt = repo(t / "w1-vt", ("remote.origin.url", HTTPS.format("o")), ("remote.a.url", HTTPS.format("a")),
                      ("remote.b.url", HTTPS.format("b")), ("remote.a\x0bb.url", "/abs/evil"),
                      ("remotes.g", "a\x0bb origin"))
        cls.ok = repo(t / "w1-ok", ("remote.origin.url", HTTPS.format("o")), ("remote.a.url", HTTPS.format("a")),
                      ("remotes.g", "a\torigin\n a"))

    def test_member_with_other_whitespace_refused(self):
        for cmd in ("git fetch g", "git fetch --multiple g", "git pull --ff-only g main"):
            with self.subTest(cmd=cmd):
                self.denied(cmd, self.vt)

    def test_members_split_on_space_tab_newline(self):
        sg = self.g.shell_guard
        self.assertEqual(sg._group(self.ok, "g"), ["a", "origin", "a"])
        self.not_denied("git fetch g", self.ok)


class W2DefaultNotExpanded(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.r = repo(t / "w2", ("remote.origin.url", HTTPS.format("o")), ("remote.a.url", HTTPS.format("a")),
                     ("branch.main.remote", "x"), ("remotes.x", "origin a"))
        subprocess.run(["git", "init", "-q", "--bare", "x"], cwd=cls.r, check=True, capture_output=True)

    def test_default_name_checked_on_disk(self):
        for cmd in ("git fetch", "git pull --ff-only"):
            with self.subTest(cmd=cmd):
                self.assertIn("local", self.denied(cmd, self.r))
        self.assertIn("local", self.g.shell_guard.local_repository("ls-remote", [], self.r) or "")


class W4SingleMemberGroup(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        t = cls.f.tmp
        cls.r = repo(t / "w4", ("remote.origin.url", HTTPS.format("o")), ("remote.ev.url", "/abs/evil"),
                     ("remotes.origin", "ev"), ("remotes.d", "origin"), ("remotes.z", "origin"))
        (Path(cls.r) / "d").mkdir()

    def test_one_member_group_is_the_name_itself(self):
        self.not_denied("git fetch origin", self.r)  # git fetches remote origin, not ev
        self.not_denied("git pull --ff-only origin main", self.r)

    def test_multiple_refused(self):
        self.denied("git fetch --multiple origin", self.r)  # round 11: --multiple not on the list

    def test_one_member_group_name_judged_as_path_or_url(self):
        self.assertIn("local", self.denied("git fetch d", self.r))
        self.assertIn("neither", self.denied("git fetch z", self.r))


class W5ClusterValue(Base):
    """Round 11: a cluster is listed flag letters plus at most an attached -j<N> (or pull's -r)."""

    def test_cluster_value_attached_only(self):
        self.not_denied("git fetch -vj4 origin")
        self.assertIn("local", self.denied("git fetch -vj4 /abs/evil"))
        for cmd in ("git fetch -vj 4 origin", "git pull -vj /abs/evil main", "git push -qo x origin",
                    "git fetch -vj4x origin"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)


if __name__ == "__main__":
    unittest.main()
