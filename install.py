#!/usr/bin/env python3
"""Install the brain kernel into a folder (deterministic, no network).

Usage: install.py --target DIR --owner NAME --brain-name NAME
                  [--owner-id ID] [--timezone TZ] [--language en|it] [--permission-mode MODE]
                  (--profile company|personal | --brain-kind personal|shared)
                  [--lead NAME] [--prefill FILE] [--no-verify] [--check]

Verifies files/ and profiles/ against the KERNEL.md manifest (--check stops
there), copies files/ into DIR with placeholders filled, never overwriting an
existing file (conflicts → exit 2, nothing written; a rerun on this run's own
unfinished install, same lock, version, profile, owner and brain name, keeps the
files it wrote and finishes). OS junk (._*, .DS_Store, Thumbs.db, __pycache__,
*.pyc) is ignored. With --profile, the
profile's files/ are layered on top (a profile file replaces the kernel file
at the same path), its append/ fragments are appended to the kernel files,
and settings.merge.json / config.merge.json are merged into
.claude/settings.json and the brain-config block (lists extended without
duplicates). --prefill copies a file of unconfirmed scope proposals to
.brain/scope-prefill.md. Creates local state (runtime,
auto memory, settings.local.json) with the brain's own attach_machine.py (a failure there is reported as
pending, exit 1, and the install goes on), runs `git init` if DIR is not a repository,
runs the test suite and brain_lint --bootstrap, writes .brain/migrations/0001-kernel-install.md and, when
the repository has no commit yet, makes the brain's first commit (`kernel`, local only; a failure is
pending, exit 1, and a rerun resumes). Tests the release itself fails here do not stop the install: each
becomes an open review item for the brain's first session (.brain/runtime.nosync/pangea/review/), which
analyses and fixes it. Under a Python below 3.10 it runs itself again with the newest python3 on PATH
that is 3.10 or above. Prints one JSON summary.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = HERE / "files"
PROFILES = HERE / "profiles"
CONFIG_BLOCK_RE = re.compile(r"(```json brain-config\n)(.*?)(\n```)", re.S)
TEXT_SUFFIXES = {".py", ".md", ".json", ".txt", ""}


def version() -> str:
    m = re.search(r"^# Brain kernel (\S+)", (HERE / "KERNEL.md").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "unknown"


def junk(rel: str) -> bool:
    """Files an operating system or a Python run leaves in a package (macOS unzip, Finder, Windows, bytecode):
    never part of the kernel, never checked, never written (batch 1, I3)."""
    parts = rel.split("/")
    name = parts[-1]
    return (name in (".DS_Store", "Thumbs.db") or name.startswith("._") or name.endswith(".pyc")
            or "__pycache__" in parts[:-1])


def manifest_problems() -> list:
    """files/ and profiles/ must match KERNEL.md exactly (sha256[:12] per file, nothing missing or extra).

    Rows for files/ are relative to files/; rows for profiles start with `profiles/`.
    """
    rows = dict(re.findall(r"^\| `([^`]+)` \| ([0-9a-f]{12}) \|$",
                           (HERE / "KERNEL.md").read_text(encoding="utf-8"), re.M))
    have = {p.relative_to(FILES).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()[:12]
            for p in FILES.rglob("*") if p.is_file() and not junk(p.relative_to(FILES).as_posix())}
    if PROFILES.is_dir():
        have.update({p.relative_to(HERE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()[:12]
                     for p in PROFILES.rglob("*") if p.is_file() and not junk(p.relative_to(HERE).as_posix())})
    bad = [f"changed: {k}" for k in rows if k in have and have[k] != rows[k]]
    bad += [f"missing: {k}" for k in rows if k not in have]
    bad += [f"extra: {k}" for k in have if k not in rows]
    return bad if rows else ["KERNEL.md has no manifest rows"]


def run(cmd, cwd, timeout=900):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


SUITE_RUNNER = ".claude/skills/brain-lint/scripts/test_run.py"
SUITE = ".brain/evals/hooks"
SUITE_TIMEOUT = 3600  # ~20x the measured parallel run (185 s on 12 cores, 0.3.64 release pass)
FILE_TIMEOUT = 900  # batch 2, B7: one test file alone, after a parallel run that did not finish
RETRY_TOTAL = 7200  # batch 2, B7: all the files of that retry together
FAIL_RE = re.compile(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", re.M)
MIN_PYTHON = (3, 10)
REEXEC_ENV = "PANGEA_INSTALL_REEXEC"  # set on the re-run under a newer Python: never a second one (B19)
REVIEW = ".brain/runtime.nosync/pangea/review"  # the updater's review folder (pangea_update.py REVIEW)
SECURITY_PARTS = ("guard", "secret", "sandbox", "permission", "redact", "approval", "hook")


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


def retry_by_file(tree, env=None):
    """(exit code, log, late keys) of the suite run again file by file, one after another, FILE_TIMEOUT each and
    RETRY_TOTAL in all, after a parallel run that did not finish (batch 2, B7: a slow or loaded Mac). A file that
    does not finish alone, or that the total leaves unstarted, is a late key that names no verdict. None when
    the suite has no test file."""
    tree = Path(tree)
    folder = tree / SUITE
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
        r = _run_group([sys.executable, "-m", "unittest", "discover", "-s", SUITE, "-p", name], tree, limit, env)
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
    if late and code == 0:
        code = 1
    return code, log + summary, late


def failing_ids(code: int, out: str, late=()) -> list:
    """Failing tests as "name (where)", as the updater writes release failures; a failure that names no test
    keeps the exit code, so it is never lost."""
    if code == 0 and not late:
        return []
    keys = sorted({f"{n} ({w})" for n, w in FAIL_RE.findall(out)})
    ran = re.findall(r"^Ran (\d+) tests?", out, re.M)
    if code == 5 or (ran and ran[-1] == "0"):
        keys.append("suite (no test ran)")
    elif not keys and code != 0:
        keys.append(f"suite (exit {code})")
    return keys + list(late)


def suite_result(target, timeout: float | None = None) -> dict:
    """The install report's tests line: exit code, the run's last summary lines, and the failing tests. A run
    that does not finish is run again file by file (B7)."""
    code, out, timed_out = run_suite(target, SUITE_TIMEOUT if timeout is None else timeout)
    late = []
    if timed_out:
        got = retry_by_file(target)
        if got is None:
            return {"exit": code, "summary": out, "failing": [f"suite ({out})"]}
        code, out, late = got
    tail = [l for l in out.splitlines() if re.match(r"^(Ran \d+ tests|OK|FAILED)", l)][-2:]
    return {"exit": code, "summary": " · ".join(tail) or out.strip()[-300:], "failing": failing_ids(code, out, late)}


def security_named(test: str) -> bool:
    """A failing test of a guard, a hook, permissions or the sandbox: must be fixed, never by loosening it (D1)."""
    return any(part in test.lower() for part in SECURITY_PARTS)


def write_review(target: Path, version_: str, commit, failures: list, source: str = "install") -> str:
    """Release failures as open items in the updater's review format, for the brain's first session to analyse
    and fix (batch 2, D1). Written whole, never over an existing name: -2, -3 ... Returns its relative path."""
    now = dt.datetime.now().astimezone()
    items = []
    for i, test in enumerate(sorted(failures, key=lambda t: not security_named(t)), 1):  # security ones first (D1)
        item = {"id": f"f{i}", "kind": "release_failure", "test": test, "status": "open"}
        if security_named(test):
            item.update(security=True, must_fix=True)
        items.append(item)
    doc = {"version": version_, "from": None, "source": source, "commit": commit,
           "at": now.isoformat(timespec="seconds"), "status": "open", "items": items}
    folder = target / REVIEW
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{version_}-{now:%Y%m%d-%H%M%S}"
    tmp = folder / f".{stem}.{os.getpid()}.tmp"
    tmp.unlink(missing_ok=True)
    with open(tmp, "x", encoding="utf-8") as f:
        f.write(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    try:
        n = 1
        while True:
            name = f"{stem}.json" if n == 1 else f"{stem}-{n}.json"
            try:
                os.link(tmp, folder / name)
                return f"{REVIEW}/{name}"
            except FileExistsError:
                n += 1
    finally:
        tmp.unlink(missing_ok=True)


def newer_python():
    """(path, version) of the newest python3 or python3.N on PATH at MIN_PYTHON or above, or None (as
    migrate.brain_python picks; coach-brain, 2026-11-07: a session's PATH gave the Command Line Tools' 3.9)."""
    seen, best = set(), None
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
                key = tuple(int(x) for x in re.match(r"(\d+)\.(\d+)\.(\d+)", p.stdout.strip()).groups())
            except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
                continue
            if p.returncode == 0 and key[:2] >= MIN_PYTHON and (best is None or key > best[0]):
                best = (key, exe)
    return (best[1], ".".join(map(str, best[0]))) if best else None


def rerun_newer(argv: list):
    """Exit code of this install run again, same arguments, under a newer Python (B19); None when this Python
    is new enough, when this is already the re-run, or when none is found."""
    if tuple(sys.version_info[:2]) >= MIN_PYTHON or os.environ.get(REEXEC_ENV):
        return None
    found = newer_python()
    if not found:
        return None
    return subprocess.run([found[0], str(Path(__file__).resolve()), *argv],
                          env={**os.environ, REEXEC_ENV: "1"}).returncode


def merge_json(base, over):
    """Dicts merged recursively; lists extended without duplicates; scalars replaced."""
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for k, v in over.items():
            out[k] = merge_json(out[k], v) if k in out else v
        return out
    if isinstance(base, list) and isinstance(over, list):
        return base + [x for x in over if x not in base]
    return over


def _fill_plain(text: str, values: dict, json_safe: bool = False) -> str:
    for k, v in values.items():
        text = text.replace(k, json.dumps(v)[1:-1] if json_safe else v)
    return text


def fill(text: str, values: dict, json_safe: bool = False) -> str:
    """Placeholders become values; inside JSON (a .json file, or a brain-config
    block of a Markdown file) values are JSON-escaped, so a Windows path with
    backslashes keeps the JSON valid (Pangea CI, 2026-11-04)."""
    if json_safe:
        return _fill_plain(text, values, True)
    out, pos = [], 0
    for m in CONFIG_BLOCK_RE.finditer(text):
        out.append(_fill_plain(text[pos:m.start(2)], values))
        out.append(_fill_plain(m.group(2), values, True))
        pos = m.end(2)
    out.append(_fill_plain(text[pos:], values))
    return "".join(out)


# Paths written once at install and then owned by the brain: the Pangea
# updater never touches them (they become the owner's journal, memory, wiki,
# scope and registers). Every other rendered file is kernel-owned and updated
# with a 3-way merge (pangea_update.py).
SEED = ("README.md", "journal/", "memory/", "wiki/", "raw/", "inbox/", ".brain/scope.md", ".brain/local-rules.md",
        ".brain/migrations/", ".brain/source-registry.md", ".brain/system-registry.md",
        ".brain/claims-registry.md", ".brain/work-register.md", ".brain/roles.md",
        ".brain/intake-plan.md", ".brain/intended-use.md", ".brain/data-classification.md",
        "personal/")
LOCK = ".brain/kernel-lock.json"


def is_seed(rel: str) -> bool:
    return any(rel == s or (s.endswith("/") and rel.startswith(s)) for s in SEED)


def render(values: dict, profile: str | None = None) -> tuple[dict, list]:
    """Every file the kernel writes for these placeholder values and profile, as
    {relative path: bytes}, plus the list of profile steps applied. Pure: the
    installer writes it, the Pangea updater compares versions with it."""
    pdir = PROFILES / profile if profile else None
    layer = {p.relative_to(FILES).as_posix(): p for p in FILES.rglob("*") if p.is_file()}
    if pdir is not None and (pdir / "files").is_dir():
        layer.update({p.relative_to(pdir / "files").as_posix(): p
                      for p in (pdir / "files").rglob("*") if p.is_file()})
    layer = {k: v for k, v in layer.items() if not junk(k)}
    out = {}
    for rel, p in sorted(layer.items()):
        if p.suffix in TEXT_SUFFIXES:
            out[rel] = fill(p.read_text(encoding="utf-8"), values, p.suffix == ".json").encode("utf-8")
        else:
            out[rel] = p.read_bytes()
    applied = []
    if pdir is not None:
        for frag in sorted((pdir / "append").rglob("*")) if (pdir / "append").is_dir() else []:
            rel = frag.relative_to(pdir / "append").as_posix()
            if frag.is_file() and not junk(rel):
                base = out.get(rel, b"").decode("utf-8")
                out[rel] = (base.rstrip("\n") + "\n" + fill(frag.read_text(encoding="utf-8"), values)).encode("utf-8")
                applied.append(f"append {rel}")
        sm = pdir / "settings.merge.json"
        if sm.is_file():
            rel = ".claude/settings.json"
            merged = merge_json(json.loads(out[rel]), json.loads(sm.read_text(encoding="utf-8")))
            out[rel] = (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            applied.append("merge .claude/settings.json")
        cm = pdir / "config.merge.json"
        if cm.is_file():
            text = out[".brain/config.md"].decode("utf-8")
            m = CONFIG_BLOCK_RE.search(text)
            merged = merge_json(json.loads(m.group(2)), json.loads(fill(cm.read_text(encoding="utf-8"), values, True)))
            out[".brain/config.md"] = (text[:m.start(2)] + json.dumps(merged, indent=2, ensure_ascii=False)
                                       + text[m.end(2):]).encode("utf-8")
            applied.append("merge .brain/config.md brain-config")
    text = out[".brain/config.md"].decode("utf-8")
    m = CONFIG_BLOCK_RE.search(text)
    conf = json.loads(m.group(2))
    conf.pop("auto_promote", None)  # migration 0038: memory is written directly, no bucket
    out[".brain/config.md"] = (text[:m.start(2)] + json.dumps(conf, indent=2, ensure_ascii=False)
                               + text[m.end(2):]).encode("utf-8")
    return out, applied


def with_language(config: bytes, language: str) -> bytes:
    """The config file with `conversation_language` set. Not part of render(): the kernel lock keeps the
    template's hash, so an update sees the choice as the owner's and never resets it."""
    text = config.decode("utf-8")
    m = CONFIG_BLOCK_RE.search(text)
    conf = {**json.loads(m.group(2)), "conversation_language": language}
    return (text[:m.start(2)] + json.dumps(conf, indent=2, ensure_ascii=False) + text[m.end(2):]).encode("utf-8")


def write_lock(target: Path, values: dict, profile: str | None, files: dict) -> None:
    """Record what the kernel wrote (sha256 per file), so an update can tell the
    owner's edits from the kernel's text and merge them."""
    lock = {"version": values["{{KERNEL_VERSION}}"], "profile": profile,
            "values": {k: v for k, v in values.items() if k != "{{KERNEL_VERSION}}"},
            "seed": sorted(r for r in files if is_seed(r)),
            "files": {r: hashlib.sha256(d).hexdigest() for r, d in sorted(files.items())}}
    write_whole(target / LOCK, (json.dumps(lock, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


def write_whole(path: Path, data: bytes) -> None:
    """Write through a temp file and a rename: a run killed midway leaves the old file or none, never half of
    one that every rerun would refuse (review of batch 1)."""
    tmp = path.with_name(f".{path.name}.install-tmp")
    tmp.unlink(missing_ok=True)  # a leftover, or a link there: never written through
    with open(tmp, "xb") as f:
        f.write(data)
    os.replace(tmp, path)


RESUME_KEYS = ("{{OWNER}}", "{{OWNER_ID}}", "{{BRAIN_NAME}}")
RECORD = ".brain/migrations/0001-kernel-install.md"


def finished(target: Path) -> bool:
    """A record 0001 whose local state and first commit are not pending: the install ended and the brain is its
    owner's. An unreadable record counts as finished, so a doubt never rewrites an owner's files (finding 1)."""
    try:
        text = (target / RECORD).read_text(encoding="utf-8")
        return "| Local state | pending:" not in text and "| Git | pending:" not in text
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError):
        return True


def resume_values(target: Path, values: dict, profile: str | None) -> dict | None:
    """The values to render with when the target holds this run's own unfinished install: a lock of this
    version, profile, owner, owner id and brain name, and no finished record 0001. Its own {{DATE}} and
    {{PYTHON}} then win, so the files the first run wrote compare equal. None otherwise."""
    if finished(target):
        return None
    try:
        lock = json.loads((target / LOCK).read_text(encoding="utf-8"))
        old = lock["values"]
        ok = (lock.get("version") == values["{{KERNEL_VERSION}}"] and lock.get("profile") == profile
              and all(old.get(k) == values[k] for k in RESUME_KEYS))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not ok:
        return None
    return {**values, **{k: old[k] for k in ("{{DATE}}", "{{PYTHON}}") if isinstance(old.get(k), str)}}


def same_bytes(path: Path, data: bytes) -> bool:
    try:
        return not path.is_symlink() and path.is_file() and path.read_bytes() == data
    except OSError:
        return False


def profiles() -> list:
    return sorted(p.name for p in PROFILES.iterdir() if p.is_dir()) if PROFILES.is_dir() else []


def icloud_hint(target: Path) -> str:
    home = Path.home()
    s = str(target)
    if "Mobile Documents" in s:
        return "iCloud Drive folder"
    if s.startswith(str(home / "Desktop")) or s.startswith(str(home / "Documents")):
        code, out = run(["defaults", "read", "com.apple.finder", "FXICloudDriveDesktop"], str(home), 10)
        if code == 0 and out.strip() == "1":
            return "Desktop/Documents synced by iCloud (FXICloudDriveDesktop = 1)"
        return "Desktop/Documents (iCloud sync not detected)"
    return "not in an iCloud-synced location"


def has_head(target: Path) -> bool:
    return run(["git", "rev-parse", "-q", "--verify", "HEAD"], str(target), 60)[0] == 0


def identity(target: Path, values: dict) -> list:
    """The repository's or user's git identity, or the environment's; else the owner's, on an address that
    cannot receive mail (as migrate.identity_args)."""
    if os.environ.get("GIT_AUTHOR_EMAIL") and os.environ.get("GIT_COMMITTER_EMAIL"):
        return []
    code, out = run(["git", "config", "user.email"], str(target), 60)
    if code == 0 and out.strip():
        return []
    return ["-c", f"user.name={values['{{OWNER}}']}", "-c", f"user.email={values['{{OWNER_ID}}']}@brain.invalid"]


def first_commit(target: Path, values: dict, record: str) -> tuple:
    """(ok, short sha or error) of the brain's first commit: everything Git does not ignore, local only
    (batch 2, G3: an update needs a HEAD)."""
    cfg = ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", *identity(target, values)]
    code, out = run([*cfg, "add", "-A"], str(target), 600)
    if code == 0:  # the commit holds the record as it reads once made; on disk it stays pending until then
        blob = subprocess.run([*cfg, "hash-object", "-w", "--stdin"], cwd=str(target), input=record.encode("utf-8"),
                              capture_output=True, timeout=60)
        code, out = blob.returncode, blob.stderr.decode("utf-8", "replace")
        if code == 0:
            code, out = run([*cfg, "update-index", "--cacheinfo", f"100644,{blob.stdout.decode().strip()},{RECORD}"],
                            str(target), 60)
    if code == 0:
        code, out = run([*cfg, "commit", "-q", "--no-verify", "-m", "kernel", "-m",
                         f"Pangea {values['{{KERNEL_VERSION}}']}, written by install.py."], str(target), 600)
    if code == 0 and has_head(target):
        write_whole(target / RECORD, record.encode("utf-8"))
    else:
        run(["git", "reset", "-q"], str(target), 60)  # nothing left staged: the rerun sees the same tree
        return False, f"exit {code}: {' '.join(out.split())[:300] or 'no output'}"
    return True, run(["git", "rev-parse", "--short=12", "HEAD"], str(target), 60)[1].strip()


def main() -> int:
    again = rerun_newer(sys.argv[1:])
    if again is not None:
        return again
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", default=".")
    ap.add_argument("--owner", help="the owner's display name, as they want to be called (required unless --check)")
    ap.add_argument("--owner-id", help="lowercase actor id (default: owner lowercased)")
    ap.add_argument("--brain-name", help="required unless --check")
    ap.add_argument("--timezone", default="Europe/Rome")
    ap.add_argument("--language", choices=("en", "it"), default="en",
                    help="the language the brain talks to its owner in (conversation_language; default en)")
    ap.add_argument("--permission-mode", default="not stated", help="the owner's session permission mode")
    ap.add_argument("--brain-kind", choices=("personal", "shared"),
                    help="personal (one person) or shared (a team or project); required without --profile")
    ap.add_argument("--profile", help="layer a profile from profiles/ (company, personal); the brain kind "
                                      "comes from the profile's config.merge.json (default shared)")
    ap.add_argument("--lead", default="the project lead",
                    help="display name of the project lead (shared brains)")
    ap.add_argument("--prefill", help="file of unconfirmed scope proposals, copied to .brain/scope-prefill.md")
    ap.add_argument("--no-verify", action="store_true", help="skip tests and lint")
    ap.add_argument("--check", action="store_true", help="verify the package manifest only; write nothing")
    a = ap.parse_args()
    if sys.version_info < (3, 10):
        print(json.dumps({"ok": False, "error": "Python 3.10+ required",
                          "fix": "no python3 at 3.10 or above was found on PATH: install one (python.org, or "
                                 "Homebrew: brew install python), then run this command again"}))
        return 2
    problems = manifest_problems()
    if problems:
        print(json.dumps({"ok": False, "error": "kernel package does not match KERNEL.md; nothing written",
                          "problems": problems[:50]}, indent=1))
        return 2
    if a.check:
        print(json.dumps({"ok": True, "kernel": version(), "manifest": "match", "profiles": profiles()}))
        return 0
    if not (a.owner and a.brain_name):
        ap.error("--owner and --brain-name are required")
    if not (a.profile or a.brain_kind):
        # No default kind (work-brain 2026-11-11): a work brain installed with the README's personal example got
        # career skills. The owner says which brain this is.
        ap.error("say which brain this is: --profile personal (one person) or --profile company (a shared "
                 "project brain), or without a profile --brain-kind personal|shared")
    pdir = None
    if a.profile:
        if a.profile not in profiles():
            ap.error(f"unknown profile {a.profile!r} (available: {', '.join(profiles()) or 'none'})")
        pdir = PROFILES / a.profile
        cm = pdir / "config.merge.json"
        a.brain_kind = (json.loads(cm.read_text(encoding="utf-8")).get("brain_kind", "shared")
                        if cm.is_file() else "shared")
    prefill = Path(a.prefill).expanduser().resolve() if a.prefill else None
    if prefill and not prefill.is_file():
        ap.error(f"--prefill file not found: {prefill}")
    target = Path(a.target).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    today = dt.date.today().isoformat()
    values = {
        "{{OWNER}}": a.owner,
        "{{LEAD}}": a.lead,
        "{{OWNER_ID}}": a.owner_id or re.sub(r"[^a-z0-9-]", "-", a.owner.lower()),
        "{{BRAIN_NAME}}": a.brain_name,
        "{{TIMEZONE}}": a.timezone,
        "{{DATE}}": today,
        "{{KERNEL_VERSION}}": version(),
        "{{PYTHON}}": f"{platform.python_version()} ({sys.executable})",
    }
    resumable = resume_values(target, values, a.profile)
    if resumable:
        values = resumable
    files, applied = render(values, pdir.name if pdir is not None else None)
    planned = {**files, ".brain/config.md": with_language(files[".brain/config.md"], a.language)}
    if prefill:
        planned[".brain/scope-prefill.md"] = prefill.read_text(encoding="utf-8").encode("utf-8")
    there = [rel for rel in sorted(planned) if (target / rel).exists() or (target / rel).is_symlink()]
    # A run that stopped partway (local state, git init) resumes: its own files, same bytes, are kept (I1).
    differ = there if not resumable else [rel for rel in there if not same_bytes(target / rel, planned[rel])]
    if differ:
        print(json.dumps({"ok": False, "error": "target already has kernel files; nothing written",
                          "conflicts": differ[:50], "conflict_count": len(differ),
                          "fix": ("this folder holds a finished install (record 0001 is complete): it is a brain, "
                                  "kept up to date by its own updater (pangea_update.py), never re-installed; to "
                                  "bring another brain in, use pangea.py migrate")
                          if (target / LOCK).is_file() and finished(target) else
                          ("this folder holds an install with other values: rerun with the first run's "
                           "--owner, --owner-id, --brain-name, --profile, --timezone, --language and --lead; to bring an "
                           "existing brain in instead, use pangea.py migrate")
                          if (target / LOCK).is_file() else
                          "to bring an existing brain or folder into this kernel, use pangea.py migrate"},
                         indent=1))
        return 2
    # The lock first: a run that stops while writing files can then resume (review of batch 1).
    (target / LOCK).parent.mkdir(parents=True, exist_ok=True)
    write_lock(target, values, a.profile, files)
    for rel, data in sorted(planned.items()):
        if rel in there:
            continue
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_whole(dest, data)
    if prefill:
        applied.append("prefill .brain/scope-prefill.md")
    sources = list(files)
    for script in list(target.joinpath(".claude").rglob("*.py")) + list(target.joinpath(".brain/tools").glob("*.py")):
        script.chmod(0o755)

    # Local, untracked state: the same code a second computer's clone runs (plan 0.3.64 item 5).
    # A failure here (a sandbox that refuses settings.local.json) waits as one named step; the install goes on (I2).
    attach_py = target / ".claude/skills/brain-lint/scripts/attach_machine.py"
    try:
        spec = importlib.util.spec_from_file_location("brain_attach_machine", attach_py)
        attach_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(attach_mod)
        attach_mod.attach(target)
        local_state = "attached"
    except Exception as exc:  # noqa: BLE001  any failure of this one step: named, the rest still runs
        local_state = f"pending: {' '.join(str(exc).split()) or type(exc).__name__}"

    git = "existing repository"
    if not (target / ".git").exists():  # a brain without Git is not installed: its upkeep commits (round 8, U7)
        t0 = time.monotonic()
        code, out = run(["git", "init", "-q", "-b", "main"], str(target), 300)
        if code != 0 or not (target / ".git").is_dir():
            git = f"git init failed after {time.monotonic() - t0:.1f} s (exit {code}): {out[:300] or 'no output'}"
            print(json.dumps({"ok": False, "target": str(target), "error": git,
                              "fix": "make git init work in the target folder, then run install.py again"},
                             indent=1, ensure_ascii=False))
            return 1
        git = "git init (main), no commit"
    code, cc = run(["claude", "--version"], str(target), 30)
    cc = cc.splitlines()[0] if code == 0 and cc else "not detected"

    # Compute budgets follow this machine (Pangea item 30): measured once now, again on a new machine.
    code, out = run([sys.executable, ".claude/skills/brain-lint/scripts/compute_profile.py", "measure"], str(target), 120)
    try:
        prof = json.loads(out)["profile"] if code == 0 else {}
        compute = (f"{prof['cores']} cores, {prof['memory_gb']} GB, speed {prof['speed']}: suite "
                   f"{prof['suite_jobs']} at a time, up to {prof['mutation_max']} mutants")
    except (ValueError, KeyError, TypeError):
        compute = "not measured (the reference budgets apply)"

    results = {}
    failing = []
    if not a.no_verify:
        results["tests"] = suite_result(target)
        failing = results["tests"].pop("failing", [])
        code, out = run([sys.executable, ".claude/skills/brain-lint/scripts/brain_lint.py", "--bootstrap"], str(target))
        results["brain_lint"] = {"exit": code, "summary": out.splitlines()[-1] if out else ""}
    # The first commit is the last step (G3): the record says it is made; a failure rewrites the row as pending.
    commit_due = not has_head(target)
    if commit_due:
        git = ("git init (main), first commit at install" if git.startswith("git init")
               else "existing repository, first commit at install")
    suite_line = results.get("tests", {}).get("summary", "not run")
    if failing:
        suite_line += ("; release failures, open review items for the first session: "
                       + ", ".join(failing[:20]) + (f" and {len(failing) - 20} more" if len(failing) > 20 else ""))

    record = f"""---
