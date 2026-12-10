"""Acceptance tests for R8, R9 and R10.3-R10.4 (evals-observability requirement, P3 and P5).

Run: python3 -m unittest discover -s .brain/evals/hooks -p test_golden_results.py -v
Synthetic data in temp folders only. The script is run as a subprocess on a temp brain root
(CLAUDE_PROJECT_DIR and cwd point at it).
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path


class AcceptanceGoldenResultsTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[3]
    SCRIPT = ROOT / ".claude/skills/brain-lint/scripts/golden_results.py"
    CONFIG = ('# Config\n\n```json brain-config\n'
              '{"timezone": "Europe/Rome", "paths": {"runtime": ".brain/runtime.nosync"}}\n```\n')

    # ---- helpers -------------------------------------------------------------------------
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="acc-golden-results-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "brain"
        (self.root / ".brain").mkdir(parents=True)
        (self.root / "AGENTS.md").write_text("# test brain\n", encoding="utf-8")
        (self.root / ".brain/config.md").write_text(self.CONFIG, encoding="utf-8")
        (self.tmp / "outs").mkdir()
        self.keydir = self.root / ".brain/runtime.nosync/golden-keys"

    def cli(self, *args):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_REMOTE"}
        env["CLAUDE_PROJECT_DIR"] = str(self.root)
        return subprocess.run([sys.executable, "-B", str(self.SCRIPT), *map(str, args)],
                              cwd=self.root, env=env, capture_output=True, text=True, timeout=60)

    def make_run(self, name, files):
        d = self.tmp / "runs" / name
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text, encoding="utf-8")
        return d

    def tree(self, d):
        return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(Path(d).rglob("*")) if p.is_file()}

    def jsonl(self, path):
        return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]

    def blind(self, out, labels_dirs, seed=None):
        args = ["blind"]
        for label, d in labels_dirs:
            args += ["--run", f"{label}={d}"]
        args += ["--out", out]
        if seed is not None:
            args += ["--seed", str(seed)]
        return self.cli(*args)

    def record(self, out, run, case, criterion, grade, grader="g1", evidence=None):
        args = ["record", "--out", out, "--run", run, "--case", case, "--criterion", criterion,
                "--grade", grade, "--grader", grader]
        if evidence is not None:
            args += ["--evidence", evidence]
        return self.cli(*args)

    def reveal_setup(self, name, mapping, grades):
        """Key written by hand (the spec reveals runs per label; blind takes unique labels)."""
        out = self.tmp / "outs" / name
        for op in mapping:
            (out / op).mkdir(parents=True)
        self.keydir.mkdir(parents=True, exist_ok=True)
        key = self.keydir / f"{name}.json"
        key.write_text(json.dumps(mapping), encoding="utf-8")
        key.chmod(0o600)
        for op, case, crit, grade, grader in grades:
            r = self.record(out, op, case, crit, grade, grader)
            self.assertEqual(r.returncode, 0, r.stderr)
        return out

    def find_forward(self, obj, case):
        if isinstance(obj, dict):
            if obj.get("case") == case and "forward_only" in obj:
                return obj["forward_only"]
            for k, v in obj.items():
                if k == case and isinstance(v, dict) and "forward_only" in v:
                    return v["forward_only"]
                r = self.find_forward(v, case)
                if r is not None:
                    return r
        elif isinstance(obj, list):
            for v in obj:
                r = self.find_forward(v, case)
                if r is not None:
                    return r
        return None

    def by_pair(self, path):
        return {(x["case"], x["label"]): x for x in self.jsonl(path)}

    # ---- R8.1 blind ----------------------------------------------------------------------
    def test_blind_copies_runs_under_opaque_names_and_writes_key(self):
        """Fails if blind keeps labels as folder names, copies a run into the wrong folder, drops nested
        files, modifies the source, puts the key inside OUT, or writes it with a mode other than 0600."""
        a = self.make_run("src-one", {"x.txt": "alpha", "sub/y.txt": "beta"})
        b = self.make_run("src-two", {"x.txt": "gamma"})
        before = (self.tree(a), self.tree(b))
        out = self.tmp / "outs" / "blindset"
        r = self.blind(out, [("red", a), ("blue", b)], seed=7)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout)
        names = sorted(p.name for p in out.iterdir())
        self.assertEqual(len(names), 2)
        for n in names:
            self.assertRegex(n, r"^run-[0-9a-f]{6}$")
        self.assertEqual(sorted(info["runs"]), names)
        self.assertEqual(Path(info["out"]).resolve(), out.resolve())
        key = Path(info["key"])
        self.assertEqual(key.resolve(), (self.keydir / "blindset.json").resolve())
        self.assertFalse(str(key.resolve()).startswith(str(out.resolve())))
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        mapping = json.loads(key.read_text(encoding="utf-8"))
        self.assertEqual(set(mapping), set(names))
        self.assertEqual(sorted(mapping.values()), ["blue", "red"])
        src = {"red": a, "blue": b}
        for op, label in mapping.items():
            self.assertEqual(self.tree(out / op), self.tree(src[label]))
        self.assertEqual((self.tree(a), self.tree(b)), before)

    def test_blind_seed_reproducible_and_otherwise_random(self):
        """Fails if --seed does not fix names and order, or if names/order ignore the seed (no shuffle,
        fixed names)."""
        dirs = [(f"L{i}", self.make_run(f"s{i}", {"f.txt": f"v{i}"})) for i in range(4)]
        first, second = [], []
        for n, bucket in ((1, first), (2, second)):
            r = self.blind(self.tmp / "outs" / f"rep{n}", dirs, seed=42)
            self.assertEqual(r.returncode, 0, r.stderr)
            info = json.loads(r.stdout)
            mapping = json.loads(Path(info["key"]).read_text(encoding="utf-8"))
            bucket.append((info["runs"], mapping))
        self.assertEqual(first, second)
        orders, names = set(), set()
        for seed in range(12):
            r = self.blind(self.tmp / "outs" / f"seed{seed}", dirs, seed=seed)
            self.assertEqual(r.returncode, 0, r.stderr)
            info = json.loads(r.stdout)
            mapping = json.loads(Path(info["key"]).read_text(encoding="utf-8"))
            orders.add(tuple(mapping[o] for o in info["runs"]))
            names.add(tuple(info["runs"]))
        self.assertGreater(len(orders), 1)
        self.assertGreater(len(names), 1)

    def test_blind_refuses_existing_out_and_single_run(self):
        """Fails if blind overwrites or merges into an existing OUT, accepts a single run, or leaves an OUT
        or a key behind after refusing."""
        a = self.make_run("only", {"f.txt": "1"})
        b = self.make_run("other", {"f.txt": "2"})
        out = self.tmp / "outs" / "exists"
        out.mkdir()
        (out / "marker.txt").write_text("keep", encoding="utf-8")
        r = self.blind(out, [("p", a), ("q", b)], seed=1)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.tree(out), {"marker.txt": b"keep"})
        self.assertFalse((self.keydir / "exists.json").exists())
        one = self.tmp / "outs" / "single"
        r = self.blind(one, [("p", a)], seed=1)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(one.exists())
        self.assertFalse((self.keydir / "single.json").exists())

    # ---- R8.2 record ---------------------------------------------------------------------
    def make_blinded(self, name):
        a = self.make_run(f"{name}-a", {"f.txt": "1"})
        b = self.make_run(f"{name}-b", {"f.txt": "2"})
        out = self.tmp / "outs" / name
        r = self.blind(out, [("lab-one", a), ("lab-two", b)], seed=3)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out, json.loads(r.stdout)["runs"]

    def test_record_appends_one_line_per_call_with_all_values(self):
        """Fails if record overwrites grades.jsonl instead of appending, loses a value (run, case,
        criterion, grade, grader, evidence), or rejects a valid grade."""
        out, runs = self.make_blinded("rec1")
        calls = [(runs[0], "sk/c1", "opens with the result", "pass", "gr-a", "line 1: \"done\""),
                 (runs[1], "sk/c1", "no filler", "fail", "gr-b", "line 4: \"Great question\""),
                 (runs[0], "sk/c2", "cites a source", "unknown", "gr-a", None)]
        for i, (run, case, crit, grade, grader, ev) in enumerate(calls, 1):
            r = self.record(out, run, case, crit, grade, grader, ev)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = self.jsonl(out / "grades.jsonl")
            self.assertEqual(len(lines), i)
            vals = list(lines[-1].values())
            for want in (run, case, crit, grade, grader) + ((ev,) if ev else ()):
                self.assertIn(want, vals)

    def test_record_refuses_grades_outside_the_three(self):
        """Fails if record accepts a grade other than pass, fail or unknown (case-sensitive), or exits with
        a code other than 2 for it, or writes a line anyway."""
        out, runs = self.make_blinded("rec2")
        for bad in ("maybe", "PASS", "Pass", "", "passed", "ok"):
            r = self.record(out, runs[0], "sk/c1", "crit", bad)
            self.assertEqual(r.returncode, 2, f"grade {bad!r}")
        gp = out / "grades.jsonl"
        self.assertTrue(not gp.exists() or gp.read_text(encoding="utf-8").strip() == "")

    # ---- R8.4 blindness ------------------------------------------------------------------
    def test_no_label_leaks_into_out_or_output_before_reveal(self):
        """Fails if blind or record print a label, or leave one in a folder name, file name or file content
        inside OUT, or in the key path (the key lives only in the runtime folder)."""
        labels = ["zqbeforezq", "zqafterzq", "zqthirdzq"]
        dirs = [(lab, self.make_run(f"lk{i}", {"f.txt": f"content {i}"})) for i, lab in enumerate(labels)]
        out = self.tmp / "outs" / "leakset"
        r = self.blind(out, dirs, seed=5)
        self.assertEqual(r.returncode, 0, r.stderr)
        seen = [r.stdout, r.stderr]
        runs = json.loads(r.stdout)["runs"]
        for run in runs:
            rr = self.record(out, run, "sk/c1", "crit", "pass", "gr", "evidence text")
            self.assertEqual(rr.returncode, 0, rr.stderr)
            seen += [rr.stdout, rr.stderr]
        for p in out.rglob("*"):
            seen.append(p.relative_to(out).as_posix())
            if p.is_file():
                seen.append(p.read_text(encoding="utf-8", errors="replace"))
        for lab in labels:
            for text in seen:
                self.assertNotIn(lab, text)

    # ---- R8.3 reveal ---------------------------------------------------------------------
    def base_scenario(self, name="rv"):
        m = {"run-0a0a01": "before", "run-0a0a02": "before", "run-0a0a03": "before",
             "run-0b0b01": "after", "run-0b0b02": "after", "run-0b0b03": "after"}
        P, F, U = "pass", "fail", "unknown"
        g = []
        # c1: before r2 fails one criterion; after all pass
        for op, ca, cb, gr in (("run-0a0a01", P, P, "g-zed"), ("run-0a0a02", P, F, "g-alpha"),
                               ("run-0a0a03", P, P, "g-zed"), ("run-0b0b01", P, P, "g-alpha"),
                               ("run-0b0b02", P, P, "g-alpha"), ("run-0b0b03", P, P, "g-alpha")):
            g += [(op, "sk/c1", "ca", ca, gr), (op, "sk/c1", "cb", cb, gr)]
        # c2: after has one unknown run
        for op in ("run-0a0a01", "run-0a0a02", "run-0a0a03", "run-0b0b01", "run-0b0b02"):
            g.append((op, "sk/c2", "ca", P, "g1"))
        g.append(("run-0b0b03", "sk/c2", "ca", U, "g1"))
        # c3: partial grading, fewer than K graded runs
        for op in ("run-0a0a01", "run-0b0b01", "run-0b0b02"):
            g.append((op, "sk/c3", "ca", P, "g1"))
        return self.reveal_setup(name, m, g)

    def test_reveal_counts_and_appends_result_lines(self):
        """Fails if reveal miscounts graded/passed/unknown runs, treats an unknown as pass, requires all
        criteria to pass wrongly (any fail still passes the run), sets pass_k true with fewer than K graded
        runs, mislists graders, drops fields, or overwrites existing lines of the results file."""
        out = self.base_scenario()
        results = self.tmp / "results.jsonl"
        results.write_text('{"old": 1}\n', encoding="utf-8")
        r = self.cli("reveal", "--out", out, "--results", results)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.jsonl(results)
        self.assertEqual(lines[0], {"old": 1})
        self.assertEqual(len(lines), 7)
        got = {(x["case"], x["label"]): x for x in lines[1:]}
        want = {("sk/c1", "before"): (3, 2, 0, False, ["g-alpha", "g-zed"]),
                ("sk/c1", "after"): (3, 3, 0, True, ["g-alpha"]),
                ("sk/c2", "before"): (3, 3, 0, True, ["g1"]),
                ("sk/c2", "after"): (3, 2, 1, False, ["g1"]),
                ("sk/c3", "before"): (1, 1, 0, False, ["g1"]),
                ("sk/c3", "after"): (2, 2, 0, False, ["g1"])}
        self.assertEqual(set(got), set(want))
        for pair, (runs, passed, unk, pk, graders) in want.items():
            x = got[pair]
            self.assertEqual((x["runs"], x["passed"], x["unknown"], x["pass_k"], x["k"], x["graders"]),
                             (runs, passed, unk, pk, 3, graders), pair)
            self.assertTrue(isinstance(x["at"], str) and x["at"], pair)

    def test_reveal_forward_only_field(self):
        """Fails if forward_only is wrong: 'regressed' when after passed fewer runs than before, 'ok' when
        not, 'n/a' when before or after is absent; or if it is missing from the printed JSON."""
        out = self.base_scenario("rv2")
        r = self.cli("reveal", "--out", out, "--results", self.tmp / "r2.jsonl")
        self.assertEqual(r.returncode, 0, r.stderr)
        printed = json.loads(r.stdout)
        self.assertEqual(self.find_forward(printed, "sk/c1"), "ok")
        self.assertEqual(self.find_forward(printed, "sk/c2"), "regressed")
        self.assertEqual(self.find_forward(printed, "sk/c3"), "ok")
        for have in ("after", "before"):
            m = {"run-0c0c01": have, "run-0c0c02": "other"}
            g = [(op, "sk/c9", "ca", "pass", "g1") for op in m]
            o = self.reveal_setup(f"only-{have}", m, g)
            rr = self.cli("reveal", "--out", o, "--results", self.tmp / f"r-{have}.jsonl")
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertEqual(self.find_forward(json.loads(rr.stdout), "sk/c9"), "n/a", have)

    def test_reveal_k_option_and_default_results_path(self):
        """Fails if --k is ignored (k stays 3 or pass_k ignores it), or if without --results the lines are
        not appended to .brain/evals/results/golden.jsonl under the brain root."""
        out = self.base_scenario("rv3")
        results = self.tmp / "k2.jsonl"
        r = self.cli("reveal", "--out", out, "--k", "2", "--results", results)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = self.by_pair(results)
        self.assertEqual(got[("sk/c3", "after")]["k"], 2)
        self.assertTrue(got[("sk/c3", "after")]["pass_k"])      # 2 graded, all passed, K=2
        self.assertFalse(got[("sk/c3", "before")]["pass_k"])    # 1 graded < K
        r = self.cli("reveal", "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        default = self.root / ".brain/evals/results/golden.jsonl"
        self.assertEqual(len(self.jsonl(default)), 6)
        self.assertTrue(all(x["k"] == 3 for x in self.jsonl(default)))

    def test_reveal_rule_over_random_scenarios(self):
        """Fails if the per-label rule differs from: run passes when every criterion passes, any unknown
        makes it unknown, pass_k needs all graded runs passed and at least K of them; or forward_only
        misreads the passed counts. Seeded random scenarios."""
        for seed in range(6):
            rnd = random.Random(seed)
            mapping, grades, kinds = {}, [], {}
            for label in ("before", "after"):
                kinds[label] = []
                for _ in range(rnd.randint(1, 4)):
                    op = f"run-{len(mapping) + 1:06x}"
                    mapping[op] = label
                    kind = rnd.choice(["pass", "fail", "unknown"])
                    vec = ["pass", "pass"]
                    if kind != "pass":
                        vec[rnd.randint(0, 1)] = kind
                    for crit, g in zip(("c-a", "c-b"), vec):
                        grades.append((op, "sk/rnd", crit, g, "gr"))
                    kinds[label].append(kind)
            k = rnd.choice([2, 3, 4])
            out = self.reveal_setup(f"rnd{seed}", mapping, grades)
            results = self.tmp / f"rnd{seed}.jsonl"
            r = self.cli("reveal", "--out", out, "--k", str(k), "--results", results)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = self.by_pair(results)
            passed = {}
            for label, st in kinds.items():
                passed[label] = st.count("pass")
                x = got[("sk/rnd", label)]
                exp = (len(st), st.count("pass"), st.count("unknown"),
                       st.count("pass") == len(st) and len(st) >= k, k)
                self.assertEqual((x["runs"], x["passed"], x["unknown"], x["pass_k"], x["k"]), exp,
                                 (seed, label, st))
            fwd = "regressed" if passed["after"] < passed["before"] else "ok"
            self.assertEqual(self.find_forward(json.loads(r.stdout), "sk/rnd"), fwd, seed)

    # ---- R10.3 anchor --------------------------------------------------------------------
    def result_lines(self, n=8):
        rows = []
        for i in range(n):
            rows.append({"at": f"2026-12-0{1 + i % 8}T10:00:00+01:00", "case": f"sk/case-{i}",
                         "label": "before" if i % 2 else "after", "runs": 3, "passed": i % 4,
                         "unknown": 0, "pass_k": i % 3 == 0, "k": 3, "graders": ["g1"]})
        return rows

    def write_results(self, rows, name="res.jsonl"):
        p = self.tmp / name
        p.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
        return p

    def anchor_rows(self):
        rows = self.result_lines()
        rows.append({"at": "2026-11-01T10:00:00+01:00", "kind": "anchor", "n": 5, "agree": 4,
                     "case": "sk/ANCHORCASE", "label": "x", "pass_k": True})
        return rows

    def anchor_key(self):
        files = sorted(self.keydir.glob("anchor-*.json"))
        self.assertEqual(len(files), 1, files)
        self.assertRegex(files[0].name, r"^anchor-\d{4}-\d{2}-\d{2}\.json$")
        self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
        return json.loads(files[0].read_text(encoding="utf-8"))

    def picked_cases(self, stdout):
        return set(re.findall(r"sk/case-\d+", stdout))

    def test_anchor_picks_n_hides_outcome_fields_and_skips_anchor_lines(self):
        """Fails if anchor prints passed, unknown or pass_k, picks other than N lines (default 5), picks a
        kind:anchor line, or shows fewer than all lines when N exceeds the lines available."""
        res = self.write_results(self.anchor_rows())
        r = self.cli("anchor", "--results", res, "--seed", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.picked_cases(r.stdout)), 5)
        r = self.cli("anchor", "--n", "3", "--results", res, "--seed", "1")
        self.assertEqual(len(self.picked_cases(r.stdout)), 3)
        r = self.cli("anchor", "--n", "20", "--results", res, "--seed", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.picked_cases(r.stdout)), 8)
        for word in (r"\bpassed\b", r"\bunknown\b", r"\bpass_k\b"):
            self.assertIsNone(re.search(word, r.stdout), word)
        self.assertNotIn("ANCHORCASE", r.stdout)
        for seed in range(10):
            rr = self.cli("anchor", "--n", "4", "--results", res, "--seed", str(seed))
            self.assertNotIn("ANCHORCASE", rr.stdout)

    def test_anchor_seed_reproducible_and_random(self):
        """Fails if --seed does not fix the pick, or if the pick ignores the seed (always the first N)."""
        res = self.write_results(self.result_lines())
        a = self.cli("anchor", "--n", "3", "--results", res, "--seed", "9").stdout
        b = self.cli("anchor", "--n", "3", "--results", res, "--seed", "9").stdout
        self.assertEqual(a, b)
        picks = {frozenset(self.picked_cases(self.cli("anchor", "--n", "3", "--results", res,
                                                      "--seed", str(s)).stdout)) for s in range(15)}
        self.assertGreater(len(picks), 1)

    def test_anchor_key_holds_hidden_answers_in_runtime_folder(self):
        """Fails if the hidden answer is not pass exactly when pass_k is true (else fail), if the key is not
        <runtime>/golden-keys/anchor-<date>.json mode 0600, or if a picked pair has no answer."""
        rows = self.result_lines()
        res = self.write_results(rows)
        r = self.cli("anchor", "--n", "20", "--results", res, "--seed", "2")
        self.assertEqual(r.returncode, 0, r.stderr)
        key = self.anchor_key()
        want = {f"{x['case']}|{x['label']}": "pass" if x["pass_k"] else "fail" for x in rows}
        self.assertEqual(key, want)
        r = self.cli("anchor", "--n", "5", "--results", res, "--seed", "4")
        key = self.anchor_key()
        self.assertEqual(len(key), 5)
        for pair, ans in key.items():
            self.assertEqual(ans, want[pair])

    def test_anchor_without_results_exits_1_with_message(self):
        """Fails if anchor with no result lines (missing file, empty file, or only kind:anchor lines) exits
        other than 1 or prints no message."""
        only_anchor = self.write_results([{"at": "2026-11-01T00:00:00+00:00", "kind": "anchor",
                                           "n": 5, "agree": 5}], "onlya.jsonl")
        empty = self.write_results([], "empty.jsonl")
        for res in (self.tmp / "missing.jsonl", empty, only_anchor):
            r = self.cli("anchor", "--results", res)
            self.assertEqual(r.returncode, 1, res.name)
            self.assertTrue((r.stdout + r.stderr).strip(), res.name)

    def test_anchor_score_compares_and_appends_anchor_line(self):
        """Fails if --score miscounts agreement, prints a wrong n/agree/share, does not append
        {at, kind: anchor, n, agree} to the results file, or alters earlier lines."""
        rows = self.result_lines()
        res = self.write_results(rows)
        self.cli("anchor", "--n", "20", "--results", res, "--seed", "6")
        truth = {f"{x['case']}|{x['label']}": "pass" if x["pass_k"] else "fail" for x in rows}
        grades = dict(truth)
        for pair in sorted(truth)[:2]:
            grades[pair] = "fail" if truth[pair] == "pass" else "pass"
        gf = self.tmp / "human-grades.json"
        gf.write_text(json.dumps(grades), encoding="utf-8")
        before = self.jsonl(res)
        r = self.cli("anchor", "--score", gf, "--results", res)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["n"], out["agree"]), (8, 6))
        self.assertAlmostEqual(out["share"], 0.75)
        after = self.jsonl(res)
        self.assertEqual(after[:-1], before)
        last = after[-1]
        self.assertEqual((last["kind"], last["n"], last["agree"]), ("anchor", 8, 6))
        self.assertTrue(isinstance(last["at"], str) and last["at"])

    # ---- R10.4 anchor-due ----------------------------------------------------------------
    def due(self, rows, date_arg=None):
        res = self.write_results(rows, "due.jsonl")
        args = ["anchor-due", "--results", res]
        if date_arg:
            args += ["--date", date_arg]
        r = self.cli(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertIsInstance(out["due"], bool)
        self.assertTrue(isinstance(out["reason"], str) and out["reason"])
        return out["due"]

    def test_anchor_due_needs_five_result_lines(self):
        """Fails if anchor-due fires with fewer than 5 result lines, counts kind:anchor lines as results,
        or does not fire at 5 with no anchor line."""
        d = "2026-12-09"
        self.assertFalse(self.due(self.result_lines(4), d))
        self.assertTrue(self.due(self.result_lines(5), d))
        old = {"at": "2026-01-01T00:00:00+00:00", "kind": "anchor", "n": 5, "agree": 5}
        self.assertFalse(self.due(self.result_lines(4) + [dict(old) for _ in range(3)], d))
        self.assertTrue(self.due(self.result_lines(5) + [old], d))
        res = self.tmp / "nofile.jsonl"
        r = self.cli("anchor-due", "--results", res, "--date", d)
        self.assertFalse(json.loads(r.stdout)["due"])

    def test_anchor_due_window_of_30_days(self):
        """Fails if a recent anchor line (29 days before D) does not suppress the due flag, or an older one
        (31 days) does."""
        d = date(2026, 12, 9)
        for days, want in ((29, False), (31, True), (5, False), (90, True)):
            at = (d - timedelta(days=days)).isoformat() + "T00:00:00+00:00"
            rows = self.result_lines(5) + [{"at": at, "kind": "anchor", "n": 5, "agree": 4}]
            self.assertEqual(self.due(rows, d.isoformat()), want, days)

    def test_anchor_due_default_date_is_today(self):
        """Fails if anchor-due without --date does not use today: an anchor line from yesterday must
        suppress it, one from 100 days ago must not."""
        today = date.today()
        rec = (today - timedelta(days=1)).isoformat() + "T00:00:00+00:00"
        old = (today - timedelta(days=100)).isoformat() + "T00:00:00+00:00"
        self.assertFalse(self.due(self.result_lines(5) + [{"at": rec, "kind": "anchor", "n": 5, "agree": 5}]))
        self.assertTrue(self.due(self.result_lines(5) + [{"at": old, "kind": "anchor", "n": 5, "agree": 5}]))

    def test_upkeep_runs_anchor_due(self):
        """Fails if the journal opening's upkeep (daily-journal skill or scripts) never mentions running
        golden_results.py anchor-due."""
        text = ""
        for p in (self.ROOT / ".claude/skills/daily-journal").rglob("*"):
            if p.is_file() and p.suffix in (".md", ".py"):
                text += p.read_text(encoding="utf-8", errors="replace")
        self.assertIn("golden_results.py", text)
        self.assertIn("anchor-due", text)


class AcceptanceGoldenGraderGuardTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[3]
    GUARD = ROOT / ".claude/hooks/agent-guard.py"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="acc-golden-grader-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.file = self.tmp / "run-a1b2c3" / "out.md"
        self.file.parent.mkdir()
        self.file.write_text("synthetic run output\n", encoding="utf-8")

    def judge(self, tool, ti):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.ROOT))
        event = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti, "cwd": str(self.ROOT)}
        r = subprocess.run([sys.executable, "-B", str(self.GUARD), "golden-grader"], input=json.dumps(event),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def test_read_allowed_inside_temp_root(self):
        """Fails if the golden-grader policy does not exist (unknown agents are denied) or denies a Read of
        a blinded run folder under a temp root."""
        self.assertIsNone(self.judge("Read", {"file_path": str(self.file)}))

    def test_read_denied_everywhere_in_the_brain_and_elsewhere(self):
        """Fails if a Read is allowed inside the brain (key file, golden folder, results, agent memory,
        AGENTS.md) or outside every temp root, or the denial is not the guard's."""
        paths = [self.ROOT / "AGENTS.md",
                 self.ROOT / ".brain/evals/golden/x.md",
                 self.ROOT / ".brain/evals/results/golden.jsonl",
                 self.ROOT / ".brain/runtime.nosync/golden-keys/set1.json",
                 self.ROOT / ".claude/agent-memory/golden-grader/x.md",
                 Path.home() / "acc-nonexistent-probe.txt",
                 Path("/etc/hosts")]
        for p in paths:
            reason = self.judge("Read", {"file_path": str(p)})
            self.assertIsNotNone(reason, str(p))
            self.assertIn("[brain:agent-guard:golden-grader]", reason)

    def test_read_through_symlink_or_without_path_denied(self):
        """Fails if a symlink in a temp folder pointing into the brain lets the Read through, or a Read with
        no file_path is allowed (the guard must fail closed)."""
        link = self.tmp / "link.md"
        link.symlink_to(self.ROOT / "AGENTS.md")
        self.assertIsNotNone(self.judge("Read", {"file_path": str(link)}))
        self.assertIsNotNone(self.judge("Read", {}))

    def test_every_other_tool_denied_even_in_temp(self):
        """Fails if the policy gives the grader any tool beyond Read (Grep, Glob, Bash, Write, Edit, web)."""
        cases = {"Grep": {"pattern": "x", "path": str(self.tmp)},
                 "Glob": {"pattern": "*", "path": str(self.tmp)},
                 "Bash": {"command": "ls"},
                 "Write": {"file_path": str(self.tmp / "w.txt"), "content": "x"},
                 "Edit": {"file_path": str(self.file), "old_string": "a", "new_string": "b"},
                 "WebFetch": {"url": "https://example.invalid"},
                 "WebSearch": {"query": "x"}}
        for tool, ti in cases.items():
            reason = self.judge(tool, ti)
            self.assertIsNotNone(reason, tool)
            self.assertIn("golden-grader", reason)

    def test_handback_and_toolsearch_always_allowed(self):
        """Fails if the guard blocks SubagentHandback or ToolSearch for the grader (it could not report)."""
        self.assertIsNone(self.judge("SubagentHandback", {"message": "x"}))
        self.assertIsNone(self.judge("ToolSearch", {"query": "x"}))


class AcceptanceGoldenGraderFilesTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[3]
    AGENT = ROOT / ".claude/agents/golden-grader.md"
    CARD = ROOT / ".brain/agents/golden-grader.md"

    def front(self, path):
        text = path.read_text(encoding="utf-8")
        m = re.match(r"\A---\n(.*?)\n---", text, re.S)
        self.assertIsNotNone(m, path.name)
        fm = {}
        for line in m.group(1).splitlines():
            if re.match(r"^[A-Za-z_]+:", line):
                k, v = line.split(":", 1)
                fm[k.strip()] = v.strip()
        return fm, text[m.end():]

    def test_agent_definition(self):
        """Fails if the agent file is missing, uses another model than opus, has a tool beyond Read (and
        SubagentHandback), sets agent memory, or lacks the agent-guard.py golden-grader PreToolUse hook."""
        fm, body = self.front(self.AGENT)
        self.assertEqual(fm.get("name"), "golden-grader")
        self.assertEqual(fm.get("model"), "opus")
        tools = {t.strip() for t in fm.get("tools", "").split(",") if t.strip()}
        self.assertIn("Read", tools)
        self.assertEqual(tools - {"Read", "SubagentHandback"}, set(), tools)
        self.assertNotIn("memory", fm)
        self.assertIn("PreToolUse", fm.get("hooks", ""))
        self.assertIn("agent-guard.py golden-grader", fm.get("hooks", ""))

    def test_agent_body_states_the_grading_protocol(self):
        """Fails if the body drops the three grades, the quoted evidence line, the golden_results.py record
        lines returned to the lead, or the one-criterion-at-a-time rule."""
        _, body = self.front(self.AGENT)
        low = body.lower()
        for word in ("pass", "fail", "unknown", "evidence", "golden_results.py record", "one criterion"):
            self.assertIn(word, low, word)

    def test_card_matches_definition(self):
        """Fails if the card is missing or disagrees with the agent file (id, path, model opus, agent_memory
        none)."""
        fm, _ = self.front(self.CARD)
        self.assertEqual(fm.get("agent_id"), "golden-grader")
        self.assertEqual(fm.get("agent_file"), ".claude/agents/golden-grader.md")
        self.assertEqual(fm.get("model"), "opus")
        self.assertEqual(fm.get("agent_memory"), "none")

    def test_brain_lint_has_no_finding_for_the_new_agent(self):
        """Fails if the pair is missing, or brain_lint reports an error or warning naming golden-grader
        (contract violation)."""
        self.assertTrue(self.AGENT.is_file() and self.CARD.is_file())
        script = self.ROOT / ".claude/skills/brain-lint/scripts/brain_lint.py"
        r = subprocess.run([sys.executable, "-B", str(script), "--root", str(self.ROOT), "--json"],
                           capture_output=True, text=True, timeout=600)
        data = json.loads(r.stdout)
        found = [x for x in list(data.get("errors", [])) + list(data.get("warnings", []))
                 if "golden-grader" in json.dumps(x)]
        self.assertEqual(found, [])

    def test_readme_states_three_run_blinded_grading(self):
        """Fails if .brain/evals/README.md lacks pass^3 with three fresh runs, golden-grader on a blinded
        copy via golden_results.py blind, the code-reviewer Codex re-grade, or results in golden.jsonl."""
        text = (self.ROOT / ".brain/evals/README.md").read_text(encoding="utf-8")
        low = text.lower()
        for needle in ("pass^3", "golden-grader", "golden_results.py blind", "code-reviewer", "codex",
                       "golden.jsonl", "reveal", "three"):
            self.assertIn(needle, low, needle)

    def test_instruction_prune_ablation_uses_three_runs(self):
        """Fails if the instruction-prune skill still says two runs per condition or does not say three
        runs with and without, blinded."""
        low = (self.ROOT / ".claude/skills/instruction-prune/SKILL.md").read_text(encoding="utf-8").lower()
        self.assertRegex(low, r"\b(three|3) runs")
        self.assertIsNone(re.search(r"\b(two|2) runs", low))
        self.assertIn("blind", low)
