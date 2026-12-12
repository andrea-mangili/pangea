#!/usr/bin/env python3
"""Notice when a model family the brain uses moves to a new version (Pangea item 43, migration 0072).

Agents, the night job and kit brains name models by alias (`opus`, `sonnet`), so a new version
in a family arrives silently. This script records the exact model ids the brain is seen running
on, keeps one trusted id per family, and reports a family whose newest seen id is newer than the
trusted one. On such a move the journal opening runs the golden cases on the new model and trusts
it only under the pass rule written before any run (`.brain/evals/README.md` § Model moves);
nothing switches back by itself.

Where exact ids come from:
  session  the SessionStart hook input's `model` field (journal-auto passes it; absent after
           /clear or a recovery, then nothing is recorded)
  probe    the night job's probe (`<runtime>/night/probe.json`, `models` from `modelUsage`)

Files (runtime folder, per machine, never committed):
  <runtime>/models/seen.json     {id: {"first": iso, "last": iso, "sources": [..]}}
  <runtime>/models/trusted.json  {family: {"id": id, "since": iso, "how": text}}

A family with no trusted id is baselined on its newest seen id (`how: baseline`). Only ids of the
form claude-<family>-<major>[-<minor>][-...] count (minor at most 2 digits, else (major, 0)); an alias or anything else is ignored, never a
move. An id older than the trusted one (an explicit /model pick) is never a move.

Usage:
  model_watch.py record [--root DIR] [--model ID]   record the session model and the night probe
  model_watch.py check  [--root DIR]                read-only: families in use, moves
  model_watch.py trust FAMILY ID --how TEXT [--root DIR]
  model_watch.py stage FAMILY ID shadow|canary|held --how TEXT [--root DIR]

Stages of a move (plan item 43 additions, migration 0076): gate (no stage record: golden runs)
-> shadow (the night worker runs the new id beside the pinned trusted one, never applied) ->
canary (the alias is released for 7 days of real work) -> trust; held, from any stage, is the
rollback: the night worker stays pinned to the trusted exact id. `<runtime>/models/moves.json`
holds {family: {"id", "stage", "since", "how", "from", "shadow": [records]}}.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import BrainError, atomic_write, find_root, iso, load_config, now_local, parse_frontmatter, runtime_dir, runtime_path  # noqa: E402

FAMILIES = ("opus", "sonnet", "haiku", "fable")
# Minor is optional and at most 2 digits: `claude-opus-4-20250514` is version (4, 0) with a date,
# never minor 20250514 (code-reviewer 2026-11-27: a major-only id must not be missed).
ID_RE = re.compile(r"^claude-(?P<family>opus|sonnet|haiku|fable)-(?P<major>\d{1,2})(?:-(?P<minor>\d{1,2}))?(?:-[0-9a-z]+)*$")
ALIAS_RE = re.compile(r"\b(opus|sonnet|haiku|fable)\b")
SEEN_MAX = 200  # ids kept in seen.json; the oldest by last sighting go first
STAGES = ("shadow", "canary", "held")  # gate is the absence of a stage record (plan item 43)
SHADOW_RECORDS = 3  # shadow pass rule: three nights, written 2026-12-03 before any run
SHADOW_STALL_DAYS = 14
SHADOW_KEEP = 10  # shadow records kept per family
CANARY_DAYS = 7


def parse_id(value) -> tuple[str, tuple[int, int]] | None:
    """(family, (major, minor)) for an exact id, else None. A context suffix like `[1m]` is dropped."""
    if not isinstance(value, str):
        return None
    m = ID_RE.match(clean_id(value))
    if not m:
        return None
    return m.group("family"), (int(m.group("major")), int(m.group("minor") or 0))


def clean_id(value: str) -> str:
    return value.strip().lower().split("[", 1)[0]


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def probe_ids(root: Path) -> list[str]:
    data = read_json(runtime_path(root, "night", "probe.json"))
    models = data.get("models") if data.get("ok") is True else None
    return [m for m in models if isinstance(m, str)] if isinstance(models, list) else []


def families_in_use(root: Path, cfg: dict, seen: dict) -> list[str]:
    """Families named by agent frontmatter, the night worker's model, and session ids seen."""
    found = set()
    agents = root / ".claude" / "agents"
    for p in sorted(agents.glob("*.md")) if agents.is_dir() else []:
        try:
            fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        except (OSError, BrainError, UnicodeDecodeError):
            continue
        m = ALIAS_RE.search(str((fm or {}).get("model") or "").lower())
        if m:
            found.add(m.group(1))
    night = cfg.get("night") if isinstance(cfg.get("night"), dict) else {}
    if str(night.get("mode") or "shadow") != "off":  # absent: shadow, as in night_consolidate.py
        m = ALIAS_RE.search(str(night.get("model") or "sonnet").lower())
        if m:
            found.add(m.group(1))
    for mid, rec in seen.items():
        parsed = parse_id(mid)
        if parsed and isinstance(rec, dict) and "session" in (rec.get("sources") or []):
            found.add(parsed[0])
    return [f for f in FAMILIES if f in found]


