#!/usr/bin/env python3
"""Brain doctor: one read-only health report for a brain, with a fix for each problem.

Usage: python3 .claude/skills/brain-lint/scripts/doctor.py [--root DIR] [--json]

Runs the checks the brain already has and puts them in one list:
  - python: the interpreter is 3.10 or newer;
  - brain_lint: structure, config, settings, skills, journal, secrets, wiki and
    memory lints (each error is a FAIL, warnings are one WARN);
  - brain_check: Claude Code CLI, hook scripts that exist, Mods, runtimes;
  - machine: a clone on this computer has its local settings (attach_machine.py)
    and has run a first session (plan 0.3.64 item 5);
  - sandbox globs (Linux only): files a denyWrite glob covers but no exact path names;
  - excluded scripts: a script sandbox.excludedCommands runs unsandboxed that a session can edit;
  - library path (Linux only): an empty or relative LD_LIBRARY_PATH element those commands inherit;
  - migration secrets: after a migration's swap, the files the old folder held as
    secret by name (.brain/retired.nosync/secrets-to-copy.json) are in place;
  - pangea: whether the brain is connected to Pangea and how the last update went.
Output: one line per check (OK / WARN / FAIL, then `fix:`), or JSON. Exit 1 if any
FAIL. It never writes, installs or updates anything (the news digest rb-032, kernel 0.3.49).
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
HOOKS_LIB = HERE.parents[2] / "hooks" / "_lib"

LOCK = ".brain/kernel-lock.json"
LAST = ".brain/runtime.nosync/pangea/last.json"
UPDATER = ".claude/skills/daily-journal/scripts/pangea_update.py"
# The kit ships brain_check next to this script; the origin brain keeps it in projects/.
BRAIN_CHECK = (".claude/skills/brain-lint/scripts/brain_check.py",
               "projects/brain-system/brain-check/brain_check.py")
LINT_FIX = "run `python3 .claude/skills/brain-lint/scripts/brain_lint.py` and ask the model to fix each ERROR (brain-lint skill)"

results: list[dict] = []


def add(level: str, check: str, detail: str, fix: str | None = None) -> None:
    results.append({"level": level, "check": check, "detail": detail, **({"fix": fix} if fix else {})})


def check_python() -> None:
    v = sys.version_info
    if v >= (3, 10):
        add("OK", "python", f"{v.major}.{v.minor}.{v.micro}")
    else:
        add("FAIL", "python", f"{v.major}.{v.minor} is older than 3.10", "install Python 3.10 or newer (python.org)")


def check_lint(root: Path, today: dt.date) -> None:
    try:
        import brain_lint
        errors, warnings = brain_lint.check(root, False, today)
    except Exception as exc:  # a broken lint is itself a finding
        add("FAIL", "brain_lint", f"could not run: {type(exc).__name__}: {exc}", LINT_FIX)
        return
    for e in errors:
        add("FAIL", "brain_lint", e, LINT_FIX)
    if warnings:
        add("WARN", "brain_lint", f"{len(warnings)} warnings, first: {warnings[0]}",
            "run `python3 .claude/skills/brain-lint/scripts/brain_lint.py` to see them all; fix them when convenient")
    if not errors and not warnings:
        add("OK", "brain_lint", "0 errors, 0 warnings")
    elif not errors:
        add("OK", "brain_lint", "0 errors")


def check_tools(root: Path) -> None:
    script = next((root / p for p in BRAIN_CHECK if (root / p).is_file()), None)
    if script is None:
        add("WARN", "brain_check", "brain_check.py not found",
            "reinstall the kernel or update from Pangea: the kit ships it in .claude/skills/brain-lint/scripts/")
        return
    try:
        p = subprocess.run([sys.executable, str(script), "--json"], cwd=root,
                           capture_output=True, text=True, timeout=300)
        rep = json.loads(p.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        add("FAIL", "brain_check", f"could not run: {type(exc).__name__}", f"run `python3 {script.relative_to(root)}` and read its error")
        return
    for r in rep.get("results", []):
        fix = r.get("fix") or ("see `brain_check.py` output" if r["level"] != "OK" else None)
        add(r["level"], f"brain_check {r['check']}", r["detail"], fix)


def check_pangea(root: Path) -> None:
    if not (root / LOCK).is_file():
        add("WARN", "pangea", "not connected: no .brain/kernel-lock.json, so this brain does not update by itself",
            f"python3 {UPDATER} connect --dry-run   (then without --dry-run)")
        return
    try:
        last = json.loads((root / LAST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        add("WARN", "pangea", "connected, no update run yet",
            f"python3 {UPDATER} run --force")
        return
    res, reason = last.get("result", "?"), last.get("reason", "")
    if res in ("updated", "up-to-date", "skipped", "connected"):
        add("OK", "pangea", f"last update: {res}" + (f" ({last.get('to')})" if last.get("to") else ""))
    elif res in ("failed", "refused"):
        add("FAIL", "pangea", f"last update {res}: {reason}",
            f"read {LAST}; fix the cause it names, then python3 {UPDATER} run --force")
    else:
        add("WARN", "pangea", f"last update: {res} {reason}".strip(), f"python3 {UPDATER} status")


ATTACH_FIX = ("in Terminal, from this folder: python3 .claude/skills/brain-lint/scripts/attach_machine.py "
              "(Claude Code's sandbox protects this file)")
SESSION_FIX = ("open Claude Code in this folder once (VS Code: File > Open Folder, then the Claude chat); "
               "its first session pulls, checks for kernel updates and opens the journal")


def check_machine(root: Path) -> None:
    """What a fresh clone on another computer lacks (plan 0.3.64 item 5): local settings and a first session."""
    local = root / ".claude/settings.local.json"
    want = (root / "memory/auto").resolve()
    problem = None
    if not local.is_file() or local.stat().st_size == 0:
        problem = ".claude/settings.local.json missing (a fresh clone on this computer), so auto memory is not kept in memory/auto/"
    else:
        try:
            cfg = json.loads(local.read_text(encoding="utf-8"))
            amd = cfg.get("autoMemoryDirectory") if isinstance(cfg, dict) else None
        except (OSError, ValueError):
            cfg, amd = None, None
        if not isinstance(cfg, dict):
            problem = ".claude/settings.local.json is not a valid JSON object"
        elif not amd:
            problem = ".claude/settings.local.json has no autoMemoryDirectory"
        elif Path(os.path.expanduser(str(amd))).resolve() != want:
            problem = f"autoMemoryDirectory points to another folder ({amd}), not this brain's memory/auto/"
    if problem:
        add("WARN", "machine settings", problem, ATTACH_FIX)
    else:
        add("OK", "machine settings", "local settings point to this folder")
    runtime = root / ".brain/runtime.nosync"
    if not runtime.is_dir() or not any(runtime.iterdir()):
        add("WARN", "machine session",
            "no Claude Code session has ever run in this folder on this computer: it never pulled, "
            "updated from Pangea or journaled here", SESSION_FIX)
    else:
        add("OK", "machine session", "sessions have run here")


def check_sandbox_globs(root: Path, platform: str | None = None) -> None:
    """Linux's sandbox (bubblewrap) ignores globs in denyWrite and enforces exact paths (work-brain probe 6b,
    2026-11-11; plan 0.3.64 item 15). The kit names the files it ships; a file the brain added under a glob
    is writable by Bash there. Silent on other systems and when the shared settings cannot be read."""
    if not (platform or sys.platform).startswith("linux"):
        return
    deny = []
    for name in (".claude/settings.json", ".claude/settings.local.json"):
        try:
            cfg = json.loads((root / name).read_text(encoding="utf-8"))
            deny += [d for d in cfg["sandbox"]["filesystem"]["denyWrite"] if isinstance(d, str)]
        except (OSError, ValueError, KeyError, TypeError):
            if name == ".claude/settings.json":
                return
    exact = {d for d in deny if not any(ch in d for ch in "*?[")}
    bare = []
    for d in deny:
        if not d.startswith("./") or d in exact or "**" in d:
            continue
        pat = d[2:].split("/")
        for p in sorted(root.rglob("*")):
            parts = p.relative_to(root).parts
            path = "./" + "/".join(parts)
            if (len(parts) == len(pat) and p.is_file() and path not in exact and path[2:] not in bare
                    and all(fnmatch.fnmatchcase(a, b) for a, b in zip(parts, pat))):
                bare.append(path[2:])
    if bare:
        add("WARN", "sandbox globs",
            f"on Linux the sandbox ignores globs, so Bash can write {len(bare)} protected file(s): {', '.join(bare)}",
            "add each exact path (`./<path>`) to sandbox.filesystem.denyWrite in .claude/settings.local.json")
    else:
        add("OK", "sandbox globs", "every file a denyWrite glob covers is also named exactly")


def check_excluded_scripts(root: Path, home: str | None = None) -> None:
    """A script that sandbox.excludedCommands runs outside the Bash sandbox must not be editable by a
    session (plan 0.3.64 item 20): inside the brain only under .claude/, never under guards.write_outside."""
    try:
        sys.path.insert(0, str(HOOKS_LIB))
        import shell_guard
        from brain_common import load_config
        cfg = load_config(root)
    except Exception as exc:  # noqa: BLE001 (a broken config is brain_lint's finding)
        add("WARN", "excluded scripts", f"could not read the brain's config ({type(exc).__name__})",
            LINT_FIX)
        return
    finally:
        if sys.path and sys.path[0] == str(HOOKS_LIB):
            sys.path.pop(0)
    exposed = shell_guard.exposed_scripts(root, cfg, shell_guard.excluded_entries(root, home))
    if exposed:
        names = "; ".join(f"{p} ({why}, entry `{e}`)" for p, e, why in exposed)
        add("WARN", "excluded scripts",
            f"{len(exposed)} script(s) run outside the Bash sandbox and a session can edit them: {names}",
            "move each script under .claude/ (or out of guards.write_outside) and point its "
            "sandbox.excludedCommands entry there, or drop the entry; until then, add each exact path to "
            "sandbox.filesystem.denyWrite in .claude/settings.json")
    else:
        add("OK", "excluded scripts", "no script run outside the sandbox is editable by a session")


def check_library_path(env=None, platform: str | None = None) -> None:
    """Linux only (plan 0.3.64 item 28b, work-brain diary 2026-11-23): sandbox.excludedCommands run with the
    session's environment. An empty or relative LD_LIBRARY_PATH element makes ld.so search the current
    directory, so a library a session plants in the brain root loads into every unsandboxed command."""
    if not (platform or sys.platform).startswith("linux"):
        return
    env = os.environ if env is None else env
    value = env.get("LD_LIBRARY_PATH")
    if not value:  # glibc ignores an unset or empty variable
        add("OK", "library path", "LD_LIBRARY_PATH is not set")
        return
    # glibc splits on ':' and ';'; $ORIGIN expands to the executable's own (absolute) folder.
    bad = [p for p in re.split(r"[:;]", value)
           if not p.startswith(("/", "$ORIGIN", "${ORIGIN}"))]
    if bad:
        shown = ", ".join("(empty)" if not p else p for p in bad)
        add("WARN", "library path",
            f"LD_LIBRARY_PATH has {len(bad)} empty or relative element(s) ({shown}): commands run outside "
            "the Bash sandbox would load libraries from the brain folder",
            'in the shell profile that sets it (e.g. ~/.bashrc), write '
            'export LD_LIBRARY_PATH="/your/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" and use absolute '
            "paths only; then restart VS Code")
    else:
        add("OK", "library path", "every LD_LIBRARY_PATH element is absolute")


SECRETS_LIST = ".brain/retired.nosync/secrets-to-copy.json"


def check_secrets(root: Path) -> None:
    """After a migration's swap (pangea.py): files the old folder held as secret by name, copied by hand.
    A name the sandbox will not stat counts as in place: only a missing one is reported."""
    listed = root / SECRETS_LIST
    if not listed.is_file():
        return
    try:
        doc = json.loads(listed.read_text(encoding="utf-8"))
        old, paths = str(doc["from"]), [str(p) for p in doc["paths"]]
    except (OSError, ValueError, KeyError, TypeError):
        add("WARN", "migration secrets", f"{SECRETS_LIST} cannot be read",
            "look at it, copy the secrets it names from the old folder, then delete it")
        return
    bad = [p for p in paths if p.startswith("/") or ".." in p.split("/")]
    missing = []
    for rel in paths:
        if rel in bad:
            continue
        try:
            os.lstat(root / rel.rstrip("/"))
        except FileNotFoundError:
            missing.append(rel)
        except OSError:
            pass
    if bad:
        add("WARN", "migration secrets", f"{SECRETS_LIST}: not a path inside the brain: {', '.join(bad)}",
            f"fix or delete {SECRETS_LIST}")
    if missing:
        cmds = [(f"mkdir -p {shlex.quote(str((root / r).parent))} && " if "/" in r else "")
                + f"cp -p{'R' if rel.endswith('/') else ''} {shlex.quote(old + '/' + r)} {shlex.quote(str(root / r))}"
                for rel, r in ((x, x.rstrip("/")) for x in missing)]
        add("WARN", "migration secrets",
            f"{len(missing)} secret file(s) of the old folder not copied yet: {', '.join(missing)}",
            "in Terminal (Claude Code's sandbox cannot read them): " + "; ".join(cmds))
    elif not bad:
        add("OK", "migration secrets", f"{len(paths)} secret file(s) of the old folder in place")


def read_brain_config(root: Path) -> dict:
    try:
        m = re.search(r"```json brain-config[ \t]*\n(.*?)\n```", (root / ".brain/config.md").read_text(encoding="utf-8"), re.S)
        cfg = json.loads(m.group(1)) if m else {}
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def check_night(root: Path) -> None:
    """The night job's effective mode and whether it can find `claude` (Pangea 0.3.70 R6); never a FAIL."""
    night = read_brain_config(root).get("night")
    night = night if isinstance(night, dict) else {}
    mode = night.get("mode", "shadow")
    if mode == "off":
        add("WARN", "night", "the night job is off: the brain does not learn from finished sessions",
            'set "night": {"mode": "shadow"} in .brain/config.md (night.mode shadow, or live)')
        return
    if mode not in ("shadow", "live"):
        add("WARN", "night", f"unknown mode {str(mode)[:40]!r}: the night job fails every night",
            "set night.mode in .brain/config.md to shadow, live or off")
        return
    add("OK", "night", f"mode {mode}" + (" (default)" if "mode" not in night else ""))
    configured = night.get("claude")
    on_path = bool(shutil.which("claude"))  # the job's own fallback (night_consolidate.claude_path)
    p = Path(os.path.expanduser(str(configured or "~/.local/bin/claude")))
    found = p.is_file() and os.access(p, os.X_OK)
    if configured:
        where = f"night.claude {configured} is missing or not executable"
    else:
        found = found or on_path
        where = "claude is not on PATH nor in ~/.local/bin"
    if not found:
        add("WARN", "night claude", where + (": the night job uses the claude on PATH instead" if on_path
                                             else ": the night job cannot run"),
            'set night.claude in .brain/config.md to the full path `which claude` prints in Terminal')


def check_git(root: Path) -> None:
    """A repository whose owner never committed (unborn HEAD): updates need a first commit (0.3.70 R6)."""
    if not (root / ".git").exists():
        return
    try:
        p = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "-q", "HEAD"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return
    if p.returncode != 0:
        add("WARN", "git", "no commit yet: the brain's history starts at its next update",
            "open a session (the updater makes the first commit), or run `git add -A` and `git commit -m first`")
    else:
        add("OK", "git", "history present")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(HERE.parents[3]))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    check_python()
    check_lint(root, dt.date.today())
    check_tools(root)
    check_machine(root)
    check_secrets(root)
    check_sandbox_globs(root)
    check_excluded_scripts(root)
    check_library_path()
    check_pangea(root)
    check_night(root)
    check_git(root)
    failed = any(r["level"] == "FAIL" for r in results)
    if a.json:
        print(json.dumps({"root": str(root), "ok": not failed, "results": results}, indent=1, ensure_ascii=False))
    else:
        for r in results:
            print(f"{r['level']:<4}  {r['check']}: {r['detail']}" + (f"\n      fix: {r['fix']}" if "fix" in r else ""))
        print("doctor: " + ("problems found" if failed else "no failures"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
