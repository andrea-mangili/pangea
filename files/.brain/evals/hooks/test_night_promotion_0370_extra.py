"""Mutation-audit extra test for Pangea 0.3.70 R2.4: the promotion edits only night.mode in the config."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_night_consolidate as tnc  # noqa: E402
import test_night_promotion_0370 as tnp  # noqa: E402

A = tnp.AcceptanceNightPromotionTests


class MutationNightPromotionExtra(tnc.NightCase):
    BLOCK = A.BLOCK
    ts = A.ts
    night = A.night
    git = A.git
    snapshot = A.snapshot
    parts = A.parts
    mode = A.mode
    config_pushes = A.config_pushes
    pushes_logged = A.pushes_logged
    values_of = A.values_of
    state = A.state

    def setUp(self):
        super().setUp()
        push = self.b.root / tnc.PUSH_REL
        push.write_text(tnc.FAKE_PUSH.format(py=tnc.PY), encoding="utf-8")
        push.chmod(0o755)

    def test_promotion_changes_only_the_mode_line_of_the_config(self):
        """R2.4: every other key and the text outside the block unchanged: a config the owner wrote with
        non-ASCII text and 2-space indent differs from the committed one only in the night.mode line."""
        c = self.b.root / ".brain" / "config.md"
        t = c.read_text(encoding="utf-8")
        start = t.index("\n", t.index("```json")) + 1
        end = t.index("```", start)
        cfg = json.loads(t[start:end])
        cfg["night"] = {"mode": "shadow", "note": "caffè — nota"}
        c.write_text(t[:start] + json.dumps(cfg, indent=2, ensure_ascii=False) + "\n" + t[end:], encoding="utf-8")
        self.snapshot()
        before = c.read_text(encoding="utf-8")
        self.night(1)
        out = self.night(2)[1]
        self.assertIs(out.get("promoted"), True, out)
        after = c.read_text(encoding="utf-8")
        b_lines, a_lines = before.splitlines(), after.splitlines()
        self.assertEqual(len(b_lines), len(a_lines))
        changed = [(x, y) for x, y in zip(b_lines, a_lines) if x != y]
        self.assertEqual(changed, [('    "mode": "shadow",', '    "mode": "live",')])


if __name__ == "__main__":
    unittest.main()
