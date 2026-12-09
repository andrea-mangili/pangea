#!/usr/bin/env python3
"""Attach a brain folder to this computer: the local state a fresh `git clone` lacks.

Usage (in Terminal, not from a Claude Code session: its sandbox protects
.claude/settings.local.json):

    python3 .claude/skills/brain-lint/scripts/attach_machine.py [--root DIR]

Writes only local, untracked state, the same as install.py does:
  - `.claude/settings.local.json`: `autoMemoryDirectory` set to this folder's
    `memory/auto/` (other keys kept; a path left by a moved or copied brain is
    replaced; an empty placeholder file is filled; broken JSON is left alone);
  - `memory/auto/`;
  - `.brain/runtime.nosync/` (0700), left empty: the first session fills it.
Idempotent. Never touches a tracked file, commits or runs tests; run doctor.py
afterwards. Prints one JSON line; exit 0 when attached, 2 when it cannot.
Plan 0.3.64 item 5 (a brain cloned on a second computer); was the company
profile's .brain/tools/attach_machine.py.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[4]
LOCAL = ".claude/settings.local.json"
RUNTIME = ".brain/runtime.nosync"
DOCTOR = "python3 .claude/skills/brain-lint/scripts/doctor.py"


class AttachError(Exception):
    pass


def attach(root: Path) -> list[str]:
    """Write this computer's local state for the brain at root; return what changed."""
    root = root.resolve()
    changed: list[str] = []
    local = root / LOCAL
    cfg: dict = {}
    text = ""
    if local.is_symlink() or (local.exists() and not local.is_file()):
        # A Linux sandbox leaves device nodes at protected paths (plan 16c): writing there loses the settings.
        raise AttachError(f"{LOCAL} is not a regular file (a link or a sandbox placeholder); "
                          "remove it by hand, then run this again")
    if local.exists():
        text = local.read_text(encoding="utf-8")
        if text.strip():
            try:
                cfg = json.loads(text)
            except ValueError:
                raise AttachError(f"{LOCAL} is not valid JSON; fix it by hand, then run this again") from None
            if not isinstance(cfg, dict):
                raise AttachError(f"{LOCAL} is not a JSON object; fix it by hand, then run this again")
    want = str(root / "memory/auto")
    for rel, mode in (("memory/auto", None), (RUNTIME, 0o700)):
        d = root / rel
        if not d.is_dir():
            d.mkdir(parents=True, exist_ok=True)
            changed.append(f"created {rel}/")
        if mode is not None:
            d.chmod(mode)
    if cfg.get("autoMemoryDirectory") != want or not text.strip():
        old = cfg.get("autoMemoryDirectory")
        cfg["autoMemoryDirectory"] = want
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        changed.append(f"{LOCAL}: autoMemoryDirectory " + (f"was {old}" if old else "set"))
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if not ((root / "AGENTS.md").is_file() and (root / ".brain/config.md").is_file()):
        print(json.dumps({"ok": False, "error": f"{root} is not a brain (no AGENTS.md and .brain/config.md)"}))
        return 2
    try:
        changed = attach(root)
    except (AttachError, OSError) as exc:
        print(json.dumps({"ok": False, "root": str(root), "error": str(exc)}))
        return 2
    print(json.dumps({"ok": True, "root": str(root), "changed": changed,
                      "next": f"{DOCTOR}, then open Claude Code in this folder"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