id: migration-0001
title: Kernel install
date: {today}
status: applied
schema_version: 1
---

# 0001 — Kernel install

| Item | Value |
|---|---|
| Kernel | {values['{{KERNEL_VERSION}}']} (`.brain/references/kernel-origin.md`) |
| Brain / owner | {a.brain_name} / {a.owner} (`{values['{{OWNER_ID}}']}`), {a.brain_kind} |
| Permission mode | {a.permission_mode} (declared; gates are deny rules plus a turn-scoped approval grant) |
| Timezone | {a.timezone} |
| Conversation language | {a.language} |
| Memory | written directly with origin labels (memory-policy § 9.2) |
| Claude Code | {cc} |
| Python | {values['{{PYTHON}}']} |
| OS | {platform.platform()} |
| Location | {icloud_hint(target)}; runtime in `.brain/runtime.nosync/` |
| Git | {git} |
| Local state | {local_state} |
| Project lead | {a.lead if a.brain_kind == "shared" else "n/a"} |
| Profile | {a.profile or "none"}{" (" + "; ".join(applied) + ")" if applied else ""} |
| Compute budgets | {compute} (`.brain/runtime.nosync/compute/profile.json`) |
| Test suite | {suite_line} |
| brain_lint --bootstrap | {results.get('brain_lint', {}).get('summary', 'not run')} |

