#!/usr/bin/env python3
"""Brain check: does every capability this brain relies on still work here?

Read-only, deterministic, stdlib only (event-journal proposal, part A). Run it
from anywhere inside a brain:
  python3 brain_check.py [--json]

What it checks, from evidence rather than from a hand-kept list:
  - Claude Code CLI version, and the function-hooks flag in the settings;
  - each Claude Mod in .brain/mods/ (local marketplace): installed and
    enabled, the copy the engine actually runs (plugin cache) has the repo's
    version and the same files, `claude plugin validate` and `claude plugin
    test` pass, and every
    event it hooks and every `$` call it makes exists in the types file;
  - the types file was written by the running CLI version;
  - every classic hook command in .claude/settings.json points to a script
    that exists (a missing one is silently inert under `[ -f ] && ... || true`
    and blocks every prompt without that guard);
  - the runtimes the brain uses start (python3, git, node, bun).
Output: one line per check (OK / WARN / FAIL), or JSON. Exit 1 if any FAIL.
It never installs, updates or edits anything: fixes are printed for {{OWNER}}.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

RUNTIME_EXCLUDE = {"node_modules", "tests", "types", ".DS_Store", "bun.lock", "package.json", "tsconfig.json"}
RUNTIMES = [("python3", ["python3", "--version"]), ("git", ["git", "--version"]),
            ("node", ["node", "--version"]), ("bun", ["bun", "--version"])]
FLAG = "CLAUDE_CODE_ENABLE_FUNCTION_HOOKS"

results: list[dict] = []


def add(level: str, check: str, detail: str, fix: str | None = None) -> None:
    results.append({"level": level, "check": check, "detail": detail, **({"fix": fix} if fix else {})})


def run(argv: list[str], cwd: Path | None = None, timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, f"{type(exc).__name__}: {exc}"


def find_root() -> Path:
    code, out = run(["git", "rev-parse", "--show-toplevel"])
    return Path(out.splitlines()[0]) if code == 0 and out else Path.cwd()


def load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def tree_digest(base: Path) -> dict[str, str]:
    files = {}
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base)
        if p.is_file() and not any(part in RUNTIME_EXCLUDE for part in rel.parts):
            files[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return files


def check_cli() -> str | None:
    code, out = run(["claude", "--version"])
    m = re.search(r"\d+\.\d+\.\d+", out)
    if code != 0 or not m:
        add("FAIL", "claude-cli", f"`claude --version` failed: {out[:120]}")
        return None
    add("OK", "claude-cli", m.group(0))
    return m.group(0)


def check_flag(root: Path, has_mods: bool) -> None:
    sources = [("environment", os.environ.get(FLAG))]
    for name in ("settings.local.json", "settings.json"):
        sources.append((f".claude/{name}", load_json(root / ".claude" / name).get("env", {}).get(FLAG)))
    on = [src for src, val in sources if val == "1"]
    if on:
        add("OK", "function-hooks-flag", f"{FLAG}=1 in {', '.join(on)}")
    elif has_mods:
        add("FAIL", "function-hooks-flag", f"{FLAG} not set: the mods' hooks never run",
            f'add "env": {{"{FLAG}": "1"}} to .claude/settings.local.json')


def types_keys(dts: Path) -> tuple[str | None, set[str]]:
    text = dts.read_text(encoding="utf-8")
    m = re.search(r"Written by Claude Code (\d+\.\d+\.\d+)", text[:400])
    return (m.group(1) if m else None), set(re.findall(r"^\s*'([a-z]+(?:\.[a-z]+)+)':", text, re.M))


def check_mods(root: Path, cli: str | None) -> bool:
    market = load_json(root / ".brain/mods/.claude-plugin/marketplace.json")
    plugins = market.get("plugins", [])
    if not plugins:
        add("OK", "mods", "no Claude Mods in .brain/mods/")
        return False
    code, out = run(["claude", "plugin", "list", "--json"])
    try:
        installed = json.loads(out[out.index("["):out.rindex("]") + 1]) if code == 0 else []
    except ValueError:
        installed = []
    for spec in plugins:
        name, pid = spec["name"], f"{spec['name']}@{market.get('name')}"
        src = (root / ".brain/mods" / spec["source"]).resolve()
        repo_version = load_json(src / ".claude-plugin/plugin.json").get("version")
        rows = [r for r in installed if r.get("id") == pid and Path(r.get("projectPath", root)) == root]
        update_fix = f"claude plugin update {pid}   (then restart Claude Code)"
        if not rows:
            add("FAIL", f"mod {name}: installed", f"{pid} is not installed for this project",
                f"claude plugin install {pid} --scope local")
        else:
            row = rows[-1]
            if not row.get("enabled"):
                add("FAIL", f"mod {name}: enabled", "installed but disabled", f"claude plugin enable {pid}")
            if row.get("version") != repo_version:
                add("FAIL", f"mod {name}: cache version",
                    f"engine runs {row.get('version')} from {row.get('installPath')}; repo is {repo_version}",
                    update_fix)
            else:
                cache, repo = tree_digest(Path(row["installPath"])), tree_digest(src)
                diff = sorted(k for k in cache.keys() | repo.keys() if cache.get(k) != repo.get(k))
                if diff:
                    add("FAIL", f"mod {name}: cache files",
                        f"same version {repo_version} but files differ: {', '.join(diff[:6])}",
                        f"bump the version in .claude-plugin/plugin.json, then {update_fix}")
                else:
                    add("OK", f"mod {name}: cache", f"engine runs {repo_version}, identical to the repo")
        code, out = run(["claude", "plugin", "validate", str(src)], timeout=120)
        if code != 0 or "Validation passed" not in out:
            errors = [l.strip(" ❯") for l in out.splitlines() if "❯" in l or "✘" in l]
            add("FAIL", f"mod {name}: validate", "; ".join(errors)[:300] or out[-300:])
        else:
            add("OK", f"mod {name}: validate", "passed")
        if (src / "tests").is_dir():
            tcode, tout = run(["claude", "plugin", "test", str(src)], timeout=300)
            m = re.search(r"(\d+) pass\s+(\d+) fail", tout)
            if tcode == 0 and m and m.group(2) == "0":
                add("OK", f"mod {name}: tests", f"{m.group(1)} pass")
            else:
                add("FAIL", f"mod {name}: tests", (m.group(0) if m else tout[-200:]).replace("\n", " "))
        hooked, calls = set(), set()
        for line in out.splitlines():
            m = re.search(r"❯ \S+ hooks: (.*)$", line)
            if m:
                hooked |= {re.sub(r"\{.*\}", "", h).strip() for h in m.group(1).split(",")}
            if re.search(r"❯ \S+ calls: ", line):
                calls |= set(re.findall(r"\$\.([a-z]+\.[a-z]+)", line))
        dts = src / "types/claude-code.d.ts"
        if not dts.is_file():
            add("WARN", f"mod {name}: types", "no types/claude-code.d.ts", "run /plugin-types in Claude Code")
            continue
        written_by, keys = types_keys(dts)
        if cli and written_by != cli:
            add("WARN", f"mod {name}: types version", f"types written by {written_by}, CLI is {cli}",
                "run /plugin-types in Claude Code, then re-run this check")
        missing = sorted(x for x in hooked | calls if x and x not in keys)
        if missing:
            add("FAIL", f"mod {name}: API surface", f"not in the types: {', '.join(missing)}")
        else:
            add("OK", f"mod {name}: API surface", f"{len(hooked)} events, {len(calls)} calls, all in the types")
    return True


def check_classic_hooks(root: Path) -> None:
    hooks = load_json(root / ".claude/settings.json").get("hooks", {})
    seen = 0
    for event, matchers in hooks.items():
        for m in matchers:
            for h in m.get("hooks", []):
                cmd = h.get("command", "")
                for script in set(re.findall(r'\$CLAUDE_PROJECT_DIR/([^"\s]+)', cmd)):
                    seen += 1
                    if not (root / script).is_file():
                        guarded = "[ -f" in cmd
                        add("WARN" if guarded else "FAIL", f"hook {event}: {script}",
                            "missing; silently inert" if guarded else "missing; blocks the event")
    add("OK", "classic hooks", f"{seen} registered script references checked")


def check_runtimes() -> None:
    for name, argv in RUNTIMES:
        code, out = run(argv, timeout=20)
        if code == 0 and shutil.which(argv[0]) == "/usr/bin/python3":
            add("WARN", f"runtime {name}", f"{out} is macOS's own Python: the Homebrew `python3` link is missing",
                "brew link --overwrite python@3.14   (after any running brew command ends)")
        elif code == 0:
            add("OK", f"runtime {name}", f"{out.splitlines()[0][:60]} ({shutil.which(argv[0])})")
        else:
            add("WARN", f"runtime {name}", f"does not start: {out[:120]}")


def main(argv: list[str]) -> int:
    root = find_root()
    cli = check_cli()
    has_mods = check_mods(root, cli)
    check_flag(root, has_mods)
    check_classic_hooks(root)
    check_runtimes()
    failed = any(r["level"] == "FAIL" for r in results)
    if "--json" in argv:
        print(json.dumps({"root": str(root), "ok": not failed, "results": results}, indent=2))
    else:
        for r in results:
            print(f"{r['level']:<4}  {r['check']}: {r['detail']}" + (f"\n      fix: {r['fix']}" if "fix" in r else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
