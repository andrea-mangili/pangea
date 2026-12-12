"""Turn-scoped approval grants for governed writes (KR1, migration 0006).

A grant is created only by the approval-grant UserPromptSubmit hook from a
prompt {{OWNER}} typed, lives in the local runtime, is bound to one session and
lasts until the next prompt of that session (or `ttl_minutes`). The write guard
turns its governance `ask` decisions into `deny` unless a valid grant covers the
class. Grants never widen Claude Code permissions: without a grant the guard
denies; with one it simply stays silent (normal permission flow).
Pure functions plus small file helpers; stdlib only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from brain_common import BrainError, atomic_write, iso, runtime_dir, sha256_text

GRANT_SCHEMA_VERSION = 1
ALL_CLASSES = ("protection", "governance", "memory", "wiki", "journal", "log", "git", "delete", "reopen", "history")
# Gated whatever the config lists (migration 0054): force push, history rewrite and ref
# deletion cannot be undone with `git revert`. Off only with approvals.history_gate: false.
ALWAYS_GATED = ("history",)
DEFAULTS: Dict[str, Any] = {
    "mode": "deny-unless-approved",  # or "ask" (pre-0006 behavior, rollback switch)
    # Classes that need a grant in deny-unless-approved mode; the others pass
    # (logged as "ungated"). Migration 0009; default fails closed on all classes.
    "gated_classes": list(ALL_CLASSES),
    "ttl_minutes": 240,
    "words": ["approvo", "approvato", "approvata", "approvati", "approviamo", "procedi",
              "procediamo", "confermo", "confermato", "confermata", "applica", "applicalo",
              "vai pure", "fallo pure", "via libera", "hai il via", "il mio via", "il mio ok", "prosegui", "parti con",
              "parti pure", "vai avanti", "committa", "fai il commit", "fai commit",
              # English (0.3.70): both sets are always accepted
              "approve", "approved", "i approve", "go ahead", "proceed", "confirm", "confirmed",
              "apply it", "do it", "commit it", "green light", "you have my go"],
    "short_words": ["ok", "okay", "sì", "si", "via", "vai", "va bene", "perfetto", "certo",
                    "yes", "sure", "go", "fine"],
    "short_max_words": 4,
    # Classes a short word alone never grants: they need a full word (learn-016 c).
    "strong_only_classes": ["delete", "protection", "history"],
    "close_grant_classes": ["git"],
}
PASTED_RE = re.compile(r"<pasted_content\b.*?(?:</pasted_content\b[^>]*>|\Z)", re.S | re.I)
FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.S)
QUOTE_LINE_RE = re.compile(r"^\s*>.*$", re.M)
QUOTED_TEXT_RE = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”")  # learn-055: inline quotes are not typed approval
NEGATION_RE = re.compile(r"\b(non|no|mai|nessun[oa]?|niente|aspetta|stop|fermati|annulla|"
                         r"not|never|\w+n't|dont|cannot|without|wait|cancel|hold\s+on)\b", re.I)
ITEM_PREFIX_RE = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s*")
NEGATED_VERB_RE = re.compile(r"\b(non|no|mai|not|\w+n't|dont|cannot|never|without)(?![\w'])\W+(?:[\w']+\W+){0,2}"
                             r"(proced|approv|conferm|applic|proceed|confirm|apply|applied)", re.I)
# English approval words are also everyday words ("the confirm button", "why did you do it?"), so
# unlike the Italian ones they count only as an instruction: at the start of the clause or after one
# of these words, in a clause that is no question and holds no word of ENGLISH_BLOCKERS before them.
ENGLISH_WORDS = frozenset(("approve", "approved", "i approve", "go ahead", "proceed", "confirm", "confirmed",
                           "apply it", "do it", "commit it", "green light", "you have my go",
                           "yes", "sure", "go", "fine"))
ENGLISH_LEADS = frozenset("""i we you can may please ok okay yes yep sure fine good great perfect thanks now then
and so just also hereby do let's lets it's that's all looks sounds sì si""".split())
ENGLISH_BLOCKERS = frozenset("""why how what who which whether if when before until unless should would could did
does""".split())
ENGLISH_NOUNS_AFTER = frozenset("button buttons dialog label prompt step message word page screen".split())
# "fine" is also Italian ("fine giornata", "fine sessione"): it counts only alone or before one of these.
FINE_AFTER = frozenset("by with thanks thank then for go".split())
# A request to the agent, not an approval: "can you do it", "will you confirm", "please confirm the backup".
REQUEST_BEFORE = (("can", "you"), ("will", "you"), ("you",))
# Idioms where a short word is not an answer ("e così via", "via mail"): removed
# before the short-word match (learn-016 follow-up).
IDIOM_RE = re.compile(r"\b(?:e\s+)?cos[iì]\s+via\b|\bvia\s+(?:dicendo|mail|e-?mail|email|ssh|web|posta|chat|"
                      r"telefono|git|api)\b", re.I)
