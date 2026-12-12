#!/usr/bin/env python3
"""Move an existing workspace, a brain or a plain folder, into a NEW repository on this Pangea kernel.

Usage: migrate.py --source OLD --target NEW --plan [--value KEY=VALUE ...] [--profile P] [--plan-file F]
                  [--decisions F]   (decisions of an earlier plan, put back by path: a path is an entry's id)
                  [--exclude GLOB ...]   (ignored paths left behind unread; kept in the plan)
       migrate.py --source OLD --target NEW --sample N
       migrate.py --source OLD --target NEW --trial [--plan-file F]
       migrate.py --source OLD --target NEW --apply [--plan-file F]

The source is only read, and its .git only with `git log` and `git ls-files`. There is no in-place mode:
the target must be new or empty, and neither equal to, inside nor containing the source.

--plan writes one file beside the target (<target>.migrate-plan.json), one entry per source file:
  kernel   a kernel path: the kernel's text. Local lines are listed; outside code they mean `review`.
  data     seeds, journal, wiki, memory, raw, projects: same path, converted where the lint needs it.
           Every file of a plain folder is data, on the three layers: a root with code or a project marker,
           or a folder a scheduled job runs from, stays whole at projects/<source-name>/<same path>; else
           each top-level folder with code (or that the code names) goes there, the others and the root
           files to raw/<source-name>/<same path> with a record each, listed in projects/<source-name>/
           ingest-queue.md. wiki/ is never written: the brain compiles it by ingest.
  own      other files of a brain: same path. Old hooks, libraries, mods, tests and extras in a
           kernel skill mean `review`: an old guard does not survive by habit.
  local    a brain's working state, ignored on purpose: copied, hash checked, never committed.
  private  what Git ignores in the source (data, environments, embedded repositories, links) and files
           too big for Git: copied as they are (copy-on-write where it can), hash checked, never committed.
  left     secrets by name, caches, machine state, links Git tracks or does not see: listed by path only.
  archive  what cannot be converted or placed: archive/from-<source-name>/<same path>, unchanged.

A session or the owner settles review entries by adding fields:
  decision replace + by, reason   kernel text; the local lines are covered by `by`
  decision keep    + reason       (kernel path) the brain's own version stays; updates merge into it
  decision carry                  kernel text; local_lines go to .brain/local-rules.md
  decision merge                  kernel text plus the file's own sections; local_lines stay in the note
  decision keep    + reason       own file stays; an own hook doing a kernel hook's job (overlaps) also needs
                                  owner "both", or it is dropped by the kernel hook
  decision drop    + by, reason   own file does not come; `by` names the piece that takes over
  decision move    + to           own file, new path, same bytes
  decision archive                goes to the archive, unchanged
  decision convert + status       a data page whose status has no entry in the table
  decision leave   + reason       a file that could not be read stays behind

pangea.py's one command (plan and apply with auto=True) settles every open review entry itself, marked
`auto` (a copy of the fields it wrote: a line edited afterwards is the owner's), the way that keeps the brain working as before: kernel local lines carry; a kernel file with
none (settings it cannot read) archive; own files keep; data pages convert (wiki emergent, memory confirmed,
journal closed); unreadable files leave. A decision the plan refuses falls back to archive, else stays open.
The note lists each one under "Settled automatically". An owner's decision is never touched; an automatic
one on bytes that changed is simply made again.

--apply refuses while a review entry is open. A source that moved since the plan (a live brain writes its journal,
memory and commits) is planned again by itself: decisions come back on every file whose bytes did not change, a
decided file that changed waits for a new decision by name, and the result says what moved (`replanned`).
Working state and what stays behind never pin the plan: working state is copied as it is at apply, and what
was written there during the checks comes along after them. It installs the
kernel, then commits: "kernel"; "migrated: copied as they were"; "migrated: kernel files merged";
"migrated: formats converted" (only conversions: its diff is the full list, and it reverts alone);
"migrated: record" (.brain/migrated-from.json and the note). Then it checks that nothing was lost and
runs the kernel's tests, kept own test folders, the --dry-run of the source's scheduled jobs and the doctor.
Own tests and jobs run first on a copy-on-write clone of the source: only what got worse is a failure (a
migrated brain must work exactly as before). A failure gives `needs-review`, a full report beside the
target (every failing test's block whole) and the whole output of the failing checks in
<target>.migrate-log.txt; the target stays for a look, or the owner deletes it.

The brain's own agents and skills fit the kernel by the plan, never by the owner's hand: an own agent with
memory gets Write and Edit, a missing model becomes `inherit` (converted: the body stays byte for byte), an
agent without a card gets one written from its frontmatter, and every own agent or skill the kernel's
capability map does not name gets a row. The note lists them under To review.

--trial runs --apply on the settled plan into a throwaway brain beside the target, then deletes it: it
lists every check that would fail (own tests and jobs against this release included) before the real apply,
and keeps the whole output of what failed in <target>.trial-log.txt beside the plan. A source written to
while the trial ran is named under `source_moved`, never a would-fail: apply plans again by itself.

--sample N runs plan, copy and conversion on N data pages in a temporary folder, shows the diffs and
deletes the folder. Conversion is deterministic, no model rewrites anything. Prints one JSON summary.

Several folders into one brain: repeat --source (and give --value BRAIN_NAME=...). Each source is planned as
above; the plan holds one block per source under `sources`. Wiki, memory insights, raw, projects, own
tools are shared paths; each brain's seeds, logs, history and journal go to projects/<name>/brain/, its
working state to <local dir>/from-<name>/. What two sources would put in one place is a clash (plan
`clashes`, entry `clash`) that --apply refuses until settled: one path with other bytes (archive or move
all but one; a data file may move here), one wiki or memory id on two pages (move: the id follows the new
path), one own heading in a kernel file with two texts (archive the file in all but one). Identical files
are one copy. Settings are the union; config keys that differ keep the first source's value, listed in
the notes. Memory and wiki indexes and local rules of every brain are appended under its name; working
memory points to each. One note per source, one record; the same five commits; --sample takes one source.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import datetime as dt
import difflib
import fnmatch
import glob
import hashlib
import importlib.util
import json
import os
import platform
import plistlib
import posixpath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

LOCK = ".brain/kernel-lock.json"
CAPABILITY_MAP = ".brain/capability-map.md"
AGENT_RE = re.compile(r"\.claude/agents/[^/]+\.md")
AGENT_CARD_RE = re.compile(r"\.brain/agents/[^/]+\.md")
OWN_SKILL_RE = re.compile(r"\.claude/skills/([^/]+)/SKILL\.md")
OWN_CAPS = "## Own capabilities (brought by the migration)"
OWN_CAPS_HEAD = ("| id | Capability | Chosen form | Alternatives rejected (why) | Action class | Data max | Status | Evals |\n"
                 "|---|---|---|---|---|---|---|---|")
MIGRATED = ".brain/migrated-from.json"
LOCAL_RULES = ".brain/local-rules.md"
SETTINGS = ".claude/settings.json"
CONFIG = ".brain/config.md"
LINT = ".claude/skills/brain-lint/scripts/brain_lint.py"
DOCTOR = ".claude/skills/brain-lint/scripts/doctor.py"
REORGANISE = ".claude/skills/brain-lint/scripts/reorganise.py"
NS_SUFFIXES = ("-project", "-src", "-brain", "-os")
PARSER = "files/.claude/hooks/_lib/brain_common.py"
KERNEL_SUITE = ".brain/evals/hooks"
CONFIG_BLOCK_RE = re.compile(r"(```json brain-config\n)(.*?)(\n```)", re.S)
# The older form between markers (personal-brain, 2026-11-07): read too, or every key of that brain would be lost.
MARKED_BLOCK_RE = re.compile(r"(<!-- brain-config:begin -->\s*```json\n)(.*?)(\n```\s*<!-- brain-config:end -->)", re.S)
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
FAIL_RE = re.compile(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", re.M)
DATA_ROOTS = ("journal/", "wiki/", "memory/", "raw/", "projects/", "inbox/")
# Read for imports. journal, raw, wiki and memory hold no code, and some brains deny reading them.
NO_CODE_ROOTS = ("journal/", "wiki/", "memory/", "raw/", "inbox/")
# Records of the past: a mention there is history, not a use.
HISTORY = (".brain/cross-brain-applied.md", ".brain/career-applied.md", ".brain/moves.md", ".brain/prune-report.md",
           ".brain/learning.md", ".brain/backup", ".brain/migrations/", ".claude/agent-memory/")
CODE = (".py", ".sh")
SCANNED = CODE + (".md", ".json")
REVIEW_PREFIXES = {".claude/hooks/": "old hook: kept only if a test shows the kernel's guards cannot express it",
                   ".brain/lib/": "old library: goes unless own code needs it",
                   ".brain/mods/": "old mod: goes unless something here still loads it",
                   ".brain/tests/": "old test: stays only if what it tests stays"}
OLD_TEST_RE = re.compile(r"\.brain/evals/.*\.(py|sh)$")
COVERED = 0.8  # share of a line's word triples found in the kernel text: reworded or rewrapped, not a local rule
OWNER_VALUES = ("OWNER", "OWNER_ID")
PLACEHOLDERS = ("OWNER", "LEAD", "OWNER_ID", "BRAIN_NAME", "TIMEZONE", "DATE", "PYTHON")
GIT_SAFE = ["--literal-pathspecs", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
            "-c", "core.pager=cat", "-c", "log.showSignature=false"]
TARGET_GIT = ["-c", "core.autocrlf=false", "-c", "core.safecrlf=false"]
GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
                     "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES")

# What stays behind. Secret names are never opened: the digest counts them by size and time.
SECRET_RE = re.compile(r"^(\.env.*|\.netrc|credentials\.json|token\.json|.*\.pem|.*\.key|.*\.p12|.*\.pfx|"
                       r"id_(rsa|dsa|ecdsa|ed25519).*)$", re.I)  # re.I: a case-insensitive disk
LOCAL_DIRS = (".handoffs.nosync/", "memory/auto/", ".brain/inbox.nosync/", ".brain/outbox.nosync/",
              ".brain/career-inbox.nosync/")
MACHINE_DIRS = (".brain/runtime.nosync",)
# An old kernel's runtime folder, ignored by Git: live sessions and jobs write to it all the time, and it
# holds jobs' state the brain needs. One folder copied as it is at apply, never pinned by the plan.
VOLATILE_DIRS = (".brain/runtime",)
VOLATILE_WHY = ("runtime state that live sessions and jobs keep writing: copied as it is at apply, "
                "never pinned by the plan, never committed")
MACHINE_FILES = (".claude/settings.local.json",)
CACHE_DIRS = {"__pycache__", "node_modules"}  # a virtual environment is not a cache: it comes along (private)
CACHE_FILE_RE = re.compile(r"^(\.DS_Store|.*\.py[cod])$")
MAX_FILE = 100 * 1024 * 1024  # GitHub refuses a bigger file: it comes along, never committed
# Logs a brain accumulates in a kernel path: its own past, never local rules.
BRAIN_LOGS = (".brain/learning.md", ".brain/incidents.md")
# Integrity manifests of a raw source folder (sha256sum format): they travel with the folder, no record of their own.
MANIFEST_RE = re.compile(r"^(SHA(1|224|256|384|512)SUMS|MD5SUMS|B2SUMS)$")
PRIVATE_WHY = "ignored by Git: copied as it is, hash checked, never committed"
BIG_WHY = f"over {MAX_FILE // (1024 * 1024)} MB: copied as it is, hash checked, never committed (too big for Git)"
DRY_RUN_RE = re.compile(r"""["']--dry-run["']""")  # an option the script declares, not a word in a comment
OLD_CONFIG_READER = "brain-config:begin"
LAUNCH_AGENTS = Path.home() / "Library/LaunchAgents"  # scheduled jobs that may run from the source
CLONE_FLAGS = 0x0001 | 0x0002  # CLONE_NOFOLLOW | CLONE_NOOWNERCOPY
SPACE_MARGIN = 512 * 1024 * 1024
MIN_PYTHON = (3, 10)
SYNC_NAMES = ("Mobile Documents", "Dropbox", "OneDrive", "Google Drive", "CloudStorage")

# What the kernel's lints require (wiki_lint.py, memory_lint.py, brain_lint.py); a test compares them.
SENSITIVITY = ("public", "internal", "private", "restricted")
WIKI_STATUSES = ("emergent", "validated", "canonical", "deprecated", "archived")
WIKI_FIELDS = ("id", "title", "type", "status", "sources", "created_at", "updated_at", "sensitivity")
MEMORY_STATUSES = ("confirmed", "superseded", "expired")
MEMORY_TYPES = ("preference", "pattern", "constraint", "decision-pointer", "context", "risk", "learning")
MEMORY_TRUST = ("user-said", "agent-written", "external")
MEMORY_CONFIDENCE = ("low", "medium", "high")
MEMORY_REVIEW_DAYS = 90  # kernel memory-policy: confirmed memories are reviewed every 90 days
MEMORY_FIELDS = ("id", "type", "status", "scope", "confidence", "sources", "created_at", "reviewed_at", "review_due_at",
                 "sensitivity")
JOURNAL_STATUSES = ("open", "close-pending", "closed")
JOURNAL_FIELDS = ("date", "timezone", "status", "opened_at", "closed_at", "schema_version")
RAW_FIELDS = ("id", "title", "origin", "acquired_at", "classification", "pointer_only")
WIKI_LOG_RE = re.compile(r"^## \[\d{4}-\d{2}-\d{2}\] [a-z][a-z-]* \| .+$")
MEMORY_LOG_RE = re.compile(r"^## \[\d{4}-\d{2}-\d{2}\] (write|capture|promote|supersede|expire|reject|merge|bootstrap|review|archive) \| .+$")
# Memory log operations in other words: the lint's list is closed.
MEMORY_OP_TABLE = {"init": "bootstrap", "initialize": "bootstrap", "setup": "bootstrap", "create": "bootstrap",
                   "created": "bootstrap", "migrate": "bootstrap", "migration": "bootstrap", "add": "write",
                   "new": "write", "update": "write", "edit": "write", "remove": "expire", "delete": "expire",
                   "consolidate": "merge"}
LOOSE_LOG_RE = re.compile(r"^##\s+\[?(\d{4}-\d{2}-\d{2})\]?\s*[-:–—]?\s*([A-Za-z][\w-]*)\s*(?:\||[-:–—])\s*(\S.*?)\s*$")
# A status with no entry here goes to review, never guessed.
WIKI_STATUS_TABLE = {"current": "validated", "active": "validated", "published": "validated", "stable": "canonical",
                     "draft": "emergent", "wip": "emergent", "proposed": "emergent", "stale": "deprecated",
                     "obsolete": "deprecated", "superseded": "deprecated", "retired": "archived"}
MEMORY_STATUS_TABLE = {"current": "confirmed", "active": "confirmed", "valid": "confirmed", "approved": "confirmed",
                       "stale": "expired", "old": "expired", "replaced": "superseded"}
JOURNAL_STATUS_TABLE = {"done": "closed", "final": "closed", "sealed": "closed", "complete": "closed",
                        "completed": "closed", "draft": "open", "active": "open"}
STATUSES_BY_KIND = {"wiki": WIKI_STATUSES, "memory": MEMORY_STATUSES, "journal": JOURNAL_STATUSES}
DECISIONS = ("keep", "drop", "replace", "carry", "move", "archive", "convert", "leave", "merge", "inactive")
# Files and folders an agent harness reads as instructions or configuration (Claude Code, Codex, Gemini CLI,
# Cursor, Copilot, opencode, Windsurf; projects/public-kits/research/other-harnesses-2026-11-07.md). Inside a
# brain, any of them below the root, or another harness's at the root, would load as rules nobody chose.
INSTRUCTION_NAMES = frozenset({"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "AGENTS.override.md", "GEMINI.md",
                               ".cursorrules", ".windsurfrules", ".mcp.json", "opencode.json",
                               ".claude", ".codex", ".cursor", ".gemini", ".agents", ".opencode"})
GITHUB_INSTRUCTION_NAMES = frozenset({"copilot-instructions.md", "instructions", "agents", "hooks", "skills"})
ROOT_KERNEL_INSTRUCTIONS = frozenset({"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude", ".mcp.json"})
INACTIVE = ".inactive"
WHY = {("kernel", "same"): "the kernel's text is already this text",
       ("kernel", "replace"): "the kernel's text replaces it",
       ("kernel", "merge"): "kernel text plus this brain's values",
       ("data", "keep"): "data win over the kernel's empty seeds",
       ("data", "add"): "data win over the kernel's empty seeds",
       ("own", "keep"): "own file, same path"}


class Refused(Exception):
    """The request itself is refused; nothing was written."""


class Unconvertible(Exception):
    """The page goes to the archive, unchanged."""


class NeedsReview(Exception):
    """The page waits for the owner's decision."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def ph(name: str) -> str:
    return "{{" + name + "}}"


def clean_env(env=None) -> dict:
    """A Git location inherited from a hook must not point these commands at another repository."""
    out = dict(os.environ if env is None else env)
    for k in GIT_LOCATION_VARS:
        out.pop(k, None)
    out["GIT_OPTIONAL_LOCKS"] = "0"
    return out


def git(cwd, *args, env=None, check=True, timeout=600, stdin=None) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *GIT_SAFE, *args], cwd=str(cwd), env=clean_env(env), capture_output=True,
                       timeout=timeout, input=stdin)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])}: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return p


def source_git(source, *args, env=None) -> subprocess.CompletedProcess:
    """The only way into the source's Git: log and ls-files, which read."""
    if args[0] not in ("log", "ls-files"):
        raise ValueError(f"git {args[0]} is not allowed on the source")
    return git(source, *args, env=env, check=False)


def stdout_of(p: subprocess.CompletedProcess) -> str:
    return p.stdout.decode("utf-8", "surrogateescape")


def load_module(name: str, path: Path):
    """Load without writing bytecode: a release must keep matching its manifest."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    was = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = was
    return mod


def load_installer(release: Path):
    return load_module(f"pangea_install_{abs(hash(str(release)))}", release / "install.py")


def load_parser(release: Path):
    """The kernel's own frontmatter parser: what it refuses, the lint refuses."""
    path = release / PARSER
    if not path.is_file():
        raise RuntimeError(f"release has no {PARSER}")
    return load_module(f"pangea_common_{abs(hash(str(release)))}", path).parse_frontmatter


def lines_of(data: bytes) -> list:
    return [ln.strip() for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]


def block_removed(data: bytes) -> bytes:
    return MARKED_BLOCK_RE.sub("", CONFIG_BLOCK_RE.sub("", data.decode("utf-8", "replace"))).encode("utf-8")


def words_of(text: str) -> list:
    return re.findall(r"\w+", text.lower())


OWNER_TOKEN = "pangeaownername"


def owner_forms(owner) -> tuple:
    """The ways a brain writes its owner: the value given and its first word (a two-word name and its first word;
    mac-brain rehearsal on 0.3.61: ten kernel files went to review for the short form alone). Longest first."""
    full = " ".join(str(owner or "").split())
    first = full.split(" ")[0] if " " in full else ""
    return tuple(f for f in (full, first) if len(f) >= 3)


def named(text: str, names) -> str:
    for form in names:
        text = re.sub(r"(?<!\w)" + r"\s+".join(map(re.escape, form.split(" "))) + r"(?!\w)", OWNER_TOKEN, text,
                      flags=re.I)
    return text


def local_lines(old: bytes, kernel: bytes, names=()) -> list:
    """Lines of the old file the kernel text does not say: rewrapped or lightly reworded text is
    not a local rule. Compared by word triples, because line breaks differ between versions; the owner's
    name in any of its forms counts as one word."""
    ktext = words_of(named(kernel.decode("utf-8", "replace"), names))
    vocab, triples = set(ktext), set(zip(ktext, ktext[1:], ktext[2:]))
    extra = []
    for ln in lines_of(old):
        w = words_of(named(ln, names))
        if not w:
            continue
        grams = list(zip(w, w[1:], w[2:]))
        covered = (sum(g in triples for g in grams) / len(grams) >= COVERED) if grams else all(x in vocab for x in w)
        if not covered:
            extra.append(ln)
    return extra


def local_timezone() -> str:
    tz = os.environ.get("TZ", "").lstrip(":")
    if "/" in tz:
        return tz
    try:
        return os.readlink("/etc/localtime").split("zoneinfo/", 1)[1]
    except (OSError, IndexError):
        return "UTC"


def read_block(data: bytes) -> dict:
    text = data.decode("utf-8", "replace")
    m = CONFIG_BLOCK_RE.search(text) or MARKED_BLOCK_RE.search(text)
    try:
        conf = json.loads(m.group(2)) if m else {}
    except ValueError:
        return {}
    return conf if isinstance(conf, dict) else {}


def block_unreadable(data: bytes) -> bool:
    """A config block is there and its JSON does not parse (an empty `{}` block reads fine)."""
    text = data.decode("utf-8", "replace")
    m = CONFIG_BLOCK_RE.search(text) or MARKED_BLOCK_RE.search(text)
    if not m:
        return False
    try:
        return not isinstance(json.loads(m.group(2)), dict)
    except ValueError:
        return True


def users_of(root: Path, target: str, paths) -> list:
    """Files that use target: code naming a module by its stem, anything naming the file itself."""
    name = Path(target).name
    file_pat = re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])")
    stem_pat = re.compile(r"(?<![\w-])" + re.escape(Path(target).stem) + r"(?![\w-])")
    hits = []
    for rel in paths:
        if rel == target or not rel.endswith(SCANNED) or rel.startswith(NO_CODE_ROOTS + HISTORY):
            continue
        pat = stem_pat if target.endswith(CODE) and rel.endswith(CODE) else file_pat
        try:
            text = read_source(root, rel).decode("utf-8", "replace")
        except OSError:
            continue
        if pat.search(text) and not decisions_record(rel, text):
            hits.append(rel)
    return hits


def decisions_record(rel: str, text: str) -> bool:
    """An earlier migration's decisions or settled plan (the shapes carried_decisions reads): it names paths as
    a record, not a use (rehearsal 0.3.64: coach-brain's kept decisions file blocked archiving old tests)."""
    if not rel.endswith(".json"):
        return False
    try:
        doc = json.loads(text)
    except ValueError:
        return False
    return isinstance(doc, dict) and any(isinstance(doc.get(k), dict) for k in ("decisions", "entries"))


GITIGNORE = ".gitignore"
FENCE_RE = re.compile(r"^\s*(```|~~~)")


def heading_key(line: str) -> str:
    """A level-2 heading as a key: numbering, a trailing (who, date) and case do not make it another section."""
    h = re.sub(r"^##\s+", "", line.strip())
    h = re.sub(r"^[\d.§\s]+", "", h)
    h = re.sub(r"\s*\([^)]*\)\s*$", "", h)
    return " ".join(words_of(h))


def md_sections(text: str) -> list:
    """[(key or None, text)]: the part before the first level-2 heading, then one chunk per heading."""
    out, cur, key, fenced = [], [], None, False
    for line in text.splitlines(keepends=True):
        if FENCE_RE.match(line):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            out.append((key, "".join(cur)))
            cur, key = [], heading_key(line) or line.strip()
        cur.append(line)
    out.append((key, "".join(cur)))
    return [x for x in out if x[0] is not None or x[1]]


def own_sections(old: str, kernel: str) -> tuple:
    """(the old file's sections the kernel text lacks, the rest of the old file). A brain fills kernel files
    with its own sections (page types, citation format, folder registry): they travel in the same file."""
    kernel_keys = {k for k, _ in md_sections(kernel) if k}
    own, rest = [], []
    kernel_b = kernel.encode("utf-8")
    for k, chunk in md_sections(old):
        body = chunk.split("\n", 1)[1] if "\n" in chunk else ""
        lines = lines_of(body.encode("utf-8"))
        # A heading the kernel renamed, over the kernel's own old text, is not the brain's: it goes to review.
        kernelish = bool(lines) and len(local_lines(body.encode("utf-8"), kernel_b)) * 2 < len(lines)
        (own if k and k not in kernel_keys and not kernelish else rest).append(chunk)
    return own, "".join(rest)


