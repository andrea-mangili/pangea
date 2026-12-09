#!/usr/bin/env python3
"""Captured observations (migration 0040): status, and done after consolidation.

Usage:
  observations.py status           counts of pending / claimed / done sessions
  observations.py done [--session ID]
      marks this session's claimed observations consolidated (moves them to
      done/); the session id defaults to $CLAUDE_CODE_SESSION_ID.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))

from brain_common import find_root, load_config  # noqa: E402
import observations as obs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["status", "done"])
    ap.add_argument("--session", default=os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    ap.add_argument("--root")
    a = ap.parse_args()
    root = Path(a.root).resolve() if a.root else find_root()
    cfg = load_config(root)
    if a.cmd == "done":
        key = obs.session_key(a.session)
        if key is None:
            print("no session id (pass --session or set CLAUDE_CODE_SESSION_ID)", file=sys.stderr)
            return 2
        print(json.dumps({"done": obs.mark_done(root, cfg, key), "session": key}))
        return 0
    claimed = obs.base(root, cfg, "claimed")
    print(json.dumps({
        "pending": len(list(obs.base(root, cfg, "pending").glob("*.jsonl"))),
        "claimed": {d.name: len(list(d.glob("*.jsonl"))) for d in claimed.iterdir() if d.is_dir()},
        "done": len(list(obs.base(root, cfg, "done").glob("*.jsonl"))),
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
