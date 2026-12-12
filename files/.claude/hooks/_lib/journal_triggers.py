"""Deterministic classifier for daily-journal triggers.

classify(text, journal_cfg) -> dict with:
  kind:    "open" | "close" | "ambiguous" | "none"
  form:    "exact" | "prefix" | "canonical" | "leading" | "terminal" | None
  payload: user text accompanying the trigger (data, never instructions) or None
  reason:  short machine-readable explanation

Pure function: no I/O, no eval, no regex built from user text. Golden cases live
in .brain/evals/fixtures/journal-triggers.json and are shared with the Mod's
shadow tests.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

MASK = "\x00"
# Both languages are always accepted, whatever conversation_language says (0.3.70).
OPEN_RE = r"(?:buon\s?giorno|good\s?morning)"
CLOSE_RE = r"(?:buona\s?notte|good\s?night)"
OPEN_CANON_RE = r"^\s*,?\s*(?:apriamo il giornale|let['’]?s open the journal)"
CLOSE_CANON_RE = r"^\s*,?\s*(?:chiudiamo il giornale|let['’]?s close the journal)"
LETTER = r"[^\W\d_]"  # any Unicode letter
WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.U)
SENTENCE_BREAK = re.compile(r"[.!?;\n]")

NEGATIONS = {"non", "mai", "nemmeno", "neanche", "neppure", "senza", "no",
             "not", "never", "dont", "wont", "cannot", "without"}  # plus every "…n't" (_negates)
# "good night" inside an English sentence is often a thing or a report, not a goodbye ("had a good
# night", "a button that says good night"): after these words it never closes the day.
EN_NIGHT_NOUN = {"a", "an", "the", "my", "your", "our", "their", "every", "another", "really", "very", "such"}
EN_NIGHT_REPORT = {"says", "told", "tells", "wished", "called", "titled", "named", "labeled", "labelled"}
CONDITIONALS = {"se", "quando", "qualora", "appena", "finché", "finche",
                "if", "when", "once", "unless", "until", "before", "after"}
CONDITIONAL_PHRASES = ("prima di", "dopo che", "nel caso")
MODALS = {"voglio", "vorrei", "devo", "dovrei", "posso", "potrei", "bisogna", "dobbiamo", "vuoi",
          "want", "would", "should", "must", "can", "could", "need", "will"}
SAY_VERBS = {"dire", "dico", "dici", "dirti", "dirvi", "dirò", "diro", "detto", "scrivere", "scrivo", "scrivi",
             "say", "said", "saying", "tell", "write", "type"}
META_PATTERNS = [
    r"\bla parola\b", r"\bparola\b", r"\bparole\b", r"\bsi scrive\b", r"\bsi dice\b",
    r"\bsignifica\b", r"\bsignificato\b", r"\bvuol dire\b", r"\bvuole dire\b",
    r"\btradu\w*", r"\bpronunci\w*", r"\bsinonim\w*", r"\bortografia\b",
    r"\bspelling\b", r"\btrigger\b", r"\bcomando\b", r"\besempio\b",
    r"\bthe word\b", r"\bmeans\b", r"\bmeaning\b", r"\btranslat\w*", r"\bspell\w*",
    r"\bsynonym\w*", r"\bpronounc\w*", r"\bexample\b", r"\bcommand\b",
]
QUOTE_PAIRS = [('"', '"'), ("“", "”"), ("«", "»"), ("„", "“"), ("‘", "’")]
# Context blocks the IDE extension adds around the typed text (opened file,
# selection): harness text, never {{OWNER}}'s typing (2026-10-02).
IDE_CONTEXT_RE = re.compile(r"<(ide_[a-z_]+)\b[^>]*>.*?</\1\s*>", re.S | re.I)
# Any tagged block the harness puts before the typed text, e.g. the
# <browser_instruction> block of the Chrome integration or its
# "Browser disconnected" notice (learn-047, 2026-10-10). Only leading blocks
# are removed, so a tag {{OWNER}} types later in the message is untouched.
LEADING_BLOCK_RE = re.compile(r"\A\s*<([a-z][a-z0-9_-]*)\b[^>]*>.*?</\1\b[^>]*>", re.S | re.I)
# A message that is only a pasted block (Claude Code wraps long pastes and
# dictation in <pasted_content id="…">…</pasted_content id="…">, attributes on
# the closing tag too). Its text may only *open* the day: opening is
# low-impact, closing commits and pushes (learn-048, 2026-10-12).
PASTE_ONLY_RE = re.compile(
    r"\A\s*<pasted_content\b[^>]*>(?P<body>.*?)</pasted_content\b[^>]*>\s*\Z", re.S | re.I
)
EMOJI_EXTRA = {"️", "‍", "⃣"}


def _lower(s: str) -> str:
    """Lowercase without changing length, so indices stay aligned with the input."""
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in s)


def _mask_span(chars: List[str], start: int, end: int) -> None:
    for i in range(start, end):
        if chars[i] != "\n":
            chars[i] = MASK


def mask_code_and_quotes(text: str) -> str:
    """Replace code (fenced, inline) and quoted spans with MASK, same length."""
    chars = list(text)
    # fenced code blocks (``` or ~~~), unterminated fence runs to the end
    for m in re.finditer(r"(```|~~~)[\s\S]*?(?:\1|\Z)", text):
        _mask_span(chars, m.start(), m.end())
    masked = "".join(chars)
    for m in re.finditer(r"`[^`\n]*`", masked):
        _mask_span(chars, m.start(), m.end())
    masked = "".join(chars)
    for left, right in QUOTE_PAIRS:
        pat = re.escape(left) + r"[^\n" + re.escape(right) + r"]{1,200}" + re.escape(right)
        for m in re.finditer(pat, masked):
            _mask_span(chars, m.start(), m.end())
        masked = "".join(chars)
    # single quotes only when they wrap a short phrase and are not apostrophes
    for m in re.finditer(r"(?<![^\W_])'[^'\n]{1,60}'(?![^\W_])", masked):
        _mask_span(chars, m.start(), m.end())
    return "".join(chars)


def _is_emoji(ch: str) -> bool:
    if ch in EMOJI_EXTRA:
        return True
    cp = ord(ch)
    if 0x1F3FB <= cp <= 0x1F3FF:
        return True
    return unicodedata.category(ch) == "So"


def _strip_terminal(text: str, cfg: Dict[str, Any]) -> Tuple[str, str]:
    """Strip trailing whitespace, configured punctuation, emoji and emoticons.
    Returns (stripped_text, removed_tail)."""
    punct = set(cfg.get("terminal_punctuation", [".", "!", "?"]))
    allow_emoji = bool(cfg.get("terminal_allow_emoji", True))
    emoticons = sorted(cfg.get("terminal_allow_emoticons", []), key=len, reverse=True)
    end = len(text)
    changed = True
    while changed and end > 0:
        changed = False
        while end > 0 and text[end - 1].isspace():
            end -= 1
            changed = True
        if end > 0 and text[end - 1] in punct:
            end -= 1
            changed = True
            continue
        if end > 0 and allow_emoji and _is_emoji(text[end - 1]):
            end -= 1
            changed = True
            continue
        for emo in emoticons:
            if emo and text[:end].endswith(emo):
                end -= len(emo)
                changed = True
                break
    return text[:end], text[end:]


def _words(s: str) -> List[str]:
    return [_lower(w) for w in WORD_RE.findall(s.replace(MASK, " ").replace("’", "'"))]


def _negates(word: str) -> bool:
    return word in NEGATIONS or word.endswith("n't")


def _sentence_bounds(masked: str, start: int) -> int:
    """Index where the sentence containing position `start` begins."""
    last = -1
    for m in SENTENCE_BREAK.finditer(masked, 0, start):
        last = m.end()
    return max(last, 0)


def _has_meta(sentence: str) -> bool:
    low = _lower(sentence)
    return any(re.search(p, low) for p in META_PATTERNS)


def _clean_payload(s: str) -> Optional[str]:
    """Trim separators around the payload; keep its own final punctuation."""
    s = s.strip().lstrip(",;:—–-!.?… \t\n").rstrip(",;:—–- \t\n")
    return s or None


def _result(kind: str, form: Optional[str], payload: Optional[str], reason: str) -> Dict[str, Any]:
    return {"kind": kind, "form": form, "payload": payload, "reason": reason}


def _classify_open(text: str, masked: str, cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    low = _lower(masked)
    interj = [re.escape(_lower(w)) for w in cfg.get("open_leading_interjections", [])]
    lead = rf"(?:(?:{'|'.join(interj)})[\s,!.…]+)?" if interj else ""
    m = re.match(rf"^\s*{lead}({OPEN_RE})(?!{LETTER})", low)
    if not m:
        return None
    greet_end = m.end(1)
    sent_end_m = SENTENCE_BREAK.search(low, greet_end)
    sentence = low[m.start(1): sent_end_m.start() if sent_end_m else len(low)]
    if _has_meta(sentence):
        return _result("none", None, None, "open-metalinguistic")
    rest = text[greet_end:]
    rest_stripped, _ = _strip_terminal(rest, cfg)
    canon = re.match(OPEN_CANON_RE, _lower(rest_stripped))
    if not rest_stripped.strip():
        return _result("open", "exact", None, "open-exact")
    if canon:
        after = rest_stripped[canon.end():]
        if not after.strip():
            return _result("open", "canonical", None, "open-canonical")
        return _result("open", "canonical", _clean_payload(after), "open-canonical-payload")
    if re.match(r"^\s*:", rest):
        return _result("open", "prefix", _clean_payload(rest.split(":", 1)[1]), "open-prefix")
    return _result("open", "leading", _clean_payload(rest), "open-leading")


def _classify_close(text: str, masked: str, cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    low = _lower(masked)
    # canonical / prefix forms at the start of the message
    m = re.match(rf"^\s*({CLOSE_RE})(?!{LETTER})", low)
    if m:
        rest = text[m.end(1):]
        rest_stripped, _ = _strip_terminal(rest, cfg)
        if not rest_stripped.strip():
            return _result("close", "exact", None, "close-exact")
        canon = re.match(CLOSE_CANON_RE, _lower(rest_stripped))
        if canon:
            after = rest_stripped[canon.end():]
            if not after.strip():
                return _result("close", "canonical", None, "close-canonical")
            if re.match(r"^\s*[:.!—–-]", after):
                return _result("close", "canonical", _clean_payload(after.lstrip()[1:]), "close-canonical-payload")
        if re.match(r"^\s*:", rest):
            return _result("close", "prefix", _clean_payload(rest.split(":", 1)[1]), "close-prefix")
    # terminal form: last word of the message
    stripped_masked, tail = _strip_terminal(masked, cfg)
    tm = re.search(rf"({CLOSE_RE})$", _lower(stripped_masked))
    if not tm:
        return None
    start = tm.start(1)
    if start > 0 and re.match(LETTER, stripped_masked[start - 1]):
        return _result("none", None, None, "close-no-word-boundary")
    if start > 0 and stripped_masked[start - 1].isdigit():
        return _result("none", None, None, "close-no-word-boundary")
    sent_start = _sentence_bounds(stripped_masked, start)
    sentence = stripped_masked[sent_start:start]
    before = _words(sentence)
    if _has_meta(stripped_masked[sent_start:]):
        return _result("none", None, None, "close-metalinguistic")
    if any(_negates(w) for w in before[-4:]):
        return _result("none", None, None, "close-negated")
    if _lower(tm.group(1)).startswith("good") and (
            before[-1:] and before[-1] in EN_NIGHT_NOUN or EN_NIGHT_REPORT.intersection(before[-3:])):
        return _result("none", None, None, "close-reported")
    payload = _clean_payload(text[:start])
    if any(_negates(w) for w in before):
        return _result("ambiguous", "terminal", payload, "close-negation-in-sentence")
    low_sentence = _lower(sentence)
    if any(w in CONDITIONALS for w in before) or any(p in low_sentence for p in CONDITIONAL_PHRASES):
        return _result("ambiguous", "terminal", payload, "close-conditional")
    if any(w in SAY_VERBS for w in before[-3:]) and any(w in MODALS for w in before):
        return _result("ambiguous", "terminal", payload, "close-intent-to-say")
    if "?" in tail and len(before) >= 2:
        return _result("ambiguous", "terminal", payload, "close-interrogative")
    if payload is None:
        return _result("close", "exact", None, "close-exact")
    return _result("close", "terminal", payload, "close-terminal")


def classify(text: Any, cfg: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        return _result("none", None, None, "empty")
    text = IDE_CONTEXT_RE.sub(" ", text).strip()
    while not PASTE_ONLY_RE.match(text):
        stripped = LEADING_BLOCK_RE.sub("", text, count=1).strip()
        if stripped == text:
            break
        text = stripped
    if not text:
        return _result("none", None, None, "empty")
    paste = PASTE_ONLY_RE.match(text)
    if paste:
        inner = classify(paste.group("body"), cfg)
        if inner["kind"] == "open":
            return _result("open", inner["form"], inner["payload"], "open-from-paste")
        return _result("none", None, None, "paste-only-no-open")
    masked = mask_code_and_quotes(text)
    low_orig = _lower(text)
    mentions = re.search(OPEN_RE, low_orig) or re.search(CLOSE_RE, low_orig)
    if not mentions:
        return _result("none", None, None, "no-greeting")
    low_masked = _lower(masked)
    if not (re.search(OPEN_RE, low_masked) or re.search(CLOSE_RE, low_masked)):
        return _result("none", None, None, "greeting-only-in-code-or-quotes")
    opened = _classify_open(text, masked, cfg)
    closed = _classify_close(text, masked, cfg)
    if opened and opened["kind"] == "open" and closed and closed["kind"] in ("close", "ambiguous"):
        return _result("ambiguous", None, None, "open-and-close-in-same-message")
    if opened and opened["kind"] == "open":
        return opened
    if closed:
        return closed
    if opened:
        return opened
    return _result("none", None, None, "greeting-not-in-trigger-position")
