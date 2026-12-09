#!/usr/bin/env python3
"""Keep the brain's folders in order: find flat folders, move files safely.

Usage:
  brain_move.py --check [--root PATH] [--json]
  brain_move.py SRC DST [--root PATH] [--dry-run] [--json]

Schema § Folder hierarchy (migration 0042): content is grouped in nested,
increasingly specific subfolders. `--check` lists folders with too many files
side by side or too many subfolders (brain_lint imports `folder_findings`).
A move runs `git mv` (plain rename outside Git), rewrites the old path wherever
it appears as a path in the brain's text files, and logs the move in
`.brain/moves.md` (old → new) so old paths in sealed journal pages can still be
resolved. Journal pages and logs are never rewritten (they are history), at
any depth, nor archives, delivered packages, kernel tests and dated reports;
files under `.claude/` are listed for a hand rewrite, and anchored `.gitignore`
rules (`/old/...`) follow the move. Wiki
`[[id]]` links do not change: ids are independent of the path. References
outside the brain (other repositories, global settings, routines) are not
seen: the output says so; check them by hand.

Standalone (stdlib only, no brain imports), so any brain can carry it.
"""
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import errno
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
import unicodedata
from pathlib import Path

FOLDER_MAX_FILES = 8
FOLDER_MAX_SUBDIRS = 15
FOLDER_SKIP_TOP = {"journal", "memory"}  # layouts owned by scripts (date tree, memory index)
FOLDER_SKIP_PARTS = {"node_modules", "__pycache__", "runtime.nosync", "auto", "lib"}
FOLDER_EXEMPT = {"README.md", "index.md", "log.md", ".gitkeep"}
DATE_LED = re.compile(r"^\d{4}-(?:\d{2}|W\d{2})")  # 2026-11-17, 2026-11, ISO week 2026-W46 (0068)
TEXT_SUFFIXES = {".md", ".py", ".json", ".txt", ".yml", ".yaml", ".toml", ".sh", ".js", ".ts", ".cfg", ".ini", ""}
MOVE_SKIP_TOP = {"journal", ".git"}
# immutable sources and records keep the old path; it resolves through MOVES_LOG (coach-brain ob-006)
REWRITE_SKIP_PREFIXES = ("raw/", ".brain/migrations/", ".brain/backups/", ".brain/archive.nosync/",
                         ".brain/evals/")
# records at any depth: a merged brain's journal under projects/<brain>/, archives, delivered
# packages; dated file names are reports and logs (work-brain 2026-11-11)
HISTORY_DIRS = {"journal", "archive", "deliverables"}
# kernel-owned and read-only in a sandboxed session: listed for a hand rewrite, never written
HAND_TOP = ".claude"
PLAIN_WORD = re.compile(r"^[^\W\d_]+$")  # letters only: a name that is also a word of prose
# Markdown link targets (group "t", fragment included): inline `](p)`, `](p "title")`, `](<p>)`,
# and reference definitions `[a]: p`. A target is relative to its file: only rewrite_links re-aims it.
MD_INLINE = re.compile(r"\]\((?P<t><[^>\n]*>|[^)\s]+)(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^)\n]*\)))?\s*\)")
MD_REFDEF = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*(?P<t><[^>\n]*>|\S+)", re.M)  # not a footnote [^1]:
PROSE_SUFFIXES = {".md", ".txt"}  # extensionless files are often scripts: they keep the code rule
LISTING = "listing: tracked, untracked and gitignored files; hidden folders skipped"
MOVES_LOG = ".brain/moves.md"
# This script and reorganise run outside the sandbox (excludedCommands), so a move is the only
# guard on what they touch: kernel, governance and Git files are never a source or a target, and
# no path leaves the brain or passes a symlink (security review 2026-12-07, release pass 0.3.64)
MOVE_PROTECTED_TOP = {".brain", ".claude", ".git", ".github", ".gitignore", ".mcp.json", "AGENTS.md",
                      "CLAUDE.md", "journal", "memory"}
# Review round 1 (2026-12-07): a target name is written into other files' text (and unsandboxed),
# so it holds no control, quote or shell character; runtime config is never rewritten, only listed;
# no write follows a symlink or a hard link (a link can point at a file the sandbox protects).
UNSAFE_TARGET = re.compile(r"[\x00-\x1f\x7f\"'`$|;&<>*?{}\[\]=!#%^]")
HAND_FILES = {".mcp.json"}
TARGET_PUNCT = set("._-/()+@,")
TARGET_MAX = 200
SOURCE_MAX = 400
# Review round 3: letters and marks that show as nothing or as a blank (variation selectors,
# Hangul fillers, joiners) pass a category check, so they are named here and refused in every name
INVISIBLE_RANGES = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
                    (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xE0000, 0xE0FFF))


def invisible(ch: str) -> bool:
    o = ord(ch)
    return any(lo <= o <= hi for lo, hi in INVISIBLE_RANGES)
MOVES_HEAD = ("# Moves\n\nOne line per move made by `brain_move.py` (migration 0042): "
              "`- YYYY-MM-DD — old → new`. Resolves old paths in sealed journal pages.\n\n")
# Review round 5: reads are capped (a brain text file, a plan or an origin file)
READ_MAX = 16 << 20
INPUT_MAX = 4 << 20
GIT_SAFE = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")  # as pangea_update
DARWIN_USER_TEMP_DIR = 65537  # _CS_DARWIN_USER_TEMP_DIR, unnamed in Python's os.confstr table


