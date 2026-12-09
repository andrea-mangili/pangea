#!/usr/bin/env python3
"""Apply pruning decisions {{OWNER}} approved (brain-prune, migration 0030).

Input: a decision file (JSON) written by the session after {{OWNER}}'s yes:

  {"approved_by": "{{OWNER}}", "approved_at": "YYYY-MM-DDTHH:MM",
   "items": [{"path": "<repo-relative>", "destiny": "keep|remove|update|move",
              "mode": "archive|delete", "reason": "<one line>"}]}

Destinies ({{OWNER}}, 2026-10-17, four per item):
  keep    still true: `reviewed_at` set to today and `review_due_at` pushed
          --window-days, when the frontmatter has them; otherwise report only
  remove  out of date: `archive` moves it to <paths.archive>/<date>/ (config,
          default .brain/archive.nosync; local, gitignored; day folders past
          storage.archive_ttl_days are listed by prune_scan.py, ob-003),
          `delete` removes the file; skills are always
          archived (whole folder); curated memory and wiki are refused here
          (brain-memory § expire, llm-wiki: superseded chains are kept)
  update  wrong in a detail: the session edits it; recorded here
  move    useful beyond this place: the session moves it (candidate, wiki,
          kernel xb item); recorded here

Every applied item adds one line to .brain/prune-report.md (in Git: path,
destiny, reason; never content). Dry run by default; --apply acts.
All or nothing: under the lock and before acting, --apply checks it may write
the report, every file it would stamp, every removed item's folder and the
archive; if not (a Bash sandbox protecting .brain/*.md, memory/insights or
.claude/skills), it changes nothing and returns `unwritable` plus an
`edit_plan` (removes with archive_to, stamps with only the date keys the file
has, report_lines) to apply by hand. The dry run shows the same `edit_plan`.
One pruner at a time: --apply holds the kernel's shared lock `prune`
(_lib/lock.py, under paths.runtime); a lock younger than 6 hours makes a
second run refuse and name the holder.

Usage: prune_apply.py <decisions.json> [--apply] [--root DIR] [--today YYYY-MM-DD]
       [--window-days 90] [--session ID]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))
import lock  # noqa: E402
from brain_common import BrainError, confine, load_config  # noqa: E402

DESTINIES = {"keep", "remove", "update", "move"}
NEVER = ("raw/", "journal/", ".git/", ".brain/", ".claude/hooks/", ".claude/settings")
CURATED = ("memory/insights/", "wiki/")
LOCK_TTL_MIN = 6 * 60
DEFAULT_ARCHIVE = ".brain/archive.nosync"
FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)


def find_root(start: Path) -> Path:
    for d in (start, *start.parents):
        if (d / ".brain" / "config.md").is_file():
            return d
    raise SystemExit(json.dumps({"ok": False, "error": "brain root not found"}))


def fail(msg: str) -> int:
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    return 1


def archive_dir(root: Path) -> Path:
    """The brain's one archive (config paths.archive), confined to the brain root."""
    rel = load_config(root).get("paths", {}).get("archive", DEFAULT_ARCHIVE)
    return confine(root, rel)


def stamped_text(path: Path, today: dt.date, window: int) -> str | None:
    """The file's text with `reviewed_at`/`review_due_at` renewed, or None when nothing changes."""
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    m = FM_RE.match(text)
    if not m:
        return None
    head = m.group(1)
    new = re.sub(r"(?m)^reviewed_at:.*$", f"reviewed_at: {today.isoformat()}", head)
    new = re.sub(r"(?m)^review_due_at:.*$", f"review_due_at: {(today + dt.timedelta(days=window)).isoformat()}", new)
    return None if new == head else text.replace(head, new, 1)


def file_writable(path: Path) -> bool:
    """True when this process may write the existing file. Asks the OS by opening it,
    because the Bash sandbox (Seatbelt) denies writes that os.access still allows."""
    try:
        with path.open("a", encoding="utf-8"):
            pass
        return True
    except OSError:
        return False


