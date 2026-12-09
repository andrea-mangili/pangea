"""Extra tests for model_watch.py, journal-auto record_model and upkeep_scan model_moves.

Expected values come from the requirement, not from running the code.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_model_watch import RUNTIME, SRC, WATCH, HookTest, UpkeepTest, WatchCase  # noqa: E402


class ExtraRecord(WatchCase):
    def put_seen(self, data):
        self.f.w(f"{RUNTIME}/models/seen.json", json.dumps(data))

    def test_extra_seen_capped_at_200_newest_by_last(self):
        self.put_seen({f"x{i:03d}": {"first": "a", "last": f"2020-01-01T00:00:{i:03d}", "sources": ["probe"]}
                       for i in range(205)})
        self.run_watch("record", "--model", "claude-opus-5-5")
        seen = self.seen()
        self.assertEqual(len(seen), 200)
        self.assertIn("claude-opus-5-5", seen)
        self.assertNotIn("x000", seen)
        self.assertNotIn("x005", seen)
        self.assertIn("x006", seen)
        self.assertIn("x204", seen)

    def test_extra_exactly_200_kept(self):
        self.put_seen({f"x{i:03d}": {"first": "a", "last": f"2020-01-01T00:00:{i:03d}", "sources": ["probe"]}
                       for i in range(200)})
        self.run_watch("record", "--model", "garbage")
        self.assertEqual(len(self.seen()), 200)
        self.assertIn("x000", self.seen())

    def test_extra_201_drops_exactly_the_oldest(self):
        self.put_seen({f"x{i:03d}": {"first": "a", "last": f"2020-01-01T00:00:{i:03d}", "sources": ["probe"]}
                       for i in range(200)})
        self.run_watch("record", "--model", "claude-opus-5-5")
        seen = self.seen()
        self.assertEqual(len(seen), 200)
        self.assertNotIn("x000", seen)
        self.assertIn("x001", seen)

    def test_extra_probe_ignores_non_strings_and_non_true_ok(self):
        self.probe(["claude-sonnet-5-5", 5, None, "sonnet"])
        out = self.run_watch("record")
        self.assertEqual(out["added"], ["claude-sonnet-5-5"])
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": "yes", "models": ["claude-haiku-4-5"]}))
        self.assertEqual(self.run_watch("record")["added"], [])
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"models": ["claude-haiku-4-5"]}))
        self.assertEqual(self.run_watch("record")["added"], [])
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": True, "models": "claude-haiku-4-5"}))
        self.assertEqual(self.run_watch("record")["added"], [])

    def test_extra_added_order_and_both_sources(self):
        self.probe(["claude-sonnet-5-5", "claude-haiku-4-5"])
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["added"], ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-4-5"])
        self.assertEqual(out["baselined"], ["haiku", "opus", "sonnet"])

    def test_extra_baseline_is_newest_seen_not_first(self):
        self.put_seen({"claude-opus-5-3": {"first": "a", "last": "b", "sources": ["probe"]},
                       "claude-opus-5-10": {"first": "a", "last": "b", "sources": ["probe"]},
                       "claude-opus-5-7": {"first": "a", "last": "b", "sources": ["probe"]}})
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["baselined"], ["opus"])
        t = self.trusted()["opus"]
        self.assertEqual(t["id"], "claude-opus-5-10")
        self.assertEqual(t["how"], "baseline")
        self.assertTrue(t["since"])

    def test_extra_invalid_trusted_is_rebaselined_valid_kept(self):
        self.f.w(f"{RUNTIME}/models/trusted.json", json.dumps(
            {"opus": {"id": "opus", "how": "x"}, "sonnet": {"id": "claude-sonnet-5-1", "how": "golden"},
             "haiku": "junk"}))
        self.put_seen({"claude-opus-5-5": {"first": "a", "last": "b", "sources": ["probe"]},
                       "claude-sonnet-5-9": {"first": "a", "last": "b", "sources": ["probe"]},
                       "claude-haiku-4-5": {"first": "a", "last": "b", "sources": ["probe"]}})
        out = self.run_watch("record", "--model", "garbage")
        self.assertEqual(out["baselined"], ["haiku", "opus"])
        t = self.trusted()
        self.assertEqual(t["opus"]["id"], "claude-opus-5-5")
        self.assertEqual(t["haiku"]["id"], "claude-haiku-4-5")
        self.assertEqual(t["sonnet"], {"id": "claude-sonnet-5-1", "how": "golden"})

    def test_extra_no_baseline_leaves_trusted_untouched(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        before = (self.f.root / RUNTIME / "models/trusted.json").read_text(encoding="utf-8")
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["baselined"], [])
        self.assertEqual((self.f.root / RUNTIME / "models/trusted.json").read_text(encoding="utf-8"), before)

    def test_extra_last_updated_first_kept(self):
        self.put_seen({"claude-opus-5-5": {"first": "2020-01-01T00:00:00", "last": "2020-01-01T00:00:00",
                                           "sources": ["probe"]}})
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["added"], [])
        rec = self.seen()["claude-opus-5-5"]
        self.assertEqual(rec["first"], "2020-01-01T00:00:00")
        self.assertGreater(rec["last"], "2021")
        self.assertEqual(rec["sources"], ["probe", "session"])

    def test_extra_dated_suffix_id_stored_whole_lowercase(self):
        out = self.run_watch("record", "--model", "Claude-Haiku-4-5-20251001[1m]")
        self.assertEqual(out["added"], ["claude-haiku-4-5-20251001"])

    def test_extra_two_digit_major_and_minor_ok_three_not(self):
        self.assertEqual(self.run_watch("record", "--model", "claude-opus-10-12")["added"], ["claude-opus-10-12"])
        self.assertEqual(self.run_watch("record", "--model", "claude-opus-100-1")["added"], [])
        self.assertEqual(self.run_watch("record", "--model", "claude-mystery-5-5")["added"], [])
        self.assertEqual(self.run_watch("record", "--model", "xclaude-opus-5-5")["added"], [])

    def test_extra_major_only_dated_baselines_as_is(self):
        self.run_watch("record", "--model", "claude-opus-4-20250514")
        self.assertEqual(self.trusted()["opus"]["id"], "claude-opus-4-20250514")

    def test_extra_surrounding_blanks_dropped(self):
        self.assertEqual(self.run_watch("record", "--model", "  claude-opus-5-5  ")["added"], ["claude-opus-5-5"])

    def test_extra_seen_file_mode_600(self):
        self.run_watch("record", "--model", "claude-opus-5-5")
        for name in ("seen.json", "trusted.json"):
            self.assertEqual((self.f.root / RUNTIME / "models" / name).stat().st_mode & 0o777, 0o600)

    def test_extra_corrupt_entry_recovers(self):
        self.put_seen({"claude-opus-5-5": "oops", "claude-opus-5-4": None})
        out = self.run_watch("record", "--model", "claude-opus-5-5")
        self.assertEqual(out["added"], ["claude-opus-5-5"])
        self.assertEqual(self.seen()["claude-opus-5-5"]["sources"], ["session"])


class ExtraOk(WatchCase):
    def test_extra_record_and_check_report_ok_true(self):
        self.assertIs(self.run_watch("record", "--model", "claude-opus-5-5")["ok"], True)
        self.assertIs(self.run_watch("check")["ok"], True)


class ExtraCheck(WatchCase):
    def put(self, seen, trusted):
        self.f.w(f"{RUNTIME}/models/seen.json", json.dumps(seen))
        self.f.w(f"{RUNTIME}/models/trusted.json", json.dumps(trusted))

    def rec(self, sources=("session",), first="F"):
        return {"first": first, "last": "L", "sources": list(sources)}

    def test_extra_trusted_output_and_move_fields(self):
        self.put({"claude-opus-5-6": self.rec(first="2026-11-01")},
                 {"opus": {"id": "Claude-Opus-5-5[1m]"}, "sonnet": {"id": "claude-sonnet-5-1"},
                  "haiku": {"id": "claude-haiku-4-5"}})
        out = self.run_watch("check")
        self.assertEqual(out["trusted"], {"opus": "Claude-Opus-5-5[1m]", "sonnet": "claude-sonnet-5-1"})
        self.assertEqual(out["moves"], [{"family": "opus", "trusted": "claude-opus-5-5",
                                         "seen": "claude-opus-5-6", "first_seen": "2026-11-01",
                                         "stage": "gate", "since": None, "due": "model-move"}])
        self.assertEqual(out["held"], [])  # item 43 additions: stage and due kind per move

    def test_extra_trusted_of_other_family_is_no_move(self):
        self.put({"claude-opus-5-6": self.rec()}, {"opus": {"id": "claude-sonnet-5-5"}})
        self.assertEqual(self.run_watch("check")["moves"], [])

    def test_extra_equal_version_no_move(self):
        self.put({"claude-opus-5-5": self.rec()}, {"opus": {"id": "claude-opus-5-5"}})
        self.assertEqual(self.run_watch("check")["moves"], [])

    def test_extra_minor_alone_decides(self):
        self.put({"claude-opus-5-1": self.rec()}, {"opus": {"id": "claude-opus-5-0"}})
        self.assertEqual(len(self.run_watch("check")["moves"]), 1)
        self.put({"claude-opus-5-0": self.rec()}, {"opus": {"id": "claude-opus-5-1"}})
        self.assertEqual(self.run_watch("check")["moves"], [])

    def test_extra_two_moves_in_family_order_and_newest_wins(self):
        self.put({"claude-sonnet-5-2": self.rec(), "claude-sonnet-5-9": self.rec(), "claude-sonnet-5-10": self.rec(),
                  "claude-sonnet-5-3": self.rec(), "claude-opus-6-0": self.rec()},
                 {"opus": {"id": "claude-opus-5-0"}, "sonnet": {"id": "claude-sonnet-5-1"}})
        moves = self.run_watch("check")["moves"]
        self.assertEqual([(m["family"], m["seen"]) for m in moves],
                         [("opus", "claude-opus-6-0"), ("sonnet", "claude-sonnet-5-10")])

    def test_extra_in_use_order_and_sources(self):
        for p in (self.f.root / ".claude/agents").glob("*.md"):
            p.unlink()
        self.agent("a", "Haiku")
        self.agent("b", "claude-opus-4-5")
        self.agent("c", "inherit")
        self.put({"claude-fable-5-1": self.rec(), "claude-sonnet-5-1": self.rec(sources=("probe",)),
                  "claude-sonnet-4-9": {"first": "F", "last": "L", "sources": None},
                  "opus": self.rec()}, {})
        self.assertEqual(self.run_watch("check")["families_in_use"], ["opus", "haiku", "fable"])

    def test_extra_night_default_model_sonnet_and_alias_in_id(self):
        for p in (self.f.root / ".claude/agents").glob("*.md"):
            p.unlink()
        self.f.set_config("night", {"mode": "live"})
        self.assertEqual(self.run_watch("check")["families_in_use"], ["sonnet"])
        self.set_night("shadow", "claude-opus-4-5")
        self.assertEqual(self.run_watch("check")["families_in_use"], ["opus"])
        self.set_night("off", "opus")
        self.assertEqual(self.run_watch("check")["families_in_use"], [])

    def test_extra_agent_without_frontmatter_model_ignored(self):
        for p in (self.f.root / ".claude/agents").glob("*.md"):
            p.unlink()
        self.f.w(".claude/agents/nomodel.md", "---\nname: n\ndescription: opus sonnet\n---\n\nopus body\n")
        self.f.w(".claude/agents/nofm.md", "no frontmatter, model: opus\n")
        self.assertEqual(self.run_watch("check")["families_in_use"], [])

    def test_extra_corrupt_seen_entry_not_in_use(self):
        for p in (self.f.root / ".claude/agents").glob("*.md"):
            p.unlink()
        self.put({"claude-opus-5-6": "str", "claude-sonnet-5-6": {"first": "F", "sources": ["session"]}}, {})
        self.assertEqual(self.run_watch("check")["families_in_use"], ["sonnet"])

    def test_extra_first_seen_none_when_missing(self):
        self.put({"claude-opus-5-6": {"sources": ["session"]}}, {"opus": {"id": "claude-opus-5-5"}})
        self.assertIsNone(self.run_watch("check")["moves"][0]["first_seen"])


class ExtraTrust(WatchCase):
    def test_extra_trust_stores_cleaned_id_since_and_other_family_kept(self):
        self.run_watch("record", "--model", "claude-sonnet-5-5")
        out = self.run_watch("trust", "opus", "Claude-Opus-5-6[1m]", "--how", "ok")
        self.assertEqual(out, {"ok": True, "family": "opus", "id": "claude-opus-5-6"})
        t = self.trusted()
        self.assertEqual(t["opus"]["id"], "claude-opus-5-6")
        self.assertTrue(t["opus"]["since"])
        self.assertEqual(t["sonnet"]["id"], "claude-sonnet-5-5")

    def test_extra_how_capped_at_300_and_whitespace_collapsed(self):
        self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "a" * 400)
        self.assertEqual(self.trusted()["opus"]["how"], "a" * 300)
        self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "  one \n two\t three  ")
        self.assertEqual(self.trusted()["opus"]["how"], "one two three")
        self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "b" * 300)
        self.assertEqual(self.trusted()["opus"]["how"], "b" * 300)

    def test_extra_every_family_and_dated_id_accepted(self):
        for fam in ("opus", "sonnet", "haiku", "fable"):
            self.assertTrue(self.run_watch("trust", fam, f"claude-{fam}-4-20250514", "--how", "x")["ok"])

    def test_extra_trust_refusal_writes_nothing(self):
        self.run_watch("trust", "opus", "claude-sonnet-5-6", "--how", "x", code=1)
        self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "", code=1)
        self.assertFalse((self.f.root / RUNTIME / "models/trusted.json").exists())

    def test_extra_trust_error_message_names_id(self):
        out = self.run_watch("trust", "opus", "claude-sonnet-5-6", "--how", "x", code=1)
        self.assertIn("claude-sonnet-5-6", out["error"])
        out = self.run_watch("trust", "opus", "claude-opus-5-6", "--how", " ", code=1)
        self.assertIn("--how", out["error"])


class ExtraHook(HookTest):
    def script(self):
        return self.b.root / ".claude/skills/daily-journal/scripts/model_watch.py"

    def test_extra_non_string_model_records_nothing(self):
        self.install()
        rc, _, err = self.start(model=123)
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(self.seen_path().read_text(encoding="utf-8")), {})

    def test_extra_probe_recorded_without_model_field(self):
        self.install()
        probe = self.b.root / RUNTIME / "night/probe.json"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text(json.dumps({"ok": True, "models": ["claude-sonnet-5-5"]}), encoding="utf-8")
        rc, _, err = self.start()
        self.assertEqual(rc, 0, err)
        seen = json.loads(self.seen_path().read_text(encoding="utf-8"))
        self.assertEqual(seen["claude-sonnet-5-5"]["sources"], ["probe"])

    def test_extra_raising_script_never_stops_opening(self):
        self.script().write_text("def record(*a, **k):\n    raise RuntimeError('boom')\n", encoding="utf-8")
        rc, _, err = self.start(model="claude-opus-5-5")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.b.journal().exists())

    def test_extra_syntax_error_script_never_stops_opening(self):
        self.script().write_text("def (:\n", encoding="utf-8")
        rc, _, err = self.start(model="claude-opus-5-5")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.b.journal().exists())

    def test_extra_exiting_script_never_stops_opening(self):
        self.script().write_text("def record(*a, **k):\n    raise SystemExit(2)\n", encoding="utf-8")
        rc, _, err = self.start(model="claude-opus-5-5")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.b.journal().exists())

    def test_extra_record_receives_model_and_none(self):
        marker = self.b.root / "marker.json"
        self.script().write_text(
            "import json\nfrom pathlib import Path\n"
            "def record(root, cfg, model):\n"
            f"    Path({str(marker)!r}).write_text(json.dumps([model, isinstance(cfg, dict)]))\n",
            encoding="utf-8")
        self.start(model="claude-opus-5-5")
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8")), ["claude-opus-5-5", True])
        self.start(model=7)
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8")), [None, True])


class ExtraUpkeep(UpkeepTest):
    def stub(self, body):
        (self.f.root / WATCH.relative_to(SRC)).write_text(body, encoding="utf-8")

    def test_extra_absent_script_is_neither_due_nor_broken(self):
        (self.f.root / WATCH.relative_to(SRC)).unlink()
        out = self.scan()
        self.assertEqual([d for d in out["due"] if d["id"] == "model-move"], [])
        self.assertNotIn("model_watch", out["broken"])

    def test_extra_no_moves_is_quiet(self):
        out = self.scan()
        self.assertEqual([d for d in out["due"] if d["id"] == "model-move"], [])
        self.assertNotIn("model_watch", out["broken"])

    def test_extra_not_ok_or_bad_moves_is_broken(self):
        for body in ('import json\nprint(json.dumps({"ok": False, "moves": []}))\n',
                     'import json\nprint(json.dumps({"moves": []}))\n',
                     'import json\nprint(json.dumps({"ok": True, "moves": "x"}))\n',
                     'import json\nprint(json.dumps({"ok": True}))\n',
                     'import json\nprint(json.dumps([1]))\n',
                     'import sys\nsys.exit(1)\n'):
            self.stub(body)
            out = self.scan()
            self.assertIn("model_watch", out["broken"], body)
            self.assertEqual([d for d in out["due"] if d["id"] == "model-move"], [], body)

    def test_extra_due_item_carries_procedure_and_moves(self):
        self.stub('import json\nprint(json.dumps({"ok": True, "moves": [{"family": "opus"}]}))\n')
        out = self.scan()
        items = [d for d in out["due"] if d["id"] == "model-move"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["moves"], [{"family": "opus"}])
        self.assertIn("golden", items[0]["procedure"])
        self.assertNotIn("model_watch", out["broken"])

    def test_extra_script_gets_check_and_root(self):
        self.stub('import json, sys\nprint(json.dumps({"ok": True, "moves": [{"argv": sys.argv[1:]}]}))\n')
        argv = [d for d in self.scan()["due"] if d["id"] == "model-move"][0]["moves"][0]["argv"]
        self.assertEqual(argv, ["check", "--root", str(self.f.root)])


if __name__ == "__main__":
    unittest.main()