def find_root(start: Path) -> Path:
    for p in [start, *start.parents]:
        if (p / "AGENTS.md").is_file() and (p / ".brain").is_dir():
            return p
    raise SystemExit("brain root not found (AGENTS.md and .brain/)")


def own_brain() -> Path | None:
    """The brain that holds this script (a kit copy, or the brain migrate just built)."""
    try:
        return find_root(Path(__file__).resolve().parent)
    except SystemExit:
        return None


def temp_roots() -> list:
    """Temp folders a --root, a plan or an origin file may lie in, found without the environment:
    TMPDIR is set by whoever starts this unsandboxed script (review round 5, R4)."""
    cands = [f"/private/tmp/claude-{os.getuid()}"]
    if sys.platform == "darwin":
        try:
            cands.append(os.confstr(DARWIN_USER_TEMP_DIR))
        except (ValueError, OSError):
            pass
    else:
        cands.append("/tmp")
    return [Path(os.path.realpath(c)) for c in cands if c and os.path.isdir(c)]


def in_temp(p: Path) -> bool:
    """Strictly inside a temp root (resolved), never the shared temp folder itself."""
    return any(t in p.parents for t in temp_roots())


def brain_root(given: str | None) -> Path:
    """The brain to work on: the one around the working directory, or the --root a caller names.
    Either way only this script's own brain or a brain inside a fixed temp folder (tests, migrate's
    work copies), reached without a symlink: never another of the owner's brains, which the sandbox
    may deny (review round 5, R4)."""
    if not given:
        root = find_root(Path.cwd().resolve())
    else:
        p = Path(given)
        if p.is_symlink() or not ((p / "AGENTS.md").is_file() and (p / ".brain").is_dir()):
            raise SystemExit(f"--root {given} is not a brain (AGENTS.md and .brain/, no symlink)")
        root = p.resolve()
    if root == own_brain() or in_temp(root):
        return root
    raise SystemExit(f"{given or 'the working directory'}: only the brain that holds this script, "
                     "or a brain in the temp folder")


def unsafe_target(rel) -> str | None:
    """Why a target name is refused, or None. It is written into files the sandbox protects
    (AGENTS.md, memory, the moves log), so only plain names pass (review round 2): letters with
    their accents, digits and `._-/()+@,`; no space, no invisible or control character."""
    if not isinstance(rel, str):
        return None
    if len(rel) > TARGET_MAX or UNSAFE_TARGET.search(rel) or not all(
            ch in TARGET_PUNCT or (unicodedata.category(ch)[0] in "LMN" and not invisible(ch)) for ch in rel):
        return (f"{rel!r} is not a plain name (letters, digits and ._-/()+@, only, "
                f"at most {TARGET_MAX} characters)")
    return None


def unsafe_source(rel) -> str | None:
    """Why a source name is refused, or None: it is written into the logs, so no line break,
    control or invisible format character (a badly named folder with spaces may still move)."""
    if not isinstance(rel, str):
        return None
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") or invisible(ch) for ch in rel):
        return f"{rel!r} holds a control or invisible character: rename it by hand"
    if len(rel) > SOURCE_MAX:
        return f"{rel[:60]!r}… is longer than {SOURCE_MAX} characters: rename it by hand"
    return None