def newest(seen: dict) -> dict:
    """family -> (version, id) of the newest exact id seen."""
    out: dict = {}
    for mid in seen:
        parsed = parse_id(mid)
        if parsed and (parsed[0] not in out or parsed[1] > out[parsed[0]][0]):
            out[parsed[0]] = (parsed[1], clean_id(mid))
    return out


def probe_at(root: Path, now: str) -> str:
    """When the night probe ran (its `at`), so a stale probe.json re-read at each session start
    never counts as a fresh sighting (code-reviewer 2026-12-03); now when absent or unreadable."""
    at = parse_iso(read_json(runtime_path(root, "night", "probe.json")).get("at"))
    cur = parse_iso(now)
    return iso(at) if at is not None and cur is not None and at <= cur else now


def later(a, b: str) -> str:
    """The later of two iso stamps (a may be missing or broken: then b)."""
    pa, pb = parse_iso(a), parse_iso(b)
    return str(a) if pa is not None and pb is not None and pa > pb else b


def record(root: Path, cfg: dict, model: str | None, extra: list | tuple = ()) -> dict:
    """Add the session model, the night probe's ids and `extra` ids (the night worker's own
    modelUsage, source `night`) to seen.json; baseline new families."""
    d = runtime_dir(root, cfg, "models")
    now = iso(now_local(cfg))
    seen = read_json(d / "seen.json")
    pat = probe_at(root, now)
    sightings = ([(model, "session", now)] + [(m, "probe", pat) for m in probe_ids(root)]
                 + [(m, "night", now) for m in extra])
    added = []
    for mid, source, stamp in sightings:
        if not parse_id(mid):
            continue
        key = clean_id(mid)
        rec = seen.get(key) if isinstance(seen.get(key), dict) else None
        if rec is None:
            rec = {"first": stamp, "sources": []}
            added.append(key)
        rec["last"] = later(rec.get("last"), stamp)
        rec["sources"] = sorted(set(s for s in (rec.get("sources") or []) if isinstance(s, str)) | {source})
        seen[key] = rec
    if len(seen) > SEEN_MAX:
        keep = sorted(seen, key=lambda k: str((seen[k] or {}).get("last") or ""), reverse=True)[:SEEN_MAX]
        seen = {k: seen[k] for k in keep}
    atomic_write(d / "seen.json", json.dumps(seen, indent=1, sort_keys=True) + "\n", mode=0o600)
    trusted = read_json(d / "trusted.json")
    baselined = []
    for family, (_, mid) in sorted(newest(seen).items()):
        if not isinstance(trusted.get(family), dict) or not parse_id(trusted[family].get("id")):
            trusted[family] = {"id": mid, "since": now, "how": "baseline"}
            baselined.append(family)
    if baselined:
        atomic_write(d / "trusted.json", json.dumps(trusted, indent=1, sort_keys=True) + "\n", mode=0o600)
    return {"ok": True, "added": added, "baselined": baselined}


def check(root: Path, cfg: dict) -> dict:
    """Read-only: per family in use, the trusted id, a newer seen id (a move), its stage and due kind."""
    seen = read_json(runtime_path(root, "models", "seen.json"))
    trusted = read_json(runtime_path(root, "models", "trusted.json"))
    in_use = families_in_use(root, cfg, seen)
    moves, held = [], []
    for family in in_use:
        mv = open_move(root, family)
        if mv is None:
            continue
        rec = mv["record"]
        srec = seen.get(mv["seen"])
        item = {"family": family, "trusted": mv["trusted"], "seen": mv["seen"],
                "first_seen": srec.get("first") if isinstance(srec, dict) else None,
                "stage": mv["stage"], "since": rec.get("since")}
        if mv["stage"] == "shadow":
            item["verdict"] = shadow_verdict(root, cfg, family, rec)
            item["shadow_records"] = len([x for x in rec.get("shadow") or [] if isinstance(x, dict)])
        item["due"] = due_of(root, cfg, family, {**mv, "verdict": item.get("verdict")})
        (held if mv["stage"] == "held" else moves).append(item)
    return {"ok": True, "families_in_use": in_use,
            "trusted": {f: trusted[f].get("id") for f in in_use if isinstance(trusted.get(f), dict)},
            "moves": moves, "held": held}


