"""Mutation-audit extra tests for memory-write-guard (Pangea 0.3.70): own scripts and script heredocs."""
from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_excluded_gate import SCRIPTS, Base  # noqa: E402
from test_guard_own_scripts_0370 import DEL  # noqa: E402


class OwnScriptsExtra(Base):
    OWN = "outreach/scripts/research_fetch.py"

    def put(self, rel, text):
        p = self.f.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        self.addCleanup(p.unlink, missing_ok=True)
        return p

    def test_an_excluded_name_missing_from_settings_is_still_matched_by_path(self):
        """research_fetch is one of the three names the guard always knows. When settings list no entry
        for it, an own script with that name still runs in any form, and the kernel script is still refused
        outside the bare form."""
        self.put(SCRIPTS["research_fetch"], "# kernel\n")
        self.put(self.OWN, "# own\n")
        root = self.f.root
        self.assertIsNone(self.g.excluded_not_bare(f"python3 -B {self.OWN} x | head", {}, root, root))
        hit = self.g.excluded_not_bare(f"python3 -B {SCRIPTS['research_fetch']} x", {}, root, root)
        self.assertEqual(hit[0], "research_fetch")

    def test_the_bare_form_of_a_legacy_name_without_settings_entry_is_allowed(self):
        """With no settings entry, `python3 .claude/skills/<skill>/scripts/research_fetch.py <args>` from the
        brain root is the one shape that runs unsandboxed (migrations 0009/0010)."""
        self.put(SCRIPTS["research_fetch"], "# kernel\n")
        root = self.f.root
        self.assertIsNone(self.g.excluded_not_bare(f"python3 {SCRIPTS['research_fetch']} scrape x", {}, root, root))

    def test_an_unreadable_own_script_cannot_be_told_apart_and_is_refused(self):
        """Anything that cannot be told apart is not an own script: an own file whose bytes cannot be read
        to compare with the kernel's is refused in the non-bare form."""
        self.put(SCRIPTS["research_fetch"], "# kernel\n")
        p = self.put(self.OWN, "# own\n")
        p.chmod(0)
        self.addCleanup(p.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(p, os.R_OK):
            self.skipTest("file permissions are not enforced (root)")
        self.denied(f"python3 {self.OWN} x | head")


class HeredocExtra(Base):
    def test_an_option_before_a_script_outside_the_brain_is_still_scanned(self):
        """The script is the first non-option word: `-B` is not it, so a script in /tmp is outside the brain
        and its body is scanned."""
        self.assertEqual(self.decide(f"python3 -B /tmp/x.py 'a #1' <<'EOF'\n{DEL}\nEOF")[0], "ask:delete")

    def test_an_unknown_working_folder_reads_a_relative_script_from_the_brain_root(self):
        """Without a hook `cwd`, a relative script path is read from the brain root (a script in the brain,
        body not scanned as commands)."""
        self.assertIsNone(self.decide(f"python3 tools/x.py 'a #1' <<'EOF'\n{DEL}\nEOF", None)[0])


if __name__ == "__main__":
    unittest.main()
