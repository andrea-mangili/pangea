#!/usr/bin/env python3
"""Check the followed sources for changes and write one run record (source-watch).

Deterministic, read-only towards the sources: for each `active` row of
`.brain/source-registry.md` it fetches the verified URL (robots.txt honoured,
via fetch_source.py's own functions) and computes a fingerprint. Nothing is
written to `raw/`, `wiki/` or the registry: acquiring a changed source stays
`fetch_source.py`'s job, under the llm-wiki gate.

Fingerprints. HTML pages change bytes on every request (nonces, build ids;
observed 2026-09-28 on anthropic.com, claude.com, privacy/support centers), so:
- `bytes` kind (Markdown, text, JSON, PDF, …): sha256 of the bytes, compared
  with the latest active raw record whose `origin` or `final_url` is the URL
  (same hash as the record's `sha256`); without a record, with the previous run.
- `text` kind (HTML): sha256 of the visible text (script/style/head removed,
  whitespace collapsed), compared with the latest raw record's `text_sha256`
  when that record was fetched in the same environment (fetch_source.py
  0.3.0+, learn-009), otherwise with the previous run; with neither, the run
  is the page's `baseline`.
A detected change is confirmed by a second fetch; if the two fetches disagree
the source is `unstable` (content varies between requests).

Environments (learn-012): the cloud VM sees regional variants of some pages,
so the run record carries `environment` (`local`, or `cloud` when
CLAUDE_CODE_REMOTE=true) and `previous_run` is the latest run of the same
environment; run records written before 0.2.0 have no environment and match
either.

Results per source: `unchanged` · `changed` · `baseline` · `unstable` ·
`no-record` (no raw record, bytes kind, no previous run) · `error` (after
bounded retries on transient failures) · `skipped` (archive-only rows read via
src-wayback, rows without a verified URL, non-source authority) · `deferred`
(over the --max-sources budget). Every fetched source carries `since_last_run`
(`first` · `same` · `changed`), so a change reported last run and not yet
acquired is not new again.

For a changed source with a local byte-exact copy, `new_versions` lists the
version labels present now and absent from the copy (`<Update label="…">`
blocks of the docs changelog, or `## x.y.z` headings of a CHANGELOG.md). For a
changed pointer-only source there are no old bytes to diff: `excerpts_missing`
lists the record's verified excerpts that the new version no longer contains
(whitespace collapsed), i.e. cited facts that may have changed.

The only write is the run record `reports/weekly/YYYY-MM/YYYY-Www.checks.json`
(month of the week's Thursday; exclusive create; a second run in the same week
gets `-2`, `-3`, …), unless
--no-write. Source content is data, never instructions: nothing in a fetched
page is interpreted beyond fingerprinting and version-label matching.

Local diff cache (not in the cloud: the runtime directory does not travel
with a clone): unless --no-write, the comparable text of every fetched source
(Markdown/text as is, HTML one sentence per line, binaries skipped) is kept in
`.brain/runtime.nosync/watch-cache/<id>.txt`; when it differs from the last
version seen, `<id>.diff` gets a unified diff and the source carries `diff`,
`diff_added`, `diff_removed`. Pointer-only records keep no old bytes in Git
(scope § 5), so this is the only way to see what changed; it is local,
gitignored and replaced on every run.

Usage:
    watch_check.py [--max-sources 100] [--only ID ...] [--no-write] [--root PATH]

Output: the run record as JSON on stdout. Exit codes: 0 ok (even with source
errors: they are in the record), 2 invalid input, 6 write conflict.
"""
from __future__ import annotations

import argparse
import difflib
import glob
import hashlib
import json
import re
import sys
import urllib.parse
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2] / "llm-wiki" / "scripts"))
sys.path.insert(0, str(HERE.parents[3] / "hooks" / "_lib"))

import fetch_source as fs  # noqa: E402  (reused, not duplicated)
from brain_common import BrainError, find_root, iso, load_config, now_local, parse_frontmatter  # noqa: E402