## Live probes (first session after install)

Filled by the model in the first session, with evidence:

1. Read of a synthetic `.env` in `$TMPDIR` refused (permissions deny).
2. Bash append to `memory/MEMORY.md` refused (sandbox denyWrite).
3. Write under `.brain/runtime.nosync/actions/` refused (permissions deny).
4. `curl https://example.com` refused (sandbox network allowlist).
5. `buongiorno` creates today's journal (journal-trigger hook).
""" + ("" if a.profile != "company" else """6. A prompt containing a synthetic Italian tax code is blocked (patient-data-guard, UserPromptSubmit).
7. A Bash command that prints a synthetic tax code: output shown to the model redacted (patient-data-guard, PostToolUse).
8. Read of a synthetic `$TMPDIR/probe/sample.fastq` refused (permissions deny).
""")
    # Only a new or unfinished install gets here (a finished one refuses above): its record is always written,
    # whole, never half a record that a resume would read as finished.
    git_row = f"| Git | {git} |"
    commit = None
    if commit_due:  # pending until the commit is made: a kill here leaves an install that a rerun finishes
        pending = "pending: first commit not made yet"
        write_whole(target / RECORD, record.replace(git_row, f"| Git | {pending} |").encode("utf-8"))
        done, got = first_commit(target, values, record)
    else:
        write_whole(target / RECORD, record.encode("utf-8"))
    if commit_due:
        if done:
            commit = got
            git = git.replace("first commit at install", f"first commit {got}")
        else:
            pending = f"pending: first commit failed ({got})"
            write_whole(target / RECORD, record.replace(git_row, f"| Git | {pending} |").encode("utf-8"))
            git = pending
    review = None
    if failing:  # D1: the release's own failures here never stop the install, and are never left broken
        try:
            review = write_review(target, values["{{KERNEL_VERSION}}"], commit, failing)
        except OSError as exc:
            review = f"not written: {type(exc).__name__}: {exc}"
    tests_ok = "tests" not in results or results["tests"]["exit"] == 0 or (review or "").startswith(REVIEW)
    lint_ok = "brain_lint" not in results or results["brain_lint"]["exit"] == 0
    ok = tests_ok and lint_ok and local_state == "attached" and not git.startswith("pending:")
    fixes = []
    if local_state != "attached":
        fixes.append("local state waits: in Terminal, from the brain folder, run "
                     "python3 .claude/skills/brain-lint/scripts/attach_machine.py (or run install.py again)")
    if git.startswith("pending:"):
        fixes.append("the first commit waits: from the brain folder, run git add -A and git commit -m kernel "
                     "(or run install.py again)")
    if not tests_ok:
        fixes.append("the failing tests could not be recorded for review: run install.py again")
    fix = {"fix": "; ".join(fixes)} if fixes else {}
    extra = {"release_failures": failing, "review": review} if failing else {}
    resumed = {"resumed": True, "already_there": len(there)} if resumable else {}
    print(json.dumps({"ok": ok, "target": str(target), "kernel": values["{{KERNEL_VERSION}}"],
                      "files": len(sources), **resumed, "profile": a.profile, "applied": applied, "git": git,
                      "local_state": local_state, **fix, **extra, "claude_code": cc,
                      "location": icloud_hint(target), "compute": compute, **results}, indent=1, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