def night_family(cfg: dict) -> str | None:
    """The family whose alias the night worker runs on, or None when the night job is off or
    configured on an exact id (then it is never pinned nor shadowed: no shadow site)."""
    night = cfg.get("night") if isinstance(cfg.get("night"), dict) else {}
    if str(night.get("mode") or "shadow") == "off":
        return None
    model = str(night.get("model") or "sonnet")
    if parse_id(model):
        return None
    m = ALIAS_RE.search(model.lower())
    return m.group(1) if m else None


def parse_iso(value) -> datetime | None:
    """An aware datetime, or None (a naive or broken stamp cannot be compared with now)."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def open_move(root: Path, family: str) -> dict | None:
    """The family's open move: {"trusted", "seen", "stage", "record"}; stage is "gate" when no
    stage record matches the newest seen id. None when the newest seen id is not newer."""
    seen = read_json(runtime_path(root, "models", "seen.json"))
    trusted = read_json(runtime_path(root, "models", "trusted.json"))
    t = trusted.get(family) if isinstance(trusted.get(family), dict) else {}
    tv = parse_id(t.get("id"))
    top = newest(seen).get(family)
    if tv is None or tv[0] != family or top is None or top[0] <= tv[1]:
        return None
    rec = read_json(runtime_path(root, "models", "moves.json")).get(family)
    if not isinstance(rec, dict) or rec.get("id") != top[1] or rec.get("stage") not in STAGES:
        rec = None
    return {"trusted": clean_id(t["id"]), "seen": top[1], "stage": rec["stage"] if rec else "gate",
            "record": rec or {}}


def shadow_verdict(root: Path, cfg: dict, family: str, rec: dict) -> str:
    """pass | fail | pending | stalled | no-site, under the shadow pass rule (plan item 43)."""
    shots = [s for s in rec.get("shadow") or [] if isinstance(s, dict)]
    if any(not shot_ok(s) for s in shots):
        return "fail"
    if len(shots) >= SHADOW_RECORDS:
        return "pass"
    if night_family(cfg) != family:
        return "no-site"
    since = parse_iso(rec.get("since"))
    if since is not None and now_local(cfg) - since >= timedelta(days=SHADOW_STALL_DAYS):
        return "stalled"
    return "pending"


def shot_ok(shot: dict) -> bool:
    s, t = shot.get("shadow") or {}, shot.get("trusted") or {}
    try:
        return s.get("ok") is True and int(s["rejected"]) <= int(t["rejected"]) + 1
    except (KeyError, TypeError, ValueError):
        return False


def canary_due(root: Path, cfg: dict, rec: dict, seen_id: str) -> bool:
    since = parse_iso(rec.get("since"))
    if since is None or now_local(cfg) - since < timedelta(days=CANARY_DAYS):
        return False
    last = parse_iso((read_json(runtime_path(root, "models", "seen.json")).get(seen_id) or {}).get("last"))
    return last is not None and last >= since


def due_of(root: Path, cfg: dict, family: str, mv: dict) -> str | None:
    if mv["stage"] == "gate":
        return "model-move"
    if mv["stage"] == "shadow":
        return None if mv["verdict"] == "pending" else "model-shadow"
    if mv["stage"] == "canary":
        return "model-canary" if canary_due(root, cfg, mv["record"], mv["seen"]) else None
    return None  # held: named in the briefing, nothing to run


def stage(root: Path, cfg: dict, family: str, mid: str, to: str, how: str) -> dict:
    """Move a family's open move to shadow, canary or held (the rollback)."""
    if to not in STAGES:
        raise BrainError(f"stage must be one of {', '.join(STAGES)}")
    if not how.strip():
        raise BrainError("--how must name the evidence")
    mv = open_move(root, family) if family in FAMILIES else None
    if mv is None or mv["seen"] != clean_id(mid):
        raise BrainError(f"{mid!r} is not an open move of family {family!r}")
    cur = mv["stage"]
    if to == "shadow" and cur not in ("gate", "held"):
        raise BrainError(f"shadow starts from gate or held, not {cur}")
    if to == "canary":
        verdict = shadow_verdict(root, cfg, family, mv["record"]) if cur == "shadow" else None
        if verdict not in ("pass", "no-site", "stalled"):
            raise BrainError(f"canary needs a shadow verdict pass, no-site or stalled (stage {cur}, verdict {verdict})")
    d = runtime_dir(root, cfg, "models")
    moves = read_json(d / "moves.json")
    rec = {"id": mv["seen"], "stage": to, "since": iso(now_local(cfg)), "how": " ".join(how.split())[:300],
           "from": cur}
    if to == "held" and cur == "shadow":
        rec["shadow"] = mv["record"].get("shadow") or []  # the evidence of the hold stays readable
    moves[family] = rec
    atomic_write(d / "moves.json", json.dumps(moves, indent=1, sort_keys=True) + "\n", mode=0o600)
    return {"ok": True, "family": family, "id": mv["seen"], "stage": to, "from": cur}


