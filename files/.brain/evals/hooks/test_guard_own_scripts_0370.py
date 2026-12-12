"""memory-write-guard, Pangea 0.3.70: two reports from a connected brain.

1. Excluded scripts were matched by file name alone, so a brain's own `outreach/scripts/research_fetch.py`
   was refused. They are matched by path now; the excluded script itself, its copies and its `..` and
   symlink spellings stay refused in any form but the bare one.
2. The body of a quoted heredoc read by `python3 <path>.py` is input, not commands: the delete check
   skips it, and only in that exact shape.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_guard_own_scripts_0370.py -v
"""
from __future__ import annotations

import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import SCRIPTS, Base  # noqa: E402

DEL = "rm " + "-rf /Users/someone/data"


class OwnScripts(Base):
    OWN = "outreach/scripts/research_fetch.py"

    def setUp(self):
        self.root = self.f.root
        for name in ("research_fetch", "brain_move"):
            self.put(SCRIPTS[name], f"# the kernel's {name}\n")
        self.put(self.OWN, "# the brain's own script, same file name\n")

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        self.addCleanup(p.unlink, missing_ok=True)
        return p

    def link(self, rel, target):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, p)
        self.addCleanup(p.unlink, missing_ok=True)

    def test_an_own_script_with_an_excluded_name_runs_in_any_form(self):
        for cmd in (f"python3 {self.OWN} --all", f"python3 -B {self.OWN} --all", f"python3 ./{self.OWN} | head -3",
                    f"python3 '{self.root}/{self.OWN}' --all", f"python3 {self.OWN} && ls"):
            with self.subTest(cmd=cmd):
                self.not_denied(cmd)
        self.not_denied("python3 scripts/research_fetch.py", str(self.root / "outreach"))

    def test_the_excluded_script_keeps_its_rule_beside_the_own_one(self):
        rel = SCRIPTS["research_fetch"]
        self.not_denied(f"python3 {rel} scrape x")
        for cmd in (f"python3 {rel} -B scrape x", f"python3 -B {rel} x", f"python3 {rel} x | head",
                    f"python3 {self.OWN} && python3 {rel} x", f"python3 {self.OWN} ; python3 {rel} x"):
            with self.subTest(cmd=cmd):
                self.denied(cmd)
        self.denied(f"python3 {rel} x", str(self.root / "outreach"))

    def test_dotdot_and_absolute_spellings_of_the_excluded_script_refused(self):
        rel = SCRIPTS["research_fetch"]
        for path in (f"./{rel}", f"outreach/../{rel}", f"outreach/scripts/../../{rel}", f"'{self.root}/{rel}'",
                     f"{os.path.dirname(rel)}/../scripts/research_fetch.py"):
            with self.subTest(path=path):
                self.denied(f"python3 {path} x")
        self.denied(f"python3 ../{rel} x", str(self.root / "outreach"))

    def test_copies_refused(self):
        same = (self.root / SCRIPTS["research_fetch"]).read_text(encoding="utf-8")
        self.put("projects/x/research_fetch.py", same)
        self.denied("python3 projects/x/research_fetch.py x")
        # a tree that repeats the excluded path: from that folder the bare form would run it unsandboxed
        self.put(f"projects/x/{SCRIPTS['research_fetch']}", "# edited copy\n")
        self.denied(f"python3 projects/x/{SCRIPTS['research_fetch']} x")
        self.denied(f"python3 {SCRIPTS['research_fetch']} x", str(self.root / "projects/x"))

    def test_symlinks_to_the_excluded_script_refused(self):
        self.link("projects/y/research_fetch.py", self.root / SCRIPTS["research_fetch"])
        self.denied("python3 projects/y/research_fetch.py x")
        self.link("projects/z", self.root / SCRIPTS["research_fetch"].rsplit("/", 1)[0])
        self.denied("python3 projects/z/research_fetch.py x")

    def test_an_excluded_path_linked_to_an_own_script_is_still_the_excluded_one(self):
        (self.root / SCRIPTS["brain_move"]).unlink()
        own = self.put("outreach/scripts/brain_move.py", "# own\n")
        self.link(SCRIPTS["brain_move"], own)
        self.denied(f"python3 {SCRIPTS['brain_move']} x | head")
        self.denied("python3 outreach/scripts/brain_move.py x")

    def test_what_cannot_be_told_apart_is_refused(self):
        self.denied("python3 outreach/scripts/missing/research_fetch.py x")   # no such file
        self.denied(f"python3 {self.OWN} x", None)                            # unknown folder
        self.put(".claude/skills/other/scripts/research_fetch.py", "# in the protected tree\n")
        self.denied("python3 .claude/skills/other/scripts/research_fetch.py x | head")
        self.denied(f"cd projects/x && python3 {self.OWN} x")                 # the folder moves on the line


