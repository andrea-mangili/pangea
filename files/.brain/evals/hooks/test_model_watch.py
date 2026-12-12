"""Tests for model_watch.py (Pangea item 43, minimal part, migration 0072).

Why: agents, the night job and kit brains name models by alias, so a new version in a
family arrives silently ({{OWNER}}, 2026-11-26: a stable, safe method for model upgrades,
per family in use). The brain records the exact ids it is seen running on, keeps one
trusted id per family, and reports a newer id in a family in use as a move; the opening
then runs golden cases under a pass rule written first. Nothing switches back by itself.

Run from the brain root:
    python3 .brain/evals/hooks/test_model_watch.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_lints import PY, SRC, LintCase  # noqa: E402

WATCH = SRC / ".claude/skills/daily-journal/scripts/model_watch.py"
RUNTIME = ".brain/runtime.nosync"


class WatchCase(LintCase):
    def setUp(self):
        super().setUp()
        agents = self.f.root / ".claude/agents"
        for p in agents.glob("*.md"):
            p.unlink()
        self.agent("reviewer", "opus")
        self.agent("runner", "sonnet")
        self.set_night("off")

    def agent(self, name, model):
        self.f.w(f".claude/agents/{name}.md", f"---\nname: {name}\ndescription: x\nmodel: {model}\n---\n\nBody.\n")

    def set_night(self, mode, model="sonnet"):
        self.f.set_config("night", {"mode": mode, "model": model})

    def probe(self, models, ok=True):
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": ok, "models": models}))

    def run_watch(self, *args, code=0):
        p = subprocess.run([PY, str(self.f.root / WATCH.relative_to(SRC)), *args, "--root", str(self.f.root)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def trusted(self):
        return json.loads((self.f.root / RUNTIME / "models/trusted.json").read_text(encoding="utf-8"))

    def seen(self):
        return json.loads((self.f.root / RUNTIME / "models/seen.json").read_text(encoding="utf-8"))


class RecordTest(WatchCase):
    def test_first_session_baselines_family(self):
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["added"], ["claude-opus-5-5"])
        self.assertEqual(out["baselined"], ["opus"])
        self.assertEqual(self.trusted()["opus"]["id"], "claude-opus-5-5")
        self.assertEqual(self.trusted()["opus"]["how"], "baseline")
        self.assertEqual(self.seen()["claude-opus-5-5"]["sources"], ["session"])

    def test_context_suffix_and_case_dropped(self):
        self.run_watch("record", "--model", "Claude-Opus-5-5[1m]")
        self.assertIn("claude-opus-5-5", self.seen())

    def test_alias_or_garbage_not_recorded(self):
        for value in ("opus", "sonnet[1m]", "gpt-5", "claude-opus", "claude-opus-x-5", "claude-opus-123-1", ""):
            out = self.run_watch("record", "--model", value)
            self.assertEqual(out["added"], [], value)
        self.assertFalse((self.f.root / RUNTIME / "models/trusted.json").exists())

    def test_no_model_records_probe_only(self):
        self.probe(["claude-sonnet-5-5"])
        out = self.run_watch("record")
        self.assertEqual(out["baselined"], ["sonnet"])
        self.assertEqual(self.seen()["claude-sonnet-5-5"]["sources"], ["probe"])

    def test_failed_probe_ignored(self):
        self.probe(["claude-sonnet-5-5"], ok=False)
        self.assertEqual(self.run_watch("record")["added"], [])

    def test_newer_id_does_not_move_trust(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        out = self.run_watch("record", "--model", "claude-opus-5-6")
        self.assertEqual(out["baselined"], [])
        self.assertEqual(self.trusted()["opus"]["id"], "claude-opus-5-5")

    def test_same_id_twice_keeps_first_and_merges_sources(self):
        self.probe(["claude-sonnet-5-5"])
        self.run_watch("record", "--model", "claude-sonnet-5-5")
        first = self.seen()["claude-sonnet-5-5"]["first"]
        self.run_watch("record", "--model", "claude-sonnet-5-5")
        rec = self.seen()["claude-sonnet-5-5"]
        self.assertEqual(rec["first"], first)
        self.assertEqual(rec["sources"], ["probe", "session"])

    def test_corrupt_files_recover(self):
        self.f.w(f"{RUNTIME}/models/seen.json", "not json")
        self.f.w(f"{RUNTIME}/models/trusted.json", "[1, 2]")
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["baselined"], ["opus"])


class CheckTest(WatchCase):
    def test_move_reported_for_family_in_use(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        self.run_watch("record", "--model", "claude-opus-5-6")
        out = self.run_watch("check")
        self.assertEqual(out["families_in_use"], ["opus", "sonnet"])
        self.assertEqual(len(out["moves"]), 1)
        m = out["moves"][0]
        self.assertEqual((m["family"], m["trusted"], m["seen"]), ("opus", "claude-opus-5-5", "claude-opus-5-6"))
        self.assertTrue(m["first_seen"])

    def test_major_bump_is_a_move(self):
        self.run_watch("record", "--model", "claude-opus-5-9")
        self.run_watch("record", "--model", "claude-opus-6-0")
        self.assertEqual(self.run_watch("check")["moves"][0]["seen"], "claude-opus-6-0")

    def test_versions_compare_as_numbers(self):
        self.run_watch("record", "--model", "claude-opus-5-9")
        self.run_watch("record", "--model", "claude-opus-5-10")
        self.assertEqual(self.run_watch("check")["moves"][0]["seen"], "claude-opus-5-10")

    def test_major_only_dated_id_is_a_move(self):
        # Anthropic shipped ids like claude-opus-4-20250514: version (4, 0), the date is no minor.
        self.run_watch("record", "--model", "claude-opus-5-5")
        self.run_watch("record", "--model", "claude-opus-6-20270301")
        moves = self.run_watch("check")["moves"]
        self.assertEqual([m["seen"] for m in moves], ["claude-opus-6-20270301"])

    def test_major_only_dated_id_below_a_minor_is_not_a_move(self):
        self.run_watch("record", "--model", "claude-opus-4-1-20250805")
        self.run_watch("record", "--model", "claude-opus-4-20250514")
        self.assertEqual(self.run_watch("check")["moves"], [])
        self.assertEqual(self.trusted()["opus"]["id"], "claude-opus-4-1-20250805")

    def test_older_id_is_not_a_move(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        self.run_watch("record", "--model", "claude-opus-4-7")
        self.assertEqual(self.run_watch("check")["moves"], [])

    def test_dated_suffix_same_version_not_a_move(self):
        self.run_watch("record", "--model", "claude-haiku-4-5")
        self.agent("cheap", "haiku")
        self.run_watch("record", "--model", "claude-haiku-4-5-20251001")
        self.assertEqual(self.run_watch("check")["moves"], [])

    def test_family_not_in_use_ignored(self):
        self.run_watch("record", "--model", "claude-fable-5-1")
        self.run_watch("record", "--model", "claude-fable-5-2")
        out = self.run_watch("check")
        self.assertIn("fable", out["families_in_use"])  # seen in a session: in use
        for p in (self.f.root / ".claude/agents").glob("*.md"):
            p.unlink()
        seen = self.seen()
        for rec in seen.values():
            rec["sources"] = ["probe"]
        self.f.w(f"{RUNTIME}/models/seen.json", json.dumps(seen))
        out = self.run_watch("check")
        self.assertEqual(out["families_in_use"], [])
        self.assertEqual(out["moves"], [])

    def test_night_model_counts_only_when_night_on(self):
        for p in (self.f.root / ".claude/agents").glob("*.md"):
            p.unlink()
        self.assertEqual(self.run_watch("check")["families_in_use"], [])
        self.set_night("live", "haiku")
        self.assertEqual(self.run_watch("check")["families_in_use"], ["haiku"])
        self.f.set_config("night", {"model": "haiku"})  # absent mode: shadow (0.3.70 R1.1)
        self.assertEqual(self.run_watch("check")["families_in_use"], ["haiku"])

    def test_sonnet_move_seen_through_probe(self):
        self.probe(["claude-sonnet-5-5"])
        self.run_watch("record")
        self.probe(["claude-sonnet-5-6"])
        self.run_watch("record")
        moves = self.run_watch("check")["moves"]
        self.assertEqual([(m["family"], m["seen"]) for m in moves], [("sonnet", "claude-sonnet-5-6")])

    def test_check_writes_nothing(self):
        self.run_watch("check")
        self.assertFalse((self.f.root / RUNTIME / "models").exists())

    def test_check_with_no_trusted_reports_no_move(self):
        self.f.w(f"{RUNTIME}/models/seen.json", json.dumps({"claude-opus-5-6": {"first": "x", "sources": ["session"]}}))
        out = self.run_watch("check")
        self.assertEqual(out["moves"], [])
        self.assertEqual(out["trusted"], {})


class TrustTest(WatchCase):
    def test_trust_clears_move(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        self.run_watch("record", "--model", "claude-opus-5-6")
        out = self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "golden 30/30 twice, 2026-12-01")
        self.assertEqual(out["id"], "claude-opus-5-6")
        self.assertEqual(self.trusted()["opus"]["how"], "golden 30/30 twice, 2026-12-01")
        self.assertEqual(self.run_watch("check")["moves"], [])

    def test_trust_refuses_wrong_family_or_alias(self):
        for fam, mid in (("opus", "claude-sonnet-5-6"), ("opus", "opus"), ("gpt", "claude-opus-5-6")):
            out = self.run_watch("trust", fam, mid, "--how", "x", code=1)
            self.assertFalse(out["ok"])

    def test_trust_needs_evidence(self):
        self.assertFalse(self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "  ", code=1)["ok"])


class HookTest(unittest.TestCase):
    """journal-auto passes the SessionStart `model` field to model_watch.record."""

    def setUp(self):
        from test_hooks import Brain  # noqa: E402
        self.b = Brain()
        self.addCleanup(self.b.cleanup)

    def start(self, **extra):
        payload = {"session_id": "sess-A", "hook_event_name": "SessionStart", "source": "startup",
                   "cwd": str(self.b.root), "transcript_path": "/dev/null", **extra}
        return self.b.hook("journal-auto.py", payload)

    def seen_path(self):
        return self.b.root / RUNTIME / "models/seen.json"

    def install(self):
        import shutil
        shutil.copy2(WATCH, self.b.root / ".claude/skills/daily-journal/scripts/model_watch.py")

    def test_session_model_recorded(self):
        self.install()
        rc, out, err = self.start(model="claude-opus-5-5")
        self.assertEqual(rc, 0, err)
        seen = json.loads(self.seen_path().read_text(encoding="utf-8"))
        self.assertEqual(seen["claude-opus-5-5"]["sources"], ["session"])

    def test_no_model_field_records_nothing(self):
        self.install()
        rc, _, err = self.start()
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(self.seen_path().read_text(encoding="utf-8")), {})

    def test_older_kit_without_script_opens_the_day(self):
        rc, out, err = self.start(model="claude-opus-5-5")
        self.assertEqual(rc, 0, err)
        self.assertFalse(self.seen_path().exists())
        self.assertTrue(self.b.journal().exists())

    def test_broken_script_never_stops_the_opening(self):
        self.b.root.joinpath(".claude/skills/daily-journal/scripts/model_watch.py").write_text(
            "raise SystemExit(3)\n", encoding="utf-8")
        rc, out, err = self.start(model="claude-opus-5-5")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.b.journal().exists())


class UpkeepTest(WatchCase):
    def scan(self):
        p = subprocess.run([PY, str(self.f.root / ".claude/skills/daily-journal/scripts/upkeep_scan.py"),
                            "--root", str(self.f.root), "--today", "2026-11-27"],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_move_becomes_a_due_item(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        self.run_watch("record", "--model", "claude-opus-5-6")
        out = self.scan()
        items = [d for d in out["due"] if d["id"] == "model-move"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["moves"][0]["seen"], "claude-opus-5-6")
        self.assertNotIn("model_watch", out["broken"])
        self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "golden pass twice")
        out = self.scan()
        self.assertEqual([d for d in out["due"] if d["id"] == "model-move"], [])

    def test_broken_watch_is_reported(self):
        (self.f.root / WATCH.relative_to(SRC)).write_text("print('nope')\n", encoding="utf-8")
        self.assertIn("model_watch", self.scan()["broken"])


if __name__ == "__main__":
    unittest.main()