def with_own_sections(kernel: bytes, own: list) -> bytes:
    text = kernel.decode("utf-8")
    for chunk in own:
        text += ("" if text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n") + chunk
    return text.encode("utf-8")


def ignore_lines(old: bytes, kernel: bytes) -> list:
    have = set(lines_of(kernel))
    return [ln for ln in dict.fromkeys(lines_of(old)) if ln not in have and not ln.startswith("#")]


def settings_object(old: bytes) -> bool:
    try:
        return isinstance(json.loads(old), dict)
    except ValueError:
        return False


def settings_shape(old: bytes) -> bool:
    """A JSON object whose hooks, if any, have the shape the merge reads: {event: [{hooks: [{...}]}]}."""
    try:
        conf = json.loads(old)
    except ValueError:
        return False
    if not isinstance(conf, dict):
        return False
    hooks = conf.get("hooks") or {}
    return isinstance(hooks, dict) and all(
        isinstance(groups, list) and all(
            isinstance(g, dict) and isinstance(g.get("hooks", []), list) and all(isinstance(h, dict) for h in g.get("hooks", []))
            for g in groups)
        for groups in hooks.values())


def classify(rel: str, old, rendered: dict, inst, kernel_skills: set, names=()) -> dict:
    if rel in rendered:
        if inst.is_seed(rel) or rel in BRAIN_LOGS:
            return {"group": "data", "action": "keep"}
        if rel == SETTINGS:
            if not settings_object(old):
                return {"group": "kernel", "action": "review",
                        "why": "not settings as the kernel knows them (not a JSON object): nothing to merge, so its "
                               "deny rules could not be carried; name what covers it (replace, by) or archive it"}
            if not settings_shape(old):  # batch 1, M1: its deny lists still reach the new brain
                return {"group": "kernel", "action": "merge",
                        "why": "its hooks could not be read: the kernel's hooks, the brain's permissions and sandbox "
                               "lists; the original is archived unchanged"}
            return {"group": "kernel", "action": "merge", "why": "kernel hooks, kept guards, the brain's permissions"}
        kernel = rendered[rel]
        if old == kernel:
            return {"group": "kernel", "action": "same"}
        if rel == GITIGNORE:
            extra = ignore_lines(old, kernel)
            if extra:
                return {"group": "kernel", "action": "merge", "ignore_lines": extra,
                        "why": "kernel lines plus this brain's ignore rules"}
            return {"group": "kernel", "action": "replace", "local_lines": []}
        own, rest = [], old
        if rel.endswith(".md"):
            try:
                own, rest_text = own_sections(old.decode("utf-8"), kernel.decode("utf-8"))
                rest = rest_text.encode("utf-8")
            except UnicodeDecodeError:
                own = []
        extra = local_lines(block_removed(rest) if rel == CONFIG else rest,
                            block_removed(kernel) if rel == CONFIG else kernel, names)
        headings = [chunk.splitlines()[0].strip() for chunk in own]
        if (rel == CONFIG or own) and not extra:
            why = "kernel text plus this brain's own sections" if own else "kernel block plus this brain's values"
            return {"group": "kernel", "action": "merge", "why": why, **({"own_sections": headings} if own else {})}
        if not extra or rel.endswith(CODE):
            return {"group": "kernel", "action": "replace", "local_lines": extra}
        return {"group": "kernel", "action": "review", "local_lines": extra, **({"own_sections": headings} if own else {}),
                "why": (f"local lines inside a kernel file: carry them to {LOCAL_RULES} (carry), "
                        "or name the kernel piece that covers them (replace, by)")
                       + ("; its own sections travel in the file with merge, the lines inside kernel sections "
                          "then stay in the source and the note" if own else "")}
    if inst.is_seed(rel) or rel.startswith(DATA_ROOTS):
        return {"group": "data", "action": "keep"}
    for prefix, why in REVIEW_PREFIXES.items():
        if rel.startswith(prefix):
            return {"group": "own", "action": "review", "why": why}
    if OLD_TEST_RE.match(rel):
        return {"group": "own", "action": "review", "why": "old test or runner: stays only if what it tests stays"}
    parts = rel.split("/")
    if rel.startswith(".claude/skills/") and len(parts) > 3 and parts[2] in kernel_skills:
        return {"group": "own", "action": "review",
                "why": "extra file inside a kernel skill: keep it, or name what covers it"}
    return {"group": "own", "action": "keep"}


def destiny(e: dict) -> str:
    return e.get("decision") or e["action"]


def gone_names(entries: dict, rendered: dict) -> dict:
    """{name to look for: the own file that does not come}. A carried rule that names a dropped or archived file
    keeps prescribing it (personal-brain, 2026-11-10: local rules and kept kernel files still ordered memory_ops.py). A
    file name counts alone only when it has a suffix and no file that comes shares it."""
    staying = {posixpath.basename(r) for r in rendered}
    staying |= {posixpath.basename(r) for r, e in entries.items() if destiny(e) not in ("drop", "archive", "leave")}
    out = {}
    for rel, e in entries.items():
        if e["group"] == "own" and destiny(e) in ("drop", "archive"):
            out[rel] = rel
            base = posixpath.basename(rel)
            if "." in base.strip(".") and base not in staying:
                out.setdefault(base, rel)
    return out


def stale_in(text: str, names: dict) -> list:
    """The gone files a text names, by path or file name."""
    return sorted({names[n] for n in names if re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w-])", text)})


def final_to(rel: str, e: dict, name: str):
    d = destiny(e)
    if d == "archive":
        return nfc(archive_path(name, rel))
    if e.get("group") == "instructions":
        to = {"keep": e.get("active"), "inactive": e.get("inactive"), "carry": e.get("inactive"),
              "move": e.get("to")}.get(d)
        return nfc(to) if isinstance(to, str) else None
    to = e.get("to") if d not in ("drop", "leave", "same", "replace", "merge", "carry") else None
    return nfc(to) if isinstance(to, str) else to


def instruction_parts(rel: str) -> list:
    """Indexes of the path's components that a harness reads as instructions."""
    parts = rel.rstrip("/").split("/")
    out = [i for i, p in enumerate(parts) if p in INSTRUCTION_NAMES]
    out += [i for i in range(1, len(parts)) if parts[i - 1] == ".github" and parts[i] in GITHUB_INSTRUCTION_NAMES]
    return sorted(out)


def inactive_rel(rel: str) -> str:
    """The same path with every instruction-named component suffixed, so no harness loads it."""
    parts = rel.split("/")
    for i in instruction_parts(rel):
        parts[i] += INACTIVE
    return "/".join(parts)


def nested_instruction(rel: str) -> bool:
    """In a brain: an instruction path the kernel does not own (below the root, or another harness's at the root)."""
    idx = instruction_parts(rel)
    return bool(idx) and (idx[-1] > 0 or rel.split("/")[0] not in ROOT_KERNEL_INSTRUCTIONS)


def instruction_entry(rel: str, active: str, sha_: str, brain: bool) -> dict:
    inactive = inactive_rel(active) if not brain else inactive_rel(rel)
    if brain:
        return {"group": "instructions", "action": "keep", "to": active, "active": active, "inactive": inactive,
                "sha256": sha_, "why": "instructions for an agent, already active in this brain: they stay active "
                                       "(decision inactive, carry, move or archive to change that)"}
    return {"group": "instructions", "action": "inactive", "to": inactive, "active": active, "inactive": inactive,
            "sha256": sha_, "why": "instructions for an agent in a plain folder: here, inactive, so they never become "
                                   "the brain's rules (keep with a reason, carry, move or archive)"}


def archive_path(name: str, rel: str) -> str:
    return f"archive/from-{name}/{inactive_rel(rel)}"


def note_path(name: str) -> str:
    return archive_path(name, "NOTE.md")


# ---------- the source ----------

def is_brain(source: Path) -> bool:
    real_dir = lambda p: p.is_dir() and not p.is_symlink()  # noqa: E731
    if real_dir(source / ".brain"):
        return True
    agents = source / "AGENTS.md"
    return agents.is_file() and not agents.is_symlink() and (real_dir(source / "journal") or real_dir(source / "wiki"))


def nfc(rel: str) -> str:
    return unicodedata.normalize("NFC", rel)


def read_source(source: Path, rel: str) -> bytes:
    fd = os.open(source / rel, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        return f.read()


def file_sha(source: Path, rel: str):
    """Hash of a source file without following a link; None if it cannot be read."""
    h = hashlib.sha256()
    try:
        fd = os.open(source / rel, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def git_state(source: Path, env=None) -> dict:
    """What `git ls-files` and `git log` say; no repository gives an empty state."""
    p = source_git(source, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", env=env)
    if p.returncode != 0:
        if os.path.lexists(source / ".git"):
            raise Refused("the source's Git folder cannot be read: without it, ignored files cannot be told "
                          f"apart ({p.stderr.decode('utf-8', 'replace').strip()[:200]})")
        return {"ignored": set(), "head": None, "uncommitted": 0, "repo": False}
    ignored = {nfc(r) for r in stdout_of(p).split("\0") if r}
    log = source_git(source, "log", "-1", "--format=%H", env=env)
    head = stdout_of(log).strip() if log.returncode == 0 else ""
    return {"ignored": ignored, "head": head or None, "repo": True, "uncommitted": uncommitted(source, env)}


def blob_id(source: Path, rel: str):
    """Git's id of a file on disk, or None. Worked out here: `ls-files -m` may run a clean filter, which writes."""
    try:
        size = os.lstat(source / rel).st_size
        fd = os.open(source / rel, os.O_RDONLY | os.O_NOFOLLOW)
        h = hashlib.sha1(f"blob {size}\0".encode(), usedforsecurity=False)
        with os.fdopen(fd, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def uncommitted(source: Path, env=None) -> int:
    """Files that differ from the index, or are not in it. A secret name is never opened; a file with a
    clean filter counts as changed: this number is for the owner's eye, and errs on the side of telling."""
    others = source_git(source, "ls-files", "-z", "--others", "--exclude-standard", env=env)
    out = {r for r in stdout_of(others).split("\0") if r}
    for row in stdout_of(source_git(source, "ls-files", "-z", "-s", env=env)).split("\0"):
        if not row:
            continue
        meta, rel = row.split("\t", 1)
        mode, blob = meta.split()[:2]
        if mode in ("160000", "120000") or any(SECRET_RE.match(part) for part in rel.split("/")):
            continue  # a submodule or a link is not a file's content; a secret name is never opened
        if blob_id(source, rel) != blob:
            out.add(rel)
    return len(out)


def excluded_by(rel: str, excludes) -> str | None:
    """The first --exclude glob that matches the path from the source root or its bare name (`*` crosses
    folders), else None."""
    name = rel.rsplit("/", 1)[-1]
    for g in excludes or ():
        if fnmatch.fnmatchcase(rel, g) or fnmatch.fnmatchcase(name, g):
            return g
    return None


def survey(source: Path, brain: bool, ignored: set, excludes=(), repo=True, env=None) -> dict:
    """{path: {kind, left, local, private, size}} for everything on disk, never following a link. A folder left
    as a whole (caches, .git) is one line, with a trailing slash. What Git ignores, and what is too big for it,
    comes along as `private`: the brain uses it (the owner, 2026-11-07: it must work as before). An ignored path
    matching an --exclude glob stays behind, never read (work-brain 2026-11-11: 23 GB of `.tmp`); a glob that
    matches anything Git would keep is refused, so nothing tracked can be lost by it; a folder without Git
    (`repo` False) has nothing Git keeps, and there the owner's glob is the rule."""
    items = {}

    def not_ignored(g: str, rel: str):
        if not repo:
            return
        raise Refused(f"--exclude {g} matches {rel}, which Git does not ignore: exclude only what Git ignores "
                      "(narrow the glob, or add the path to .gitignore first)")
    roots = []  # ignored folders listed whole by Git (an embedded repository): everything inside is private
    packages = []  # ignored package trees (a virtual environment, node_modules): copied whole, no name filter
    ignored_dirs = {r[: i + 1] for r in ignored for i, ch in enumerate(r) if ch == "/"}

    def unreadable(err: OSError):
        raise Refused(f"a folder cannot be read here, and it would vanish from the new brain ({err.filename}): "
                      "run this where it can be read")

    def under(rel: str) -> bool:
        return any(rel.startswith(r) for r in roots)

    def all_ignored(rel: str, path: str) -> bool:
        """Git ignores every file on disk under the folder. It lists ignored files one by one, and an
        embedded repository as its folder; a FIFO or socket it never lists, and none of them comes along."""
        if nfc(rel) + "/" in ignored:
            return True
        if nfc(rel) + "/" not in ignored_dirs:
            return False
        for dp, _, fs in os.walk(path, onerror=live_unreadable, followlinks=False):
            sub = Path(dp).relative_to(source).as_posix()
            for f in fs:
                r = nfc(sub + "/" + f)
                try:
                    mode = os.lstat(os.path.join(dp, f)).st_mode
                except FileNotFoundError:
                    continue  # a live session removed it: it was runtime state
                except OSError:
                    return False  # a stat the sandbox refuses: planned file by file, which knows that case
                if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                    continue
                if r not in ignored and not any(r[: i + 1] in ignored for i, ch in enumerate(r) if ch == "/"):
                    return False
        return True

    def live_unreadable(err: OSError):
        if not isinstance(err, FileNotFoundError):  # vanished under a live session: nothing to read
            unreadable(err)

    def nothing_kept(rel: str, path: str) -> bool:
        """An excluded folder Git keeps nothing in: every file inside ignored, or none at all (an empty
        folder). What cannot be read is never read: there Git's own list of tracked files decides."""
        blocked = []
        for dp, ds, fs in os.walk(path, onerror=blocked.append, followlinks=False):
            sub = Path(dp).relative_to(source).as_posix()
            links = [d for d in ds if os.path.islink(os.path.join(dp, d))]  # a link to a folder is a file to Git
            for f in fs + links:
                r = nfc(sub + "/" + f)
                try:
                    mode = os.lstat(os.path.join(dp, f)).st_mode
                except FileNotFoundError:
                    continue
                except OSError:
                    blocked.append(f)
                    continue
                if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                    continue
                if r not in ignored and not any(r[: i + 1] in ignored for i, ch in enumerate(r) if ch == "/"):
                    return False
        if blocked:  # literal pathspecs; a Git that fails cannot vouch for the folder
            p = source_git(source, "ls-files", "-z", "--", rel + "/", env=env)
            return p.returncode == 0 and not stdout_of(p).strip("\0")
        return True

    def tree_size(path: str) -> int:
        total = 0
        for dp, _, fs in os.walk(path, followlinks=False):
            for f in fs:
                try:
                    st = os.lstat(os.path.join(dp, f))
                except OSError:
                    continue
                total += st.st_size if stat.S_ISREG(st.st_mode) else 0
        return total

    def in_package(rel: str) -> bool:
        return any(rel.startswith(r) for r in packages)

    def left_why(rel: str) -> str | None:
        name = rel.rsplit("/", 1)[-1]
        if "\n" in rel or "\r" in rel:
            return "a line break in the name: no ignore pattern can keep it out of Git"
        if in_package(rel):
            return None  # a CA bundle (cacert.pem) inside an environment is part of it
        if SECRET_RE.match(name):
            return "secret by name"
        if rel in MACHINE_FILES:
            return "local to this machine"
        if CACHE_FILE_RE.match(name):
            return "cache, regenerated by its tool"
        return None

    def private_why(rel: str, size: int) -> str | None:
        if brain and rel.startswith(LOCAL_DIRS):
            return None
        if nfc(rel) in ignored or under(rel):
            return PRIVATE_WHY
        return BIG_WHY if size > MAX_FILE else None

    for dirpath, dirnames, filenames in os.walk(source, onerror=unreadable, followlinks=False):
        base = Path(dirpath).relative_to(source).as_posix()
        prefix = "" if base == "." else base + "/"
        for d in list(dirnames):
            rel, path = prefix + d, os.path.join(dirpath, d)
            why = None
            g = excluded_by(rel, excludes) if excludes else None
            if g:
                link = os.path.islink(path)
                if not (nfc(rel) in ignored or nfc(rel) + "/" in ignored or under(rel)
                        or (not link and nothing_kept(rel, path))):
                    not_ignored(g, rel + "/")
                key = rel if link else rel + "/"
                items[key] = {"kind": "symlink" if link else "dir", "left": f"excluded by --exclude {g}",
                              "local": False, "private": None, "size": 0}
                dirnames.remove(d)
                continue
            if os.path.islink(path):
                pwhy = PRIVATE_WHY if nfc(rel) in ignored or under(rel) else None
                items[rel] = {"kind": "symlink", "left": None if pwhy else "symlink, never followed", "local": False,
                              "private": pwhy, "size": 0}
            elif in_package(rel):
                continue
            elif is_package_dir(path) and (nfc(rel) + "/" in ignored_dirs or nfc(rel) + "/" in ignored or under(rel)):
                roots.append(rel + "/")
                packages.append(rel + "/")
                continue
            elif "\n" in d or "\r" in d:
                why = "a line break in the name: no ignore pattern can keep it out of Git"
            elif d == ".git" and not under(rel):
                why = "Git's own folder: the history stays in the source"
            elif d in CACHE_DIRS:
                why = "cache, regenerated by its tool"
            elif SECRET_RE.match(d):
                why = "secret by name"
            elif rel in MACHINE_DIRS:
                why = "runtime state of the old brain"
            elif brain and rel in VOLATILE_DIRS and (under(rel) or all_ignored(rel, path)):
                items[rel + "/"] = {"kind": "dir", "left": None, "local": False, "private": VOLATILE_WHY,
                                    "volatile": True, "size": tree_size(path)}
            elif nfc(rel) + "/" in ignored:
                roots.append(rel + "/")
                continue
            else:
                continue
            dirnames.remove(d)
            if why:
                items[rel + "/"] = {"kind": "dir", "left": why, "local": False, "private": None, "size": 0}
        for f in filenames:
            rel, path = prefix + f, os.path.join(dirpath, f)
            g = excluded_by(rel, excludes) if excludes else None
            if g:
                if not (nfc(rel) in ignored or under(rel)):
                    not_ignored(g, rel)
                items[rel] = {"kind": "file", "left": f"excluded by --exclude {g}", "local": False,
                              "private": None, "size": 0}
                continue
            try:
                st = os.lstat(path)
            except OSError:  # a sandbox may refuse even a stat of a secret name; any other name waits for a decision
                items[rel] = {"kind": "denied", "local": False,  # inside an environment it is needed: review
                             "left": "secret by name" if SECRET_RE.match(f) and not in_package(rel) else None,
                              "private": None, "size": 0}
                continue
            mode = st.st_mode
            if stat.S_ISLNK(mode):
                left = left_why(rel)
                pwhy = None if left else (PRIVATE_WHY if nfc(rel) in ignored or under(rel) else None)
                items[rel] = {"kind": "symlink", "left": left or (None if pwhy else "symlink, never followed"),
                              "local": False, "private": pwhy, "size": 0}
            elif f == ".git" and not under(rel):
                items[rel] = {"kind": "file", "left": "Git's own pointer: the history stays in the source", "local": False,
                              "private": None, "size": st.st_size}
            elif not stat.S_ISREG(mode):
                items[rel] = {"kind": "special", "left": "not a regular file", "local": False, "private": None, "size": 0}
            else:
                why = left_why(rel)
                pwhy = None if why else private_why(rel, st.st_size)
                items[rel] = {"kind": "file", "left": why, "private": pwhy, "size": st.st_size,
                              "local": bool(brain and not why and not pwhy and rel.startswith(LOCAL_DIRS))}
    return items


def is_package_dir(path) -> bool:
    """A Python virtual environment or a node_modules folder: a tool's own tree, used as it is."""
    return os.path.basename(str(path)) == "node_modules" or os.path.isfile(os.path.join(str(path), "pyvenv.cfg"))


def pinned(item: dict) -> bool:
    """Whether a path pins the plan. What never comes along (secrets, caches, settings.local.json, .DS_Store)
    and working state (handoffs, inboxes, auto memory) change under every live session, and other brains drop
    notes into an inbox: neither can make a plan stale (personal-brain trials, 2026-11-08 and 2026-11-10). Working
    state is copied as it is at apply, and again after the checks."""
    return not (item.get("left") or item.get("local"))


def digest_of(source: Path, items: dict) -> tuple:
    """(digest of what pins the plan, {path: sha} of what comes along). Files left behind are never opened:
    secrets stay unread, and a big ignored dataset costs nothing."""
    h, shas = hashlib.sha256(), {}
    for rel, item in sorted(items.items()):
        if item["kind"] == "symlink":
            sig = "link:" + os.readlink(source / rel)
            if item.get("private"):
                shas[rel] = hashlib.sha256(sig.encode("utf-8", "surrogateescape")).hexdigest()
        elif item["kind"] == "file" and not item["left"]:
            shas[rel] = file_sha(source, rel)
            sig = shas[rel] or "unreadable"
        else:
            sig = item["kind"]
        if not pinned(item):
            continue
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0" + sig.encode("utf-8", "surrogateescape") + b"\0")
    return h.hexdigest(), shas


def scan(source: Path, brain: bool, env=None, excludes=()) -> dict:
    """survey() with the source's own Git view."""
    state = git_state(source, env)
    return survey(source, brain, state["ignored"], excludes, state["repo"], env)


def source_digest(source: Path, env=None, excludes=()) -> str:
    return digest_of(source, scan(source, is_brain(source), env, excludes))[0]


def source_change(source: Path, digest: str, entries: dict, env=None, cap=10, excludes=()):
    """None when the source is as planned, else the detail that names what changed. Without the paths a
    live session and a test or job writing to the source look the same (personal-brain trial on 0.3.60). An --exclude
    glob that now matches what Git keeps (the source's .gitignore changed) is a change too, never a crash."""
    try:
        items = scan(source, is_brain(source), env, excludes)
    except Refused as err:
        return f"the source changed while it was being migrated or checked ({err})"
    now, shas = digest_of(source, items)
    if now == digest:
        return None
    # read then or read now, and not the same: also a file turned link, unreadable turned readable
    # pinned now, or pinned in the plan: a copied file turned link or secret by name is named too
    changed = sorted(r for r in items if r in entries and (pinned(items[r]) or not live_entry(entries[r]))
                     and entries[r].get("sha256") != shas.get(r)
                     and (entries[r].get("sha256") or shas.get(r)))
    added = sorted(r for r in set(items) - set(entries) if pinned(items[r]))
    gone = sorted(r for r in set(entries) - set(items) if entries[r].get("group") not in ("left", "local"))
    parts = []
    for word, paths in (("changed", changed), ("new", added), ("gone", gone)):
        if paths:
            more = f" and {len(paths) - cap} more" if len(paths) > cap else ""
            parts.append(f"{word}: {', '.join(paths[:cap])}{more}")
    where = "; ".join(parts) or "a path never read (left behind, or a link) changed size, time or target"
    return f"the source changed while it was being migrated or checked ({where})"


# ---------- conversion ----------

def page_kind(rel: str):
    if rel in ("wiki/log.md", "memory/log.md"):
        return "log"
    if rel == ".brain/scope.md":
        return "scope"
    if not rel.endswith(".md"):
        return None
    parts = rel.split("/")
    if parts[0] == "wiki" and rel != "wiki/index.md":
        return "wiki"
    if len(parts) == 3 and parts[:2] == ["memory", "insights"]:
        return "memory"
    if len(parts) == 3 and parts[:2] == ["memory", "candidates"]:
        return "candidate"
    if len(parts) == 4 and parts[0] == "journal" and re.fullmatch(r"\d{4}", parts[1]) and re.fullmatch(r"\d{2}", parts[2]):
        return "journal"  # the date tree only: journal/councils/... is the brain's own data, same path
    if parts[0] == "raw" and rel.endswith(".meta.md"):
        return "raw"
    if AGENT_RE.fullmatch(rel):
        return "agent"
    return None


class Context:
    def __init__(self, source: Path, name: str, timezone: str, parse, env):
        self.source, self.name, self.timezone, self.parse, self.env = source, name, timezone, parse, env
        self.today = dt.date.today().isoformat()
        self.raw_copies = {}
        self._dates = {}

    def dates(self, rel: str) -> tuple:
        """(first, last): commits touching the file in the source, else its modification date."""
        if rel not in self._dates:
            p = source_git(self.source, "log", "--format=%as", "--", rel, env=self.env)
            days = stdout_of(p).split() if p.returncode == 0 else []
            if days:
                self._dates[rel] = (days[-1], days[0])
            else:
                day = dt.date.fromtimestamp(os.lstat(self.source / rel).st_mtime).isoformat()
                self._dates[rel] = (day, day)
        return self._dates[rel]


def absent(fm: dict, key: str) -> bool:
    return key not in fm or fm[key] in (None, "", [])


def as_list(v) -> list:
    if v in (None, ""):
        return []
    return v if isinstance(v, list) else [v]


def is_date(v) -> bool:
    try:
        dt.date.fromisoformat(v)
        return True
    except (TypeError, ValueError):
        return False


def slug(rel: str, strip: str) -> str:
    stem = rel[len(strip):] if rel.startswith(strip) else rel
    return re.sub(r"[^a-z0-9]+", "-", stem.removesuffix(".md").removesuffix(".meta").lower()).strip("-") or "page"


def mapped_status(rel: str, fm: dict, kind: str, table: dict, default: str, status) -> str | None:
    """The status to write, or None if the page's stays. Outside the schema and the table: review."""
    allowed = STATUSES_BY_KIND[kind]
    if status is not None:
        return status
    old = fm.get("status")
    if old in allowed:
        return None
    if old in (None, ""):
        return default
    new = table.get(str(old).lower())
    if new is None:
        raise NeedsReview(f"status {old!r} is outside the schema ({', '.join(allowed)}) and has no entry in the table: "
                          "give it one (decision convert, status) or archive it")
    return new


def wiki_fields(rel, fm, body, ctx, status):
    u, flags = {}, []
    first, last = ctx.dates(rel)
    if absent(fm, "id"):
        u["id"] = slug(rel, "wiki/")
    if absent(fm, "title"):
        m = re.search(r"^#\s+(.+?)\s*$", body, re.M)
        u["title"] = m.group(1) if m else Path(rel).stem
    if absent(fm, "type"):
        u["type"] = "unassigned"
        flags.append("type unassigned")
    new = mapped_status(rel, fm, "wiki", WIKI_STATUS_TABLE, "emergent", status)
    if new is not None:
        u["status"] = new
    srcs = as_list(fm.get("sources"))
    if new in ("validated", "canonical") or (new is None and fm.get("status") in ("validated", "canonical")):
        if not any(isinstance(s, str) and s.startswith("raw/") for s in srcs):
            u["status"] = "emergent"  # the schema: validated and above need a raw/ source
            flags.append(f"status {fm.get('status')!r} has no raw/ source: emergent until one is named")
    if not srcs:
        u["sources"] = ["inference"]
        flags.append("no sources recorded: marked inference")
    if absent(fm, "created_at"):
        u["created_at"] = first
    if absent(fm, "updated_at"):
        u["updated_at"] = last
    upd = str(u.get("updated_at") or fm.get("updated_at") or "")
    if absent(fm, "review_due_at") and is_date(upd):  # the lint's window (schema § Freshness); personal-brain, 2026-11-10
        days = 30 if (u.get("type") or fm.get("type")) in ("entity", "change") else 90
        u["review_due_at"] = (dt.date.fromisoformat(upd) + dt.timedelta(days=days)).isoformat()
    if fm.get("sensitivity") not in SENSITIVITY:
        u["sensitivity"] = "private"
        flags.append("sensitivity not stated: private, never guessed")
    return u, flags


def memory_fields(rel, fm, body, ctx, status):
    u, flags = {}, []
    first, last = ctx.dates(rel)
    if absent(fm, "id"):
        u["id"] = slug(rel, "memory/insights/")
    if fm.get("type") not in MEMORY_TYPES:
        u["type"] = "context"
        flags.append("memory type not stated: context")
    new = mapped_status(rel, fm, "memory", MEMORY_STATUS_TABLE, "confirmed", status)
    if new is not None:
        u["status"] = new
    if absent(fm, "scope"):
        u["scope"] = "migrated"
    if fm.get("confidence") not in MEMORY_CONFIDENCE:
        u["confidence"] = "low"
    if absent(fm, "sources"):
        u["sources"] = [f"migrated-from:{ctx.name}/{rel}"]
    if absent(fm, "created_at"):
        u["created_at"] = first
    if "reviewed_at" not in fm:
        u["reviewed_at"] = last
    if not is_date(fm.get("review_due_at")):
        # From the last review and the kernel cadence (memory-policy: confirmed +90 days), never
        # the migration date, which made every old memory due at once (personal-brain/ob-023).
        base = next((str(d) for d in (fm.get("reviewed_at"), u.get("reviewed_at"), last) if is_date(str(d))),
                    ctx.today)
        u["review_due_at"] = (dt.date.fromisoformat(base) + dt.timedelta(days=MEMORY_REVIEW_DAYS)).isoformat()
    if fm.get("sensitivity") not in SENSITIVITY:
        u["sensitivity"] = "private"
        flags.append("sensitivity not stated: private, never guessed")
    if fm.get("trust") not in MEMORY_TRUST:
        u["trust"] = "agent-written"
        flags.append("origin not stated: trust agent-written")
    return u, flags


def journal_fields(rel, fm, body, ctx, status):
    stem = Path(rel).stem
    if not is_date(stem):
        raise Unconvertible("a journal page in the date tree must be named by its date")
    if "date" in fm and str(fm["date"]) != stem:
        raise Unconvertible(f"its date {fm['date']!r} is not its name")
    u = {}
    if "date" not in fm:
        u["date"] = stem
    if "timezone" not in fm:
        u["timezone"] = ctx.timezone
    new = mapped_status(rel, fm, "journal", JOURNAL_STATUS_TABLE, "closed", status)
    if new is not None:
        u["status"] = new
    if "opened_at" not in fm:
        u["opened_at"] = None
    if (new or fm.get("status")) == "closed" and absent(fm, "closed_at"):
        u["closed_at"] = ctx.dates(rel)[1]
    elif "closed_at" not in fm:
        u["closed_at"] = None
    if "schema_version" not in fm:
        u["schema_version"] = 1
    return u, []


def raw_fields(rel, fm, body, ctx, status):
    u, flags = {}, []
    copies = ctx.raw_copies.get(nfc(rel), [])
    if absent(fm, "id"):
        u["id"] = slug(rel, "raw/")
    if absent(fm, "title"):
        u["title"] = Path(rel).name.removesuffix(".meta.md")
    if absent(fm, "origin"):
        u["origin"] = f"migrated-from:{ctx.name}/{rel}"
    if absent(fm, "acquired_at"):
        u["acquired_at"] = ctx.dates(rel)[0]
    if fm.get("classification") not in SENSITIVITY:
        u["classification"] = "private"
        flags.append("classification not stated: private, never guessed")
    pointer = fm.get("pointer_only")
    if pointer not in (True, False):
        pointer = not copies
        u["pointer_only"] = pointer
    if pointer is False:
        shas = {Path(c).name: file_sha(ctx.source, c) for c in copies}
        if not shas or None in shas.values():
            raise Unconvertible("pointer_only false, and there is no local copy to hash")
        if len(set(shas.values())) > 1 or not absent(fm, "copies"):
            # Several files share the stem (profile.csv, profile.jpg): one record, one hash per copy.
            listed = copies_of(fm)
            if listed and listed != shas:
                raise Unconvertible("its copies list does not match the files beside it: raw modified?")
            if not listed:
                u["copies"] = copies_field(shas)
                flags.append(f"several files share this record: {', '.join(sorted(shas))}; one hash each in copies")
        elif absent(fm, "sha256"):
            u["sha256"] = shas.popitem()[1]
        elif fm["sha256"] != next(iter(shas.values())):
            raise Unconvertible("its sha256 is not the sha256 of its copy: raw modified?")
    return u, flags


def copies_field(shas: dict) -> list:
    return [f"{name}={digest}" for name, digest in sorted(shas.items())]


def copies_of(fm: dict) -> dict:
    return dict(str(x).partition("=")[::2] for x in as_list(fm.get("copies")))


def scope_fields(rel, fm, body, ctx, status):
    if not absent(fm, "status"):
        return {}, []
    return {"status": "not-defined"}, ["scope has no status: not-defined, run define-scope or set it"]


def agent_fields(rel, fm, body, ctx, status, head=""):
    """An own agent as the kernel's lint wants it (personal-brain trial on 0.3.59, 2026-11-09): agent memory needs Write
    and Edit in its tools (migration 0062), the model is explicit. What it did before stays what it does: writes
    the owner never gave come with agent-guard's --memory-only guard, which keeps them in its memory (code review
    2026-11-09: an added write never goes unguarded)."""
    updates, flags = {}, []
    tools = fm.get("tools")
    if isinstance(tools, str) and tools.strip():
        have = [x.strip() for x in tools.split(",") if x.strip()]
        add = [x for x in ("Write", "Edit") if x not in have] if not absent(fm, "memory") else []
        if add:
            updates["tools"] = ", ".join(have + add)
            if not WRITERS & set(have) and not guarded(fm):  # writes the owner never gave: kept in its memory
                stem = rel[len(".claude/agents/"):-len(".md")]
                guard = {"matcher": "*", "hooks": [{
                    "type": "command", "timeout": 30,
                    "command": f'python3 -B "$CLAUDE_PROJECT_DIR"/.claude/hooks/agent-guard.py {stem} --memory-only'}]}
                own = fm.get("hooks")
                one_line = re.search(r"(?m)^hooks:[ \t]*\{.*\}[ \t]*$", head)  # set_fields swaps one line only
                if absent(fm, "hooks"):
                    updates["hooks"] = {"PreToolUse": [guard]}
                elif isinstance(own, dict) and one_line and isinstance(own.get("PreToolUse", []), list):
                    updates["hooks"] = {**own, "PreToolUse": list(own.get("PreToolUse", [])) + [guard]}
                else:  # hooks the migration cannot rewrite in place: no unguarded writes, the lint will say so
                    del updates["tools"]
                    flags.append("agent memory needs Write and Edit, not added: its hooks are written over several "
                                 "lines and no PreToolUse guard keeps the writes in its memory; add Write, Edit and "
                                 f"`agent-guard.py {stem} --memory-only` to its PreToolUse hooks")
    elif absent(fm, "tools"):
        flags.append("no tools listed: it inherits every tool; list only what it needs (brain_lint wants them)")
    else:
        flags.append("tools written as a list: left as they were; agent memory needs Write and Edit among them")
    if absent(fm, "model"):
        updates["model"] = "inherit"
    return updates, flags


FIELD_RULES = {"wiki": wiki_fields, "memory": memory_fields, "journal": journal_fields, "raw": raw_fields,
               "scope": scope_fields, "agent": agent_fields}


def scalar(v) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./+@-]*(:[A-Za-z0-9_./+@-]+)*", v) and not re.fullmatch(r"-?\d+", v):
        return v
    return json.dumps(v, ensure_ascii=False)


def field_lines(key: str, v) -> str:
    if isinstance(v, dict):
        return f"{key}: {json.dumps(v, ensure_ascii=False)}"
    if isinstance(v, list):
        return f"{key}:\n" + "\n".join(f"  - {scalar(x)}" for x in v)
    return f"{key}: {scalar(v)}"


def set_fields(text: str, updates: dict) -> str:
    """Only the frontmatter changes: what follows it is the same string, byte for byte."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return "---\n" + "\n".join(field_lines(k, v) for k, v in updates.items()) + "\n---\n" + text
    block = m.group(1)
    added = []
    for key, v in updates.items():
        line = re.compile(rf"^{re.escape(key)}:.*$", re.M)
        if line.search(block):
            block = line.sub(lambda _: field_lines(key, v), block, count=1)
        else:
            added.append(field_lines(key, v))
    if added:
        block = block + "\n" + "\n".join(added)
    return "---\n" + block + text[m.end(1):]


def body_of(text: str) -> str:
    m = FRONTMATTER_RE.match(text)
    return text[m.end():] if m else text


def check_converted(kind: str, rel: str, fm: dict) -> None:
    """What the lint would still refuse goes to the archive."""
    if kind == "wiki":
        missing = [k for k in WIKI_FIELDS if absent(fm, k)]
        if missing:
            raise Unconvertible(f"still missing {', '.join(missing)}")
        if isinstance(fm.get("review_due_at"), str) and not is_date(fm["review_due_at"]):
            raise Unconvertible(f"invalid review_due_at {fm['review_due_at']!r}")
    elif kind == "memory":
        if fm.get("status") == "superseded" and not fm.get("superseded_by"):
            raise Unconvertible("superseded, and nothing says by what")
    elif kind == "raw":
        missing = [k for k in RAW_FIELDS if k not in fm]
        if missing:
            raise Unconvertible(f"still missing {', '.join(missing)}")
    elif kind == "journal":
        missing = [k for k in JOURNAL_FIELDS if k not in fm]
        if missing:
            raise Unconvertible(f"still missing {', '.join(missing)}")


def convert_log(rel: str, text: str) -> tuple:
    """An append-only log always travels (coach-brain, 2026-11-07: two logs archived for one odd heading). A
    heading in a near form is rewritten; one in no known form, a template line say, becomes a level-3
    heading with the same text, which the lint does not read as an entry. Every change is listed."""
    strict = MEMORY_LOG_RE if rel == "memory/log.md" else WIKI_LOG_RE
    out, changes = [], []
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if not bare.startswith("## ") or strict.match(bare):
            out.append(line)
            continue
        m = LOOSE_LOG_RE.match(bare)
        fixed = ""
        if m:
            op = m.group(2).lower()
            op = MEMORY_OP_TABLE.get(op, op) if strict is MEMORY_LOG_RE else op
            fixed = f"## [{m.group(1)}] {op} | {m.group(3)}"
        if strict.match(fixed):
            out.append(fixed + line[len(bare):])
            changes.append(f"heading {bare[:60]!r}")
        else:
            out.append("#" + line)
            changes.append(f"heading in no known form, now level 3: {bare[:60]!r}")
    return "".join(out), changes


def convert(kind: str, rel: str, data: bytes, ctx: Context, status=None) -> tuple:
    """(new bytes, what changed, what the owner should look at). Raises Unconvertible or NeedsReview."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Unconvertible("not UTF-8")
    if kind == "log":
        new, changes = convert_log(rel, text)
        return new.encode("utf-8"), changes, []
    if text.startswith(("---\r\n", "﻿")):
        raise Unconvertible("frontmatter with CRLF line ends or a byte order mark")
    if text.startswith("---\n") and not FRONTMATTER_RE.match(text):
        raise Unconvertible("frontmatter that never closes")
    try:
        fm, _ = ctx.parse(text)
    except Exception as exc:  # the parser's own error: it is what the lint would say
        raise Unconvertible(f"invalid frontmatter ({exc})")
    fm = fm or {}
    extra = {"head": text[:len(text) - len(body_of(text))]} if kind == "agent" else {}
    updates, flags = FIELD_RULES[kind](rel, fm, body_of(text), ctx, status, **extra)
    changes = [f"{k}: {fm[k]!r} -> {v!r}" if k in fm else f"{k}: added {v!r}" for k, v in updates.items()]
    new = set_fields(text, updates) if updates else text
    try:
        check_converted(kind, rel, ctx.parse(new)[0] or {})
    except Unconvertible:
        raise
    except Exception as exc:
        raise Unconvertible(f"invalid frontmatter after conversion ({exc})")
    if body_of(new) != body_of(text):
        raise Unconvertible("the conversion would change the body")
    try:
        return new.encode("utf-8"), changes, flags
    except UnicodeError:
        raise Unconvertible("a value cannot be written as UTF-8")


def same_body(kind: str, old: bytes, new: bytes) -> bool:
    if kind == "log":
        rest = lambda b: [ln for ln in b.splitlines(keepends=True) if not ln.startswith((b"## ", b"### "))]  # noqa: E731
        return rest(old) == rest(new)
    return body_of(old.decode("utf-8")) == body_of(new.decode("utf-8"))


def to_archive(rel: str, e: dict, name: str, why: str) -> dict:
    return {"group": "archive", "action": "archive", "to": archive_path(name, rel), "why": why,
            **({"sha256": e["sha256"]} if "sha256" in e else {})}


# A path inside another folder (projects/x/files/.claude/..., ~/.claude/...) is not this brain's; `}/` (as in
# ${CLAUDE_PROJECT_DIR}/.claude/...) and a quote are.
TESTED_PATH_RE = re.compile(r"(?<![\w.~-]/)(?<![\w.])\.claude/(?:hooks|skills)/[\w./-]*[\w-]")
TESTED_JOIN_RE = re.compile(r'"\.claude"\s*([,/])\s*"(hooks|skills)"((?:\s*[,/]\s*"[\w.-]+")*)')
OWN_GROUPS = ("own", "data")


def kernel_pieces_tested(data: bytes, rendered: dict, entries: dict) -> list:
    """The kernel scripts an old test names, when it names nothing of this brain's own; else []. Named: a literal
    ".claude/hooks/x.py" path, os.path.join(..., ".claude", "hooks", "x.py") or ROOT / ".claude" / "hooks" /
    "x.py", files or folders (a scripts folder put on sys.path). A named own file, or a named folder holding
    one, keeps the test (code-reviewer 2026-11-16); bare .claude/hooks and .claude/skills say nothing (a
    fixture makes them). Names that exist nowhere are fixtures. Rehearsal 0.3.64."""
    text = data.decode("utf-8", "replace")
    named = {p.rstrip("/.") for p in TESTED_PATH_RE.findall(text)}
    for _, top, rest in TESTED_JOIN_RE.findall(text):
        named.add("/".join([".claude", top] + re.findall(r'"([\w.-]+)"', rest)))
    kernel = set()
    for p in named - {".claude/hooks", ".claude/skills"}:
        if p in entries and entries[p].get("group") in OWN_GROUPS and p not in rendered:
            return []
        if any(r.startswith(p + "/") and e.get("group") in OWN_GROUPS and r not in rendered
               for r, e in entries.items()):
            return []
        if p in rendered and p.endswith((".py", ".sh")):
            kernel.add(p)
    return sorted(kernel)


def old_test_kernel_pieces(source: Path, rel: str, rendered: dict, entries: dict) -> list:
    try:
        return kernel_pieces_tested(read_source(source, rel), rendered, entries)
    except OSError:  # gone or swapped since the survey: no automatic archive
        return []


# adopt.py's working files (adopt.py went in 0.3.53): kept as history, never carried (rehearsal 0.3.64).
ADOPT_SCAFFOLDING = (".brain/adopt-plan.json", ".brain/adopt-sections/")


def convert_entries(entries: dict, ctx: Context) -> None:
    for rel, e in sorted(entries.items()):
        if e["group"] in ("own", "data") and e["action"] == "keep" and (
                rel == ADOPT_SCAFFOLDING[0] or rel.startswith(ADOPT_SCAFFOLDING[1])):
            entries[rel] = to_archive(rel, e, ctx.name, "working files of the retired adopt.py: history, not carried")
            continue
        if e["group"] != "data" or e["action"] != "keep":
            continue
        kind = page_kind(rel)
        if kind == "candidate":
            entries[rel] = to_archive(rel, e, ctx.name, "memory/candidates/ is retired: nothing rewrites it into insights")
        elif kind and kind != "raw":
            apply_conversion(rel, kind, entries, ctx)


def apply_conversion(rel: str, kind: str, entries: dict, ctx: Context) -> None:
    e = entries[rel]
    data = read_source(ctx.source, rel)
    try:
        new, changes, flags = convert(kind, rel, data, ctx)
    except NeedsReview as exc:
        e.update(action="review", why=str(exc))
        return
    except Unconvertible as exc:
        users = linked_from(ctx.source, entries, rel, ctx) if rel.startswith("wiki/") else []
        if users:  # rehearsal 2026-11-21: archived in silence, the pages linking to it broke
            e.update(action="review", why=f"cannot be converted: {exc}; linked from {', '.join(users)}: fix it in "
                                          "the source and plan again, or archive it (those links then break)")
        else:
            entries[rel] = to_archive(rel, e, ctx.name, f"cannot be converted: {exc}")
        return
    if new != data:
        e.update(action="convert", changes=changes, why="format converted; the body stays byte for byte")
    if flags:
        e["to_review"] = flags


def link_index(source: Path, entries: dict) -> dict:
    """{target path: [coming Markdown pages whose relative links point at it]}, read once per pass."""
    index = {}
    for other, e in sorted(entries.items()):
        if not other.endswith(".md") or e.get("group") not in ("data", "own"):
            continue
        try:
            text = read_source(source, other).decode("utf-8")
        except (OSError, UnicodeError):
            continue
        seen = set()
        for m in MD_LINK_RE.finditer(text):
            path = m.group(1).partition("#")[0]
            if path and not path.startswith("/") and not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", path):
                to = nfc(posixpath.normpath(posixpath.join(posixpath.dirname(other), path)))
                if to not in seen:
                    seen.add(to)
                    index.setdefault(to, []).append(other)
    return index


def linked_from(source: Path, entries: dict, rel: str, ctx=None) -> list:
    """The coming Markdown pages whose relative links point at rel. With a Context the index is built once and
    kept on it (review 2026-11-21: one read of every page per unconvertible page was O(U*N))."""
    index = getattr(ctx, "_link_index", None) if ctx is not None else None
    if index is None:
        index = link_index(source, entries)
        if ctx is not None:
            ctx._link_index = index
    return [o for o in index.get(rel, []) if o != rel and (entries.get(o) or {}).get("group") in ("data", "own")]


def raw_record(rel: str, copies: list, ctx: Context) -> str:
    updates = {"id": slug(rel, "raw/"), "title": Path(rel).name.removesuffix(".meta.md"),
               "origin": f"migrated-from:{ctx.name}/{copies[0]}", "acquired_at": ctx.dates(copies[0])[0],
               "classification": "private", "pointer_only": False}
    shas = {Path(c).name: file_sha(ctx.source, c) for c in copies}
    if len(set(shas.values())) == 1:
        updates["sha256"] = shas[Path(copies[0]).name]
    else:
        updates["copies"] = copies_field(shas)
    return set_fields("", updates)


def convert_raw(entries: dict, ctx: Context) -> dict:
    """The lint wants a <stem>.meta.md record beside each raw file. A raw file itself never changes:
    a missing record is added; what no record can describe goes to the archive. {path: new record}"""
    created = {}
    groups = {}
    for rel, e in sorted(entries.items()):
        private = e["group"] == "private" and not e.get("link")
        if not rel.startswith("raw/") or not (private or (e["group"] == "data" and e["action"] == "keep")):
            continue
        folder, name = rel.rsplit("/", 1)
        if name == ".gitkeep" or name.endswith(".meta.md") or MANIFEST_RE.match(name):
            continue  # a manifest of its folder travels with it; the lint checks its hashes
        stem = name.rsplit(".", 1)[0]
        if "." not in name:  # a glob character in the stem is fine: the lint escapes it (0.3.58)
            if private:
                continue  # never committed, so never archived: the note lists it, the lint names it
            entries[rel] = to_archive(rel, e, ctx.name, "the lint finds a raw file's record by its <stem>.*: this name cannot have one")
            continue
        groups.setdefault(nfc(f"{folder}/{stem}.meta.md"), []).append(rel)
    ctx.raw_copies = groups
    for rel, e in sorted(entries.items()):
        if page_kind(rel) == "raw" and e["group"] == "data" and e["action"] == "keep":
            apply_conversion(rel, "raw", entries, ctx)
            if entries[rel]["group"] == "archive":
                for c in groups.pop(nfc(rel), []):
                    entries[c] = to_archive(c, entries[c], ctx.name, f"its record {rel} goes to the archive")
    spelled = {nfc(rel) for rel in entries}
    for meta, copies in sorted(groups.items()):
        if meta in spelled:
            continue
        created[meta] = raw_record(meta, copies, ctx)
    return created


def own_capability(rel: str, e: dict, rendered: dict):
    """(kind, name) of an own agent or skill that arrives at its own path; else None."""
    if e["group"] != "own" or destiny(e) not in ("keep", "convert") or e.get("to") != rel or rel in rendered:
        return None
    if AGENT_RE.fullmatch(rel):
        return "agent", rel[len(".claude/agents/"):-len(".md")]
    m = OWN_SKILL_RE.fullmatch(rel)
    return ("skill", m.group(1)) if m else None


def mentioned(name: str, text: str) -> bool:
    """drift_lint's test: the name stands alone in the capability map (`cap-<name>` counts)."""
    return re.search(rf"(?<![\w]){re.escape(name)}(?![\w-])", text) is not None


WRITERS = {"Bash", "Write", "Edit"}


def guarded(fm: dict) -> bool:
    """A PreToolUse hook command runs a script in .claude/hooks/ (brain_lint's test)."""
    hooks = fm.get("hooks") if isinstance(fm.get("hooks"), dict) else {}
    return re.search(r"\.claude/hooks/[\w.-]+\.py", json.dumps(hooks.get("PreToolUse") or "")) is not None


def agent_card(stem: str, rel: str, fm: dict, ctx: Context) -> str:
    """The card the lint wants beside an own agent that came without one: read from its frontmatter, never
    guessed; what only the owner knows (purpose, limits, evals) is left to write."""
    tools = {x.strip() for x in str(fm.get("tools") or "").split(",")}
    fields = {"agent_id": stem, "status": "active", "version": "0.1.0", "agent_file": rel,
              "model": str(fm.get("model") or "inherit"), "agent_memory": str(fm.get("memory") or "none"),
              "evals": "none yet: card written by the migration",
              "created_at": ctx.dates(rel)[0], "created_by": "migration"}
    if tools & WRITERS and not guarded(fm):  # only an owner's own grant: writes the migration adds get a guard
        fields["guard"] = ("none — it came with Bash/Write/Edit and no PreToolUse guard, and works as before; "
                           "add one or state why none is needed")
    desc = " ".join(str(fm.get("description") or "").split())
    return (set_fields("", fields) + f"\n# Agent card: {stem}\n\n"
            "Written by the Pangea migration: the agent came without a card. The fields above are "
            "read from its frontmatter; purpose, limits and evals are the owner's to complete "
            "(`.brain/contracts/agent-contract.md`).\n\n"
            f"```yaml\npurpose: {scalar(desc)}\ntools: {scalar(str(fm.get('tools') or 'inherited'))}\n```\n")


def adapt_own(entries: dict, ctx: Context, rendered: dict) -> tuple:
    """The brain's own agents and skills fit the kernel by the migration's hand, never the owner's (the owner,
    2026-11-09: the migration takes charge of the brain's own components). Own agents get the fields the lint
    wants (converted: the body stays byte for byte) and a card when they had none; own agents and skills the
    kernel's capability map does not name get a row. ({card path: text}, [rows])"""
    cards, rows = {}, []
    kernel_map = rendered.get(CAPABILITY_MAP, b"").decode("utf-8", "replace")
    for rel in sorted(entries):
        e = entries[rel]
        own = own_capability(rel, e, rendered)
        if not own:
            continue
        kind, name = own
        try:
            data = read_source(ctx.source, rel)
            text = data.decode("utf-8")
            fm = ctx.parse(text)[0] or {}
        except Exception as exc:  # the parser's own error, or an unreadable file: the lint will name it
            e["to_review"] = e.get("to_review", []) + [f"own {kind} left as it was: {exc}"]
            continue
        if kind == "agent" and not FRONTMATTER_RE.match(text):
            e["to_review"] = e.get("to_review", []) + [
                "own agent without frontmatter: no harness loads it as an agent; give it name, description, tools "
                "and model, or move it out of .claude/agents/"]
        elif kind == "agent":
            try:
                new, changes, flags = convert("agent", rel, data, ctx)
            except (Unconvertible, NeedsReview) as exc:
                e["to_review"] = e.get("to_review", []) + [f"own agent left as it was: {exc}"]
                continue
            if new != data:
                e.update(action="convert", changes=changes,
                         why="own agent fitted to the kernel's lint; the body stays byte for byte")
            if flags:
                e["to_review"] = e.get("to_review", []) + flags
            fm = ctx.parse(new.decode("utf-8"))[0] or {}
            card = f".brain/agents/{name}.md"
            if card not in entries and card not in rendered:
                cards[card] = agent_card(name, rel, fm, ctx)
        if not mentioned(name, kernel_map):
            desc = " ".join(str(fm.get("description") or "").split()).replace("|", "/")
            short = desc if len(desc) <= 160 else desc[:157].rstrip() + "..."
            rows.append({"name": name, "kind": kind, "path": rel,
                         "row": f"| cap-{name} | {short or name} | own {kind} `{name}` | not assessed yet | — | — | "
                                f"brought by the migration from {ctx.name} | — |"})
    return cards, rows


# ---------- the plan ----------

def rendered_folders(rendered: dict) -> set:
    return {"/".join(p.split("/")[:i]) for p in rendered for i in range(1, p.count("/") + 1)}


def brain_entry(rel: str, source: Path, rendered: dict, folders: set, inst, kernel_skills: set, name: str, sha_: str,
                names=()) -> dict:
    spelled = {p.lower(): p for p in (*rendered, *folders)}
    if rel == LOCK:
        return {"group": "kernel", "action": "replace", "to": rel, "why": "the installer writes this brain's own lock",
                "sha256": sha_}
    parts = rel.split("/")
    blocked = rel in folders or any("/".join(parts[:i]) in rendered for i in range(1, len(parts)))
    for i in range(1, len(parts) + 1):  # on a case-insensitive disk `agents.md` would overwrite AGENTS.md
        prefix = "/".join(parts[:i])
        blocked = blocked or (prefix not in spelled.values() and prefix.lower() in spelled)
    if rel == MIGRATED or blocked:
        why = "the tool writes its own record here" if rel == MIGRATED else "the kernel has a folder or a file in the way"
        return to_archive(rel, {"sha256": sha_}, name, f"cannot be placed: {why}")
    old = read_source(source, rel) if rel in rendered and not inst.is_seed(rel) else None
    e = classify(rel, old, rendered, inst, kernel_skills, names)
    e.setdefault("why", WHY.get((e["group"], e["action"]), ""))
    return {**e, "to": rel, "sha256": sha_}


def ancestors(rel: str) -> list:
    parts = rel.rstrip("/").split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def per_source_to(rel: str, e: dict, name: str, rendered: dict):
    """With several sources: where a brain's one-per-brain file goes (its seeds, logs, history, journal; its
    working state under a from-<name> folder), or None when it is shared knowledge and keeps its path."""
    to = e.get("to")
    if e["group"] == "local" and isinstance(to, str):
        prefix = next((p for p in LOCAL_DIRS if to.startswith(p)), None)
        return f"{prefix}from-{name}/{to[len(prefix):]}" if prefix else None
    if e["group"] not in ("data", "own", "private") or to != rel:
        return None
    one_per_brain = ((e["group"] == "data" and rel in rendered) or rel.startswith("journal/")
                     or (rel.startswith(HISTORY) and not rel.startswith(".claude/")))
    return f"projects/{name}/brain/{rel}" if one_per_brain else None


def foreign_profile_skills(entries: dict, release: Path, kernel_skills: set, profile) -> None:
    """A skill that only another release profile ships (career, tasks of the personal profile in a work brain:
    work-brain 2026-11-11), and its golden eval, go to review instead of coming along unasked."""
    root = Path(release) / "profiles"
    owner = {}
    for d in sorted(root.glob("*/files/.claude/skills/*")) if root.is_dir() else []:
        if d.is_dir() and d.name not in kernel_skills:
            owner.setdefault(d.name, d.parents[3].name)
    for rel, e in entries.items():
        parts = rel.split("/")
        if rel.startswith(".claude/skills/") and len(parts) > 3:
            skill = parts[2]
        elif rel.startswith(".brain/evals/golden/") and len(parts) == 4 and rel.endswith(".md"):
            skill = parts[3][:-3]
        else:
            continue
        if skill in owner and e.get("group") == "own" and e.get("action") == "keep":
            e.update(action="review", why=(f"a skill of the {owner[skill]} profile; this brain is "
                                           f"{profile or 'base'}: keep it (decision keep, reason) or leave it"))


def created_label(rel: str) -> str:
    if rel.startswith(".brain/agents/"):
        return "a new agent card"
    return "the ingest queue" if rel.endswith("/" + INGEST_QUEUE) else "a new raw record"


# ---------- a plain folder on the three layers (the owner, 2026-11-10; 0.3.64) ----------

PLAIN_CODE = CODE + (".ipynb", ".r", ".jl", ".m", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".c", ".h",
                     ".cc", ".cpp", ".hpp", ".go", ".rs", ".java", ".kt", ".swift", ".rb", ".pl", ".lua", ".scala")
PLAIN_MARKERS = frozenset({"pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "environment.yml",
                           "Pipfile", "package.json", "Cargo.toml", "go.mod", "Makefile", "CMakeLists.txt",
                           "DESCRIPTION", "Project.toml"})
INGEST_QUEUE = "ingest-queue.md"
PLAIN_CONFIG = {".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".conf"}  # read beside code for names
CODE_READ_MAX = 1024 * 1024  # bytes of one code file read for the names of the folders it uses


def is_code(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return name in PLAIN_MARKERS or name.lower().endswith(PLAIN_CODE)


def rawable(rel: str) -> bool:
    """A file the kernel's lint can give a record: a <stem>.<ext> name, nothing hidden on its path, not a
    record or a manifest itself. The rest stays with the projects copy."""
    parts = rel.split("/")
    name = parts[-1]
    if any(p.startswith(".") for p in parts) or "." not in name or name.endswith(".meta.md"):
        return False
    return not MANIFEST_RE.match(name)


def plain_layout(source: Path, items: dict, jobs: list) -> dict:
    """Where a plain folder's files go. A root with code or a project marker, a folder a scheduled job
    runs from, or code too big to read in full stays one project. Otherwise each top-level folder with
    code anywhere is a project, the others (and the root files, "") are sources for raw/, unless the
    code or a config beside it names them: as a path (`notes/`) or a quoted name (`"notes"`), and root
    files by their name (`keep`). What the code reads stays beside it, so it works as before (the owner,
    2026-11-07; review 2026-11-16). Hidden folders stay in projects."""
    files = [rel for rel, it in items.items() if not it["left"] and not it.get("private") and it["kind"] == "file"]
    if jobs or any("/" not in rel and is_code(rel) for rel in files):
        return {"whole": True}
    tops = {rel.split("/")[0] if "/" in rel else "" for rel in files}
    coded = {rel.split("/")[0] for rel in files if "/" in rel and is_code(rel)}
    texts = []
    for rel in files:
        top = rel.split("/")[0] if "/" in rel else ""
        config = top in coded and Path(rel).suffix.lower() in PLAIN_CONFIG
        if not (is_code(rel) or config):
            continue
        if items[rel].get("size", 0) > CODE_READ_MAX:
            if is_code(rel):
                return {"whole": True}  # cannot see all it names: never guess
            continue
        try:
            texts.append(read_source(source, rel))
        except OSError:
            pass

    def code_names(name: str, as_file: bool) -> bool:
        n = re.escape(name.encode("utf-8"))
        pats = [rb"(?<![\w.-])" + n + rb"[/\\]"]
        if not as_file:
            pats.append(rb"[\"']" + n + rb"[\"']")
        else:
            pats.append(rb"(?<![\w.-])" + n + rb"(?![\w.-])")
        return any(re.search(pat, x) for pat in pats for x in texts)

    used = {t for t in tops - coded if t and code_names(t, False)}
    raw = sorted(t for t in tops - coded - used if not t.startswith("."))
    keep = sorted(rel for rel in files if "/" not in rel and "" in raw and coded and code_names(rel, True))
    if not raw:
        return {"whole": True}
    return {"whole": False, "raw": raw, **({"keep": keep} if keep else {})}


def plain_to(rel: str, layout, name: str) -> str:
    """The new path of a plain folder's file (data; instructions and ignored files keep projects/<name>/)."""
    rel = rel.rstrip("/")
    top = rel.split("/")[0] if "/" in rel else ""
    if (layout and not layout.get("whole") and top in layout.get("raw", ()) and rawable(rel)
            and rel not in layout.get("keep", ())):
        return f"raw/{name}/{rel}"
    return f"projects/{name}/{rel}"


def plain_created(entries: dict, layout: dict, ctx: Context) -> dict:
    """{path: text}: one record per raw stem (raw_record: the slug from the new path, sha, dates and origin
    from the source copies) and the ingest queue. The migration never writes wiki/: the brain compiles it."""
    if layout.get("whole"):
        return {}
    groups = {}
    for rel, e in sorted(entries.items()):
        to = e.get("to") or ""
        if e["group"] == "data" and to.startswith("raw/"):
            folder, fname = to.rsplit("/", 1)
            groups.setdefault(nfc(f"{folder}/{fname.rsplit('.', 1)[0]}.meta.md"), []).append(rel)
    taken = {nfc(e.get("to") or "") for e in entries.values()}
    created = {meta: raw_record(meta, copies, ctx) for meta, copies in sorted(groups.items()) if meta not in taken}
    counts = {}
    for rel, e in entries.items():
        if e["group"] == "data" and (e.get("to") or "").startswith("raw/"):
            top = rel.split("/")[0] if "/" in rel else ""
            counts[top] = counts.get(top, 0) + 1
    if counts:
        n = ctx.name
        lines = [f"# Ingest queue: {n}", "",
                 f"The migration put these sources of `{n}` in `raw/{n}/` with a record each, and wrote no wiki "
                 "page. Ingest each folder with the llm-wiki skill, then tick it.", ""]
        for top in sorted(counts):
            k = counts[top]
            files = f"{k} file" + ("" if k == 1 else "s")
            lines.append(f"- [ ] `raw/{n}/` root files ({files})" if not top else f"- [ ] `raw/{n}/{top}/` ({files})")
        queue = nfc(f"projects/{n}/{INGEST_QUEUE}")
        k = 2
        while queue in taken:  # the folder has its own file of that name: never drop the queue
            queue = nfc(f"projects/{n}/{INGEST_QUEUE[:-3]}-{k}.md")
            k += 1
        created[queue] = "\n".join(lines) + "\n"
    return created


def make_plan(source: Path, target: Path, release: Path, inst, values: dict, profile, env, many=False,
              excludes=()) -> dict:
    brain = is_brain(source)
    state = git_state(source, env)
    items = survey(source, brain, state["ignored"], excludes, state["repo"])
    digest, shas = digest_of(source, items)
    name = nfc(source.name)
    version = inst.version()
    rendered = inst.render({**values, ph("KERNEL_VERSION"): version}, profile)[0]
    folders = rendered_folders(rendered)
    kernel_skills = {p.split("/")[2] for p in rendered if p.startswith(".claude/skills/") and p.count("/") >= 3}
    jobs = jobs_of(source)
    layout = None if brain else plain_layout(source, items, jobs)
    entries = {}
    for rel, item in sorted(items.items()):
        if item["left"]:
            entries[rel] = {"group": "left", "action": "leave", "to": None, "why": item["left"]}
        elif item.get("volatile"):
            entries[rel] = {"group": "private", "action": "private", "to": rel, "volatile": True,
                            "bytes": item["size"], "why": item["private"]}
        elif shas.get(rel) is None:
            entries[rel] = {"group": "left", "action": "review", "to": None,
                            "why": "could not be read here: fix access and plan again, or leave it (decision leave, reason)"}
        elif item["local"]:
            entries[rel] = {"group": "local", "action": "local", "to": rel, "sha256": shas[rel],
                            "why": "working state: copied, hash checked, never committed"}
        elif item.get("private"):
            dest_rel = rel if brain else f"projects/{name}/{inactive_rel(rel) if instruction_parts(rel) else rel}"
            entries[rel] = {"group": "private", "action": "private", "to": dest_rel,
                            **({"inactive": True} if not brain and instruction_parts(rel) else {}),
                            "sha256": shas[rel], "bytes": item["size"], "why": item["private"],
                            **({"link": True} if item["kind"] == "symlink" else {})}
        elif not brain and instruction_parts(rel):
            entries[rel] = instruction_entry(rel, f"projects/{name}/{rel}", shas[rel], False)
        elif not brain:
            to = plain_to(rel, layout, name)
            entries[rel] = {"group": "data", "action": "keep", "to": to, "sha256": shas[rel],
                            "why": "a plain folder's source: raw, with a record, to ingest" if to.startswith("raw/")
                            else "a plain folder's file"}
        else:
            entries[rel] = brain_entry(rel, source, rendered, folders, inst, kernel_skills, name, shas[rel],
                                       owner_forms(values.get(ph("OWNER"))))
    if brain:
        foreign_profile_skills(entries, release, kernel_skills, profile)
    created, raw_copies, capability_rows = {}, {}, []
    if brain:
        parse = load_parser(release)
        ctx = Context(source, name, values[ph("TIMEZONE")], parse, env)
        convert_entries(entries, ctx)
        created = convert_raw(entries, ctx)
        raw_copies = ctx.raw_copies
        cards, capability_rows = adapt_own(entries, ctx, rendered)
        created.update(cards)
        for rel, e in entries.items():  # after conversion: a page being converted stays a page
            if e["group"] in ("data", "own") and e["action"] == "keep" and e.get("to") == rel and nested_instruction(rel):
                entries[rel] = instruction_entry(rel, rel, e["sha256"], True)
    else:
        created = plain_created(entries, layout, Context(source, name, values[ph("TIMEZONE")], None, env))
    if many and brain:  # several sources: shared knowledge keeps its path, each brain's seeds and journal go with it
        for rel, e in entries.items():
            moved = per_source_to(rel, e, name, rendered)
            if moved:
                e["to"] = moved
                if e["group"] != "local":
                    e["why"] = "one per brain: kept with its source; the new brain starts from the kernel's"
    for e in entries.values():  # one spelling in the new brain: macOS may store a name decomposed, and Git precomposes it
        if e.get("to"):
            e["to"] = nfc(e["to"])
    candidates = [rel for rel, e in entries.items() if e["group"] == "own" or rel.startswith("projects/")]
    candidates = [rel for rel in candidates if entries[rel]["group"] in ("own", "data")]
    for rel, e in entries.items():
        if e["action"] == "review" and e["group"] == "own":
            e["used_by"] = users_of(source, rel, candidates)
            if brain and OLD_TEST_RE.match(rel):
                tested = old_test_kernel_pieces(source, rel, rendered, entries)
                if tested:
                    e["tests_kernel"] = tested
    if brain and (source / CONFIG).is_file() and MARKED_BLOCK_RE.search(read_source(source, CONFIG).decode("utf-8", "replace")):
        for rel, e in entries.items():  # personal-brain brain_check.py, 2026-11-07: it would find no block and fail
            if e["group"] == "own" and rel.endswith(CODE) and rel not in rendered:
                try:
                    reads = OLD_CONFIG_READER.encode() in read_source(source, rel)
                except OSError:
                    reads = False
                if reads:
                    e.update(action="review", reads_old_config=True,
                             why=f"reads {CONFIG} in the old <!-- brain-config:begin --> form; the new config is a "
                                 "```json brain-config block: adapt the reader in the source and plan again, or drop "
                                 "it (by the kernel piece doing its job)")
    if brain and SETTINGS in rendered and (source / SETTINGS).is_file() and not (source / SETTINGS).is_symlink():
        for script, kernel_hooks in hook_overlaps(read_source(source, SETTINGS), rendered[SETTINGS], rendered).items():
            e = entries.get(script)
            if e and e["group"] == "own" and e["action"] == "review":
                e["overlaps"] = kernel_hooks
                e["why"] = (f"does the job of the kernel's {', '.join(kernel_hooks)}: one owner. Drop it (by the kernel "
                            "hook), or keep it with owner \"both\" and a reason saying why both must run")
    kind = "brain" if brain else ("project" if any(e["group"] == "instructions" or e.get("inactive")
                                                   for e in entries.values()) else "folder")
    return {"source": str(source), "target": str(target), "name": name, "kind": kind,
            "release": version, "head": state["head"], "uncommitted": state["uncommitted"], "digest": digest,
            "profile": profile, "values": values, "counts": plan_counts(entries), "entries": entries,
            "created": created, "capability_rows": capability_rows, "raw_copies": raw_copies, "jobs": jobs,
            "excludes": list(excludes), **({} if brain else {"layout": layout})}


HOOK_SCRIPT_RE = re.compile(r"\.claude/hooks/([\w./-]+\.(?:py|sh))")
GENERIC_HOOK_WORDS = {"guard", "hook", "hooks", "check", "checks", "py", "sh"}


def hook_scripts(settings: dict) -> list:
    """[(event, matcher tokens or None for any, script rel)] of the command hooks in a settings dict."""
    out = []
    for event, groups in (settings.get("hooks") or {}).items():
        for grp in groups if isinstance(groups, list) else []:
            if not isinstance(grp, dict) or not isinstance(grp.get("hooks", []), list):
                continue  # a shape the merge cannot read either (M1): no script named here
            m = str(grp.get("matcher") or "").strip()
            tokens = None if m in ("", "*", ".*") else {t.strip() for t in m.split("|") if t.strip()}
            for h in grp.get("hooks", []):
                found = HOOK_SCRIPT_RE.search(str(h.get("command", ""))) if isinstance(h, dict) else None
                if found:
                    out.append((event, tokens, ".claude/hooks/" + found.group(1)))
    return out


def hook_overlaps(old: bytes, kernel: bytes, rendered: dict) -> dict:
    """{own hook script: [kernel hooks doing the same job]}: same event, matchers that meet, and a name word in
    common (personal-brain, 2026-11-07: memory-guard beside memory-write-guard, memory-nudge beside nudge). Two
    hooks on one job must have one owner, or they fight."""
    try:
        own, kern = hook_scripts(json.loads(old)), hook_scripts(json.loads(kernel))
    except (ValueError, AttributeError):
        return {}

    def words(rel):
        return set(re.split(r"[-_.]", Path(rel).stem.lower())) - GENERIC_HOOK_WORDS - {""}

    out = {}
    for event, tokens, script in own:
        if script in rendered:
            continue
        for kevent, ktokens, kscript in kern:
            meet = tokens is None or ktokens is None or bool(tokens & ktokens)
            if kevent == event and meet and words(script) & words(kscript):
                line = f"{event}: {kscript}"
                if line not in out.setdefault(script, []):
                    out[script].append(line)
    return out


def plan_counts(entries: dict) -> dict:
    groups, actions = {}, {}
    for e in entries.values():
        groups[e["group"]] = groups.get(e["group"], 0) + 1
        actions[e["action"]] = actions.get(e["action"], 0) + 1
    return {"groups": groups, "actions": actions}


def dump_json(doc) -> bytes:
    return (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode("utf-8", "surrogateescape")


def load_json(path: Path) -> dict:
    return json.loads(path.read_bytes().decode("utf-8", "surrogateescape"))


def inside(path: Path, root: Path) -> bool:
    """path is root or below it, by name or by identity (a case-insensitive disk, a hard link to a folder)."""
    for a in (path, *path.parents):
        if a == root:
            return True
        try:
            if a.exists() and root.exists() and os.path.samefile(a, root):
                return True
        except OSError:
            continue
    return False


def check_paths(source, target, inst) -> tuple:
    """(source, target) resolved, or Refused."""
    src_raw, tgt_raw = Path(source).expanduser(), Path(target).expanduser()
    if src_raw.is_symlink():
        raise Refused(f"the source is a symlink: name the folder itself ({src_raw})")
    if not src_raw.is_dir():
        raise Refused(f"the source is not a folder: {src_raw}")
    src, tgt = src_raw.resolve(), tgt_raw.resolve()
    if inside(tgt, src):
        raise Refused("the target is the source itself" if inside(src, tgt) else
                      "the target is inside the source: the source is never written")
    if inside(src, tgt):
        raise Refused("the target would contain the source: choose a folder of its own")
    if tgt.exists():
        if not tgt.is_dir():
            raise Refused(f"the target exists and is not a folder: {tgt}")
        if [p for p in tgt.iterdir() if p.name != ".DS_Store"]:
            raise Refused(f"the target exists and is not empty: migration always makes a new repository ({tgt})")
    hint = inst.icloud_hint(tgt)
    named = [n for part in tgt.parts for n in SYNC_NAMES if part.startswith(n)]
    if named or "iCloud Drive" in hint or "synced by iCloud" in hint:
        raise Refused(f"the target is in a sync folder ({named[0] if named else hint}): sync tools break Git")
    return src, tgt


def plan_location(src: Path, tgt: Path, plan_file) -> Path:
    path = Path(plan_file).expanduser().resolve() if plan_file else tgt.parent / (tgt.name + ".migrate-plan.json")
    if inside(path, src) or inside(path, tgt):
        raise Refused(f"the plan goes beside the target, never inside the source or the target: {path}")
    return path


def brain_python() -> tuple:
    """(interpreter, version): the newest Python 3 found on PATH or running this tool, never one below 3.10.
    coach-brain, 2026-11-07: a session's PATH gave the Command Line Tools' 3.9.6 while the Mac's Python was 3.14."""
    seen, best = set(), (tuple(sys.version_info[:3]), sys.executable, platform.python_version())
    names = re.compile(r"^python3(\.\d+)?$")
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        try:
            found = [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if names.match(n)]
        except OSError:
            continue
        for exe in found:
            real = os.path.realpath(exe)
            if real in seen or not os.access(exe, os.X_OK):
                continue
            seen.add(real)
            try:
                p = subprocess.run([exe, "-I", "-c", "import platform; print(platform.python_version())"],
                                   capture_output=True, text=True, timeout=60)
                version = p.stdout.strip()
                key = tuple(int(x) for x in re.match(r"(\d+)\.(\d+)\.(\d+)", version).groups())
            except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
                continue
            if p.returncode == 0 and key >= MIN_PYTHON and key > best[0]:
                best = (key, exe, version)
    return best[1], best[2]


def default_values(source: Path, target: Path, values: dict, sample: bool) -> dict:
    """Placeholder values: the owner's are never guessed; the rest come from the SOURCE (its config, its
    folder name), never from the target's name (coach-brain, 2026-11-07: BRAIN_NAME=coach-brain-pangea)."""
    cfg = source / CONFIG
    real = cfg.is_file() and not cfg.is_symlink() and not cfg.parent.is_symlink()
    old_conf = read_block(read_source(source, CONFIG)) if real else {}
    if real and not old_conf and block_unreadable(read_source(source, CONFIG)):
        raise Refused(f"{CONFIG}: its brain-config block cannot be read, and the new brain would lose every key its "
                      "scripts read: fix the JSON in the source, then plan again")
    tz = old_conf.get("timezone")
    exe, version = brain_python()
    name = old_conf.get("brain_name")
    vals = {ph("BRAIN_NAME"): name if isinstance(name, str) and name.strip() else nfc(source.name),
            ph("TIMEZONE"): tz if isinstance(tz, str) and tz else local_timezone(),
            ph("DATE"): dt.date.today().isoformat(),
            ph("PYTHON"): f"{version} ({exe})"}
    if sample:
        vals.update({ph("OWNER"): "owner", ph("OWNER_ID"): "owner"})
    vals.update({ph(k.strip("{}")): v for k, v in (values or {}).items()})
    if ph("LEAD") not in vals:  # who set the brain up: the source's, else the owner (their own brain)
        lead = old_conf.get("lead")
        vals[ph("LEAD")] = lead if isinstance(lead, str) and lead.strip() else vals.get(ph("OWNER"), "the project lead")
    return vals


DECISION_FIELDS = ("decision", "reason", "by", "to", "status", "owner", "auto")
AUTO_STATUS = {"wiki": "emergent", "memory": "confirmed", "journal": "closed"}  # closed: a past day never reopens
AUTO_REASON = "works as before (settled automatically by the one command)"


def auto_mark(e: dict) -> str:
    """The decision fields as auto_settle wrote them. `auto` holds this: a line the owner edits afterwards no
    longer matches, so it is the owner's, even with the marker left in (code-reviewer 2026-11-13)."""
    return "|".join(f"{k}={e.get(k, '')}" for k in DECISION_FIELDS if k != "auto")


def is_auto(e: dict) -> bool:
    return bool(e.get("decision")) and e.get("auto") == auto_mark(e)


def auto_settle(doc: dict, source: Path, rendered: dict, inst, ctx, many=False) -> list:
    """Settle every open review entry the way that keeps the brain working as before, marked auto: true (plan
    0.3.63 § To do item 3). An entry already decided is left alone. A decision plan_problems refuses falls back
    to archive (data, own, kernel), and if that is refused too the entry stays open for the owner. Returns the
    paths settled."""
    entries = doc["entries"]
    settled = []
    for rel, e in sorted(entries.items()):
        if e.get("action") != "review" or e.get("decision"):
            continue
        group, kind = e.get("group"), page_kind(rel)
        if group == "kernel":
            fields = ({"decision": "carry"} if e.get("local_lines") else
                      {"decision": "archive", "reason": f"nothing to merge ({e.get('why', 'review')}): the kernel's "
                                                        "version is in place, this one is archived unchanged"})
        elif group == "data":
            fields = ({"decision": "convert", "status": AUTO_STATUS[kind]} if kind in AUTO_STATUS else
                      {"decision": "archive", "reason": e.get("why") or "could not be converted"})
        elif group == "left":
            fields = {"decision": "leave", "reason": "could not be read here: it stays in the source"}
        elif group == "own" and e.get("tests_kernel"):
            fields = {"decision": "archive",
                      "reason": "old test of kernel pieces the kernel replaces (" + ", ".join(e["tests_kernel"])
                                + "): the kernel's own tests of them come with it"}
        elif group == "own":
            fields = {"decision": "keep", "reason": AUTO_REASON, **({"owner": "both"} if e.get("overlaps") else {})}
        else:
            continue
        e.update(fields)
        e["auto"] = auto_mark(e)
        settled.append(rel)
    for fallback in (True, False):
        problems = plan_problems(source, doc, rendered, inst, ctx, many) if settled else []
        refused = {rel: p for rel in settled for p in problems if p.startswith(rel + ": ")}
        for rel, problem in refused.items():
            e = entries[rel]
            first = e.get("decision")
            for k in DECISION_FIELDS:
                e.pop(k, None)
            if fallback and first != "archive" and e.get("group") in ("data", "own", "kernel"):
                e.update(decision="archive",
                         reason=f"settled automatically: {first} was refused ({problem[len(rel) + 2:][:200]})")
                e["auto"] = auto_mark(e)
            elif fallback and first == "archive" and e.get("tests_kernel"):
                # an old test something kept still uses: kept, as before cause c (code-reviewer 2026-11-16)
                e.update(decision="keep", reason=f"{AUTO_REASON}; archive was refused ({problem[len(rel) + 2:][:200]})")
                e["auto"] = auto_mark(e)
            else:
                settled.remove(rel)
        if not refused:
            break
    return settled


def carried_decisions(doc: dict, decisions) -> dict:
    """Decisions settled on an earlier plan, put back on this one by path (a path is an entry's id, the same
    from one release to the next). Only decision fields; `to` only with move. {applied, not_in_plan}."""
    if isinstance(decisions, dict) and isinstance(decisions.get("entries"), dict):
        decisions = decisions["entries"]  # an earlier settled plan
    elif isinstance(decisions, dict) and isinstance(decisions.get("decisions"), dict):
        decisions = decisions["decisions"]
    if not isinstance(decisions, dict):
        raise Refused("the decisions file holds neither {decisions: {path: fields}} nor a settled plan")
    applied, missing = [], []
    for rel, fields in sorted(decisions.items()):
        if not isinstance(fields, dict) or not fields.get("decision") or is_auto(fields):
            continue  # an automatic decision is made again on this plan, on its bytes (code-reviewer 2026-11-13)
        e = doc["entries"].get(nfc(rel))
        if e is None:
            missing.append(rel)
            continue
        for k in DECISION_FIELDS:
            if k in fields and (k != "to" or fields.get("decision") == "move"):
                e[k] = fields[k]
        applied.append(nfc(rel))
    return {"applied": applied, "not_in_plan": missing}


def plan(source, target, release, values=None, profile=None, plan_file=None, env=None, decisions_file=None,
         excludes=(), auto=False) -> dict:
    release = Path(release).resolve()
    source, several = one_or_many(source)
    if several:
        if auto:
            return {"result": "refused", "reason": "automatic decisions are for one source (pangea.py migrate)"}
        return plan_many(several, target, release, values, profile, plan_file, env, decisions_file, excludes)
    r = {"result": "failed", "release": None, "plan": None, "kind": None, "head": None, "counts": {}, "review": [],
         "reason": ""}
    try:
        inst = load_installer(release)
        src, tgt = check_paths(source, target, inst)
        path = plan_location(src, tgt, plan_file)
        problems = inst.manifest_problems()
        if problems:
            return {**r, "reason": f"release does not match its manifest: {problems[:5]}"}
        r["release"] = inst.version()
        if profile and profile not in inst.profiles():
            return {**r, "reason": f"release has no profile {profile!r}"}
        vals = default_values(src, tgt, values, False)
        missing = [n for n in OWNER_VALUES if ph(n) not in vals]
        if missing:
            return {**r, "reason": "values needed (--value KEY=VALUE, never guessed): " + ", ".join(missing)}
        doc = make_plan(src, tgt, release, inst, vals, profile, env, excludes=excludes)
        carried, settled = None, None
        if decisions_file or auto:
            rendered = inst.render({**vals, ph("KERNEL_VERSION"): doc["release"]}, profile)[0]
            ctx = Context(src, doc["name"], vals[ph("TIMEZONE")], load_parser(release), env)
            ctx.raw_copies = doc["raw_copies"]
        if decisions_file:
            carried = carried_decisions(doc, load_json(Path(decisions_file)))
            mine = tuple(rel + ":" for rel in carried["applied"])
            carried["problems"] = [x for x in plan_problems(src, doc, rendered, inst, ctx) if x.startswith(mine)]
        if auto:  # after the carried ones: an earlier decision, the owner's or automatic, is never overwritten
            settled = auto_settle(doc, src, rendered, inst, ctx)
    except Refused as exc:
        return {**r, "result": "refused", "reason": str(exc)}
    except Exception as exc:  # reported, never raised
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:600]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(dump_json(doc))
    except OSError as exc:
        return {**r, "reason": f"the plan cannot be written: {exc}"[:600]}
    review = sorted(rel for rel, e in doc["entries"].items() if e["action"] == "review" and not e.get("decision"))
    return {**r, "result": "planned", "plan": str(path), "kind": doc["kind"], "head": doc["head"],
            "counts": doc["counts"], "review": review, **({"decisions": carried} if carried is not None else {}),
            **({"auto": settled} if settled is not None else {})}


def safe_path(rel: str) -> bool:
    """A plain relative path inside the brain, outside its .git."""
    parts = rel.split("/") if isinstance(rel, str) else []
    return bool(parts) and not any(x in ("", ".", "..") for x in parts) and parts[0].lower() != ".git"


def status_of_decision(rel: str, e: dict, doc: dict, ctx: Context) -> list:
    kind = page_kind(rel)
    if e["action"] != "review" or kind not in STATUSES_BY_KIND:
        return [f"{rel}: convert is for a page waiting for a status"]
    if e.get("status") not in STATUSES_BY_KIND[kind]:
        return [f"{rel}: status must be one of {', '.join(STATUSES_BY_KIND[kind])}, got {e.get('status')!r}"]
    try:
        convert(kind, rel, read_source(ctx.source, rel), ctx, e["status"])
    except (Unconvertible, NeedsReview) as exc:
        return [f"{rel}: still cannot be converted: {exc}; archive it"]
    return []


def plan_problems(source: Path, doc: dict, rendered: dict, inst, ctx: Context, many=False) -> list:
    """Why this plan cannot be applied: every line, so one pass settles them all. With several sources a data
    file may also move: two sources can hold one path or one id."""
    problems = []
    entries = doc["entries"]
    name = doc["name"]
    for rel, e in sorted(entries.items()):
        dec, group = e.get("decision"), e["group"]
        if not dec:
            if e["action"] == "review":
                problems.append(f"{rel}: not settled ({e.get('why', 'review')})")
            continue
        if dec not in DECISIONS:
            problems.append(f"{rel}: unknown decision {dec!r}")
        elif group == "left":
            if not (e["action"] == "review" and dec == "leave" and e.get("reason")):
                problems.append(f"{rel}: stays behind; no decision brings it")
        elif group in ("local", "archive", "private"):
            problems.append(f"{rel}: {group} takes no decision")
        elif group == "instructions":
            if dec == "keep" and e["action"] == "inactive" and not e.get("reason"):
                problems.append(f"{rel}: keep makes a plain folder's instructions active in the brain; it needs a reason")
            elif dec == "carry":
                try:
                    read_source(source, rel).decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    problems.append(f"{rel}: carry needs a text file")
            elif dec == "move":
                to = e.get("to") or ""
                if to in (rel, e.get("active"), e.get("inactive")) or not safe_path(to) or instruction_parts(to):
                    problems.append(f"{rel}: move needs a new path inside the brain with no instruction-named part, got {to!r}")
            elif dec not in ("keep", "inactive", "archive"):
                problems.append(f"{rel}: {dec} is not for instructions (keep, inactive, carry, move or archive)")
        elif group == "data":
            if dec == "convert":
                problems += status_of_decision(rel, e, doc, ctx)
            elif many and dec == "move":
                to = e.get("to") or ""
                if to == rel or not safe_path(to) or instruction_parts(to):
                    problems.append(f"{rel}: move needs a new path inside the brain, got {to!r}")
                elif rel.startswith("raw/") or to.startswith("raw/"):  # review 2 #3: its record follows its name
                    problems.append(f"{rel}: a raw source keeps its path, its record is named after it: archive it, "
                                    "or rename it in the source and plan again")
                elif page_kind(rel) in ("wiki", "memory") and page_kind(to) != page_kind(rel):
                    problems.append(f"{rel}: a {page_kind(rel)} page moves within its kind's folder, got {to!r}")
                elif e["action"] == "review" or (e["action"] == "convert" and not reids(rel, e)):
                    problems.append(f"{rel}: waits for its status or conversion, which a move would skip; archive it")
            elif dec != "archive":
                problems.append(f"{rel}: data is never replaced, moved or dropped; it can only be archived")
        elif group == "kernel":
            if dec == "replace":
                if not (e.get("by") and e.get("reason")):
                    problems.append(f"{rel}: replace needs by (what covers the local lines) and reason")
            elif dec == "carry":
                if not e.get("local_lines"):
                    problems.append(f"{rel}: carry needs local_lines")
            elif dec == "merge":
                if not e.get("own_sections"):
                    problems.append(f"{rel}: merge needs own sections to append; replace, carry or archive")
            elif dec == "keep":  # the brain's own version (personal-brain code-reviewer, 2026-11-07); updates merge into it
                if rel in (LOCK, SETTINGS, CONFIG, GITIGNORE):
                    problems.append(f"{rel}: keep refused; the kernel merges this file with the brain's (merge)")
                elif not e.get("reason"):
                    problems.append(f"{rel}: keep needs a reason (what the brain's version does that the kernel's does not)")
            elif dec != "archive":
                problems.append(f"{rel}: {dec} refused on a kernel path (keep, replace, carry, merge or archive)")
        elif dec == "keep":
            if e["action"] == "review" and not e.get("reason"):
                problems.append(f"{rel}: keep needs a reason")
            elif e.get("overlaps") and e.get("owner") != "both":
                problems.append(f"{rel}: overlaps {', '.join(e['overlaps'])}; keep needs owner \"both\", or drop it")
        elif dec == "drop":
            if not (e.get("by") and e.get("reason")):
                problems.append(f"{rel}: drop needs by (the piece that takes over) and reason")
        elif dec == "move":
            to = e.get("to") or ""
            if to == rel or not safe_path(to):
                problems.append(f"{rel}: move needs a new path inside the brain, got {to!r}")
        elif dec != "archive":
            problems.append(f"{rel}: {dec} is not for an own file")
    gone = [rel for rel, e in entries.items() if e["group"] == "own" and e.get("decision") in ("drop", "archive")]
    kept = [rel for rel, e in entries.items() if e["group"] in ("own", "data") and destiny(e) in ("keep", "move", "convert")
            and rel not in rendered and not (destiny(e) == "move" and (e.get("to") or "").startswith(NO_CODE_ROOTS + HISTORY))]
    for rel in gone:
        users = users_of(source, rel, kept)
        if users:
            problems.append(f"{rel}: goes, but is still used by {', '.join(users)}")
    seen = {note_path(name): "the migration note", MIGRATED: "the migration record", LOCK: "the installer's lock"}
    kernel_spelled = {p.lower() for p in rendered if not inst.is_seed(p) and p not in BRAIN_LOGS}
    kernel_folders = {f.lower() for f in rendered_folders(rendered)}
    seen.update({meta: created_label(meta) for meta in created_now(doc)})
    for rel, e in sorted(entries.items()):
        if e["group"] == "left" or (destiny(e) in ("same", "replace", "merge", "carry", "drop", "leave")
                                    and e["group"] != "instructions"):
            continue
        to = final_to(rel, e, name)
        if to in seen:
            problems.append(f"{rel}: its place {to} is already taken by {seen[to]}")
        elif isinstance(to, str) and to.lower() in kernel_spelled and destiny(e) != "keep":
            problems.append(f"{rel}: its place {to} is a kernel path"
                            + ("; a private file takes no decision: move it in the source and plan again"
                               if e["group"] == "private" else ""))
        elif e["group"] == "private" and isinstance(to, str) and to.lower() in kernel_folders:
            problems.append(f"{rel}: its place {to} is a kernel folder; move it in the source and plan again")
        seen[to] = rel
    names = gone_names(entries, rendered)
    for rel, e in sorted(entries.items()) if names else ():  # own text in kernel files that names what goes
        if e["group"] != "kernel" or e.get("stale_ok") or rel not in rendered:
            continue
        d = destiny(e)
        if d not in ("keep", "merge", "carry", "replace") or (d != "keep" and not e.get("own_sections")):
            continue
        try:
            old = read_source(source, rel).decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        text = old if d == "keep" else "".join(own_sections(old, rendered[rel].decode("utf-8", "replace"))[0])
        hits = stale_in(text, names)
        if hits:
            problems.append(f"{rel}: its own text names {', '.join(hits)}, which does not come: take those lines out "
                            "in the source and plan again, or set stale_ok to the reason they stay")
    return problems


def merged_settings(old: bytes, kernel: bytes, entries: dict, rendered: dict, inst) -> bytes:
    """The kernel's settings, plus the brain's permissions and the hooks whose scripts come along."""
    old_s = json.loads(old)
    new_s = json.loads(kernel)
    old_s.pop("autoMemoryDirectory", None)  # a machine path: the kernel's lint refuses it here
    old_hooks = old_s.pop("hooks", {}) or {}
    if not settings_shape(old):  # hooks it cannot read: the kernel's alone; the original is archived (M1)
        old_hooks = {}
    kernel_hooks = new_s.pop("hooks", {}) or {}
    merged = inst.merge_json(old_s, new_s)

    def survives(cmd: str) -> bool:
        m = re.search(r"\.claude/hooks/([\w./-]+)", cmd)
        if not m:
            return True
        rel = ".claude/hooks/" + m.group(1)
        return rel not in rendered and destiny(entries.get(rel, {"action": "leave"})) == "keep"

    hooks = {k: list(v) for k, v in kernel_hooks.items()}
    for event, groups in old_hooks.items():
        for grp in groups:
            kept = [h for h in grp.get("hooks", []) if h.get("type") != "command" or survives(h.get("command", ""))]
            if kept and {**grp, "hooks": kept} not in hooks.get(event, []):  # two sources, one hook: once
                hooks.setdefault(event, []).append({**grp, "hooks": kept})
    merged["hooks"] = hooks
    if isinstance(merged.get("sandbox"), dict):  # the old brain's state (personal-brain, 2026-11-10: the kernel's sandbox
        old_sb = old_s.get("sandbox") if isinstance(old_s.get("sandbox"), dict) else {}  # stopped its nightly job)
        merged["sandbox"]["enabled"] = old_sb.get("enabled") is True and new_s.get("sandbox", {}).get("enabled") is True
    return (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def sandbox_on(settings: bytes) -> bool:
    try:
        s = json.loads(settings)
    except ValueError:
        return False
    return isinstance(s, dict) and isinstance(s.get("sandbox"), dict) and s["sandbox"].get("enabled") is True


KERNEL_CAPS = "## Kernel capabilities (added by the migration)"


def kernel_rows(target: Path, rendered: dict) -> bool:
    """A capability map the owner kept still names every kernel skill: the kernel's row for each one it lacks, at
    its end, its own bytes untouched (personal-brain, 2026-11-10: five kernel skills were missing, the lint warned)."""
    path = target / CAPABILITY_MAP
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    kernel_map = rendered.get(CAPABILITY_MAP, b"").decode("utf-8", "replace").splitlines()
    new = []
    for rel in sorted(rendered):
        m = OWN_SKILL_RE.fullmatch(rel)
        if not m or mentioned(m.group(1), text):
            continue
        row = next((ln for ln in kernel_map if ln.startswith("| cap-") and mentioned(m.group(1), ln)), None)
        new.append(row or f"| cap-{m.group(1)} | kernel skill `{m.group(1)}` | skill (`{m.group(1)}`) | — | — | — | "
                          "installed by the kernel | — |")
    if not new:
        return False
    if KERNEL_CAPS not in text:
        text = (text.rstrip("\n") + "\n\n" if text else "") + f"{KERNEL_CAPS}\n\n{OWN_CAPS_HEAD}"
    put(target, CAPABILITY_MAP, (text.rstrip("\n") + "\n" + "\n".join(dict.fromkeys(new)) + "\n").encode("utf-8"))
    return True


def merged_config(base: bytes, old: bytes, kernel: bytes, inst, drop=()) -> bytes:
    """Text from base; block = the kernel's block plus this brain's values, update on."""
    kconf = read_block(kernel)
    oconf = read_block(old)
    for key in ("kernel_version", *drop):
        oconf.pop(key, None)
    conf = inst.merge_json(kconf, oconf)
    conf["pangea"] = {**(kconf.get("pangea") or {}), **(oconf.get("pangea") or {}), "auto_update": True}
    text = base.decode("utf-8")
    m = CONFIG_BLOCK_RE.search(text)
    return (text[:m.start(2)] + json.dumps(conf, indent=2, ensure_ascii=False) + text[m.end(2):]).encode("utf-8")


# ---------- apply ----------

def put(target: Path, rel: str, data: bytes, mode=None) -> None:
    if not safe_path(rel):
        raise RuntimeError(f"{rel!r}: not a path inside the brain, not written")
    p = target
    for part in Path(rel).parts:  # never through a symlink: it could point outside the brain
        p = p / part
        if p.is_symlink():
            raise RuntimeError(f"{rel}: the path goes through a symlink, not written")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    if mode is not None and mode & 0o111:
        p.chmod(p.stat().st_mode | (mode & 0o111))


def dest(target: Path, rel: str) -> Path:
    """Where rel goes in the target, never through a symlink; its folder made."""
    if not safe_path(rel):
        raise RuntimeError(f"{rel!r}: not a path inside the brain, not written")
    p = target
    for part in Path(rel).parts:
        p = p / part
        if p.is_symlink():
            raise RuntimeError(f"{rel}: the path goes through a symlink, not written")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


_LIBC = []


def clone_file(src: Path, dst: Path) -> bool:
    """A copy-on-write clone on APFS (no space used until either side changes); False where it cannot be."""
    if sys.platform != "darwin":
        return False
    try:
        if not _LIBC:
            _LIBC.append(ctypes.CDLL("/usr/lib/libSystem.dylib", use_errno=True))
        return _LIBC[0].clonefile(os.fsencode(src), os.fsencode(dst), ctypes.c_uint32(CLONE_FLAGS)) == 0
    except (OSError, AttributeError):
        return False


def copy_private(source: Path, rel: str, target: Path, to: str, e: dict) -> None:
    """Byte for byte (a link as a link), cloned where the disk allows, then checked by hash."""
    if e.get("volatile"):
        return copy_volatile(source / rel, dest(target, to.rstrip("/")))
    path = dest(target, to)
    if path.exists() or path.is_symlink():
        path.unlink()
    if e.get("link"):
        text = os.readlink(source / rel)
        os.symlink(text, path)
        got = hashlib.sha256(("link:" + text).encode("utf-8", "surrogateescape")).hexdigest()
    else:
        if not clone_file(source / rel, path):
            shutil.copy2(source / rel, path, follow_symlinks=False)
        got = file_sha(target, to)
    if got != e["sha256"]:
        raise RuntimeError(f"{rel}: changed while it was being copied")


def copy_volatile(src: Path, dst: Path) -> None:
    """A runtime folder as it is now. Links stay links; secret names and caches stay behind, except inside a
    package tree (a venv's certifi/cacert.pem is part of it, as in survey); FIFOs and sockets stay behind;
    what vanishes while it is copied (a live session's lock or folder) is skipped."""
    if dst.exists() or dst.is_symlink():
        shutil.rmtree(dst) if dst.is_dir() and not dst.is_symlink() else dst.unlink()
    def vanished_only(err: OSError):
        if not isinstance(err, FileNotFoundError):
            raise err  # an unreadable folder would vanish silently: the apply stops and says why

    packages, folders = [], []
    for dp, dns, fns in os.walk(src, onerror=vanished_only, followlinks=False):
        here = Path(dp)
        if is_package_dir(here):
            packages.append(dp + os.sep)
        in_pkg = any((dp + os.sep).startswith(r) for r in packages)
        out = dst / here.relative_to(src)
        try:
            out.mkdir(parents=True, exist_ok=True)
        except FileNotFoundError:
            continue
        folders.append((here, out))
        for d in list(dns):
            path = here / d
            if path.is_symlink():
                dns.remove(d)
                with contextlib.suppress(FileNotFoundError):
                    os.symlink(os.readlink(path), out / d)
            elif not in_pkg and not is_package_dir(path) and (d in CACHE_DIRS or SECRET_RE.match(d)):
                dns.remove(d)
        for f in fns:
            if not in_pkg and (SECRET_RE.match(f) or CACHE_FILE_RE.match(f)):
                continue
            a, b = here / f, out / f
            try:
                mode = os.lstat(a).st_mode
                if stat.S_ISLNK(mode):
                    os.symlink(os.readlink(a), b)
                elif stat.S_ISREG(mode) and not clone_file(a, b):
                    shutil.copy2(a, b, follow_symlinks=False)
            except FileNotFoundError:
                continue
    for here, out in reversed(folders):  # modes and times, as copytree kept them; deepest first
        with contextlib.suppress(OSError):
            shutil.copystat(here, out, follow_symlinks=False)


def space_problem(source: Path, target: Path, entries: dict):
    """Why the private copies may not fit, or None. On one APFS volume they are clones and cost nothing."""
    need = sum(e.get("bytes", 0) for e in entries.values() if e["group"] == "private")
    if not need:
        return None
    parent = target if target.exists() else target.parent
    try:
        same = os.stat(source).st_dev == os.stat(parent).st_dev
        free = shutil.disk_usage(parent).free
    except OSError:
        return None
    if sys.platform == "darwin" and same:
        probe = None
        try:  # a clone of one small file tells whether this volume clones at all
            probe = Path(tempfile.mkdtemp(dir=parent, prefix=".migrate-clone-"))
            (probe / "a").write_bytes(b"x")
            if clone_file(probe / "a", probe / "b"):
                return None
        except OSError:
            pass
        finally:
            if probe is not None:
                shutil.rmtree(probe, ignore_errors=True)
    if need + SPACE_MARGIN > free:
        return (f"the private files need {need // (1024 * 1024)} MB and {free // (1024 * 1024)} MB are free here: "
                "free space, or put the target on the source's APFS volume (clones cost nothing)")
    return None


def exclude_line(rel: str) -> str:
    """One path as a .git/info/exclude pattern, anchored, its special characters escaped."""
    text = re.sub(r"([\\*?\[])", r"\\\1", rel)
    if text.endswith(" "):
        text = text[:-1] + "\\ "
    return "/" + text


def copy_live(source: Path, rel: str, target: Path, to: str, e: dict) -> bool:
    """Working state as it is now, read once: a live session may have rewritten or removed it since the plan.
    The hash of what was copied is what the checks compare."""
    try:
        data = read_source(source, rel)
        mode = os.lstat(source / rel).st_mode
    except OSError:  # removed, turned link or unreadable since: a live session's business
        return False
    put(target, to, data, mode)
    e["sha256"] = sha(data)
    return True


def sync_live(source: Path, target: Path, doc: dict, env, name=None, failures=None, moves=()) -> list:
    """After the checks (half an hour on a big brain): working state written meanwhile comes along too, so a
    career note dropped by another brain or a handoff rewritten by a live session is not lost. Never committed."""
    try:
        items = scan(source, is_brain(source), env, doc.get("excludes") or ())
    except Refused as err:  # the source changed under its excludes after the digest check: say so
        if failures is not None:
            failures.append({"check": "source digest",
                             "detail": f"the source changed while it was being migrated or checked ({err})"})
        return []
    out = []
    for rel, item in sorted(items.items()):
        if not item.get("local") or item["kind"] != "file":
            continue
        e = doc["entries"].get(rel)
        if e is None or e.get("group") != "local":
            e = {"group": "local", "action": "local", "why": "working state: copied, hash checked, never committed",
                 "to": (per_source_to(rel, {"group": "local", "to": rel}, name, {}) if name else None) or rel}
        to = through(e["to"], moves)  # after the reorganise step, where that folder went
        try:
            now = sha(read_source(source, rel))
        except OSError:
            continue
        if (target / to).is_file() and not (target / to).is_symlink() and file_sha(target, to) == now == e.get("sha256"):
            continue
        if copy_live(source, rel, target, to, e):
            doc["entries"][rel] = e
            out.append(to)
    if out:
        write_excludes(target, out, [])
    return out


def copy_in(source: Path, rel: str, target: Path, to: str, expected: str) -> None:
    data = read_source(source, rel)
    if sha(data) != expected:
        raise RuntimeError(f"{rel}: changed while it was being copied")
    put(target, to, data, os.lstat(source / rel).st_mode)


def commit(target: Path, subject: str, paths, env=None, body: str = "", identity=()) -> bool:
    """Stage exactly these paths (None: everything not ignored) and commit; False if nothing changed."""
    cfg = [*TARGET_GIT, *identity]
    if paths is None:
        git(target, *cfg, "add", "-A", env=env)
    elif paths:
        blob = b"\0".join(p.encode("utf-8", "surrogateescape") for p in sorted(set(paths))) + b"\0"
        git(target, *cfg, "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul", env=env, stdin=blob, timeout=7200)
    if git(target, "diff", "--cached", "--quiet", env=env, check=False).returncode == 0:
        return False
    git(target, *cfg, "commit", "-q", "--no-verify", "-m", subject, *(["-m", body] if body else []), env=env)
    return True


def identity_args(target: Path, values: dict, env) -> list:
    e = clean_env(env)
    if e.get("GIT_AUTHOR_EMAIL") and e.get("GIT_COMMITTER_EMAIL"):
        return []
    if git(target, "config", "user.email", env=env, check=False).returncode == 0:
        return []
    return ["-c", f"user.name={values[ph('OWNER')]}", "-c", f"user.email={values[ph('OWNER_ID')]}@brain.invalid"]


def install(release: Path, target: Path, doc: dict, env) -> None:
    v = doc["values"]
    m = re.search(r"\((.+)\)\s*$", v.get(ph("PYTHON"), ""))
    exe = m.group(1) if m and os.path.isfile(m.group(1)) and os.access(m.group(1), os.X_OK) else sys.executable
    # The brain's Python, so the installer records the same one.
    cmd = [exe, "-B", str(release / "install.py"), f"--target={target}", f"--owner={v[ph('OWNER')]}",
           f"--owner-id={v[ph('OWNER_ID')]}", f"--brain-name={v[ph('BRAIN_NAME')]}", f"--timezone={v[ph('TIMEZONE')]}",
           f"--lead={v[ph('LEAD')]}", "--no-verify"]  # with =: a value may start with a dash
    # install.py has no default kind: without a profile the new brain is personal, as before 0.3.63.
    cmd += ["--profile", doc["profile"]] if doc.get("profile") else ["--brain-kind=personal"]
    p = subprocess.run(cmd, env=clean_env(env), capture_output=True, text=True, timeout=900)
    if p.returncode != 0:
        raise RuntimeError(f"install.py failed: {(p.stdout + p.stderr)[-500:]}")
    if not (target / ".git").is_dir():  # every later step commits: name the cause here (round 8, U7)
        try:
            line = json.loads(p.stdout).get("git", "")
        except (ValueError, AttributeError):
            line = (p.stdout + p.stderr)[-300:]
        raise RuntimeError(f"install.py made no Git repository in {target}: {line or 'no git line in its report'}")


def page_id_of(rel: str, data: bytes):
    """The id a wiki or memory page has, or gets at conversion; None for any other file."""
    kind = page_kind(rel)
    if kind not in ("wiki", "memory"):
        return None
    m = FRONTMATTER_RE.match(data.decode("utf-8", "replace"))
    found = re.search(r"^id:[ \t]*['\"]?([^'\"\n]*?)['\"]?[ \t]*$", m.group(1), re.M) if m else None
    if found and found.group(1):
        return found.group(1)
    return slug(rel, "wiki/" if kind == "wiki" else "memory/insights/")


def new_id(to: str) -> str:
    return slug(to, "wiki/" if page_kind(to) == "wiki" else "memory/insights/")


def reids(rel: str, e: dict) -> bool:
    """A wiki or memory page moved (several sources: one path or one id in two of them): it is converted on
    the way and takes its new path's id."""
    return (destiny(e) == "move" and e["group"] == "data" and page_kind(rel) in ("wiki", "memory")
            and page_kind(e.get("to") or "") == page_kind(rel))


def copy_phase(source: Path, target: Path, doc: dict, ctx) -> tuple:
    """(copied, local, private): every file that arrives as it was, in its place."""
    entries, name = doc["entries"], doc["name"]
    copied, local, private = [], [], []
    for rel, e in sorted(entries.items()):
        d, to = destiny(e), final_to(rel, e, name)
        if e["group"] == "left" or to is None:
            continue
        if d == "local":
            if copy_live(source, rel, target, to, e):
                local.append(to)
            else:
                del entries[rel]
        elif d == "private":
            copy_private(source, rel, target, to, e)
            private.append(to)
        elif reids(rel, e):  # two sources, one path or one id: the moved page takes its new path's
            data = read_source(source, rel)
            if sha(data) != e["sha256"]:
                raise RuntimeError(f"{rel}: changed while it was being copied")
            if e["action"] == "convert":
                data = convert(page_kind(rel), rel, data, ctx, e.get("status"))[0]
            text = data.decode("utf-8")
            text = set_fields(text, {"id": new_id(to)}) if FRONTMATTER_RE.match(text) else text
            put(target, to, text.encode("utf-8"))
            copied.append(to)
        elif d in ("keep", "move", "convert", "archive", "inactive") or e["group"] == "instructions":
            copy_in(source, rel, target, to, e["sha256"])
            copied.append(to)
    return copied, local, private


def write_excludes(target: Path, local: list, private: list) -> None:
    if local:  # never committed, not even by a later `git add -A` of a brain whose .gitignore lacks them
        exclude = target / ".git/info/exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as f:
            f.write("\n# Working state migrated with this brain: never committed\n" + "\n".join(LOCAL_DIRS) + "\n")
    if private:  # ignored in the source, or too big for Git: here too, whatever the ignore rules say
        exclude = target / ".git/info/exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8", errors="surrogateescape") as f:
            f.write("\n# Private files migrated with this brain: never committed\n"
                    + "\n".join(exclude_line(t) for t in sorted(private)) + "\n")


def merge_phase(source: Path, target: Path, doc: dict, rendered: dict, inst, many=False) -> list:
    """Kernel files this brain fills: settings, own sections, ignore rules, carried lines. With several sources
    each one merges into what the earlier ones left, so nothing a source brought is lost."""
    entries, name = doc["entries"], doc["name"]
    merged = []
    doc.pop("settings_archive", None)  # set only below, never taken from a plan file
    doc.pop("settings_archive_sha", None)
    if SETTINGS in entries and destiny(entries[SETTINGS]) == "merge":
        kernel = (target / SETTINGS).read_bytes() if many else rendered[SETTINGS]
        old = read_source(source, SETTINGS)
        put(target, SETTINGS, merged_settings(old, kernel, entries, rendered, inst))
        merged.append(SETTINGS)
        if not settings_shape(old):  # its hooks could not be read: kept byte for byte, named in the note (M1)
            # Never a place the plan gives a source file (copied, archived or dropped there), nor one on disk.
            planned = {nfc(r) for r in entries} | {nfc(str(t)) for r, e in entries.items() if (t := final_to(r, e, name))}
            copy, n = archive_path(name, SETTINGS), 1
            while nfc(copy) in planned or (target / copy).exists() or (target / copy).is_symlink():
                n += 1
                copy = archive_path(name, f".claude/settings-{n}.json")
            put(target, copy, old)
            merged.append(copy)  # committed with the rest
            doc["settings_archive"] = copy  # nothing_lost reads it back, against the bytes archived here
            doc["settings_archive_sha"] = hashlib.sha256(old).hexdigest()
            note = (f"`{SETTINGS}`: its hooks could not be read, so the kernel's hooks are in place; its permissions "
                    f"and sandbox lists were kept. The original is archived unchanged at `{copy}`.")
            if note not in doc.setdefault("config_conflicts", []):
                doc["config_conflicts"].append(note)
        if sandbox_on(kernel) and not sandbox_on((target / SETTINGS).read_bytes()):
            note = (f"`{SETTINGS}`: sandbox off, as in the old brain: its jobs may read secrets or reach hosts the "
                    "kernel's sandbox blocks. Turn it on once they are allowed in it.")
            if note not in doc.setdefault("config_conflicts", []):
                doc["config_conflicts"].append(note)
    if map_kept(doc) and kernel_rows(target, rendered):
        merged.append(CAPABILITY_MAP)
    for rel, e in sorted(entries.items()):  # a brain's own sections in kernel files; its ignore rules
        if e["group"] != "kernel" or destiny(e) != "merge" or rel == SETTINGS:
            continue
        kernel_text = (target / rel).read_bytes()
        if rel == GITIGNORE:
            # The brain's rules first: in .gitignore a later line wins, and the kernel's must (its secrets, its negations).
            head = f"# From {name}" if many else "# From the migrated brain"
            text = head + "\n" + "\n".join(e["ignore_lines"]) + "\n\n" + kernel_text.decode("utf-8")
            put(target, rel, text.encode("utf-8"))
        elif e.get("own_sections"):
            own = own_sections(read_source(source, rel).decode("utf-8"), kernel_text.decode("utf-8"))[0]
            put(target, rel, with_own_sections(kernel_text, own))
        else:
            continue
        merged.append(rel)
    for rel, e in sorted(entries.items()):  # own sections are never lost to carry or replace either
        if e["group"] != "kernel" or destiny(e) not in ("carry", "replace") or not e.get("own_sections"):
            continue
        kernel_text = (target / rel).read_bytes()
        own = own_sections(read_source(source, rel).decode("utf-8"), kernel_text.decode("utf-8"))[0]
        put(target, rel, with_own_sections(kernel_text, own))
        merged.append(rel)
    if not many:
        merged += config_phase(source, target, doc, rendered, inst)
    carried = [(rel, e) for rel, e in sorted(entries.items()) if destiny(e) == "carry"]
    told = [(rel, e) for rel, e in carried if e["group"] == "instructions"]
    carried = [(rel, e) for rel, e in carried if e["group"] != "instructions"]
    if carried or told:
        path = target / LOCAL_RULES
        text = path.read_bytes().decode("utf-8", "surrogateescape") if path.is_file() else "# Local rules\n"
        names = gone_names(entries, rendered)
        for rel, e in carried:  # only adds: what the brain already had stays byte for byte
            keep = [ln for ln in e["local_lines"] if not stale_in(ln, names)]
            if len(keep) < len(e["local_lines"]):  # a rule for a file that does not come stays behind (the note)
                e["stale_lines"] = [ln for ln in e["local_lines"] if ln not in keep]
            if not keep:
                continue
            text += ("" if text.endswith("\n") else "\n") + (f"\n## From {name}: {rel}\n\n" if many else f"\n## From {rel}\n\n")
            text += "\n".join(f"- {ln}" for ln in keep) + "\n"
        for rel, e in told:  # a folder's instructions, chosen to be the brain's: the whole text, under its origin
            body = read_source(source, rel).decode("utf-8")
            text += ("" if text.endswith("\n") else "\n") + f"\n## From {name}: {rel}\n\n" + body
            text += "" if body.endswith("\n") else "\n"
        put(target, LOCAL_RULES, text.encode("utf-8", "surrogateescape"))
        merged.append(LOCAL_RULES)
    return merged


def config_phase(source: Path, target: Path, doc: dict, rendered: dict, inst, many=False) -> list:
    """The config block: the kernel's plus this brain's values. With several sources it merges into the block
    so far, and the brain's own name never comes from a source. A brain that names no conversation language
    spoke Italian (before 0.3.70 there was no other) and keeps it; a plain folder gets the install's default."""
    entries = doc["entries"]
    base = (target / CONFIG).read_bytes()
    new = base
    if CONFIG in entries and entries[CONFIG]["group"] == "kernel" and destiny(entries[CONFIG]) != "archive":
        new = merged_config(base, read_source(source, CONFIG), base if many else rendered[CONFIG], inst,
                            drop=("brain_name",) if many else ())
    if doc["kind"] == "brain":
        there = (source / CONFIG).is_file() and not (source / CONFIG).is_symlink()
        conf = read_block(read_source(source, CONFIG)) if there else {}
        new = inst.with_language(new, conf.get("conversation_language", "it"))
    elif new == base:
        return []
    put(target, CONFIG, new)
    return [CONFIG]


def own_alive(doc: dict, rel: str) -> bool:
    e = doc["entries"].get(rel)
    return e is not None and destiny(e) in ("keep", "convert")


def created_now(doc: dict) -> dict:
    """The planned new files, less the cards of own agents the owner's decisions dropped or archived."""
    return {meta: text for meta, text in doc.get("created", {}).items()
            if not AGENT_CARD_RE.fullmatch(meta) or own_alive(doc, ".claude/agents/" + meta[len(".brain/agents/"):])}


def map_kept(doc: dict) -> bool:
    e = doc["entries"].get(CAPABILITY_MAP)
    return e is not None and destiny(e) == "keep"


def rows_now(doc: dict) -> list:
    """Capability rows for own agents and skills still coming. A map the owner kept gets them too, at its end,
    its own bytes untouched: an owner without a master never adds them by hand (the owner, 2026-11-10)."""
    return [r for r in doc.get("capability_rows", []) if own_alive(doc, r["path"])]


def convert_phase(source: Path, target: Path, doc: dict, ctx, done=None) -> list:
    """Converted pages and new raw records. `done` (several sources): places an earlier source already wrote;
    an identical page is converted once, from the first source, so its dates are the first source's."""
    converted = []
    for rel, e in sorted(doc["entries"].items()):
        if destiny(e) != "convert":
            continue
        if done is not None:
            if e["to"] in done:
                continue
            done.add(e["to"])
        new, changes, flags = convert(page_kind(rel), rel, read_source(source, rel), ctx, e.get("status"))
        e.setdefault("changes", changes)
        if flags and not e.get("to_review"):
            e["to_review"] = flags
        put(target, e["to"], new)
        converted.append(e["to"])
    for meta, text in sorted(created_now(doc).items()):
        put(target, meta, text.encode("utf-8"))
        converted.append(meta)
    if add_capability_rows(target, rows_now(doc)):
        converted.append(CAPABILITY_MAP)
    return converted


def add_capability_rows(target: Path, rows: list) -> bool:
    """Rows for own agents and skills the map does not name yet, in one section at its end."""
    path = target / CAPABILITY_MAP
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    new = [r["row"] for r in rows if not mentioned(r["name"], text)]
    if not new:
        return False
    if OWN_CAPS not in text:
        text = (text.rstrip("\n") + "\n\n" if text else "") + (
            f"{OWN_CAPS}\n\nThe brain's own agents and skills, registered so drift checks know them; each one "
            f"still waits for a capability assessment.\n\n{OWN_CAPS_HEAD}")
    put(target, CAPABILITY_MAP, (text.rstrip("\n") + "\n" + "\n".join(new) + "\n").encode("utf-8"))
    return True


MERGED_BODY = ("Settings and config: the kernel's, plus this brain's permissions, kept hooks and values. "
               "Local rules carried from kernel files.")
CONVERTED_BODY = "Only frontmatter and known structural lines; bodies are byte for byte. Revert this commit to undo them."


def build(source: Path, target: Path, release: Path, doc: dict, rendered: dict, inst, ctx: Context, env) -> None:
    """The new brain, one commit per kind of change, so its history reads by itself."""
    install(release, target, doc, env)
    who = identity_args(target, doc["values"], env)
    commit(target, "kernel", None, env=env, body=f"Pangea {doc['release']}, written by install.py.", identity=who)
    copied, local, private = copy_phase(source, target, doc, ctx)
    write_excludes(target, local, private)
    commit(target, "migrated: copied as they were", copied, env=env, identity=who,
           body=f"From {source}, at {doc['head'] or 'no commit'}. Destinies per path in the plan; "
                f"the history stays in the source.")
    merged = merge_phase(source, target, doc, rendered, inst)
    commit(target, "migrated: kernel files merged", merged, env=env, identity=who, body=MERGED_BODY)
    converted = convert_phase(source, target, doc, ctx)
    commit(target, "migrated: formats converted", converted, env=env, identity=who, body=CONVERTED_BODY)
    doc["_identity"] = who


def final_counts(doc: dict) -> dict:
    counts = {"kernel": 0, "copied": 0, "converted": 0, "archive": 0, "left": 0, "local": 0, "dropped": 0,
              "created": len(doc.get("created", {})), "private": 0, "inactive": 0}
    for e in doc["entries"].values():
        d = destiny(e)
        if e["group"] == "instructions" and d in ("inactive", "carry"):
            counts["inactive"] += 1
        elif e["group"] == "left":
            counts["left"] += 1
        elif d == "private":
            counts["private"] += 1
        elif d == "local":
            counts["local"] += 1
        elif d == "archive":
            counts["archive"] += 1
        elif d == "convert":
            counts["converted"] += 1
        elif d == "drop":
            counts["dropped"] += 1
        elif d in ("keep", "move"):
            counts["copied"] += 1
        else:
            counts["kernel"] += 1
    return counts


MD_LINK_RE = re.compile(r"\]\(([^)\s]+)\)")


def moved_link_lines(doc: dict, source: Path) -> list:
    """Relative Markdown links that a move breaks (work-brain 2026-11-11: wiki pages and a journal moved under
    projects/<name>/brain/), each listed with the path that works now; re_aim_links() fixes them."""
    return list(dict.fromkeys(f"- `{here}`: link `{link}` now resolves at `{fixed}`"
                              for here, link, fixed in moved_link_fixes(doc, source)))


def re_aim_links(target: Path, doc: dict, source: Path) -> list:
    """Rehearsal 2026-11-21: a listed link left the lint failing after the merge. After the placement checks,
    each broken link is rewritten in the new brain's file to the path that works; returns the files changed."""
    fixes = {}
    for here, link, fixed in moved_link_fixes(doc, source):
        fixes.setdefault(here, {})[link] = fixed
    changed = []
    for here, links in sorted(fixes.items()):
        f = target / here
        if not f.is_file():
            continue
        try:
            text = f.read_bytes().decode("utf-8")  # bytes: line endings stay as they were
        except (OSError, UnicodeError):
            continue
        new = MD_LINK_RE.sub(lambda m: f"]({links.get(m.group(1), m.group(1))})", text)
        if new != text:
            f.write_bytes(new.encode("utf-8"))
            changed.append(here)
    return changed


def moved_link_fixes(doc: dict, source: Path) -> list:
    """(file in the new brain, link as written, link that works there) for each relative link a move broke."""
    entries, name = doc["entries"], doc["name"]

    def where(rel: str):
        e = entries.get(rel)
        if not e:
            return None
        if e.get("group") == "kernel" and destiny(e) in ("same", "replace", "merge", "carry", "keep"):
            return rel
        return final_to(rel, e, name)

    out = []
    for rel, e in sorted(entries.items()):
        if not rel.endswith(".md") or e.get("group") not in ("data", "own") or destiny(e) == "archive":
            continue
        if doc.get("merged_with") and rel in ("memory/MEMORY.md", "wiki/index.md", LOCAL_RULES):
            continue  # merged into the new brain's own index with its links fixed (moved_links)
        here = final_to(rel, e, name)
        if not here:
            continue
        try:
            text = read_source(source, rel).decode("utf-8")
        except (OSError, UnicodeError):
            continue
        for m in MD_LINK_RE.finditer(text):
            link = m.group(1)
            path, sep, frag = link.partition("#")
            if not path or path.startswith("/") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", path):
                continue
            old = posixpath.normpath(posixpath.join(posixpath.dirname(rel), path))
            new = where(nfc(old)) if not old.startswith("../") else None
            if not new:
                continue
            fixed = posixpath.relpath(new, posixpath.dirname(here) or ".") + sep + frag
            # Broken only if the link as written, read from its new place, misses: `./q.md` and `q.md` are one link.
            if posixpath.normpath(posixpath.join(posixpath.dirname(here), path)) != new:
                out.append((here, link, fixed))
    return list(dict.fromkeys(out))


def plain_where(doc: dict) -> str:
    name, layout = doc["name"], doc.get("layout") or {"whole": True}
    if layout.get("whole"):
        return f"this folder's files are at `projects/{name}/`"
    return (f"this folder's code is at `projects/{name}/`, its sources at `raw/{name}/` with a record each "
            f"(`projects/{name}/{INGEST_QUEUE}` lists what to ingest; no wiki page was written)")


def note_text(doc: dict, source: Path) -> str:
    entries = doc["entries"]
    name = doc["name"]
    left = sorted((rel, e) for rel, e in entries.items() if e["group"] == "left")
    archived = sorted((rel, e) for rel, e in entries.items() if destiny(e) == "archive")
    review = []
    for rel, e in sorted(entries.items()):
        for flag in e.get("to_review", []):
            review.append(f"- `{rel}`: {flag}")
        if e.get("local_lines") and e["group"] == "kernel":
            how = {"carry": f"carried to `{LOCAL_RULES}`", "keep": "kept: the brain's own version stays",
                   "merge": "not carried (own sections were appended; these stay in the source)"}.get(destiny(e)) or (
                f"covered by {e['by']}" if e.get("by") else "code: the kernel's text replaced it")
            review.append(f"- `{rel}`: local lines, {how}:")
            review += [f"    - {ln}" for ln in e["local_lines"]]
        if e["group"] == "kernel" and destiny(e) == "keep":
            review.append(f"- `{rel}`: the brain's own version of a kernel file, kept ({e.get('reason', '')}); "
                          "each kernel update merges its changes into it, a conflict leaves it as it is")
        if destiny(e) == "drop":
            review.append(f"- `{rel}`: not brought, {e.get('by')} takes over ({e.get('reason')})")
    review += [f"- `{meta}`: " + ("card of an own agent, read from its frontmatter: complete its purpose, limits "
                                  "and evals" if meta.startswith(".brain/agents/") else
                                  "the folders to ingest into the wiki, one line each" if meta.endswith("/" + INGEST_QUEUE)
                                  else "new record of a raw file, classification private, never guessed")
               for meta in sorted(created_now(doc))]
    review += [f"- `{CAPABILITY_MAP}`: own {r['kind']} `{r['name']}` registered (row cap-{r['name']}, unless the map "
               "already named it): assess it" for r in rows_now(doc)]
    if map_kept(doc):
        review += [f"- `{CAPABILITY_MAP}`: kept as it was; rows for the skills and agents it did not name were added "
                   "at its end"]
    for rel, e in sorted(entries.items()):
        if e.get("stale_lines"):
            review.append(f"- `{rel}`: local lines not carried, they name a file that does not come:")
            review += [f"    - {ln}" for ln in e["stale_lines"]]
    review += [f"- {line}" for line in doc.get("config_conflicts", [])]
    links = moved_link_lines(doc, source)
    if links:
        review.append("- links a move broke, re-aimed after the checks in the files that came (commit "
                      "`migrated: links re-aimed`; a private file is fixed in place, not committed; a file "
                      "missing there or not UTF-8 is left as it was, and the lint names its links):")
        review += ["    " + ln for ln in links]
    if doc.get("memory_overflow"):
        review.append(f"- `memory/MEMORY.md`: {len(doc['memory_overflow'])} index lines moved verbatim to "
                      f"`{BACKLOG}`, over the session-start budget (the memories stay in insights/):")
        review += [f"    - {ln}" for ln in doc["memory_overflow"]]
    told = sorted((rel, e) for rel, e in entries.items() if e["group"] == "instructions")
    lines = [f"# Migrated from {name}", "",
             f"Source: `{source}`, untouched. Its Git history stays there, at `{doc['head'] or 'no commit'}`.",
             f"Release: {doc['release']}. Per-path record: the plan beside this brain; `{MIGRATED}`.", ""]
    if doc.get("kind") != "brain" and not doc.get("merged_with"):
        lines += [f"Layout: {plain_where(doc)}.", ""]
    if doc.get("merged_with"):
        mine = (f"this source's seeds, logs, history and journal are at `projects/{name}/brain/`"
                if doc.get("kind") == "brain" else plain_where(doc))
        lines += [f"Merged in one brain with: {', '.join(doc['merged_with'])}. Wiki, memory insights, raw sources and "
                  f"own tools are shared; {mine}. "
                  "Two pages on one subject under different ids cannot be found by a lint: look for them.", ""]
    if told:
        where = {"inactive": "inactive at", "carry": f"carried to `{LOCAL_RULES}`, file inactive at",
                 "keep": "active at", "move": "moved to", "archive": "archived at"}
        lines += ["## Instructions for an agent", "",
                  ("This folder had instructions for an agent. " if doc.get("kind") != "brain" else "")
                  + "No harness loads a path marked `.inactive`: read those and carry what the brain should obey "
                    f"into `{LOCAL_RULES}`.", ""]
        lines += [f"- `{rel}`: {where.get(destiny(e), destiny(e))} `{final_to(rel, e, name)}`"
                  + (f" ({e['reason']})" if e.get("reason") else "") for rel, e in told]
        lines += [""]
    private = sorted((rel, e) for rel, e in entries.items() if e["group"] == "private")
    if private:
        groups, volatile = {}, set()
        for rel, e in private:
            key = "/".join(e["to"].split("/")[:3 if e["to"].startswith("projects/") else 2])
            n, size = groups.get(key, (0, 0))
            groups[key] = (n + 1, size + e.get("bytes", 0))
            if e.get("volatile"):
                volatile.add(key)
        lines += ["## Copied, never committed", "",
                  "Ignored by Git in the source, or too big for it: here as they were, hash checked, and kept out of "
                  "Git by `.git/info/exclude`. Back them up the way the source's were.", ""]
        lines += [f"- `{k}`: " + ("the whole folder as it was at apply, not hash checked (live state), "
                                  if k in volatile else f"{n} file(s), ") + f"{size // (1024 * 1024)} MB"
                  for k, (n, size) in sorted(groups.items())]
        lines += [""]
        envs = sorted(e["to"][: -len("/pyvenv.cfg")] for rel, e in private if e["to"].endswith("/pyvenv.cfg"))
        if envs:
            lines += ["### Python environments", "",
                      f"Their scripts name the source's path, `{source}`. When the new brain takes that path (the swap), "
                      "they work as they are. If it stays at another path, rebuild each one there:", ""]
            lines += [f"- `{v}`: `\"{source}/{v}/bin/python\" -m pip freeze > /tmp/req.txt && python3 -m venv --clear "
                      f"\"{v}\" && \"{v}/bin/pip\" install -r /tmp/req.txt`" for v in envs]
            lines += [""]
    if doc.get("jobs"):
        lines += ["## Scheduled jobs", "",
                  "These launchd jobs run from the source's path. Stop each one during the swap, start it after: it then "
                  "runs the new brain from the same path.", ""]
        lines += [f"- `{j['label']}` (`{j['plist']}`): stop `launchctl bootout gui/$(id -u) \"{j['plist']}\"`, start "
                  f"`launchctl bootstrap gui/$(id -u) \"{j['plist']}\"`; "
                  + ("its --dry-run was compared before and after." if j.get("dry_run") else "no --dry-run: not run here.")
                  for j in doc["jobs"]]
        lines += [""]
    auto = sorted((rel, e) for rel, e in entries.items() if is_auto(e))
    if auto:
        lines += ["## Settled automatically", "",
                  "Lines that waited for a decision, settled by the one command so the brain works as before. "
                  "Change any of them by hand in the plan and migrate again, or fix the file in the new brain.", ""]
        lines += [f"- `{rel}`: {e['decision']}" + (f" (status {e['status']})" if e.get("status") else "")
                  + (", owner both" if e.get("owner") == "both" else "")
                  + (f": {e['reason']}" if e.get("reason") else "") + f"; it waited because {e.get('why', 'review')}"
                  for rel, e in auto]
        lines += [""]
    lines += [
             "## Left behind", "", "Not copied. Listed by path only; these files are still in the source.", ""]
    lines += [f"- `{rel}`: {e['why']}" for rel, e in left] or ["Nothing."]
    lines += ["", "## Archived", "", f"Here, under `archive/from-{name}/`, unchanged.", ""]
    lines += [f"- `{rel}`: {e.get('reason') or e['why']}" for rel, e in archived] or ["Nothing."]
    lines += ["", "## To review", "", "Values set by the tool or lines the kernel replaced; the owner decides.", ""]
    lines += review or ["Nothing."]
    return "\n".join(lines) + "\n"


def nothing_lost(source: Path, target: Path, doc: dict, rendered: dict, env=None, taken=frozenset()) -> list:
    """Every source file has one destiny, and the new brain honours it, read back from disk and Git. `taken`:
    places another source fills, where this source's left or dropped file may rightly stand."""
    problems = []
    entries = doc["entries"]
    name = doc.get("name", source.name)
    tracked = {nfc(p) for p in stdout_of(git(target, "ls-files", "-z", env=env)).split("\0")}
    carried = any(destiny(e) == "carry" for e in entries.values())
    try:
        now = scan(source, doc.get("kind") == "brain", env, doc.get("excludes") or ())
    except Refused:  # the source changed under its excludes: the digest check, last, reports it
        now = {}
    for rel, item in sorted(now.items()):
        if rel not in entries and pinned(item):  # working state and what stays behind may appear any time
            problems.append(f"{rel}: in the source, no destiny in the plan")
    for rel, e in sorted(entries.items()):
        d, to = destiny(e), final_to(rel, e, name)
        if e["group"] == "left":
            where = rel if doc.get("kind") == "brain" else plain_to(rel, doc.get("layout"), name)
            if rel.endswith("/") or rel in rendered or rel in MACHINE_FILES or where in taken:
                continue
            if where == ".git":  # a worktree's pointer file: the .git there is the new brain's own repository
                continue
            if os.path.lexists(target / where):
                problems.append(f"{rel}: left behind in the plan, present in the new brain")
        elif d == "drop":
            if rel not in rendered and rel not in taken and os.path.lexists(target / rel):
                problems.append(f"{rel}: dropped in the plan, present in the new brain")
        elif e["group"] == "instructions":
            problems += copy_problems(source, target, rel, e, d, to, tracked, carried)
            if d == "carry":
                rules = (target / LOCAL_RULES).read_bytes() if (target / LOCAL_RULES).is_file() else b""
                if read_source(source, rel) not in rules:
                    problems.append(f"{rel}: carried, and its text is not in {LOCAL_RULES}")
        elif d in ("same", "replace", "merge", "carry"):
            if not (target / rel).is_file():
                problems.append(f"{rel}: kernel path missing from the new brain")
            elif d in ("merge", "carry", "replace") and (e.get("own_sections") or e.get("ignore_lines")):
                have = set(lines_of((target / rel).read_bytes()))
                problems += [f"{rel}: {ln!r} did not arrive" for ln in e.get("own_sections", []) + e.get("ignore_lines", [])
                             if ln not in have]
        else:
            problems += copy_problems(source, target, rel, e, d, to, tracked, carried)
    kept, want = doc.get("settings_archive"), doc.get("settings_archive_sha")  # M1: archived byte for byte, committed
    if kept and not ((target / kept).is_file() and hashlib.sha256((target / kept).read_bytes()).hexdigest() == want
                     and nfc(kept) in tracked):
        problems.append(f"{kept}: the original {SETTINGS} is not archived unchanged in the new brain")
    for meta in created_now(doc):
        if meta not in tracked:
            problems.append(f"{meta}: {created_label(meta).split(' ', 1)[1]} missing from the new brain")
    cap = (target / CAPABILITY_MAP).read_text(encoding="utf-8") if (target / CAPABILITY_MAP).is_file() else ""
    problems += [f"{r['path']}: not named in {CAPABILITY_MAP}" for r in rows_now(doc)
                 if not mentioned(r["name"], cap)]
    return problems


def copy_problems(source: Path, target: Path, rel: str, e: dict, d: str, to: str, tracked: set, carried: bool) -> list:
    path = target / to
    if d == "private" and e.get("volatile"):
        if not path.is_dir() or path.is_symlink():
            return [f"{rel}: its copy at {to} is missing"]
        return [f"{rel}: private, committed by mistake"] if any(t.startswith(to) for t in tracked) else []
    if d == "private":
        if e.get("link"):
            ok = path.is_symlink() and hashlib.sha256(("link:" + os.readlink(path)).encode(
                "utf-8", "surrogateescape")).hexdigest() == e["sha256"]
        else:
            ok = path.is_file() and not path.is_symlink() and file_sha(target, to) == e["sha256"]
        if not ok:
            return [f"{rel}: its private copy at {to} is missing or does not match by hash"]
        return [f"{rel}: private, committed by mistake"] if to in tracked else []
    if not path.is_file() or path.is_symlink():
        return [f"{rel}: must be at {to}, it is not"]
    data = path.read_bytes()
    if d == "local":
        if sha(data) != e["sha256"]:
            return [f"{rel}: its copy at {to} does not match by hash"]
        return [f"{rel}: working state, committed by mistake"] if to in tracked else []
    out = [] if to in tracked else [f"{rel}: at {to} but not committed"]
    if reids(rel, e):  # its id follows the new path; the body stays
        try:
            if not same_body(page_kind(rel), read_source(source, rel), data):
                out.append(f"{rel}: moved with a new id, and its body changed")
        except (OSError, UnicodeError) as exc:
            out.append(f"{rel}: cannot compare the body ({exc})")
    elif d == "convert":
        try:
            old = read_source(source, rel)
            if not same_body(page_kind(rel), old, data):
                out.append(f"{rel}: converted, and its body changed")
        except (OSError, UnicodeError) as exc:
            out.append(f"{rel}: cannot compare the body ({exc})")
    elif (to == LOCAL_RULES and carried) or to in (CAPABILITY_MAP, BACKLOG):  # only added after the owner's bytes
        if not data.startswith(read_source(source, rel)):
            what = {LOCAL_RULES: "carried lines", CAPABILITY_MAP: "added rows"}.get(to, "moved index lines")
            out.append(f"{rel}: {what} must only add to it")
    elif sha(data) != e["sha256"]:
        out.append(f"{rel}: its copy at {to} does not match by hash")
    return out


def unrooted(text: str, tree: Path) -> str:
    for form in sorted({str(tree.resolve()), str(tree)}, key=len, reverse=True):  # /private/var before /var
        text = text.replace(form, "<brain>")
    return text


BLOCK_RE = re.compile(r"^={20,}\n(?:FAIL|ERROR): .*?(?=^={20,}\n(?:FAIL|ERROR): |^-{20,}\nRan \d|\Z)", re.M | re.S)
SUMMARY_RE = re.compile(r"^(Ran \d+ tests? in .*|FAILED \(.*\)|OK( \(.*\))?)$", re.M)
SHOWN_MAX = 200_000


def failure_output(out: str) -> str:
    """Every FAIL and ERROR block of a unittest run, whole, and its summary. The 0.3.58 tail kept the last 1500
    characters, which were the lint warnings the tests print, and cut the tracebacks (personal-brain trial on 0.3.59,
    2026-11-09). Output that is not a unittest run: its end."""
    blocks = [m.group(0).rstrip("\n") for m in BLOCK_RE.finditer(out)]
    if not blocks:
        return out[-4000:]
    shown = "\n\n".join(blocks + ["\n".join(m.group(0) for m in SUMMARY_RE.finditer(out))])
    return shown if len(shown) <= SHOWN_MAX else shown[:SHOWN_MAX] + "\n[cut here: the whole output is in the log file]"


SUITE_RUNNER = ".claude/skills/brain-lint/scripts/test_run.py"
SUITE_TIMEOUT = 3600  # ~20x the measured parallel run (185 s on 12 cores, 0.3.64 release pass)
FILE_TIMEOUT = 900  # one test file run alone, after a parallel run that did not finish (batch 2, B7)
RETRY_TOTAL = 7200  # all the file-by-file runs together


def _reap(p) -> None:
    """Collect a killed run in bounded time: a test child that left the group (setsid) may keep the pipes open,
    and an unbounded communicate() would wait for it, so the limit would not be hard."""
    try:
        p.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        for f in (p.stdout, p.stderr):
            try:
                f.close()
            except (OSError, AttributeError):
                pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def _run_group(cmd, tree: Path, timeout: float, env):
    """(exit code, stdout, stderr), or None when it did not finish in time: then its whole process group is
    killed, so no test process outlives the run."""
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen(cmd, cwd=str(tree), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)
    try:
        out, err = p.communicate(timeout=max(1, timeout))
    except BaseException as exc:  # a timeout, or Ctrl-C, which no longer reaches the suite's own group
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        else:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        _reap(p)
        if isinstance(exc, subprocess.TimeoutExpired):
            return None
        raise
    return p.returncode, out, err


RUN_HEADER_RE = re.compile(r"^== (.+?): exit (-?\d+), [\d.]+ s ==$", re.M)
FAIL_LINE_RE = re.compile(r"^(?:FAIL|ERROR): \S+ \(", re.M)


def _judged(code: int, log: str) -> tuple:
    """(exit code, log) of a parallel run, judged per test file from the runner's headers: a file with no tests
    (exit 5) is not a failure, and a file that failed with no FAIL or ERROR line (a crash) gets an ERROR line of
    its own, so another file's failures never hide it. A log without headers is returned as it is."""
    heads = list(RUN_HEADER_RE.finditer(log))
    if not heads:
        return code, log
    crashed, failed = [], False
    for i, m in enumerate(heads):
        rc = int(m.group(2))
        if rc in (0, 5):
            continue
        failed = True
        block = log[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(log)]
        if not FAIL_LINE_RE.search(block):
            crashed.append(f"ERROR: {m.group(1)} (exit {rc})\n")
    if failed:
        return 1, log + "".join(crashed)
    return (0 if any(m.group(2) == "0" for m in heads) else 5), log


def run_suite(tree, timeout: float, env=None) -> tuple:
    """(exit code, output, timed out) of the kernel suite in tree. Through the tree's own test_run.py, which runs
    the test files in parallel (one after another the suite took 1504 s on a 12-core Mac, 0.3.64), its output
    read from the log it names inside the tree; plain discover when the tree has no runner or the runner does
    not report. A run that does not finish gives (-1, "did not finish in N s", True)."""
    tree = Path(tree)
    t0 = time.monotonic()
    late = (-1, f"did not finish in {timeout} s", True)
    if (tree / SUITE_RUNNER).is_file():
        r = _run_group([sys.executable, "-B", SUITE_RUNNER, "--root", str(tree)], tree, timeout, env)
        if r is None:
            return late
        try:
            log = Path(json.loads(r[1])["log"]).resolve()
            log.relative_to(tree.resolve())
            return (*_judged(r[0], log.read_text(encoding="utf-8")), False)
        except (ValueError, KeyError, TypeError, OSError):
            pass  # the runner broke (no git, say): the plain run below, in the time left
    r = _run_group([sys.executable, "-m", "unittest", "discover", "-s", ".brain/evals/hooks"], tree,
                   timeout - (time.monotonic() - t0), env)
    return late if r is None else (r[0], r[1] + r[2], False)


def suite_failures(tree: Path, start: str, env, timeout=3600) -> tuple:
    """(failing test ids, their failure blocks, whole output); no ids only when tests ran and passed. A suite that
    did not run failed."""
    if not (tree / start).is_dir():
        return {f"{start}: not there, no test ran"}, "", ""
    late = []
    if start == KERNEL_SUITE:  # the tree's parallel runner; a run that does not finish is run file by file (B7)
        code, raw, timed_out = run_suite(tree, timeout, env)
        if timed_out:
            got = retry_by_file(tree, start, env)
            if got is None:
                return {f"{start}: {raw}"}, "", ""
            code, raw, late = got
    else:  # its own process group too, killed whole when it does not finish (migration 0085)
        folder = start if not start.startswith("-") else "./" + start  # not an option of unittest
        r = _run_group([sys.executable, "-m", "unittest", "discover", "-s", folder], tree, timeout, env)
        if r is None:
            return {f"{start}: did not finish in {timeout} s"}, "", ""
        code, raw = r[0], r[1] + r[2]
    out = unrooted(raw, tree)
    ran = re.findall(r"^Ran (\d+) tests?", out, re.M)  # the last: a parallel run's summary comes last
    if not late and (code == 5 or (ran and ran[-1] == "0")):  # exit 5 only since Python 3.12
        return {f"{start}: no test ran"}, failure_output(out), out
    if code == 0 and not late:
        return set(), "", ""
    keys = {f"{name} ({where})" for name, where in FAIL_RE.findall(out)}
    if not keys and not late:
        keys = {f"exit {code}"}
    return keys | set(late), failure_output(out), out


def retry_by_file(tree: Path, start: str, env):
    """(exit code, output, late keys) of the suite run again one test file at a time, FILE_TIMEOUT each and
    RETRY_TOTAL in all, after a parallel run that did not finish (batch 2, B7: a slow or loaded Mac). A file that
    does not finish alone, or that the total leaves unstarted, is a late key: unjudged, never "not worse". None
    when the folder has no test file."""
    folder = Path(tree) / start
    files = sorted(p.name for p in folder.glob("test*.py") if p.is_file()) if folder.is_dir() else []
    if not files:
        return None
    t0 = time.monotonic()
    parts, late, ran, failed = [], [], 0, False
    for name in files:
        left = RETRY_TOTAL - (time.monotonic() - t0)
        if left < 1:
            late.append(f"{name} (not started): did not finish in {RETRY_TOTAL} s")
            continue
        limit = min(FILE_TIMEOUT, left)
        s0 = time.monotonic()
        r = _run_group([sys.executable, "-m", "unittest", "discover", "-s", start, "-p", name], tree, limit, env)
        if r is None:
            late.append(f"{name}: did not finish in {FILE_TIMEOUT if limit >= FILE_TIMEOUT else int(limit)} s")
            continue
        out = r[1] + r[2]
        got = re.findall(r"^Ran (\d+) tests?", out, re.M)
        ran += int(got[-1]) if got else 0
        failed = failed or r[0] not in (0, 5)
        parts.append(f"== {name}: exit {r[0]}, {time.monotonic() - s0:.1f} s ==\n{out}")
    summary = (f"Ran {ran} tests in {len(files)} files, one at a time (after a parallel run over "
               f"{SUITE_TIMEOUT} s)\n" + ("FAILED\n" if failed or late else "OK\n"))
    code, log = _judged(1 if failed else (0 if ran else 5), "".join(parts))
    if late and code == 5:
        code = 1  # the files that ran had no tests; the late ones are the failures
    return code, log + summary, late


def unjudged(key: str) -> bool:
    """A key of a check that gave no verdict: it did not finish, could not run, ran no test (the key's last
    clause, a missing folder included: round 7, T9), or failed with a bare exit code naming no test (S9)."""
    return (key.startswith("could not run: ") or bool(re.search(r"[:,] no test ran$", key))
            or bool(re.search(r": did not finish in [\d.]+ s$", key) or re.fullmatch(r"exit -?\d+", key)))


def compared(keys: set, old: set) -> tuple:
    """(worse, same as before) of a check's failure keys against the source's. A check that did not finish or
    could not run (or ran no test, or names no test) is always worse: two runs that both time out never compare
    as "not worse" (migration 0085)."""
    worse = sorted(k for k in keys if k not in old or unjudged(k))
    return worse, sorted(k for k in keys & old if not unjudged(k))


def lint_failures(tree: Path, env) -> tuple:
    """(lint errors, output when they cannot be read, whole output) from the doctor, which also checks the hook
    scripts exist, or the lint."""
    check = DOCTOR if (tree / DOCTOR).is_file() else LINT
    p = subprocess.run([sys.executable, check, "--json"], cwd=str(tree), env=env, capture_output=True, text=True,
                       timeout=900)
    if p.returncode == 0:
        return set(), "", ""
    out = unrooted(p.stdout + p.stderr, tree)
    try:
        rep = json.loads(unrooted(p.stdout, tree))
        keys = ({f"{x.get('check')}: {x.get('detail')}" for x in rep.get("results", []) if x.get("level") == "FAIL"}
                if "results" in rep else {str(x) for x in rep.get("errors", [])})
    except (ValueError, AttributeError):
        keys = set()
    return (keys, "", out) if keys else ({f"exit {p.returncode}"}, failure_output(out), out)


def own_test_folders(doc: dict, rendered: dict) -> list:
    return sorted({str(Path(rel).parent) for rel, e in doc["entries"].items()
                   if destiny(e) == "keep" and e["group"] == "own" and rel not in rendered
                   and Path(rel).name.startswith("test_") and rel.endswith(".py")
                   and str(Path(rel).parent) != KERNEL_SUITE})


def jobs_of(source: Path) -> list:
    """Scheduled jobs (launchd) that run from the source: [{label, plist, args, cwd, dry_run}]. Their
    environment is read again when they run, never written to the plan (it may hold a token)."""
    root, out = str(source), []
    try:
        plists = sorted(LAUNCH_AGENTS.glob("*.plist"))
    except OSError:
        return out
    for pl in plists:
        try:
            d = plistlib.loads(pl.read_bytes())
        except Exception:  # noqa: BLE001  any unreadable or foreign plist is not ours to judge
            continue
        if not isinstance(d, dict):
            continue
        args = [str(a) for a in (d.get("ProgramArguments") or ([d["Program"]] if d.get("Program") else []))]
        cwd = str(d.get("WorkingDirectory") or "")
        if not [a for a in args + [cwd] if a == root or a.startswith(root + "/")]:
            continue
        script = next((a for a in args if a.startswith(root + "/") and a.endswith((".py", ".sh"))), None)
        dry = False
        if script:
            try:
                dry = bool(DRY_RUN_RE.search(Path(script).read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
        out.append({"label": str(d.get("Label") or pl.stem), "plist": str(pl), "script": script, "cwd": cwd,
                    "dry_run": dry})
    return out


def through(rel: str, moves) -> str:
    """A path of the new brain before the reorganise moves, where it is after them (in order)."""
    for a, b in moves or ():
        if rel == a or rel.startswith(a + "/"):
            rel = b + rel[len(a):]
    return rel


def run_job(job: dict, source: Path, tree: Path, env, timeout=900, moves=(), base=None) -> tuple:
    """(exit code, output tail) of a job's --dry-run, its paths moved from the source to tree, then through
    the reorganise moves (paths of `base`, the new brain)."""
    root = str(source)

    def moved(a: str) -> str:
        if not (a == root or a.startswith(root + "/")):
            return a
        new = Path(str(tree) + a[len(root):])
        if moves and base is not None and new != base:
            new = base / through(new.relative_to(base).as_posix(), moves)
        return str(new)

    try:
        d = plistlib.loads(Path(job["plist"]).read_bytes())
        jenv = d.get("EnvironmentVariables") or {}
        args = [str(a) for a in (d.get("ProgramArguments") or ([d["Program"]] if d.get("Program") else []))]
    except Exception as exc:  # noqa: BLE001
        return f"could not read its plist: {type(exc).__name__}", ""
    if not args:
        return "no program in its plist", ""
    run_env = {**clean_env(env), **{str(k): moved(str(v)) for k, v in jenv.items()}, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        p = subprocess.run([moved(a) for a in args] + ["--dry-run"], cwd=moved(job["cwd"]) if job["cwd"] else str(tree),
                           env=run_env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"could not run: {type(exc).__name__}", ""
    return p.returncode, unrooted(p.stdout + p.stderr, tree)[-1500:]


BASELINE_COPY_MAX = 4 * 1024 ** 3  # where no clone is possible (ext4), a plain copy up to this size


def baseline_rel(source: Path, path: str) -> str:
    rel = Path(path).relative_to(source).as_posix()
    return "" if rel == "." else rel


def baseline_bytes(source: Path, excludes) -> int:
    """What a plain copy of the source for its baseline would take, excluded paths and secrets left out."""
    total, packages = 0, []
    for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
        base = baseline_rel(source, dirpath)
        whole = any(dirpath == r or dirpath.startswith(r + os.sep) for r in packages)  # as baseline_tree: a
        keep = []  # package tree comes whole, its caches and secret-looking names included
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if excluded_by(posixpath.join(base, d), excludes):
                continue
            if not whole and is_package_dir(full) and not os.path.islink(full):
                packages.append(full)
            elif not whole and (SECRET_RE.match(d) or d in CACHE_DIRS):
                continue
            keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            if excluded_by(posixpath.join(base, f), excludes) or (SECRET_RE.match(f) and not whole):
                continue
            try:
                st = os.lstat(os.path.join(dirpath, f))
            except OSError:
                continue
            total += st.st_size if stat.S_ISREG(st.st_mode) else 0
    return total


def baseline_tree(source: Path, excludes=()):
    """(temp folder, tree): a copy-on-write clone of the source to run its own checks on, so the source is never
    run or written; secrets by name and --exclude paths are not taken. Where cloning is not possible (ext4,
    work-brain 2026-11-11) a plain copy, when the source is at most BASELINE_COPY_MAX and the disk has room;
    else None, and own tests are judged on the new brain alone."""
    tmp = Path(tempfile.mkdtemp(prefix="pangea-migrate-before-")).resolve()  # as the target is: a job comparing paths sees the same
    tree = tmp / source.name
    packages = []
    copying = False
    try:
        for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
            base = Path(dirpath).relative_to(source)
            rbase = baseline_rel(source, dirpath)
            (tree / base).mkdir(parents=True, exist_ok=True)
            whole = any(dirpath == r or dirpath.startswith(r + os.sep) for r in packages)
            for d in list(dirnames):
                full = os.path.join(dirpath, d)
                if excluded_by(posixpath.join(rbase, d), excludes):
                    dirnames.remove(d)
                elif not whole and is_package_dir(full) and not os.path.islink(full):
                    packages.append(full)
                elif not whole and (SECRET_RE.match(d) or d in CACHE_DIRS):
                    dirnames.remove(d)
                elif os.path.islink(os.path.join(dirpath, d)):
                    os.symlink(os.readlink(os.path.join(dirpath, d)), tree / base / d)
                    dirnames.remove(d)
            for f in filenames:
                src = Path(dirpath) / f
                if (SECRET_RE.match(f) and not whole) or excluded_by(posixpath.join(rbase, f), excludes):
                    continue
                if src.is_symlink():
                    os.symlink(os.readlink(src), tree / base / f)
                elif not src.is_file():
                    continue
                elif copying or not clone_file(src, tree / base / f):
                    if not copying:
                        need = baseline_bytes(source, excludes)
                        if need > BASELINE_COPY_MAX or shutil.disk_usage(tmp).free < need * 1.1:
                            raise OSError(f"cannot clone {src}, and a copy would take {need} bytes")
                        copying = True
                    shutil.copy2(src, tree / base / f, follow_symlinks=False)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        return None
    return tmp, tree


def before_checks(source: Path, folders: list, jobs: list, env, excludes=()) -> dict:
    """What the source's own tests and jobs give before the migration, run on a clone of it."""
    out = {"tests": {}, "jobs": {}, "baseline": False}
    made = baseline_tree(source, excludes) if folders or jobs else None
    if made is None:
        return out
    tmp, tree = made
    try:
        out["baseline"] = True
        for folder in folders:
            try:
                out["tests"][folder] = suite_failures(tree, folder, env)[0]
            except (OSError, subprocess.SubprocessError) as exc:
                out["tests"][folder] = {f"could not run: {type(exc).__name__}"}
        for job in jobs:
            out["jobs"][job["label"]] = run_job(job, source, tree, env)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def clean_failures(release: Path, doc: dict, env) -> set:
    """Failing kernel tests of a clean install of the same release and values in a temporary folder, deleted after
    (batch 2, B8, the updater's R3). Only keys that name a test count; a run that gives no verdict, or a file that
    crashed, excuses nothing."""
    tmp = Path(tempfile.mkdtemp(prefix="pangea-clean-install-"))
    try:
        install(release, tmp / "brain", doc, env)
        keys = suite_failures(tmp / "brain", KERNEL_SUITE, env)[0]
    except (OSError, RuntimeError, subprocess.SubprocessError):
        keys = set()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {k for k in keys if not unjudged(k) and not re.search(r"\(exit -?\d+\)$", k)}


def verify(source: Path, target: Path, doc: dict, rendered: dict, suites: bool, env, released=None,
           between=None, release=None) -> tuple:
    """(failures, failure output, same as before, whole logs). The brain must work as it did (the owner, 2026-11-07): its own
    tests and its jobs' --dry-run run on a clone of the source and on the new brain; only what got worse fails.
    A kernel test that also fails on a clean install of the release is the release's own failure (batch 2, B8):
    appended to `released` when given, never a failure of this brain. The owner's files are never replaced for it."""
    failures = [{"check": "nothing lost", "detail": x} for x in nothing_lost(source, target, doc, rendered, env)]
    if between:  # after the copies are checked, before the lint reads the links (B18)
        between()
    run_env = {**clean_env(env), "PYTHONDONTWRITEBYTECODE": "1"}
    tails, same, logs = {}, [], {}
    checks = {}
    folders = own_test_folders(doc, rendered) if suites else []
    jobs = [j for j in doc.get("jobs", []) if j.get("dry_run")] if suites else []
    before = before_checks(source, folders, jobs, run_env, doc.get("excludes") or ())
    if suites:
        checks["the kernel's test suite"] = (None, lambda: suite_failures(target, KERNEL_SUITE, run_env))
        for folder in folders:
            checks[f"own tests in {folder}"] = (folder, lambda f=folder: suite_failures(target, f, run_env))
    checks[f"doctor ({Path(DOCTOR).name})" if (target / DOCTOR).is_file() else f"lint ({Path(LINT).name})"] = (
        None, lambda: lint_failures(target, run_env))
    for label, (folder, run) in checks.items():
        try:
            keys, tail, whole = run()
        except (OSError, subprocess.SubprocessError) as exc:
            keys, tail, whole = {f"could not run: {type(exc).__name__}"}, "", ""
        old = before["tests"].get(folder, set()) if folder else set()
        worse, kept = compared(keys, old)
        if released is not None and label == "the kernel's test suite" and any(not unjudged(k) for k in worse):
            clean = clean_failures(release, doc, run_env)
            excused = sorted(k for k in worse if k in clean)
            released += excused
            worse = [k for k in worse if k not in clean]
        same += [f"{label}: {k}" for k in kept]
        failures += [{"check": label, "detail": k} for k in worse]
        if tail and worse:
            tails[label] = tail
        if whole and worse:
            logs[label] = whole
    tree = target if doc.get("kind") == "brain" else target / "projects" / doc["name"]  # a folder lands there
    for job in jobs:
        code, tail = run_job(job, source, tree, env)
        was = before["jobs"].get(job["label"], (0, ""))[0] if before["baseline"] else 0
        label = f"job {job['label']} --dry-run"
        if code != was:
            failures.append({"check": label, "detail": f"exit {was} before, {code} after"})
            tails[label] = tail
        elif code != 0:
            same.append(f"{label}: exit {code}, as before")
    was, now, budget = always_loaded(source), always_loaded(target), context_budget(target)
    view = dict(rendered)  # the kernel's instructions with this brain's own memory: only carried text counts
    for rel in ALWAYS_LOADED:
        if rel.startswith("memory/") and (target / rel).is_file():
            view[rel] = (target / rel).read_bytes()
    kernel = always_loaded(view)
    if now > max(kernel, budget) + LOADED_SLACK:
        failures.append({"check": "always-loaded instructions", "detail": (
            f"{now} bytes load at every session start ({was} in the old brain, {kernel} for the kernel with this "
            f"brain's memory, budget {budget}): carried text, often what the kernel already covers; run the "
            "instruction-prune skill on the new brain")})
    if (folders or jobs) and not before["baseline"]:
        same.append("no clone of the source could be made: own tests and jobs were judged on the new brain alone")
    change = source_change(source, doc["digest"], doc["entries"], env, excludes=doc.get("excludes") or ())  # last: also catches a test or a job
    if change:  # that wrote to it
        failures.append({"check": "source digest", "detail": change})
    return failures, tails, same, logs


ALWAYS_LOADED = ("CLAUDE.md", "AGENTS.md", "memory/MEMORY.md", "memory/working.md")
IMPORT_RE = re.compile(r"^@(\S+)\s*$", re.M)
LOADED_SLACK = 2000


def always_loaded(root) -> int:
    """Bytes a session loads at start: the instruction files, memory, and every file they import with `@`
    (Claude Code follows imports), each counted once (personal-brain, 2026-11-10: 68,827 bytes, 18,517 before).
    `root` is a folder or the kernel's rendered files ({path: bytes})."""
    def read(rel):
        if isinstance(root, dict):
            return root.get(rel)
        p = root / rel
        try:
            return p.read_bytes() if p.is_file() else None
        except OSError:
            return None

    total, seen, todo = 0, set(), list(ALWAYS_LOADED)
    while todo:
        rel = posixpath.normpath(todo.pop(0))
        if rel in seen or rel.startswith("..") or posixpath.isabs(rel):
            continue
        data = read(rel)
        if data is None:
            continue
        seen.add(rel)
        total += len(data)
        if rel.endswith(".md") and len(seen) < 50:
            todo += IMPORT_RE.findall(data.decode("utf-8", "replace"))
    return total


def context_budget(root: Path) -> int:
    try:
        conf = read_block((root / CONFIG).read_bytes())
        # hard cap (2026-12-06): a config may tighten it, never loosen it (brain_lint errors above it)
        value = int((conf.get("context_budget") or {}).get("total_max_bytes", 25000))
        return min(value, 25000) if value > 0 else 25000  # 0 or negative: unusable, the hard cap (as the lint)
    except (OSError, ValueError, TypeError, AttributeError):
        return 25000


def write_report(target: Path, doc: dict, failures: list, tails: dict, logs=None) -> str:
    """The report, and beside it the whole output of every check that failed (`log`)."""
    path = target.parent / (target.name + ".migrate-report.json")
    log = target.parent / (target.name + ".migrate-log.txt")
    if logs:
        log.write_text("".join(f"===== {label} =====\n{text.rstrip()}\n\n" for label, text in logs.items()),
                       encoding="utf-8", errors="backslashreplace")
    else:
        log.unlink(missing_ok=True)
    path.write_bytes(dump_json({"source": doc["source"], "target": doc["target"], "release": doc["release"],
                                "head": doc["head"], "failures": failures, "output": tails,
                                "log": str(log) if logs else None}))
    return str(path)


def review_release(tgt: Path, doc: dict, inst, released: list, env, who) -> str:
    """The release's own failures as open review items in the new brain (source "migrate"), for its first session
    to fix (batch 2, D1), and named in the migration note, committed."""
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(tgt), env=env, capture_output=True, text=True)
    path = inst.write_review(tgt, doc["release"], head.stdout.strip() or None, released, source="migrate")
    rel = note_path(doc["name"])
    text = (tgt / rel).read_text(encoding="utf-8", errors="backslashreplace")
    text = text.rstrip("\n") + ("\n\n## Release tests failing also on a clean install\n\n"
                                "Not this brain's failures: open items in `" + path + "` for the first session to fix "
                                "(security ones first), never by loosening a test.\n\n"
                                + "".join(f"- `{k}`\n" for k in released))
    put(tgt, rel, text.encode("utf-8", "backslashreplace"))
    commit(tgt, "migrated: release failures noted", [rel], env=env, identity=who)
    return path


def apply(source, target, release, plan_file=None, env=None, suites=True, auto=False) -> dict:
    release = Path(release).resolve()
    source, several = one_or_many(source)
    if several:
        if auto:
            return {"result": "refused", "reason": "automatic decisions are for one source (pangea.py migrate)"}
        return apply_many(several, target, release, plan_file, env, suites)
    r = {"result": "failed", "release": None, "target": None, "plan": None, "counts": {}, "reason": "", "problems": [],
         "report": None, "source_digest": None, "same_as_before": []}
    try:
        inst = load_installer(release)
        src, tgt = check_paths(source, target, inst)
        path = plan_location(src, tgt, plan_file)
        r.update(target=str(tgt), plan=str(path))
        if not path.is_file():
            raise Refused(f"no plan at {path}: run --plan first")
        doc = load_json(path)
        if doc.get("source") != str(src) or doc.get("target") != str(tgt):
            raise Refused(f"the plan is for {doc.get('source')} to {doc.get('target')}: run --plan again")
        problems = inst.manifest_problems()
        if problems:
            return {**r, "reason": f"release does not match its manifest: {problems[:5]}"}
        r["release"] = inst.version()
        if doc.get("release") != r["release"]:
            raise Refused(f"the plan is for release {doc.get('release')}: run --plan again")
        fresh = make_plan(src, tgt, release, inst, doc["values"], doc.get("profile"), env,
                          excludes=doc.get("excludes") or ())
        doc, moved, edited = replanned(doc, fresh)
        if moved:
            r["replanned"] = moved
        if edited:
            return {**r, "result": "refused", "reason": f"{len(edited)} plan lines differ from --plan: settle with "
                                                        "decision fields only, or plan again", "problems": edited}
        for rel, e in doc["entries"].items():  # derived, never settled by hand
            for field in ("own_sections", "ignore_lines", "bytes", "link", "clash", "id_clash"):
                e.pop(field, None)
                if field in fresh["entries"][rel]:
                    e[field] = fresh["entries"][rel][field]
        short = space_problem(src, tgt, doc["entries"])
        if short:
            raise Refused(short)
        rendered = inst.render({**doc["values"], ph("KERNEL_VERSION"): doc["release"]}, doc.get("profile"))[0]
        ctx = Context(src, doc["name"], doc["values"][ph("TIMEZONE")], load_parser(release), env)
        ctx.raw_copies = fresh["raw_copies"]
        if auto:  # lines still open (a plan made without auto, or opened again by a replan): settled, written back
            settled = auto_settle(doc, src, rendered, inst, ctx)
            if settled:
                r["auto"] = settled
            if settled or moved:  # the plan on disk is what the swap and its secrets list read afterwards
                path.write_bytes(dump_json(doc))
        problems = plan_problems(src, doc, rendered, inst, ctx)
        if problems:
            return {**r, "result": "refused", "reason": f"{len(problems)} plan lines to settle", "problems": problems}
    except Refused as exc:
        return {**r, "result": "refused", "reason": str(exc)}
    except Exception as exc:  # reported, never raised
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:600]}
    try:
        build(src, tgt, release, doc, rendered, inst, ctx, env)
        who = doc.pop("_identity")
        counts = final_counts(doc)
        record = {"source": str(src), "head": doc["head"], "uncommitted": doc["uncommitted"], "release": doc["release"],
                  "date": dt.date.today().isoformat(), "digest": doc["digest"], "counts": counts}
        put(tgt, MIGRATED, dump_json(record))
        put(tgt, note_path(doc["name"]), note_text(doc, src).encode("utf-8", "backslashreplace"))
        recorded = [MIGRATED, note_path(doc["name"])]
        commit(tgt, "migrated: record", recorded, env=env, identity=who,
               body=f"Where this brain came from, and what the owner should read: {note_path(doc['name'])}.")
        r.update(counts=counts, source_digest=doc["digest"])
        def between():  # batch 2, B18: as apply_many does
            aimed = re_aim_links(tgt, doc, src)
            if aimed:
                ignored = set(stdout_of(git(tgt, "check-ignore", "--stdin", "-z", env=env, check=False,
                                            stdin=b"\0".join(x.encode("utf-8") for x in aimed) + b"\0")).split("\0"))
                aimed = [x for x in aimed if x not in ignored]  # a private file is fixed in place, never staged
            if aimed:
                commit(tgt, "migrated: links re-aimed", aimed, env=env, identity=who,
                       body="Relative links that the placement broke now point where their files are; each is "
                            "listed in the note.")
        released = []
        failures, tails, same, logs = verify(src, tgt, doc, rendered, suites, env, released=released,
                                             between=between, release=release)
        r["same_as_before"] = same
        if released:
            r["release_failures"] = released
            r["review"] = review_release(tgt, doc, inst, released, env, who)
        synced = sync_live(src, tgt, doc, env, failures=failures)
        if synced:
            r["working_state_after_checks"] = synced
    except Exception as exc:  # reported, never raised: the source was only read
        failures = [{"check": "apply", "detail": f"{type(exc).__name__}: {exc}"}]
        r["report"] = write_report(tgt, doc, failures, {})
        return {**r, "reason": failures[0]["detail"][:600]}
    if failures:
        r["report"] = write_report(tgt, doc, failures, tails, logs)
        lines = [f"{f['check']}: {f['detail']}" for f in failures]
        return {**r, "result": "needs-review", "problems": lines[:20],
                "reason": f"{len(failures)} checks failed; the target stays for a look: " + "\n".join(x[:200] for x in lines)[:1300]}
    return {**r, "result": "migrated"}


def trial(source, target, release, plan_file=None, env=None) -> dict:
    """The settled plan applied to a throwaway brain beside the target, every check run, then deleted: which own
    tests and jobs would fail on this release, before the real --apply (personal-brain, 2026-11-07). Writes nothing else."""
    release = Path(release).resolve()
    r = {"result": "failed", "target": None, "plan": None, "would_fail": [], "output": {}, "same_as_before": [],
         "reason": ""}
    tmp = None
    source, several = one_or_many(source)
    try:
        inst = load_installer(release)
        if several:
            src, tgt = check_many(several, target, inst)
            path = plan_location_many(src, tgt, plan_file)
        else:
            src, tgt = check_paths(source, target, inst)
            path = plan_location(src, tgt, plan_file)
        r.update(target=str(tgt), plan=str(path))
        if not path.is_file():
            raise Refused(f"no plan at {path}: run --plan first")
        doc = load_json(path)
        if several:
            if not doc.get("multi") or doc.get("target") != str(tgt) or [
                    s.get("source") for s in doc.get("sources", [])] != [str(s) for s in src]:
                raise Refused("the plan is for other sources or another target: run --plan again")
        elif doc.get("source") != str(src) or doc.get("target") != str(tgt):
            raise Refused(f"the plan is for {doc.get('source')} to {doc.get('target')}: run --plan again")
        tgt.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=tgt.parent, prefix=".pangea-trial-")).resolve()  # same volume: clones
        brain = tmp / tgt.name
        doc["target"] = str(brain)
        for sub in doc.get("sources", []) if several else []:
            sub["target"] = str(brain)
        trial_plan = tmp / "plan.json"
        trial_plan.write_bytes(dump_json(doc))
        got = apply(src, brain, release, trial_plan, env)
        r["same_as_before"] = got.get("same_as_before", [])
        if got["result"] in ("refused", "failed"):
            return {**r, "result": got["result"], "reason": got["reason"], "problems": got.get("problems", [])}
        kept = path.parent / (tgt.name + ".trial-log.txt")
        kept.unlink(missing_ok=True)  # one trial, one log: an older one would read as this one's
        if got.get("replanned"):
            r["replanned"] = got["replanned"]
        moved_only = False
        if got.get("report"):
            rep = load_json(Path(got["report"]))  # deleted with the throwaway brain: its output comes back here
            # A live session writing to the source while the checks ran: apply plans again by itself, so it
            # is named here and the release is judged alone (personal-brain trial on 0.3.60).
            moving = [f for f in rep["failures"] if f["check"].startswith("source digest")]
            r["source_moved"] = [f"{f['check']}: {f['detail']}" for f in moving]
            r["would_fail"] = [f"{f['check']}: {f['detail']}" for f in rep["failures"] if f not in moving]
            moved_only = bool(moving) and not r["would_fail"]
            r["output"] = {k: unrooted(v, brain) for k, v in (rep.get("output") or {}).items()}
            if rep.get("log") and Path(rep["log"]).is_file():  # the whole output stays beside the plan
                kept.write_text(unrooted(Path(rep["log"]).read_text(encoding="utf-8", errors="replace"), brain),
                                encoding="utf-8")
                r["log"] = str(kept)
        return {**r, "result": "would-migrate" if got["result"] == "migrated" or moved_only else "would-need-review"}
    except Refused as exc:
        return {**r, "result": "refused", "reason": str(exc)}
    except Exception as exc:  # reported, never raised
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:600]}
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def live_entry(e) -> bool:
    """Working state and what stays behind: taken as the source is at apply, never pinned by the plan."""
    return bool(e) and (e.get("group") == "local" or e.get("action") == "leave")


def replanned(doc: dict, fresh: dict) -> tuple:
    """(the plan to apply, what moved or None, hand edits). A live brain keeps writing (journal, memory, a
    nightly job's commit) between the plan and the apply: the owner (2026-11-10) wants Pangea to adapt, not to
    send the owner back to --plan. The source as it is now is planned again and every decision comes back on
    a file whose bytes did not change; a decided file that changed waits for a new decision, by name. Hand
    edits of anything but decision fields are refused, as before."""
    old = doc["entries"]
    if fresh["digest"] == doc.get("digest") and fresh["head"] == doc.get("head"):
        edited = plan_edits(fresh["entries"], old)
        edited += [f"{field}: edited; only decision fields are settled by hand"
                   for field in ("name", "kind", "created", "capability_rows", "jobs", "layout")
                   if fresh.get(field) != doc.get(field)]
        entries = {rel: e for rel, e in old.items() if not live_entry(e)}
        entries.update({rel: dict(f) for rel, f in fresh["entries"].items() if live_entry(f)})
        return {**doc, "entries": entries}, None, edited
    # a copy: apply refreshes derived fields of each entry from `fresh`, which must stay as it was planned
    new = {**json.loads(json.dumps(fresh)), "values": doc["values"], "profile": doc.get("profile")}
    changed, again, edited = [], [], []
    for rel, f in sorted(new["entries"].items()):
        e = old.get(rel)
        if e is not None and live_entry(e):
            continue
        if live_entry(f):  # it came along in the plan, now it stays behind (a file turned link, say)
            if e is not None:
                changed.append(rel)
            continue
        if e is None:
            changed.append(rel)
            continue
        if f.get("sha256") != e.get("sha256"):
            changed.append(rel)
            if e.get("decision") and not is_auto(e):  # archive, keep, move... chosen on other bytes, review or
                # not; an automatic decision is not the owner's: the line is open again and auto settles it anew
                again.append(rel)
                edited.append(f"{rel}: decided ({e['decision']}) on bytes that changed since the plan; decide again")
            continue
        edited += plan_edits({rel: f}, {rel: e})
        for k in DECISION_FIELDS:
            if k in e and (k != "to" or e.get("decision") == "move"):
                f[k] = e[k]
    gone = sorted(rel for rel, e in old.items() if rel not in new["entries"] and not live_entry(e))
    edited += [f"{field}: edited; only decision fields are settled by hand" for field in ("name", "kind")
               if fresh[field] != doc.get(field)]
    moved = {"changed": changed, "gone": gone, "head": fresh["head"], "decided_again": again,
             "why": "the source moved since the plan: planned again, decisions kept where the file did not change"}
    return new, moved, edited


def plan_edits(fresh: dict, entries: dict) -> list:
    out = []
    for rel in sorted(set(fresh) | set(entries)):
        f, e = fresh.get(rel), entries.get(rel)
        if (f is None or live_entry(f)) and (e is None or live_entry(e)):
            continue
        if f is None or e is None:
            out.append(f"{rel}: not in the plan" if e is None else f"{rel}: no longer in the source")
        elif (f["group"], f["action"]) != (e.get("group"), e.get("action")):
            out.append(f"{rel}: group or action edited")
        elif e.get("decision") != "move" and f.get("to") != e.get("to"):
            out.append(f"{rel}: to edited; use decision move")
    return out


# ---------- several sources (v2 § 2: e.g. three workstation projects into one work-brain) ----------

def check_many(sources, target, inst) -> tuple:
    """([sources], target) resolved, or Refused: each as one source, none inside another, no two names alike
    (each one's files go under its name)."""
    pairs = [check_paths(s, target, inst) for s in sources]
    srcs, tgt = [p[0] for p in pairs], pairs[0][1]
    names = [nfc(s.name).lower() for s in srcs]  # a case-insensitive disk: Notes and notes are one folder
    for n in names:
        if names.count(n) > 1:
            raise Refused(f"two sources have the same folder name {n!r}: each one's files go under its name; rename one")
    for a in srcs:
        for b in srcs:
            if a != b and inside(a, b):
                raise Refused(f"{a} is inside {b}: name each folder once, as its own source")
    return srcs, tgt


def plan_location_many(srcs: list, tgt: Path, plan_file) -> Path:
    for s in srcs:
        path = plan_location(s, tgt, plan_file)
    return path


def values_many(srcs: list, tgt: Path, values: dict) -> tuple:
    """(shared values, why not): the brain's name is the owner's to give; a value the sources disagree on too."""
    values = values or {}
    given = {ph(k.strip("{}")) for k in values}
    missing = [n for n in (*OWNER_VALUES, "BRAIN_NAME") if ph(n) not in given]
    if missing:
        return None, ("values needed (--value KEY=VALUE, never guessed): " + ", ".join(missing)
                      + ("; with several sources no single folder name fits the brain" if "BRAIN_NAME" in missing else ""))
    per = [default_values(s, tgt, values, False) for s in srcs]
    differ = []
    for key in ("LEAD", "TIMEZONE"):
        seen = [(s.name, v[ph(key)]) for s, v in zip(srcs, per)]
        if ph(key) not in given and len({v for _, v in seen}) > 1:
            differ.append(f"{key} ({', '.join(f'{n}={v}' for n, v in seen)})")
    if differ:
        return None, "values differ between the sources; give them (--value KEY=VALUE): " + "; ".join(differ)
    return per[0], ""


def placed(doc: dict):
    """(place, path, entry) for every file this source puts in the new brain."""
    for rel, e in doc["entries"].items():
        if e["group"] == "left" or destiny(e) in ("drop", "leave"):
            continue
        to = final_to(rel, e, doc["name"])
        if to is not None:
            yield to, rel, e
    for meta, text in created_now(doc).items():
        yield meta, meta, {"group": "created", "action": "add", "sha256": sha(text.encode("utf-8"))}


def clashes_of(docs: list, srcs: list, rendered: dict, mark=False) -> list:
    """What two sources would put in one place: one path with other bytes, one page id on two pages, one own
    section heading with two texts. Each needs a decision; `mark` writes the line on the entries concerned."""
    out = []
    by_to = {}
    for doc in docs:
        for to, rel, e in placed(doc):
            by_to.setdefault(to.lower(), []).append((doc["name"], rel, e, to))
    for _, items in sorted(by_to.items()):
        if len({n for n, *_ in items}) < 2:
            continue  # one source: its own plan judges it
        kept_private = {e["group"] in ("private", "local") for _, _, e, _ in items}
        decided = {(destiny(e), e.get("status")) for _, _, e, _ in items}  # review 2 #1: one conversion for all
        if (not any(e.get("volatile") for _, _, e, _ in items)  # review 2026-11-08 #2: never the same bytes
                and len({e.get("sha256") for _, _, e, _ in items}) == 1 and len({t for *_, t in items}) == 1
                and len(kept_private) == 1 and len(decided) == 1):
            continue  # the same bytes, kept and decided the same way: one copy
        msg = (f"{items[0][3]}: comes from {', '.join(f'{n}:{r}' for n, r, _, _ in items)} with other bytes, kept "
               "otherwise (committed, private) or another decision or status: keep it in one source, archive or move "
               "it in the others, or give every copy the same decision"
               + ("; two old brains' runtime folders (live state, jobs' state): only one comes as it is; plan the "
                  "others without theirs (stop their jobs, then empty or move their runtime folder) and say so to the owner"
                  if any(e.get("volatile") for _, _, e, _ in items) else
                  "; a new raw record, agent card or private file takes no decision: rename it (or the agent) in a "
                  "source and plan again"
                  if any(e["group"] in ("created", "private", "local") for _, _, e, _ in items) else ""))
        out.append(msg)
        for _, _, e, _ in items:
            if mark:
                e["clash"] = msg
    for key, items in sorted(by_to.items()):  # a file in one source where another has a folder
        for anc in ancestors(key):
            other = by_to.get(anc) or by_to.get(anc + "/")  # a whole folder's entry ends with a slash
            if other and {n for n, *_ in other} - {n for n, *_ in items} | ({n for n, *_ in items} - {n for n, *_ in other}):
                out.append(f"{other[0][3]}: a file from {', '.join(n for n, *_ in other)} where "
                           f"{', '.join(n for n, *_ in items)} has a folder ({items[0][3]}): move or archive one")
    ids = {}
    for doc, src in zip(docs, srcs):
        for to, rel, e in placed(doc):
            kind = page_kind(to)
            if destiny(e) == "archive" or e["group"] in ("private", "local", "created") or kind not in ("wiki", "memory"):
                continue
            if reids(rel, e):
                pid = new_id(to)
            else:
                try:
                    pid = page_id_of(rel, read_source(src, rel))
                except OSError:
                    continue
            ids.setdefault((kind, pid), {}).setdefault(to, []).append((doc["name"], rel, e))
    for (kind, pid), places in sorted(ids.items()):
        flat = [x for v in places.values() for x in v]
        if len(places) < 2 or len({n for n, _, _ in flat}) < 2:
            continue  # one page, or one source's own pages: the wiki lint's matter, as before
        msg = (f"{kind} id {pid!r} is on {', '.join(f'{n}:{r}' for n, r, _ in flat)}: two pages, one id break links "
               "and the lints; move all but one (the id follows the new path) or archive them")
        out.append(msg)
        for _, _, e in flat:
            if mark:
                e.update(clash=msg, id_clash=True)
    secs = {}
    for doc, src in zip(docs, srcs):
        for rel, e in doc["entries"].items():
            if (e["group"] != "kernel" or not e.get("own_sections") or rel not in rendered
                    or destiny(e) not in ("merge", "carry", "replace", "review")):
                continue
            try:
                own = own_sections(read_source(src, rel).decode("utf-8"), rendered[rel].decode("utf-8"))[0]
            except (OSError, UnicodeDecodeError):
                continue
            for chunk in own:
                key = heading_key(chunk.splitlines()[0])
                secs.setdefault((rel, key), {}).setdefault(chunk.strip(), []).append((doc["name"], e))
    for doc in docs:  # a kernel file kept whole by one source: another's own sections would vanish into it
        for rel, e in doc["entries"].items():
            if e["group"] != "kernel" or destiny(e) != "keep":
                continue
            others = [d["name"] for d in docs if d is not doc and (d["entries"].get(rel) or {}).get("own_sections")
                      and destiny(d["entries"][rel]) not in ("archive", "drop")]
            if others:
                msg = (f"{rel}: kept whole from {doc['name']}, while {', '.join(others)} add own sections to it: "
                       "keep it in one source and archive it in the others, or merge in all")
                out.append(msg)
                if mark:
                    e["clash"] = msg
    for (rel, key), texts in sorted(secs.items()):
        if len(texts) < 2:
            continue
        flat = [x for v in texts.values() for x in v]
        heading = next(iter(texts)).splitlines()[0].strip()
        msg = (f"{rel}: own section {heading!r} has other text in {', '.join(n for n, _ in flat)}: archive the file in all "
               "but one source, or rename the heading in a source and plan again")
        out.append(msg)
        for _, e in flat:
            if mark:
                e["clash"] = msg
    return out


def kept_or_joined(vals: list) -> str:
    """What merge_json does with the values: lists are joined, anything else keeps the first source's."""
    if all(isinstance(v, list) for _, v in vals):
        return "; lists joined, the first source's items first"
    return f"; {vals[0][0]}'s value kept (the first source wins)"


def flat_json(d, prefix=""):
    """(dotted key, scalar or list) leaves of a JSON object."""
    for k, v in d.items() if isinstance(d, dict) else []:
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from flat_json(v, key + ".")
        else:
            yield key, v


def config_conflicts(docs: list, srcs: list) -> list:
    """Config keys the sources set to other values: the first source's value is kept, the note lists them."""
    blocks = []
    for doc, src in zip(docs, srcs):
        e = doc["entries"].get(CONFIG)
        if doc["kind"] == "brain" and e and e["group"] == "kernel" and destiny(e) != "archive":
            block = read_block(read_source(src, CONFIG))
            for key in ("kernel_version", "brain_name"):
                block.pop(key, None)
            blocks.append((doc["name"], block))
    out = []
    settings = []
    for doc, src in zip(docs, srcs):
        e = doc["entries"].get(SETTINGS)
        if doc["kind"] == "brain" and e and e["group"] == "kernel" and destiny(e) == "merge":
            try:
                s = json.loads(read_source(src, SETTINGS))
            except (OSError, ValueError):
                continue
            settings.append((doc["name"], {k: v for k, v in flat_json(s) if not k.startswith(("hooks", "permissions"))}))
    for key in sorted({k for _, b in settings for k in b}):
        vals = [(n, b[key]) for n, b in settings if key in b]
        if len({json.dumps(v, sort_keys=True) for _, v in vals}) > 1:
            out.append(f"{SETTINGS} {key}: " + ", ".join(f"{n}={json.dumps(v, ensure_ascii=False)}" for n, v in vals)
                       + kept_or_joined(vals))
    for key in sorted({k for _, b in blocks for k in b}):
        vals = [(n, b[key]) for n, b in blocks if key in b]
        if len({json.dumps(v, sort_keys=True) for _, v in vals}) > 1:
            out.append(f"{CONFIG} {key}: " + ", ".join(f"{n}={json.dumps(v, ensure_ascii=False)}" for n, v in vals)
                       + kept_or_joined(vals))
    return out


def make_many(srcs: list, tgt: Path, release: Path, inst, values: dict, profile, env, excludes=()) -> dict:
    subs = [make_plan(s, tgt, release, inst, values, profile, env, many=True, excludes=excludes) for s in srcs]
    made = {}
    for sub in subs:  # one raw file in two sources gets one new record, the first source's (dates differ)
        for meta in sorted(sub["created"]):
            same = re.sub(r"(?m)^(origin|acquired_at|created_at):.*\n", "", sub["created"][meta])
            if made.get(meta) == same:
                del sub["created"][meta]
            made.setdefault(meta, same)
    rendered =inst.render({**values, ph("KERNEL_VERSION"): inst.version()}, profile)[0]
    every = {f"{d['name']}:{rel}": e for d in subs for rel, e in d["entries"].items()}
    return {"multi": True, "target": str(tgt), "release": inst.version(), "profile": profile, "values": values,
            "counts": plan_counts(every), "clashes": clashes_of(subs, srcs, rendered, mark=True),
            "config_conflicts": config_conflicts(subs, srcs), "sources": subs}


def carried_many(doc: dict, decisions) -> dict:
    """Decisions of an earlier plan of the same sources, put back by source name and path."""
    if isinstance(decisions, dict) and isinstance(decisions.get("sources"), list):
        by = {s.get("name"): s for s in decisions["sources"] if isinstance(s, dict)}
    elif isinstance(decisions, dict) and isinstance(decisions.get("sources"), dict):
        by = decisions["sources"]
    else:
        raise Refused("with several sources the decisions file is a settled plan of them, or "
                      "{sources: {name: {path: fields}}}")
    out = {"applied": [], "not_in_plan": []}
    for sub in doc["sources"]:
        if sub["name"] in by:
            got = carried_decisions(sub, by[sub["name"]])
            out["applied"] += [f"{sub['name']}: {x}" for x in got["applied"]]
            out["not_in_plan"] += [f"{sub['name']}: {x}" for x in got["not_in_plan"]]
    return out


def plan_many(sources, target, release: Path, values=None, profile=None, plan_file=None, env=None,
              decisions_file=None, excludes=()) -> dict:
    r = {"result": "failed", "release": None, "plan": None, "kind": None, "head": None, "counts": {}, "review": [],
         "clashes": [], "reason": ""}
    try:
        inst = load_installer(release)
        srcs, tgt = check_many(sources, target, inst)
        path = plan_location_many(srcs, tgt, plan_file)
        problems = inst.manifest_problems()
        if problems:
            return {**r, "reason": f"release does not match its manifest: {problems[:5]}"}
        r["release"] = inst.version()
        if profile and profile not in inst.profiles():
            return {**r, "reason": f"release has no profile {profile!r}"}
        vals, why = values_many(srcs, tgt, values)
        if why:
            return {**r, "reason": why}
        doc = make_many(srcs, tgt, release, inst, vals, profile, env, excludes)
        carried = carried_many(doc, load_json(Path(decisions_file))) if decisions_file else None
    except Refused as exc:
        return {**r, "result": "refused", "reason": str(exc)}
    except Exception as exc:  # reported, never raised
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:600]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(dump_json(doc))
    except OSError as exc:
        return {**r, "reason": f"the plan cannot be written: {exc}"[:600]}
    review = [f"{s['name']}: {rel}" for s in doc["sources"] for rel, e in sorted(s["entries"].items())
              if e["action"] == "review" and not e.get("decision")]
    return {**r, "result": "planned", "plan": str(path), "kind": "several",
            "kinds": {s["name"]: s["kind"] for s in doc["sources"]}, "head": {s["name"]: s["head"] for s in doc["sources"]},
            "counts": doc["counts"], "review": review, "clashes": doc["clashes"],
            "config_conflicts": doc["config_conflicts"], **({"decisions": carried} if carried is not None else {})}


def index_body(data: bytes) -> str:
    """An index or rules file without its frontmatter and title: the lines a source adds."""
    text = data.decode("utf-8", "replace")
    m = FRONTMATTER_RE.match(text)
    lines = (text[m.end():] if m else text).splitlines()
    while lines and (not lines[0].strip() or lines[0].startswith("# ")):
        lines.pop(0)
    return "\n".join(lines).strip()


def moved_links(body: str, index: str, entries: dict) -> str:
    """Review 2 #2: an index line of a page moved to settle a clash points at its new place, not at the page
    of another source that now holds the old one."""
    base = posixpath.dirname(index)
    for rel, e in sorted(entries.items()):
        if reids(rel, e):
            old, new = posixpath.relpath(rel, base), posixpath.relpath(e["to"], base)
            body = re.sub(r"\]\(" + re.escape(old) + r"([#)])", lambda m: f"]({new}{m.group(1)}", body)
    return body


def merged_indexes(srcs: list, target: Path, subs: list, rendered: dict) -> dict:
    """{path: [chunk]}: each brain's memory and wiki index lines and local rules, under its name, and one pointer
    per brain to its working memory, appended to the new brain's files."""
    out = {}
    for sub, src in zip(subs, srcs):
        if sub["kind"] != "brain":
            continue
        name = sub["name"]
        for rel in ("memory/MEMORY.md", "wiki/index.md", LOCAL_RULES):
            e = sub["entries"].get(rel)
            if not e or e["group"] == "left" or destiny(e) == "archive":
                continue
            body = index_body(read_source(src, rel))
            if body and body != index_body(rendered.get(rel, b"")):
                body = moved_links(body, rel, sub["entries"])
                head = f"## From {name}: {rel}" if rel == LOCAL_RULES else f"## From {name}"
                out.setdefault(rel, []).append(f"\n{head}\n\n{body}\n")
        e = sub["entries"].get("memory/working.md")
        if e and e["group"] != "left" and destiny(e) != "archive":
            out.setdefault("memory/working.md", []).append(f"- {name}: `{final_to('memory/working.md', e, name)}`\n")
    if out.get("memory/working.md"):
        out["memory/working.md"] = ["\n## Working memory of the merged sources\n\n" + "".join(out["memory/working.md"])]
    return out


BACKLOG = "memory/backlog.md"


def memory_overflow(target: Path) -> dict:
    """The merged memory index and working memory must fit the session-start budget (rb-026; work-brain 2026-11-11:
    three brains' indexes passed it). Index lines of the merged sources move, verbatim, to memory/backlog.md:
    the last source first, agent-written before the owner's, from the bottom; the memories stay in insights/.
    {source name: [moved lines]}; nothing when it fits. Budget and overhead are the new brain's own."""
    common = load_module(f"pangea_target_common_{abs(hash(str(target)))}", target / ".claude/hooks/_lib/brain_common.py")
    budget = int(common.load_config(target)["memory_context"].get("total_max_chars", 9000))
    idx, wk = target / "memory/MEMORY.md", target / "memory/working.md"
    lines = idx.read_text(encoding="utf-8").split("\n") if idx.is_file() else []
    used = common.MEMORY_CONTEXT_OVERHEAD + len("\n".join(lines)) + (len(wk.read_text(encoding="utf-8")) if wk.is_file() else 0)
    if used <= budget:
        return {}
    owner, sections, block = None, [], None  # a section runs to the next `## From`: the source's own headings
    for i, ln in enumerate(lines):           # belong to it; a bullet takes its indented continuation lines
        m = re.match(r"^## From (.+)$", ln)
        if m:
            owner, block = m.group(1), None
            sections.append((owner, []))
        elif owner and ln.startswith("- "):
            block = [i]
            sections[-1][1].append(block)
        elif block and ln[:1] in (" ", "\t") and ln.strip():
            block.append(i)
        else:
            block = None
    order = []
    for name, blocks in reversed(sections):
        agent = [b for b in reversed(blocks) if any("agent-written" in lines[i] for i in b)]
        order += [(name, b) for b in agent] + [(name, b) for b in reversed(blocks) if b not in agent]
    moved, gone = {}, set()
    for name, b in order:
        if used <= budget:
            break
        moved.setdefault(name, []).append("\n".join(lines[i] for i in b))
        gone.update(b)
        used -= sum(len(lines[i]) + 1 for i in b)
    idx.write_text("\n".join(ln for i, ln in enumerate(lines) if i not in gone), encoding="utf-8")
    b = target / BACKLOG
    text = b.read_text(encoding="utf-8") if b.is_file() else (
        "# Memory backlog\n\nLater work and memory index lines kept out of the session-start memory; "
        "the memories themselves stay in `memory/insights/`.\n")
    for name, ls in moved.items():
        text += ("" if text.endswith("\n") else "\n") + (
            f"\n## From {name}: memory index lines over the session-start budget (migration)\n\n"
            + "\n".join(reversed(ls)) + "\n")
    put(target, BACKLOG, text.encode("utf-8"))
    return moved


def build_many(srcs: list, target: Path, release: Path, doc: dict, rendered: dict, inst, ctxs: dict, env) -> None:
    """One brain from every source, with the same five commits as one source."""
    subs = doc["sources"]
    install(release, target, doc, env)
    who = identity_args(target, doc["values"], env)
    commit(target, "kernel", None, env=env, body=f"Pangea {doc['release']}, written by install.py.", identity=who)
    copied, local, private = [], [], []
    for sub, src in zip(subs, srcs):
        c, lo, pr = copy_phase(src, target, sub, ctxs[sub["name"]])
        copied, local, private = copied + c, local + lo, private + pr
    write_excludes(target, local, private)
    commit(target, "migrated: copied as they were", copied, env=env, identity=who,
           body="From several sources; destinies per path in the plan, the history stays in each source:\n"
                + "\n".join(f"- {s['name']}: {src}, at {s['head'] or 'no commit'}" for s, src in zip(subs, srcs)))
    merged = []
    for sub, src in zip(subs, srcs):
        merged += merge_phase(src, target, sub, rendered, inst, many=True)
    for sub, src in reversed(list(zip(subs, srcs))):  # the last merged wins a key: the first source
        merged += config_phase(src, target, sub, rendered, inst, many=True)
    for rel, chunks in merged_indexes(srcs, target, subs, rendered).items():
        text = (target / rel).read_text(encoding="utf-8") if (target / rel).is_file() else ""
        for chunk in chunks:
            text += ("" if not text or text.endswith("\n") else "\n") + chunk
        put(target, rel, text.encode("utf-8"))
        merged.append(rel)
    overflow = memory_overflow(target)
    for sub in subs:
        sub["memory_overflow"] = list(reversed(overflow.get(sub["name"], [])))
    if overflow:
        merged += ["memory/MEMORY.md", BACKLOG]
    commit(target, "migrated: kernel files merged", sorted(set(merged)), env=env, identity=who,
           body=MERGED_BODY + " Memory and wiki indexes and local rules of every source appended under its name; "
                              "working memory points to each source's.")
    converted, done = [], set()
    for sub, src in zip(subs, srcs):
        converted += convert_phase(src, target, sub, ctxs[sub["name"]], done)
    commit(target, "migrated: formats converted", converted, env=env, identity=who, body=CONVERTED_BODY)
    doc["_identity"] = who


def verify_many(srcs: list, target: Path, doc: dict, rendered: dict, suites: bool, env, between=None) -> tuple:
    """verify() for every source: nothing lost, merged indexes, the kernel's suite and the doctor once, each
    source's own tests and jobs against its own clone, each source's digest. `between()` runs after the
    placement checks and before the runs (the reorganise step, item 7 D2): it returns (failures, moves),
    and own test folders and job paths follow the moves."""
    subs = doc["sources"]
    places = {s["name"]: {to for to, _, _ in placed(s)} for s in subs}
    failures = []
    for sub, src in zip(subs, srcs):
        taken = frozenset().union(*(p for n, p in places.items() if n != sub["name"]))
        failures += [{"check": f"nothing lost ({sub['name']})", "detail": x}
                     for x in nothing_lost(src, target, sub, rendered, env, taken)]
    for rel, chunks in merged_indexes(srcs, target, subs, rendered).items():
        have = set(lines_of((target / rel).read_bytes())) if (target / rel).is_file() else set()
        if rel == "memory/MEMORY.md" and (target / BACKLOG).is_file():  # moved over the budget, verbatim
            have |= {ln for s in subs for ln in lines_of("\n".join(s.get("memory_overflow", [])).encode("utf-8"))
                     if ln in set(lines_of((target / BACKLOG).read_bytes()))}
        failures += [{"check": "merged indexes", "detail": f"{rel}: {ln!r} did not arrive"}
                     for chunk in chunks for ln in lines_of(chunk.encode("utf-8")) if ln not in have]
    moves = []
    if between is not None:
        more, moves = between()
        failures += more
    run_env = {**clean_env(env), "PYTHONDONTWRITEBYTECODE": "1"}
    tails, same, checks, logs = {}, [], {}, {}
    if suites:
        checks["the kernel's test suite"] = (None, None, lambda: suite_failures(target, KERNEL_SUITE, run_env))
    befores, jobs = {}, []
    for sub, src in zip(subs, srcs):
        folders = own_test_folders(sub, rendered) if suites else []
        mine = [j for j in sub.get("jobs", []) if j.get("dry_run")] if suites else []
        befores[sub["name"]] = before_checks(src, folders, mine, run_env, sub.get("excludes") or ())
        for folder in folders:
            checks[f"own tests in {folder} ({sub['name']})"] = (
                sub["name"], folder, lambda f=through(folder, moves): suite_failures(target, f, run_env))
        jobs += [(sub, src, j) for j in mine]
        if (folders or mine) and not befores[sub["name"]]["baseline"]:
            same.append(f"{sub['name']}: no clone of the source could be made: own tests and jobs judged on the new brain alone")
    checks[f"doctor ({Path(DOCTOR).name})" if (target / DOCTOR).is_file() else f"lint ({Path(LINT).name})"] = (
        None, None, lambda: lint_failures(target, run_env))
    for label, (name, folder, run) in checks.items():
        try:
            keys, tail, whole = run()
        except (OSError, subprocess.SubprocessError) as exc:
            keys, tail, whole = {f"could not run: {type(exc).__name__}"}, "", ""
        old = befores[name]["tests"].get(folder, set()) if name else set()
        worse, kept = compared(keys, old)
        same += [f"{label}: {k}" for k in kept]
        failures += [{"check": label, "detail": k} for k in worse]
        if tail and worse:
            tails[label] = tail
        if whole and worse:
            logs[label] = whole
    for sub, src, job in jobs:
        tree = target if sub["kind"] == "brain" else target / "projects" / sub["name"]
        code, tail = run_job(job, src, tree, env, moves=moves, base=target)
        before = befores[sub["name"]]
        was = before["jobs"].get(job["label"], (0, ""))[0] if before["baseline"] else 0
        label = f"job {job['label']} --dry-run ({sub['name']})"
        if code != was:
            failures.append({"check": label, "detail": f"exit {was} before, {code} after"})
            tails[label] = tail
        elif code != 0:
            same.append(f"{label}: exit {code}, as before")
    for sub, src in zip(subs, srcs):  # last: also catches a test or a job that wrote to it
        change = source_change(src, sub["digest"], sub["entries"], env, excludes=sub.get("excludes") or ())
        if change:
            failures.append({"check": f"source digest ({sub['name']})", "detail": change})
    return failures, tails, same, logs


def namespace_of(name: str, values: dict) -> str:
    """Item 7 D3: a source's short project name: `--value NS_<source>=<name>`, else the source name lowercased
    without one known suffix (`SPS-project` -> `sps`)."""
    given = (values or {}).get(ph(f"NS_{name}"))
    if isinstance(given, str) and given.strip():
        return given.strip()
    ns = name.lower()
    for suffix in NS_SUFFIXES:
        if ns.endswith(suffix) and len(ns) > len(suffix):
            return ns[:-len(suffix)]
    return ns


def layout_kept(values: dict) -> bool:
    """`--value LAYOUT=keep`: every file stays where its source had it (item 7 D2 opt-out)."""
    return str((values or {}).get(ph("LAYOUT"), "")).strip().lower() == "keep"


def namespace_problems(doc: dict) -> list:
    if layout_kept(doc.get("values")):
        return []
    seen = {}
    for s in doc.get("sources", []):
        seen.setdefault(namespace_of(s["name"], doc.get("values")), []).append(s["name"])
    return [f"sources {', '.join(n)} share the project name {ns!r}: give --value NS_<source>=<name>, or "
            "--value LAYOUT=keep" for ns, n in sorted(seen.items()) if len(n) > 1]


def reorganise_phase(target: Path, doc: dict, env, identity) -> tuple:
    """Item 7 D2: the merged brain grouped by project with the kit's reorganise step, as its own commit.
    (failures, moves, summary). Never raises: a refusal is a failure, and the brain stays as merged."""
    if layout_kept(doc["values"]):
        return [], [], {"kept": "LAYOUT=keep: every file stays where its source had it"}
    script = target / REORGANISE
    if not script.is_file():
        return [], [], {"kept": "this release has no reorganise step"}
    origin = {"names": {s["name"]: namespace_of(s["name"], doc["values"]) for s in doc["sources"]},
              "files": {to: s["name"] for s in doc["sources"] for to, _, _ in placed(s)}}
    run_env = {**clean_env(env), "PYTHONDONTWRITEBYTECODE": "1"}
    with tempfile.TemporaryDirectory(prefix="pangea-reorganise-") as tmp:
        o, p = Path(tmp) / "origin.json", Path(tmp) / "plan.json"
        o.write_bytes(dump_json(origin))
        steps = (["propose", "--origin", str(o), "--root", str(target), "--out", str(p)],
                 ["apply", str(p), "--root", str(target)])
        out = {}
        for step in steps:
            r = subprocess.run([sys.executable, "-B", str(script), *step], cwd=str(target), env=run_env,
                               capture_output=True, text=True, timeout=1800)
            try:
                out = json.loads(r.stdout)
            except ValueError:
                out = {"ok": False, "error": unrooted((r.stdout + r.stderr)[-600:], target)}
            if r.returncode != 0 or not out.get("ok"):
                done = [d["move"] for d in out.get("done", [])]
                return ([{"check": "reorganise", "detail": f"{step[0]}: {out.get('error', 'failed')}"
                          + (f" (moves made before it: {len(done)}, in .brain/moves.md)" if done else "")}],
                        [], {"error": out.get("error", "failed")})
            if step[0] == "propose":
                plan = load_json(p)
    moves = [m for m in plan.get("moves", [])]
    paths = {".brain/moves.md", "wiki/index.md", "wiki/log.md", ".brain/schema.md", ".brain/config.md"}
    for d in out.get("done", []):
        paths.update(d.get("rewritten", []))
    for a, b in moves:
        paths.update((a, b))
    ignored = set(stdout_of(git(target, "check-ignore", "--stdin", "-z", env=env, check=False,
                                stdin=b"\0".join(x.encode("utf-8") for x in sorted(paths)) + b"\0")).split("\0"))
    tracked = [nfc(t) for t in stdout_of(git(target, "ls-files", "-z", env=env)).split("\0") if t]
    # a path git knows nothing of (an untracked or ignored source moved away) is not a pathspec it accepts
    stage = sorted(x for x in paths if x not in ignored and (
        os.path.lexists(target / x) or any(t == x or t.startswith(x + "/") for t in tracked)))
    if stage:
        git(target, *TARGET_GIT, *identity, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", env=env,
            stdin=b"\0".join(x.encode("utf-8") for x in stage) + b"\0", timeout=7200)
    if git(target, "diff", "--cached", "--quiet", env=env, check=False).returncode != 0:
        git(target, *TARGET_GIT, *identity, "commit", "-q", "--no-verify", "-m", "migrated: reorganised by project",
            "-m", "Item 7: each source's wiki in wiki/<project>/, pages linked from two projects in wiki/shared/, "
                  "work folders in projects/<project>/; every move in .brain/moves.md; one Folder registry row "
                  "per wiki folder and the strictest wiki_lint.scope_rules that adds no lint error.", env=env)
    by_hand = sorted({r for d in out.get("done", []) for r in d.get("check_by_hand", []) + d.get("rewrite_by_hand", [])})
    return [], moves, {"names": origin["names"], "moves": [f"{a} → {b}" for a, b in moves],
                       "review": out.get("review") or [], "check_by_hand": by_hand,
                       "registry": out.get("registry") or {}}


def apply_many(sources, target, release: Path, plan_file=None, env=None, suites=True) -> dict:
    r = {"result": "failed", "release": None, "target": None, "plan": None, "counts": {}, "reason": "", "problems": [],
         "report": None, "source_digest": None, "same_as_before": []}
    try:
        inst = load_installer(release)
        srcs, tgt = check_many(sources, target, inst)
        path = plan_location_many(srcs, tgt, plan_file)
        r.update(target=str(tgt), plan=str(path))
        if not path.is_file():
            raise Refused(f"no plan at {path}: run --plan first")
        doc = load_json(path)
        if (not doc.get("multi") or doc.get("target") != str(tgt)
                or [s.get("source") for s in doc.get("sources", [])] != [str(s) for s in srcs]):
            raise Refused("the plan is for other sources or another target: run --plan again, with the same --source "
                          "list in the same order")
        problems = inst.manifest_problems()
        if problems:
            return {**r, "reason": f"release does not match its manifest: {problems[:5]}"}
        r["release"] = inst.version()
        if doc.get("release") != r["release"]:
            raise Refused(f"the plan is for release {doc.get('release')}: run --plan again")
        fresh = make_many(srcs, tgt, release, inst, doc["values"], doc.get("profile"), env,
                          (doc.get("sources") or [{}])[0].get("excludes") or ())
        edited, subs = [], []
        for sub, f in zip(doc["sources"], fresh["sources"]):
            n = sub["name"]
            new, moved, lines = replanned(sub, f)
            subs.append(new)
            edited += [f"{n}: {x}" for x in lines]
            if moved:
                r.setdefault("replanned", {})[n] = moved
        doc["sources"] = subs
        if edited:
            return {**r, "result": "refused", "reason": f"{len(edited)} plan lines differ from --plan: settle with "
                                                        "decision fields only, or plan again", "problems": edited}
        for sub, f, src in zip(doc["sources"], fresh["sources"], srcs):
            for rel, e in sub["entries"].items():  # derived, never settled by hand
                for field in ("own_sections", "ignore_lines", "bytes", "link", "clash", "id_clash"):
                    e.pop(field, None)
                    if field in f["entries"][rel]:
                        e[field] = f["entries"][rel][field]
            short = space_problem(src, tgt, sub["entries"])
            if short:
                raise Refused(f"{sub['name']}: {short}")
        doc["config_conflicts"] = fresh["config_conflicts"]
        rendered = inst.render({**doc["values"], ph("KERNEL_VERSION"): doc["release"]}, doc.get("profile"))[0]
        ctxs, problems = {}, []
        for sub, f, src in zip(doc["sources"], fresh["sources"], srcs):
            ctx = Context(src, sub["name"], doc["values"][ph("TIMEZONE")], load_parser(release), env)
            ctx.raw_copies = f["raw_copies"]
            ctxs[sub["name"]] = ctx
            problems += [f"{sub['name']}: {x}" for x in plan_problems(src, sub, rendered, inst, ctx, many=True)]
        problems += clashes_of(doc["sources"], srcs, rendered)
        problems += namespace_problems(doc)
        if problems:
            return {**r, "result": "refused", "reason": f"{len(problems)} plan lines to settle", "problems": problems}
    except Refused as exc:
        return {**r, "result": "refused", "reason": str(exc)}
    except Exception as exc:  # reported, never raised
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:600]}
    try:
        build_many(srcs, tgt, release, doc, rendered, inst, ctxs, env)
        who = doc.pop("_identity")
        names = [s["name"] for s in doc["sources"]]
        records, total = [], {}
        for sub, src in zip(doc["sources"], srcs):
            counts = final_counts(sub)
            for k, v in counts.items():
                total[k] = total.get(k, 0) + v
            records.append({"source": str(src), "name": sub["name"], "kind": sub["kind"], "head": sub["head"],
                            "uncommitted": sub["uncommitted"], "digest": sub["digest"], "counts": counts})
        put(tgt, MIGRATED, dump_json({"release": doc["release"], "date": dt.date.today().isoformat(), "counts": total,
                                      "sources": records}))
        recorded = [MIGRATED]
        for sub, src in zip(doc["sources"], srcs):
            sub["merged_with"] = [n for n in names if n != sub["name"]]
            # the plan's conflicts, then the notes this source's merge added (archived settings, sandbox off)
            shared = doc["config_conflicts"] if sub["kind"] == "brain" else []
            sub["config_conflicts"] = list(dict.fromkeys(shared + sub.get("config_conflicts", [])))
            put(tgt, note_path(sub["name"]), note_text(sub, src).encode("utf-8", "backslashreplace"))
            recorded.append(note_path(sub["name"]))
        commit(tgt, "migrated: record", recorded, env=env, identity=who,
               body="Where this brain came from, and what the owner should read: "
                    + ", ".join(note_path(n) for n in names) + ".")
        r.update(counts=total, source_digest={s["name"]: s["digest"] for s in doc["sources"]})

        reorganised = []

        def between():
            aimed = [p for sub, src in zip(doc["sources"], srcs) for p in re_aim_links(tgt, sub, src)]
            ignored = set(stdout_of(git(tgt, "check-ignore", "--stdin", "-z", env=env, check=False,
                                        stdin=b"\0".join(x.encode("utf-8") for x in aimed) + b"\0")).split("\0"))
            aimed = [p for p in aimed if p not in ignored]  # a private file is fixed in place, never staged
            if aimed:
                commit(tgt, "migrated: links re-aimed", aimed, env=env, identity=who,
                       body="Relative links that the placement broke now point where their files are; "
                            "each is listed in its source's note.")
            more, moves, summary = reorganise_phase(tgt, doc, env, who)
            r["layout"] = summary
            reorganised.extend(moves)
            return more, moves

        failures, tails, same, logs = verify_many(srcs, tgt, doc, rendered, suites, env, between)
        r["same_as_before"] = same
        for sub, src in zip(doc["sources"], srcs):
            synced = sync_live(src, tgt, sub, env, sub["name"], failures, reorganised)
            if synced:
                r.setdefault("working_state_after_checks", []).extend(synced)
    except Exception as exc:  # reported, never raised: the sources were only read
        failures = [{"check": "apply", "detail": f"{type(exc).__name__}: {exc}"}]
        r["report"] = write_report(tgt, {**doc, "source": [str(s) for s in srcs], "head": None}, failures, {})
        return {**r, "reason": failures[0]["detail"][:600]}
    if failures:
        r["report"] = write_report(tgt, {**doc, "source": [str(s) for s in srcs], "head": None}, failures, tails, logs)
        lines = [f"{f['check']}: {f['detail']}" for f in failures]
        return {**r, "result": "needs-review", "problems": lines[:20],
                "reason": f"{len(failures)} checks failed; the target stays for a look: " + "\n".join(x[:200] for x in lines)[:1300]}
    return {**r, "result": "migrated"}


