#!/usr/bin/env python3
"""PreToolUse (Bash) hook, cloud mode R3.3-R3.4: no push to main from a cloud session.

A Claude Code cloud session acts as the owner on GitHub, so nothing there stops it from
pushing `main`. In a cloud session (`brain_common.is_cloud()`) this hook denies every
`git push` (or `git send-pack`) that would update `main` on a remote, wherever it sits in a
compound command, behind a prefix word (env, time, command, if/then, `{`, `!`, timeout ...),
with redirects glued to it, split by quotes, or inside `sh -c`, `eval` or a substitution:
- an explicit main destination (`main`, `HEAD:main`, `x:main`, `refs/heads/main`, `:main`), forced or not;
- `--all`, `--mirror`, `--branches`, a matching refspec (`:`, `+:`) and a glob refspec that covers main;
- a push with no refspec (`git push`, `git push origin`) or of `HEAD` while the current branch is main;
- a line that mentions a git push but cannot be parsed.
Pushes of a session branch (`claude/...`) pass. Outside a cloud session it allows everything.
Never blocks on its own error: an internal failure allows the call (the brain_push refusal, R3.1,
is the second line). Shell parsing comes from shell_guard (the kernel's shell reader).
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import emit, is_cloud, read_stdin_json  # noqa: E402
from shell_guard import GIT_GLOBAL_WITH_VALUE, shell_segments, without_heredocs  # noqa: E402

REASON = ("Cloud mode: a cloud session never pushes main. Commit on your session branch (claude/...) "
          "and push that session branch; the Mac merges it into main (brain-sync).")
PUSH_SUBS = {"push", "send-pack"}
PUSH_OPTS_WITH_VALUE = {"--repo", "--receive-pack", "--exec", "-o", "--push-option",
                        "--recurse-submodules"}
MAIN_NAMES = ("main", "refs/heads/main", "heads/main")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
BACKTICK_RE = re.compile(r"`([^`]*)`")
MENTION_RE = re.compile(r"\bgit\b.*\b(?:push|send-pack)\b", re.S)
DEPTH = 4


def without_redirects(words):
    """The words of a simple command with every redirect and its target removed (`2>&1`, `>/dev/null`)."""
    out, skip = [], False
    for w in words:
        if skip:
            skip = False
            continue
        if w and all(c in "<>&" for c in w):
            if out and out[-1].isdigit():
                out.pop()
            skip = True  # the redirect's target (a file or a descriptor)
            continue
        out.append(w)
    return out


def push_args(words, i):
    """The arguments after `git [global options] push|send-pack` when words[i] is git, else None."""
    j = i + 1
    while j < len(words) and words[j].startswith("-"):
        j += 2 if words[j] in GIT_GLOBAL_WITH_VALUE else 1
    if j < len(words) and words[j] in PUSH_SUBS:
        return words[j + 1:]
    return None


def covers_main(target: str) -> bool:
    if target in MAIN_NAMES:
        return True
    return "*" in target and any(fnmatch.fnmatchcase(n, target) for n in MAIN_NAMES)


def updates_main(args, branch: str) -> bool:
    positional, i, every = [], 0, False
    while i < len(args):
        a = args[i]
        if a in ("--all", "--mirror", "--branches"):
            every = True
        elif a in PUSH_OPTS_WITH_VALUE:
            i += 1
        elif a.startswith("-"):
            pass
        else:
            positional.append(a)
        i += 1
    if every:
        return True
    refspecs = positional[1:]
    if any("$" in r or "`" in r for r in refspecs):
        return True  # a refspec the shell expands later cannot be read here: fail closed
    if not refspecs:
        return branch == "main"
    for spec in refspecs:
        spec = spec.lstrip("+")
        src, colon, dst = spec.partition(":")
        if colon and not src and not dst:
            return True  # matching refspec: every branch both sides have, main included
        target = dst if colon else src
        if covers_main(target):
            return True
        if not colon and src in ("HEAD", "@") and branch == "main":
            return True
    return False


SHELL_C_RE = re.compile(r"-[A-Za-z]*c[A-Za-z]*")
SQUOTED_RE = re.compile(r"'[^']*'")


def nested_commands(words, i):
    """Command text a word runs itself: `sh [options] -c '<text>'` (options with values included),
    `env -S '<text>'`, `eval <words>`, and a `$(...)` kept inside one word by double quotes."""
    w, name, found = words[i], Path(words[i]).name, []
    if "$(" in w:
        found.append(w.split("$(", 1)[1])
    if name == "eval":
        found.append(" ".join(words[i + 1:]))
    elif name in SHELLS:
        for j in range(i + 1, len(words) - 1):
            if SHELL_C_RE.fullmatch(words[j]):
                found.append(words[j + 1])
                break
    elif name == "env":
        for j in range(i + 1, len(words)):
            a = words[j]
            if a in ("-S", "--split-string") and j + 1 < len(words):
                found.append(words[j + 1])
            elif a.startswith("--split-string="):
                found.append(a.split("=", 1)[1])
            elif a.startswith("-S") and len(a) > 2:
                found.append(a[2:])
    return found


def substitutions(command: str):
    """Backtick bodies the shell runs: not those in quoted heredoc bodies or single quotes (data)."""
    return BACKTICK_RE.findall(SQUOTED_RE.sub("''", without_heredocs(command)))


def denies(command: str, branch_of, depth: int = 0) -> bool:
    if depth > DEPTH:
        return bool(MENTION_RE.search(command))
    for inner in substitutions(command):
        if denies(inner, branch_of, depth + 1):
            return True
    segments = shell_segments(command)
    if segments is None:
        return bool(MENTION_RE.search(command))
    for seg in segments:
        words = without_redirects(seg)
        fed = False  # xargs appends words the guard cannot see
        for i, w in enumerate(words):
            fed = fed or Path(w).name == "xargs"
            for text in nested_commands(words, i):
                if denies(text, branch_of, depth + 1):
                    return True
            if Path(w.lstrip("`")).name != "git":
                continue
            args = push_args(words, i)
            if args is not None and (fed or updates_main(args, branch_of())):
                return True
    return False


def current_branch(cwd: str) -> str:
    try:
        p = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--quiet", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def main() -> int:
    if not is_cloud():
        return 0
    try:
        event = read_stdin_json()
        if event.get("tool_name") != "Bash":
            return 0
        tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
        command = tool_input.get("command")
        if not isinstance(command, str):
            return 0
        cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else "."
        cache = []

        def branch_of():
            if not cache:
                cache.append(current_branch(cwd))
            return cache[0]

        if denies(command, branch_of):
            emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": REASON}})
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
