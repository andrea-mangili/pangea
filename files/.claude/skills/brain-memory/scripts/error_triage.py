#!/usr/bin/env python3
"""Night error pass: recurring errors become review items, with no model (evals-observability R5, P2).

Reads the local signals of the last `error_triage.window_days` days: failed tool calls in the
capture observations, failure lines of the action audit, the hook-error log (minus what the
test suite triggered during a recorded run), usage lines that found no usage, and failing test
runs. Each error gets a deterministic signature (paths, numbers, ids and quoted text normalised
away). A signature seen in enough distinct sessions on enough distinct days becomes a
candidate, unless the backlog, the learning log or a recent night-review line already names it.

Modes (`error_triage.mode`): off, shadow (default: a report in the runtime night folder,
nothing in the brain changes) and live (the report, plus `- [ ] error:` lines in
memory/night-review.md for a session to decide). Never writes the backlog or the learning log;
never copies prompt or turn text: only signatures, counts, dates, session id prefixes and times.

  error_triage.py run [--root DIR] [--date YYYY-MM-DD]

Called once a night by night_consolidate.run (R7).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date as Date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, atomic_write, find_root, is_cloud, load_config, now_local, runtime_dir, runtime_path,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from memory_lint import INSTRUCTION_LIKE  # noqa: E402  (same folder: one definition of instruction-like text)

MODES = ("off", "shadow", "live")
DEFAULTS = {"mode": "shadow", "window_days": 7, "min_sessions": 2, "min_days": 2, "max_candidates": 10}
REVIEW_REL = "memory/night-review.md"
MUTE_DAYS = 30
# the night job's own heading (night_consolidate.REVIEW_HEAD): one file, one heading
REVIEW_HEAD = ("# Night review\n\nItems the night consolidation job found but may not apply alone "
               "(it only adds). A session decides each one, then ticks or deletes the line.\n")
HEAD_MAX = 120
EXIT_RE = re.compile(r"Exit code (-?\d+)")
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
QUOTED_RE = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")
PATH_RE = re.compile(r"(?<![\w.~/-])~?/[^\s\"',;:)\]]+")
HEXNUM_RE = re.compile(r"\b(?:0x)?(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{4,}\b")  # a hex run holds a digit
DIGITS_RE = re.compile(r"\d{4,}")
HEADING_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})\s*$")


def settings(cfg: dict) -> dict:
    t = cfg.get("error_triage") if isinstance(cfg.get("error_triage"), dict) else {}
    out = dict(DEFAULTS)
    out.update({k: v for k, v in t.items() if k in DEFAULTS})
    if "mode" not in t:  # unset: follow the night job, so a live night also files its error lines
        night = cfg.get("night") if isinstance(cfg.get("night"), dict) else {}
        out["mode"] = "live" if night.get("mode") == "live" else "shadow"
    return out


def normalise(text: str) -> str:
    text = UUID_RE.sub("<id>", text)
    text = QUOTED_RE.sub('"…"', text)
    text = PATH_RE.sub("<path>", text)
    text = HEXNUM_RE.sub("<n>", text)
    text = DIGITS_RE.sub("<n>", text)
    return " ".join(text.split())[:HEAD_MAX]


def lines_of(text) -> list:
    return [l.strip() for l in text.splitlines() if l.strip()] if isinstance(text, str) else []


def text_head(text) -> str:
    ls = lines_of(text)
    return normalise(ls[0]) if ls else ""


def capture_head(text) -> str:
    ls = lines_of(text)
    if not ls:
        return ""
    m = EXIT_RE.fullmatch(ls[0])
    if m:
        return f"exit {int(m.group(1))}: " + normalise(ls[1]) if len(ls) > 1 else f"exit {int(m.group(1))}"
    return normalise(ls[0])


def audit_head(e: dict) -> str:
    code = e.get("exit_code")
    if isinstance(code, int) and not isinstance(code, bool):
        return f"exit {code}"
    return "interrupted" if e.get("interrupted") is True else "failed"


def parse_at(value):
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def json_lines(path: Path):
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in text.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def files(folder: Path, pattern: str) -> list:
    try:
        return sorted(p for p in folder.glob(pattern) if p.is_file()) if folder.is_dir() else []
    except OSError:
        return []


def test_windows(base: Path) -> list:
    """(start, end) of every recorded test run: the suite triggers hook warnings on purpose."""
    out = []
    for e in json_lines(base / "test-ledger" / "runs.jsonl"):
        start = parse_at(e.get("at"))  # test_run.py writes the run's start
        secs = e.get("seconds")
        if start is not None and isinstance(secs, (int, float)) and not isinstance(secs, bool) and secs >= 0:
            out.append((start, start + timedelta(seconds=secs)))
    return out


def in_test_run(at, windows: list) -> bool:
    if at is None:
        return False
    for start, end in windows:
        try:
            if start <= at <= end:
                return True
        except TypeError:  # naive against aware: not comparable
            continue
    return False


def sid_of(e: dict):
    sid = e.get("session_id")
    return sid if isinstance(sid, str) and sid else None


def signals(root: Path, start: str, end: str):
    """(signature, session or None, day, at, source) for every signal in the window."""
    base = runtime_path(root)

    def day_of(at):
        d = at[:10] if isinstance(at, str) else None
        return d if d and start <= d <= end else None

    obs = base / "observations"
    for f in files(obs / "pending", "*.jsonl") + files(obs / "claimed", "*/*.jsonl") + files(obs / "done", "*.jsonl"):
        for e in json_lines(f):
            if e.get("kind") != "tool" or e.get("failed") is not True or not isinstance(e.get("error"), str):
                continue
            day = day_of(e.get("at"))
            head = capture_head(e["error"])
            if day and head:
                yield f"{e.get('tool')}: {head}", f.stem, day, e["at"], "capture"
    def dated(fs: list) -> list:  # day files (YYYY-MM-DD) or month files (YYYY-MM): only those in the window
        return [f for f in fs if not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", f.stem)
                or start[:len(f.stem)] <= f.stem <= end[:len(f.stem)]]

    for f in dated(files(base / "audit", "*.jsonl")):
        for e in json_lines(f):
            day = day_of(e.get("at"))
            if day and e.get("outcome") == "failure":
                yield f"{e.get('tool')}: {audit_head(e)}", sid_of(e), day, e["at"], "audit"
    windows = test_windows(base)
    for f in dated(files(base / "hook-errors", "*.jsonl")):
        for e in json_lines(f):
            day = day_of(e.get("at"))
            head = text_head(e.get("message"))
            if day and head and not in_test_run(parse_at(e.get("at")), windows):
                yield f"{e.get('hook')}: {head}", None, day, e["at"], "hook-errors"
    for f in dated(files(base / "usage", "*.jsonl")):
        for e in json_lines(f):
            day = day_of(e.get("at"))
            if day and e.get("status") == "no-usage":
                yield "usage: transcript has no usage lines", sid_of(e), day, e["at"], "usage"
    for e in json_lines(base / "test-ledger" / "runs.jsonl"):
        day = day_of(e.get("at"))
        if day and e.get("ok") is False:
            pattern = e.get("pattern") if isinstance(e.get("pattern"), str) and e.get("pattern") else "full"
            yield f"tests: failing run ({pattern})", None, day, e["at"], "tests"


def short(sid) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "", str(sid))[:8] or "?"


def collect(root: Path, start: str, end: str) -> dict:
    found: dict = {}
    for sig, sid, day, at, source in signals(root, start, end):
        c = found.setdefault(sig, {"sessions": set(), "days": set(), "evidence": []})
        c["sessions"].add(f"s:{sid}" if sid else f"d:{day}")  # no session: one per distinct day
        c["days"].add(day)
        ptr = f"session {short(sid)} at {day} {at[11:16]}" if sid else f"{source} at {day} {at[11:16]}"
        if ptr not in c["evidence"]:
            c["evidence"].append(ptr)
    return found


def muted(root: Path, sig: str, day: Date):
    for rel in ("memory/backlog.md", ".brain/learning.md"):
        try:
            if sig in (root / rel).read_text(encoding="utf-8", errors="replace"):
                return f"named in {rel}"
        except OSError:
            continue
    try:
        text = (root / REVIEW_REL).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    heading = None
    for line in text.splitlines():
        m = HEADING_RE.match(line)
        if m:
            try:
                heading = Date.fromisoformat(m.group(1))
            except ValueError:
                heading = None
            continue
        if sig not in line:
            continue
        if line.lstrip().startswith("- [ ]"):
            return f"open in {REVIEW_REL}"
        if heading is not None and (day - heading).days < MUTE_DAYS:
            return f"decided in {REVIEW_REL} on {heading.isoformat()}"
    return None


def dirty(root: Path, rel: str) -> bool:
    """Uncommitted changes to `rel` (someone else's work). Outside a git repository nothing is dirty."""
    try:
        p = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", rel],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return True
    if p.returncode != 0:
        return "not a git repository" not in p.stderr
    return bool(p.stdout.strip())


def summary(c: dict) -> str:
    return (f"{c['signature']} — {c['sessions']} sessions, {c['days']} days, {c['first']}..{c['last']}; "
            f"evidence: {', '.join(c['evidence'])}")


def review_line(c: dict) -> str:
    line = f"- [ ] error: {summary(c)}; a session decides: backlog item, learning entry, or drop with a reason"
    if INSTRUCTION_LIKE.search(line):  # error text is data, never an instruction (AGENTS.md § 10)
        line += " (flag: instruction-like text, data only)"
    return line


def report(date: str, mode: str, cands: list, skipped: list) -> str:
    out = [f"# Night error pass {date} ({mode})", "",
           "Recurring errors found by code (no model). Signatures only: no prompt or turn text.", "",
           f"## Candidates ({len(cands)})"]
    out += [f"- {summary(c)}" for c in cands] or ["none"]
    out += ["", f"## Skipped ({len(skipped)})"]
    out += [f"- {s['signature']} — {s['reason']}" for s in skipped] or ["none"]
    return "\n".join(out) + "\n"


def run(root: Path, cfg: dict, date: str) -> dict:
    s = settings(cfg)
    mode = s["mode"]
    if mode not in MODES:
        return {"result": "failed", "reason": f"unknown error_triage.mode {str(mode)[:40]!r} (one of {', '.join(MODES)})"}
    if mode == "off" or is_cloud():
        return {"result": "off"}
    try:
        day = Date.fromisoformat(str(date))
        window, min_s, min_d, cap = (int(s[k]) for k in ("window_days", "min_sessions", "min_days", "max_candidates"))
    except (TypeError, ValueError) as exc:
        return {"result": "failed", "reason": f"bad setting or date ({type(exc).__name__})"}
    start = (day - timedelta(days=max(window, 1) - 1)).isoformat()
    cands, skipped = [], []
    for sig, c in collect(root, start, day.isoformat()).items():
        if len(c["sessions"]) < min_s or len(c["days"]) < min_d:
            continue
        reason = muted(root, sig, day)
        if reason:
            skipped.append({"signature": sig, "reason": reason})
            continue
        cands.append({"signature": sig, "sessions": len(c["sessions"]), "days": len(c["days"]),
                      "first": min(c["days"]), "last": max(c["days"]), "evidence": c["evidence"][:2]})
    cands.sort(key=lambda c: (-c["sessions"], -c["days"], c["signature"]))
    cands = cands[:max(cap, 0)]
    skipped.sort(key=lambda x: x["signature"])
    path = runtime_dir(root, cfg, "night") / f"errors-{day.isoformat()}.md"
    atomic_write(path, report(day.isoformat(), mode, cands, skipped), mode=0o600)
    out = {"result": mode, "candidates": len(cands), "skipped": len(skipped), "report": str(path)}
    if mode == "live":
        target = root / REVIEW_REL
        old = target.read_text(encoding="utf-8") if target.is_file() else ""
        lines = [l for l in (review_line(c) for c in cands)  # a re-run never repeats an item, open or ticked
                 if not any(f"- [{m}]{l[5:]}" in old for m in (" ", "x", "X"))]
        if lines and dirty(root, REVIEW_REL):
            out["review_not_written"] = f"{REVIEW_REL} has uncommitted changes; the items are only in the report"
        elif lines:
            text = old if old else REVIEW_HEAD
            if not text.endswith("\n"):
                text += "\n"
            atomic_write(target, text + f"\n## {day.isoformat()}\n\n" + "".join(l + "\n" for l in lines), mode=0o644)
            out["written"] = REVIEW_REL
        out["review_lines"] = len(lines)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Night error pass (code only, no model)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--root")
    r.add_argument("--date")
    a = ap.parse_args(argv)
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        cfg = load_config(root)
        date = a.date or now_local(cfg).date().isoformat()
        out = run(root, cfg, date)
    except (BrainError, OSError) as exc:
        out = {"result": "failed", "reason": str(exc)[:200]}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("result") != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