# A background-task notification or a message from another Claude session reaches
# UserPromptSubmit like a prompt, but its text is harness, subagent or peer output,
# never {{OWNER}}'s typing (learn-018, learn-031, learn-052).
NOTIFICATION_RE = re.compile(r"<task-notification\b|\[SYSTEM NOTIFICATION\b|<cross-session-message\b", re.I)
# Lines of pasted command output (unittest, tracebacks, git, lint reports). A
# prompt with two or more is terminal output: its "OK" is a test result, not an
# answer, so short words do not count there (learn-033). Full words still do.
OUTPUT_LINE_RE = re.compile(
    r"^(?:Ran \d+ tests? in |OK(?: \(.*\))?$|FAILED \(|Traceback \(most recent call last\)|"
    r"\s+File \".*\", line \d+|\[[\w./-]+ [0-9a-f]{7,40}\] |warning: |error: |fatal: |"
    r"examined: |result: \d+ error|On branch |Changes not staged|Changes to be committed|"
    r"Untracked files:|\s+modified: |(?:[ MADRCU][MADRCU]|[MADRCU] |\?\?) \S*[./])", re.M)
OUTPUT_MIN_LINES = 2


def settings(cfg: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(DEFAULTS)
    out.update(cfg.get("approvals") or {})
    if out.get("history_gate", True) is not False:
        out["gated_classes"] = list(out["gated_classes"]) + [c for c in ALWAYS_GATED if c not in out["gated_classes"]]
    return out


def _clean(prompt: str) -> str:
    """Drop pasted blocks, fenced code, quoted lines and quoted text: approval must be typed."""
    text = PASTED_RE.sub(" ", prompt or "")
    text = FENCE_RE.sub(" ", text)
    text = QUOTE_LINE_RE.sub(" ", text)
    return QUOTED_TEXT_RE.sub(" ", text).replace("’", "'")  # a typed curly apostrophe: don’t = don't


def looks_like_command_output(text: str) -> bool:
    """True when the (cleaned) prompt holds two or more command-output lines."""
    return len(OUTPUT_LINE_RE.findall(text)) >= OUTPUT_MIN_LINES


def is_task_notification(prompt: str) -> bool:
    """True when the prompt is a task notification or a cross-session message (outside pasted text)."""
    return bool(NOTIFICATION_RE.search(_clean(prompt)))


def _segments(text: str) -> List[Tuple[str, str]]:
    """(clause, what ends it) per clause; a mark glued to the next word ("confirm.py") ends in "x"."""
    parts: List[Tuple[str, str]] = []
    for line in text.splitlines():
        line = ITEM_PREFIX_RE.sub("", line)
        for m in re.finditer(r"([^,;.!?:]+)([,;.!?:]*)", line):
            if m.group(1).strip():
                glued = m.group(2) == "." and re.match(r"\w", line[m.end():])
                parts.append((m.group(1).strip(), m.group(2) + ("x" if glued else "")))
    return parts


def _english_instruction(low: str, m: "re.Match[str]", end: str) -> bool:
    """True when the English word found at `m` in the clause `low` reads as the owner's instruction."""
    if "?" in end or (end.endswith("x") and m.end() == len(low)):
        return False
    if low[max(m.start() - 1, 0):m.start()] in ("'", "`") or low[m.end():m.end() + 1] in ("'", "`"):
        return False  # quoted word or inline code
    before = re.findall(r"[\w'`]+", low[:m.start()])
    after = re.findall(r"[\w']+", low[m.end():])
    if after and after[0] in ENGLISH_NOUNS_AFTER:
        return False
    word = m.group(0)
    if word == "fine" and after and after[0] not in FINE_AFTER:
        return False
    if any(tuple(before[-len(t):]) == t for t in REQUEST_BEFORE) or (word == "confirm" and before[-1:] == ["please"]):
        return False
    return not before or (before[-1] in ENGLISH_LEADS and not ENGLISH_BLOCKERS.intersection(before))


def _has_phrase(segment: str, phrases: Iterable[str], end: str = "") -> Optional[str]:
    low = segment.lower()
    for ph in phrases:
        for m in re.finditer(r"(?<![\w])" + re.escape(ph.lower()) + r"(?![\w])", low):
            if ph.lower() not in ENGLISH_WORDS or _english_instruction(low, m, end):
                return ph
    return None


def classify_approval(prompt: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Return {"approved": bool, "strong": bool, "match": str|None, "reason": str}.

    A segment (line item or clause) approves when it contains a strong approval
    word, or when it is short (<= short_max_words words) and contains a short
    word, and it holds no negation. Any negated approval segment vetoes the
    whole prompt (conservative). `strong` is true when a full word matched.
    In pasted command output short words never count (learn-033)."""
    s = settings(cfg)
    matched = None
    strong_seen = False
    cleaned = _clean(prompt)
    if NOTIFICATION_RE.search(cleaned):
        return {"approved": False, "strong": False, "match": None, "reason": "task notification"}
    if NEGATED_VERB_RE.search(cleaned):
        return {"approved": False, "strong": False, "match": None, "reason": "negated approval verb"}
    output = looks_like_command_output(cleaned)
    for seg, end in _segments(cleaned):
        strong = _has_phrase(seg, s["words"], end)
        weak = None
        if not strong and not output and len(seg.split()) <= int(s["short_max_words"]):
            weak = _has_phrase(IDIOM_RE.sub(" ", seg).strip(), s["short_words"], end)
        hit = strong or weak
        if not hit:
            continue
        if NEGATION_RE.search(seg):
            return {"approved": False, "strong": False, "match": hit, "reason": "negated approval"}
        if strong and not strong_seen:
            matched, strong_seen = strong, True
        matched = matched or hit
    if matched:
        return {"approved": True, "strong": strong_seen, "match": matched, "reason": "approval phrase"}
    return {"approved": False, "strong": False, "match": None, "reason": "no approval phrase"}


def grant_classes(res: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    """Classes an approved prompt grants: all, minus strong_only_classes for short words only."""
    if res.get("strong"):
        return list(ALL_CLASSES)
    excluded = set(settings(cfg)["strong_only_classes"])
    return [c for c in ALL_CLASSES if c not in excluded]


# ---------------------------------------------------------------------------
# Grant files
# ---------------------------------------------------------------------------

def _session_key(session_id: str) -> str:
    return hashlib.sha256(("grant|" + (session_id or "unknown-session")).encode("utf-8")).hexdigest()[:32]


def _checksum(g: Dict[str, Any]) -> str:
    core = {k: g.get(k) for k in ("schema_version", "origin", "session_key", "created_at",
                                  "expires_at", "classes", "source")}
    return sha256_text(json.dumps(core, sort_keys=True, ensure_ascii=False))


def grant_path(root: Path, cfg: Dict[str, Any], session_id: str) -> Path:
    return runtime_dir(root, cfg, "grants") / f"{_session_key(session_id)}.json"


def clear_grant(root: Path, cfg: Dict[str, Any], session_id: str) -> bool:
    p = grant_path(root, cfg, session_id)
    try:
        p.unlink()
        return True
    except FileNotFoundError:
        return False


def write_grant(root: Path, cfg: Dict[str, Any], session_id: str, classes: Iterable[str],
                now: dt.datetime, source: str) -> Dict[str, Any]:
    s = settings(cfg)
    cls = sorted(set(c for c in classes if c in ALL_CLASSES))
    if not cls:
        raise BrainError("grant without valid classes")
    g: Dict[str, Any] = {
        "schema_version": GRANT_SCHEMA_VERSION,
        "origin": "approval-grant",
        "session_key": _session_key(session_id),
        "created_at": iso(now),
        "expires_at": iso(now + dt.timedelta(minutes=float(s["ttl_minutes"]))),
        "classes": cls,
        "source": source,
    }
    g["checksum"] = _checksum(g)
    p = grant_path(root, cfg, session_id)
    atomic_write(p, json.dumps(g, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    return g


def valid_grant(root: Path, cfg: Dict[str, Any], session_id: str, cls: str,
                now: dt.datetime) -> Optional[Dict[str, Any]]:
    """The session's grant if it is well-formed, untampered, current and covers cls."""
    try:
        p = grant_path(root, cfg, session_id)
        if not p.exists() or p.is_symlink() or not stat.S_ISREG(os.lstat(p).st_mode):
            return None
        g = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, BrainError):
        return None
    if not isinstance(g, dict) or g.get("checksum") != _checksum(g):
        return None
    if g.get("schema_version") != GRANT_SCHEMA_VERSION or g.get("origin") != "approval-grant":
        return None
    if g.get("session_key") != _session_key(session_id):
        return None
    try:
        created = dt.datetime.fromisoformat(g["created_at"])
        expires = dt.datetime.fromisoformat(g["expires_at"])
    except (KeyError, TypeError, ValueError):
        return None
    if created.tzinfo is None or expires.tzinfo is None:
        return None
    if now < created - dt.timedelta(minutes=5) or now > expires:
        return None
    if cls not in (g.get("classes") or []):
        return None
    return g


def log_use(root: Path, cfg: Dict[str, Any], session_id: str, cls: str, target: str,
            decision: str, now: dt.datetime) -> None:
    """Append a minimal record (no content) of a gated decision."""
    try:
        d = runtime_dir(root, cfg, "guard")
        line = json.dumps({"at": iso(now), "session_key": _session_key(session_id)[:12],
                           "class": cls, "target": target[:200], "decision": decision},
                          ensure_ascii=False)
        with open(d / "approvals.jsonl", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        os.chmod(d / "approvals.jsonl", 0o600)
    except OSError:
        pass
