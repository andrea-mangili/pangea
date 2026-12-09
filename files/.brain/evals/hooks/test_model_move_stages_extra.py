"""Extra tests from the mutation audit of item 43 additions (model move stages, migration 0076).

Written by mutation-tester from the requirement (plan item 43 additions spec, evals README
§ Shadow, canary, rollback), not from the code's output. Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_model_move_stages_extra.py
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_model_move_stages import RUNTIME, T0, UPKEEP, StageCase, load  # noqa: E402,F401


class TrustReportTest(StageCase):
    def test_trust_reports_the_closed_move(self):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x"}})
        out = self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "canary passed")
        self.assertEqual(out, {"ok": True, "family": "opus", "id": "claude-opus-5-6"})


class GateDueTest(StageCase):
    def test_a_move_at_gate_is_due_for_the_model_move_item(self):
        # opus trusted 5-5, 5-6 seen, no move record: the family is at gate.
        out, item = self.check_move()
        self.assertEqual(item["stage"], "gate")
        self.assertEqual(item["due"], "model-move")


class RecordShadowTestExtra(StageCase):
    def night(self, day, marker=0, ok=True):
        self.now(f"2026-12-{day:02d}T03:30:00+01:00")
        return self.mw.record_shadow(self.f.root, self.cfg(), "opus", "claude-opus-5-6",
                                     {"accepted": 1, "rejected": marker},
                                     {"ok": ok, "accepted": 1, "rejected": marker})

    def test_returns_exactly_false_when_the_stage_did_not_match(self):
        out = self.mw.record_shadow(self.f.root, self.cfg(), "opus", "claude-opus-5-6", {}, {})
        self.assertIs(out, False)
        self.stage("shadow")
        out = self.mw.record_shadow(self.f.root, self.cfg(), "opus", "claude-opus-5-6", {}, {})
        self.assertIs(out, True)

    def test_trimming_with_only_failing_records_drops_the_oldest(self):
        self.stage("shadow")
        for day in range(2, 13):  # 11 failing nights, keep 10
            self.night(day, marker=day, ok=False)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual([s["trusted"]["rejected"] for s in shots], list(range(3, 13)))

    def test_trimming_drops_the_oldest_ok_record_not_a_failing_one_in_the_middle(self):
        self.stage("shadow")
        self.night(2, marker=2)
        self.night(3, marker=3, ok=False)
        for day in range(4, 13):
            self.night(day, marker=day)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual([s["trusted"]["rejected"] for s in shots], list(range(3, 13)))

    def test_the_record_is_stamped_now_and_other_moves_and_fields_stay(self):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "shadow", "since": T0, "how": "x"},
                        "sonnet": {"id": "claude-sonnet-5-6", "stage": "held", "since": T0, "how": "y"}})
        self.night(4, marker=1)
        moves = self.moves()
        self.assertEqual(moves["sonnet"], {"id": "claude-sonnet-5-6", "stage": "held", "since": T0, "how": "y"})
        self.assertEqual({k: v for k, v in moves["opus"].items() if k != "shadow"},
                         {"id": "claude-opus-5-6", "stage": "shadow", "since": T0, "how": "x"})
        self.assertEqual(moves["opus"]["shadow"][0]["at"], "2026-12-04T03:30:00+01:00")

    def test_the_moves_file_is_private(self):
        self.stage("shadow")
        self.night(2)
        mode = (self.f.root / RUNTIME / "models/moves.json").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)


class SightingTestExtra(StageCase):
    def probe(self, at, models=("claude-sonnet-5-6",)):
        data = {"ok": True, "models": list(models)}
        if at is not None:
            data["at"] = at
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps(data))

    def test_a_probe_at_exactly_now_is_dated_by_its_own_stamp(self):
        self.probe("2026-12-01T09:00:00+00:00")  # the same instant as T0, written in UTC
        self.run_watch("record")
        self.assertEqual(self.seen()["claude-sonnet-5-6"]["first"], "2026-12-01T09:00:00+00:00")

    def test_a_probe_without_a_usable_at_counts_as_now(self):
        for at in (None, "garbage", "2026-11-20T03:00:00"):  # missing, broken, naive
            self.f.w(f"{RUNTIME}/models/seen.json", json.dumps({}))
            self.probe(at)
            self.run_watch("record")
            rec = self.seen()["claude-sonnet-5-6"]
            self.assertEqual((rec["first"], rec["last"]), (T0, T0), at)

    def test_later_returns_the_later_stamp_and_falls_back_to_the_second(self):
        later = self.mw.later
        self.assertEqual(later("2026-12-05T10:00:00+01:00", T0), "2026-12-05T10:00:00+01:00")
        self.assertEqual(later(T0, "2026-12-05T10:00:00+01:00"), "2026-12-05T10:00:00+01:00")
        self.assertEqual(later(T0, T0), T0)
        self.assertEqual(later(None, T0), T0)
        self.assertEqual(later("junk", T0), T0)
        self.assertEqual(later("2026-12-05T10:00:00", T0), T0)  # naive: cannot be compared

    def test_a_broken_last_is_replaced_by_the_new_sighting(self):
        self.put_seen({"claude-opus-5-6": {"first": T0, "last": "junk", "sources": ["session"]}})
        self.run_watch("record", "--model", "claude-opus-5-6")
        self.assertEqual(self.seen()["claude-opus-5-6"]["last"], T0)

    def test_first_is_kept_and_sources_are_a_sorted_union_of_strings(self):
        old = "2026-11-01T10:00:00+01:00"
        self.put_seen({"claude-opus-5-6": {"first": old, "last": old, "sources": ["probe", 5, None]}})
        self.run_watch("record", "--model", "claude-opus-5-6")
        rec = self.seen()["claude-opus-5-6"]
        self.assertEqual((rec["first"], rec["last"], rec["sources"]), (old, T0, ["probe", "session"]))

    def test_a_record_that_is_not_a_dict_is_rebuilt(self):
        self.put_seen({"claude-opus-5-6": "junk"})
        out = self.run_watch("record", "--model", "claude-opus-5-6")
        self.assertEqual(out["added"], ["claude-opus-5-6"])
        self.assertEqual(self.seen()["claude-opus-5-6"], {"first": T0, "last": T0, "sources": ["session"]})

    def test_the_session_model_is_stored_under_its_clean_id(self):
        out = self.run_watch("record", "--model", " Claude-Sonnet-5-6[1m] ")
        self.assertEqual(out["added"], ["claude-sonnet-5-6"])

    def test_night_sightings_are_stamped_now(self):
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": True, "models": [], "at": "2026-11-20T03:00:00+01:00"}))
        self.mw.record(self.f.root, self.cfg(), None, extra=["claude-sonnet-5-6"])
        rec = self.seen()["claude-sonnet-5-6"]
        self.assertEqual((rec["first"], rec["last"]), (T0, T0))

    def test_seen_keeps_the_two_hundred_most_recent_ids(self):
        seen = {}
        for i in range(200):  # claude-sonnet-<major>-<minor>, last sighting grows with i
            seen[f"claude-sonnet-{i // 50 + 1}-{i % 50}"] = {
                "first": T0, "last": f"2026-11-{1 + i // 10:02d}T{i % 10:02d}:00:00+01:00", "sources": ["probe"]}
        self.put_seen(seen)
        oldest = "claude-sonnet-1-0"
        self.assertIn(oldest, seen)
        out = self.run_watch("record", "--model", "claude-opus-5-6")
        kept = self.seen()
        self.assertEqual(out["added"], ["claude-opus-5-6"])
        self.assertEqual(len(kept), 200)
        self.assertNotIn(oldest, kept)
        self.assertIn("claude-opus-5-6", kept)
        self.assertIn("claude-sonnet-4-49", kept)


class NightModelsTestExtra(StageCase):
    def plan(self, model="opus"):
        return self.mw.night_models(self.f.root, self.cfg(), model)

    def test_no_trusted_id_or_another_family_keeps_the_alias(self):
        self.put_trusted({})
        self.assertEqual(self.plan(), {"use": "opus", "shadow": None, "family": "opus"})
        self.put_trusted({"opus": {"id": "claude-sonnet-5-5"}})
        self.assertEqual(self.plan()["use"], "opus")

    def test_a_trusted_id_newer_than_every_seen_id_is_no_move(self):
        self.put_trusted({"opus": {"id": "claude-opus-5-7"}})
        self.assertEqual(self.plan(), {"use": "opus", "shadow": None, "family": "opus"})

    def test_a_stage_record_that_is_unknown_or_not_a_dict_is_a_gate(self):
        for rec in ({"id": "claude-opus-5-6", "stage": "bogus", "since": T0}, "shadow", None):
            self.put_moves({"opus": rec})
            self.assertEqual(self.plan(), {"use": "claude-opus-5-5", "shadow": None, "family": "opus"}, rec)

    def test_the_alias_is_found_in_any_case_and_with_a_context_suffix(self):
        self.stage("shadow")
        want = {"use": "claude-opus-5-5", "shadow": "claude-opus-5-6", "family": "opus"}
        self.assertEqual(self.plan("OPUS"), want)
        self.assertEqual(self.plan("opus[1m]"), want)

    def test_ids_with_a_suffix_are_returned_clean(self):
        self.put_trusted({"opus": {"id": "Claude-Opus-5-5[1m]"}})
        self.put_seen({"claude-opus-5-5": {"first": T0, "last": T0, "sources": ["session"]},
                       "claude-opus-5-6[1m]": {"first": T0, "last": T0, "sources": ["session"]}})
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "shadow", "since": T0, "how": "x"}})
        self.assertEqual(self.plan(), {"use": "claude-opus-5-5", "shadow": "claude-opus-5-6", "family": "opus"})

    def test_an_internal_error_leaves_the_configured_model(self):
        def boom(*a, **k):
            raise RuntimeError("boom")
        self.mw.open_move = boom
        self.assertEqual(self.plan(), {"use": "opus", "shadow": None, "family": None})


class TransitionTestExtra(StageCase):
    def test_the_record_keeps_the_origin_and_a_clean_capped_how(self):
        self.now("2026-12-02T08:00:00+01:00")
        self.stage("shadow", how="  golden   runs\n passed ")
        rec = self.moves()["opus"]
        self.assertEqual(rec, {"id": "claude-opus-5-6", "stage": "shadow", "since": "2026-12-02T08:00:00+01:00",
                               "how": "golden runs passed", "from": "gate"})
        self.stage("held", how="x" * 400)
        self.assertEqual(self.moves()["opus"]["how"], "x" * 300)

    def test_the_result_names_family_id_stage_and_origin(self):
        self.assertEqual(self.stage("shadow"), {"ok": True, "family": "opus", "id": "claude-opus-5-6",
                                                "stage": "shadow", "from": "gate"})

    def test_held_carries_no_evidence_unless_it_comes_from_shadow(self):
        self.stage("held")
        self.assertNotIn("shadow", self.moves()["opus"])
        self.stage("held")  # held -> held
        self.assertNotIn("shadow", self.moves()["opus"])
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x",
                                 "shadow": [self.shot()]}})
        self.stage("held")
        self.assertNotIn("shadow", self.moves()["opus"])

    def test_held_from_a_shadow_without_records_has_an_empty_evidence_list(self):
        self.shadow_with([])
        self.stage("held")
        self.assertEqual(self.moves()["opus"]["shadow"], [])

    def test_canary_is_refused_from_held_and_from_canary(self):
        self.stage("held")
        self.assertFalse(self.stage("canary", code=1)["ok"])
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x"}})
        self.assertFalse(self.stage("canary", code=1)["ok"])

    def test_the_canary_refusal_names_the_stage_and_the_verdict(self):
        err = self.stage("canary", code=1)["error"]
        self.assertIn("stage gate, verdict None", err)
        self.assertIn("pass, no-site or stalled", err)

    def test_the_shadow_refusal_names_the_current_stage(self):
        self.stage("shadow")
        self.assertIn("not shadow", self.stage("shadow", code=1)["error"])

    def test_an_unknown_target_stage_raises(self):
        with self.assertRaises(self.mw.BrainError) as cm:
            self.mw.stage(self.f.root, self.cfg(), "opus", "claude-opus-5-6", "gate", "x")
        self.assertIn("stage must be one of shadow, canary, held", str(cm.exception))
        self.assertEqual(self.moves(), {})

    def test_an_empty_how_raises_and_writes_nothing(self):
        with self.assertRaises(self.mw.BrainError):
            self.mw.stage(self.f.root, self.cfg(), "opus", "claude-opus-5-6", "shadow", "  ")
        self.assertEqual(self.moves(), {})

    def test_the_id_may_carry_a_suffix_or_capitals(self):
        self.assertEqual(self.stage("shadow", mid=" Claude-Opus-5-6[1m]")["id"], "claude-opus-5-6")

    def test_other_families_moves_are_kept(self):
        self.put_moves({"sonnet": {"id": "claude-sonnet-5-6", "stage": "held", "since": T0, "how": "y"}})
        self.stage("shadow")
        self.assertEqual(sorted(self.moves()), ["opus", "sonnet"])
        self.assertEqual(self.moves()["sonnet"]["stage"], "held")

    def test_the_moves_file_is_private(self):
        self.stage("shadow")
        self.assertEqual((self.f.root / RUNTIME / "models/moves.json").stat().st_mode & 0o777, 0o600)


class UpkeepItemsTestExtra(unittest.TestCase):
    def items(self, out):
        return load(UPKEEP, "upkeep_extra").model_items(out)

    def test_procedures_and_item_order(self):
        out = {"moves": [{"family": "a", "due": "model-canary"}, {"family": "b", "due": "model-shadow"},
                         {"family": "c", "due": "model-move"}], "held": [{"family": "d"}]}
        items = self.items(out)
        self.assertEqual([i["id"] for i in items], ["model-move", "model-shadow", "model-canary", "model-held"])
        for i in items[:3]:
            self.assertTrue(i["procedure"])
        self.assertNotEqual(len({i["procedure"] for i in items}), 1)
        self.assertEqual(items[3]["moves"], [{"family": "d"}])
        self.assertIn("briefing only", items[3]["procedure"])

    def test_non_dict_entries_and_a_missing_key_are_ignored(self):
        out = {"moves": ["x", None, {"family": "a", "due": "model-shadow"}], "held": ["x", {"family": "d"}, 3]}
        items = {i["id"]: i["moves"] for i in self.items(out)}
        self.assertEqual(items, {"model-shadow": [{"family": "a", "due": "model-shadow"}],
                                 "model-held": [{"family": "d"}]})
        self.assertEqual(self.items({}), [])
        self.assertEqual(self.items({"moves": None, "held": None}), [])

    def test_a_move_without_due_is_a_gate_move_and_a_none_due_is_nothing(self):
        items = self.items({"moves": [{"family": "a"}, {"family": "b", "due": None}], "held": []})
        self.assertEqual([(i["id"], [m["family"] for m in i["moves"]]) for i in items], [("model-move", ["a"])])