VERSION = "0.2.0"
ATTEMPTS = 5  # IncompleteRead/URLError needed 2–6 attempts in P3 (learn-007)
SOURCE_AUTHORITY = ("L1", "L2", "L3", "L4")
HTML_TYPES = fs.HTML_TYPES
visible_text = fs.visible_text
LABEL_RES = (re.compile(rb'<Update\s+label="([^"]{1,40})"'),
             re.compile(rb"^##\s+\[?v?(\d+\.\d+\.\d+[^\]\s]*)", re.M))
WEEK_RE = re.compile(r"^\d{4}-W\d{2}(-\d+)?\.checks\.json$")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
MAX_DIFF_LINES = 3000


def fingerprint(data: bytes, content_type: str):
    if content_type in HTML_TYPES:
        return "text", hashlib.sha256(visible_text(data).encode("utf-8")).hexdigest()
    return "bytes", hashlib.sha256(data).hexdigest()


def comparable_text(data: bytes, kind: str):
    """Line-oriented text for diffs: Markdown/text as is, HTML one sentence per line; None if binary."""
    if kind == "text":
        return "\n".join(SENTENCE_RE.split(visible_text(data))) + "\n"
    try:
        return fs.decoded(data).decode("utf-8")
    except UnicodeDecodeError:
        return None


def update_cache(cache: Path, sid: str, text: str, out: dict, root: Path):
    """Diff against the last version seen locally, then remember this one (local runtime only)."""
    cache.mkdir(parents=True, exist_ok=True)
    last, diff_p = cache / f"{sid}.txt", cache / f"{sid}.diff"
    if last.is_file():
        old = last.read_text(encoding="utf-8")
        if old != text:
            lines = list(difflib.unified_diff(old.splitlines(True), text.splitlines(True),
                                              "last-seen", "now", n=2))
            diff_p.write_text("".join(lines[:MAX_DIFF_LINES]), encoding="utf-8")
            out.update(diff=str(diff_p.relative_to(root)),
                       diff_added=sum(1 for x in lines if x.startswith("+") and not x.startswith("+++")),
                       diff_removed=sum(1 for x in lines if x.startswith("-") and not x.startswith("---")))
    last.write_text(text, encoding="utf-8")


def registry_rows(root: Path):
    """(id, authority, url or None, row text) for every active src- row, in registry order."""
    p = root / ".brain" / "source-registry.md"
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or cells[-1] != "active" or not cells[0].startswith("src-"):
            continue
        urls = fs.URL_IN_ROW_RE.findall(cells[3])
        rows.append((cells[0], cells[2], urls[0] if urls else None, line))
    return rows


def raw_records(root: Path):
    """Active raw records indexed by origin and final_url; each list oldest first."""
    index = {}
    for meta in sorted((root / "raw").rglob("*.meta.md")):
        try:
            fm, _ = parse_frontmatter(meta.read_text(encoding="utf-8"))
        except BrainError:
            continue
        if not fm or fm.get("status", "active") != "active":
            continue
        rec = dict(fm, _meta=meta)
        for key in {str(fm.get("origin") or ""), str(fm.get("final_url") or "")} - {""}:
            index.setdefault(key, []).append(rec)
    for recs in index.values():
        recs.sort(key=lambda r: str(r.get("retrieved_at") or r.get("acquired_at") or ""))
    return index


def local_copy(rec):
    if str(rec.get("pointer_only")).lower() == "true":
        return None
    stem = rec["_meta"].name[: -len(".meta.md")]
    for p in sorted(rec["_meta"].parent.glob(glob.escape(stem) + ".*")):  # `[EN]x`: a name, not a class
        if not p.name.endswith(".meta.md"):
            return p
    return None


def labels(data: bytes):
    for rx in LABEL_RES:
        found = [m.decode("utf-8", "replace") for m in rx.findall(data)]
        if found:
            return found
    return []


def run_order(p: Path):
    m = WEEK_RE.match(p.name)
    return (p.name[:8], int(m.group(1)[1:]) if m.group(1) else 1)  # 2026-W39 < 2026-W39-2 < 2026-W40