def night_models(root: Path, cfg: dict, model: str) -> dict:
    """Which model the night worker uses, and a shadow model or None (plan item 43, rollback line).

    At gate, shadow or held the family is pinned to its trusted exact id; at shadow the new id
    also runs beside it, never applied. An exact id configured by the owner is used as it is.
    Never raises: anything unreadable leaves the configured model."""
    try:
        m = ALIAS_RE.search(str(model).lower())
        if parse_id(model) or not m:
            return {"use": model, "shadow": None, "family": None}
        family = m.group(1)
        mv = open_move(root, family)
        if mv is None or mv["stage"] == "canary":
            return {"use": model, "shadow": None, "family": family}
        return {"use": mv["trusted"], "shadow": mv["seen"] if mv["stage"] == "shadow" else None,
                "family": family}
    except Exception:  # noqa: BLE001  the night job must never fail on this
        return {"use": model, "shadow": None, "family": None}


def record_shadow(root: Path, cfg: dict, family: str, mid: str, trusted: dict, shadow: dict) -> bool:
    """Add one night's comparison to the family's shadow record. False when the stage moved.

    One record per local date (several runs on one day, catch-up or --force, never count as
    several nights): a later run that day replaces an ok record, never a failing one. Trimming
    to SHADOW_KEEP drops the oldest ok records first, so a failing record is never lost."""
    mv = open_move(root, family)
    if mv is None or mv["stage"] != "shadow" or mv["seen"] != clean_id(mid):
        return False
    d = runtime_dir(root, cfg, "models")
    moves = read_json(d / "moves.json")
    rec = moves.get(family)
    now = iso(now_local(cfg))
    new = {"at": now, "trusted": trusted, "shadow": shadow}
    shots = [s for s in rec.get("shadow") or [] if isinstance(s, dict)]
    same = [i for i, s in enumerate(shots) if str(s.get("at") or "")[:10] == now[:10]]
    if same:
        if shot_ok(shots[same[-1]]):
            shots[same[-1]] = new
    else:
        shots.append(new)
    while len(shots) > SHADOW_KEEP:
        oks = [i for i, s in enumerate(shots) if shot_ok(s)]
        shots.pop(oks[0] if oks else 0)
    rec["shadow"] = shots
    atomic_write(d / "moves.json", json.dumps(moves, indent=1, sort_keys=True) + "\n", mode=0o600)
    return True


def trust(root: Path, cfg: dict, family: str, mid: str, how: str) -> dict:
    parsed = parse_id(mid)
    if family not in FAMILIES or parsed is None or parsed[0] != family:
        raise BrainError(f"{mid!r} is not an exact id of family {family!r}")
    if not how.strip():
        raise BrainError("--how must name the evidence (golden runs and their result)")
    d = runtime_dir(root, cfg, "models")
    trusted = read_json(d / "trusted.json")
    trusted[family] = {"id": clean_id(mid), "since": iso(now_local(cfg)), "how": " ".join(how.split())[:300]}
    atomic_write(d / "trusted.json", json.dumps(trusted, indent=1, sort_keys=True) + "\n", mode=0o600)
    moves = read_json(d / "moves.json")
    if family in moves:  # the move is closed: the family runs on its alias again
        moves.pop(family)
        atomic_write(d / "moves.json", json.dumps(moves, indent=1, sort_keys=True) + "\n", mode=0o600)
    return {"ok": True, "family": family, "id": clean_id(mid)}


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--root")
    r.add_argument("--model")
    c = sub.add_parser("check")
    c.add_argument("--root")
    t = sub.add_parser("trust")
    t.add_argument("family")
    t.add_argument("id")
    t.add_argument("--how", required=True)
    t.add_argument("--root")
    g = sub.add_parser("stage")
    g.add_argument("family")
    g.add_argument("id")
    g.add_argument("to", choices=STAGES)
    g.add_argument("--how", required=True)
    g.add_argument("--root")
    a = ap.parse_args()
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        cfg = load_config(root)
        if a.cmd == "record":
            out = record(root, cfg, a.model)
        elif a.cmd == "check":
            out = check(root, cfg)
        elif a.cmd == "stage":
            out = stage(root, cfg, a.family, a.id, a.to, a.how)
        else:
            out = trust(root, cfg, a.family, a.id, a.how)
        print(json.dumps(out, indent=1))
        return 0
    except (BrainError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
