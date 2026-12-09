"""Native memory of the brain's agents (`memory: project`): `.claude/agent-memory/<agent>/`,
versioned with the brain (migration 0041; ported from personal-brain ob-008).

An agent keeps lessons on its own work there, never data about the owner or
the material it read. `agent-guard.py` calls `guard_decision` before its
policy: a path inside `.claude/agent-memory/` is decided here, any other
path goes on to the policy.

- Read, Glob, Grep -> allowed inside the agent's own directory.
- Write, Edit      -> only `.md` files there; the resulting text is checked
                      first: no secrets, e-mail addresses or phone numbers;
                      a file at most MAX_BYTES, MEMORY.md at most MAX_LINES
                      lines (the runtime loads only that much).
- another agent's directory, an agent without memory, any other tool there
  -> denied.

CLI (read-only): `agent_memory.py lint [--json]` checks every file under
`.claude/agent-memory/` with the same rules, plus directories with no agent
or with an agent whose definition does not set `memory`; exit 1 on errors.
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.dont_write_bytecode = True
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))

from secret_patterns import scan_secrets  # noqa: E402

MEM_REL = ".claude/agent-memory"
AGENTS_REL = ".claude/agents"
MAX_LINES = 200
MAX_BYTES = 25_000
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE_RE = re.compile(r"(?<![\w+])\+\d[\d ()-]{6,}\d\b")  # international form; dates and scores pass
PATH_TOOLS = ("Read", "Write", "Edit", "Glob", "Grep")
MEMORY_FIELD = re.compile(r"^memory:\s*(user|project|local)\s*$", re.M)


def memory_enabled(root: Path, agent: str) -> bool:
    """True when the agent's definition sets `memory:` in its frontmatter."""
    try:
        text = (root / AGENTS_REL / f"{agent}.md").read_text(encoding="utf-8")
    except OSError:
        return False
    parts = text.split("---", 2)
    return len(parts) == 3 and bool(MEMORY_FIELD.search(parts[1]))


def content_problems(text: str) -> list[str]:
    problems = []
    name = scan_secrets(text)
    if name:
        problems.append(f"a secret ({name})")
    if EMAIL_RE.search(text):
        problems.append("an e-mail address")
    if PHONE_RE.search(text):
        problems.append("a phone number")
    return problems


def size_problems(text: str, name: str) -> list[str]:
    out = []
    if len(text.encode("utf-8")) > MAX_BYTES:
        out.append(f"over {MAX_BYTES} bytes")
    if name.lower() == "memory.md" and text.count("\n") + (0 if text.endswith("\n") else 1) > MAX_LINES:
        out.append(f"MEMORY.md over {MAX_LINES} lines (move details to topic files)")
    return out


def _inside(path: Path, base: Path) -> bool:
    """Containment that ignores case, like the default macOS volume."""
    return Path(path.as_posix().lower()).is_relative_to(base.as_posix().lower())


def _resolve(fp: str, root: Path, cwd: str | None) -> Path:
    p = Path(os.path.expanduser(fp))  # an unknown ~user stays as written (rb-176)
    if not p.is_absolute():
        p = Path(cwd or str(root)) / p
    return p.resolve()


def guard_decision(data: dict, root: Path, agent: str) -> tuple[bool, str | None]:
    """(handled, deny reason). handled=False: not a memory path, the caller decides."""
    try:
        return _decide(data, root, agent)
    except Exception as exc:  # fail closed on anything unexpected
        return True, f"agent memory check failed: {exc.__class__.__name__}"


def _decide(data: dict, root: Path, agent: str) -> tuple[bool, str | None]:
    tool = data.get("tool_name")
    ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    key = "file_path" if tool in ("Read", "Write", "Edit") else "path"
    fp = ti.get(key)
    if not isinstance(fp, str) or not fp:
        return False, None
    resolved = _resolve(fp, root, cwd)
    if not _inside(resolved, (root / MEM_REL).resolve()):
        return False, None
    if not memory_enabled(root, agent):
        return True, f"{agent} has no agent memory (its definition sets no `memory:`)"
    own = (root / MEM_REL / agent).resolve()
    if not _inside(resolved, own):
        return True, f"only your own memory directory {MEM_REL}/{agent}/"
    if tool not in PATH_TOOLS:
        return True, f"tool {tool!r} is not available on the memory directory"
    if tool in ("Glob", "Grep"):
        for pat in (ti.get("pattern") if tool == "Glob" else None, ti.get("glob")):
            if pat is not None and (not isinstance(pat, str) or pat.startswith("/") or ".." in pat.split("/")):
                return True, "patterns may not contain '..' or start with '/'"
        return True, None
    if tool == "Read":
        return True, None
    if resolved.suffix.lower() != ".md" or _inside(own, resolved):
        return True, "memory files are .md files"
    if tool == "Write":
        result = ti.get("content")
        if not isinstance(result, str):
            return True, "missing content"
    else:
        old, new = ti.get("old_string"), ti.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str):
            return True, "missing old_string or new_string"
        try:
            current = resolved.read_text(encoding="utf-8")
        except OSError:
            current = ""
        result = current.replace(old, new) if ti.get("replace_all") else current.replace(old, new, 1)
    # the whole resulting text: a secret split across edits is caught too
    problems = content_problems(result) + size_problems(result, resolved.name)
    if problems:
        return True, ("agent memory holds lessons on your own work only; this text contains "
                      + "; ".join(problems))
    return True, None


def lint(root: Path) -> dict:
    errors: list[str] = []
    base = root / MEM_REL
    files = 0
    if base.is_dir():
        for d in sorted(base.iterdir()):
            rel_d = f"{MEM_REL}/{d.name}"
            if not d.is_dir():
                errors.append(f"{rel_d}: not a directory")
                continue
            if not (root / AGENTS_REL / f"{d.name}.md").is_file():
                errors.append(f"{rel_d}: no agent of that name in {AGENTS_REL}/")
            elif not memory_enabled(root, d.name):
                errors.append(f"{rel_d}: the agent's definition sets no `memory:`")
            for f in sorted(p for p in d.rglob("*") if p.is_file()):
                files += 1
                rel = f"{rel_d}/{f.relative_to(d).as_posix()}"
                if f.suffix != ".md":
                    errors.append(f"{rel}: not a .md file")
                    continue
                try:
                    text = f.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    errors.append(f"{rel}: unreadable")
                    continue
                errors += [f"{rel}: {p}" for p in content_problems(text) + size_problems(text, f.name)]
    return {"files": files, "errors": errors}


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "lint":
        print("usage: agent_memory.py lint [--json]", file=sys.stderr)
        return 2
    here = Path(__file__).resolve()
    root = next((p for p in here.parents if (p / "AGENTS.md").is_file()), here.parents[3])
    rep = lint(root)
    if "--json" in argv:
        print(json.dumps(rep, indent=2))
    else:
        print(f"agent memory: {rep['files']} files, {len(rep['errors'])} errors")
        for e in rep["errors"]:
            print(f"ERROR {e}")
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
