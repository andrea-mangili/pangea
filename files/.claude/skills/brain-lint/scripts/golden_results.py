#!/usr/bin/env python3
"""Blind, independent grading of golden runs, and the monthly human anchor (evals-observability R8, R10).

  blind   --run LABEL=DIR ... --out OUT [--seed N]
          copy each run folder to OUT/run-xxxxxx (shuffled, opaque names); the key {opaque: label}
          goes to <runtime>/golden-keys/<OUT name>.json, outside OUT. A label may repeat (K runs of
          one condition); each DIR once.
  record  --out OUT --run OPAQUE --case SKILL/ID --criterion TEXT --grade pass|fail|unknown
          --grader NAME [--evidence TEXT]
          append one grade to OUT/grades.jsonl (the golden-grader returns these commands).
  reveal  --out OUT [--k K] [--results FILE]
          join grades and key: per case and label, runs graded, passed, unknown, pass_k; append the
          lines to the results file (default .brain/evals/results/golden.jsonl) and print them with
          forward_only per case (after against before).
  anchor  [--n 5] [--seed N] [--results FILE]
          pick N result lines for {{OWNER}} to grade blind; the hidden answers go to
          <runtime>/golden-keys/anchor-<date>.json.
  anchor  --score FILE [--results FILE]
          compare {{OWNER}}'s grades {"case|label": "pass"|"fail"} with the latest anchor key; append
          {at, kind: anchor, n, agree} to the results file.
  anchor-due [--results FILE] [--date D]
          due when at least 5 result lines and no anchor line in the 30 days before D.

Standard library only; reads and writes only the paths named and the runtime key folder.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
from datetime import date as Date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, append_line, atomic_write, find_root, iso, load_config, now_local, runtime_dir,
)

GRADES = ("pass", "fail", "unknown")
RESULTS_REL = ".brain/evals/results/golden.jsonl"
ANCHOR_MIN = 5
ANCHOR_DAYS = 30
HIDDEN = ("passed", "unknown", "pass_k")


def fail(msg: str, code: int = 1) -> int:
    print(json.dumps({"error": msg}, ensure_ascii=False))
    return code


def json_lines(path: Path) -> list:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def key_path(root: Path, cfg: dict, out: Path) -> Path:
    return runtime_dir(root, cfg, "golden-keys") / f"{out.name}.json"


def results_path(root: Path, given) -> Path:
    return Path(given) if given else root / RESULTS_REL


def cmd_blind(a, root: Path, cfg: dict) -> int:
    out = Path(a.out)
    if out.exists():
        return fail(f"{out} already exists")
    if out.name.startswith("anchor-"):  # the name is reserved for the anchor keys in the same folder
        return fail("the blinded folder name may not start with anchor-", 2)
    if key_path(root, cfg, out).exists():  # keys are named after the folder: never overwrite another run's key
        return fail(f"a key named {out.name} already exists; pick another folder name")
    runs = []
    for spec in a.run:
        label, sep, d = spec.partition("=")
        if not sep or not label or not d:
            return fail(f"--run takes LABEL=DIR, not {spec!r}", 2)
        src = Path(d)
        if not src.is_dir():
            return fail(f"{d} is not a folder")
        runs.append((label, src.resolve()))
    if len(runs) < 2:
        return fail("at least two runs")
    if len({src for _, src in runs}) != len(runs):
        return fail("each run folder once")
    rng = random.Random(a.seed) if a.seed is not None else random.SystemRandom()
    rng.shuffle(runs)
    names: list = []
    while len(names) < len(runs):
        name = "run-" + "".join(rng.choice("0123456789abcdef") for _ in range(6))
        if name not in names:
            names.append(name)
    out.mkdir(parents=True)
    for name, (_, src) in zip(names, runs):
        shutil.copytree(src, out / name, symlinks=True)
    key = key_path(root, cfg, out)
    atomic_write(key, json.dumps({n: lab for n, (lab, _) in zip(names, runs)}, ensure_ascii=False), mode=0o600)
    print(json.dumps({"out": str(out), "runs": names, "key": str(key)}, ensure_ascii=False))
    return 0


def cmd_record(a, root: Path, cfg: dict) -> int:
    out = Path(a.out)
    if not out.is_dir():
        return fail(f"{out} is not a blinded folder")
    line = {"at": iso(now_local(cfg)), "run": a.run, "case": a.case, "criterion": a.criterion,
            "grade": a.grade, "grader": a.grader}
    if a.evidence is not None:
        line["evidence"] = a.evidence
    append_line(out / "grades.jsonl", json.dumps(line, ensure_ascii=False))
    return 0


def run_verdict(grades: list) -> str:
    if "fail" in grades:
        return "fail"
    return "unknown" if "unknown" in grades else "pass"


def cmd_reveal(a, root: Path, cfg: dict) -> int:
    out = Path(a.out)
    key_file = key_path(root, cfg, out)
    try:
        key = json.loads(key_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fail(f"no key for {out.name}")
    if not isinstance(key, dict):
        return fail(f"bad key for {out.name}")
    per_run: dict = {}  # (case, run) -> [grades]
    graders: dict = {}  # (case, label) -> set
    for g in json_lines(out / "grades.jsonl"):
        run, case, grade = g.get("run"), g.get("case"), g.get("grade")
        if run not in key or not isinstance(case, str) or grade not in GRADES:
            continue
        per_run.setdefault((case, run), []).append(grade)
        if isinstance(g.get("grader"), str):
            graders.setdefault((case, key[run]), set()).add(g["grader"])
    stats: dict = {}  # (case, label) -> counts
    for (case, run), grades in per_run.items():
        s = stats.setdefault((case, key[run]), {"runs": 0, "passed": 0, "unknown": 0})
        v = run_verdict(grades)
        s["runs"] += 1
        s["passed"] += v == "pass"
        s["unknown"] += v == "unknown"
    at = iso(now_local(cfg))
    lines = []
    for (case, label) in sorted(stats):
        s = stats[(case, label)]
        lines.append({"at": at, "case": case, "label": label, **s,
                      "pass_k": s["runs"] >= a.k and s["passed"] == s["runs"], "k": a.k,
                      "graders": sorted(graders.get((case, label), ()))})
    res = results_path(root, a.results)
    for line in lines:
        append_line(res, json.dumps(line, ensure_ascii=False), mode=0o644)
    cases: dict = {}
    for line in lines:
        cases.setdefault(line["case"], {"case": line["case"], "labels": {}})["labels"][line["label"]] = line
    for c in cases.values():
        b, f = c["labels"].get("before"), c["labels"].get("after")
        c["forward_only"] = "n/a" if b is None or f is None else (
            "regressed" if f["passed"] < b["passed"] else "ok")
    print(json.dumps({"results": str(res), "cases": list(cases.values())}, ensure_ascii=False))
    return 0


def result_lines(res: Path) -> list:
    return [x for x in json_lines(res) if x.get("kind") != "anchor"
            and isinstance(x.get("case"), str) and isinstance(x.get("label"), str)]


def cmd_anchor(a, root: Path, cfg: dict) -> int:
    res = results_path(root, a.results)
    keys = runtime_dir(root, cfg, "golden-keys")
    if a.score:
        files = sorted(keys.glob("anchor-*.json"))
        if not files:
            return fail("no anchor key: run anchor first")
        try:
            hidden = json.loads(files[-1].read_text(encoding="utf-8"))
            given = json.loads(Path(a.score).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return fail(f"cannot read the key or the grades ({type(exc).__name__})")
        if not isinstance(hidden, dict) or not isinstance(given, dict):
            return fail("key and grades must be JSON objects")
        n = len(hidden)
        agree = sum(1 for pair, ans in hidden.items() if given.get(pair) == ans)
        append_line(res, json.dumps({"at": iso(now_local(cfg)), "kind": "anchor", "n": n, "agree": agree}),
                    mode=0o644)
        print(json.dumps({"n": n, "agree": agree, "share": agree / n if n else 0.0}))
        return 0
    rows = result_lines(res)
    if not rows:
        return fail(f"no result lines in {res}")
    rng = random.Random(a.seed) if a.seed is not None else random.SystemRandom()
    picked = rng.sample(rows, min(max(a.n, 1), len(rows)))
    hidden = {f"{x['case']}|{x['label']}": "pass" if x.get("pass_k") is True else "fail" for x in picked}
    today = now_local(cfg).date().isoformat()
    atomic_write(keys / f"anchor-{today}.json", json.dumps(hidden, ensure_ascii=False), mode=0o600)
    shown = [{k: v for k, v in x.items() if k not in HIDDEN} for x in picked]
    print(json.dumps({"grade_these": shown,
                      "how": "grade each case|label pass or fail in a JSON file, then: anchor --score FILE"},
                     ensure_ascii=False))
    return 0


def cmd_anchor_due(a, root: Path, cfg: dict) -> int:
    res = results_path(root, a.results)
    try:
        day = Date.fromisoformat(a.date) if a.date else now_local(cfg).date()
    except ValueError:
        return fail("--date takes YYYY-MM-DD", 2)
    lines = json_lines(res)
    n = len(result_lines(res))
    recent = []
    for x in lines:
        if x.get("kind") != "anchor":
            continue
        try:
            d = Date.fromisoformat(str(x.get("at"))[:10])
        except ValueError:
            continue
        if 0 <= (day - d).days < ANCHOR_DAYS:
            recent.append(d)
    if n < ANCHOR_MIN:
        out = {"due": False, "reason": f"{n} result lines, fewer than {ANCHOR_MIN}"}
    elif recent:
        out = {"due": False, "reason": f"last anchor {max(recent).isoformat()}, within {ANCHOR_DAYS} days"}
    else:
        out = {"due": True, "reason": f"no anchor in the last {ANCHOR_DAYS} days; {n} result lines"}
    print(json.dumps(out))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Blind golden grading and the human anchor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("blind")
    b.add_argument("--run", action="append", default=[])
    b.add_argument("--out", required=True)
    b.add_argument("--seed", type=int)
    r = sub.add_parser("record")
    r.add_argument("--out", required=True)
    r.add_argument("--run", required=True)
    r.add_argument("--case", required=True)
    r.add_argument("--criterion", required=True)
    r.add_argument("--grade", required=True, choices=GRADES)
    r.add_argument("--grader", required=True)
    r.add_argument("--evidence")
    v = sub.add_parser("reveal")
    v.add_argument("--out", required=True)
    v.add_argument("--k", type=int, default=3)
    v.add_argument("--results")
    n = sub.add_parser("anchor")
    n.add_argument("--n", type=int, default=5)
    n.add_argument("--seed", type=int)
    n.add_argument("--score")
    n.add_argument("--results")
    d = sub.add_parser("anchor-due")
    d.add_argument("--results")
    d.add_argument("--date")
    a = ap.parse_args(argv)
    try:
        root = find_root()
        cfg = load_config(root)
        return {"blind": cmd_blind, "record": cmd_record, "reveal": cmd_reveal, "anchor": cmd_anchor,
                "anchor-due": cmd_anchor_due}[a.cmd](a, root, cfg)
    except (BrainError, OSError) as exc:
        return fail(str(exc)[:300])


if __name__ == "__main__":
    sys.exit(main())
