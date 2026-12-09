"""Bring a brain up to date with its remote at session start (kernel 0.3.63).

Called first by journal-auto.py (SessionStart), so a brain used on two machines
(the work-brain on the workstation and the Mac, {{OWNER}} 2026-11-11) sees the other
machine's journal page, memory and kernel update before it opens today's page
or starts its own update. Claude Code runs SessionStart hooks in parallel, so
the order is only guaranteed inside one hook.

Fast-forward only. Parallel sessions share the working tree and may hold
uncommitted edits at any moment, so the hook never rebases, merges with a
commit, stashes, resets or aborts anything (code review 2026-11-11: an aborted
rebase is a hard reset of a peer's edit). Every other case is reported in one
line and left to the session (`git-work` skill):
- off: `git.pull_on_start` false, no `origin`, branch not `main`;
- skipped: git busy (index.lock, merge, rebase) or the brain's `git` lock held;
- `git fetch` into `refs/remotes/origin/main` only, never FETCH_HEAD (sessions
  read FETCH_HEAD after their own fetches), with a timeout and no prompt;
- behind only: `git merge --ff-only --no-overwrite-ignore`; git refuses when a
  local uncommitted or ignored file is in the way (state `blocked`);
- ahead only: nothing (the next brain_push sends it);
- both: `diverged`, nothing done;
- behind, but an incoming file is one this process may not write (a sandbox keeps
  .claude/ read-only): `protected`, nothing done, the Terminal command named
  (plan 0.3.64 item 25b; `git_sync.py now` runs the same sync mid-session).
Also the machine context: the host name and its section in `.brain/machines.md`.
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
from pathlib import Path

import lock

FETCH_TIMEOUT_S = 12  # journal-auto's hook timeout is 40 s (settings.json)
MERGE_TIMEOUT_S = 15
REMOTE_REF = "refs/remotes/origin/main"
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": "", "LC_ALL": "C"}
HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.M)


def _git(root: Path, *args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          timeout=timeout, env={**os.environ, **GIT_ENV}, stdin=subprocess.DEVNULL)


def _out(root: Path, *args: str) -> str | None:
    try:
        p = _git(root, *args)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def _busy(root: Path) -> str | None:
    gd = _out(root, "rev-parse", "--absolute-git-dir")
    if not gd:
        return "not a git repository"
    g = Path(gd)
    for name, why in (("index.lock", "index.lock present"), ("MERGE_HEAD", "merge in progress"),
                      ("rebase-merge", "rebase in progress"), ("rebase-apply", "rebase in progress")):
        if (g / name).exists():
            return why
    return None


def _last_line(p: subprocess.CompletedProcess) -> str:
    text = [ln for ln in (p.stderr or p.stdout or "").strip().splitlines() if ln.strip()]
    return text[-1].strip()[:200] if text else f"exit {p.returncode}"


def _res(state: str, detail: str, commits: int = 0) -> dict:
    return {"state": state, "detail": detail, "commits": commits}


def pull(root: Path, cfg: dict) -> dict:
    """{state, detail, commits}; state in off|skipped|current|ahead|pulled|blocked|diverged|protected|failed."""
    if (cfg.get("git") or {}).get("pull_on_start") is False:
        return _res("off", "git.pull_on_start is false")
    if not _out(root, "remote", "get-url", "origin"):
        return _res("off", "no origin remote")
    if _out(root, "rev-parse", "--abbrev-ref", "HEAD") != "main":
        return _res("off", "branch is not main")
    why = _busy(root)
    if why:
        return _res("skipped", why)
    try:
        with lock.held(lock.locks_dir(root), "git", owner=f"git-sync-{os.getpid()}"):
            return _pull_locked(root)
    except lock.LockHeld:
        return _res("skipped", "git lock held by another process (a push or update is running)")


def _pull_locked(root: Path) -> dict:
    try:
        f = _git(root, "fetch", "--no-tags", "--no-write-fetch-head", "origin",
                 f"+refs/heads/main:{REMOTE_REF}", timeout=FETCH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return _res("failed", f"fetch timed out after {FETCH_TIMEOUT_S}s")
    except OSError as exc:
        return _res("failed", f"git not runnable: {exc}")
    if f.returncode != 0:
        return _res("failed", "fetch: " + _last_line(f))
    counts = _out(root, "rev-list", "--left-right", "--count", f"HEAD...{REMOTE_REF}")
    try:
        ahead, behind = (int(x) for x in (counts or "").split())
    except ValueError:
        return _res("failed", "cannot compare with origin/main")
    if behind == 0:
        return _res("ahead", f"{ahead} local commits to push") if ahead else _res("current", "up to date")
    if ahead:
        return _res("diverged", f"{ahead} local and {behind} remote commits: left to the session (git-work skill)")
    incoming = _incoming(root)
    if incoming is None:  # the guard cannot see what would change: never fast-forward blind
        return _res("failed", "cannot list the incoming files (git diff failed)")
    locked = _unwritable(root, incoming)
    if locked:  # a fast-forward that stops half-way leaves a mixed tree: refuse before the first write
        return _res("protected", f"{behind} remote commits change files this process may not write "
                    f"({', '.join(locked[:3])}{', …' if len(locked) > 3 else ''}): finish in Terminal with "
                    + terminal_pull(root))
    try:
        m = _git(root, "merge", "--ff-only", "--no-overwrite-ignore", REMOTE_REF, timeout=MERGE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return _res("failed", f"fast-forward timed out after {MERGE_TIMEOUT_S}s")
    if m.returncode != 0:
        return _res("blocked", f"{behind} remote commits not applied, git refused the fast-forward: "
                    + _last_line(m))
    return _res("pulled", f"{behind} commits from origin", behind)


def terminal_pull(root: Path) -> str:
    """The command the owner pastes in Terminal, the folder single-quoted for the shell."""
    return "git -C '" + str(root).replace("'", "'\\''") + "' pull --ff-only"


def _incoming(root: Path) -> list | None:
    """Paths the fast-forward to origin/main would add, change or delete; None when git cannot say."""
    try:
        p = _git(root, "diff", "--name-only", "--no-renames", "-z", "HEAD", REMOTE_REF, timeout=MERGE_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return [x for x in p.stdout.split("\0") if x]  # not stripped: a name may start with a space


def _unwritable(root: Path, rels) -> list:
    """Paths among `rels` this process may not write (a sandbox keeps .claude/ read-only): the file
    itself when it exists, and the nearest existing folder above it, where git creates or unlinks."""
    bad = []
    for rel in rels:
        p = root / rel
        d = p.parent
        while not d.exists() and d != root:
            d = d.parent
        if (os.path.lexists(p) and not os.access(p, os.W_OK, follow_symlinks=False)) or not os.access(d, os.W_OK):
            bad.append(rel)
    return bad


def host() -> str:
    return socket.gethostname().split(".")[0].strip()


def _section_host(heading: str) -> str:
    return re.split(r"[\s(]", heading.strip(), maxsplit=1)[0].lower()


ALIAS_RE = re.compile(r"^\s*[-*]?\s*alias(?:es)?\s*:\s*(.+?)\s*$", re.M | re.I)


def _aliases(body: str) -> set:
    """Host names an `alias: a, b` line of a section gives it (work-brain names its Mac `## Mac personale`)."""
    return {a.strip().strip("`").split(".")[0].strip().lower()
            for m in ALIAS_RE.finditer(body) for a in m.group(1).split(",") if a.strip().strip("`")}


def machine_line(root: Path) -> str | None:
    """Which machine this session runs on, against `.brain/machines.md` (one `## <host>`
    section per machine, the host name first, or any heading with an `alias: <host>` line);
    None when the brain keeps no such file."""
    p = root / ".brain" / "machines.md"
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return None
    h = host()
    heads = list(HEADING_RE.finditer(text))
    hit = None
    for i, m in enumerate(heads):
        body = text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        if h and (_section_host(m.group(1)) == h.lower() or h.lower() in _aliases(body)):
            hit = m.group(1)
            break
    if hit:
        return (f"This session runs on host `{h}`: section `## {hit}` of .brain/machines.md says which "
                "data, code and environments exist here; paths listed only for another machine are absent.")
    return (f"This session runs on host `{h}`, which has no `## {h}` section in .brain/machines.md: treat "
            "the paths listed there as absent here, and add a section for this machine (or an "
            f"`alias: {h}` line to its section).")


OK_STATES = ("off", "current", "ahead", "pulled")


def main(argv=None) -> int:
    """`python3 .claude/hooks/_lib/git_sync.py now`: the session-start sync, mid-session (plan 0.3.64
    item 25b): the same guards (fast-forward only, never over a local or ignored file, the git lock,
    files this process may not write), one JSON line out, exit 0 when nothing is left to do by hand."""
    import json
    import sys
    args = sys.argv[1:] if argv is None else argv
    if args != ["now"]:
        print("usage: git_sync.py now", file=sys.stderr)
        return 2
    from brain_common import BrainError, load_config
    root = Path(__file__).resolve().parents[3]
    try:
        cfg = load_config(root)
    except (BrainError, OSError) as exc:
        print(json.dumps({"state": "failed", "detail": f"config: {exc}", "commits": 0}))
        return 1
    res = pull(root, {**cfg, "git": {**(cfg.get("git") or {}), "pull_on_start": True}})
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["state"] in OK_STATES else 1


if __name__ == "__main__":
    raise SystemExit(main())
