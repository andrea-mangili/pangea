#!/usr/bin/env python3
"""Grade the deterministic checks of a golden case in folder format (Pangea item 29 G9).

A case is a folder `.brain/evals/golden/<skill>/<case>/` with:
- `case.yaml`: flat `key: value` lines; `skill`, `id`, `class` required;
- `prompt.md`: what the golden-runner is given (never the graders);
- `scaffold.sh` (optional): run by the lead in an empty scratch root before the run,
  as `sh scaffold.sh <root>`; it only creates synthetic files there;
- `graders/*.yaml`: one check per file, flat `key: value` lines:
  `type: file_exists | regex | not_contains`, `file:` (relative to the run root; the
  lead saves the runner's report there as `transcript.md`), `pattern:` (regex, Python
  syntax, multiline) or `text:` (not_contains), optional `description:`. A value is
  taken literally after the colon (no escape processing; matching outer quotes are
  dropped), so write a regex unquoted: `pattern: \\(\\d of 4\\)`.
Checks a model must judge stay in `case.yaml` as `rubric:` for the lead.

Usage:
  golden_grade.py CASE_DIR --root RUN_ROOT   grade; exit 0 all pass, 1 a check failed
  golden_grade.py CASE_DIR --check           validate the case only; exit 0 ok
Exit 2: the case is malformed (named in the JSON). Read-only, standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TYPES = {"file_exists": ("file",), "regex": ("file", "pattern"), "not_contains": ("file", "text")}
CASE_KEYS = ("skill", "id", "class")


def parse_flat(path: Path) -> dict:
    """`key: value` per line; blank lines and `#` comments skipped; a value may be quoted."""
    out = {}
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        key, sep, value = s.partition(":")
        key = key.strip()
        if not sep or not re.fullmatch(r"[a-z_]+", key):
            raise ValueError(f"{path.name}:{n}: expected 'key: value'")
        if key in out:
            raise ValueError(f"{path.name}:{n}: duplicate key {key}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def safe_rel(rel: str) -> bool:
    p = Path(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts


def load_case(case_dir: Path) -> tuple[dict, list[tuple[str, dict]]]:
    """The case and its graders, validated; ValueError names the first problem."""
    if not (case_dir / "case.yaml").is_file():
        raise ValueError("case.yaml missing")
    if not (case_dir / "prompt.md").is_file():
        raise ValueError("prompt.md missing")
    case = parse_flat(case_dir / "case.yaml")
    for k in CASE_KEYS:
        if not case.get(k):
            raise ValueError(f"case.yaml: {k} missing")
    if case["id"] != case_dir.name:
        raise ValueError(f"case.yaml: id {case['id']} is not the folder name {case_dir.name}")
    files = sorted((case_dir / "graders").glob("*.yaml")) if (case_dir / "graders").is_dir() else []
    if not files:
        raise ValueError("graders/ holds no *.yaml check")
    graders = []
    for f in files:
        g = parse_flat(f)
        kind = g.get("type")
        if kind not in TYPES:
            raise ValueError(f"{f.name}: type must be one of {', '.join(sorted(TYPES))}")
        for k in TYPES[kind]:
            if not g.get(k):
                raise ValueError(f"{f.name}: {k} missing for type {kind}")
        if not safe_rel(g["file"]):
            raise ValueError(f"{f.name}: file must be a relative path inside the run root")
        if kind == "regex":
            try:
                re.compile(g["pattern"], re.M)
            except re.error as exc:
                raise ValueError(f"{f.name}: bad pattern ({exc})") from None
        graders.append((f.name, g))
    return case, graders


def grade_one(g: dict, root: Path) -> tuple[bool, str]:
    target = root / g["file"]
    if not target.is_file():
        return False, f"{g['file']} does not exist"
    if g["type"] == "file_exists":
        return True, "exists"
    text = target.read_text(encoding="utf-8", errors="replace")
    if g["type"] == "regex":
        ok = re.search(g["pattern"], text, re.M) is not None
        return ok, "matched" if ok else "no match"
    ok = g["text"] not in text
    return ok, "absent" if ok else "present"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("case_dir")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--root", help="the run's scratch root")
    mode.add_argument("--check", action="store_true", help="validate the case only")
    a = ap.parse_args(argv)
    case_dir = Path(a.case_dir)
    try:
        case, graders = load_case(case_dir)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "case": case_dir.name, "error": str(exc)}))
        return 2
    if a.check:
        print(json.dumps({"ok": True, "case": case["id"], "skill": case["skill"],
                          "checks": len(graders)}))
        return 0
    root = Path(a.root)
    if not root.is_dir():
        print(json.dumps({"ok": False, "case": case["id"], "error": f"run root {root} is not a folder"}))
        return 2
    results = []
    for name, g in graders:
        ok, detail = grade_one(g, root)
        results.append({"check": name, "type": g["type"], "pass": ok, "detail": detail,
                        "description": g.get("description", "")})
    failed = [r["check"] for r in results if not r["pass"]]
    print(json.dumps({"ok": not failed, "case": case["id"], "skill": case["skill"],
                      "passed": len(results) - len(failed), "failed": failed,
                      "rubric": case.get("rubric", ""), "results": results}, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
