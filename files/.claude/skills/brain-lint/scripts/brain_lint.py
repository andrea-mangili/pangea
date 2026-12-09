#!/usr/bin/env python3
"""Structural lint for the whole brain kernel (read-only).

Usage: brain_lint.py [--root PATH] [--json] [--bootstrap] [--pre-push] [--today YYYY-MM-DD]

Runs structure, configuration, settings, skills, journal, secrets, iCloud and
separation checks, then wiki_lint and memory_lint. --bootstrap adds the
empty-kernel checks (raw/ holds only .gitkeep, no wiki pages, no memories).
--pre-push adds `git fsck` (scope § 19: run before every push).
Exit 1 if any error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3] / "hooks" / "_lib"))
sys.path.insert(0, str(HERE.parents[2] / "llm-wiki" / "scripts"))
sys.path.insert(0, str(HERE.parents[2] / "brain-memory" / "scripts"))

from brain_common import BrainError, find_root, get_tz, load_config, parse_frontmatter  # noqa: E402
from secret_patterns import SECRET_FILE_RE, scan_secrets  # noqa: E402
import agent_memory  # noqa: E402
from brain_move import folder_findings  # noqa: E402  (schema § Folder hierarchy, migration 0042)
import brain_index  # noqa: E402  (root index.md, Pangea item 29 G1)
import acceptance_lock  # noqa: E402  (migration 0075)
import drift_lint  # noqa: E402  (migration 0062)
import memory_lint  # noqa: E402
import wiki_lint  # noqa: E402

REQUIRED_FILES = [
    "AGENTS.md", "CLAUDE.md", "README.md", ".gitignore", "raw/.gitkeep",
    "wiki/index.md", "wiki/log.md", "journal/index.md",
    "memory/MEMORY.md", "memory/working.md", "memory/log.md",
    ".brain/scope.md", ".brain/schema.md", ".brain/config.md", ".brain/risk-profile.md",
    ".brain/memory-policy.md", ".brain/capability-map.md", ".brain/system-registry.md",
    ".brain/learning.md", ".brain/references/llm-wiki.md",
    ".brain/contracts/skill-contract.md", ".brain/contracts/agent-contract.md",
    ".brain/contracts/system-contract.md", ".brain/contracts/eval-contract.md",
    ".claude/settings.json",
]
REQUIRED_DIRS = ["memory/insights", ".brain/evals", ".brain/migrations"]  # memory/candidates/ retired (0038), removed 2026-11-26
KERNEL_SKILLS = ["llm-wiki", "daily-journal", "brain-memory", "capability-assessment",
                 "onboard-existing-system", "define-scope", "brain-lint"]
HOOK_SCRIPTS = ["memory-context.py", "journal-trigger.py", "memory-write-guard.py",
                "action-audit.py", "journal-guard.py"]
DOMAIN_DIRS = {"concepts", "entities", "projects", "areas", "training", "nutrition", "finance",
               "content", "clients", "health", "research", "tools"}
GITIGNORE_REQUIRED = [".brain/runtime.nosync/", "memory/auto/", ".claude/settings.local.json"]
SKIP_DIRS = {".git", "node_modules", "__pycache__", "runtime.nosync", "auto", "types"}
WORKTREES = (".claude", "worktrees")  # Claude Code's git worktrees: other checkouts, linted there (item 32)


KERNEL_MCP = {"mcpServers": {"brain": {"command": "python3", "args": [
    "${CLAUDE_PROJECT_DIR:-.}/.claude/mcp/brain_mcp.py", "--max-sensitivity", "private"]}}}


def _kernel_mcp_only(path: Path) -> bool:
    """True when .mcp.json is exactly the kernel's read-only brain server (migration 0082)."""
    try:
        return json.loads(path.read_text(encoding="utf-8")) == KERNEL_MCP
    except (OSError, ValueError, RecursionError):
        return False


def skipped(parts) -> bool:
    return tuple(parts[:2]) == WORKTREES or any(part in SKIP_DIRS for part in parts)
LANG_MARKER = "Language policy (registered only here)"
# iCloud sync conflicts append " <n>" before the extension ("index 2", "HEAD 2",
# "log 2.md"); evicted files become ".<name>.icloud" placeholders (scope § 19).
ICLOUD_DUP_RE = re.compile(r" \d+(\.[A-Za-z0-9]+)?$")
ICLOUD_GIT_DUP_RE = re.compile(r"^\.git \d+$")


def icloud_findings(root: Path):
    """Conflict duplicates and evicted placeholders: errors in .git/, warnings elsewhere."""
    E, W = [], []
    git = root / ".git"
    if git.is_dir():
        for p in git.rglob("*"):
            if " " in p.name or p.name.endswith(".icloud"):
                E.append(f"iCloud: conflict duplicate or placeholder in .git: {p.relative_to(root).as_posix()}")
    for p in root.iterdir():
        if ICLOUD_GIT_DUP_RE.match(p.name):
            E.append(f"iCloud: duplicate git directory {p.name}")
    for p in root.rglob("*"):
        parts = p.relative_to(root).parts
        if skipped(parts) or any(ICLOUD_GIT_DUP_RE.match(part) for part in parts):
            continue
        if ICLOUD_DUP_RE.search(p.name) or p.name.endswith(".icloud"):
            W.append(f"iCloud: possible conflict duplicate or placeholder: {p.relative_to(root).as_posix()}")
    return E, W