class ScriptHeredocBody(Base):
    H = "python3 -B ~/.claude/skills/handoff/scripts/handoff.py write --slug a-b --topic "

    def test_a_body_read_by_a_script_is_not_a_delete(self):
        for head in (self.H + "'x'", self.H + '"x"', self.H + '"issue #3: it\'s (a; b)"', "python3 tools/x.py"):
            for body in (f"The line {DEL} isn't run\n", f"{DEL}\n", f"a\n\n  {DEL} `x` $(y) \"\n"):
                with self.subTest(head=head, body=body):
                    self.assertIsNone(self.decide(f"{head} <<'EOF'\n{body}EOF")[0])
        self.assertIsNone(self.decide(f'python3 x.py "a #1" <<"EOF"\n{DEL}\nEOF\n')[0])

    def test_every_other_reader_is_scanned(self):
        for head in ("bash", "sh", "zsh", "bash -s", "python3 -", "python3 -c 'x #'", "python3", "python3 -B",
                     "python3 -m x.py", "ssh host", "xargs -I{} sh -c '{}'", "env python3 x.py 'a #1'",
                     "sudo python3 x.py 'a #1'", "X=1 python3 x.py 'a #1'", "bash x.py", "python3 x.py \\'",
                     "python3 x.py #", "python3 x.py ; bash", "python3 x.py | bash", "python3 x.py && sh",
                     "python3 x.py $'a' ; bash", 'python3 x.py "$(bash)"', "python3 x.py `sh`"):
            with self.subTest(head=head):
                self.assertEqual(self.decide(f"{head} <<'EOF'\n{DEL}\nEOF")[0], "ask:delete")

    def test_a_script_outside_the_brain_and_the_skills_is_scanned(self):
        for path in ("/tmp/x.py", "~/x.py", "../x.py", "tools/../../x.py", "~/.claude/skills/../x.py"):
            with self.subTest(path=path):
                self.assertEqual(self.decide(f"python3 {path} 'a #1' <<'EOF'\n{DEL}\nEOF")[0], "ask:delete")

    def test_other_shapes_are_scanned(self):
        h = "python3 x.py 'a #1'"
        for cmd in (f"{h} <<EOF\n{DEL}\nEOF",                     # unquoted: the shell expands the body
                    f"{h} <<'EOF' | sh\n{DEL}\nEOF",              # a pipe after it
                    f"{h} <<'EOF' && sh\n{DEL}\nEOF",
                    f"{h} <<'EOF' > run.sh\n{DEL}\nEOF",
                    f"{h} <<'EOF'\nx\nEOF\n{DEL}",                # a command after the terminator
                    f"{h} <<'EOF'\nx\nEOF\n{DEL}\nEOF",           # the first terminator ends it
                    f"{h} <<'EOF'\n{DEL}\nEOF\nsh run.sh",
                    f"{h} <<'A' <<'B'\nx\nA\n{DEL}\nB"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide(cmd)[0], "ask:delete")
        self.assertEqual(self.decide(f"python3 x.py 'a #1' \"{DEL}\" <<'EOF'\nx\nEOF")[0], "ask:delete")

    def test_only_the_delete_check_skips_the_body(self):
        self.assertEqual(self.decide("python3 x.py 'a #1' <<'EOF'\ngit commit -m x\nEOF")[0], "ask:git")


if __name__ == "__main__":
    unittest.main()
