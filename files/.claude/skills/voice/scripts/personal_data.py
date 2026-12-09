#!/usr/bin/env python3
"""Flag personal data in a voice file: an email, a phone number, a link or an @handle.

Usage: personal_data.py FILE
Prints `FILE:LINE  kind  text` per hit; exit 1 when any, 0 when clean, 2 when the
file cannot be read. It cannot see a person's name: the skill reads every excerpt
once more. The front matter is skipped. Read-only, standard library only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")  # an ISO date is not a phone
PATTERNS = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")),
    # a scheme, www., a common TLD, or any host with a path (bit.ly/x, lnkd.in/x: shorteners)
    ("link", re.compile(r"\b(https?://|www\.)\S+"
                        r"|\b[\w-]+\.(com|it|org|net|io|ai|eu|dev|me|co|de|uk|fr|es|ch|app|ly|in|info|xyz)\b"
                        r"|\b[\w-]+(\.[\w-]+)*\.[a-z]{2,}/\S+", re.I)),
    ("phone", re.compile(r"(?<![\w-])\+?\d[\d ()./-]{7,}\d(?![\w-])")),
    ("handle", re.compile(r"(?<![\w.])@[A-Za-z_][\w.]{1,}")),
]


def scan(text: str) -> list[tuple[int, str, str]]:
    lines = text.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start = i + 1
                break
    hits = []
    for n, line in enumerate(lines[start:], start + 1):
        for kind, rx in PATTERNS:
            if kind == "handle" and PATTERNS[0][1].search(line):
                continue  # the email already names it
            probe = DATE_RE.sub(" ", line) if kind == "phone" else line
            m = rx.search(probe)
            if m and (kind != "phone" or sum(c.isdigit() for c in m.group(0)) >= 9):
                hits.append((n, kind, line.strip()))
    return hits


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__.splitlines()[2])
        return 2
    p = Path(args[0])
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"cannot read {p}: {exc.__class__.__name__}")
        return 2
    hits = scan(text)
    for n, kind, line in hits:
        print(f"{p}:{n}  {kind}  {line}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