def dir_writable(path: Path) -> bool:
    """True when this process may create and remove entries in the directory, or, when it
    does not exist yet, in its nearest existing ancestor. Probes with a private temp name,
    never with the path it guards."""
    d = path
    while not d.is_dir():
        if d.parent == d:
            return False
        d = d.parent
    probe = d / f".prune-probe-{os.getpid()}"
    try:
        with probe.open("x", encoding="utf-8"):
            pass
        probe.unlink()
        return True
    except OSError:
        return False


def plan(root: Path, items: list, today: dt.date, window: int, archive: Path) -> list[dict]:
    """What --apply will do per item, computed without side effects."""
    out = []
    for it in items:
        rel, destiny = it["path"], it["destiny"]
        src = root / rel
        step = {"path": rel, "destiny": destiny, "label": destiny, "reason": it["reason"].strip()}
        if destiny == "keep":
            new = stamped_text(src, today, window)
            step["label"] = "keep (stamped)" if new is not None else "keep (seen)"
            if new is not None:
                step["new_text"] = new
                head = FM_RE.match(new).group(1)
                step["stamps"] = {k: v.strip() for k, v in re.findall(
                    r"(?m)^(reviewed_at|review_due_at):(.*)$", head)}
        elif destiny == "remove":
            skill = rel.startswith(".claude/skills/")
            target = src.parent if skill and src.name == "SKILL.md" else src
            step["target"] = target
            step["mode"] = "archive" if skill or target.is_dir() else it["mode"]
            step["label"] = f"remove/{step['mode']}"
            if step["mode"] == "archive":
                step["dest"] = archive / today.isoformat() / target.relative_to(root)
        step["line"] = f"- {today.isoformat()} — `{rel}` — {step['label']} — {step['reason']}"
        out.append(step)
    return out


def unwritable(root: Path, report: Path, archive: Path, steps: list[dict]) -> list[str]:
    """Every path --apply would need to write but cannot, so the run can refuse before acting."""
    need: list[tuple[Path, bool]] = [(report, report.exists())]
    for s in steps:
        if "new_text" in s:
            need.append((root / s["path"], True))
        elif s["destiny"] == "remove":
            need.append((s["target"].parent, False))
            if s["target"].is_file():  # a deny on the file itself (literal or glob) escapes the folder probe
                need.append((s["target"], True))
            if s["mode"] == "archive":
                need.append((archive, False))
    bad = []
    for p, is_file in need:
        ok = file_writable(p) if is_file else dir_writable(p.parent if p == report else p)
        rel = p.relative_to(root).as_posix() if p.is_relative_to(root) else str(p)
        if not ok and rel not in bad:
            bad.append(rel)
    return bad


def edit_plan(root: Path, steps: list[dict]) -> dict:
    """The same changes as exact steps, for a session whose Bash sandbox protects the files:
    removals first, then stamps (only the date keys the file has), then the report lines."""
    rel = lambda p: p.relative_to(root).as_posix() if p.is_relative_to(root) else str(p)
    return {"removes": [{"path": rel(s["target"]), "mode": s["mode"],
                         **({"archive_to": rel(s["dest"])} if "dest" in s else {})}
                        for s in steps if s["destiny"] == "remove"],
            "stamps": [{"path": s["path"], **s["stamps"]} for s in steps if "new_text" in s],
            "report_lines": [s["line"] for s in steps]}


