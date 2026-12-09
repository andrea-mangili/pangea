"""Session transcript archive (plan 0.3.64 item 22, migration 0081).

Claude Code deletes session transcripts after `cleanupPeriodDays`. At SessionEnd the
`transcript-archive` hook copies the ending session's transcript, its subagent transcripts and
the changed transcripts of the other sessions in the same Claude Code project folder (a crash
or a closed window skips SessionEnd) into `.brain/runtime.nosync/transcripts/`: local,
gitignored, out of iCloud, files 0600 in folders 0700, every line redacted as the capture log
is (secret patterns, PEM blocks, the company profile's patient patterns). Then it prunes copies
older than `transcripts.retention_days`. Nothing reads the archive automatically.
Spec: projects/brain-system/init-prompt-v0/proposals/item-22-transcripts-spec.md.
"""
from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import observations
from secret_patterns import SECRET_PATTERNS

# Redaction runs about 0.4 MB/s on {{OWNER}}'s Mac when every pattern scans every line (2026-12-05),
# too slow for a SessionEnd budget. A pattern runs only on a line holding a substring every match
# of it must contain; a pattern with no entry here always runs. Same output as observations.redact.
TRIGGERS = {"private-key": ("-----BEGIN",), "aws-access-key": ("AKIA", "ASIA"), "anthropic-key": ("sk-ant-",),
            "sk-style-key": ("sk-",), "github-token": ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
            "slack-token": ("xox",), "google-api-key": ("AIza",), "jwt": ("eyJ",), "url-credentials": ("://",)}
LOWER_TRIGGERS = {"secret-assignment": ("api", "secret", "passw", "token")}

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.jsonl$")
DEFAULT_RETENTION_DAYS = 90
DEFAULT_SWEEP_SECONDS = 8.0
STALE_TMP_S = 3600


def settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    t = cfg.get("transcripts")
    if not isinstance(t, dict):
        t = {}
    enabled = t.get("enabled", True) is True
    days = t.get("retention_days")
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        days = DEFAULT_RETENTION_DAYS
    sweep = t.get("sweep_seconds")
    if isinstance(sweep, bool) or not isinstance(sweep, (int, float)) or not sweep > 0:
        sweep = DEFAULT_SWEEP_SECONDS
    return {"enabled": enabled, "retention_days": days, "sweep_seconds": float(sweep)}


def redact(text: str) -> str:
    """observations.redact(text, NO_LIMIT), skipping patterns that cannot match."""
    if "-----BEGIN" in text:
        text = observations.PEM_BLOCK.sub("[redacted:private-key]", text)
    for name, pat in SECRET_PATTERNS:
        if name in TRIGGERS:
            if not any(t in text for t in TRIGGERS[name]):
                continue
        elif name in LOWER_TRIGGERS:
            low = text.lower()
            if not any(t in low for t in LOWER_TRIGGERS[name]):
                continue
        text = pat.sub(f"[redacted:{name}]", text)
    if observations.patient_patterns is not None:
        text = observations.patient_patterns.redact(text)
    return text


def archive_dir(root: Path) -> Path:
    return root / ".brain" / "runtime.nosync" / "transcripts"


def _private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def eligible(path: Path, root: Path) -> bool:
    """A regular file, never a symlink, with a plain .jsonl name, outside the brain."""
    try:
        if path.is_symlink() or not path.is_file() or not NAME_RE.match(path.name):
            return False
        return not path.resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def subagents(src: Path, root: Path) -> List[Path]:
    stem = src.parent / src.stem
    folder = stem / "subagents"
    try:  # a linked <stem> or subagents folder is never read (spec ruling 4)
        if stem.is_symlink() or folder.is_symlink() or not folder.is_dir():
            return []
        return sorted(p for p in folder.iterdir() if p.suffix == ".jsonl" and eligible(p, root))
    except OSError:
        return []


def copy(src: Path, dest: Path, archive: Path) -> bool:
    """Copy src to dest redacted, unless dest is up to date. True when written."""
    st = src.stat()
    try:
        if dest.stat().st_mtime_ns == st.st_mtime_ns:
            return False
    except FileNotFoundError:
        pass
    folder = archive
    _private_dir(folder)
    for part in dest.parent.relative_to(archive).parts:
        folder = folder / part
        _private_dir(folder)
    fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=folder)  # mode 0600
    try:
        with open(src, "r", encoding="utf-8", errors="replace", newline="") as fin, \
                os.fdopen(fd, "w", encoding="utf-8", newline="") as fout:
            for line in fin:  # the end is kept apart: a PEM match runs to the end of its text
                body = line.rstrip("\r\n")
                fout.write(redact(body) + line[len(body):])
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))
    return True


def _with_subagents(src: Path, root: Path, archive: Path) -> Iterator[Tuple[Path, Path]]:
    yield src, archive / src.name
    for sub in subagents(src, root):
        yield sub, archive / src.stem / "subagents" / sub.name


def siblings(current: Path, root: Path) -> List[Path]:
    """The other eligible transcripts beside the current one, newest first."""
    try:
        found = [p for p in current.parent.iterdir()
                 if p.name != current.name and p.suffix == ".jsonl" and eligible(p, root)]
    except OSError:
        return []

    def mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    return sorted(found, key=mtime, reverse=True)


def archive(root: Path, cfg: Dict[str, Any], transcript_path: Any, started: float) -> int:
    """Copy the current transcript, then siblings within the time budget. Returns failures.
    A failure on the archive folder itself raises (spec ruling 3: internal error)."""
    s = settings(cfg)
    if not s["enabled"] or not isinstance(transcript_path, str) or not transcript_path:
        return 0
    current = Path(transcript_path)
    if not eligible(current, root):
        return 0
    dest_root = archive_dir(root)
    _private_dir(dest_root)
    failures = 0
    oldest = time.time() - s["retention_days"] * 86400 if s["retention_days"] > 0 else None

    def run(src: Path) -> None:
        nonlocal failures
        for a, b in _with_subagents(src, root, dest_root):
            try:
                if oldest is not None and a.stat().st_mtime < oldest:
                    continue  # prune would delete the copy at once (spec ruling 7)
                copy(a, b, dest_root)
            except OSError:
                failures += 1

    run(current)
    for sib in siblings(current, root):
        if time.monotonic() - started >= s["sweep_seconds"]:
            break
        run(sib)
    return failures


def prune(root: Path, cfg: Dict[str, Any]) -> None:
    """Delete copies past retention and stale temp files; with a retention, remove empty
    folders (deepest first, never the archive folder)."""
    folder = archive_dir(root)
    if not folder.is_dir():
        return
    now = time.time()
    days = settings(cfg)["retention_days"]
    for p in sorted(folder.rglob("*"), key=lambda q: len(q.parts), reverse=True):
        try:
            if p.is_symlink() or p.is_file():
                age = now - p.lstat().st_mtime
                stale_tmp = p.name.startswith(".") and p.name.endswith(".tmp") and age > STALE_TMP_S
                if stale_tmp or (days > 0 and age > days * 86400):
                    p.unlink()
            elif days > 0 and p.is_dir() and not any(p.iterdir()):
                p.rmdir()
        except OSError:
            continue
