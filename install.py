#!/usr/bin/env python3
"""Install the brain kernel into a folder (deterministic, no network).

Usage: install.py --target DIR --owner NAME --brain-name NAME
                  [--owner-id ID] [--timezone TZ] [--permission-mode MODE]
                  (--profile company|personal | --brain-kind personal|shared)
                  [--lead NAME] [--prefill FILE] [--no-verify] [--check]

Verifies files/ and profiles/ against the KERNEL.md manifest (--check stops
there), copies files/ into DIR with placeholders filled, never overwriting an
existing file (conflicts → exit 2, nothing written). With --profile, the
profile's files/ are layered on top (a profile file replaces the kernel file
at the same path), its append/ fragments are appended to the kernel files,
and settings.merge.json / config.merge.json are merged into
.claude/settings.json and the brain-config block (lists extended without
duplicates). --prefill copies a file of unconfirmed scope proposals to
.brain/scope-prefill.md. Creates local state (runtime,
auto memory, settings.local.json) with the brain's own attach_machine.py, runs `git init` if DIR is not a repository
(no staging, no commit), writes .brain/migrations/0001-kernel-install.md, then
runs the test suite and brain_lint --bootstrap. Prints one JSON summary.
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


def manifest_problems() -> list:
    """files/ and profiles/ must match KERNEL.md exactly (sha256[:12] per file, nothing missing or extra).

    Rows for files/ are relative to files/; rows for profiles start with `profiles/`.
    """
    rows = dict(re.findall(r"^\| `([^`]+)` \| ([0-9a-f]{12}) \|$",
                           (HERE / "KERNEL.md").read_text(encoding="utf-8"), re.M))
    have = {p.relative_to(FILES).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()[:12]
            for p in FILES.rglob("*") if p.is_file() and p.name != ".DS_Store"}
    if PROFILES.is_dir():
        have.update({p.relative_to(HERE).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()[:12]
                     for p in PROFILES.rglob("*") if p.is_file() and p.name != ".DS_Store"})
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


def suite_result(target, timeout: float = SUITE_TIMEOUT) -> dict:
    """The install report's tests line: exit code and the run's last summary lines."""
    code, out, timed_out = run_suite(target, timeout)
    if timed_out:
        return {"exit": code, "summary": out}
    tail = [l for l in out.splitlines() if re.match(r"^(Ran \d+ tests|OK|FAILED)", l)][-2:]
    return {"exit": code, "summary": " · ".join(tail) or out.strip()[-300:]}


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
    layer = {k: v for k, v in layer.items() if Path(k).name != ".DS_Store"}
    out = {}
    for rel, p in sorted(layer.items()):
        if p.suffix in TEXT_SUFFIXES:
            out[rel] = fill(p.read_text(encoding="utf-8"), values, p.suffix == ".json").encode("utf-8")
        else:
            out[rel] = p.read_bytes()
    applied = []
    if pdir is not None:
        for frag in sorted((pdir / "append").rglob("*")) if (pdir / "append").is_dir() else []:
            if frag.is_file() and frag.name != ".DS_Store":
                rel = frag.relative_to(pdir / "append").as_posix()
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


def write_lock(target: Path, values: dict, profile: str | None, files: dict) -> None:
    """Record what the kernel wrote (sha256 per file), so an update can tell the
    owner's edits from the kernel's text and merge them."""
    lock = {"version": values["{{KERNEL_VERSION}}"], "profile": profile,
            "values": {k: v for k, v in values.items() if k != "{{KERNEL_VERSION}}"},
            "seed": sorted(r for r in files if is_seed(r)),
            "files": {r: hashlib.sha256(d).hexdigest() for r, d in sorted(files.items())}}
    (target / LOCK).write_text(json.dumps(lock, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", default=".")
    ap.add_argument("--owner", help="the owner's display name, as they want to be called (required unless --check)")
    ap.add_argument("--owner-id", help="lowercase actor id (default: owner lowercased)")
    ap.add_argument("--brain-name", help="required unless --check")
    ap.add_argument("--timezone", default="Europe/Rome")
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
        print(json.dumps({"ok": False, "error": "Python 3.10+ required"}))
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
    files, applied = render(values, pdir.name if pdir is not None else None)
    extra = [".brain/scope-prefill.md"] if prefill else []
    conflicts = [rel for rel in sorted(files) + extra if (target / rel).exists()]
    if conflicts:
        print(json.dumps({"ok": False, "error": "target already has kernel files; nothing written",
                          "conflicts": conflicts[:50], "conflict_count": len(conflicts)}, indent=1))
        return 2
    for rel, data in sorted(files.items()):
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    write_lock(target, values, a.profile, files)
    if prefill:
        (target / ".brain/scope-prefill.md").write_text(prefill.read_text(encoding="utf-8"), encoding="utf-8")
        applied.append("prefill .brain/scope-prefill.md")
    sources = list(files)
    for script in list(target.joinpath(".claude").rglob("*.py")) + list(target.joinpath(".brain/tools").glob("*.py")):
        script.chmod(0o755)

    # Local, untracked state: the same code a second computer's clone runs (plan 0.3.64 item 5).
    attach_py = target / ".claude/skills/brain-lint/scripts/attach_machine.py"
    spec = importlib.util.spec_from_file_location("brain_attach_machine", attach_py)
    attach_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(attach_mod)
    try:
        attach_mod.attach(target)
    except (attach_mod.AttachError, OSError) as exc:
        print(json.dumps({"ok": False, "error": f"kernel written, local state not: {exc}",
                          "fix": "fix that, then run python3 .claude/skills/brain-lint/scripts/attach_machine.py"}))
        return 2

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
    if not a.no_verify:
        results["tests"] = suite_result(target)
        code, out = run([sys.executable, ".claude/skills/brain-lint/scripts/brain_lint.py", "--bootstrap"], str(target))
        results["brain_lint"] = {"exit": code, "summary": out.splitlines()[-1] if out else ""}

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
| Memory | written directly with origin labels (memory-policy § 9.2) |
| Claude Code | {cc} |
| Python | {values['{{PYTHON}}']} |
| OS | {platform.platform()} |
| Location | {icloud_hint(target)}; runtime in `.brain/runtime.nosync/` |
| Git | {git} |
| Project lead | {a.lead if a.brain_kind == "shared" else "n/a"} |
| Profile | {a.profile or "none"}{" (" + "; ".join(applied) + ")" if applied else ""} |
| Compute budgets | {compute} (`.brain/runtime.nosync/compute/profile.json`) |
| Test suite | {results.get('tests', {}).get('summary', 'not run')} |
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
    mig = target / ".brain/migrations/0001-kernel-install.md"
    mig.write_text(record, encoding="utf-8")
    ok = all(r["exit"] == 0 for r in results.values())
    print(json.dumps({"ok": ok, "target": str(target), "kernel": values["{{KERNEL_VERSION}}"],
                      "files": len(sources), "profile": a.profile, "applied": applied, "git": git, "claude_code": cc,
                      "location": icloud_hint(target), "compute": compute, **results}, indent=1, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
