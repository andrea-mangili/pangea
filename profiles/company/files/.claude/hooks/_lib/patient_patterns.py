"""Patient-identifier patterns for the patient-data guard (company profile).

Deterministic and deliberately narrow: it detects Italian tax codes (codice
fiscale, including omocodia substitutions) whose check character is valid, so
random uppercase strings rarely match. It does NOT detect names, dates of birth,
addresses, sample or lab IDs, or free-text clinical details. It is one layer of
the "patient data never enters" rule, not a de-identification tool.
"""
from __future__ import annotations

import re
from typing import Any, List

_DIG = "0-9LMNPQRSTUV"  # omocodia replaces digits with these letters
CF_RE = re.compile(
    rf"(?<![A-Za-z0-9])([A-Za-z]{{6}}[{_DIG}]{{2}}[ABCDEHLMPRSTabcdehlmprst][{_DIG}]{{2}}"
    rf"[A-Za-z][{_DIG}]{{3}}[A-Za-z])(?![A-Za-z0-9])"
)
_ODD = {
    "0": 1, "1": 0, "2": 5, "3": 7, "4": 9, "5": 13, "6": 15, "7": 17, "8": 19, "9": 21,
    "A": 1, "B": 0, "C": 5, "D": 7, "E": 9, "F": 13, "G": 15, "H": 17, "I": 19, "J": 21,
    "K": 2, "L": 4, "M": 18, "N": 20, "O": 11, "P": 3, "Q": 6, "R": 8, "S": 12, "T": 14,
    "U": 16, "V": 10, "W": 22, "X": 25, "Y": 24, "Z": 23,
}
REDACTION = "[CF-OSCURATO]"


def _even(c: str) -> int:
    return int(c) if c.isdigit() else ord(c) - ord("A")


def cf_check_char(first15: str) -> str:
    s = first15.upper()
    total = sum(_ODD[c] if i % 2 == 0 else _even(c) for i, c in enumerate(s))
    return chr(ord("A") + total % 26)


def is_valid_cf(code: str) -> bool:
    code = code.upper()
    return len(code) == 16 and bool(CF_RE.fullmatch(code)) and cf_check_char(code[:15]) == code[15]


def find_cfs(text: Any) -> List[str]:
    """Valid tax codes in text (never logged or printed by callers)."""
    if not isinstance(text, str) or not text:
        return []
    return [m.group(1) for m in CF_RE.finditer(text) if is_valid_cf(m.group(1))]


def redact(text: str) -> str:
    return CF_RE.sub(lambda m: REDACTION if is_valid_cf(m.group(1)) else m.group(0), text)


def redact_obj(obj: Any) -> Any:
    """Redact every string inside a JSON-like value, keeping its shape."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    return obj


def strings_in(obj: Any) -> List[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, list):
        return [s for x in obj for s in strings_in(x)]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in strings_in(v)]
    return []