def check(root: Path, item: dict) -> str | None:
    rel = item.get("path")
    if not isinstance(rel, str) or not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return "path must be repo-relative"
    if item.get("destiny") not in DESTINIES:
        return f"destiny must be one of {sorted(DESTINIES)}"
    if not isinstance(item.get("reason"), str) or not item["reason"].strip():
        return "reason is required"
    if rel.startswith(NEVER) or rel.endswith("MEMORY.md"):
        return "protected path: never pruned"
    if not (root / rel).exists():
        return "missing"
    if item["destiny"] == "remove":
        if rel.startswith(CURATED):
            return "curated memory/wiki: use brain-memory § expire or llm-wiki (chains are kept)"
        if item.get("mode") not in ("archive", "delete"):
            return "remove needs mode archive or delete"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("decisions")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--root")
    ap.add_argument("--today")
    ap.add_argument("--window-days", type=int, default=90)
    ap.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", "unknown"))
    a = ap.parse_args()
    root = Path(a.root).resolve() if a.root else find_root(Path.cwd().resolve())
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    try:
        dec = json.loads(Path(a.decisions).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return fail(f"decision file unreadable: {exc}")
    if not isinstance(dec, dict) or not dec.get("approved_by") or not isinstance(dec.get("items"), list):
        return fail("decision file needs approved_by and items ({{OWNER}}'s yes comes first)")
    problems = {i: check(root, it) for i, it in enumerate(dec["items"]) if isinstance(it, dict)}
    problems = {i: p for i, p in problems.items() if p}
    if len(problems) or not all(isinstance(it, dict) for it in dec["items"]):
        return fail("; ".join(f"item {i} ({dec['items'][i].get('path')}): {p}" for i, p in problems.items())
                    or "items must be objects")
    try:
        archive = archive_dir(root)
        steps = plan(root, dec["items"], today, a.window_days, archive)
    except (BrainError, ValueError) as exc:
        return fail(f"config or unreadable file: {exc}")
    # two removes of one path, or one inside another, would fail halfway at the second move
    gone = sorted({s["target"] for s in steps if s["destiny"] == "remove"}, key=lambda p: len(p.parts))
    clash = [s["path"] for s in steps if s["destiny"] == "remove"
             and sum(1 for g in gone if g == s["target"] or g in s["target"].parents) > 1]
    if len([s for s in steps if s["destiny"] == "remove"]) != len(gone) or clash:
        return fail(f"duplicate or nested remove items: {sorted(set(clash)) or 'same target twice'}")
    if not a.apply:
        print(json.dumps({"ok": True, "dry_run": True, "would_apply": [
            {"path": it["path"], "destiny": it["destiny"], "mode": it.get("mode")} for it in dec["items"]],
            "edit_plan": edit_plan(root, steps)}, indent=1, ensure_ascii=False))
        return 0
    try:
        locks = lock.locks_dir(root)
    except (BrainError, ValueError) as exc:
        return fail(f"config: {exc}")
    report = root / ".brain" / "prune-report.md"
    owner = f"session-{a.session}"
    try:
        lock.acquire(locks, "prune", owner, LOCK_TTL_MIN, pid_bound=True)  # released in this process
    except lock.LockHeld as exc:
        return fail(f"another pruner holds the lock: {exc}")
    done = []
    try:
        # All or nothing, under the lock: a sandbox that protects the report, a stamped file,
        # a removed file's folder or the archive (Bash denies .brain/*.md, memory/insights,
        # .claude/skills in some brains) stops the run before any change.
        blocked = unwritable(root, report, archive, steps)
        if blocked:
            print(json.dumps({"ok": False, "error": "not writable from this process (sandbox?); nothing applied. "
                              "Apply edit_plan by hand (Edit tool), or run where these paths are writable",
                              "unwritable": blocked, "edit_plan": edit_plan(root, steps)},
                             indent=1, ensure_ascii=False))
            return 1
        if not report.exists():
            report.write_text("# Prune report\n\nOne line per pruned item (brain-prune, migration 0030): "
                              "date — path — destiny — reason. Paths and reasons only, never content.\n\n",
                              encoding="utf-8")
        for s in steps:
            if "new_text" in s:
                (root / s["path"]).write_text(s["new_text"], encoding="utf-8")
            elif s["destiny"] == "remove":
                target = s["target"]
                if s["mode"] == "archive":
                    archive.mkdir(parents=True, exist_ok=True)
                    (archive / ".gitignore").write_text("*\n", encoding="utf-8")
                    dest = s["dest"]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(target), str(dest))
                else:
                    target.unlink()
            with report.open("a", encoding="utf-8") as h:
                h.write(s["line"] + "\n")
            done.append({"path": s["path"], "destiny": s["label"]})
    finally:
        lock.release(locks, "prune", owner)
    print(json.dumps({"ok": True, "applied": done, "report": ".brain/prune-report.md"}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
