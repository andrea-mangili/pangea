#!/usr/bin/env python3
"""Read-only upkeep scan for the journal opening (kernel 0.3.22, migration 0036).

A brain left unused does not change, but its knowledge ages: memories and
wiki pages pass their review_due_at, a pruning run falls due, lint errors
wait. This script measures that backlog in one place so the opening can
catch up, whatever the owner asks for that day and however long the brain
sat idle ({{OWNER}}, 2026-10-21: "se lei non usa il brain per 2 settimane, il
brain marcisce").

`upkeep.mode` in `.brain/config.md` says who acts on the result:
  autonomous  (kernel default since migration 0044) the opening runs them by
              itself and silently, within the gates of AGENTS.md § 8
  assisted    (opt-in) the briefing lists the due items and proposes

Due items (each with its owner procedure):
  lint            brain_lint errors                     -> fix (brain-lint)
  prune           pruning run due (prune_scan --due)    -> brain-prune
  memory-review   confirmed memories past review_due_at -> brain-memory § review
  wiki-refresh    wiki pages past review_due_at, at most --refresh-max per day,
                  oldest first                          -> llm-wiki refresh
  inbox           files waiting in inbox/               -> llm-wiki ingest (source gate applies)
  wiki-curate     no `curate` entry in wiki/log.md for --curate-days (7), wiki not empty
                                                        -> llm-wiki lint, semantic pass
  instructions-rewrite  `instructions.rewrite_due` reached (unset: the first journal
                  day + REWRITE_DAYS); rules pile up, so the always-loaded files get a
                  full pass twice a year     -> instruction-prune, then the date moves on
  prompt-audit    the night job's weekly /doctor prompt-audit report waits
                  (rb-133)                    -> instruction-prune applies it, then deletes it
  model-move      a model family in use runs on a newer id than the trusted one
                  (model_watch.py, Pangea item 43) -> golden runs under the pass rule
  model-shadow    a family's shadow nights reached a verdict -> canary or hold
  model-canary    a family's 7-day canary window ended -> trust or hold
  model-held      families held by the rollback (briefing only, nothing to run)
  pangea-review   a Pangea update replaced owner code or let a release failure through
                  (pangea_update.py review files, 0.3.69) -> daily-journal § Upkeep, judged in context
(instructions-rewrite: Pangea item 29 G7.)
(inbox and wiki-curate: the news digest rb-033, kernel 0.3.49.)

Writes nothing. Usage:
  upkeep_scan.py [--root DIR] [--today YYYY-MM-DD] [--idle-days 7] [--refresh-max 3] [--curate-days 7]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # "writes nothing": not even __pycache__ for the modules it imports
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import BrainError, find_root, list_journal_dates, load_config, now_local, parse_hhmm  # noqa: E402

CURATE_RE = re.compile(r"^## \[(\d{4}-\d{2}-\d{2})\] curate\b", re.M)
INBOX_SKIP = {"README.md", ".gitkeep", ".DS_Store", ".gitignore"}
WIKI_SKIP = {"index.md", "log.md", "README.md"}
REWRITE_DAYS = 182  # about six months between full passes on the always-loaded instructions
STALE_RE = re.compile(r"^(?P<path>[^:]+): stale \(review_due_at (?P<due>\d{4}-\d{2}-\d{2})\)")
SCRIPTS = {
    "brain_lint": ".claude/skills/brain-lint/scripts/brain_lint.py",
    "prune_scan": ".claude/skills/brain-prune/scripts/prune_scan.py",
    "memory_lint": ".claude/skills/brain-memory/scripts/memory_lint.py",
    "wiki_lint": ".claude/skills/llm-wiki/scripts/wiki_lint.py",
}


def run_json(root: Path, name: str, args: list[str]) -> dict | None:
    script = root / SCRIPTS[name]
    if not script.is_file():
        return None
    try:
        p = subprocess.run([sys.executable, str(script), "--root", str(root), *args],
                           capture_output=True, text=True, timeout=60, cwd=str(root))
        return json.loads(p.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"unreadable": True}


MODEL_DUE = (("model-move", "golden runs (.brain/evals/README.md § Model moves)"),
             ("model-shadow", "shadow verdict (.brain/evals/README.md § Model moves)"),
             ("model-canary", "canary decision (.brain/evals/README.md § Model moves)"))


def model_check(root: Path) -> dict | None:
    """model_watch.py check. {} when the script is absent (an older kit); None when it cannot
    be read."""
    script = root / ".claude/skills/daily-journal/scripts/model_watch.py"
    out: dict | None = {}
    if script.is_file():
        try:
            p = subprocess.run([sys.executable, str(script), "check", "--root", str(root)],
                               capture_output=True, text=True, timeout=60, cwd=str(root))
            out = json.loads(p.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            out = None
        if not isinstance(out, dict) or out.get("ok") is not True or not isinstance(out.get("moves"), list):
            out = None
    return out


def model_items(out: dict) -> list[dict]:
    """Upkeep items from one model_watch check: one per due kind, and the held families as a
    briefing-only item (plan item 43 additions)."""
    items = []
    moves = [m for m in out.get("moves") or [] if isinstance(m, dict)]
    for kind, procedure in MODEL_DUE:
        hits = [m for m in moves if m.get("due", "model-move") == kind]
        if hits:
            items.append({"id": kind, "procedure": procedure, "moves": hits})
    held = out.get("held")
    held = [h for h in held if isinstance(h, dict)] if isinstance(held, list) else []
    if held:  # the rollback holds: nothing to run, the briefing names them
        items.append({"id": "model-held", "procedure": "briefing only (.brain/evals/README.md § Model moves)",
                      "moves": held})
    return items


def stale_items(report: dict | None) -> list[dict]:
    out = []
    for w in (report or {}).get("warnings", []):
        m = STALE_RE.match(w)
        if m:
            out.append({"path": m.group("path"), "review_due_at": m.group("due")})
    return sorted(out, key=lambda x: x["review_due_at"])


def inbox_items(root: Path) -> list[str]:
    d = root / "inbox"
    if not d.is_dir():
        return []
    return sorted(p.relative_to(root).as_posix() for p in d.rglob("*")
                  if p.is_file() and p.name not in INBOX_SKIP)


def curate_due(root: Path, today: dt.date, every: int) -> dict | None:
    wiki = root / "wiki"
    pages = [p for p in wiki.rglob("*.md") if p.name not in WIKI_SKIP] if wiki.is_dir() else []
    if not pages:
        return None
    log = wiki / "log.md"
    dates = CURATE_RE.findall(log.read_text(encoding="utf-8")) if log.is_file() else []
    last = max(dates) if dates else None
    if last and (today - dt.date.fromisoformat(last)).days < every:
        return None
    return {"id": "wiki-curate", "procedure": "llm-wiki", "last": last}


def rewrite_due(cfg: dict, journal_days: list, today: dt.date) -> dict | None:
    """Due when `instructions.rewrite_due` is reached; unset, six months after the first journal day."""
    block = cfg.get("instructions")
    raw = block.get("rewrite_due") if isinstance(block, dict) else None
    try:
        due = dt.date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        # a bad value counts as unset, never as a crash: once past, the item's `next` (ISO)
        # replaces it, so a hand-typed date heals at the first pass
        due = None
    if due is None:
        if not journal_days:
            return None
        due = journal_days[0] + dt.timedelta(days=REWRITE_DAYS)
    if today < due:
        return None
    return {"id": "instructions-rewrite", "procedure": "instruction-prune", "since": due.isoformat(),
            "next": (today + dt.timedelta(days=REWRITE_DAYS)).isoformat()}


PANGEA_REVIEW = ".brain/runtime.nosync/pangea/review"  # pangea_update.py REVIEW
REVIEW_NAME_RE = re.compile(r"-(\d{8}-\d{6})(?:-(\d+))?\.json$")  # pangea_update.py review_order


def review_order(p: Path) -> tuple:
    m = REVIEW_NAME_RE.search(p.name)
    return (m.group(1), int(m.group(2) or 1), p.name) if m else ("", 0, p.name)


def pangea_review(root: Path) -> dict | None:
    """Pangea 0.3.69 R8: open review files an update left (replaced owner code, excused release failures),
    oldest first; an unreadable file is listed too, so a session looks at it. review/done/ is not read."""
    folder = root / PANGEA_REVIEW
    files, count = [], 0
    for p in sorted(folder.glob("*.json"), key=review_order) if folder.is_dir() else []:
        try:
            items = json.loads(p.read_text(encoding="utf-8"))["items"]
            n = sum(1 for i in items if i.get("status") == "open")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            files.append(p.relative_to(root).as_posix())
            continue
        if n:
            files.append(p.relative_to(root).as_posix())
            count += n
    return {"id": "pangea-review", "procedure": "daily-journal", "files": files, "count": count} if files else None


def weekly_review_due(root: Path, cfg: dict, today: dt.date) -> dict | None:
    """The weekly source review (Pangea 0.3.70 R4): due when `rituals.weekly_review` is not false, the
    source registry has an active src- row, and this ISO week's report does not exist yet."""
    rituals = cfg.get("rituals") if isinstance(cfg.get("rituals"), dict) else {}
    if rituals.get("weekly_review", True) is False:
        return None
    try:
        rows = (root / ".brain" / "source-registry.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not any(r.strip().startswith("| src-") and "active" in [c.strip() for c in r.split("|")] for r in rows):
        return None
    y, w, _ = today.isocalendar()
    week = f"{y}-W{w:02d}"
    if any((root / "reports" / "weekly").glob(f"*/{week}.md")):  # a week may be filed under either month
        return None
    return {"id": "weekly-review", "procedure": "source-watch", "week": week}


def scope_due(root: Path) -> dict | None:
    """The scope interview (0.3.70 R5): due while .brain/scope.md is missing or says status: not-defined."""
    try:
        text = (root / ".brain" / "scope.md").read_text(encoding="utf-8")
    except OSError:
        return {"id": "scope", "procedure": "define-scope"}
    m = re.search(r"^status:\s*([^\s#]+)", text, re.M)
    status = m.group(1).strip("\"'") if m else ""  # YAML may quote the scalar
    return {"id": "scope", "procedure": "define-scope"} if status == "not-defined" else None


def scan(root: Path, today: dt.date, idle_threshold: int, refresh_max: int, curate_every: int = 7) -> dict:
    cfg = load_config(root)
    mode = (cfg.get("upkeep") or {}).get("mode", "autonomous")
    if mode not in ("assisted", "autonomous"):
        mode = "autonomous"
    days = list_journal_dates(root, cfg)
    earlier = [d for d in days if d < today]
    idle = (today - earlier[-1]).days if earlier else None
    due, broken = [], []
    t = ["--today", today.isoformat()]

    lint = run_json(root, "brain_lint", ["--json", *t])
    if lint is None or lint.get("unreadable"):
        broken.append("brain_lint")
    elif lint.get("errors"):
        due.append({"id": "lint", "procedure": "brain-lint", "errors": lint["errors"][:10],
                    "count": len(lint["errors"])})

    prune = run_json(root, "prune_scan", ["--due", *t])
    if prune is None or prune.get("unreadable"):
        broken.append("prune_scan")
    elif prune.get("due"):
        due.append({"id": "prune", "procedure": "brain-prune", "days_since": prune.get("days_since")})

    mem = run_json(root, "memory_lint", ["--json", *t])
    if mem is None or mem.get("unreadable"):
        broken.append("memory_lint")
    elif stale_items(mem):
        items = stale_items(mem)
        due.append({"id": "memory-review", "procedure": "brain-memory", "items": items, "count": len(items)})

    wiki = run_json(root, "wiki_lint", ["--json", *t])
    if wiki is None or wiki.get("unreadable"):
        broken.append("wiki_lint")
    elif stale_items(wiki):
        items = stale_items(wiki)
        due.append({"id": "wiki-refresh", "procedure": "llm-wiki", "items": items[:refresh_max],
                    "count": len(items), "deferred": max(0, len(items) - refresh_max)})

    waiting = inbox_items(root)
    if waiting:
        due.append({"id": "inbox", "procedure": "llm-wiki", "items": waiting[:20], "count": len(waiting)})
    curate = curate_due(root, today, curate_every)
    if curate:
        due.append(curate)
    rewrite = rewrite_due(cfg, sorted(days), today)
    if rewrite:
        due.append(rewrite)
    night = root / str((cfg.get("paths") or {}).get("runtime") or ".brain/runtime.nosync") / "night"
    audits = sorted(p.relative_to(root).as_posix() for p in night.glob("prompt-audit-*.md")) if night.is_dir() else []
    if audits:
        due.append({"id": "prompt-audit", "procedure": "instruction-prune", "reports": audits})
    models = model_check(root)
    if models is None:
        broken.append("model_watch")
    else:
        due.extend(model_items(models))
    review = pangea_review(root)
    if review:
        due.append(review)
    for item in (weekly_review_due(root, cfg, today), scope_due(root)):
        if item:
            due.append(item)

    return {"ok": True, "mode": mode, "today": today.isoformat(), "idle_days": idle,
            "after_idle": idle is not None and idle >= idle_threshold,
            "due": due, "broken": broken}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--today")
    ap.add_argument("--idle-days", type=int, default=7)
    ap.add_argument("--refresh-max", type=int, default=3)
    ap.add_argument("--curate-days", type=int, default=7)
    a = ap.parse_args()
    try:
        root = Path(a.root).resolve() if a.root else find_root()
        if a.today:
            today = dt.date.fromisoformat(a.today)
        else:
            cfg = load_config(root)
            now = now_local(cfg)
            today = now.date()
            if now.time() < parse_hhmm(cfg["journal"]["late_night_cutoff"]):
                today -= dt.timedelta(days=1)
        print(json.dumps(scan(root, today, a.idle_days, a.refresh_max, a.curate_days), indent=1, ensure_ascii=False))
        return 0
    except (BrainError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
