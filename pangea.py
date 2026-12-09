#!/usr/bin/env python3
"""One command for Pangea: install a brain, or migrate a folder or a brain into a new one and swap it in.

Usage:
  pangea.py install <install.py options>
  pangea.py migrate --source OLD [--value KEY=VALUE ...] [--profile P] [--exclude GLOB ...] [--no-swap]
                    [--github create|skip|URL] [--name N]

`migrate` runs, in order, and stops at the first step that does not succeed:
  plan    migrate.py --plan into OLD-pangea, beside OLD. Every review entry is settled automatically, the way
          that keeps the brain working as before (`auto: true`; the note lists them under "Settled
          automatically"); only what no automatic decision fits stops here, listed: settle it in the plan
          file (beside the target) and run the same command again. A plan already there is kept, with its
          decisions; a plan made by an older release is made again, its decisions carried (the old one stays
          beside it as .prev.json).
  apply   migrate.py --apply, settling automatically what a replan opened again. Anything but `migrated`
          stops here; the source is untouched. Once applied, OLD-pangea.pangea-state.json records it, and
          running the same command again goes straight on to
          retire and swap (after a `rolled-back` swap, a `--no-swap` run or a failed retire).
  retire  a source with no git remote, or with commits no remote has, gets a verified `git bundle` of every
          ref; its untracked and its ignored files are listed by path. Both go to
          <new brain>/.brain/retired.nosync/, kept out of Git (the names may be private); the result gives
          only the counts. A git command that fails stops here.
  swap    stops the launchd jobs that run from OLD, then, holding OLD's run locks, checks that OLD has no
          commit the new brain lacks and copies the working state written since apply; moves OLD to
          <parent>/retired/<name>-old (a free name), moves the new brain to OLD's path, starts the jobs
          again and checks each one is loaded. A failure after the first step, or a Ctrl-C while the
          source is checked, puts everything back as it was (`rolled-back`); if the rollback itself fails, the result lists the exact commands
          (`rollback-failed`). The plists need no change: the brain keeps its path.
          .brain/migrated-from.json gains `old_at`, committed.
  machine after the swap, what Git never carries: the old folder's .claude/settings.local.json merged into the
          new brain's (its keys win), then attach_machine.py points auto memory at this folder. Files left
          behind as secret by name (.env, keys) are never opened: kept out of Git, listed in the result
          (`machine.copy_by_hand`, the exact commands: the one manual step) and in
          .brain/retired.nosync/secrets-to-copy.json, which the doctor reads until each one is in place.
  github  after the swap, only with --github: `create` makes a private <name>-brain repository with gh and
          pushes; a URL is added as origin and pushed. Never the old folder's remote (the history is new: a
          push there would need a force). Without the flag, or when gh or the push fails, the result gives
          the one command to run (`github.next`); the exit code stays 0, the brain works without a remote.

Close every session open in OLD first: a session follows its folder into retired/ and keeps writing there.
Two swaps beside one another are refused (lock <parent>/.pangea-swap.lock). A source whose kernel has
run locks (pangea-update, git) is held for the swap: a session's update or push waits for it.
Run it in a Terminal, not in a sandboxed agent: a sandbox can neither rename folders beside the brain nor
talk to launchd. Prints one JSON result; exit 0 only on `swapped` (`migrated` with --no-swap).
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
RETIRED_DIR = "retired"  # beside the brains: <parent>/retired/<name>-old (the owner, 2026-11-11)
RETIRED_LOCAL = ".brain/retired.nosync"  # in the new brain: bundle and inventory, never committed
SWAP_LOCK = ".pangea-swap.lock"
SOURCE_LOCKS = ("pangea-update", "git")
LOCK_CLI = ".claude/hooks/_lib/lock.py"
MIGRATED = ".brain/migrated-from.json"
STATE_SUFFIX = ".pangea-state.json"  # beside the target: apply done, so a re-run goes on to retire and swap
LOCAL_SETTINGS = ".claude/settings.local.json"
ATTACH = ".claude/skills/brain-lint/scripts/attach_machine.py"
SECRETS_LIST = RETIRED_LOCAL + "/secrets-to-copy.json"  # read by the doctor
SECRET_WHY = "secret by name"  # migrate.py's reason for a file it leaves unread
rename = os.rename  # tests replace it to fail one step


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    was, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ beside the kit (INSTALL.md list)
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = was
    return mod


def run(cmd: list, cwd=None, env=None, timeout=120) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 127, "", f"{type(exc).__name__}: {exc}")


def git(cwd: Path, *args, env=None) -> subprocess.CompletedProcess:
    return run(["git", "-c", "core.hooksPath=" + os.devnull, *args], cwd=cwd, env=env, timeout=600)


# --- retire: what the old folder holds that Git alone does not carry ---------------------------------

def must(cwd: Path, *args, env=None) -> str:
    """stdout of a git command that must succeed; RuntimeError otherwise (never a silently empty answer)."""
    p = git(cwd, *args, env=env)
    if p.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout


def retire_prep(source: Path, target: Path, env=None) -> dict:
    """Bundle (no remote, or commits no remote has) and inventory of the source, in the new brain, local only."""
    out = {"remote": None, "bundle": None, "inventory": None, "untracked": 0, "ignored": 0, "unpushed": 0}
    if not (source / ".git").exists():
        return {**out, "reason": "not a git repository: nothing to bundle, nothing to list"}
    where = target / RETIRED_LOCAL
    where.mkdir(parents=True, exist_ok=True)
    exclude(target, RETIRED_LOCAL + "/")
    name = source.name
    remotes = [r for r in must(source, "remote", env=env).split() if r]
    has_head = git(source, "rev-parse", "--verify", "-q", "HEAD", env=env).returncode == 0
    if remotes:
        urls = [git(source, "remote", "get-url", x, env=env).stdout.strip() or x for x in remotes]
        out["remote"], out["remotes"] = urls[0], urls
        if has_head:  # commits on a local branch that no remote-tracking ref has: the remote alone loses them
            out["unpushed"] = int(must(source, "rev-list", "--count", "--branches", "--not", "--remotes",
                                          env=env).strip() or 0)
    if has_head and (not remotes or out["unpushed"]):
        bundle = where / f"{name}.bundle"
        made = git(source, "bundle", "create", str(bundle), "--all", env=env)
        if made.returncode != 0:
            raise RuntimeError(f"git bundle create failed: {(made.stderr or made.stdout).strip()[:300]}")
        checked = git(source, "bundle", "verify", str(bundle), env=env)
        if checked.returncode != 0:
            raise RuntimeError(f"git bundle verify failed: {(checked.stderr or checked.stdout).strip()[:300]}")
        out["bundle"] = str(bundle)
    untracked = must(source, "ls-files", "-z", "--others", "--exclude-standard", env=env).split("\0")
    ignored = must(source, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory",
                      env=env).split("\0")
    untracked, ignored = sorted(p for p in untracked if p), sorted(p for p in ignored if p)
    inv = where / f"{name}-inventory.json"
    inv.write_text(json.dumps({"source": str(source), "date": dt.date.today().isoformat(),
                               "untracked": untracked, "ignored": ignored}, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8", errors="surrogateescape")
    return {**out, "inventory": str(inv), "untracked": len(untracked), "ignored": len(ignored)}


def exclude(target: Path, line: str, why: str = "Retired source: bundle and inventory, never committed") -> None:
    f = target / ".git/info/exclude"
    f.parent.mkdir(parents=True, exist_ok=True)
    have = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    if line not in have:
        with f.open("a", encoding="utf-8") as h:
            h.write(f"\n# {why}\n{line}\n")


def literal_pattern(rel: str) -> str:
    """An ignore line that matches exactly this path from the top, whatever characters its name holds."""
    return "/" + re.sub(r"([*?\[\]\\])", r"\\\1", rel)


# --- after the swap: what Git never carries, from the old folder ------------------------------------

def carry_machine(brain: Path, old: Path, entries: dict) -> dict:
    """The old folder's local settings merged into the new brain's (its keys win; autoMemoryDirectory is then set
    to this folder by the brain's own attach_machine.py), and the files left behind as secret by name: never
    opened here (a sandboxed agent is denied them), kept out of Git, listed with the exact command that copies
    each one. The list stays in SECRETS_LIST, and the doctor warns until every file is in place. Never raises."""
    out, warnings = {}, []
    src, dst = old / LOCAL_SETTINGS, brain / LOCAL_SETTINGS
    if src.is_file() and not src.is_symlink():
        try:
            mine = json.loads(src.read_text(encoding="utf-8"))
            if not isinstance(mine, dict):
                raise ValueError("not a JSON object")
            here = read_json(dst)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(json.dumps({**here, **mine}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            out["local_settings"] = "carried"
        except (OSError, ValueError) as exc:
            warnings.append(f"{LOCAL_SETTINGS} of the old folder not carried ({type(exc).__name__}: {exc}"[:300]
                            + f"): copy its keys into {dst} by hand")
    try:
        out["attached"] = load("pangea_attach_machine", brain / ATTACH).attach(brain)
    except Exception as exc:  # noqa: BLE001  the swap is done: a warning, never a failure
        warnings.append(f"local settings not attached to this folder ({type(exc).__name__}: {exc}"[:300]
                        + f"): run python3 {ATTACH} in {brain}")
    secrets = sorted(rel for rel, e in (entries or {}).items()
                     if isinstance(e, dict) and e.get("group") == "left" and e.get("why") == SECRET_WHY)
    if secrets:
        try:
            for rel in secrets:
                exclude(brain, literal_pattern(rel), "Secret by name, copied by hand from the retired folder")
            (brain / RETIRED_LOCAL).mkdir(parents=True, exist_ok=True)
            exclude(brain, RETIRED_LOCAL + "/")
            (brain / SECRETS_LIST).write_text(json.dumps({"from": str(old), "paths": secrets}, indent=1,
                                                         ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as exc:
            warnings.append(f"the secrets list was not written ({type(exc).__name__}): keep the commands below")
        out["copy_by_hand"] = [copy_command(old, brain, rel) for rel in secrets]
    if warnings:
        out["warnings"] = warnings
    return out


def copy_command(old: Path, brain: Path, rel: str) -> str:
    """The exact command that copies one secret: a folder (its plan entry ends in /) with -R."""
    folder, rel = rel.endswith("/"), rel.rstrip("/")
    return ((f"mkdir -p {shlex.quote(str((brain / rel).parent))} && " if "/" in rel else "")
            + f"cp -p{'R' if folder else ''} {shlex.quote(str(old / rel))} {shlex.quote(str(brain / rel))}")


def repo_key(url) -> str:
    """One spelling per repository: git@host:a/b.git, ssh://git@host/a/b and https://host/a/b/ are one."""
    u = str(url or "").strip()
    scp = re.match(r"^(?:[^@/\s]+@)?([\w.-]+):(?!//)(.+)$", u)
    if scp and not re.match(r"^[A-Za-z]:[\\/]", u):
        host, path = scp.groups()
    else:
        parts = urllib.parse.urlsplit(u)
        if not parts.scheme or parts.scheme == "file":
            return "file:" + os.path.realpath(parts.path if parts.scheme else u).removesuffix(".git").rstrip("/")
        host, path = parts.hostname or "", parts.path
    return host.lower() + "/" + path.strip("/").removesuffix(".git").lower()


def github_step(brain: Path, mode, name=None, old_remote=None, gh="gh", env=None) -> dict:
    """The new brain's own GitHub repository, after the swap. Its history is new, so the old folder's remote is
    never used (pushing there would need a force). mode None or "skip": nothing, the one-liner to run later;
    "create": a private `<name>-brain` with gh; a URL: that remote, pushed. A failure is reported with the
    command to run, never raised: the brain works without a remote. Never raises."""
    repo = f"{name or brain.name}-brain"
    create = (f"cd {shlex.quote(str(brain))} && {gh} repo create {shlex.quote(repo)} --private --source . "
              "--remote origin --push")
    try:
        have = [x for x in must(brain, "remote", env=env).split() if x]
    except RuntimeError as exc:
        return {"result": "failed", "reason": str(exc)[:300]}
    if have:
        url = git(brain, "remote", "get-url", have[0], env=env).stdout.strip()
        return {"result": "skipped", "reason": f"the brain already has a remote: {have[0]} {url}".strip()}
    if mode in (None, "", "skip"):
        return {"result": "skipped", "next": create}
    if mode == "create":
        p = run([gh, "repo", "create", repo, "--private", "--source", ".", "--remote", "origin", "--push"],
                cwd=brain, env=env, timeout=600)
        added = git(brain, "remote", "get-url", "origin", env=env)
        if p.returncode == 0 and added.returncode == 0:
            return {"result": "created", "repo": repo, "url": added.stdout.strip()}
        out = {"result": "failed", "reason": (p.stderr or p.stdout or "").strip()[:300] or f"exit {p.returncode}"}
        out["next"] = (f"cd {shlex.quote(str(brain))} && git push -u origin HEAD" if added.returncode == 0 else create)
        return out
    url = str(mode)
    olds = [old_remote] if isinstance(old_remote, str) else list(old_remote or ())
    if any(repo_key(url) == repo_key(o) for o in olds if o):
        return {"result": "refused", "reason": f"{url} is the old folder's remote: the new brain's history is "
                                               "unrelated, so a push there would need a force. Make a new repository"}
    push = f"cd {shlex.quote(str(brain))} && git push -u origin HEAD"
    p = git(brain, "remote", "add", "origin", url, env=env)
    if p.returncode != 0:
        return {"result": "failed", "reason": (p.stderr or p.stdout).strip()[:300],
                "next": f"cd {shlex.quote(str(brain))} && git remote add origin {shlex.quote(url)} && git push -u origin HEAD"}
    p = git(brain, "push", "-u", "origin", "HEAD", env=env)
    if p.returncode != 0:
        return {"result": "failed", "reason": (p.stderr or p.stdout).strip()[:300], "next": push}
    return {"result": "pushed", "url": url}


# --- swap -----------------------------------------------------------------------------------------

def uid() -> int:
    return os.getuid() if hasattr(os, "getuid") else 0


def label_of(plist: str) -> str:
    try:
        d = plistlib.loads(Path(plist).read_bytes())
        if isinstance(d, dict) and d.get("Label"):
            return str(d["Label"])
    except Exception:  # noqa: BLE001  an unreadable plist: its file name stands in
        pass
    return Path(plist).stem


def free_old(parent: Path, name: str) -> Path:
    base = parent / RETIRED_DIR
    cand, n = base / f"{name}-old", 2
    while os.path.lexists(cand):
        cand, n = base / f"{name}-old-{n}", n + 1
    return cand


def hold_source_locks(source: Path, owner: str) -> tuple:
    """(held names, refusal or None, warnings). Only a kernel with lock.py has them; an older brain has nothing
    to hold. A lock another run holds refuses the swap; a lock tool that cannot run (an old or broken kernel)
    is a warning: the launchd jobs are stopped anyway, and the old brain is being retired."""
    cli = source / LOCK_CLI
    if not cli.is_file():
        return [], None, []
    held, warnings = [], []
    for name in SOURCE_LOCKS:
        p = run([sys.executable, str(cli), "acquire", name, "--owner", owner, "--ttl", "60", "--root", str(source)])
        if p.returncode == 3:
            release_source_locks(source, held, owner)
            return [], f"the source's {name} lock is held by another run (a session's update or push): try again", []
        if p.returncode != 0:
            last = ((p.stderr or p.stdout).strip().splitlines() or ["no output"])[-1]
            warnings.append(f"the source's {name} lock could not be taken ({last[:160]}): not held")
            continue
        held.append(name)
    return held, None, warnings


def release_source_locks(root: Path, held: list, owner: str) -> None:
    cli = root / LOCK_CLI
    for name in held:
        if cli.is_file():
            run([sys.executable, str(cli), "release", name, "--owner", owner, "--root", str(root)])


def swap(source, target, jobs=(), launchctl="launchctl", env=None, before_move=None) -> dict:
    """Put `target` at `source`'s path; the source goes to <parent>/retired/<name>-old. Rolls back on failure.
    `before_move()` runs once the jobs are stopped and the run locks held, before the first rename: it returns
    a dict for the result, or raises to stop (the jobs are then started again). Ctrl-C is ignored while jobs
    stop and start and folders move (a half-done swap is worse); during `before_move()`, which can take minutes
    on a big brain, it stops the swap and the jobs are started again."""
    restore = ignore_sigint()
    try:
        return _swap(source, target, jobs, launchctl, env, before_move)
    finally:
        restore()


def _swap(source, target, jobs, launchctl, env, before_move) -> dict:
    source, target = Path(source), Path(target)
    domain = f"gui/{uid()}"
    r = {"result": "refused", "source": str(source), "target": str(target), "old": None, "steps": [],
         "reason": "", "manual": []}
    # Preflight: every check before the first change.
    if not source.is_dir() or not target.is_dir():
        return {**r, "reason": f"missing: {source if not source.is_dir() else target}"}
    if source.resolve() == target.resolve() or source.parent.resolve() != target.parent.resolve():
        return {**r, "reason": "the new brain must sit beside the source, in the same folder"}
    parent = source.parent
    old = free_old(parent, source.name)
    try:
        old.parent.mkdir(exist_ok=True)
    except OSError as exc:
        return {**r, "reason": f"cannot create {old.parent}: {type(exc).__name__} (run it in a Terminal)"}
    if not os.access(parent, os.W_OK) or not os.access(old.parent, os.W_OK):
        return {**r, "reason": f"cannot write {parent} or {old.parent} (run it in a Terminal)"}
    try:
        if os.stat(parent).st_dev != os.stat(old.parent).st_dev:
            return {**r, "reason": f"{old.parent} is on another volume: a rename would copy"}
    except OSError as exc:
        return {**r, "reason": f"{type(exc).__name__}: {exc}"}
    lock = parent / SWAP_LOCK
    try:
        os.mkdir(lock)
    except FileExistsError:
        return {**r, "reason": f"another swap is running beside it ({lock}); if none is, remove that folder"}
    except OSError as exc:
        return {**r, "reason": f"cannot create {lock}: {type(exc).__name__} (run it in a Terminal)"}
    owner = f"pangea-swap-{os.getpid()}"
    held, refused, warnings = hold_source_locks(source, owner)
    if refused:
        shutil.rmtree(lock, ignore_errors=True)
        return {**r, "reason": refused}
    if warnings:
        r["warnings"] = warnings
    jobs = [{**j, "label": j.get("label") or label_of(j["plist"])} for j in jobs]
    lc = lambda *a: run([launchctl, *a], env=env)  # noqa: E731
    loaded = [j for j in jobs if lc("print", f"{domain}/{j['label']}").returncode == 0]
    done = []  # (step, job or None): undone in reverse order
    r["old"] = str(old)

    def step(name, ok, detail=""):
        r["steps"].append({"step": name, "ok": ok, **({"detail": detail} if detail else {})})
        return ok

    try:
        for j in loaded:
            p = lc("bootout", domain, j["plist"])
            if not step(f"bootout {j['label']}", p.returncode == 0, (p.stderr or p.stdout).strip()[:200]):
                raise RuntimeError(f"bootout {j['label']} failed")
            done.append(("bootout", j))
        if before_move:
            allow = allow_sigint()
            try:
                info = before_move()
            except (RuntimeError, KeyboardInterrupt):
                raise
            except Exception as exc:  # noqa: BLE001  any failure here stops the swap and restarts the jobs
                step("source checked", False, f"{type(exc).__name__}: {exc}"[:200])
                raise RuntimeError(f"checking the source failed: {type(exc).__name__}: {exc}"[:400]) from None
            finally:
                allow()
            step("source checked", True)
            if info:
                r["checked"] = info
        try:
            rename(source, old)
        except OSError as exc:
            step("move source to retired", False, f"{type(exc).__name__}: {exc}")
            raise RuntimeError("moving the source failed") from None
        step("move source to retired", True)
        done.append(("source->old", None))
        try:
            rename(target, source)
        except OSError as exc:
            step("move new brain in place", False, f"{type(exc).__name__}: {exc}")
            raise RuntimeError("moving the new brain failed") from None
        step("move new brain in place", True)
        done.append(("target->source", None))
        for j in loaded:
            p = lc("bootstrap", domain, j["plist"])
            if not step(f"bootstrap {j['label']}", p.returncode == 0, (p.stderr or p.stdout).strip()[:200]):
                raise RuntimeError(f"bootstrap {j['label']} failed")
            done.append(("bootstrap", j))
        for j in loaded:
            p = lc("print", f"{domain}/{j['label']}")
            if not step(f"loaded {j['label']}", p.returncode == 0, (p.stderr or p.stdout).strip()[:200]):
                raise RuntimeError(f"{j['label']} is not loaded after bootstrap")
    except (RuntimeError, KeyboardInterrupt) as exc:
        r["reason"] = str(exc) if isinstance(exc, RuntimeError) else "interrupted (Ctrl-C)"
        failed = rollback(done, source, target, old, domain, lc)
        if failed:
            r.update(result="rollback-failed", manual=failed)
        else:
            r.update(result="rolled-back", old=None)
        return r
    finally:
        # Owner-scoped release, so trying both places is harmless: after a partial rollback the source's
        # folder (and its locks) may sit at either path.
        for root in (source, old):
            release_source_locks(root, held, owner)
        shutil.rmtree(lock, ignore_errors=True)
    stamped = stamp_old_at(source, old, env)
    if stamped:
        r.setdefault("warnings", []).append(stamped)
    r.update(result="swapped", jobs=[j["label"] for j in loaded],
             not_loaded_before=[j["label"] for j in jobs if j not in loaded])
    return r


def allow_sigint():
    """Let Ctrl-C raise again until the returned function is called (then ignored again); no-op off the main
    thread."""
    import signal
    try:
        prev = signal.signal(signal.SIGINT, signal.default_int_handler)
    except ValueError:
        return lambda: None
    return lambda: signal.signal(signal.SIGINT, prev)


def ignore_sigint():
    """Ignore Ctrl-C until the returned function is called; a no-op off the main thread (tests use threads)."""
    import signal
    try:
        prev = signal.signal(signal.SIGINT, signal.SIG_IGN)
    except ValueError:
        return lambda: None
    return lambda: signal.signal(signal.SIGINT, prev)


def rollback(done: list, source: Path, target: Path, old: Path, domain: str, lc) -> list:
    """Undo `done` in reverse. Returns the manual commands for what could not be undone (empty: all undone)."""
    manual = []
    for what, j in reversed(done):
        if what == "bootstrap":
            if lc("bootout", domain, j["plist"]).returncode != 0:
                manual.append(f"launchctl bootout {domain} \"{j['plist']}\"")
        elif what == "target->source":
            try:
                rename(source, target)
            except OSError:
                manual.append(f"mv \"{source}\" \"{target}\"")
        elif what == "source->old":
            try:
                rename(old, source)
            except OSError:
                manual.append(f"mv \"{old}\" \"{source}\"")
        elif what == "bootout":
            if lc("bootstrap", domain, j["plist"]).returncode != 0:
                manual.append(f"launchctl bootstrap {domain} \"{j['plist']}\"")
    return manual


def stamp_old_at(brain: Path, old: Path, env=None) -> str:
    """Record and commit where the source went. Returns a warning ('' when done): the swap itself is complete."""
    f = brain / MIGRATED
    if not f.is_file():
        return ""
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["old_at"] = str(old)
        f.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        return f"old_at not recorded in {MIGRATED}: {type(exc).__name__}: {exc}"[:300]
    # The identity of the brain's own last commit (apply's), so a machine with no git identity still commits.
    who = git(brain, "log", "-1", "--format=%an%n%ae", env=env).stdout.splitlines()
    ident = ["-c", f"user.name={who[0]}", "-c", f"user.email={who[1]}"] if len(who) == 2 else []
    for args in (("add", "--", MIGRATED),
                 (*ident, "commit", "-q", "-m", "migrated: swapped in", "-m", f"The source now sits at {old}.",
                  "--", MIGRATED)):
        p = git(brain, *args, env=env)
        if p.returncode != 0:
            return f"old_at written but not committed ({(p.stderr or p.stdout).strip()[:200]}): commit {MIGRATED}"
    return ""


# --- the one command --------------------------------------------------------------------------------

def migrate_cmd(source, values=None, profile=None, excludes=(), do_swap=True, release=HERE, env=None,
                launchctl="launchctl", github=None, name=None, gh="gh") -> dict:
    mig = load("pangea_migrate", Path(release) / "migrate.py")
    source = Path(source).expanduser().resolve()
    target = source.parent / f"{source.name}-pangea"
    r = {"result": "failed", "step": "plan", "source": str(source), "target": str(target)}
    plan_file = source.parent / f"{target.name}.migrate-plan.json"
    state_file = source.parent / f"{target.name}{STATE_SUFFIX}"

    def make_plan(decisions=None):
        p = mig.plan(source, target, release, values or {}, profile, None, env=env, decisions_file=decisions,
                     excludes=list(excludes), auto=True)
        if p.get("result") != "planned":
            return {**r, "result": p.get("result", "failed"), "plan": p}
        if p.get("review"):  # what auto could not settle: by the owner's agent in the plan file, then the same command
            return {**r, "result": "needs-decisions", "plan_file": str(plan_file), "review": p["review"]}
        return None

    state = read_json(state_file)
    resumed = bool(state.get("applied")) and state.get("source") == str(source) and target.is_dir()
    if read_json(source / MIGRATED).get("old_at") and not resumed:
        return {**r, "result": "refused", "reason": f"{source} is already a migrated brain, swapped in "
                f"(its old folder: {read_json(source / MIGRATED)['old_at']}): nothing to migrate"}
    if resumed:  # apply is done: a re-run after a rolled-back swap, --no-swap or a failed retire goes on
        r.update(step="apply", apply={"result": "migrated", "resumed": True})
    else:
        if not plan_file.is_file():
            stop = make_plan()
            if stop:
                return stop
        a = mig.apply(source, target, release, None, env, auto=True)
        if a.get("result") == "refused" and "the plan is for release" in str(a.get("reason")):
            prev = plan_file.with_name(plan_file.name[:-len(".json")] + ".prev.json")
            os.replace(plan_file, prev)  # an older release's plan: made again, its decisions carried over
            stop = make_plan(prev)
            if stop and not plan_file.is_file():  # no new plan was written: the old one comes back
                os.replace(prev, plan_file)
            if stop:
                return {**stop, "replanned_from": str(prev)}
            a = mig.apply(source, target, release, None, env, auto=True)
        r.update(step="apply", apply={k: a.get(k) for k in ("result", "reason", "problems", "report", "replanned")
                                       if a.get(k)})
        if a.get("result") != "migrated":
            out = {**r, "result": a.get("result", "failed")}
            if "the target exists and is not empty" in str(a.get("reason")):
                out["next"] = (f"{target} is left from an earlier run that did not finish apply: look at it, "
                               f"move it away, then run the same command again")
            return out
        state_file.write_text(json.dumps({"applied": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                                          "source": str(source), "target": str(target)}) + "\n", encoding="utf-8")
    doc = read_json(plan_file)
    if not doc:  # its jobs are what the swap stops and starts again: never swap blind
        return {**r, "result": "refused", "reason": f"the plan {plan_file} is missing or unreadable"}
    jobs = doc.get("jobs") or []
    r["step"] = "retire"
    try:
        r["retire"] = retire_prep(source, target, env)
    except Exception as exc:  # noqa: BLE001  reported, never raised: nothing has moved yet
        return {**r, "reason": f"{type(exc).__name__}: {exc}"[:400]}
    if not do_swap:
        return {**r, "result": "migrated", "step": "done"}
    r["step"] = "swap"

    def before_move() -> dict:
        """Under the source's run locks, jobs stopped: the source as migrated (commits, and every file the plan
        pins, committed or not, by apply's own digest check); late working state copied."""
        rec = read_json(target / MIGRATED)
        again = f"move {target} and {state_file.name} away, then run the same command again"
        head = rec.get("head")
        if head and (source / ".git").exists():
            now = git(source, "rev-parse", "-q", "--verify", "HEAD", env=env).stdout.strip()
            if now != head:
                raise RuntimeError(f"the source has commits the new brain lacks (HEAD {now[:12]}, migrated from "
                                   f"{head[:12]}): {again}")
        if rec.get("digest"):
            change = mig.source_change(source, rec["digest"], doc.get("entries") or {}, env,
                                       excludes=doc.get("excludes") or ())
            if change:
                raise RuntimeError(f"{change}: {again}")
        copied = mig.sync_live(source, target, doc, env) if doc.get("entries") else []
        return {"working_state_copied": len(copied)} if copied else {}

    s = swap(source, target, jobs, launchctl=launchctl, env=env, before_move=before_move)
    r["swap"] = s
    if s["result"] == "swapped":  # done: the plan goes with the new brain, local, so nothing re-applies it
        try:
            (source / RETIRED_LOCAL).mkdir(parents=True, exist_ok=True)
            exclude(source, RETIRED_LOCAL + "/")
            os.replace(plan_file, source / RETIRED_LOCAL / plan_file.name)
            state_file.unlink()
        except OSError as exc:
            s.setdefault("warnings", []).append(f"{plan_file.name} or {state_file.name} left beside the brain: "
                                                f"{type(exc).__name__}; delete them")
        r["machine"] = carry_machine(source, Path(s["old"]), doc.get("entries") or {})
        ret = r.get("retire") or {}
        r["github"] = github_step(source, github, name, ret.get("remotes") or ret.get("remote"), gh, env)
    return {**r, "result": s["result"], **({"step": "done"} if s["result"] == "swapped" else {})}


def read_json(path: Path) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "install":
        inst = load("pangea_install", HERE / "install.py")
        sys.argv = [str(HERE / "install.py"), *argv[1:]]  # install.py reads its own argv
        return inst.main()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("install", help="install a new brain (install.py's options)")
    m = sub.add_parser("migrate", help="plan, apply, retire the source and swap the new brain in")
    m.add_argument("--source", required=True)
    m.add_argument("--value", action="append", default=[], metavar="KEY=VALUE")
    m.add_argument("--profile")
    m.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    m.add_argument("--no-swap", action="store_true", help="stop after apply and retire; the source stays in place")
    m.add_argument("--github", metavar="create|skip|URL",
                   help="after the swap: create a private <name>-brain with gh, push to URL, or skip (the default: "
                        "the result gives the command)")
    m.add_argument("--name", help="the GitHub repository is <name>-brain (default: the source folder's name)")
    a = ap.parse_args(argv)
    values = {}
    for kv in a.value:
        k, sep, v = kv.partition("=")
        if not sep:
            ap.error(f"--value needs KEY=VALUE: {kv}")
        values[k.strip()] = v
    r = migrate_cmd(a.source, values, a.profile, a.exclude, not a.no_swap, github=a.github, name=a.name)
    print(json.dumps(r, indent=1, ensure_ascii=False))
    return 0 if r["result"] == ("migrated" if a.no_swap else "swapped") else 1


if __name__ == "__main__":
    sys.exit(main())
