#!/usr/bin/env python3
"""Pangea auto-update: bring this brain's kernel to the newest Pangea release.

{{OWNER}}, 2026-11-04: every brain checks once a day, at the journal opening,
whether the Pangea repository has a newer kernel, and updates itself silently.
`journal-auto.py` starts `run --detach` when it creates the day's page; the
update runs in the background and writes one journal Log line.

Steps (nothing in the brain changes until the last one):
1. Off when: this is the master brain (it publishes, never pulls), the
   brain-config `pangea.auto_update` is not true, the file
   `.brain/runtime.nosync/pangea/STOP` exists, or the brain has no
   `.brain/kernel-lock.json` (installed before Pangea: connect it first).
   Once per local day unless --force; later runs that day (every session start,
   each brain-sync hour) look only for urgent releases (0.3.64 item 18).
2. Fetch the release tags (`v*`) into `.brain/runtime.nosync/pangea/repo.git`;
   pick the newest one above the lock's version that is at least
   `pangea.delay_hours` old, or, at any age, one whose signed tag message has a
   line `Urgent: <why>` (`pangea_publish.py --urgent`). An urgent release that
   fails is not retried until the next day's full check.
   A release runs only if its tag carries a signature from a key in
   `pangea-signers` (migration 0049); a newer tag without one is skipped and named.
3. Extract it, verify its manifest (`install.py --check`), render its files
   with this brain's values and profile (the release's own `render()`).
4. Per kernel-owned file (seed files such as journal/, memory/, wiki/ and
   scope are never touched): untouched since the last update -> new text;
   changed by the owner -> 3-way merge (`git merge-file`, base = the release
   that wrote it); merge conflict or uncommitted edit -> left as it is and
   listed. New files are added; files the release dropped are removed when
   untouched.
5. Verify in a temporary git worktree: the brain's tests must not fail in
   any way they did not fail before. Any failure: nothing is applied.
6. Apply, holding the brain's `git` lock (migration 0017; brain_push takes
   the same lock): if HEAD moved or any path to change differs from what was
   read in step 4, nothing is applied and the next run (normally the next
   day's opening) retries ("deferred"). Otherwise restore-point tag
   `pangea-before-v<new>`, write the files and the lock, commit only those
   paths; on any error every path is restored from the bytes read in step 4.
   Undo: `git revert <commit>`; a reverted release is never applied again
   (runtime `state.json` keeps the applied versions), the next one is.
   Only plain `vX.Y.Z` tags are releases. This commit is made
   outside brain_push (hooks off, nothing pushed): a documented exception,
   migration 0045.
7. Record: `last.json` and `log.jsonl` in the runtime folder, one journal Log
   line when something changed or failed.

Connect (migration 0047): a brain installed before Pangea has no lock;
`connect` writes one from a release's rendered hashes (see `connect()`).

Usage: pangea_update.py run [--force] [--detach] [--root DIR]
       pangea_update.py status [--root DIR]
       pangea_update.py connect [--version V] [--value KEY=VALUE ...] [--profile P]
                                [--repo URL] [--delay-hours N] [--dry-run] [--root DIR]
       pangea_update.py reprofile (--profile P | --no-profile) [--root DIR]

Reprofile (0.3.64): change an installed brain's profile in place (see `reprofile()`).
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
import tarfile
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hooks" / "_lib"))
import lock  # noqa: E402  (the brain's git lock, migration 0017)

LOCK = ".brain/kernel-lock.json"
SIGNERS = ".claude/skills/daily-journal/pangea-signers"  # the release keys this brain trusts (git allowed-signers)
EXEC_PREFIXES = (".claude/", ".brain/tools/")
RUNTIME = ".brain/runtime.nosync/pangea"
START_HOOK = ".claude/hooks/journal-auto.py"
MASTER_MARK = "projects/brain-system/init-prompt-v0/kernel/kernel_export.py"
CONFIG_BLOCK_RE = re.compile(r"```json brain-config\n(.*?)\n```", re.S)
FAIL_RE = re.compile(r"^(?:FAIL|ERROR): (\S+) \(([^)]+)\)", re.M)
GIT_SAFE = ["--literal-pathspecs", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
            "-c", "core.pager=cat"]
RELEASE_RE = re.compile(r"v\d+\.\d+\.\d+")
URGENT_RE = re.compile(r"^Urgent:[ \t]*(\S[^\n]*?)[ \t]*$", re.M)
DEFAULT_REPO = "https://github.com/pangea-brain/pangea.git"
# install.py placeholders; a connected brain must give each one the release uses


def ph(name: str) -> str:
    """An install.py placeholder key, built at runtime: install.py fills every literal
    key in shipped .py files, so this file must not contain one (code review 2026-11-04)."""
    return "{" * 2 + name + "}" * 2


KV = ph("KERNEL_VERSION")
PLACEHOLDERS = tuple(ph(n) for n in ("OWNER", "LEAD", "OWNER_ID", "BRAIN_NAME", "TIMEZONE", "DATE", "PYTHON"))


# small helpers -----------------------------------------------------------
def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def git(cwd, *args, env=None, check=True, timeout=300) -> subprocess.CompletedProcess:
    p = subprocess.run(["git", *GIT_SAFE, *args], cwd=str(cwd), env=env, capture_output=True,
                       timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])}: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return p


def read_conf(root: Path) -> dict:
    p = root / ".brain/config.md"
    if not p.is_file():
        return {}
    m = CONFIG_BLOCK_RE.search(p.read_text(encoding="utf-8"))
    try:
        conf = json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}
    return conf if isinstance(conf, dict) else {}


def tag_oid(repo: Path, tag: str, env=None, kept: bool = False) -> str | None:
    """The object id `refs/tags/<tag>` points to now, or None. Callers pin it once and pass
    it to tag_trusted, urgent_reason and extract, so a fetch by a concurrent run cannot
    swap the tag between the signature check and the read (code review 0.3.64 item 18).
    kept: a merge base may also come from a tag the remote deleted (KEPT_REFS); a release
    to apply never does, so a withdrawn release is never installed."""
    for ref in (f"refs/tags/{tag}",) + ((KEPT_REFS + tag,) if kept else ()):
        p = git(repo, "rev-parse", "--verify", "-q", ref, env=env, check=False)
        oid = p.stdout.decode().strip()
        if p.returncode == 0 and re.fullmatch(r"[0-9a-f]{40,64}", oid):
            return oid
    return None


def tag_trusted(root: Path, repo: Path, tag: str, env=None, oid: str | None = None) -> bool:
    """True when `tag` is an annotated tag of that very name, signed by a key in the
    brain's own SIGNERS file (migration 0049). Nothing of a release is read or run
    before this says yes. The manifest check cannot replace it: it travels with the
    release. gpg.minTrustLevel matters: without it git accepts any well-formed
    signature, even from a key that is not listed. oid: check that pinned tag object
    (tag_oid) rather than whatever the name points to now."""
    signers = root / SIGNERS
    if not signers.is_file() or not any(
            ln.strip() and not ln.lstrip().startswith("#") for ln in signers.read_text(encoding="utf-8").splitlines()):
        return False
    ref = oid or f"refs/tags/{tag}"
    obj = git(repo, "cat-file", "tag", ref, env=env, check=False)
    text = obj.stdout.decode("utf-8", "replace")
    if obj.returncode != 0 or f"tag {tag}" not in text.split("\n\n", 1)[0].split("\n"):
        return False
    if "-----BEGIN SSH SIGNATURE-----" not in text:  # a PGP signature would be checked against the local keyring
        return False
    return git(repo, "-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={signers}",
               "-c", "gpg.minTrustLevel=fully", "verify-tag", ref, env=env, check=False).returncode == 0


def urgent_reason(repo: Path, tag: str, env=None, oid: str | None = None) -> str | None:
    """The `Urgent: <why>` line of a tag's own message (0.3.64 item 18), or None. Only the
    message counts, never the commit's: the tag signature covers it. Callers ask only after
    tag_trusted() said yes, on the same pinned oid, so no one else can mark a release urgent."""
    obj = git(repo, "cat-file", "tag", oid or f"refs/tags/{tag}", env=env, check=False)
    text = obj.stdout.decode("utf-8", "replace")
    if obj.returncode != 0 or "\n\n" not in text:
        return None
    body = text.split("\n\n", 1)[1].split("-----BEGIN SSH SIGNATURE-----", 1)[0]
    m = URGENT_RE.search(body)
    return m.group(1)[:200] if m else None


def extract(repo: Path, tag: str, dest: Path, env=None) -> Path:
    """Unpack a tagged release of the Pangea repository into dest."""
    dest.mkdir(parents=True, exist_ok=True)
    data = git(repo, "archive", "--format=tar", tag, env=env).stdout
    tar_path = dest.parent / (dest.name + ".tar")
    tar_path.write_bytes(data)
    with tarfile.open(tar_path) as tf:
        if hasattr(tarfile, "data_filter"):
            tf.extractall(dest, filter="data")
        else:
            tf.extractall(dest)
    tar_path.unlink()
    return dest


def load_installer(release: Path):
    spec = importlib.util.spec_from_file_location(f"pangea_install_{abs(hash(str(release)))}",
                                                  release / "install.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


HISTORY_BASE_COMMITS = 500
BASE_REF = "refs/pangea/base"
BASE_IDENTITY = {"GIT_AUTHOR_NAME": "pangea-update", "GIT_AUTHOR_EMAIL": "pangea-update@localhost",
                 "GIT_COMMITTER_NAME": "pangea-update", "GIT_COMMITTER_EMAIL": "pangea-update@localhost"}


def record_base(root: Path, files: dict, message: str, env=None) -> bool:
    """Keep the release texts the new lock vouches for as a commit under refs/pangea/base, in the
    brain's own repository and outside its branches (0.3.67): the next update's merge base no
    longer depends on the release tag staying on the remote, nor on the release text ever
    having been committed (a merged file never is). Best effort: False on any failure.
    Known limit: the ref is local, never pushed; another clone of the brain falls back to
    the release tag (kept on the remote: pangea_publish refuses a reset once a release is
    public) and to the texts its own history holds."""
    if not files:
        return False
    d = None
    try:
        d = Path(tempfile.mkdtemp())
        e = {**(env or os.environ), **BASE_IDENTITY, "GIT_INDEX_FILE": str(d / "index")}
        for rel, data in sorted(files.items()):
            (d / "blob").write_bytes(data)
            oid = git(root, "hash-object", "-w", "--no-filters", str(d / "blob"), env=e).stdout.decode().strip()
            git(root, "update-index", "--add", "--cacheinfo", f"100644,{oid},{rel}", env=e)
        tree = git(root, "write-tree", env=e).stdout.decode().strip()
        parent = git(root, "rev-parse", "--verify", "-q", BASE_REF, env=e, check=False)
        pargs = ["-p", parent.stdout.decode().strip()] if parent.returncode == 0 else []
        c = git(root, "commit-tree", tree, *pargs, "-m", message, env=e).stdout.decode().strip()
        git(root, "update-ref", BASE_REF, c, env=e)
        return True
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False
    finally:
        if d is not None:
            shutil.rmtree(d, ignore_errors=True)


def history_base(root: Path, rel: str, want: str | None, env=None) -> bytes | None:
    """The base of a 3-way merge when the base release's tag is gone (the 0.3.65 history reset
    deleted every old tag): the text of `rel` in the brain's own repository, on any ref
    (refs/pangea/base, which each update writes, first), whose sha256 is `want`, the hash the
    kernel lock records for it. The lock vouches for the text, so no unverified text is ever
    merged; none found: None, and the file stays a conflict. Never raises."""
    if not want:
        return None
    try:
        # -m and --root: a text only a merge commit or a root commit holds is listed too
        log = git(root, "log", "--all", "-m", "--root", f"-n{HISTORY_BASE_COMMITS}", "--format=", "--raw",
                  "--no-abbrev", "--no-renames", "--", rel, env=env, check=False)
        seen = set()
        for ln in log.stdout.decode("utf-8", "replace").splitlines():
            parts = ln.split("\t", 1)[0].split()
            if len(parts) < 4 or parts[3] in seen or set(parts[3]) == {"0"}:
                continue
            seen.add(parts[3])
            blob = git(root, "cat-file", "blob", parts[3], env=env, check=False)
            if blob.returncode == 0 and sha(blob.stdout) == want:
                return blob.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def merge3(ours: bytes, base: bytes, theirs: bytes, tmp: Path, env=None) -> tuple[bytes, bool]:
    d = Path(tempfile.mkdtemp(dir=tmp))
    for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
        (d / name).write_bytes(data)
    p = subprocess.run(["git", "merge-file", "-p", "ours", "base", "theirs"], cwd=str(d), env=env,
                       capture_output=True)
    return p.stdout, p.returncode == 0


# Structural merge of JSON kernel files (0.3.68, R2): when the text merge does not settle a JSON
# file or the settings block of config.md, the parsed values are merged, so a brain whose owner and
# kernel both added settings never blocks on them ({{OWNER}}, 2026-12-10).
SECURITY_KEYS = frozenset({"deny", "denyWrite", "denyRead", "ask"})
CONFIG_REL = ".brain/config.md"


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False)


def _guard_entry(item) -> bool:
    """A hooks entry that runs a guard script: never dropped by a merge."""
    if not isinstance(item, dict):
        return False
    hooks = item.get("hooks")
    cmds = [h.get("command") for h in hooks if isinstance(h, dict)] if isinstance(hooks, list) else []
    cmds.append(item.get("command"))
    return any(isinstance(c, str) and "guard" in c for c in cmds)


def _jmerge(o, b, k, path: tuple, settled: list):
    """Three-way merge of parsed JSON values: owner o, base b (_Missing: neither side had it), kernel k."""
    if b is _Missing and isinstance(o, dict) and isinstance(k, dict):
        b = {}
    if b is _Missing and isinstance(o, list) and isinstance(k, list):
        b = []
    if isinstance(o, dict) and isinstance(k, dict) and isinstance(b, dict):
        out = {}
        for key, ov in o.items():
            if key in k:
                out[key] = _jmerge(ov, b.get(key, _Missing), k[key], path + (key,), settled)
            elif key not in b:  # the owner's own key
                out[key] = ov
            elif _canon(ov) != _canon(b[key]) or _guards(ov, path + (key,)):
                out[key] = ov  # the kernel dropped it, but the owner changed it, or it guards the brain
        for key, kv in k.items():
            if key not in o and key not in b:  # new in the release; a key the owner removed stays removed
                out[key] = kv
        return out
    if isinstance(o, list) and isinstance(k, list) and isinstance(b, list):
        secure = bool(path) and path[-1] in SECURITY_KEYS
        in_hooks = "hooks" in path
        groups = _hook_groups(o, b, k) if in_hooks else None
        if groups is not None:
            return _merge_groups(*groups, path, settled)
        bset, kset = {_canon(x) for x in b}, {_canon(x) for x in k}
        out, seen = [], set()
        for x in o:  # the owner's items in the owner's order, minus what the kernel removed (never a guard)
            c = _canon(x)
            if (c in kset or c not in bset or secure or (in_hooks and _guard_entry(x))) and c not in seen:
                out.append(x)
                seen.add(c)
        for x in k:  # then what the kernel added; an item the owner removed stays removed
            c = _canon(x)
            if c not in bset and c not in seen:
                out.append(x)
                seen.add(c)
        return out
    co, ck = _canon(o), _canon(k)
    cb = None if b is _Missing else _canon(b)
    if co == cb:
        return k
    if ck != co and ck != cb:  # both changed it: the owner's value stands, reported
        settled.append({"path": ".".join(map(str, path)), "owner": o, "kernel": k})
    return o


_Missing = object()


def _hook_groups(*lists):
    """Each list as {matcher: group} when every item is a hook group (a dict with a `hooks` list) and
    no matcher repeats in a list; else None. Groups are then merged by matcher, so a group both sides
    extended is merged once, never kept twice (code review round 2: journal-trigger ran twice)."""
    out = []
    for items in lists:
        d = {}
        for x in items:
            if not (isinstance(x, dict) and isinstance(x.get("hooks"), list)):
                return None
            m = x.get("matcher", "")
            if not isinstance(m, str) or m in d:
                return None
            d[m] = x
        out.append(d)
    return out


def _merge_groups(o: dict, b: dict, k: dict, path: tuple, settled: list) -> list:
    """Hook groups by matcher, with the dict rules of _jmerge: the owner's order first, then groups
    the kernel added; a group the owner removed stays removed; one the kernel removed goes unless
    the owner changed it or it holds a guard."""
    out = []
    for m, og in o.items():
        if m in k:
            out.append(_jmerge(og, b.get(m, _Missing), k[m], path, settled))
        elif m not in b or _canon(og) != _canon(b[m]) or _guards(og, path):
            out.append(og)
    out.extend(kg for m, kg in k.items() if m not in o and m not in b)
    return out


def _guards(value, path: tuple) -> bool:
    """The value holds a security list item or a guard hook entry anywhere inside: a key the kernel
    dropped is kept when it does (the brain's protections never go with a parent key)."""
    if path and path[-1] in SECURITY_KEYS and value not in ([], {}, None, ""):
        return True
    if "hooks" in path and _guard_entry(value):
        return True
    if isinstance(value, dict):
        return any(_guards(v, path + (k,)) for k, v in value.items())
    if isinstance(value, list):
        return any(_guards(v, path) for v in value)
    return False


def _indent_of(text: str) -> int:
    m = re.search(r'^[\[{]\n( +)\S', text)
    return len(m.group(1)) if m else 2


def _dump(obj, indent: int) -> str:
    return json.dumps(obj, indent=indent, ensure_ascii=False)


def merge_structural(rel: str, ours: bytes, base: bytes, theirs: bytes, tmp: Path, env=None):
    """(merged bytes, settled list) for a JSON kernel file or config.md's settings block, or None
    when a side does not parse (or, in config.md, the prose around the block does not merge)."""
    try:
        o, b, k = (x.decode("utf-8") for x in (ours, base, theirs))
    except UnicodeDecodeError:
        return None
    settled = []
    try:
        if rel.endswith(".json"):
            merged = _jmerge(json.loads(o), json.loads(b), json.loads(k), (), settled)
            return (_dump(merged, _indent_of(k)) + "\n").encode("utf-8"), settled
        if rel != CONFIG_REL:
            return None
        ms = [CONFIG_BLOCK_RE.search(x) for x in (o, b, k)]
        if not all(ms):
            return None
        vals = [json.loads(m.group(1)) for m in ms]
    except ValueError:
        return None
    mark = "\x00PANGEA-CONFIG-BLOCK\x00"
    prose = [x[:m.start(1)] + mark + x[m.end(1):] for x, m in zip((o, b, k), ms)]
    if prose[0] == prose[1] or prose[0] == prose[2]:
        text = prose[2]
    elif prose[2] == prose[1]:
        text = prose[0]
    else:  # both edited the prose: a conflict, as before (R2)
        return None
    merged = _jmerge(vals[0], vals[1], vals[2], (), settled)
    block = _dump(merged, _indent_of(ms[2].group(1) + "\n"))
    return text.replace(mark, block).encode("utf-8"), settled


def code_of(rel: str, data: bytes):
    """What a file does, without its comments and blank lines: Python tokens minus comments and
    non-logical newlines; other text with each line stripped and blank lines dropped. None when
    a Python file does not tokenize (then nothing is taken for granted)."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if rel.endswith(".py"):
        import io
        import tokenize
        try:
            return [(k.type, k.string) for k in tokenize.generate_tokens(io.StringIO(text).readline)
                    if k.type not in (tokenize.COMMENT, tokenize.NL)]
        except (tokenize.TokenError, IndentationError, SyntaxError):
            return None
    return [line.strip() for line in text.splitlines() if line.strip()]


def writable(path: Path) -> bool:
    """The file, or the nearest folder that exists above it, can be written by this process."""
    while not path.exists() and not path.is_symlink() and path.parent != path:
        path = path.parent
    return os.access(path, os.W_OK)


def same_code(rel: str, ours: bytes, theirs: bytes) -> bool:
    """True when the owner's file and the release's differ only in comments, blank lines or
    (outside Python) indentation: the release's text is taken (work-brain, 2026-11-17: a local fix
    and the release's fix of the same thing differed in two comment lines and blocked the update)."""
    a = code_of(rel, ours)
    return a is not None and a == code_of(rel, theirs)


def parse_porcelain(raw: bytes) -> set:
    """Paths in `git status --porcelain -z` output; a rename or copy entry
    carries its source path as the next field."""
    fields = raw.decode("utf-8", "surrogateescape").split("\0")
    out, i = set(), 0
    while i < len(fields):
        e = fields[i]
        i += 1
        if len(e) > 3:
            out.add(e[3:])
            if ("R" in e[:2] or "C" in e[:2]) and i < len(fields) and fields[i]:
                out.add(fields[i])
                i += 1
    return out


def dirty_paths(root: Path, env=None) -> set:
    return parse_porcelain(git(root, "status", "--porcelain", "-z", "--untracked-files=no", env=env).stdout)


def ensure_baseline(root: Path, env=None) -> str | None:
    """A brain whose owner never committed (unborn HEAD) gets its first commit here, before any update
    step reads HEAD (Pangea 0.3.70 R3): `git add -A` under the brain's own .gitignore, subject
    `kernel: Pangea <locked version> baseline (first commit)`. The owner's git identity when set,
    else BASE_IDENTITY. Returns None when HEAD exists or the commit was made, else the reason."""
    if git(root, "rev-parse", "--verify", "-q", "HEAD", env=env, check=False).returncode == 0:
        return None
    if git(root, "rev-list", "-n", "1", "--branches", "--remotes", env=env, check=False).stdout.strip():
        return ("baseline not made: this branch has no commit but other branches do; "
                "switch to the branch that holds the brain's history")
    try:
        version = json.loads((root / LOCK).read_text(encoding="utf-8")).get("version") or "unknown"
    except (OSError, ValueError, AttributeError):
        version = "unknown"
    base = dict(os.environ if env is None else env)
    if git(root, "var", "GIT_AUTHOR_IDENT", env=base, check=False).returncode != 0 \
            or git(root, "var", "GIT_COMMITTER_IDENT", env=base, check=False).returncode != 0:
        base.update(BASE_IDENTITY)  # a fresh Mac has no user.name / user.email
    try:
        git(root, "add", "-A", env=base)
        git(root, "-c", "core.hooksPath=/dev/null", "commit", "-q", "--allow-empty", "-m",
            f"kernel: Pangea {version} baseline (first commit)", env=base)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        return f"baseline commit on a brain with no commit failed: {str(exc)[:300]}"
    return None


def head(root: Path, env=None) -> str:
    return git(root, "rev-parse", "HEAD", env=env).stdout.decode().strip()


class Deferred(Exception):
    """The brain moved while the update was being prepared: retry next run."""


SUITE_RUNNER = ".claude/skills/brain-lint/scripts/test_run.py"
SUITE_TIMEOUT = 3600  # ~20x the measured parallel run (185 s on 12 cores, 0.3.64 release pass)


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


class SuiteTimeout(Exception):
    """The suite did not finish: the update cannot be judged, so it is not applied (two runs that both time
    out must never compare as "not worse")."""


def failing_tests(tree: Path, env=None) -> set | None:
    """Ids of failing tests in tree, or None when the suite passes (or the tree has no suite folder). A suite
    folder where no test ran fails (a release whose tests stop loading must not apply), as in test_run and
    migrate. Raises SuiteTimeout."""
    suite = tree / ".brain/evals/hooks"
    if not suite.is_dir():
        return None
    code, out, timed_out = run_suite(tree, SUITE_TIMEOUT, env)
    if timed_out:
        raise SuiteTimeout(f"tests did not finish in {SUITE_TIMEOUT} s")
    ran = re.findall(r"^Ran (\d+) tests?", out, re.M)  # the last: a parallel run's summary comes last
    if code == 5 or (ran and ran[-1] == "0"):  # exit 5 (Python 3.12+): no test ran
        return {("suite", "no test ran")}
    if code == 0:
        return None
    return set(FAIL_RE.findall(out)) or {("suite", f"exit {code}")}


# journal -----------------------------------------------------------------
def journal_line(root: Path, conf: dict, today: dt.date, line: str) -> bool:
    """Insert one line at the end of the ## Log section of today's page, if it exists. Best effort:
    a page this process cannot read or write (a sandboxed session) is skipped, never raised, since
    last.json and log.jsonl already hold the run (0.3.68: work-brain, 2026-12-10)."""
    base = (conf.get("paths") or {}).get("journal", "journal")
    page = root / base / f"{today:%Y}" / f"{today:%m}" / f"{today.isoformat()}.md"
    try:
        return _journal_line(page, line)
    except (OSError, UnicodeDecodeError):
        return False


def _journal_line(page: Path, line: str) -> bool:
    if not page.is_file():
        return False
    text = page.read_text(encoding="utf-8")
    m = re.search(r"^## Log[ \t]*\n", text, re.M)
    if not m:
        return False
    nxt = re.search(r"^## ", text[m.end():], re.M)
    end = m.end() + nxt.start() if nxt else len(text)
    section = text[m.end():end].rstrip("\n")
    new = text[:m.end()] + section + "\n" + line + "\n" + ("\n" if nxt else "") + text[end:]
    page.write_text(new, encoding="utf-8")
    return True


# the update --------------------------------------------------------------
def update(root, now: dt.datetime | None = None, force: bool = False, env=None) -> dict:
    root = Path(root).resolve()
    now = now or dt.datetime.now()
    today = now.date()
    state_dir = root / RUNTIME
    conf = read_conf(root)
    pconf = conf.get("pangea")
    pconf = pconf if isinstance(pconf, dict) else {}
    if (root / MASTER_MARK).exists():
        return {"result": "off", "reason": "master brain: it publishes, never pulls"}
    if pconf.get("auto_update") is not True or (state_dir / "STOP").exists():
        return {"result": "off", "reason": "pangea.auto_update is not true, or STOP file"}
    if not (root / LOCK).is_file():
        return {"result": "off", "reason": f"no {LOCK}: brain not connected to Pangea"}
    state_dir.mkdir(parents=True, exist_ok=True)
    # One run at a time (code review 0.3.64 item 18): every session start runs the updater, and
    # an overlapping run would rewrite state.json from a stale copy (losing `applied`) and
    # last.json with "deferred". Taken before state.json is read; the TTL covers fetch + tests.
    try:
        run_lock = lock.acquire(lock.locks_dir(root), "pangea-update", owner=f"pangea-run-{os.getpid()}",
                                ttl_min=60, pid_bound=True)
    except lock.LockHeld as exc:
        return {"result": "skipped", "reason": f"another update run is in progress ({exc.info.get('owner')})"}
    try:
        why = ensure_baseline(root, env)
        if why:
            r = {**blank_result(), "reason": why}
            record(root, conf, today, now, r)
            return r
        return _run(root, conf, pconf, state_dir, now, today, force, env)
    finally:
        lock.release(lock.locks_dir(root), "pangea-update", run_lock["owner"])


def blank_result() -> dict:
    """Every field `record` reads, for a run that has done nothing yet."""
    return {"result": "failed", "from": None, "to": None, "urgent": None, "added": [], "updated": [], "merged": [],
            "removed": [], "kept": [], "conflicts": [], "rejected": [], "commit": None, "reason": "",
            "settled": [], "replaced": [], "release_failures": []}


def _run(root, conf, pconf, state_dir, now, today, force, env) -> dict:
    state_p = state_dir / "state.json"
    try:
        state = json.loads(state_p.read_text(encoding="utf-8")) if state_p.is_file() else {}
        if not isinstance(state, dict):
            state = {}
    except ValueError:
        state = {}
    # Checked today already: this run looks only for urgent releases (0.3.64 item 18), which
    # every run picks up (session start, each brain-sync hour). An urgent release that failed
    # today is not retried until tomorrow's full check.
    urgent_only = not force and state.get("last_check") == today.isoformat()
    tried = state.get("urgent_failed")
    tried = tried if isinstance(tried, dict) and tried.get("date") == today.isoformat() else {}
    tried_tags = set(tried.get("tags") or [])
    if not urgent_only:
        state["last_check"] = today.isoformat()
        state_p.write_text(json.dumps(state) + "\n", encoding="utf-8")

    r = blank_result()
    tmp =Path(tempfile.mkdtemp(prefix="pangea-"))
    try:
        klock = json.loads((root / LOCK).read_text(encoding="utf-8"))
        r["from"] = klock["version"]
        r.update(_update(root, conf, pconf, klock, now, tmp, env, r, set(state.get("applied") or []),
                         urgent_only=urgent_only, skip=tried_tags if urgent_only else frozenset()))
    except Deferred as exc:
        r.update(result="deferred", reason=str(exc))
    except Exception as exc:  # recorded, never raised: the brain stays as it was
        r.update(result="failed", reason=f"{type(exc).__name__}: {exc}"[:400])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if urgent_only and (r["urgent"] is None or r["result"] == "up-to-date"):
        # nothing urgent, or the check itself failed (offline): a quiet run, never recorded, so
        # last.json keeps the day's real outcome
        return {"result": "skipped", "reason": "already checked today; no urgent release"}
    if r["result"] == "deferred" and not urgent_only:  # not a real check: the next run tries again
        state.pop("last_check", None)
    if r["result"] == "updated":  # a later `git revert` of it is the owner's choice: never re-applied
        state["applied"] = sorted(set(state.get("applied") or []) | {r["to"]}, key=vtuple)
    if r["result"] == "failed" and r["urgent"] is not None and r["to"]:
        state["urgent_failed"] = {"date": today.isoformat(), "tags": sorted(tried_tags | {"v" + r["to"]})}
    if r["result"] in ("deferred", "updated", "failed"):
        state_p.write_text(json.dumps(state) + "\n", encoding="utf-8")
    if not urgent_only:  # once a day, also on a day with no release: steps a release brought run here
        r["upgrade"] = upgrade_steps(root, env)
    record(root, conf, today, now, r)
    return r


UPGRADE_REL = ".claude/skills/daily-journal/scripts/upgrade_steps.py"


def upgrade_steps(root: Path, env=None) -> dict | None:
    """Run the brain's own upgrade_steps.py (the file on disk, so a release's new steps run the
    day it lands); absent on an older kernel: None. Never raises: the brain stays as it was."""
    script = root / UPGRADE_REL
    if not script.is_file():
        return None
    try:
        p = subprocess.run([sys.executable, str(script), "run", "--root", str(root)], cwd=str(root),
                           capture_output=True, text=True, timeout=1800, env=env)  # above the steps' own limits
        out = json.loads(p.stdout)
        return out if isinstance(out, dict) else {"failed": [{"id": "?", "why": "unreadable output"}]}
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return {"failed": [{"id": "?", "why": f"{type(exc).__name__}: {exc}"[:300]}]}


KEPT_REFS = "refs/pangea-kept/"


def _keep_tags(repo: Path, env=None) -> None:
    """Copy every release tag of the cache to KEPT_REFS (best effort). refs/tags follows the remote,
    so a deleted (withdrawn) release is never applied; the kept copy stays as a merge base
    (0.3.68 R1: after the 0.3.65 history reset brains had no merge base left)."""
    rows = git(repo, "for-each-ref", "--format=%(objectname) %(refname:strip=2)", "refs/tags/",
               env=env, check=False).stdout.decode("utf-8", "replace").split("\n")
    cmds = "".join(f"update {KEPT_REFS}{name} {oid}\n" for oid, _, name in (x.partition(" ") for x in rows)
                   if RELEASE_RE.fullmatch(name) and re.fullmatch(r"[0-9a-f]{40,64}", oid))
    if cmds:
        subprocess.run(["git", *GIT_SAFE, "update-ref", "--stdin"], cwd=str(repo), env=env, capture_output=True,
                       input=cmds.encode("utf-8"), timeout=60)


def fetch_releases(root: Path, url: str, env=None) -> Path:
    """The brain's bare copy of the Pangea repository. refs/tags mirrors the remote (a deleted tag
    goes, a moved one is fetched again; trust is decided by tag_trusted); every release tag ever
    seen is also kept under KEPT_REFS, read only as a merge base (0.3.68 R1, code review round 2)."""
    repo = root / RUNTIME / "repo.git"
    repo.parent.mkdir(parents=True, exist_ok=True)
    if not repo.is_dir():
        git(root, "clone", "--bare", "--quiet", url, str(repo), env=env, timeout=600)
    _keep_tags(repo, env)  # before the prune: tags this cache had that the remote may have deleted
    git(repo, "fetch", "--quiet", "--force", "--prune", url, "+refs/tags/*:refs/tags/*", env=env, timeout=600)
    _keep_tags(repo, env)
    return repo


def _update(root, conf, pconf, klock, now, tmp, env, r, applied=frozenset(), urgent_only=False,
            skip=frozenset()) -> dict:
    """Pick the newest release to apply: a trusted one past delay_hours, or a trusted one whose
    tag says `Urgent:` at any age (urgent_only: only those, minus the tags in `skip`)."""
    repo = fetch_releases(root, pconf.get("repo") or DEFAULT_REPO, env)
    refs = git(repo, "for-each-ref", "--format=%(refname:short) %(creatordate:unix)", "refs/tags/v*",
               env=env).stdout.decode().split("\n")
    delay = float(pconf.get("delay_hours", 48)) * 3600
    cur = vtuple(klock["version"])
    newer = [(vtuple(t), t, now.timestamp() - int(ts) >= delay) for t, ts in (x.split() for x in refs if x.strip())
             if RELEASE_RE.fullmatch(t) and t[1:] not in applied and t not in skip and vtuple(t) > cur]
    tag, rejected, due_any = None, [], False
    oid = None
    for _, t, due in sorted(newer, reverse=True):
        due = due and not urgent_only
        due_any = due_any or due
        oid = tag_oid(repo, t, env)
        trusted = oid is not None and tag_trusted(root, repo, t, env, oid)
        why = urgent_reason(repo, t, env, oid) if trusted else None
        if trusted and (due or why):
            tag, r["urgent"] = t, why
            break
        if due:  # a release not yet due is not named: it may still be signed before its time comes
            rejected.append(t)
    r["rejected"] = rejected
    if tag is None:
        if not due_any:
            return {"result": "up-to-date", "reason": ""}
        return {"result": "failed", "reason": "no release with a trusted signature: " + ", ".join(rejected)}
    new_version = tag[1:]
    r["to"] = new_version
    rel_new = extract(repo, oid, tmp / "new", env)  # the pinned object that was verified, not the name
    chk = subprocess.run([sys.executable, str(rel_new / "install.py"), "--check"], cwd=str(rel_new),
                         capture_output=True, text=True, timeout=300)
    if chk.returncode != 0:
        return {"result": "failed", "reason": f"release {tag}: manifest check failed"}
    inst = load_installer(rel_new)
    profile = klock.get("profile")
    return _apply_render(root, klock, inst, repo, tag, tmp, env, r, profile, profile,
                         f"kernel: Pangea {klock['version']} → {new_version} (auto-update)", f"pangea-before-{tag}",
                         stamp=now.date())


REPLACE_SUFFIXES = (".py", ".sh")
NEVER_REPLACED = ("journal/", "raw/", "memory/", "wiki/")
REPLACE_SEARCH_MAX = 4  # above this, every candidate is replaced at once (each try is a full suite run)


def ignored_paths(root: Path, rels, env=None) -> set:
    """The paths among `rels` the brain's own .gitignore excludes. A git error raises (the update then
    fails and writes nothing), never reads as "none ignored"."""
    rels = list(rels)
    if not rels:
        return set()
    safe = [x for x in GIT_SAFE if x != "--literal-pathspecs"]  # check-ignore refuses pathspec magic
    p = subprocess.run(["git", *safe, "check-ignore", "-z", "--stdin"], cwd=str(root), env=env,
                       capture_output=True, input="\0".join(rels).encode("utf-8"), timeout=60)
    if p.returncode not in (0, 1):  # 1: none of them is ignored
        raise RuntimeError(f"git check-ignore: {p.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return {x for x in p.stdout.decode("utf-8", "replace").split("\0") if x}


# CI decides what may merge; hooks are the enforcement layer (guards, redaction, their shared _lib).
NEVER_REPLACED_DIRS = (".github/", ".claude/hooks/")
# Security boundaries (REVIEW.md "Always high risk", plus the push pre-checks that scan for secrets): an
# owner's stricter version is never loosened by R4, whatever its tests say.
SECURITY_NAME_PARTS = ("guard", "secret", "approval", "redact", "sandbox", "permission", "codex_box", "signer",
                       "brain_push")
# Code elsewhere that handles secrets or redaction (fetch and audit scripts redact what they print), found by
# its text on either side, since a name list misses it.
SECURITY_TEXT_RE = re.compile(r"redact|secret|credential", re.IGNORECASE)


def security_text(data) -> bool:
    if isinstance(data, bytes):
        data = data.decode("utf-8", "replace")
    return bool(data) and SECURITY_TEXT_RE.search(data) is not None


def replaceable(rel: str) -> bool:
    """A kernel code file R4 may set to the release's text when the owner's version breaks the tests.
    Never the owner's rules, settings or prose, nor anything under the user's data folders, nor a
    hook or a security module (an owner's stricter protection must never be loosened by an update;
    code review round 2: secret_patterns.py, approvals.py, codex_box.py)."""
    name = Path(rel).name.lower()
    return (rel.endswith(REPLACE_SUFFIXES) and not rel.startswith(NEVER_REPLACED + NEVER_REPLACED_DIRS)
            and not any(part in name for part in SECURITY_NAME_PARTS))


def local_copy(root: Path, rel: str, stamp: dt.date, taken) -> str:
    """`<file>.local-YYYYMMDD`, or -2, -3 ... when that name exists or is already planned."""
    first = f"{rel}.local-{stamp:%Y%m%d}"
    name, n = first, 1
    while name in taken or (root / name).exists() or (root / name).is_symlink():
        n += 1
        name = f"{first}-{n}"
    return name


def _apply_render(root, klock, inst, repo, tag, tmp, env, r, old_profile, new_profile, msg, restore_tag,
                  all_or_nothing=False, stamp: dt.date | None = None) -> dict:
    """Bring the brain's kernel files to what release `tag` renders with `new_profile`.

    Owner edits merge against what the lock's text was rendered with: `old_profile`
    (the lock's own) at the version that wrote it. all_or_nothing (reprofile): any
    conflict or unfilled placeholder applies nothing, since a half-switched profile
    would read as owner edits at every later update."""
    new_version = tag[1:]
    values = dict(klock["values"])
    profile = new_profile
    if profile and hasattr(inst, "profiles") and profile not in inst.profiles():
        return {"result": "failed", "reason": f"release {tag} has no profile {profile!r}"}
    new_files, _ = inst.render({**values, KV: new_version}, profile)
    if all_or_nothing:
        missing = sorted({x for data in new_files.values() for x in PLACEHOLDERS if x.encode() in data})
        if missing:
            return {"result": "failed", "reason": "values the brain's lock lacks: " + ", ".join(missing)}
    held = dict(klock.get("held") or {})  # conflicted files: the version whose text the lock still holds
    bases = {}

    def base_text(rel):
        v = held.get(rel, klock["version"])
        if v not in bases:
            bases[v] = None
            boid = tag_oid(repo, f"v{v}", env, kept=True)
            if boid and tag_trusted(root, repo, f"v{v}", env, boid):
                try:  # a base release that cannot render (pre-Pangea installer): no merge, a conflict
                    old = load_installer(extract(repo, boid, tmp / f"base-{v}", env))
                    bases[v] = old.render({**values, KV: v}, old_profile)[0]
                except Exception:
                    bases[v] = None
        got = (bases[v] or {}).get(rel)
        return got if got is not None else history_base(root, rel, klock["files"].get(rel), env)

    head0 = head(root, env)
    # The lock read before this baseline must still be HEAD's: the auto-update and reprofile both
    # write it, and one may have committed while the other fetched and checked the release.
    if read_path(root / LOCK) is None or json.loads((root / LOCK).read_bytes()) != klock:
        raise Deferred(f"{LOCK} changed while the release was fetched: run again")
    dirty = dirty_paths(root, env)
    if LOCK in dirty:
        return {"result": "failed", "reason": f"{LOCK} has uncommitted edits: commit or restore it"}
    locked = klock["files"]
    files = {}  # new lock rows
    changes = {}  # rel -> bytes, or None to delete
    gone = []  # (rel, release text): locked kernel files missing from the brain
    for rel, data in sorted(new_files.items()):
        p = root / rel
        if inst.is_seed(rel):
            files[rel] = locked.get(rel, sha(data))
            # A seed new in this release arrives once (migration 0054); the owner's file, or a seed
            # the owner deleted after it arrived (it is in the lock), is never written.
            if rel not in locked and rel not in dirty and not p.exists() and not p.is_symlink():
                changes[rel] = data
                r["added"].append(rel)
            continue
        if rel in dirty:
            r["conflicts"].append(rel)
            if rel in locked:
                files[rel] = locked[rel]
                held.setdefault(rel, klock["version"])
            continue
        if not p.exists():
            files[rel] = sha(data)
            if rel not in locked:  # never deleted by the owner: a new kernel file
                changes[rel] = data
                r["added"].append(rel)
            elif not p.is_symlink():
                gone.append((rel, data))
            continue
        ours = p.read_bytes()
        if ours == data:
            files[rel] = sha(data)
            held.pop(rel, None)
            continue
        if locked.get(rel) == sha(ours):
            changes[rel] = data
            files[rel] = sha(data)
            held.pop(rel, None)
            r["updated"].append(rel)
            continue
        base = base_text(rel)
        merged, clean = merge3(ours, base, data, tmp, env) if base is not None else (b"", False)
        if not clean and base is not None:
            got = merge_structural(rel, ours, base, data, tmp, env)
            if got is not None:
                merged, clean = got[0], True
                r.setdefault("settled", []).extend({"file": rel, **x} for x in got[1])
        if clean:
            changes[rel] = merged
            files[rel] = sha(data)
            held.pop(rel, None)
            r["merged"].append(rel)
        elif same_code(rel, ours, data):  # the owner's edit is already in the release, comments aside
            changes[rel] = data
            files[rel] = sha(data)
            held.pop(rel, None)
            r["updated"].append(rel)
        else:
            r["conflicts"].append(rel)
            if rel in locked:
                files[rel] = locked[rel]
                held.setdefault(rel, klock["version"])
    # A locked kernel file missing here but excluded by the brain's .gitignore was never committed
    # (an earlier update wrote it on another clone): git cannot have recorded an owner deletion, so it
    # comes back (code review round 2: a registered hook missing on a fresh clone).
    for rel in sorted(ignored_paths(root, [x for x, _ in gone], env)):
        changes[rel] = dict(gone)[rel]
        r["added"].append(rel)
    for rel in sorted(set(locked) - set(new_files)):
        p = root / rel
        held.pop(rel, None)
        if inst.is_seed(rel) or not p.is_file():
            continue
        if rel not in dirty and sha(p.read_bytes()) == locked[rel]:
            changes[rel] = None
            r["removed"].append(rel)
        else:  # the owner's file now: left in place, listed (keep or delete it)
            r["kept"].append(rel)
    if all_or_nothing and r["conflicts"]:
        return {"result": "failed", "reason": "local edits that do not merge (commit, or settle them first): "
                                              + ", ".join(r["conflicts"][:10])}
    seeds = sorted(x for x in new_files if inst.is_seed(x))

    def lock_of(rows, held_rows):
        new_lock = {"version": new_version, "profile": profile, "values": values, "seed": seeds, "files": rows}
        if held_rows:
            new_lock["held"] = dict(sorted(held_rows.items()))
        return (json.dumps(new_lock, indent=1, ensure_ascii=False) + "\n").encode("utf-8")

    lock_bytes = lock_of(files, held)

    def check_writable(chg):
        # a deletion needs its folder; the check runs in a git worktree (.git/worktrees)
        blocked = [rel for rel in sorted(chg) + [LOCK, ".git/worktrees"]
                   if not writable(root / rel if chg.get(rel) is not None or rel not in chg
                                   else (root / rel).parent)]
        if blocked:  # a sandboxed Bash session (bubblewrap) mounts .claude/ read-only: nothing half-applied
            raise Deferred(f"cannot write {', '.join(blocked[:5])} from this process (a sandboxed session); "
                           "run it again from an unsandboxed session or terminal")

    check_writable(changes)
    snap = snapshot(root, list(changes) + [LOCK])  # what the decisions above were based on
    owned = snapshot(root, r["conflicts"])  # the owner's held files, which R4 may replace (restored only then)
    stamp = stamp or dt.date.today()

    # verify in a worktree of HEAD with the changes applied
    wt = tmp / "wt"
    git(root, "worktree", "add", "--detach", "-q", str(wt), "HEAD", env=env)
    try:
        def failing_with(chg, lb):
            git(wt, "reset", "-q", "--hard", "HEAD", env=env)
            git(wt, "clean", "-fdq", env=env)
            if chg is not None:
                write_changes(wt, chg, lb)
            return failing_tests(wt, env) or set()

        new_fail = failing_with(changes, lock_bytes)
        if new_fail:
            old_fail = failing_with(None, None)
            # a ("suite", ...) key names no test (no test ran, a bare exit): no verdict, so never "not worse" (S9)
            worse = sorted(k for k in new_fail if k not in old_fail or k[0] == "suite")
            if worse:
                # R3: tests that also fail with every kernel file at the release's text (seeds and the
                # owner's data as in the brain) are the release's own failures and do not block
                pure = dict(changes)
                pure.update((rel, data) for rel, data in new_files.items() if not inst.is_seed(rel))
                excused = {k for k in failing_with(pure, lock_bytes) if k[0] != "suite"}

                def bad(fails):
                    return sorted(k for k in fails if k[0] == "suite" or (k not in old_fail and k not in excused))

                final_fail = new_fail
                if bad(new_fail):
                    # R4: owner code files (merged or held) that break the tests give way to the release's
                    # text; the owner's version is kept beside it. Never rules, settings, prose or user data.
                    # Not in a profile switch (all_or_nothing), whose contract has no replacements.
                    known = {**owned, **snap}
                    cands = [] if all_or_nothing else [
                        rel for rel in sorted(set(r["merged"]) | set(r["conflicts"]))
                        if replaceable(rel) and rel in new_files and not inst.is_seed(rel)
                        and rel not in dirty and known.get(rel) is not None
                        and not security_text(known[rel][0]) and not security_text(new_files[rel])]

                    copies = {}  # rel -> its .local- copy, as the last trial planned it

                    def trial(sel):
                        chg, rows, hl = dict(changes), dict(files), dict(held)
                        copies.clear()
                        for rel in sel:
                            chg[rel] = new_files[rel]
                            copies[rel] = local_copy(root, rel, stamp, chg)
                            chg[copies[rel]] = known[rel][0]
                            rows[rel] = sha(new_files[rel])
                            hl.pop(rel, None)
                        return chg, rows, hl

                    def fails_of(sel):
                        chg, rows, hl = trial(sel)
                        return failing_with(chg, lock_of(rows, hl))

                    sel = list(cands)
                    fails = fails_of(sel) if sel else new_fail
                    if not sel or bad(fails):
                        names = ", ".join(d if n == "suite" else n for n, d in bad(new_fail)[:5])
                        held_back = ", ".join(r["conflicts"][:5])
                        return {"result": "failed", "reason": (f"local edits kept the old version of {held_back}; "
                                                               if held_back else "") + f"tests fail with {tag}: {names}"}
                    if len(cands) <= REPLACE_SEARCH_MAX:  # replace only what the tests need
                        for rel in cands:
                            rest = [x for x in sel if x != rel]
                            if rest:
                                f = fails_of(rest)
                                if not bad(f):
                                    sel, fails = rest, f
                    changes, files, held = trial(sel)
                    check_writable(changes)
                    lock_bytes = lock_of(files, held)
                    for rel in sel:
                        for k in ("merged", "conflicts"):
                            if rel in r[k]:
                                r[k].remove(rel)
                    r.setdefault("replaced", []).extend(sel)
                    # 0.3.69 R7: what the next session reviews: each owner copy, and the tests that made R4 act
                    r["owner_copies"] = {rel: copies[rel] for rel in sel}
                    r["replace_tests"] = sorted(f"{n} ({d})" for n, d in bad(new_fail) if n != "suite")
                    snap.update((rel, known.get(rel)) for rel in changes if rel not in snap)  # replaced; new copies: None
                    final_fail = fails
                r["release_failures"] = sorted(f"{n} ({d})" for n, d in final_fail
                                               if (n, d) in excused and (n, d) not in old_fail)
    finally:
        git(root, "worktree", "remove", "--force", str(wt), env=env, check=False)
        git(root, "worktree", "prune", env=env, check=False)

    # apply, one git writer at a time (brain_push holds the same lock)
    paths = sorted(changes) + [LOCK]
    body = "; ".join(f"{k}: {', '.join(r[k])}" for k in
                     ("added", "merged", "replaced", "removed", "kept", "conflicts", "release_failures") if r.get(k))
    try:
        info = lock.acquire(lock.locks_dir(root), "git", owner=f"pangea-update-{os.getpid()}", pid_bound=True)
    except lock.LockHeld as exc:
        raise Deferred(f"git lock held by {exc.info.get('owner')}") from None
    try:
        if head(root, env) != head0:
            raise Deferred("the brain committed while the update was checked")
        now_dirty = dirty_paths(root, env)
        moved = sorted(rel for rel in paths if rel in now_dirty or read_path(root / rel) != snap[rel])
        if moved:
            raise Deferred(f"edited while the update was checked: {', '.join(moved[:5])}")
        # A new kernel file the brain's own .gitignore excludes (work-brain ignored /.mcp.json, 2026-12-10):
        # written, so it works here, but left out of the commit as the owner chose; listed under "ignored".
        ignored = sorted(ignored_paths(root, paths, env) - {LOCK})
        staged = [x for x in paths if x not in ignored]
        if ignored:
            r["ignored"] = ignored
            body = "; ".join(x for x in (body, "ignored by the brain's .gitignore, written but not committed: "
                                         + ", ".join(ignored)) if x)
        git(root, "tag", "-f", restore_tag, "HEAD", env=env)
        try:
            write_changes(root, changes, lock_bytes)
            git(root, "add", "-A", "--", *staged, env=env)
            git(root, "commit", "-q", "--only", "-m", msg, *(["-m", body] if body else []), "--", *staged,
                env=env)
        except BaseException:
            git(root, "reset", "-q", "--", *paths, env=env, check=False)
            restore(root, snap)
            git(root, "tag", "-d", restore_tag, env=env, check=False)
            raise
    finally:
        lock.release(lock.locks_dir(root), "git", info["owner"])
    commit = git(root, "rev-parse", "--short", "HEAD", env=env).stdout.decode().strip()
    try:  # the update is committed: keeping its base is best effort and never reports a failure
        kept = {}  # the text each new lock row vouches for: the next update's merge base
        for rel, h in files.items():
            if not inst.is_seed(rel):
                text = new_files[rel] if sha(new_files[rel]) == h else base_text(rel)
                if text is not None and sha(text) == h:
                    kept[rel] = text
        record_base(root, kept, f"Pangea {new_version}", env)
    except Exception:
        pass
    return {"result": "updated", "commit": commit, "reason": ""}


# connect (plan step 4) -----------------------------------------------------
def detected_values(root: Path, conf: dict, env=None) -> dict:
    """Placeholder values a pre-Pangea brain implies: its timezone, folder name,
    first commit date and this Python. Owner names are never guessed."""
    out = {ph("BRAIN_NAME"): conf.get("brain_name") or root.name,
           ph("PYTHON"): f"{platform.python_version()} ({sys.executable})"}
    if isinstance(conf.get("timezone"), str):
        out[ph("TIMEZONE")] = conf["timezone"]
    first = git(root, "log", "--reverse", "--format=%as", env=env, check=False).stdout.decode().split()
    if first:
        out[ph("DATE")] = first[0]
    return out


def set_pangea_config(text: str, pangea: dict) -> str:
    m = CONFIG_BLOCK_RE.search(text)
    conf = json.loads(m.group(1))
    conf["pangea"] = pangea
    return text[:m.start(1)] + json.dumps(conf, indent=2, ensure_ascii=False) + text[m.end(1):]


def starts_updater(root: Path) -> bool:
    p = root / START_HOOK
    return p.is_file() and Path(__file__).name in p.read_text(encoding="utf-8", errors="replace")


def connect(root, version: str | None = None, values: dict | None = None, profile: str | None = None,
            repo: str | None = None, delay_hours: float | None = None, dry_run: bool = False,
            dropped=(), env=None) -> dict:
    """Connect a brain installed before Pangea: lock it to a release, turn auto-update on.

    The lock holds the hashes of what the release renders for this brain (not of the
    brain's own files), so every file that differs counts as the owner's edit and the
    next update merges it with base = that release. A kernel file the brain lacks is
    left out of the lock, so the next update adds it (pre-Pangea brains miss pieces
    the master never applied); a path named in `dropped` is locked instead, as removed
    by the owner, and never re-added. Only the lock and
    `.brain/config.md` are written, in one commit made outside brain_push (hooks off,
    nothing pushed; migration 0045's exception, 0047); the release texts the lock vouches
    for are kept under refs/pangea/base (record_base), outside every branch."""
    root = Path(root).resolve()
    r = {"result": "failed", "version": None, "identical": 0, "differs": [], "absent": [],
         "values": {}, "commit": None, "reason": "", "warnings": []}
    if (root / MASTER_MARK).exists():
        return {**r, "result": "refused", "reason": "master brain: it publishes, never pulls"}
    if (root / LOCK).exists():
        return {**r, "result": "refused", "reason": f"already connected ({LOCK} exists)"}
    cfg = root / ".brain/config.md"
    if not cfg.is_file() or not CONFIG_BLOCK_RE.search(cfg.read_text(encoding="utf-8")):
        return {**r, "reason": ".brain/config.md has no brain-config block"}
    if ".brain/config.md" in dirty_paths(root, env):
        return {**r, "result": "refused", "reason": ".brain/config.md has uncommitted edits"}
    conf = read_conf(root)
    old = conf.get("pangea") if isinstance(conf.get("pangea"), dict) else {}
    url = repo or old.get("repo") or DEFAULT_REPO
    tmp = Path(tempfile.mkdtemp(prefix="pangea-connect-"))
    try:
        rrepo = fetch_releases(root, url, env)
        tags = [t for t in git(rrepo, "tag", "-l", "v*", env=env).stdout.decode().split() if RELEASE_RE.fullmatch(t)]
        if version:
            tag = "v" + version.lstrip("v")
            if tag not in tags:
                return {**r, "reason": f"no release {tag} in {url}"}
        elif tags:
            if not (root / SIGNERS).is_file():
                return {**r, "reason": f"this brain has no {SIGNERS}: add the file with the release keys first"}
            tag = next((t for t in sorted(tags, key=vtuple, reverse=True) if tag_trusted(root, rrepo, t, env)), None)
            if tag is None:
                return {**r, "reason": f"no release with a trusted signature in {url}"}
        else:
            return {**r, "reason": f"no release in {url}"}
        r["version"] = tag[1:]
        oid = tag_oid(rrepo, tag, env)  # read what was verified, not the name (review 0.3.64, finding 4)
        if oid is None or not tag_trusted(root, rrepo, tag, env, oid):
            return {**r, "reason": f"release {tag}: signature not trusted"}
        rel = extract(rrepo, oid, tmp / "rel", env)
        chk = subprocess.run([sys.executable, str(rel / "install.py"), "--check"], cwd=str(rel),
                             capture_output=True, text=True, timeout=300)
        if chk.returncode != 0:
            return {**r, "reason": f"release {tag}: manifest check failed"}
        inst = load_installer(rel)
        if profile and hasattr(inst, "profiles") and profile not in inst.profiles():
            return {**r, "reason": f"release {tag} has no profile {profile!r}"}
        vals = {**detected_values(root, conf, env), **(values or {})}
        files, _ = inst.render({**vals, KV: r["version"]}, profile)
        missing = sorted({ph for data in files.values() for ph in PLACEHOLDERS if ph.encode() in data})
        if missing:
            return {**r, "reason": "values needed (--value KEY=VALUE): " + ", ".join(missing)}
        r["values"] = vals
        for rel_path, data in sorted(files.items()):
            if inst.is_seed(rel_path):
                continue
            p = root / rel_path
            if not p.is_file():
                r["absent"].append(rel_path)
            elif p.read_bytes() == data:
                r["identical"] += 1
            else:
                r["differs"].append(rel_path)
        if not starts_updater(root):
            r["warnings"].append(f"nothing here starts the updater ({START_HOOK} does not name {Path(__file__).name}), "
                                 "and an update cannot bring the piece that starts it: move to a new brain with the release's migrate.py")
        wrong = sorted(set(dropped) - set(r["absent"]))
        if wrong:
            return {**r, "reason": "--dropped names a path that is not an absent kernel file: " + ", ".join(wrong)}
        if dry_run:
            return {**r, "result": "dry-run"}
        keep_out = set(r["absent"]) - set(dropped)
        # A seed absent here gets no lock row, so the next update delivers it (migration 0054);
        # a row would read as a seed the owner deleted.
        keep_out |= {x for x in files if inst.is_seed(x) and not (root / x).exists() and not (root / x).is_symlink()}
        new_lock = {"version": r["version"], "profile": profile, "values": vals,
                    "seed": sorted(x for x in files if inst.is_seed(x)),
                    "files": {x: sha(d) for x, d in sorted(files.items()) if x not in keep_out}}
        pangea = {**old, "auto_update": True, "repo": url}  # other keys the owner set stay
        if delay_hours is not None:
            pangea["delay_hours"] = delay_hours
        paths = [LOCK, ".brain/config.md"]
        try:
            info = lock.acquire(lock.locks_dir(root), "git", owner=f"pangea-connect-{os.getpid()}", pid_bound=True)
        except lock.LockHeld as exc:
            return {**r, "reason": f"git lock held by {exc.info.get('owner')}: try again later"}
        try:
            # re-checked under the lock: the fetch and render above take minutes
            if (root / LOCK).exists() or ".brain/config.md" in dirty_paths(root, env):
                return {**r, "result": "refused",
                        "reason": "the lock appeared or .brain/config.md was edited meanwhile: run again"}
            snap = snapshot(root, paths)
            try:
                write_file(root / LOCK, (json.dumps(new_lock, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
                # bytes, not text mode: a CRLF rewrite would make every line differ from the base
                cfg.write_bytes(set_pangea_config(cfg.read_bytes().decode("utf-8"), pangea).encode("utf-8"))
                git(root, "add", "--", *paths, env=env)
                git(root, "commit", "-q", "--only", "-m", f"kernel: connected to Pangea {r['version']}",
                    "-m", f"{len(r['differs'])} files differ (merged at the next update), "
                          f"{len(keep_out)} absent (added at the next update), "
                          f"{len(dropped)} dropped (never re-added)", "--", *paths, env=env)
            except BaseException:
                git(root, "reset", "-q", "--", *paths, env=env, check=False)
                restore(root, snap)
                raise
        finally:
            lock.release(lock.locks_dir(root), "git", info["owner"])
        r["commit"] = git(root, "rev-parse", "--short", "HEAD", env=env).stdout.decode().strip()
        try:  # committed: keeping the base is best effort
            record_base(root, {x: d for x, d in files.items() if x in new_lock["files"] and not inst.is_seed(x)},
                        f"Pangea {r['version']}", env)
        except Exception:
            pass
        return {**r, "result": "connected"}
    except Exception as exc:  # reported, never raised: the brain stays as it was
        return {**r, "result": "failed", "reason": f"{type(exc).__name__}: {exc}"[:400]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# reprofile (0.3.64 item 3) ----------------------------------------------------
def reprofile(root, profile: str | None, now: dt.datetime | None = None, env=None) -> dict:
    """Change an installed brain's profile in place, at the version its lock holds.

    The owner's explicit command (work-brain was installed as personal by mistake), so it
    runs with auto-update off or STOP present; never on the master or an unconnected
    brain. Same path as an update: the lock's release is re-rendered with the new
    profile; untouched kernel files take the new text, edited ones merge against the
    old profile's text, files only the old profile shipped are removed when untouched
    and otherwise kept and listed ("kept": the owner keeps or deletes them), files only
    the new one ships are added; verified in a worktree; one commit; restore point
    `pangea-before-reprofile-v<version>` (the auto-update's own tag is never moved).
    Any conflict or uncommitted kernel file applies nothing. Undo: `git revert`.
    The update state (once-a-day check, applied versions) and `last.json`, which the
    doctor reads as update health, are left alone; the run goes to `log.jsonl` and
    one journal line."""
    root = Path(root).resolve()
    now = now or dt.datetime.now()
    r = {"result": "failed", "from": None, "to": profile, "version": None, "added": [], "updated": [],
         "merged": [], "removed": [], "kept": [], "conflicts": [], "rejected": [], "commit": None, "reason": ""}
    if (root / MASTER_MARK).exists():
        return {**r, "result": "refused", "reason": "master brain: its profile is its own files"}
    if not (root / LOCK).is_file():
        return {**r, "result": "refused", "reason": f"no {LOCK}: brain not connected to Pangea"}
    why = ensure_baseline(root, env)
    if why:
        return {**r, "reason": why}
    if LOCK in dirty_paths(root, env):
        return {**r, "result": "refused", "reason": f"{LOCK} has uncommitted edits: commit or restore it"}
    try:
        klock = json.loads((root / LOCK).read_text(encoding="utf-8"))
        r["from"], r["version"] = klock.get("profile"), klock["version"]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return {**r, "reason": f"{LOCK} unreadable: {type(exc).__name__}: {exc}"[:400]}
    if r["from"] == profile:
        return {**r, "result": "refused", "reason": f"the brain already has profile {profile or 'none'}"}
    conf = read_conf(root)
    pconf = conf.get("pangea") if isinstance(conf.get("pangea"), dict) else {}
    tag = f"v{klock['version']}"
    tmp = Path(tempfile.mkdtemp(prefix="pangea-reprofile-"))
    try:
        repo = fetch_releases(root, pconf.get("repo") or DEFAULT_REPO, env)
        # the pinned object that was verified, not the name (security review 0.3.64, finding 4)
        oid = tag_oid(repo, tag, env)
        trusted = oid is not None and tag_trusted(root, repo, tag, env, oid)
        rel = extract(repo, oid, tmp / "rel", env) if trusted else None
        chk = rel and subprocess.run([sys.executable, str(rel / "install.py"), "--check"], cwd=str(rel),
                                     capture_output=True, text=True, timeout=300)
        if rel is None:
            r["reason"] = f"release {tag}: no trusted signature"
        elif chk.returncode != 0:
            r["reason"] = f"release {tag}: manifest check failed"
        else:
            msg = (f"kernel: Pangea profile {r['from'] or 'none'} → {profile or 'none'} "
                   f"(reprofile at {klock['version']})")
            # one restore point per starting commit: a second reprofile at the same version never
            # moves or deletes the first one's
            restore_tag = f"pangea-before-reprofile-{tag}-{head(root, env)[:10]}"
            r.update(_apply_render(root, klock, load_installer(rel), repo, tag, tmp, env, r, r["from"], profile,
                                   msg, restore_tag, all_or_nothing=True))
            if r["result"] == "updated":
                r["result"] = "reprofiled"
    except Deferred as exc:
        r.update(result="deferred", reason=str(exc))
    except Exception as exc:  # reported, never raised: the brain stays as it was
        r.update(result="failed", reason=f"{type(exc).__name__}: {exc}"[:400])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    (root / RUNTIME).mkdir(parents=True, exist_ok=True)
    record(root, conf, now.date(), now, r, last=False)
    return r


def read_path(p: Path):
    """(bytes, mode) of a file, or None when absent."""
    try:
        return p.read_bytes(), p.stat().st_mode & 0o777
    except FileNotFoundError:
        return None


def snapshot(root: Path, rels) -> dict:
    return {rel: read_path(root / rel) for rel in rels}


def restore(root: Path, snap: dict) -> None:
    """Put every path back exactly as the snapshot read it."""
    for rel, entry in snap.items():
        p = root / rel
        if entry is None:
            p.unlink(missing_ok=True)
            continue
        data, mode = entry
        if read_path(p) != entry:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            p.chmod(mode)


def write_file(p: Path, data: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def write_changes(tree: Path, changes: dict, lock_bytes: bytes) -> None:
    for rel, data in changes.items():
        p = tree / rel
        if data is None:
            p.unlink(missing_ok=True)
            continue
        existed = p.exists()
        write_file(p, data)
        if not existed and rel.endswith(".py") and rel.startswith(EXEC_PREFIXES):  # as install.py does
            p.chmod(0o755)
    write_file(tree / LOCK, lock_bytes)


REVIEW = RUNTIME + "/review"
OUTCOMES = ("restore-owner", "keep-release", "port-intent", "kernel-bug", "test-fixed")


def write_review(root: Path, now: dt.datetime, r: dict) -> str | None:
    """0.3.69 R7: one review file per applied update that replaced owner code or let a release failure
    through, for the brain's next session to judge in context ({{OWNER}}, 2026-12-10: a failing test does not
    prove the code wrong). Never overwrites: -2, -3 ... Returns its path relative to the root."""
    if r.get("result") != "updated" or not (r.get("replaced") or r.get("release_failures")):
        return None
    copies = r.get("owner_copies") or {}
    tests = sorted(r.get("replace_tests") or [])
    items = [{"id": f"r{i}", "kind": "replaced", "file": rel, "owner_copy": copies.get(rel), "tests": tests,
              "status": "open"} for i, rel in enumerate(r.get("replaced") or [], 1)]
    items += [{"id": f"f{i}", "kind": "release_failure", "test": t, "status": "open"}
              for i, t in enumerate(sorted(r.get("release_failures") or []), 1)]
    doc = {"version": r.get("to"), "from": r.get("from"), "commit": r.get("commit"),
           "at": now.isoformat(timespec="seconds"), "status": "open", "items": items}
    folder = root / REVIEW
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{r.get('to')}-{now:%Y%m%d-%H%M%S}"
    tmp = _temp_with(folder, json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    try:
        n = 1
        while True:  # whole or absent: a killed write never leaves a half file a scan would list for ever
            name = f"{stem}.json" if n == 1 else f"{stem}-{n}.json"
            try:
                os.link(tmp, folder / name)
                return f"{REVIEW}/{name}"
            except FileExistsError:
                n += 1
    finally:
        tmp.unlink(missing_ok=True)


def _temp_with(folder: Path, text: str) -> Path:
    """A new file of its own in folder (never through an existing name or link), not matched by *.json."""
    fd, name = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    return Path(name)


REVIEW_NAME_RE = re.compile(r"-(\d{8}-\d{6})(?:-(\d+))?\.json$")


def review_order(p: Path) -> tuple:
    """Oldest first by the stamp in the name (a name sort puts 0.3.100 before 0.3.99, and -2 before the first)."""
    m = REVIEW_NAME_RE.search(p.name)
    return (m.group(1), int(m.group(2) or 1), p.name) if m else ("", 0, p.name)


def record(root: Path, conf: dict, today: dt.date, now: dt.datetime, r: dict, last: bool = True) -> None:
    state_dir = root / RUNTIME
    if last:
        try:  # best effort: the update is committed whatever happens here (R7)
            rel = write_review(root, now, r)
        except (OSError, ValueError, TypeError):
            rel = None
        if rel:
            r["review"] = rel
    row = {"at": now.isoformat(timespec="seconds"), **({} if last else {"cmd": "reprofile"}), **r}
    if last:
        (state_dir / "last.json").write_text(json.dumps(row, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    with open(state_dir / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    if r["result"] == "reprofiled":
        kept = f"; kept, edited by the owner (keep or delete): {', '.join(r['kept'])}" if r["kept"] else ""
        line = (f"- Pangea profile {r['from'] or 'none'} → {r['to'] or 'none'} at kernel {r['version']}: "
                f"{len(r['added'])} added, {len(r['updated']) + len(r['merged'])} changed, "
                f"{len(r['removed'])} removed{kept}; commit `{r['commit']}`, "
                f"undo with `git revert {r['commit']}` (observed).")
    elif r["result"] == "failed" and not last:
        line = (f"- Pangea profile {r['from'] or 'none'} → {r['to'] or 'none'} not applied: {r['reason']}; "
                f"brain unchanged (observed).")
    elif r["result"] == "updated":
        n = len(r["added"]) + len(r["updated"]) + len(r["merged"]) + len(r["removed"])
        extra = "".join(f"; {label}: {', '.join(r[k])}" for k, label in
                        (("merged", "merged with local edits"), ("conflicts", "left as they are (local edits)"),
                         ("kept", "dropped by the kernel, kept as edited by the owner (keep or delete)"),
                         ("rejected", "SKIPPED, no trusted signature"))
                        if r[k])
        if r.get("replaced"):  # 0.3.69 R6
            copies = r.get("owner_copies") or {}
            extra += "; replaced by the release text (owner copy kept beside): " + ", ".join(
                f"{rel} ({copies[rel]})" if copies.get(rel) else rel for rel in r["replaced"])
        if r.get("release_failures"):
            extra += "; release tests failing also on a clean install: " + ", ".join(r["release_failures"])
        if r.get("review"):
            extra += f"; to review: {r['review']}"
        urgent = f" (urgent fix applied: {r['urgent']})" if r.get("urgent") else ""
        line = (f"- Pangea auto-update{urgent}: kernel {r['from']} → {r['to']}, {n} files{extra}; "
                f"commit `{r['commit']}`, undo with `git revert {r['commit']}` (observed).")
    elif r["result"] == "failed":
        line = (f"- Pangea auto-update {r['from']} → {r.get('to') or '?'} not applied: {r['reason']}; "
                f"brain unchanged (observed).")
    else:
        line = None
    if line:
        journal_line(root, conf, today, line)
    up = r.get("upgrade") or {}
    for s in up.get("ran") or []:
        notes = "; ".join(s.get("notes") or [])
        journal_line(root, conf, today, f"- Pangea upgrade step {s['id']} done ({notes}); one commit, undo with "
                                        f"`git revert` (observed).")
    for s in up.get("failed") or []:
        journal_line(root, conf, today, f"- Pangea upgrade step {s['id']} failed: {s['why']}; retried at the next "
                                        f"update (observed).")


def open_reviews(root: Path) -> dict:
    """0.3.69 R9: the open review files (top of the review folder) and their open items."""
    folder = root / REVIEW
    out = {"open": [], "unreadable": []}
    for p in sorted(folder.glob("*.json"), key=review_order) if folder.is_dir() else []:
        rel = f"{REVIEW}/{p.name}"
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            items = [i for i in doc["items"] if i.get("status") == "open"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            out["unreadable"].append(rel)
            continue
        if items:
            out["open"].append({"file": rel, "version": doc.get("version"), "commit": doc.get("commit"),
                                "items": items})
    return out


class Refused(Exception):
    pass


def close_review(root: Path, conf: dict, file: str, item: str, outcome: str, note: str,
                 now: dt.datetime | None = None) -> dict:
    """0.3.69 R9: record the session's decision on one review item; one journal line; the file moves to
    review/done/ when nothing is open. Writes nothing else: the session makes the code and test changes."""
    now = now or dt.datetime.now()
    folder = (root / REVIEW).resolve()
    p = Path(file)
    p = (p if p.is_absolute() else root / p).resolve()
    if p.parent != folder or p.suffix != ".json" or not p.is_file():
        raise Refused(f"not an open review file in {REVIEW}: {file}")
    if outcome not in OUTCOMES:
        raise Refused(f"outcome must be one of {', '.join(OUTCOMES)}")
    note = " ".join(note.split())  # one journal line, whatever was pasted
    if not note:
        raise Refused("a note saying why is required")
    base = lock.locks_dir(root)
    owner = f"pangea-review-{os.getpid()}"
    try:  # two sessions closing items of one file: one at a time, or one decision is lost
        lock.acquire(base, "pangea-review", owner=owner, ttl_min=5, pid_bound=True)
    except lock.LockHeld as exc:
        raise Refused(f"another session is closing a review item ({exc.info.get('owner')}): retry") from None
    try:
        return _close_locked(root, conf, folder, p, file, item, outcome, note, now)
    finally:
        lock.release(base, "pangea-review", owner)


def _close_locked(root, conf, folder, p, file, item, outcome, note, now) -> dict:
    if not p.is_file():
        raise Refused(f"not an open review file in {REVIEW}: {file}")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        items = doc["items"]
        hit = [i for i in items if i.get("id") == item]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Refused(f"unreadable review file: {exc}") from None
    if not hit:
        raise Refused(f"no item {item!r} in {file}")
    it = hit[0]
    if it.get("status") != "open":
        raise Refused(f"item {item} is already closed ({it.get('status')})")
    it.update(status=outcome, note=note, closed_at=now.isoformat(timespec="seconds"))
    done = all(i.get("status") != "open" for i in items)
    if done:
        doc["status"] = "closed"
    os.replace(_temp_with(folder, json.dumps(doc, indent=1, ensure_ascii=False) + "\n"), p)
    dest = p
    if done:
        (folder / "done").mkdir(exist_ok=True)
        dest = folder / "done" / p.name
        n = 1
        while dest.exists():
            n += 1
            dest = folder / "done" / f"{p.stem}-{n}.json"
        os.replace(p, dest)
    what = it.get("file") or it.get("test") or item
    journal_line(root, conf, now.date(), f"- Pangea review {doc.get('version')} {what}: {outcome}, "
                                         f"{note} (observed).")
    return {"ok": True, "file": dest.relative_to(root.resolve()).as_posix(), "item": item, "status": outcome,
            "closed": done}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--force", action="store_true", help="ignore the once-a-day check")
    run_p.add_argument("--detach", action="store_true", help="run in the background and return")
    st = sub.add_parser("status")
    co = sub.add_parser("connect", help="lock a brain installed before Pangea to a release")
    co.add_argument("--version", help="release to lock to (default: the newest)")
    co.add_argument("--value", action="append", default=[], metavar="KEY=VALUE",
                    help="placeholder value, e.g. OWNER={{OWNER}} (repeatable)")
    co.add_argument("--profile")
    co.add_argument("--repo")
    co.add_argument("--delay-hours", type=float)
    co.add_argument("--dry-run", action="store_true")
    co.add_argument("--dropped", action="append", default=[], metavar="PATH",
                    help="absent kernel file removed on purpose: never re-added (repeatable)")
    rp = sub.add_parser("reprofile", help="change this brain's profile in place, at its current kernel version")
    which = rp.add_mutually_exclusive_group(required=True)
    which.add_argument("--profile", help="the release's profile to switch to (e.g. personal, company)")
    which.add_argument("--no-profile", action="store_true", help="the plain kernel, no profile")
    rv = sub.add_parser("review", help="the open review items an update left (0.3.69)")
    rc = sub.add_parser("review-close", help="record the decision on one review item (0.3.69)")
    rc.add_argument("file", help="the review file, relative to the brain root")
    rc.add_argument("--item", required=True)
    rc.add_argument("--outcome", required=True, help=", ".join(OUTCOMES))
    rc.add_argument("--note", required=True, help="why, in one line")
    for p in (run_p, st, co, rp, rv, rc):
        p.add_argument("--root", default=str(Path(__file__).resolve().parents[4]))
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    if a.cmd == "review":
        print(json.dumps(open_reviews(root), indent=1, ensure_ascii=False))
        return 0
    if a.cmd == "review-close":
        try:
            r = close_review(root, read_conf(root), a.file, a.item, a.outcome, a.note)
        except Refused as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps(r, ensure_ascii=False))
        return 0
    if a.cmd == "reprofile":
        r = reprofile(root, None if a.no_profile else a.profile)
        print(json.dumps(r, indent=1, ensure_ascii=False))
        return 0 if r["result"] == "reprofiled" else 1
    if a.cmd == "connect":
        vals = {}
        for kv in a.value:
            k, sep, v = kv.partition("=")
            if not sep:
                ap.error(f"--value needs KEY=VALUE: {kv}")
            vals[ph(k.strip("{}"))] = v
        r = connect(root, a.version, vals, a.profile, a.repo, a.delay_hours, a.dry_run, a.dropped)
        print(json.dumps(r, indent=1, ensure_ascii=False))
        return 0 if r["result"] in ("connected", "dry-run") else 1
    if a.cmd == "status":
        last = root / RUNTIME / "last.json"
        print(last.read_text(encoding="utf-8") if last.is_file() else json.dumps({"result": "never run"}))
        return 0
    if a.detach:
        rest = [x for x in (argv if argv is not None else sys.argv[1:]) if x != "--detach"]
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *rest],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, cwd=str(root))
        return 0
    print(json.dumps(update(root, force=a.force), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