def open_dir(base: Path, parts, make: bool = False) -> int:
    """Open the folder base/parts[0]/… one level at a time, never following a symlink; with `make`,
    a missing level is created inside the folder just opened (review round 4: a mkdir or a rename
    by path follows a folder swapped for a link). Returns the folder's descriptor."""
    dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            try:
                nxt = os.open(part, dflags, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                try:
                    os.mkdir(part, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
                nxt = os.open(part, dflags, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_nofollow(base: Path, parts, flags: int, mode: int = 0o644) -> int:
    """Open base/parts[0]/…/parts[-1] one folder at a time, never following a symlink at any step
    (review round 3: a check by path and a later open by path leave a window to swap in a link).
    The last open never waits (O_NONBLOCK: a FIFO swapped in is refused by the caller's fstat,
    review round 4). Returns the descriptor; raises OSError on a link, a missing folder or a non-folder."""
    fd = open_dir(base, parts[:-1])
    try:
        return os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode, dir_fd=fd)
    finally:
        os.close(fd)


def plain_fd(fd: int, what) -> None:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
        raise OSError(f"{what} is not a plain file (hard link or special file)")


def read_capped(fd: int, cap: int, what) -> bytes:
    """At most cap bytes of an open plain file; OSError past the cap (review round 5, R13a)."""
    plain_fd(fd, what)
    if os.fstat(fd).st_size > cap:
        raise OSError(errno.EFBIG, f"{what} is larger than {cap} bytes")
    chunks, left = [], cap + 1
    while left > 0:
        b = os.read(fd, min(1 << 20, left))
        if not b:
            break
        chunks.append(b)
        left -= len(b)
    if left <= 0:  # grew after the fstat
        raise OSError(errno.EFBIG, f"{what} is larger than {cap} bytes")
    return b"".join(chunks)


def safe_read(root: Path, rel: str) -> str:
    """Read a brain file through no symlink and never through a hard link, by what was opened."""
    if unsafe_path(root, rel, protected=False):
        raise OSError(f"{rel}: refused")
    fd = open_nofollow(root, rel.strip("/").split("/"), os.O_RDONLY)
    try:
        data = read_capped(fd, READ_MAX, rel)
    finally:
        os.close(fd)
    return data.decode("utf-8")


INPUT_ERROR = (f"unreadable: only a regular .json file holding a JSON object, inside this brain "
               f"(not its runtime folders) or the temp folder, at most {INPUT_MAX >> 20} MiB")
RUNTIME_DIR = ".brain/runtime.nosync"  # read-denied in a sandboxed session (transcripts)


def read_input(root: Path, given: str) -> str:
    """A --plan or --origin file, read unsandboxed: a regular `.json` file inside the brain (never
    under its runtime folders, whatever the case: round-6 review S10) or a temp folder, opened from
    `/` through no symlink, at most INPUT_MAX bytes, holding a JSON object. Every refusal, a JSON
    error included, gives the same answer (INPUT_ERROR), so the script tells nothing about files
    it may not read (review round 5, R10). Returns the text."""
    try:
        p = Path(os.path.abspath(given))
        parent = Path(os.path.realpath(p.parent))  # /tmp -> /private/tmp; the file is never followed
        broot = root.resolve()
        inside = parent == broot or broot in parent.parents
        if inside:
            rel = (parent / p.name).relative_to(broot).as_posix().casefold()
            if rel == RUNTIME_DIR or rel.startswith(RUNTIME_DIR + "/"):
                raise OSError("runtime")
        if p.suffix != ".json" or not (inside or parent in temp_roots() or in_temp(parent)):
            raise OSError("outside")
        fd = open_nofollow(Path("/"), [*parent.parts[1:], p.name], os.O_RDONLY)
        try:
            text = read_capped(fd, INPUT_MAX, p.name).decode("utf-8")
        finally:
            os.close(fd)
        if not isinstance(json.loads(text), dict):
            raise ValueError("not an object")
        return text
    except (OSError, ValueError, RecursionError):
        raise ValueError(INPUT_ERROR) from None


def link_problem(path: Path) -> str | None:
    """Why a file is never written by this unsandboxed script: a symlink, or a hard link (the
    other name may be a file the sandbox protects), or not a regular file; None if missing."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"{path}: {exc.strerror}"
    if stat.S_ISLNK(st.st_mode):
        return f"{path} is a symlink"
    if not stat.S_ISREG(st.st_mode):
        return f"{path} is not a regular file"
    if st.st_nlink > 1:
        return f"{path} is a hard link"
    return None


def safe_write(root: Path, rel: str, text: str, append: bool = False) -> None:
    """Write a brain file without following a symlink at any step and never through a hard link;
    the checks run again at the write (a link may appear after the plan was made)."""
    why = unsafe_path(root, rel, protected=False)
    if why:
        raise OSError(why)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else 0)
    fd = open_nofollow(root, rel.strip("/").split("/"), flags)
    try:
        plain_fd(fd, rel)
        if not append:
            os.ftruncate(fd, 0)
        data = text.encode("utf-8")
        while data:
            data = data[os.write(fd, data):]
    finally:
        os.close(fd)


def _norm(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


PROTECTED_NORM = {_norm(n) for n in MOVE_PROTECTED_TOP}


def unsafe_path(root: Path, rel, protected: bool = True):
    """Why a path is refused, or None: it must be relative, plain (no `.`/`..`, no `~`), inside the
    brain, reached through no symlink, and (when `protected`) outside MOVE_PROTECTED_TOP, whose
    names are matched without case (macOS file systems ignore it)."""
    if not isinstance(rel, str) or not rel.strip("/"):
        return "an empty path"
    if rel.startswith(("/", "~")) or "\\" in rel or "\0" in rel:
        return f"{rel} is not a path inside the brain"
    parts = rel.strip("/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return f"{rel} is not a plain path inside the brain"
    if protected and _norm(parts[0]) in PROTECTED_NORM:
        return f"{rel} is a kernel, governance or Git file: never moved"
    p = last = root
    for part in parts:
        p = p / part
        if p.is_symlink():
            return f"{rel} passes through a symlink"
        if not p.exists():
            break
        last = p
    try:
        last.resolve().relative_to(root.resolve())
    except ValueError:
        return f"{rel} is outside the brain"
    return None


def name_mismatch(root: Path, rel: str) -> str | None:
    """Why a path is refused because a part of it that exists is named in another case than on
    disk (review round 5, R7: a case-blind file system finds it, Git's index does not, so the disk
    rename happened and the index kept the old path). Unicode forms are matched in NFC, as Git does."""
    cur = root
    for part in rel.strip("/").split("/"):
        try:
            names = os.listdir(cur)
        except OSError:
            return None
        nfc = unicodedata.normalize("NFC", part)
        if any(unicodedata.normalize("NFC", n) == nfc for n in names):
            match = next(n for n in names if unicodedata.normalize("NFC", n) == nfc)
            cur = cur / match
            continue
        other = next((n for n in names if _norm(n) == _norm(part)), None)
        if other is not None:
            return f"{rel}: {part!r} is named {other!r} on disk: give the exact name"
        return None
    return None


def listed_files(root: Path) -> list:
    """Tracked plus untracked-not-ignored files (Git), else every file; relative POSIX paths."""
    if (root / ".git").exists():
        p = subprocess.run(["git", *GIT_SAFE, "-C", str(root), "ls-files", "-z", "--cached", "--others",
                            "--exclude-standard"],
                           capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            return [line for line in p.stdout.split("\0") if line]
    return [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]


def on_disk_files(root: Path) -> list:
    """listed_files plus gitignored files: the folder rule is about what {{OWNER}} browses, and
    an ignored folder (research copies, inbox, exports) is browsed too (coach-brain ob-007)."""
    out = listed_files(root)
    if (root / ".git").exists():
        p = subprocess.run(["git", *GIT_SAFE, "-C", str(root), "ls-files", "-z", "--others", "--ignored",
                            "--exclude-standard"],
                           capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            out += [line for line in p.stdout.split("\0") if line]
    return out


def folder_findings(root: Path) -> list:
    """Folders with more than FOLDER_MAX_FILES files side by side or FOLDER_MAX_SUBDIRS subfolders.
    Dated names (chronological series), README/index/log, journal/, memory/, dotfiles and
    hidden folders are not counted. Gitignored files are (LISTING)."""
    files, subdirs = {}, {}
    for rel in on_disk_files(root):
        parts = rel.split("/")
        if parts[-1].startswith("."):
            continue  # .DS_Store, .gitignore, .gitkeep
        if len(parts) < 2 or parts[0] in FOLDER_SKIP_TOP or any(
                x.startswith(".") or x in FOLDER_SKIP_PARTS for x in parts[:-1]):
            continue
        for i in range(1, len(parts) - 1):
            if not DATE_LED.match(parts[i]):
                subdirs.setdefault("/".join(parts[:i]), set()).add(parts[i])
        name = parts[-1]
        # raw/ holds immutable source copies: only how sources are grouped is checked, not their insides
        if parts[0] != "raw" and name not in FOLDER_EXEMPT and not DATE_LED.match(name):
            files.setdefault("/".join(parts[:-1]), []).append(name)
    out = []
    for d, names in sorted(files.items()):
        if len(names) > FOLDER_MAX_FILES:
            prefixes = {}
            for n in names:
                if "-" in n:
                    prefixes.setdefault(n.split("-", 1)[0], []).append(n)
            hint = ", ".join(f"{k}/ ({len(v)})" for k, v in sorted(prefixes.items())
                             if 3 <= len(v) < len(names))
            out.append(f"folders: {d}/ holds {len(names)} files side by side (max {FOLDER_MAX_FILES}); "
                       f"group them in subfolders by category{' — e.g. ' + hint if hint else ''}")
    for d, subs in sorted(subdirs.items()):
        if len(subs) > FOLDER_MAX_SUBDIRS:
            out.append(f"folders: {d}/ has {len(subs)} subfolders (max {FOLDER_MAX_SUBDIRS}); "
                       "group them under more general category folders")
    return out


def _merged_brain(root, parts) -> bool:
    # projects/<name>/brain/ is a merged brain's own history (migrate puts it there) only when it
    # is a brain: it holds .brain/ or AGENTS.md; a work folder that happens to be named brain is not
    if not (len(parts) > 3 and parts[0] == "projects" and parts[2] == "brain"):
        return False
    if root is None:
        return True
    base = root / "projects" / parts[1] / "brain"
    return (base / ".brain").is_dir() or (base / "AGENTS.md").is_file()


def _frozen(rel: str, root=None) -> bool:
    parts = rel.split("/")
    return (parts[0] in MOVE_SKIP_TOP or rel.startswith(REWRITE_SKIP_PREFIXES)
            or any(p in HISTORY_DIRS for p in parts[:-1])
            # a dated name is a report or a log, except in wiki/, where it is a page (a decision)
            or (bool(DATE_LED.match(parts[-1])) and parts[0] != "wiki")
            # a merged brain's own history and any nested .brain/ are records too
            # (item 7 rehearsal, work-brain 34bf067)
            or _merged_brain(root, parts) or ".brain" in parts[1:-1]
            or parts[-1] in ("log.md", "moves.md"))


def _text_files(root: Path, hand: bool = False) -> list:
    # logs are history: old paths stay there and resolve through MOVES_LOG; a linked file is
    # never read for a rewrite (a write would go through the link)
    return [r for r in listed_files(root) if not _frozen(r, root) and Path(r).suffix in TEXT_SUFFIXES
            and (r.split("/", 1)[0] == HAND_TOP or r in HAND_FILES) == hand
            and (hand or link_problem(root / r) is None)]


def pattern(src: str, gitignore: bool = False, prose: bool = True) -> re.Pattern:
    # the old path as a whole token: not preceded or followed by a path character;
    # in .gitignore a leading '/' anchors the rule to the root and is part of the token
    lead = r"(?<![\w.-])(?<![\w.-]/)" if gitignore else r"(?<![\w./-])"
    if not gitignore and PLAIN_WORD.match(src):
        # a one-word folder (thesis, review, tools) is also a word of prose and a name in code:
        # in prose (Markdown, text) only a path (`thesis/…`) or the whole code span (`thesis`)
        # is rewritten (work-brain 2026-11-11); in code and config (prose=False) a path or the whole
        # quoted string ("thesis"), never an identifier or a key like def thesis( (review 2)
        whole = r"(?<=`)" if prose else r"(?<=[\"'])"
        close = r"(?=`)" if prose else r"(?=[\"'])"
        return re.compile(lead + re.escape(src) + r"(?=/)|" + whole + re.escape(src) + close)
    return re.compile(lead + re.escape(src) + r"(?=/|[^\w.-]|\.(?!\w)|$)")


def _link_spans(text: str) -> list:
    """(start, end) of every Markdown link target, in order, without overlaps."""
    spans = sorted({m.span("t") for rx in (MD_INLINE, MD_REFDEF) for m in rx.finditer(text)})
    out = []
    for s, e in spans:
        if not out or s >= out[-1][1]:
            out.append((s, e))
    return out


def _inside(rel: str, src: str) -> bool:
    return rel == src or rel.startswith(src + "/")


def _moved(rel: str, src: str, dst: str) -> str:
    return dst + rel[len(src):] if _inside(rel, src) else rel


def _reaim(root: Path, rel: str, raw: str, src: str, dst: str) -> str:
    """One link target (`p`, `p#frag`, `<p>`) of file rel, re-aimed for the move src -> dst.
    Only targets that exist before the move are touched (broken ones stay as they are)."""
    angle = raw.startswith("<") and raw.endswith(">")
    body = raw[1:-1] if angle else raw
    link, hash_, frag = body.partition("#")
    if not link or re.match(r"^[a-zA-Z][\w+.-]*:", link) or link.startswith("/"):
        return raw
    target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), link))
    if target.startswith("..") or not (root / target).exists():
        return raw
    if not (_inside(rel, src) or _inside(target, src)):
        return raw
    new = posixpath.relpath(_moved(target, src, dst), posixpath.dirname(_moved(rel, src, dst)) or ".")
    if link.endswith("/") and not new.endswith("/"):
        new += "/"
    if new == link:
        return raw
    new += hash_ + frag
    return f"<{new}>" if angle else new


def rewrite_md(root: Path, rel: str, text: str, src: str, dst: str, rx=None) -> str:
    """A Markdown file for the move: link targets re-aimed (relative to the file), and, when rx
    is given, the old path rewritten in the text between them (item 7 rehearsal)."""
    out, pos = [], 0
    for s, e in _link_spans(text):
        gap = text[pos:s]
        out.append(rx.sub(dst, gap) if rx else gap)
        out.append(_reaim(root, rel, text[s:e], src, dst))
        pos = e
    out.append(rx.sub(dst, text[pos:]) if rx else text[pos:])
    return "".join(out)


def rewrite_links(root: Path, rel: str, text: str, src: str, dst: str) -> str:
    """Relative Markdown links of a file, re-aimed when the file or its target moves."""
    return rewrite_md(root, rel, text, src, dst)


def path_built_scripts(root: Path, src: str) -> list:
    """Scripts the rewrite cannot fix: paths built by join from the moved folder's parts, or a
    root computed from the script's own location inside the moved folder (coach-brain ob-006)."""
    parts = src.split("/")
    sep = r"""["']\s*(?:,|/)\s*["']"""
    joined = re.compile(r"""["']""" + sep.join(re.escape(p) for p in parts) + r"""["']""") if len(parts) > 1 else None
    relative_root = re.compile(r"parent\.parent|parents\[\d+\]|dirname\(\s*(?:os\.path\.)?dirname\(")
    out = []
    for rel in _text_files(root) + _text_files(root, hand=True):
        if Path(rel).suffix not in (".py", ".sh", ".js", ".ts"):
            continue
        try:
            text = safe_read(root, rel)
        except (UnicodeDecodeError, OSError):
            continue
        if (joined and joined.search(text)) or (_inside(rel, src) and relative_root.search(text)):
            out.append(rel)
    return sorted(out)


def _oversized(root: Path, src: str) -> list:
    """Text files a move would read but cannot, being larger than READ_MAX (safe_read refuses
    them): listed for a hand check, never dropped silently (round-6 review S8)."""
    out = []
    for r in listed_files(root):
        if Path(r).suffix not in TEXT_SUFFIXES or (_frozen(r, root) and not (_inside(r, src) and r.endswith(".md"))):
            continue
        try:
            st = os.lstat(root / r)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_size > READ_MAX:
            out.append(r)
    return out


def _mentions(root: Path, rel: str, rx: re.Pattern) -> bool:
    try:
        return bool(rx.search(safe_read(root, rel)))
    except (UnicodeDecodeError, OSError):
        return False


def _unwritable(root: Path, rels) -> list:
    """Targets a write would fail on, probed before anything is renamed (a sandbox or a read-only
    file must stop the move). Opened for append without O_CREAT, so a missing file is skipped and
    never made, and without following a link at any step (review round 4: an exists check, then
    an open by path with O_CREAT, made a file through a link swapped in between)."""
    bad = []
    for rel in rels:
        try:
            fd = open_nofollow(root, rel.strip("/").split("/"), os.O_WRONLY | os.O_APPEND)
        except FileNotFoundError:
            continue
        except OSError:
            bad.append(str(root / rel))
            continue
        try:
            plain_fd(fd, rel)
        except OSError:
            bad.append(str(root / rel))
        finally:
            os.close(fd)
    return bad


def _rename_nofollow(root: Path, src: str, dst: str) -> None:
    """Rename src to dst inside the brain by the folders' descriptors, opened from the root
    without following a link (review round 4: a rename by path follows a folder swapped for a
    link after the last check, e.g. into .claude/hooks/_lib). Raises OSError and moves nothing
    when a folder on either way is a link, the source is a link or the target exists."""
    sparts, dparts = src.split("/"), dst.split("/")
    sfd = open_dir(root, sparts[:-1])
    try:
        dfd = open_dir(root, dparts[:-1])
        try:
            if stat.S_ISLNK(os.stat(sparts[-1], dir_fd=sfd, follow_symlinks=False).st_mode):
                raise OSError(f"{src} is a symlink")
            try:
                os.stat(dparts[-1], dir_fd=dfd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise OSError(f"{dst} already exists")
            if not _rename_excl(sfd, sparts[-1], dfd, dparts[-1]):
                os.rename(sparts[-1], dparts[-1], src_dir_fd=sfd, dst_dir_fd=dfd)
        finally:
            os.close(dfd)
    finally:
        os.close(sfd)


def _rename_excl(sfd: int, sname: str, dfd: int, dname: str) -> bool:
    """Rename that fails when the target exists, checked by the kernel at the rename itself (review
    round 5, R9: a file or an empty folder made after the check was silently replaced). True when
    done; OSError when refused; False when the system has no such call (the check above stands)."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return False
    s, d = os.fsencode(sname), os.fsencode(dname)
    if sys.platform == "darwin" and hasattr(libc, "renameatx_np"):
        rc = libc.renameatx_np(sfd, s, dfd, d, ctypes.c_uint(0x00000004))  # RENAME_EXCL
    elif hasattr(libc, "renameat2"):
        rc = libc.renameat2(sfd, s, dfd, d, ctypes.c_uint(1))  # RENAME_NOREPLACE
    else:
        return False
    if rc == 0:
        return True
    err = ctypes.get_errno()
    if err in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):  # the file system lacks it
        return False
    raise OSError(err, os.strerror(err), dname)


def _git(root: Path, *args, stdin: str | None = None) -> subprocess.CompletedProcess:
    # literal pathspecs: a brain file name is never read as a glob or a pathspec magic; GIT_SAFE:
    # unsandboxed, a core.fsmonitor or hooks path in .git/config never runs (review round 5, R6)
    return subprocess.run(["git", *GIT_SAFE, "--literal-pathspecs", "-C", str(root), *args],
                          input=stdin, capture_output=True, text=True)


def move(root: Path, src: str, dst: str, dry_run: bool, today: dt.date) -> dict:
    if src.strip("/").split("/", 1)[0] in MOVE_SKIP_TOP:
        return {"ok": False, "error": "journal pages are never moved"}
    why = (unsafe_path(root, src) or unsafe_path(root, dst) or unsafe_source(src) or unsafe_target(dst)
           or name_mismatch(root, src) or name_mismatch(root, dst))
    if why:
        return {"ok": False, "error": why}
    src, dst = src.strip("/"), dst.strip("/")
    s, d = root / src, root / dst
    if not s.exists():
        return {"ok": False, "error": f"{src} does not exist"}
    if d.exists():
        return {"ok": False, "error": f"{dst} already exists"}
    git = (root / ".git").exists()
    rx, rx_code, rx_ignore = pattern(src), pattern(src, prose=False), pattern(src, gitignore=True)
    changed = []
    for rel in _text_files(root):
        try:
            text = safe_read(root, rel)
        except (UnicodeDecodeError, OSError):
            continue
        if Path(rel).suffix == ".md":
            new = rewrite_md(root, rel, text, src, dst, rx)
        else:
            new = (rx_ignore if rel == ".gitignore" else rx if Path(rel).suffix in PROSE_SUFFIXES
                   else rx_code).sub(dst, text)
        if new != text:
            changed.append((rel, new))
    # frozen files that move keep their old path text, but their relative links are re-aimed
    for rel in listed_files(root):
        if (_inside(rel, src) and rel.endswith(".md") and _frozen(rel, root)
                and not rel.startswith(REWRITE_SKIP_PREFIXES) and link_problem(root / rel) is None):
            try:
                text = safe_read(root, rel)
            except (UnicodeDecodeError, OSError):
                continue
            new = rewrite_links(root, rel, text, src, dst)
            if new != text:
                changed.append((rel, new))
    result = {"ok": True, "dry_run": dry_run, "move": f"{src} → {dst}",
              "rewritten": sorted(r for r, _ in changed),
              # linked files are never read or rewritten (both would go through the link): named here
              "check_by_hand": sorted(set(path_built_scripts(root, src)) | {
                  r for r in listed_files(root) if Path(r).suffix in TEXT_SUFFIXES and not _frozen(r, root)
                  and r.split("/", 1)[0] != HAND_TOP and link_problem(root / r)} | set(_oversized(root, src))),
              "rewrite_by_hand": sorted(r for r in _text_files(root, hand=True)
                                        if _mentions(root, r, rx if Path(r).suffix in PROSE_SUFFIXES else rx_code)),
              "not_checked": "references outside this brain (other repos, ~/.claude settings, scheduled routines)"}
    targets = [rel for rel, _ in changed if not (rel == src or rel.startswith(src + "/"))]
    targets.append(MOVES_LOG)
    if src.startswith("wiki/"):
        targets.append("wiki/log.md")
    linked = [w for w in (link_problem(root / MOVES_LOG),
                          link_problem(root / "wiki/log.md") if src.startswith("wiki/") else None) if w]
    if linked:
        return {"ok": False, "error": "a log is linked, nothing moved: " + ", ".join(linked)}
    bad = _unwritable(root, targets)
    if bad:
        return {"ok": False, "error": "not writable, nothing moved: " + ", ".join(bad)}
    if dry_run:
        return result
    # checked again now: a folder on the way may have become a link since the plan (review round 1)
    why = unsafe_path(root, dst)
    if why:
        return {"ok": False, "error": why + ", nothing moved"}
    # every step from here works on what was opened, never by path (review round 4): the target's
    # folders are made one level at a time, the rename goes by the folders' descriptors, and Git
    # only hears of it afterwards (git mv renames by path)
    try:
        os.close(open_dir(root, dst.split("/")[:-1], make=True))
    except OSError as exc:
        return {"ok": False, "error": f"{dst}: {exc.strerror or exc}, nothing moved"}
    why = unsafe_path(root, dst)
    if why or d.exists():
        return {"ok": False, "error": (why or f"{dst} already exists") + ", nothing moved"}
    entries = []
    if git:
        p = _git(root, "ls-files", "-s", "-z", "--", src)
        if p.returncode != 0:
            return {"ok": False, "error": "git mv failed, nothing moved: " + (p.stderr.strip() or f"exit {p.returncode}")}
        for rec in filter(None, p.stdout.split("\0")):
            meta, path = rec.split("\t", 1)
            mode, oid, stage = meta.split(" ")
            if stage != "0":
                return {"ok": False, "error": f"git mv failed, nothing moved: {path} has a merge conflict"}
            entries.append((mode, oid, path))
    try:
        _rename_nofollow(root, src, dst)
    except OSError as exc:
        return {"ok": False, "error": f"{src} → {dst}: {exc.strerror or exc}, nothing moved"}
    if entries:
        # what git mv does to the index, in one locked step: each old entry leaves and the same
        # blob enters at its new path (staged content kept); on failure the rename is undone
        # Git keeps paths precomposed (NFC) on macOS, and its stdin is not precomposed: both
        # names are taken in NFC here, so the cut and the new entry match the index (round 4 re-check)
        nsrc, ndst = unicodedata.normalize("NFC", src), unicodedata.normalize("NFC", dst)
        info = "".join(f"0 {'0' * len(oid)}\t{path}\0{mode} {oid}\t{ndst + path[len(nsrc):]}\0"
                       for mode, oid, path in entries)
        p = _git(root, "update-index", "-z", "--index-info", stdin=info)
        if p.returncode != 0:
            why = p.stderr.strip() or f"exit {p.returncode}"
            try:
                _rename_nofollow(root, dst, src)
            except OSError as exc:
                return {"ok": False, "error": f"git mv failed after the rename, and {dst} could not go back "
                                              f"to {src} ({exc.strerror or exc}): {why}"}
            return {"ok": False, "error": "git mv failed, nothing moved: " + why}
    skipped = []
    for rel, new in changed:
        inside = rel == src or rel.startswith(src + "/")
        try:
            safe_write(root, dst + rel[len(src):] if inside else rel, new)
        except OSError as exc:
            skipped.append(f"{rel}: {exc}")
    if skipped:
        result["not_rewritten"] = skipped
    # the move is done: a log that cannot be read or written is reported, never raised, so the
    # caller still gets its result and a plan goes on (review round 5, R8)
    not_logged = []
    try:  # read as it is written: no link at any step, never a hard link (review round 4)
        try:
            head = safe_read(root, MOVES_LOG)
        except FileNotFoundError:
            head = MOVES_HEAD
        safe_write(root, MOVES_LOG, head.rstrip("\n") + f"\n- {today.isoformat()} — {src} → {dst}\n")
    except (OSError, ValueError) as exc:
        not_logged.append(f"{MOVES_LOG}: {type(exc).__name__}")
    if src.startswith("wiki/") and (root / "wiki/log.md").is_file():
        try:
            safe_write(root, "wiki/log.md", f"\n## [{today.isoformat()}] page-move | {src} → {dst}\n", append=True)
        except (OSError, ValueError) as exc:
            not_logged.append(f"wiki/log.md: {type(exc).__name__}")
    if not_logged:
        result["not_logged"] = not_logged
    return result


def plan_problems(root: Path, moves: list) -> list:
    """What would stop a batch before anything moves: a bad entry, a source missing now or taken
    away by an earlier move, a target that exists or that an earlier move fills."""
    out, gone, filled = [], [], []
    for i, m in enumerate(moves, 1):
        if not (isinstance(m, (list, tuple)) and len(m) == 2 and all(isinstance(p, str) and p.strip("/") for p in m)):
            out.append(f"move {i}: not a [source, target] pair")
            continue
        why = (unsafe_path(root, m[0]) or unsafe_path(root, m[1]) or unsafe_source(m[0]) or unsafe_target(m[1])
               or name_mismatch(root, m[0]) or name_mismatch(root, m[1]))
        if why and m[0].strip("/").split("/", 1)[0] not in MOVE_SKIP_TOP:
            out.append(f"move {i}: {why}")
            continue
        src, dst = m[0].strip("/"), m[1].strip("/")
        if src.split("/", 1)[0] in MOVE_SKIP_TOP:
            out.append(f"move {i}: {src} is a journal page or Git's own: never moved")
        if _inside(dst, src):
            out.append(f"move {i}: {dst} is inside {src}")
        took = next((j for j, g in reversed(gone) if _inside(src, g)), None)
        # the latest earlier move whose target holds src: src is there only if its origin exists
        fed = next(((j, f, g) for (j, f), (_, g) in zip(reversed(filled), reversed(gone)) if _inside(src, f)), None)
        # whichever came last decides: a later move may take away what an earlier one brought (review 2)
        if fed and took and took > fed[0]:
            fed = None
        if fed:
            fed = fed[1:]
            if not (root / _moved(src, fed[0], fed[1])).exists():
                out.append(f"move {i}: {src} does not exist (its origin {_moved(src, fed[0], fed[1])} is missing)")
        elif took:
            out.append(f"move {i}: {src} was moved away by move {took}")
        elif not (root / src).exists():
            out.append(f"move {i}: {src} does not exist")
        # moving into a folder an earlier move made is fine, unless that move brings the same path
        clash = next((j for (j, f), (_, g) in zip(filled, gone)
                      if _inside(f, dst) or (_inside(dst, f) and (root / _moved(dst, f, g)).exists())), None)
        if clash:
            out.append(f"move {i}: {dst} overlaps the target of move {clash}")
        elif (root / dst).exists() and not any(_inside(dst, g) for _, g in gone):
            out.append(f"move {i}: {dst} already exists")
        gone.append((i, src))
        filled.append((i, dst))
    return out


def run_plan(root: Path, moves: list, dry_run: bool, today: dt.date) -> dict:
    """Many moves in order (reorganise, migration 0071): checked as a whole first, then one by one;
    the first refusal stops the run and the moves made before it stay, each one in MOVES_LOG."""
    bad = plan_problems(root, moves)
    if not bad:
        # files the moves will write, probed now on the tree as it is: a sandbox or a read-only
        # file stops the batch before the first move, not halfway (moves on paths an earlier
        # move creates are probed again by move() itself)
        for i, (src, dst) in enumerate(moves, 1):
            if (root / src.strip("/")).exists() and not (root / dst.strip("/")).exists():
                res = move(root, src, dst, True, today)
                if not res["ok"] and res["error"].startswith("not writable"):
                    bad.append(f"move {i}: {res['error']}")
    if bad:
        return {"ok": False, "error": "nothing moved: " + "; ".join(bad), "done": []}
    if dry_run:
        return {"ok": True, "dry_run": True, "planned": len(moves), "done": []}
    done = []
    for i, (src, dst) in enumerate(moves, 1):
        try:
            res = move(root, src, dst, False, today)
        except OSError as exc:  # a rename or write refused mid-move: report, keep what is done
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if not res["ok"]:
            return {"ok": False, "error": f"move {i} refused: {res['error']}", "done": done}
        done.append(res)
    return {"ok": True, "dry_run": False, "planned": len(moves), "done": done}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="?")
    ap.add_argument("dst", nargs="?")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--plan", help='JSON file {"moves": [[src, dst], ...]}, run in order')
    ap.add_argument("--root")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    try:
        root = brain_root(a.root)
    except SystemExit as exc:
        print(json.dumps({"ok": False, "error": str(exc), "done": []}))
        return 1
    if a.check:
        found = folder_findings(root)
        print(json.dumps({"findings": found, "listing": LISTING}, indent=2, ensure_ascii=False) if a.json
              else "\n".join(found or ["folders: in order"]) + f"\n({LISTING})")
        return 0
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    if a.plan:
        try:
            moves = json.loads(read_input(root, a.plan))["moves"]
            if not isinstance(moves, list):
                raise TypeError("moves is not a list")
        except (OSError, ValueError, KeyError, TypeError):  # one answer, whatever failed (S10)
            print(json.dumps({"ok": False, "error": f"unreadable plan: {INPUT_ERROR}", "done": []}))
            return 1
        res = run_plan(root, moves, a.dry_run, today)
        if a.json or not res["ok"]:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            verb = "would make" if a.dry_run else "made"
            print(f"{verb} {res['planned']} moves; {sum(len(d['rewritten']) for d in res['done'])} rewrites")
            for d in res["done"]:
                print("  ", d["move"])
                for r in d["check_by_hand"] + d["rewrite_by_hand"]:
                    print("     by hand:", r)
                for r in d.get("not_logged", []):
                    print("     not logged:", r)
        return 0 if res["ok"] else 1
    if not (a.src and a.dst):
        ap.error("SRC and DST are required unless --check or --plan")
    res = move(root, a.src, a.dst, a.dry_run, today)
    if a.json or not res["ok"]:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"{'would move' if a.dry_run else 'moved'} {res['move']}; "
              f"{len(res['rewritten'])} files {'would be ' if a.dry_run else ''}rewritten")
        for r in res["rewritten"]:
            print("  ", r)
        if res["check_by_hand"]:
            print("check by hand (paths built by join or from the script's own location, not rewritten):")
            for r in res["check_by_hand"]:
                print("  ", r)
        if res["rewrite_by_hand"]:
            print("rewrite by hand (.claude/ is kernel-owned and read-only in a sandboxed session):")
            for r in res["rewrite_by_hand"]:
                print("  ", r)
        for r in res.get("not_logged", []):
            print("moved, but not logged (add the line by hand):", r)
        print("not checked:", res["not_checked"])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