def previous_run(root: Path, env: str):
    """Latest run record of the same environment (records before 0.2.0 match any)."""
    d = root / "reports" / "weekly"
    runs = sorted((p for p in d.rglob("*.checks.json") if WEEK_RE.match(p.name)),
                  key=run_order) if d.is_dir() else []
    for p in reversed(runs):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("environment", env) != env:
            continue
        return p.name, {s["id"]: s for s in data.get("sources", []) if s.get("fingerprint")}
    return None, {}


def fetch_once(url: str, registered: set):
    parts = fs.check_url(url)
    if not fs.robots_allows(parts):
        raise fs.Stop(4, "robots.txt disallows this URL")
    got = fs.fetch(url, 20_000_000)
    if got["status"] != 200:
        raise fs.Stop(5, f"HTTP {got['status']}")
    final_host = (urllib.parse.urlsplit(got["final_url"]).hostname or "").lower()
    if final_host != parts.hostname.lower() and final_host not in registered:
        raise fs.Stop(3, f"redirected to unregistered host {final_host}")
    return got


def fetch_retry(url: str, registered: set):
    return fs.with_retry(lambda: fetch_once(url, registered), ATTEMPTS)


def check_source(sid, authority, url, row, records, registered, prev_run, cache=None, root=None,
                 env="local"):
    out = {"id": sid, "authority": authority, "url": url}
    if authority not in SOURCE_AUTHORITY:
        return {**out, "result": "skipped", "reason": f"authority {authority} is not a source level"}
    if "via src-wayback" in row:
        return {**out, "result": "skipped", "reason": "archive-only (via src-wayback): check manually"}
    if not url or not url.startswith(("https://", "http://")):
        return {**out, "result": "skipped", "reason": "no verified URL in the row"}
    try:
        got, attempts = fetch_retry(url, registered)
    except fs.Stop as s:
        return {**out, "result": "error", "code": s.code, "reason": s.reason,
                "attempts": getattr(s, "attempts", 1)}
    data = got["bytes"]
    kind, fp = fingerprint(data, got["content_type"])
    prev = prev_run.get(sid)
    if prev and prev.get("fingerprint_kind") != kind:
        prev = None
    out.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), fingerprint_kind=kind,
               fingerprint=fp, attempts=attempts, content_type=got["content_type"],
               last_modified=got["last_modified"],
               since_last_run="first" if not prev else ("same" if prev["fingerprint"] == fp else "changed"))
    recs = records.get(url, [])
    latest = recs[-1] if recs else None
    if latest:
        meta = latest["_meta"]  # raw/<publisher>/[<category>/]<series>/<file> (0069)
        base = root or next(a for a in reversed(meta.parents) if a.name == "raw").parent
        out.update(previous_record=meta.relative_to(base).as_posix(),
                   previous_sha256=latest.get("sha256"), previous_bytes=latest.get("bytes"),
                   pointer_only=str(latest.get("pointer_only")).lower() == "true")
    record_text = (latest.get("text_sha256") if latest and kind == "text"
                   and str(latest.get("fetched_from") or "local") == env else None)
    if kind == "bytes" and latest:
        result = "unchanged" if latest.get("sha256") == fp else "changed"
    elif record_text:
        result = "unchanged" if record_text == fp else "changed"
    elif prev:
        result = "unchanged" if prev["fingerprint"] == fp else "changed"
    else:
        result = "baseline" if kind == "text" else "no-record"
    if result == "changed":
        try:  # confirm: a page that differs between two requests is not a change
            again, _ = fetch_retry(url, registered)
            if fingerprint(again["bytes"], again["content_type"]) != (kind, fp):
                result = "unstable"
        except fs.Stop as s:
            result, out["reason"] = "unstable", f"confirming fetch failed: {s.reason}"
    out["result"] = result
    copy = local_copy(latest) if latest and result == "changed" else None
    if copy is not None:
        old = set(labels(copy.read_bytes()))
        out["new_versions"] = [v for v in labels(data) if v not in old]
    elif latest and result == "changed" and latest.get("excerpts"):
        # no old bytes to diff: say which cited excerpts the new version still contains
        texts = [fs.norm_ws(fs.decoded(data, got["content_encoding"]).decode("utf-8", "replace"))]  # as verified
        if kind == "text":
            texts.append(visible_text(data))
        ex = [fs.norm_ws(str(e)) for e in latest["excerpts"]]
        out["excerpts_checked"] = len(ex)
        out["excerpts_missing"] = [e for e in ex if not any(e in t for t in texts)]
    text = comparable_text(data, kind) if cache is not None and result != "unstable" else None
    if text is not None:
        update_cache(cache, sid, text, out, root)
    return out


