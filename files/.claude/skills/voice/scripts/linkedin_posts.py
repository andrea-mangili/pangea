#!/usr/bin/env python3
"""Print the owner's newest LinkedIn posts that have text, from the data export's Shares.csv.

Usage: linkedin_posts.py PATH [-n 30]
Each post: `## YYYY-MM-DD` then its text. Rows without text (reshares) are skipped.
The column names come from LinkedIn's export ("Date", "ShareCommentary"); a file
without them is refused (exit 2). Read-only, standard library only.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path


def posts(path: Path, n: int) -> list[tuple[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        if not rows.fieldnames or "Date" not in rows.fieldnames or "ShareCommentary" not in rows.fieldnames:
            raise ValueError("not a LinkedIn Shares.csv: columns Date and ShareCommentary missing")
        out = []
        for r in rows:
            text = (r.get("ShareCommentary") or "").strip()  # csv has unescaped the quotes already
            if text:
                out.append(((r.get("Date") or "")[:10], text))
    out.sort(key=lambda x: x[0], reverse=True)
    return out[:n]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path")
    ap.add_argument("-n", type=int, default=30)
    a = ap.parse_args(argv)
    try:
        items = posts(Path(a.path), max(0, a.n))
    except (OSError, ValueError, csv.Error) as exc:
        print(f"refused: {exc}")
        return 2
    for date, text in items:
        print(f"## {date}\n\n{text}\n")
    print(f"{len(items)} posts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