def _ignored_untracked(root: Path, rel: str) -> bool:
    """True when git ignores rel and has never tracked it (no git → False, stays an error)."""
    if not (root / ".git").exists():
        return False
    ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--no-index", rel],
                             capture_output=True).returncode == 0
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", rel],
                             capture_output=True).returncode == 0
    return ignored and not tracked


def _ignored_dirs(root: Path) -> tuple:
    """Folders git ignores as a whole, with nothing tracked inside ("a/b/"); none without git.
    The secret scan skips their content (personal-brain: 93 of 163 s on gitignored scratch files)."""
    if not (root / ".git").exists():
        return ()
    r = subprocess.run(["git", "-C", str(root), "ls-files", "--others", "--ignored", "--exclude-standard",
                        "--directory", "-z"], capture_output=True, text=True)
    if r.returncode != 0:
        return ()
    return tuple(d for d in r.stdout.split("\0") if d.endswith("/"))


def git_fsck(root: Path):
    """Pre-push integrity check; returns error messages (empty list = clean)."""
    if not (root / ".git").exists():
        return ["pre-push: not a git repository"]
    r = subprocess.run(["git", "-C", str(root), "fsck", "--no-progress", "--no-dangling"],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        lines = (r.stdout + r.stderr).strip().splitlines()
        return [f"git fsck failed (exit {r.returncode}): " + " | ".join(lines[:5])]
    return []


AGENT_FIELDS = ("name", "description", "tools", "model")
AGENT_MEMORY_OFF = (None, "", "none", "off")


def agent_findings(root: Path):
    """Each .claude/agents/*.md: explicit name/description/tools/model, a card in
    .brain/agents/<name>.md, agent memory only when the card declares it (AGENTS.md § 11),
    every file under .claude/agent-memory/ clean (agent_memory.lint, migration 0041)."""
    E = []
    adir = root / ".claude" / "agents"
    if not adir.is_dir():
        return E
    for p in sorted(adir.rglob("*")):
        if p.is_dir():
            continue
        rel = p.relative_to(root).as_posix()
        if p.suffix != ".md":
            E.append(f"{rel}: unexpected file in .claude/agents")
            continue
        try:
            fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        except BrainError as exc:
            E.append(f"{rel}: {exc}")
            continue
        fm = fm or {}
        for k in AGENT_FIELDS:
            if not fm.get(k):
                E.append(f"{rel}: frontmatter {k} missing (tools and model are explicit, least privilege)")
        if fm.get("name") and fm.get("name") != p.stem:
            E.append(f"{rel}: name must match the file name {p.stem!r}")
        card = root / ".brain" / "agents" / f"{p.stem}.md"
        if not card.is_file():
            E.append(f"{rel}: no agent card .brain/agents/{p.stem}.md")
            continue
        try:
            cfm, _ = parse_frontmatter(card.read_text(encoding="utf-8"))
        except BrainError as exc:
            E.append(f".brain/agents/{p.stem}.md: {exc}")
            continue
        cfm = cfm or {}
        if cfm.get("agent_id") != p.stem:
            E.append(f".brain/agents/{p.stem}.md: agent_id must be {p.stem!r}")
        if not cfm.get("evals"):
            E.append(f".brain/agents/{p.stem}.md: evals missing")
        if fm.get("memory") and cfm.get("agent_memory") in AGENT_MEMORY_OFF:
            E.append(f"{rel}: agent memory enabled but not declared in its card")
        # Agents with Bash or Write carry a frontmatter PreToolUse guard, or the
        # card says why none is needed (`guard: none — reason`); AGENTS.md § 11.
        tools = {t.strip() for t in str(fm.get("tools") or "").split(",")}
        if fm.get("memory") and fm.get("tools") and "Write" not in tools:
            # 0041 assumed the runtime adds Write/Edit; personal-brain ob-015 (2026-11-09) saw the
            # reviewer refused ("tool 'Write' is not available"), so Write (and Edit) are listed.
            E.append(f"{rel}: agent memory needs Write in tools, Edit too for in-place edits (the guard "
                     "keeps them inside its own .claude/agent-memory/; migration 0062)")
        if tools & {"Bash", "Write", "Edit"}:
            hooks = fm.get("hooks") if isinstance(fm.get("hooks"), dict) else {}
            cmds = [h.get("command", "") for m in hooks.get("PreToolUse") or [] if isinstance(m, dict)
                    for h in m.get("hooks") or [] if isinstance(h, dict)]
            scripts = [s for c in cmds for s in re.findall(r"\.claude/hooks/([\w.-]+\.py)", c)]
            guard_note = str(cfm.get("guard") or "")
            if not scripts and not guard_note.startswith("none"):
                E.append(f"{rel}: Bash/Write without a frontmatter PreToolUse guard "
                         "(or card field guard: none — reason)")
            for s in scripts:
                if not (root / ".claude" / "hooks" / s).is_file():
                    E.append(f"{rel}: guard script missing .claude/hooks/{s}")
    E.extend(f"agent memory: {e}" for e in agent_memory.lint(root)["errors"])
    return E


ALWAYS_LOADED = ("CLAUDE.md", "AGENTS.md", "memory/MEMORY.md", "memory/working.md")


HARD_MAX_LINES = 200  # per file: Claude Code memory docs (keep each file under 200 lines)
HARD_MAX_BYTES = 25000  # all always-loaded files together


def _budget_cap(budget: dict, key: str, hard: int, out: list) -> int:
    """The cap for `key`: the config may tighten the hard cap, never loosen it (company-brain had 380 lines / 36000 B)."""
    raw = budget.get(key, hard)
    try:
        value = int(raw)
        if isinstance(raw, bool) or value != raw or value <= 0:
            raise ValueError
    except (TypeError, ValueError):
        out.append(f"context_budget.{key} {raw!r} is not a whole number; the hard cap of {hard} applies")
        return hard
    if value > hard:
        out.append(f"context_budget.{key} {value} is above the hard cap of {hard}; set it to {hard} or less "
                   "(the caps may be tightened, never loosened; {{OWNER}}, 2026-12-06)")
        return hard
    return value


def _always_loaded(root: Path):
    """(relative path, text) of every always-loaded file, files imported with `@` included
    (personal-brain, 2026-11-10: a 37k local-rules.md went uncounted); at most 50 files."""
    seen, todo = set(), list(ALWAYS_LOADED)
    while todo:
        rel = os.path.normpath(todo.pop(0))
        p = root / rel
        if rel in seen or rel.startswith("..") or os.path.isabs(rel) or not p.is_file() or len(seen) >= 50:
            continue
        seen.add(rel)
        text = p.read_text(encoding="utf-8", errors="replace")
        todo += re.findall(r"^@(\S+)\s*$", text, re.M)
        yield rel, text


def context_budget_findings(root: Path, cfg: dict) -> list:
    """Errors when always-loaded files exceed their caps (PB2; hard limits, {{OWNER}} 2026-12-06). The caps
    hold in every brain: no `context_budget` key means the hard caps."""
    budget = cfg.get("context_budget") if isinstance(cfg, dict) else None
    budget = budget if isinstance(budget, dict) else {}
    out = []
    max_lines = _budget_cap(budget, "file_max_lines", HARD_MAX_LINES, out)
    max_bytes = _budget_cap(budget, "total_max_bytes", HARD_MAX_BYTES, out)
    total = 0
    for rel, text in _always_loaded(root):
        total += len(text.encode("utf-8"))
        lines = text.count("\n")
        if lines > max_lines:
            out.append(f"{rel}: {lines} lines, above the always-loaded cap of {max_lines} (context_budget, PB2); "
                       "move text to a skill or a reference (instruction-prune skill)")
    if total > max_bytes:
        out.append(f"always-loaded files: {total} bytes, above the cap of {max_bytes} (context_budget, PB2); "
                   "move text to a skill or a reference (instruction-prune skill)")
    return out


TREE_SKIP = {".git", "node_modules", "__pycache__", "runtime.nosync", ".venv", "venv", "site-packages"}


def _tree(root: Path):
    """Relative POSIX paths of the brain's files and folders; skips Git internals, caches, virtualenvs,
    runtime state and Claude Code's worktrees (other checkouts, linted there). Symlinks are not followed."""
    files, dirs = [], []
    for d, subdirs, names in os.walk(root):
        base = Path(d).relative_to(root).as_posix()
        base = "" if base == "." else base + "/"
        subdirs[:] = [s for s in subdirs if s not in TREE_SKIP and base + s != ".claude/worktrees"]
        dirs += [base + s for s in subdirs]
        files += [base + n for n in names]
    return files, dirs


PATH_EXT = re.compile(r"\.(py|md|json|jsonl|sh|ts|js|mjs|cjs|yml|yaml|toml|txt)$")
NOT_A_PATH = re.compile(r"[\s<>*?{}\[\]|$…]|\.\.\.|://|YYYY|MM-DD|HHMM|NNN|XXX|\.nosync|\.local\.")
SUFFIX = re.compile(r"(#[\w.-]*|:\d+(-\d+)?|::?[A-Za-z_][\w.]*)+$")  # file#anchor, file:12:3, file:main, file::Class


def _path_candidate(tok: str):
    """The repository path a backticked token names, or None when it is not one: placeholders,
    globs, URLs, commands, home or absolute paths, runtime state and local-only files are skipped."""
    if NOT_A_PATH.search(tok) or tok.startswith(("~", "/", "-", "@")):
        return None
    tok = SUFFIX.sub("", tok)
    if not tok or ("/" not in tok and not PATH_EXT.search(tok)):
        return None
    if os.path.normpath(tok.rstrip("/")).startswith(".."):
        return None
    return tok


def _git_ignored(root: Path, path: str) -> bool:
    """True when Git ignores `path` (local folders such as memory/auto/ that a fresh clone lacks)."""
    if not (root / ".git").exists():
        return False
    try:
        return subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--", path],
                              capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _not_this_brain(root: Path, path: str, norm: str, names: set) -> bool:
    """A slug that only looks like a path: `owner/repo`, `vendor/model` (no extension, first part not a
    top-level folder), `vercel/next.js` (two parts, first part no folder or file name in the brain)."""
    parts = norm.split("/")
    if len(parts) < 2:
        return False
    if not path.endswith("/") and not PATH_EXT.search(norm):
        return not (root / parts[0]).exists()
    return len(parts) == 2 and parts[0] not in names


def instruction_path_findings(root: Path, tree=None) -> list:
    """K1 (Pangea item 56, migration 0086): a path or script named in backticks in an always-loaded
    file that exists nowhere in the brain. A bare name passes if a file or folder of that name exists
    anywhere; a partial path passes if some path ends with it; Git-ignored local paths pass."""
    out, index = [], None
    for rel, text in _always_loaded(root):
        seen = set()
        for tok in re.findall(r"`([^`\n]+)`", text):
            path = _path_candidate(tok)
            if path is None or tok in seen:
                continue
            seen.add(tok)
            norm = os.path.normpath(path.rstrip("/"))
            if (root / norm).exists():
                continue
            if index is None:
                files, dirs = tree if tree is not None else _tree(root)
                index = (set(files) | set(dirs), {p.rsplit("/", 1)[-1] for p in files + dirs})
            paths, names = index
            if _not_this_brain(root, path, norm, names) or _git_ignored(root, path):
                continue
            if ("/" in norm and any(p.endswith("/" + norm) for p in paths)) or ("/" not in norm and norm in names):
                continue
            out.append(f"{rel}: `{tok}` names a path that does not exist (instruction drift, migration 0086); "
                       "fix or remove the reference")
    return out


CODE_FILE_MAX_LINES = 1750  # the news digest 05/12: past this a model stops reading a file whole
CODE_EXTS = {".py", ".ts", ".js", ".mjs", ".cjs", ".sh", ".tsx", ".jsx"}
CODE_FILE_MAX_BYTES = 5 * 1024 * 1024  # past this the lines are not counted: reported as over the cap


def _load_code_size_defaults(path: Path) -> dict:
    """Path -> reason from the `exceptions` map of a JSON file; {} when it is missing or malformed
    (more warnings, never a crash); entries without a reason are dropped. Read like the code files:
    a regular file only (no symlink, FIFO or device), opened without following links or blocking,
    at most 64 KB; anything else means no defaults."""
    import stat
    cap = 64 * 1024
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return {}
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return {}
            data = f.read(cap + 1)
        if len(data) > cap:
            return {}
        exc = json.loads(data.decode("utf-8")).get("exceptions")
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(exc, dict):
        return {}
    return {k: v for k, v in exc.items() if isinstance(k, str) and isinstance(v, str) and v.strip()}


# Kernel-shipped files over the cap: built in, so an install whose config has no `lint` key gets no
# warning it cannot clear. Never reported as stale; a brain's own config exceptions add to these.
# Kept as data: a .py path literal here would read as a path-loaded module to the guard test.
DEFAULT_CODE_FILE_EXCEPTIONS = _load_code_size_defaults(Path(__file__).resolve().parent / "code_size_defaults.json")


def _count_lines(path: Path):
    """Newlines in a regular file, read in chunks; None when it is not a regular file or a
    symlink (a FIFO would hang the push, a link to /dev/zero would fill memory); -1 when it is
    over CODE_FILE_MAX_BYTES, also when it grows past it while read. The open does not follow
    links and does not block, and the type is checked again on the open descriptor, so a swap
    after the lstat changes nothing. A read error skips the file, as before (never a lint crash)."""
    import stat
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None
            if st.st_size > CODE_FILE_MAX_BYTES:
                return -1
            n, left = 0, CODE_FILE_MAX_BYTES + 1
            while True:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    return n
                n += chunk.count(b"\n")
                left -= len(chunk)
                if left <= 0:
                    return -1
    except OSError:
        return None


def _code_size_config(cfg: dict, out: list):
    """(cap, exception patterns) from config `lint`; bad values are reported in `out`."""
    lint = cfg.get("lint") if isinstance(cfg, dict) else None
    lint = lint if isinstance(lint, dict) else {}
    raw = lint.get("code_file_max_lines", CODE_FILE_MAX_LINES)
    cap = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else None
    if cap is None:
        out.append(f"lint.code_file_max_lines {raw!r} is not a positive whole number; "
                   f"the default of {CODE_FILE_MAX_LINES} applies")
        cap = CODE_FILE_MAX_LINES
    exc = lint.get("code_file_exceptions", {})
    if not isinstance(exc, dict):
        out.append("lint.code_file_exceptions must map a path or glob to its reason; ignored")
        exc = {}
    patterns = []
    for pat, why in exc.items():
        if isinstance(why, str) and why.strip():
            patterns.append(pat)
        else:
            out.append(f"lint.code_file_exceptions {pat!r} needs a reason; it does not count")
    return cap, patterns


def code_size_findings(root: Path, cfg: dict, tree=None) -> list:
    """K3 (Pangea item 56, migration 0086): a code file over the cap, unless config
    `lint.code_file_exceptions` declares it (path or glob -> reason). Generated `*.d.ts` are skipped.
    An exception that no longer covers a file over the cap is reported, so it does not outlive a split.
    Kernel defaults (DEFAULT_CODE_FILE_EXCEPTIONS) silence quietly and are never reported.
    Only regular files are read (no symlink, FIFO or device); one over 5 MB is not counted."""
    import fnmatch
    out = []
    cap, patterns = _code_size_config(cfg, out)
    matched, needed = set(), set()
    for rel in sorted((tree if tree is not None else _tree(root))[0]):
        if Path(rel).suffix not in CODE_EXTS or rel.endswith(".d.ts"):
            continue
        hits = [p for p in patterns if fnmatch.fnmatchcase(rel, p)]
        matched.update(hits)
        n = _count_lines(root / rel)
        if n is None or 0 <= n <= cap:
            continue
        needed.update(hits)
        if not hits and not any(fnmatch.fnmatchcase(rel, p) for p in DEFAULT_CODE_FILE_EXCEPTIONS):
            size = f"{n} lines" if n >= 0 else f"over {CODE_FILE_MAX_BYTES // (1024 * 1024)} MB (lines not counted)"
            out.append(f"{rel}: {size}, above the code file cap of {cap} (migration 0086); split it, or "
                       "declare it with a reason in .brain/config.md lint.code_file_exceptions")
    for p in patterns:
        if p not in matched:
            out.append(f"lint.code_file_exceptions {p!r} matches no file; remove it")
        elif p not in needed:
            out.append(f"lint.code_file_exceptions {p!r} covers no file over the cap of {cap}; remove it")
    return out


ROUTING_LINE = re.compile(r'^- (trigger|not): "(.+)"\s*$')


def index_findings(root: Path) -> list:
    """Root index.md missing or stale (Pangea item 29 G1): the journal checkpoint rebuilds it.
    Stale means a file added or gone, not a changed description (those change every day)."""
    out = root / brain_index.OUT
    if out.is_symlink():
        return ["index.md is a symlink: remove it and run brain_index.py"]
    try:
        have = out.read_text(encoding="utf-8") if out.is_file() else None
        current = have is not None and brain_index.listed(have) == brain_index.listed(brain_index.build(root))
    except (OSError, UnicodeDecodeError):
        return ["index.md unreadable: run python3 .claude/skills/brain-lint/scripts/brain_index.py"]
    if current:
        return []
    what = "missing" if have is None else "stale"
    return [f"index.md {what}: run python3 .claude/skills/brain-lint/scripts/brain_index.py "
            "(the journal checkpoint and close rebuild it)"]


def contract_findings(root: Path) -> list:
    """Skill contract (Pangea item 29 G8): `metadata.feeds_into` names skills present in this brain,
    so a chain of skills (one writes, the next reads) does not point at a skill that is gone."""
    base = root / ".claude" / "skills"
    if not base.is_dir() or base.is_symlink():
        return []
    have = {p.name for p in base.iterdir() if p.is_dir()}
    out = []
    for sk in sorted(base.glob("*/SKILL.md")):
        try:
            fm, _ = parse_frontmatter(sk.read_text(encoding="utf-8"))
        except (BrainError, OSError, UnicodeDecodeError):
            continue  # the kernel-skill checks report unreadable front matter
        meta = (fm or {}).get("metadata")
        feeds = meta.get("feeds_into") if isinstance(meta, dict) else None
        if feeds is None:
            continue
        if isinstance(feeds, str):
            feeds = [feeds]
        if not isinstance(feeds, list) or not all(isinstance(x, str) for x in feeds):
            out.append(f"skill {sk.parent.name}: metadata.feeds_into must be a list of skill names")
            continue
        out += [f"skill {sk.parent.name}: metadata.feeds_into names {n!r}, not a skill in this brain"
                for n in feeds if n not in have]
    return out


def routing_findings(root: Path) -> list:
    """Warnings on `## routing` sections of golden files (gbrain study D4, trial):
    a trigger phrase claimed by two skills, or a skill's own `not:` phrase among its triggers."""
    owner, out = {}, []
    for p in sorted((root / ".brain/evals/golden").glob("*.md")):
        skill, section = p.stem, False
        triggers, nots = set(), set()
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                section = line.strip().lower() == "## routing"
                continue
            m = ROUTING_LINE.match(line) if section else None
            if m:
                (triggers if m.group(1) == "trigger" else nots).add(m.group(2).strip().lower())
        for t in sorted(triggers):
            if t in owner and owner[t] != skill:
                out.append(f"routing: trigger {t!r} claimed by {owner[t]} and {skill}")
            owner.setdefault(t, skill)
        for t in sorted(triggers & nots):
            out.append(f"routing: {skill} lists {t!r} as both trigger and not")
    return out


def check(root: Path, bootstrap: bool, today: dt.date, pre_push: bool = False):
    E, W = [], []
    for f in REQUIRED_FILES:
        if not (root / f).is_file():
            E.append(f"missing file {f}")
    for d in REQUIRED_DIRS:
        if not (root / d).is_dir():
            E.append(f"missing directory {d}")
    # config
    try:
        cfg = load_config(root)
        get_tz(cfg)
    except BrainError as exc:
        E.append(f".brain/config.md: {exc}")
        cfg = None
    if cfg:
        E.extend(context_budget_findings(root, cfg))
    tree = _tree(root)  # one walk for K1 and K3 (migration 0086): warnings only, an error would block pushes
    W += instruction_path_findings(root, tree)
    W += code_size_findings(root, cfg or {}, tree)
    # statuses of scope/schema/risk
    statuses = {}
    for f in (".brain/scope.md", ".brain/schema.md", ".brain/risk-profile.md"):
        p = root / f
        if p.is_file():
            try:
                fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
                statuses[f] = (fm or {}).get("status")
            except BrainError as exc:
                E.append(f"{f}: {exc}")
    scope_defined = statuses.get(".brain/scope.md") not in (None, "not-defined")
    if not scope_defined:
        for f, st in statuses.items():
            if st != "not-defined":
                E.append(f"{f}: status {st!r} while scope is not-defined")
    # domain folders and agents before scope
    if not scope_defined:
        # A migrated brain's folders came with its data, recorded by migrate.py: they precede the scope.
        migrated = (root / ".brain" / "migrated-from.json").is_file()
        for base in () if migrated else (root, root / "wiki", root / "raw", root / "memory"):
            if base.is_dir():
                for child in base.iterdir():
                    # Root projects/ ships with the kernel (README and template, Pangea item 29 G4):
                    # only something beyond those is a domain folder.
                    if base == root and child.name == "projects" and child.is_dir() and not (
                            {c.name for c in child.iterdir()} - {"README.md", "project-template", ".gitkeep"}):
                        continue
                    if child.is_dir() and child.name.lower() in DOMAIN_DIRS:
                        E.append(f"domain folder before scope: {child.relative_to(root).as_posix()}")
        # The Linux Bash sandbox leaves placeholders at denied paths (0-byte files, char devices; work-brain
        # 2026-11-11, project ob-001/002): only a real folder or a non-empty regular file counts.
        def _real(p: Path) -> bool:
            return p.is_dir() or (p.is_file() and p.stat().st_size > 0)

        if _real(root / ".claude" / "workflows"):
            E.append(".claude/workflows exists before scope approval")
        # The kernel's own read-only brain server (migration 0082) is part of the kernel, not an
        # integration: exactly that registration is allowed before scope; anything else is not.
        if _real(root / ".mcp.json") and not _kernel_mcp_only(root / ".mcp.json"):
            E.append(".mcp.json exists before scope approval")
        for p in (root / ".claude").rglob("agent-memory*") if (root / ".claude").is_dir() else []:
            E.append(f"agent memory present: {p.relative_to(root).as_posix()}")
    E.extend(agent_findings(root))
    # CLAUDE.md / AGENTS.md
    cm = root / "CLAUDE.md"
    if cm.is_file() and not cm.read_text(encoding="utf-8").lstrip().startswith("@AGENTS.md"):
        E.append("CLAUDE.md must start with the @AGENTS.md import")
    for p in root.rglob("*.md"):
        if skipped(p.relative_to(root).parts):
            continue
        if not p.is_file():  # a sandbox placeholder (char device) or a FIFO: never read
            continue
        rel = p.relative_to(root).as_posix()
        if rel != "AGENTS.md" and not rel.startswith("archive/") and LANG_MARKER in p.read_text(encoding="utf-8", errors="replace"):
            E.append(f"{rel}: language policy duplicated (must live only in AGENTS.md)")
    # .gitignore
    gi = root / ".gitignore"
    if gi.is_file():
        lines = [l.strip() for l in gi.read_text(encoding="utf-8").splitlines()]
        for pat in GITIGNORE_REQUIRED:
            if pat not in lines:
                E.append(f".gitignore missing {pat}")
        for bad in ("*.md", "wiki/", "journal/", "memory/", "raw/", ".brain/", ".brain/evals/"):
            if bad in lines:
                E.append(f".gitignore hides curated layer: {bad}")
    # settings
    sj = root / ".claude" / "settings.json"
    if sj.is_file():
        try:
            s = json.loads(sj.read_text(encoding="utf-8"))
            if "autoMemoryDirectory" in s:
                E.append(".claude/settings.json: autoMemoryDirectory is a machine-specific absolute path; "
                         "keep it in settings.local.json (the shared file travels to other clones and cloud sessions)")
            cmds = [h.get("command", "") for evs in s.get("hooks", {}).values() for m in evs for h in m.get("hooks", [])]
            for script in HOOK_SCRIPTS:
                if not any(script in c for c in cmds):
                    E.append(f".claude/settings.json: hook {script} not registered")
            for c in cmds:
                for script in re.findall(r"\.claude/hooks/([\w.-]+\.py)", c):
                    if not (root / ".claude" / "hooks" / script).is_file():
                        E.append(f".claude/settings.json: hook script missing {script}")
        except json.JSONDecodeError as exc:
            E.append(f".claude/settings.json: invalid JSON (line {exc.lineno})")
    for script in HOOK_SCRIPTS:
        if not (root / ".claude" / "hooks" / script).is_file():
            E.append(f"missing hook script .claude/hooks/{script}")
    sl = root / ".claude" / "settings.local.json"
    if sl.is_file():
        try:
            s = json.loads(sl.read_text(encoding="utf-8"))
            amd = s.get("autoMemoryDirectory")
            if not amd:
                W.append("settings.local.json: autoMemoryDirectory not set")
            else:
                pth = Path(os.path.expanduser(amd))
                if not pth.is_absolute():
                    E.append("settings.local.json: autoMemoryDirectory must be absolute or ~/")
                elif pth.resolve() != (root / "memory" / "auto").resolve():
                    W.append("settings.local.json: autoMemoryDirectory does not point to this clone's memory/auto/")
        except json.JSONDecodeError as exc:
            E.append(f".claude/settings.local.json: invalid JSON (line {exc.lineno})")
    else:
        W.append(".claude/settings.local.json missing (autoMemoryDirectory not configured)")
    if (root / ".git").is_dir():
        for rel in (".claude/settings.local.json", "memory/auto/x", ".brain/runtime.nosync/x"):
            r = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", rel], capture_output=True)
            if r.returncode != 0:
                E.append(f"git does not ignore {rel}")
        r = subprocess.run(["git", "-C", str(root), "diff", "--cached", "--name-only"], capture_output=True, text=True)
        if r.stdout.strip():
            W.append("files are staged in git (kernel policy: no staging unless {{OWNER}} asks)")
    # skills
    for name in KERNEL_SKILLS:
        sk = root / ".claude" / "skills" / name / "SKILL.md"
        if not sk.is_file():
            E.append(f"missing skill {name}/SKILL.md")
            continue
        text = sk.read_text(encoding="utf-8")
        try:
            fm, body = parse_frontmatter(text)
        except BrainError as exc:
            E.append(f"skill {name}: {exc}")
            continue
        if not fm or fm.get("name") != name:
            E.append(f"skill {name}: frontmatter name must be {name!r}")
        if not fm or not fm.get("description"):
            E.append(f"skill {name}: description missing")
        if "## Contract" not in body:
            E.append(f"skill {name}: '## Contract' section missing")
        if len(text.splitlines()) > 500:
            W.append(f"skill {name}: SKILL.md over 500 lines")
        if (sk.parent / "CLAUDE.md").exists():
            E.append(f"skill {name}: per-skill CLAUDE.md not allowed")
    ds = root / ".claude/skills/define-scope/SKILL.md"
    if ds.is_file():
        fm, _ = parse_frontmatter(ds.read_text(encoding="utf-8"))
        if not fm or fm.get("disable-model-invocation") is not True:
            E.append("define-scope must set disable-model-invocation: true")
    # journal
    jdir = root / "journal"
    # The date tree only: other folders under journal/ (a brain's councils, say) are its own data.
    for p in sorted(jdir.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/*.md")) if jdir.is_dir() else []:
        rel = p.relative_to(root).as_posix()
        try:
            fm, _ = parse_frontmatter(p.read_text(encoding="utf-8"))
        except BrainError as exc:
            E.append(f"{rel}: {exc}")
            continue
        if not fm:
            E.append(f"{rel}: missing frontmatter")
            continue
        for k in ("date", "timezone", "status", "opened_at", "closed_at", "schema_version"):
            if k not in fm:
                E.append(f"{rel}: missing {k}")
        if fm.get("status") not in ("open", "close-pending", "closed"):
            E.append(f"{rel}: invalid status")
        if str(fm.get("date")) != p.stem:
            E.append(f"{rel}: date/filename mismatch")
        if fm.get("status") == "closed" and not fm.get("closed_at"):
            E.append(f"{rel}: closed without closed_at")
        if fm.get("status") != "closed" and fm.get("date") and str(fm.get("date")) < today.isoformat():
            W.append(f"{rel}: past day still {fm.get('status')}")
    # secrets and large files in versionable content; a configured runtime folder is machine state, like
    # runtime.nosync (a migrated brain may keep `.brain/runtime`, venvs included: personal-brain trial 0.3.57)
    rt = ((cfg or {}).get("paths") or {}).get("runtime") if isinstance(cfg, dict) else None
    rt = rt.strip("/") + "/" if isinstance(rt, str) and rt.strip("/") and ".." not in rt else None
    ignored = _ignored_dirs(root)
    for p in root.rglob("*"):
        parts = p.relative_to(root).parts
        if skipped(parts) or not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        if rt and rel.startswith(rt):
            continue
        if rel == ".claude/settings.local.json":
            continue
        if SECRET_FILE_RE.search(rel):
            if rel == ".env" and _ignored_untracked(root, rel):
                # research keys (migration 0012): accepted by {{OWNER}} 2026-09-29, synced by iCloud
                W.append(".env present: gitignored and untracked (accepted risk, migration 0012)")
            else:
                E.append(f"secret-like file in brain: {rel}")
        if ignored and rel.startswith(ignored):
            continue  # ignored, untracked folder: never versioned, so only the file-name check applies
        size = p.stat().st_size
        if size > 5 * 1024 * 1024:
            W.append(f"large file ({size // 1024} KB) — data plane belongs outside Git: {rel}")
            continue
        try:
            hit = scan_secrets(p.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, OSError):
            continue
        if hit:
            E.append(f"possible secret ({hit}) in {rel}")
    # iCloud conflict duplicates / evicted placeholders; git fsck before a push
    ie, iw = icloud_findings(root)
    E += ie
    W += iw
    if pre_push:
        E += git_fsck(root)
    W += routing_findings(root)
    W += drift_lint.lint(root, today)  # duplicates, sizes, registry, check dates (migration 0062)
    try:  # a change may not edit the tests that judge it (migration 0075)
        E += [f"acceptance lock {p['task']}: {p['path']} {p['kind']} (a locked test or rubric was edited; "
              "only a new test-author run and `acceptance_lock.py lock --relock --reason` may change it)"
              for p in acceptance_lock.problems(root)]
    except acceptance_lock.UsageError as exc:
        E.append(f"acceptance lock: {exc}")
    W += index_findings(root)
    W += contract_findings(root)
    # Folder hierarchy: warn while a brain restructures, error once config says so (migration 0042)
    folders = folder_findings(root)
    (E if cfg and cfg.get("folder_hierarchy") == "error" else W).extend(folders)
    # Mod golden fixture must match the shared JSON (cross-implementation regression)
    fx_json = root / ".brain/evals/fixtures/journal-triggers.json"
    fx_ts = root / ".brain/mods/brain-memory/tests/journal-triggers.fixture.ts"
    if fx_json.is_file() and fx_ts.is_file():
        import hashlib
        digest = hashlib.sha256(fx_json.read_bytes()).hexdigest()
        if f"sha256={digest}" not in fx_ts.read_text(encoding="utf-8").split("\n", 3)[1]:
            E.append("Mod golden fixture is stale: run python3 .brain/mods/brain-memory/tests/gen_fixture.py")
    # bootstrap-only checks
    if bootstrap:
        extra = [p for p in (root / "raw").rglob("*") if p.name != ".gitkeep"]
        if extra:
            E.append(f"bootstrap: raw/ must be empty except .gitkeep ({len(extra)} items)")
        pages = [p for p in (root / "wiki").rglob("*.md") if p.name not in ("index.md", "log.md")]
        if pages:
            E.append(f"bootstrap: wiki has {len(pages)} pages")
        for sub in ("insights", "candidates"):
            items = [p for p in (root / "memory" / sub).glob("*") if p.name != ".gitkeep"]
            if items:
                E.append(f"bootstrap: memory/{sub} not empty")
    # sub-lints
    we, ww, _ = wiki_lint.lint(root, today)
    E += [f"wiki: {e}" for e in we]
    W += [f"wiki: {w}" for w in ww]
    try:
        me, mw, _ = memory_lint.lint(root, today)
        E += [f"memory: {e}" for e in me]
        W += [f"memory: {w}" for w in mw]
    except BrainError as exc:
        E.append(f"memory: {exc}")
    return E, W


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--bootstrap", action="store_true")
    ap.add_argument("--pre-push", action="store_true")
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else find_root()
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    errors, warnings = check(root, a.bootstrap, today, a.pre_push)
    if a.json:
        print(json.dumps({"errors": errors, "warnings": warnings}, indent=2, ensure_ascii=False))
    else:
        print(f"brain_lint: {len(errors)} errors, {len(warnings)} warnings")
        for e in errors:
            print("ERROR  ", e)
        for w in warnings:
            print("WARN   ", w)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
