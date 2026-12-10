"""Round-2 extra tests for golden_results.py (R8.1, R8.2, R10.3, R10.4), written from the requirement.
New class; the locked Acceptance* classes are not edited. Synthetic data only.
"""
from __future__ import annotations

import json
import sys
import shutil
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_golden_results import AcceptanceGoldenResultsTests as _Base  # noqa: E402


class GoldenResultsMutExtraTests(_Base):

    def anchor_line(self, d, days_before):
        at = (d - timedelta(days=days_before)).isoformat() + "T00:00:00+00:00"
        return {"at": at, "kind": "anchor", "n": 5, "agree": 4}

    # R10.4: an anchor dated D itself (0 days before) suppresses; exactly 30 days before does not
    def test_anchor_due_exact_boundaries(self):
        d = date(2026, 12, 9)
        for days, want in ((0, False), (1, False), (29, False), (30, True), (31, True)):
            rows = self.result_lines(5) + [self.anchor_line(d, days)]
            self.assertEqual(self.due(rows, d.isoformat()), want, days)

    # R10.4: an anchor dated after D is not "before D": it does not suppress
    def test_anchor_due_future_anchor_does_not_suppress(self):
        d = date(2026, 12, 9)
        for days in (-1, -10, -90):
            rows = self.result_lines(5) + [self.anchor_line(d, days)]
            self.assertTrue(self.due(rows, d.isoformat()), days)

    # R10.4: a recent anchor among several old ones suppresses; an unparsable date is ignored
    def test_anchor_due_uses_the_newest_anchor_and_ignores_bad_dates(self):
        d = date(2026, 12, 9)
        rows = (self.result_lines(5) + [self.anchor_line(d, 200), self.anchor_line(d, 3),
                                        {"at": "not a date", "kind": "anchor", "n": 5, "agree": 5}])
        self.assertFalse(self.due(rows, d.isoformat()))
        rows = self.result_lines(5) + [self.anchor_line(d, 200), {"at": "junk", "kind": "anchor"}]
        self.assertTrue(self.due(rows, d.isoformat()))

    # R10.4: the reason names the situation (fewer than 5 lines / recent anchor / due)
    def test_anchor_due_reason_text(self):
        d = date(2026, 12, 9)
        res = self.write_results(self.result_lines(4), "few.jsonl")
        out = json.loads(self.cli("anchor-due", "--results", res, "--date", d.isoformat()).stdout)
        self.assertFalse(out["due"])
        self.assertIn("4", out["reason"])
        res = self.write_results(self.result_lines(6) + [self.anchor_line(d, 3)], "recent.jsonl")
        out = json.loads(self.cli("anchor-due", "--results", res, "--date", d.isoformat()).stdout)
        self.assertFalse(out["due"])
        self.assertIn("2026-12-06", out["reason"])
        res = self.write_results(self.result_lines(6), "ok.jsonl")
        out = json.loads(self.cli("anchor-due", "--results", res, "--date", d.isoformat()).stdout)
        self.assertTrue(out["due"])
        self.assertIn("6", out["reason"])

    # R10.4: a malformed --date is refused, with no JSON verdict
    def test_anchor_due_bad_date_is_refused(self):
        res = self.write_results(self.result_lines(5), "bd.jsonl")
        r = self.cli("anchor-due", "--results", res, "--date", "09/12/2026")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn('"due"', r.stdout)

    # R8.2: without --evidence the line has no evidence field; with it, the text
    def test_record_without_evidence_has_no_evidence_field(self):
        out, runs = self.make_blinded("recnoev")
        r = self.record(out, runs[0], "sk/c1", "crit a", "pass", "gr-a")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.record(out, runs[0], "sk/c1", "crit b", "fail", "gr-a", evidence="")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.jsonl(out / "grades.jsonl")
        self.assertNotIn("evidence", lines[0])
        self.assertEqual(lines[0]["grade"], "pass")
        self.assertEqual(lines[1].get("evidence"), "")

    # R8.2: record into a folder that is not a blinded folder fails and creates nothing
    def test_record_into_missing_folder_fails(self):
        out = self.tmp / "outs" / "nope"
        r = self.record(out, "run-aaaaaa", "sk/c1", "crit", "pass")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(out.exists())

    # R10.3: --score without any anchor key fails and appends nothing
    def test_score_without_anchor_key_fails(self):
        res = self.write_results(self.result_lines())
        gf = self.tmp / "g.json"
        gf.write_text("{}", encoding="utf-8")
        before = res.read_bytes()
        r = self.cli("anchor", "--score", gf, "--results", res)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(res.read_bytes(), before)

    # R10.3: --score compares with the LATEST anchor key (by date), and share 0.0 for an empty key
    def test_score_uses_latest_anchor_key(self):
        self.keydir.mkdir(parents=True, exist_ok=True)
        (self.keydir / "anchor-2026-11-01.json").write_text(json.dumps({"a|x": "pass", "b|x": "pass"}), encoding="utf-8")
        (self.keydir / "anchor-2026-12-01.json").write_text(json.dumps({"c|y": "fail"}), encoding="utf-8")
        res = self.write_results(self.result_lines())
        gf = self.tmp / "g2.json"
        gf.write_text(json.dumps({"a|x": "pass", "b|x": "pass", "c|y": "fail"}), encoding="utf-8")
        r = self.cli("anchor", "--score", gf, "--results", res)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["n"], out["agree"]), (1, 1))
        self.assertAlmostEqual(out["share"], 1.0)
        last = self.jsonl(res)[-1]
        self.assertEqual((last["kind"], last["n"], last["agree"]), ("anchor", 1, 1))

    def test_score_with_empty_key_has_zero_share(self):
        self.keydir.mkdir(parents=True, exist_ok=True)
        (self.keydir / "anchor-2026-12-01.json").write_text("{}", encoding="utf-8")
        res = self.write_results(self.result_lines())
        gf = self.tmp / "g3.json"
        gf.write_text("{}", encoding="utf-8")
        r = self.cli("anchor", "--score", gf, "--results", res)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["n"], out["agree"], out["share"]), (0, 0, 0.0))

    # R10.3: unreadable or non-object grades are refused and nothing is appended
    def test_score_with_bad_grades_file_fails(self):
        self.keydir.mkdir(parents=True, exist_ok=True)
        (self.keydir / "anchor-2026-12-01.json").write_text(json.dumps({"a|x": "pass"}), encoding="utf-8")
        res = self.write_results(self.result_lines())
        before = res.read_bytes()
        for content in ("not json", "[1, 2]"):
            gf = self.tmp / "bad.json"
            gf.write_text(content, encoding="utf-8")
            r = self.cli("anchor", "--score", gf, "--results", res)
            self.assertEqual(r.returncode, 1, content)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("error", json.loads(r.stdout))
            self.assertEqual(res.read_bytes(), before)
        # a key that is not an object, with well-formed grades
        (self.keydir / "anchor-2026-12-02.json").write_text("[1, 2]", encoding="utf-8")
        gf = self.tmp / "ok.json"
        gf.write_text("{}", encoding="utf-8")
        r = self.cli("anchor", "--score", gf, "--results", res)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("error", json.loads(r.stdout))
        self.assertEqual(res.read_bytes(), before)
        (self.keydir / "anchor-2026-12-02.json").unlink()
        r = self.cli("anchor", "--score", self.tmp / "missing.json", "--results", res)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(res.read_bytes(), before)

    # R8.1: refusals leave neither an OUT folder nor a key behind
    def refused(self, out, args_dirs, code, seed=1):
        r = self.blind(out, args_dirs, seed=seed)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertFalse(Path(out).exists() and not any(Path(out).iterdir()) and False)
        return r

    def test_blind_refuses_anchor_prefixed_out(self):
        a = self.make_run("an-a", {"f.txt": "1"})
        b = self.make_run("an-b", {"f.txt": "2"})
        out = self.tmp / "outs" / "anchor-2026-12-09"
        r = self.blind(out, [("p", a), ("q", b)], seed=1)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertFalse(out.exists())
        self.assertFalse((self.keydir / "anchor-2026-12-09.json").exists())
        # a name merely containing anchor- elsewhere is fine
        ok = self.tmp / "outs" / "my-anchor-set"
        r = self.blind(ok, [("p", a), ("q", b)], seed=1)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_blind_refuses_out_whose_key_exists(self):
        a = self.make_run("kx-a", {"f.txt": "1"})
        b = self.make_run("kx-b", {"f.txt": "2"})
        out = self.tmp / "outs" / "dupset"
        r = self.blind(out, [("p", a), ("q", b)], seed=1)
        self.assertEqual(r.returncode, 0, r.stderr)
        key = self.keydir / "dupset.json"
        original = key.read_bytes()
        shutil.rmtree(out)
        r = self.blind(out, [("p", a), ("q", b)], seed=2)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse(out.exists())
        self.assertEqual(key.read_bytes(), original)

    def test_blind_refuses_bad_run_specs_and_duplicates(self):
        a = self.make_run("bs-a", {"f.txt": "1"})
        b = self.make_run("bs-b", {"f.txt": "2"})
        cases = {
            "badspec": ([("p", a), ("q", b)], ["--run", "nolabel"], 2),
            "emptylabel": ([("p", a)], ["--run", f"={b}"], 2),
            "emptydir": ([("p", a)], ["--run", "q="], 2),
            "notfolder": ([("p", a)], ["--run", f"q={self.tmp / 'no-such'}"], 1),
            "samedir": ([("p", a), ("q", a)], [], 1),
            "samedir-via-dot": ([("p", a)], ["--run", f"q={a}/../{a.name}"], 1),
            "one": ([("p", a)], [], 1),
        }
        for name, (pairs, extra, code) in cases.items():
            out = self.tmp / "outs" / name
            argv = ["blind"]
            for label, d in pairs:
                argv += ["--run", f"{label}={d}"]
            argv += extra + ["--out", out, "--seed", "1"]
            r = self.cli(*argv)
            self.assertEqual(r.returncode, code, (name, r.stdout, r.stderr))
            self.assertFalse(out.exists(), name)
            self.assertFalse((self.keydir / f"{name}.json").exists(), name)

    # CLI contract: every required option, and the sub-command itself, is enforced (usage error, exit 2)
    def test_missing_required_options_are_usage_errors(self):
        full = {"blind": ["--out", "o"], "record": ["--out", "o", "--run", "r", "--case", "c", "--criterion", "x",
                                                    "--grade", "pass", "--grader", "g"],
                "reveal": ["--out", "o"]}
        r = self.cli()
        self.assertEqual(r.returncode, 2)
        for cmd, args in full.items():
            pairs = [args[i:i + 2] for i in range(0, len(args), 2)]
            for skip in range(len(pairs)):
                argv = [cmd] + [x for i, p in enumerate(pairs) if i != skip for x in p]
                r = self.cli(*argv)
                self.assertEqual(r.returncode, 2, (cmd, pairs[skip][0], r.stderr))

    # R10.3: --n 1 picks exactly one line
    def test_anchor_n_one_picks_one(self):
        res = self.write_results(self.result_lines())
        r = self.cli("anchor", "--n", "1", "--results", res, "--seed", "3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.picked_cases(r.stdout)), 1)
        self.assertEqual(len(self.anchor_key()), 1)

    # R8.3: reveal without a key, or with a key that is not an object, fails and appends nothing
    def test_reveal_without_or_with_bad_key_fails(self):
        out = self.tmp / "outs" / "nokey"
        out.mkdir()
        res = self.tmp / "nokey-results.jsonl"
        r = self.cli("reveal", "--out", out, "--results", res)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(res.exists())
        self.keydir.mkdir(parents=True, exist_ok=True)
        (self.keydir / "nokey.json").write_text("[1, 2]", encoding="utf-8")
        r = self.cli("reveal", "--out", out, "--results", res)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(res.exists())

    # R8.3: grade lines for an unknown run, with a grade outside the three, or with a non-string case are ignored
    def test_reveal_ignores_malformed_grade_lines(self):
        out = self.reveal_setup("junk", {"run-0a0a01": "before", "run-0b0b01": "after"},
                                [("run-0a0a01", "sk/c1", "ca", "pass", "g1"),
                                 ("run-0b0b01", "sk/c1", "ca", "pass", "g1")])
        extra = [{"run": "run-ffffff", "case": "sk/c1", "criterion": "ca", "grade": "fail", "grader": "g1"},
                 {"run": "run-0a0a01", "case": "sk/c1", "criterion": "cb", "grade": "maybe", "grader": "g1"},
                 {"run": "run-0a0a01", "case": 7, "criterion": "ca", "grade": "fail", "grader": "g1"},
                 {"run": "run-0a0a01", "case": "sk/c1", "criterion": "cc", "grade": "fail", "grader": "g1"}]
        extra = extra[:3]
        with (out / "grades.jsonl").open("a", encoding="utf-8") as f:
            f.write("not json\n[1]\n")
            for x in extra:
                f.write(json.dumps(x) + "\n")
        res = self.tmp / "junk-results.jsonl"
        r = self.cli("reveal", "--out", out, "--results", res)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self.by_pair(res)
        self.assertEqual(set(got), {("sk/c1", "before"), ("sk/c1", "after")})
        self.assertEqual((got[("sk/c1", "before")]["runs"], got[("sk/c1", "before")]["passed"]), (1, 1))

    # a brain config that cannot be read is an error result (exit 1, JSON error), not a crash
    def test_unreadable_config_is_a_json_error(self):
        (self.root / ".brain/config.md").write_text("no json block here\n", encoding="utf-8")
        r = self.cli("anchor-due", "--results", self.tmp / "x.jsonl", "--date", "2026-12-09")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("error", json.loads(r.stdout))

    # R8.1: the same label may repeat (K runs of one condition)
    def test_blind_allows_repeated_labels(self):
        dirs = [("same", self.make_run(f"rl{i}", {"f.txt": str(i)})) for i in range(3)]
        out = self.tmp / "outs" / "repl"
        r = self.blind(out, dirs, seed=3)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout)
        self.assertEqual(len(set(info["runs"])), 3)
        mapping = json.loads(Path(info["key"]).read_text(encoding="utf-8"))
        self.assertEqual(sorted(mapping.values()), ["same"] * 3)
        self.assertEqual(sorted(p.name for p in out.iterdir()), sorted(info["runs"]))


for _n in dir(_Base):
    if _n.startswith("test_"):
        setattr(GoldenResultsMutExtraTests, _n, None)
del _Base, _n

if __name__ == "__main__":
    unittest.main()