def one_or_many(source):
    """(one source, or None; the list when several)."""
    if isinstance(source, (list, tuple)):
        return (source[0], None) if len(source) == 1 else (None, list(source))
    return source, None


# ---------- sample ----------

def sample(source, target, release, n, values=None, profile=None, env=None) -> dict:
    release = Path(release).resolve()
    r = {"result": "failed", "kind": None, "pages": [], "counts": {}, "review": [], "reason": ""}
    if n < 1:
        return {**r, "reason": "--sample needs a positive number"}
    source, several = one_or_many(source)
    if several:
        return {**r, "result": "refused", "reason": "--sample takes one source: pass one --source"}
    tmp = None
    try:
        inst = load_installer(release)
        src, tgt = check_paths(source, target, inst)
        planned = plan_location(src, tgt, None)  # the plan's values, if any: the sample shows what apply will do
        vals = load_json(planned)["values"] if planned.is_file() and not values else default_values(src, tgt, values, True)
        # The plan's excludes too: a sample must not read what --exclude left behind (code-reviewer 2026-11-11).
        excludes = tuple(load_json(planned).get("excludes") or ()) if planned.is_file() else ()
        doc = make_plan(src, tgt, release, inst, vals, profile, env, excludes=excludes)
        entries = doc["entries"]
        ctx = Context(src, doc["name"], doc["values"][ph("TIMEZONE")], load_parser(release) if doc["kind"] == "brain" else None, env)
        ctx.raw_copies = doc["raw_copies"]
        order = {"convert": 0, "keep": 1}
        chosen = sorted((rel for rel, e in entries.items() if e["group"] == "data" and e["action"] in order and not rel.endswith(".gitkeep")),
                        key=lambda rel: (order[entries[rel]["action"]], rel))[:n]
        tmp = Path(tempfile.mkdtemp(prefix="pangea-migrate-sample-"))
        for rel in chosen:
            e = entries[rel]
            old = read_source(src, rel)
            put(tmp, "before/" + e["to"], old)
            new = old
            if e["action"] == "convert":
                new = convert(page_kind(rel), rel, old, ctx)[0]
            put(tmp, "after/" + e["to"], new)
            diff = difflib.unified_diff(old.decode("utf-8", "replace").splitlines(keepends=True),
                                        new.decode("utf-8", "replace").splitlines(keepends=True), "source", "new brain")
            r["pages"].append({"path": rel, "to": e["to"], "action": e["action"], "changes": e.get("changes", []),
                               "diff": "".join(diff)})
        return {**r, "result": "sampled", "kind": doc["kind"], "counts": doc["counts"],
                "review": sorted(rel for rel, e in entries.items() if e["action"] == "review")}
    except Refused as exc:
        return {**r, "result": "refused", "reason": str(exc)}
    except Exception as exc:  # reported, never raised
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:600]}
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", required=True, action="append",
                    help="the folder to migrate; repeat it to merge several folders into one brain (BRAIN_NAME needed)")
    ap.add_argument("--target", required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--sample", type=int, metavar="N")
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--trial", action="store_true", help="apply the settled plan to a throwaway copy and report")
    ap.add_argument("--value", action="append", default=[], metavar="KEY=VALUE",
                    help="placeholder value, e.g. OWNER=Name, OWNER_ID=name (repeatable)")
    ap.add_argument("--profile")
    ap.add_argument("--plan-file", help="the plan's place, if not beside the target")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="with --plan: leave ignored paths matching GLOB behind (path or bare name; repeatable); "
                         "kept in the plan for --trial and --apply")
    ap.add_argument("--decisions", metavar="F", help="with --plan: decisions settled on an earlier plan, put back by path")
    a = ap.parse_args(argv)
    if a.exclude and not a.plan:
        ap.error("--exclude goes with --plan: the plan keeps it for --trial and --apply")
    values = {}
    for kv in a.value:
        k, sep, v = kv.partition("=")
        if not sep:
            ap.error(f"--value needs KEY=VALUE: {kv}")
        values[k.strip()] = v
    here = Path(__file__).resolve().parent
    if a.plan:
        r = plan(a.source, a.target, here, values, a.profile, a.plan_file, decisions_file=a.decisions,
                 excludes=a.exclude)
        ok = r["result"] == "planned"
    elif a.apply:
        r = apply(a.source, a.target, here, a.plan_file)
        ok = r["result"] == "migrated"
    elif a.trial:
        r = trial(a.source, a.target, here, a.plan_file)
        ok = r["result"] == "would-migrate"
    else:
        r = sample(a.source, a.target, here, a.sample, values, a.profile)
        ok = r["result"] == "sampled"
    print(json.dumps(r, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
