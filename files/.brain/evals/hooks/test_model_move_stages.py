"""Tests for the model-move stages: shadow, canary, rollback (Pangea plan item 43 additions,
migration 0076; Giornale rb-202, {{OWNER}} 2026-12-03: a model change starts by itself and runs
every test, with shadow, canary and a rollback line).

Spec and pass rules were written in the plan before the code (2026-12-03):
- a move goes gate -> shadow -> canary -> trust; held, from any stage, is the rollback;
- while a family is at gate, shadow or held, the night worker is pinned to the trusted exact id;
  at shadow the new id runs beside it on the same prompt, validated, never applied;
- shadow passes on three records where the shadow call returned valid operations and rejected
  at most one more than the trusted run; any other record fails it; fewer than three after
  14 days is stalled; a family the night job does not run is no-site;
- canary is due after 7 days when the new id was seen during the window.

Run from the brain root:
    python3 -m unittest discover -s .brain/evals/hooks -p test_model_move_stages.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_model_watch import RUNTIME, SRC, WATCH, WatchCase  # noqa: E402
from test_night_consolidate import NOW, PY, NightCase  # noqa: E402

UPKEEP = SRC / ".claude/skills/daily-journal/scripts/upkeep_scan.py"
T0 = "2026-12-01T10:00:00+01:00"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class StageCase(WatchCase):
    """A brain whose opus family moved from 5-5 (trusted) to 5-6 (seen)."""

    def setUp(self):
        super().setUp()
        self._now = os.environ.get("BRAIN_TEST_NOW")
        self.now(T0)
        self.put_seen({"claude-opus-5-5": {"first": T0, "last": T0, "sources": ["session"]},
                       "claude-opus-5-6": {"first": T0, "last": T0, "sources": ["session"]}})
        self.put_trusted({"opus": {"id": "claude-opus-5-5", "since": T0, "how": "baseline"}})
        self.mw = load(WATCH, "mw_under_test")

    def tearDown(self):
        if self._now is None:
            os.environ.pop("BRAIN_TEST_NOW", None)
        else:
            os.environ["BRAIN_TEST_NOW"] = self._now
        super().tearDown()

    def now(self, value):
        os.environ["BRAIN_TEST_NOW"] = value

    def put_seen(self, data):
        self.f.w(f"{RUNTIME}/models/seen.json", json.dumps(data))

    def put_trusted(self, data):
        self.f.w(f"{RUNTIME}/models/trusted.json", json.dumps(data))

    def put_moves(self, data):
        self.f.w(f"{RUNTIME}/models/moves.json", json.dumps(data))

    def moves(self):
        p = self.f.root / RUNTIME / "models/moves.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def stage(self, to, mid="claude-opus-5-6", family="opus", how="evidence", code=0):
        return self.run_watch("stage", family, mid, to, "--how", how, code=code)

    def cfg(self):
        return self.mw.load_config(self.f.root)

    def shot(self, ok=True, rejected=0, trusted_rejected=0):
        return {"at": T0, "trusted": {"accepted": 2, "rejected": trusted_rejected},
                "shadow": {"ok": ok, "accepted": 2, "rejected": rejected}}

    def shadow_with(self, shots, since=T0):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "shadow", "since": since, "how": "x",
                                 "shadow": shots}})

    def check_move(self):
        out = self.run_watch("check")
        return out, (out["moves"] or out["held"] or [None])[0]


class TransitionTest(StageCase):
    def test_gate_to_shadow_records_the_stage(self):
        out = self.stage("shadow", how="golden runs: 6/6 cases passed twice")
        self.assertEqual((out["stage"], out["from"]), ("shadow", "gate"))
        rec = self.moves()["opus"]
        self.assertEqual((rec["id"], rec["stage"], rec["since"]), ("claude-opus-5-6", "shadow", T0))
        self.assertEqual(rec["how"], "golden runs: 6/6 cases passed twice")

    def test_canary_refused_from_gate_and_from_pending_shadow(self):
        self.assertFalse(self.stage("canary", code=1)["ok"])
        self.set_night("live", "opus")
        self.stage("shadow")
        out = self.stage("canary", code=1)
        self.assertIn("pending", out["error"])
        self.assertEqual(self.moves()["opus"]["stage"], "shadow")

    def test_canary_allowed_after_shadow_pass_no_site_or_stall(self):
        self.shadow_with([self.shot()] * 3)
        self.set_night("live", "opus")
        self.assertEqual(self.stage("canary")["from"], "shadow")
        # no-site: the night job runs another family
        self.shadow_with([])
        self.set_night("live", "sonnet")
        self.assertEqual(self.stage("canary")["stage"], "canary")
        # stalled: 14 days with fewer than three records
        self.shadow_with([self.shot()])
        self.set_night("live", "opus")
        self.now("2026-12-15T10:00:00+01:00")
        self.assertEqual(self.stage("canary")["stage"], "canary")

    def test_canary_refused_after_shadow_fail(self):
        self.set_night("live", "opus")
        self.shadow_with([self.shot(), self.shot(ok=False)])
        out = self.stage("canary", code=1)
        self.assertIn("fail", out["error"])

    def test_held_from_any_stage_and_shadow_again_from_held(self):
        self.assertEqual(self.stage("held")["from"], "gate")
        self.assertEqual(self.stage("shadow")["from"], "held")
        self.assertEqual(self.stage("held")["from"], "shadow")
        self.assertEqual(self.stage("held", code=0)["from"], "held")

    def test_shadow_refused_from_shadow_and_canary(self):
        self.stage("shadow")
        self.assertFalse(self.stage("shadow", code=1)["ok"])
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x"}})
        self.assertFalse(self.stage("shadow", code=1)["ok"])

    def test_held_from_shadow_keeps_the_shadow_evidence(self):
        self.shadow_with([self.shot(ok=False)])
        self.stage("held")
        self.assertEqual(self.moves()["opus"]["shadow"], [self.shot(ok=False)])

    def test_stage_refused_for_an_id_that_is_not_the_open_move(self):
        self.assertFalse(self.stage("shadow", mid="claude-opus-5-5", code=1)["ok"])
        self.assertFalse(self.stage("shadow", mid="claude-opus-5-7", code=1)["ok"])
        self.assertFalse(self.stage("shadow", family="sonnet", code=1)["ok"])
        self.assertFalse(self.stage("shadow", family="gpt", code=1)["ok"])
        self.assertEqual(self.moves(), {})

    def test_stage_needs_evidence(self):
        self.assertIn("--how", self.stage("shadow", how="  ", code=1)["error"])

    def test_no_move_when_trusted_is_current(self):
        self.put_trusted({"opus": {"id": "claude-opus-5-6"}})
        self.assertFalse(self.stage("held", code=1)["ok"])

    def test_trust_closes_the_move(self):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x"},
                        "sonnet": {"id": "claude-sonnet-5-6", "stage": "held", "since": T0, "how": "y"}})
        self.run_watch("trust", "opus", "claude-opus-5-6", "--how", "canary passed")
        self.assertEqual(list(self.moves()), ["sonnet"])


class NightModelsTest(StageCase):
    def plan(self, model="opus"):
        return self.mw.night_models(self.f.root, self.cfg(), model)

    def test_gate_pins_the_trusted_id(self):
        self.assertEqual(self.plan(), {"use": "claude-opus-5-5", "shadow": None, "family": "opus"})

    def test_shadow_pins_and_names_the_shadow_id(self):
        self.stage("shadow")
        self.assertEqual(self.plan(), {"use": "claude-opus-5-5", "shadow": "claude-opus-5-6", "family": "opus"})

    def test_held_pins_without_shadow(self):
        self.stage("held")
        self.assertEqual(self.plan(), {"use": "claude-opus-5-5", "shadow": None, "family": "opus"})

    def test_canary_releases_the_alias(self):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x"}})
        self.assertEqual(self.plan(), {"use": "opus", "shadow": None, "family": "opus"})

    def test_no_move_keeps_the_alias(self):
        self.put_trusted({"opus": {"id": "claude-opus-5-6"}})
        self.assertEqual(self.plan()["use"], "opus")
        self.assertEqual(self.plan("sonnet"), {"use": "sonnet", "shadow": None, "family": "sonnet"})

    def test_exact_id_or_unknown_model_is_used_as_configured(self):
        self.assertEqual(self.plan("claude-opus-5-6"), {"use": "claude-opus-5-6", "shadow": None, "family": None})
        self.assertEqual(self.plan("gpt-9"), {"use": "gpt-9", "shadow": None, "family": None})

    def test_a_newer_id_than_the_stage_is_a_fresh_gate(self):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": T0, "how": "x"}})
        seen = json.loads((self.f.root / RUNTIME / "models/seen.json").read_text(encoding="utf-8"))
        seen["claude-opus-5-7"] = {"first": T0, "last": T0, "sources": ["session"]}
        self.put_seen(seen)
        self.assertEqual(self.plan(), {"use": "claude-opus-5-5", "shadow": None, "family": "opus"})
        _, mv = self.check_move()
        self.assertEqual((mv["seen"], mv["stage"], mv["due"]), ("claude-opus-5-7", "gate", "model-move"))

    def test_unreadable_files_leave_the_configured_model(self):
        self.f.w(f"{RUNTIME}/models/moves.json", "{not json")
        self.assertEqual(self.plan()["use"], "claude-opus-5-5")  # gate still pins
        self.f.w(f"{RUNTIME}/models/trusted.json", "[]")
        self.assertEqual(self.plan()["use"], "opus")


class ShadowVerdictTest(StageCase):
    def setUp(self):
        super().setUp()
        self.set_night("live", "opus")

    def verdict(self):
        return self.check_move()[1].get("verdict")

    def test_three_good_records_pass_and_are_due(self):
        self.shadow_with([self.shot(), self.shot(rejected=1), self.shot(rejected=3, trusted_rejected=2)])
        _, mv = self.check_move()
        self.assertEqual((mv["verdict"], mv["shadow_records"], mv["due"]), ("pass", 3, "model-shadow"))

    def test_two_records_are_pending_and_not_due(self):
        self.shadow_with([self.shot(), self.shot()])
        _, mv = self.check_move()
        self.assertEqual((mv["verdict"], mv["due"]), ("pending", None))

    def test_two_more_rejections_fail(self):
        self.shadow_with([self.shot(rejected=2)])
        _, mv = self.check_move()
        self.assertEqual((mv["verdict"], mv["due"]), ("fail", "model-shadow"))

    def test_failed_call_or_broken_record_fails(self):
        self.shadow_with([self.shot(ok=False)])
        self.assertEqual(self.verdict(), "fail")
        self.shadow_with([{"at": T0, "trusted": {}, "shadow": {"ok": True, "rejected": 0}}])
        self.assertEqual(self.verdict(), "fail")
        self.shadow_with([{"at": T0, "trusted": {"rejected": 0}, "shadow": {"ok": "yes", "rejected": 0}}])
        self.assertEqual(self.verdict(), "fail")

    def test_a_fail_counts_even_with_three_good_records(self):
        self.shadow_with([self.shot()] * 3 + [self.shot(ok=False)])
        self.assertEqual(self.verdict(), "fail")

    def test_no_site_when_the_night_job_is_off_or_another_family(self):
        self.shadow_with([])
        self.set_night("off", "opus")
        self.assertEqual(self.verdict(), "no-site")
        self.set_night("live", "sonnet")
        self.assertEqual(self.verdict(), "no-site")

    def test_no_site_when_the_night_job_runs_an_exact_id(self):
        self.shadow_with([])
        self.set_night("live", "claude-opus-5-5")  # never pinned nor shadowed
        self.assertEqual(self.verdict(), "no-site")

    def test_stalled_after_fourteen_days_not_before(self):
        self.shadow_with([self.shot()])
        self.now("2026-12-15T09:59:00+01:00")
        self.assertEqual(self.verdict(), "pending")
        self.now("2026-12-15T10:00:00+01:00")
        self.assertEqual(self.verdict(), "stalled")

    def test_naive_since_never_stalls_or_crashes(self):
        self.shadow_with([], since="2026-11-01T10:00:00")
        self.now("2026-12-30T10:00:00+01:00")
        self.assertEqual(self.verdict(), "pending")


class RecordShadowTest(StageCase):
    def test_appends_only_at_shadow_for_the_open_id(self):
        mw, root, cfg = self.mw, self.f.root, self.cfg()
        self.assertFalse(mw.record_shadow(root, cfg, "opus", "claude-opus-5-6", {"rejected": 0}, {"ok": True}))
        self.stage("shadow")
        self.assertFalse(mw.record_shadow(root, cfg, "opus", "claude-opus-5-5", {"rejected": 0}, {"ok": True}))
        self.assertTrue(mw.record_shadow(root, cfg, "opus", "claude-opus-5-6", {"rejected": 1},
                                         {"ok": True, "rejected": 1}))
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual(shots, [{"at": T0, "trusted": {"rejected": 1}, "shadow": {"ok": True, "rejected": 1}}])

    def night(self, day, trusted_rejected=0, ok=True, rejected=0):
        self.now(f"2026-12-{day:02d}T03:30:00+01:00")
        return self.mw.record_shadow(self.f.root, self.cfg(), "opus", "claude-opus-5-6",
                                     {"accepted": 1, "rejected": trusted_rejected},
                                     {"ok": ok, "accepted": 1, "rejected": rejected})

    def test_keeps_the_last_ten_nights(self):
        self.stage("shadow")
        for i in range(12):
            self.night(2 + i, trusted_rejected=i)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual([s["trusted"]["rejected"] for s in shots], list(range(2, 12)))

    def test_one_record_per_night_however_many_runs(self):
        self.set_night("live", "opus")
        self.stage("shadow")
        for _ in range(3):  # catch-up at each session start, or --force
            self.night(2, trusted_rejected=1)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual(len(shots), 1)
        self.assertEqual(self.check_move()[1]["verdict"], "pending")

    def test_a_later_run_replaces_an_ok_record_but_never_a_failing_one(self):
        self.stage("shadow")
        self.night(2, ok=True)
        self.night(2, ok=False)
        self.assertFalse(self.moves()["opus"]["shadow"][0]["shadow"]["ok"])
        self.night(2, ok=True)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual((len(shots), shots[0]["shadow"]["ok"]), (1, False))
        self.night(3, ok=True, rejected=0)
        self.night(3, ok=True, rejected=1, trusted_rejected=1)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual(len(shots), 2)
        self.assertEqual(shots[1]["shadow"]["rejected"], 1)  # the later ok run of the night replaced it

    def test_a_failing_record_survives_trimming(self):
        self.set_night("live", "opus")
        self.stage("shadow")
        self.night(2, ok=False)
        for day in range(3, 15):
            self.night(day)
        shots = self.moves()["opus"]["shadow"]
        self.assertEqual(len(shots), 10)
        self.assertFalse(shots[0]["shadow"]["ok"])
        self.assertEqual(self.check_move()[1]["verdict"], "fail")


class SightingTest(StageCase):
    def test_a_stale_probe_is_dated_by_its_own_run_not_by_each_session_start(self):
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": True, "models": ["claude-sonnet-5-6"],
                                                            "at": "2026-11-20T03:00:00+01:00"}))
        self.now("2026-12-10T09:00:00+01:00")
        self.run_watch("record")
        self.now("2026-12-12T09:00:00+01:00")
        self.run_watch("record")
        rec = self.seen()["claude-sonnet-5-6"]
        self.assertEqual((rec["first"], rec["last"]), ("2026-11-20T03:00:00+01:00", "2026-11-20T03:00:00+01:00"))

    def test_a_probe_from_the_future_or_without_at_counts_as_now(self):
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": True, "models": ["claude-sonnet-5-6"],
                                                            "at": "2027-01-01T03:00:00+01:00"}))
        self.run_watch("record")
        self.assertEqual(self.seen()["claude-sonnet-5-6"]["last"], T0)

    def test_last_never_moves_back(self):
        self.put_seen({"claude-sonnet-5-6": {"first": T0, "last": "2026-12-05T10:00:00+01:00", "sources": ["night"]}})
        self.f.w(f"{RUNTIME}/night/probe.json", json.dumps({"ok": True, "models": ["claude-sonnet-5-6"],
                                                            "at": "2026-11-20T03:00:00+01:00"}))
        self.now("2026-12-10T09:00:00+01:00")
        self.run_watch("record")
        rec = self.seen()["claude-sonnet-5-6"]
        self.assertEqual((rec["last"], rec["sources"]), ("2026-12-05T10:00:00+01:00", ["night", "probe"]))

    def test_extra_ids_are_recorded_as_night_sightings(self):
        out = self.mw.record(self.f.root, self.cfg(), None, extra=["claude-sonnet-5-6", "sonnet", 7])
        self.assertEqual(out["added"], ["claude-sonnet-5-6"])
        self.assertEqual(self.seen()["claude-sonnet-5-6"]["sources"], ["night"])


class CanaryAndHeldTest(StageCase):
    def canary(self, since=T0):
        self.put_moves({"opus": {"id": "claude-opus-5-6", "stage": "canary", "since": since, "how": "x"}})

    def test_canary_due_after_seven_days_with_a_sighting(self):
        self.canary()
        self.put_seen({"claude-opus-5-5": {"first": T0, "last": T0, "sources": ["session"]},
                       "claude-opus-5-6": {"first": T0, "last": "2026-12-05T10:00:00+01:00", "sources": ["session"]}})
        self.now("2026-12-08T09:59:00+01:00")
        self.assertIsNone(self.check_move()[1]["due"])
        self.now("2026-12-08T10:00:00+01:00")
        self.assertEqual(self.check_move()[1]["due"], "model-canary")

    def test_canary_not_due_when_the_new_id_was_not_seen_in_the_window(self):
        self.canary(since="2026-12-02T10:00:00+01:00")
        self.now("2026-12-20T10:00:00+01:00")
        self.assertIsNone(self.check_move()[1]["due"])

    def test_held_is_listed_apart_and_not_due(self):
        self.stage("held", how="golden case g3 failed on both runs")
        out, mv = self.check_move()
        self.assertEqual(out["moves"], [])
        self.assertEqual((mv["family"], mv["stage"], mv["due"]), ("opus", "held", None))


class UpkeepItemsTest(unittest.TestCase):
    def test_items_per_due_kind(self):
        up = load(UPKEEP, "upkeep_under_test")
        out = {"moves": [{"family": "opus", "due": "model-move"}, {"family": "sonnet", "due": "model-canary"},
                         {"family": "haiku", "due": None}, {"family": "fable"}],
               "held": [{"family": "x", "stage": "held"}]}
        items = {i["id"]: [m["family"] for m in i["moves"]] for i in up.model_items(out)}
        self.assertEqual(items, {"model-move": ["opus", "fable"], "model-canary": ["sonnet"], "model-held": ["x"]})
        self.assertEqual(up.model_items({"moves": [], "held": []}), [])
        self.assertEqual(up.model_items({"moves": "x", "held": "y"}), [])


FAKE_SHADOW = r'''#!{py}
import json, os, sys
args = sys.argv[1:]
stdin = sys.stdin.read()
model = args[args.index("--model") + 1]
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({{"args": args, "stdin": stdin, "model": model}}) + "\n")
if "--json-schema" not in args:
    print(json.dumps({{"type": "result", "is_error": False, "result": "ok", "modelUsage": {{model: {{}}}}}}))
    sys.exit(0)
shadow = model == os.environ.get("FAKE_SHADOW_MODEL")
if shadow and os.environ.get("FAKE_STATE"):
    st = os.environ["FAKE_STATE"]
    with open(os.environ["FAKE_LOG"] + ".state", "w", encoding="utf-8") as f:
        f.write(open(st, encoding="utf-8").read() if os.path.exists(st) else "{{}}")
if shadow and os.environ.get("FAKE_SHADOW_MODE") == "exit":
    sys.stderr.write("model not available\n")
    sys.exit(1)
ops = json.loads(open(os.environ["FAKE_SHADOW_OPS" if shadow else "FAKE_OPS"], encoding="utf-8").read())
used = os.environ.get("FAKE_ALIAS_ID", model) if model == "sonnet" else model
print(json.dumps({{"type": "result", "is_error": False, "result": "", "structured_output": ops,
                  "total_cost_usd": 0.1, "modelUsage": {{used: {{"outputTokens": 9}}}}}}))
'''


class NightShadowTest(NightCase):
    """The night worker under a model move: pinned, shadow beside it, nothing from the shadow applied."""

    def setUp(self):
        super().setUp()
        root = self.b.root
        dst = root / WATCH.relative_to(SRC)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(WATCH, dst)
        self.fake.write_text(FAKE_SHADOW.format(py=PY), encoding="utf-8")
        self.shadow_ops = self.work / "shadow-ops.json"
        self.shadow_ops.write_text(json.dumps({"operations": [], "signal": "x"}), encoding="utf-8")
        self.set_night({"mode": "shadow", "model": "sonnet"})
        rt = root / ".brain/runtime.nosync/models"
        rt.mkdir(parents=True, exist_ok=True)
        (rt / "seen.json").write_text(json.dumps({
            "claude-sonnet-5-5": {"first": T0, "last": T0, "sources": ["probe"]},
            "claude-sonnet-5-6": {"first": T0, "last": T0, "sources": ["probe"]}}), encoding="utf-8")
        (rt / "trusted.json").write_text(json.dumps({"sonnet": {"id": "claude-sonnet-5-5", "how": "baseline"}}),
                                         encoding="utf-8")
        self.rt = rt
        self.add_session("s1", prompts=["please ingest the anthropic memory page", "again"], skills=["llm-wiki"])
        self.set_ops([self.good_op()])

    def stage_rec(self, stage):
        (self.rt / "moves.json").write_text(json.dumps({"sonnet": {
            "id": "claude-sonnet-5-6", "stage": stage, "since": T0, "how": "x"}}), encoding="utf-8")

    def run_shadow(self, mode="ok"):
        os.environ["FAKE_SHADOW_MODEL"] = "claude-sonnet-5-6"
        os.environ["FAKE_SHADOW_OPS"] = str(self.shadow_ops)
        os.environ["FAKE_SHADOW_MODE"] = mode
        try:
            return self.run_job()
        finally:
            for k in ("FAKE_SHADOW_MODEL", "FAKE_SHADOW_OPS", "FAKE_SHADOW_MODE"):
                os.environ.pop(k, None)

    def models_called(self):
        return [c["model"] for c in self.calls()]

    def shots(self):
        return json.loads((self.rt / "moves.json").read_text(encoding="utf-8"))["sonnet"].get("shadow", [])

    def test_gate_pins_every_call_to_the_trusted_id(self):
        rc, out, err = self.run_shadow()
        self.assertEqual(rc, 0, err)
        self.assertEqual(set(self.models_called()), {"claude-sonnet-5-5"})
        self.assertNotIn("model_shadow", out)

    def test_shadow_runs_beside_and_is_recorded_not_applied(self):
        self.stage_rec("shadow")
        bad = dict(self.good_op(), target="skill:nope")  # rejected by the validator
        self.shadow_ops.write_text(json.dumps({"operations": [bad, bad], "signal": "x"}), encoding="utf-8")
        before = self.tree()
        rc, out, err = self.run_shadow()
        self.assertEqual(rc, 0, err)
        workers = [c["model"] for c in self.worker_calls()]
        self.assertEqual(workers, ["claude-sonnet-5-5", "claude-sonnet-5-6"])
        self.assertEqual(self.worker_calls()[0]["stdin"], self.worker_calls()[1]["stdin"])
        self.assertEqual(out["accepted"], 1)  # the used run's numbers, not the shadow's
        self.assertEqual(out["model_shadow"]["rejected"], 2)
        self.assertTrue(out["model_shadow"]["recorded"])
        self.assertEqual(self.tree(), before)
        shot = self.shots()[0]
        self.assertEqual((shot["trusted"], shot["shadow"]["ok"], shot["shadow"]["accepted"], shot["shadow"]["rejected"]),
                         ({"accepted": 1, "rejected": 0}, True, 0, 2))

    def test_live_night_applies_only_the_used_run(self):
        self.set_night({"mode": "live", "model": "sonnet"})
        self.stage_rec("shadow")
        other = dict(self.good_op(), lesson="A lesson only the shadow model proposed, never to be written.")
        self.shadow_ops.write_text(json.dumps({"operations": [other], "signal": "x"}), encoding="utf-8")
        rc, out, err = self.run_shadow()
        self.assertEqual(rc, 0, err)
        written = b"".join(self.tree().values())
        self.assertIn(b"Fetch the source page before writing its raw record.", written)
        self.assertNotIn(b"only the shadow model proposed", written)
        self.assertEqual(self.shots()[0]["shadow"]["accepted"], 1)

    def test_failed_shadow_call_is_a_failed_record_and_the_night_succeeds(self):
        self.stage_rec("shadow")
        rc, out, err = self.run_shadow(mode="exit")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out["result"], "shadow")
        self.assertFalse(self.shots()[0]["shadow"]["ok"])
        self.assertIn("model not available", self.shots()[0]["shadow"]["error"])

    def test_canary_runs_on_the_alias_with_no_shadow(self):
        self.stage_rec("canary")
        rc, out, err = self.run_shadow()
        self.assertEqual(rc, 0, err)
        self.assertEqual(set(self.models_called()), {"sonnet"})
        self.assertNotIn("model_shadow", out)

    def test_canary_night_records_the_real_model_for_the_window(self):
        self.stage_rec("canary")
        old = "2026-11-10T03:00:00+01:00"  # sighted before this night (NOW)
        (self.rt / "seen.json").write_text(json.dumps({
            "claude-sonnet-5-5": {"first": old, "last": old, "sources": ["probe"]},
            "claude-sonnet-5-6": {"first": old, "last": old, "sources": ["probe"]}}), encoding="utf-8")
        os.environ["FAKE_ALIAS_ID"] = "claude-sonnet-5-6"
        try:
            rc, out, err = self.run_shadow()
        finally:
            os.environ.pop("FAKE_ALIAS_ID", None)
        self.assertEqual(rc, 0, err)
        rec = json.loads((self.rt / "seen.json").read_text(encoding="utf-8"))["claude-sonnet-5-6"]
        self.assertIn("night", rec["sources"])
        self.assertEqual(rec["last"], NOW)

    def test_shadow_runs_after_the_night_state_is_saved(self):
        self.stage_rec("shadow")
        os.environ["FAKE_STATE"] = str(self.night_dir() / "state.json")
        try:
            rc, out, err = self.run_shadow()
        finally:
            os.environ.pop("FAKE_STATE", None)
        self.assertEqual(rc, 0, err)
        at_shadow = json.loads(Path(str(self.log) + ".state").read_text(encoding="utf-8"))
        self.assertEqual(at_shadow.get("last_date"), NOW[:10])  # saved before the shadow call began
        self.assertEqual(self.worker_calls()[-1]["model"], "claude-sonnet-5-6")

    def test_held_stays_pinned(self):
        self.stage_rec("held")
        rc, out, err = self.run_shadow()
        self.assertEqual(rc, 0, err)
        self.assertEqual(set(self.models_called()), {"claude-sonnet-5-5"})

    def test_without_model_watch_the_alias_is_used(self):
        (self.b.root / WATCH.relative_to(SRC)).unlink()
        rc, out, err = self.run_shadow()
        self.assertEqual(rc, 0, err)
        self.assertEqual(set(self.models_called()), {"sonnet"})


if __name__ == "__main__":
    unittest.main()