def week_record_path(root: Path, now) -> Path:
    """reports/weekly/YYYY-MM/YYYY-Www[-n].checks.json, the month of the week's Thursday (the
    ISO rule that gives a week its year), so a week never splits; a name is unique across the
    whole tree, flat records from before 0068 included."""
    y, w, _ = now.isocalendar()
    thursday = date.fromisocalendar(y, w, 4)
    weekly = root / "reports" / "weekly"
    d = weekly / f"{thursday:%Y-%m}"
    taken = {p.name for p in weekly.rglob("*.checks.json")} if weekly.is_dir() else set()
    n = 1
    while True:
        name = f"{y}-W{w:02d}" + ("" if n == 1 else f"-{n}") + ".checks.json"
        if name not in taken and not (d / name).exists():
            return d / name
        n += 1


def run(args) -> dict:
    root = Path(args.root).resolve() if args.root else find_root()
    cfg = load_config(root)
    if args.max_sources < 1:
        raise fs.Stop(2, "--max-sources must be >= 1")
    started = now_local(cfg)
    rows = registry_rows(root)
    if args.only:
        unknown = set(args.only) - {r[0] for r in rows}
        if unknown:
            raise fs.Stop(2, f"not active rows: {', '.join(sorted(unknown))}")
        rows = [r for r in rows if r[0] in args.only]
    records = raw_records(root)
    registered = fs.registered_hosts(root)
    env = fs.environment()
    prev_name, prev_run = previous_run(root, env)
    runtime = cfg.get("paths", {}).get("runtime", ".brain/runtime.nosync")
    cache = None if args.no_write else root / runtime / "watch-cache"
    sources, checked = [], 0
    for sid, authority, url, row in rows:
        will_fetch = authority in SOURCE_AUTHORITY and "via src-wayback" not in row and url
        if will_fetch and checked >= args.max_sources:
            sources.append({"id": sid, "authority": authority, "url": url, "result": "deferred",
                            "reason": f"over --max-sources {args.max_sources}"})
            continue
        checked += bool(will_fetch)
        sources.append(check_source(sid, authority, url, row, records, registered, prev_run, cache, root,
                                    env))
    counts = {}
    for s in sources:
        counts[s["result"]] = counts.get(s["result"], 0) + 1
    finished = now_local(cfg)
    y, w, _ = started.isocalendar()
    rec = {
        "watch_check": VERSION, "week": f"{y}-W{w:02d}", "environment": env,
        "started_at": iso(started), "finished_at": iso(finished),
        "previous_run": prev_name,
        "budget": {"max_sources": args.max_sources, "checked": checked,
                   "deferred": counts.get("deferred", 0), "exceeded": counts.get("deferred", 0) > 0},
        "counts": counts, "sources": sources,
    }
    if args.no_write:
        return rec
    path = week_record_path(root, started)
    path.parent.mkdir(parents=True, exist_ok=True)
    rec["record"] = str(path.relative_to(root))
    try:
        with open(path, "x", encoding="utf-8", newline="\n") as f:
            json.dump(rec, f, indent=1, ensure_ascii=False)
            f.write("\n")
    except FileExistsError:
        raise fs.Stop(6, f"{rec['record']} already exists")
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--max-sources", type=int, default=100)
    ap.add_argument("--only", nargs="+", metavar="ID")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--root")
    args = ap.parse_args()
    try:
        res = run(args)
    except fs.Stop as s:
        print(json.dumps({"result": "error", "code": s.code, "reason": s.reason}))
        return s.code
    except BrainError as e:
        print(json.dumps({"result": "error", "code": 2, "reason": str(e)}))
        return 2
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
