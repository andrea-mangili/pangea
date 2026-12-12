"""The guard's reading of shell lines: git at the brain's edge, filtered test runs (migration 0049).

`git push` and `git fetch` run outside the Bash sandbox (sandbox.excludedCommands),
so this is their edge: a push goes only to an allowed repository, and no git command
may be told to run another program. Pushes are judged by shape: an option not on the
list is refused, because git accepts abbreviations and a new option can move the target.

Best effort, and a parser cannot see everything (a variable holding `git`, a script
file). It stops mistakes and plain hostile forms; the sandbox and the permission mode
remain the other layers.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HEREDOC_RE = re.compile(r"<<-?\s*(['\"])(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)
COMMENT_RE = re.compile(r"(?:^|(?<=[ \t;&|]))#.*$", re.M)
ASSIGN_RE = re.compile(r"[A-Za-z_]\w*=")
PREFIX_WORDS = {"command", "env", "exec", "nohup", "time", "sudo", "xargs",
                "if", "then", "elif", "else", "while", "until", "do", "{", "!"}
SAFE_GIT_ENV = {"GIT_TERMINAL_PROMPT"}
GIT_GLOBAL_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
                         "--super-prefix", "--config-env"}
GIT_NETWORK = {"push", "fetch", "pull", "clone", "ls-remote", "archive"}
GIT_LOW_LEVEL = {"send-pack", "fetch-pack", "http-push", "http-fetch", "upload-pack", "receive-pack",
                 "upload-archive"}
GIT_RUNS_COMMAND = ("--upload-pack", "--receive-pack", "--exec")
CLONE_RUNS_COMMAND = ("--config", "--template")
PUSH_OPTIONS = {"--set-upstream", "--tags", "--follow-tags", "--no-follow-tags", "--quiet", "--verbose",
                "--porcelain", "--dry-run", "--delete", "--force", "--force-with-lease", "--force-if-includes",
                "--no-force-with-lease", "--atomic", "--no-atomic", "--no-verify", "--verify", "--progress",
                "--no-progress", "--prune"}
PUSH_SHORT_RE = re.compile(r"-[ufqvnd]+")
# Round 12 (Y3, Y4): the config keys a repository other than the brain may hold for an unsandboxed git
# line, by allow-list (a deny-list kept missing program-running keys). Value None: any value.
_BOOL = {"true", "false", "yes", "no", "on", "off", "1", "0"}
_REBASE = {"true", "false", "merges"}  # "interactive" runs the sequence editor
SAFE_CONFIG = {
    "core.repositoryformatversion": None, "core.filemode": None, "core.bare": None, "core.logallrefupdates": None,
    "core.ignorecase": None, "core.precomposeunicode": None, "remote.pushdefault": None, "user.name": None,
    "user.email": None, "pull.rebase": _REBASE, "pull.ff": {"true", "false", "only"},
    "push.default": {"nothing", "current", "upstream", "simple", "matching"}, "push.autosetupremote": _BOOL,
    "init.defaultbranch": None, "extensions.worktreeconfig": None, "extensions.objectformat": None,
    "extensions.refstorage": None,
}
SAFE_CONFIG_SUB = {  # section: variable: values, for keys `section.<name>.variable`
    "remote": {"url": None, "pushurl": None, "fetch": None, "prune": _BOOL, "tagopt": {"--no-tags", "--tags"},
               "gh-resolved": None},  # round 13 (F8): text only, written by gh repo set-default
    "branch": {"remote": None, "merge": None, "pushremote": None, "vscode-merge-base": None, "rebase": _REBASE,
               "description": None},
}
BOUNDARY_HELP = ("If the owner wants this, add the repository to guards.git_push_allow in "
                 ".brain/config.md (migration 0049)")
REACH_HELP = ("If the owner wants this, add the repository to guards.git_fetch_allow in .brain/config.md "
              "(without it, fetch, pull and ls-remote reach the URLs of guards.git_push_allow)")
NETWORK_MENTION_RE = re.compile(r"\bgit\b.*\b(?:push|fetch|pull|clone|ls-remote|archive|send-pack)\b", re.S)
SUBSTITUTED_PUSH_RE = re.compile(r"(?:`|\$\()\s*(?:\S+=\S+\s+)*git\b[^`)]*\b(?:push|send-pack)\b")
NESTED_SHELL_PUSH_RE = re.compile(r"(?:\b(?:ba|z|da|k)?sh\s+-\w*c\b|\beval\b).*\bgit\b.*\b(?:push|send-pack)\b", re.S)
TEST_PIPE_RE = re.compile(
    r"(?:^|[;&|(\n])\s*(?:env\s+)?(?:[A-Za-z_]\w*=\S*\s+)*"
    r"(?:(?:\S*/)?python[\d.]*\s+(?:-\S+\s+)*(?:-m\s+(?:unittest|pytest)\b|\S*test_run\.py\b)"
    r"|(?:\S*/)?pytest\b|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|cargo\s+test\b|go\s+test\b"
    r"|make\s+test\b|tox\b)"
    r"(?:[^|;&\n]|\d?>&\d)*\|\s*(?:tail|head|grep|egrep|rg|sed|awk|cut|sort|uniq|less|more|wc|tee)\b")


def without_heredocs(cmd: str) -> str:
    """Bodies of quoted heredocs are text, not commands; an unquoted body can run `$(...)`, so it stays."""
    return HEREDOC_RE.sub(lambda m: m.group(3), cmd.replace("\\\n", ""))  # bash drops a line continuation


# One command, `python3 [flags] <path>.py [words] <<'TAG'`, nothing after the tag: plain bytes, and quoted
# spans the shell cannot expand. Any other byte (`;`, `|`, `#`, `\`, `$` ...) fails the match.
SCRIPT_HEREDOC_RE = re.compile(
    r"(python3(?: +-[BIuOsSE]+)* +(?!-)[\w./~+@:,%=-]+\.py"
    r"(?: (?:[A-Za-z0-9_ ./:@=+,%~-]|'[^'\n]*'|\"[^\"\\$`!\n]*\")*)?) ?<<(['\"])(\w+)\2[ \t]*", re.A)


def script_heredoc_head(cmd: str) -> str | None:
    """The command line of a single quoted heredoc read by a Python script file, whose body is then the
    script's input (Pangea 0.3.70); None for every other shape, whose body must be read as commands."""
    first, _, rest = cmd.partition("\n")
    m = SCRIPT_HEREDOC_RE.fullmatch(first)
    if not m:
        return None
    lines = rest.rstrip("\n").split("\n")
    # the shell stops at the first line that is the bare tag: it must be the last one
    return m.group(1) if m.group(3) in lines and lines.index(m.group(3)) == len(lines) - 1 else None


QUOTED_SPAN_RE = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'")
# personal-brain/ob-019: quoted text is blanked only on a line whose every command takes text as data
# (an allowlist: an unknown command may run its argument as code, so it fails closed).
DATA_HEADS = {"grep", "egrep", "fgrep", "echo", "printf", "cat", "tee"}
GIT_DATA_SUBS = {"commit", "log", "grep", "show", "diff", "status", "tag"}
PY_FLAGS_RE = re.compile(r"-[BIuOsSE]+")
# Shapes where the regex would read quotes otherwise than the shell does: escaped quotes, ANSI-C
# quoting, comments, unquoted heredocs and here-strings, substitutions and parameter expansion.
QUOTE_HAZARD_RE = re.compile(r"\\['\"]|\$'|(?:^|\s)#|<<|`|\$\(|\$\{")


def _data_only(text: str) -> bool:
    segs = shell_segments(text)
    if not segs:
        return False
    for s in segs:
        head = s[0]
        if head in DATA_HEADS:
            continue
        if head == "git" and len(s) > 1 and s[1] in GIT_DATA_SUBS:
            continue
        if re.fullmatch(r"python3?", head):
            i = 1
            while i < len(s) and PY_FLAGS_RE.fullmatch(s[i]):
                i += 1
            if i < len(s) and s[i].endswith(".py") and not s[i].startswith("-"):
                continue
        return False
    return True


def command_text(cmd: str) -> str:
    """The text the command checks read (personal-brain/ob-019): a grep pattern, a commit message or a
    handoff topic that only names a guarded command is data, so on a line whose every command
    takes text as data (grep, echo, printf, cat, tee, git commit/log/..., python3 <script>.py)
    and with no quoting the regex could misread, quoted text with whitespace is blanked and
    quoted words are unquoted. Any other line is read whole, quoted heredoc bodies included,
    since an unknown command (sh -c, eval, env -S, awk, a heredoc fed to bash ...) may run them."""
    text = without_heredocs(cmd)

    def unquote_word(m):  # `"rm" -rf`, `r"m"`, `rm "-rf"` read as the shell runs them
        return m.group(0) if re.search(r"\s", m.group(0)) else m.group(0)[1:-1]

    if QUOTE_HAZARD_RE.search(text) or not _data_only(text):
        return QUOTED_SPAN_RE.sub(unquote_word, cmd.replace("\\\n", " "))
    return QUOTED_SPAN_RE.sub(lambda m: '""' if re.search(r"\s", m.group(0)) else m.group(0)[1:-1], text)


def _tokens(text: str):
    lex = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:
        return None


def shell_segments(cmd: str):
    """The simple commands of a shell line, as token lists; None when it cannot be parsed.
    Comments go first, since a quote inside one would swallow the next line; if that
    leaves the line broken, the `#` was inside quotes and the original text is read."""
    text = without_heredocs(cmd)
    tokens = _tokens(COMMENT_RE.sub("", text))
    if tokens is None:
        tokens = _tokens(text)
    if tokens is None:
        return None
    segments, cur = [], []
    for t in tokens:
        if t and all(c in ";&|()" for c in t):
            segments.append(cur)
            cur = []
        else:
            cur.append(t)
    segments.append(cur)
    return [s for s in segments if s]


def norm_git_url(url: str) -> str:
    u = url.strip()
    m = (re.fullmatch(r"ssh://(?:[^/@\s]+@)?([^/:@\s]+)(?::[0-9]+)?/(.+)", u)  # round 13: no user, a port
         or re.fullmatch(r"(?:ssh://)?[^/@\s]+@([^/:\s]+)[:/](.+)", u))
    if m:
        u = f"https://{m.group(1)}/{m.group(2)}"
    u = u.rstrip("/")
    return u[:-4] if u.endswith(".git") else u


def push_target(args):
    """(the repository a `git push` names or None, an option that is not allowed or None).
    Redirects may stand anywhere on the line: each one and its file are skipped."""
    target, i = None, 0
    while i < len(args):
        a = args[i]
        i += 1
        if a and all(c in "<>&" for c in a):
            i += 1
        elif a == "--":
            if target is None and i < len(args):
                target = args[i]
            break
        elif a.startswith("-") and a != "-":
            if a.split("=", 1)[0] not in PUSH_OPTIONS and not PUSH_SHORT_RE.fullmatch(a):
                return target, a
        elif target is None:
            target = a
    return target, None


def _guards(cfg) -> dict:
    g = cfg.get("guards") if isinstance(cfg, dict) else None
    return g if isinstance(g, dict) else {}


def approved(cfg, key="git_push_allow"):
    """(the URL patterns, normalized, and the bare remote names) of guards.<key>. Round 13 (F2): fetch,
    pull and ls-remote reach only guards.git_fetch_allow, which defaults to guards.git_push_allow. A bare
    name (origin) counts only in the brain's own repository, whose config the sandbox protects."""
    entries = _guards(cfg).get(key)
    if key != "git_push_allow" and not isinstance(entries, list):
        return approved(cfg)
    allow = [e for e in (entries or ["origin"]) if isinstance(e, str)]
    return [norm_git_url(e) for e in allow if "/" in e], {e for e in allow if "/" not in e}


def approved_patterns(cfg, key="git_push_allow") -> list:
    return approved(cfg, key)[0]


DOT_SEGMENT_RE = re.compile(r"%2e", re.I)


def approved_url(url: str, patterns) -> bool:
    """True when url matches an approved pattern. Round 13 re-review: a path with a `.` or `..` segment
    (also percent-encoded, %2e) is never approved, since fnmatch would let
    https://github.com/owner/../other/x match https://github.com/owner/* while git reaches other/x."""
    norm = norm_git_url(url)
    path = norm.split("://", 1)[-1].split("/", 1)[1:]
    segments = DOT_SEGMENT_RE.sub(".", path[0]).split("/") if path else []
    if any(s in (".", "..") for s in segments):
        return False
    return any(fnmatch.fnmatchcase(norm, pat) for pat in patterns)


def root_repository(root, folder) -> bool:
    """True when git run in folder uses the brain's own repository (round 13, F1/F7): <root>/.git is a
    real directory with no commondir file, and git's --git-dir and --git-common-dir from folder are that
    directory. A path compare alone let a `.git/commondir` in the root move config and hooks elsewhere
    while the root's exemptions still applied, and refused the brain's own subfolders."""
    dot = os.path.join(str(root), ".git")
    if os.path.islink(dot) or not os.path.isdir(dot) or os.path.lexists(os.path.join(dot, "commondir")):
        return False
    rc, out = _run_git(folder, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir")
    dirs = [d for d in out.split("\n") if d] if rc == 0 else []
    try:
        return len(dirs) == 2 and all(os.path.samefile(d, dot) for d in dirs)
    except OSError:
        return False


def push_reason(root, cfg, target, folder):
    """None when this push may go; otherwise why not. Fails closed."""
    allow = [e for e in (_guards(cfg).get("git_push_allow") or ["origin"]) if isinstance(e, str)]
    names = {e for e in allow if "/" not in e}
    if os.path.realpath(folder) == os.path.realpath(root) and _run_git(folder, "rev-parse", "--git-dir")[0] > 0:
        return None  # a brain root that is no repository (a test fixture): git push stops there
    in_root = root_repository(root, folder)
    # Round-12 Y5: with no target, the default push remote (as git picks it), judged by its URLs below;
    # a bare allowed name such as origin counts only in the brain root.
    name = target or (_default_remotes("push", folder) or ["origin"])[0]
    is_url = any(c in name for c in ":/@") or name.startswith(".")
    if not is_url and in_root and name in names:
        return None
    urls = [name]
    if not is_url:
        rc, out = _run_git(folder, "remote", "get-url", "--push", "--all", name)
        urls = out.split()
        if rc != 0 or not urls:
            return f"cannot read where remote {name!r} points"
    patterns = approved_patterns(cfg)
    for url in urls:
        if not approved_url(url, patterns):
            return f"{norm_git_url(url)} is not a repository this brain may push to"
    return None


def unsafe_config(key: str, value) -> bool:
    """True when a config entry is not on the allow-list (round 12): its key, and for some keys its value."""
    section, _, rest = key.partition(".")
    if section == "remotes" and rest:  # a remote group: its members are judged where it is reached
        return False
    if section in SAFE_CONFIG_SUB and "." in rest:
        allowed = SAFE_CONFIG_SUB[section]
        var = rest[rest.rfind(".") + 1:]
    else:
        allowed, var = SAFE_CONFIG, key
    if var not in allowed:
        return True
    values = allowed[var]
    return values is not None and (value is None or value.casefold() not in values)


def _entries(folder, *names):
    """Names among `names` that hold any entry in folder (a legacy remote file, a submodule's git dir)."""
    found = []
    for n in names:
        try:
            if any(os.scandir(os.path.join(folder, n))):
                found.append(n)
        except NotADirectoryError:
            found.append(n)
        except FileNotFoundError:
            continue
    return found


def repo_runs_programs(root, folder):
    """A repository can carry config, hooks, legacy remote files or submodules that make an unsandboxed git
    run a program or reach a local repository (a clone the session made in temp, for example). Round 12:
    the writable config scopes (local, worktree) hold only allow-listed keys; .git/remotes and
    .git/branches (legacy remotes, Y2) and .git/modules are empty. In the brain root, whose .git/config
    and hooks the sandbox denies writing, the worktree scope, legacy files and modules are still checked.
    Round 13: the root is the brain's repository as git locates it (root_repository), and object
    alternates, which let git read object stores elsewhere, are refused everywhere (F6)."""
    in_root = root_repository(root, folder)
    rc, out = _run_git(folder, "rev-parse", "--git-dir", "--git-common-dir")
    if rc != 0:
        return None if rc > 0 else "cannot read this repository's settings"  # not a repository: git stops
    dirs = [os.path.join(folder, d) for d in out.split("\n") if d]
    for d in dict.fromkeys(dirs):
        found = _entries(d, "remotes", "branches") + (_entries(d, "modules") if d == dirs[-1] else [])
        if found:
            return (f"this repository has {os.path.join(d, found[0])}, which git reads as remotes or submodules "
                    "outside the sandbox")
    info = os.path.join(dirs[-1], "objects", "info") if dirs else ""
    for name in ("alternates", "http-alternates"):
        if info and os.path.lexists(os.path.join(info, name)):
            return (f"this repository has objects/info/{name}, which lets git read object stores "
                    "elsewhere outside the sandbox")
    rc, out = _run_git(folder, "config", "--no-includes", "--show-scope", "-z", "--list")
    if rc != 0:
        return "cannot read this repository's settings"
    items = out.split("\0")
    for k in range(0, len(items) - 1, 2):
        scope, (key, nl, value) = items[k], items[k + 1].partition("\n")
        if scope not in (("worktree",) if in_root else ("local", "worktree")):
            continue
        if unsafe_config(key, value if nl else None):
            return f"this repository's config holds {key}, which is not on the guard's list (it can run a program)"
    if in_root:
        return None
    hrc, hooks = _run_git(folder, "rev-parse", "--git-path", "hooks")
    if hrc == -1:
        return "cannot read this repository's settings"
    if hrc == 0 and hooks.strip():
        d = Path(folder) / hooks.strip()
        if d.is_dir() and any(not h.name.endswith(".sample") for h in d.iterdir()):
            return "this repository has hooks, which would run outside the sandbox"
    return None


def runs_program(sub: str, a: str) -> bool:
    name = a.split("=", 1)[0]
    if "ext::" in a or "fd::" in a:
        return True
    if name.startswith("--") and len(name) > 2:
        if any(o.startswith(name) for o in GIT_RUNS_COMMAND):  # git accepts unique prefixes
            return True
        return sub == "clone" and any(o.startswith(name) for o in CLONE_RUNS_COMMAND)
    return sub == "clone" and a.startswith(("-u", "-c"))


# Round-11 (closes the option-parsing class): on a line that runs outside the sandbox, every option
# of fetch, pull, push and ls-remote is on an allow-list, by exact spelling; a value is attached with
# `=`, so no option ever takes the next word, and a short cluster holds only listed letters.
_N = r"[1-9][0-9]{0,3}"
GATED_LONG = {
    "fetch": {"--all", "--prune", "--prune-tags", "--tags", "--no-tags", "--quiet", "--verbose", "--progress",
              "--no-progress", "--dry-run", "--force", "--unshallow", "--atomic", "--no-write-fetch-head",
              "--no-recurse-submodules"},
    "pull": {"--ff-only", "--ff", "--no-ff", "--rebase", "--no-rebase", "--autostash", "--no-autostash", "--quiet",
             "--verbose", "--progress", "--no-progress", "--prune", "--tags", "--no-tags", "--stat", "--no-stat",
             "--no-edit", "--no-commit", "--squash", "--all", "--unshallow", "--no-recurse-submodules"},
    "push": {"--set-upstream", "--tags", "--follow-tags", "--no-follow-tags", "--quiet", "--verbose", "--porcelain",
             "--dry-run", "--delete", "--force", "--force-with-lease", "--force-if-includes", "--atomic",
             "--no-atomic", "--no-verify", "--verify", "--progress", "--no-progress", "--prune"},
    "ls-remote": {"--heads", "--branches", "--tags", "--refs", "--quiet", "--exit-code", "--symref"},
}
MERGE_STRATEGIES = {"ort", "recursive", "resolve", "octopus", "ours", "subtree"}
GATED_LONG_VALUE = {  # option: the pattern its attached value must match
    "fetch": {"--depth": _N, "--deepen": _N, "--jobs": _N},
    "pull": {"--depth": _N, "--jobs": _N, "--rebase": "false|true|merges",
             "--strategy": "|".join(sorted(MERGE_STRATEGIES)), "--strategy-option": r"[A-Za-z][A-Za-z0-9-]*"},
    "push": {"--force-with-lease": r"[A-Za-z0-9][A-Za-z0-9._/-]*(?::[A-Za-z0-9._/-]*)?"},
}
GATED_SHORT = {  # a cluster: listed flag letters, then at most one listed last part
    "fetch": ("qvpPtnf", "j" + _N), "pull": ("qvptn", "r|j" + _N), "push": ("ufqvnd", None), "ls-remote": ("qhtb", None),
}


def gated_option(sub, args):
    """The first option of a gated `git <sub>` line that is not on the allow-list, or None."""
    letters, last = GATED_SHORT[sub]
    short_re = re.compile(f"-[{letters}]+" + (f"(?:{last})?|-(?:{last})" if last else ""))
    for a in args:
        if a == "--":
            return None
        if not a.startswith("-"):
            continue
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            pattern = GATED_LONG_VALUE.get(sub, {}).get(name)
            if eq and not (pattern and re.fullmatch(pattern, value)):
                return a
            if not eq and name not in GATED_LONG[sub]:
                return a
        elif not short_re.fullmatch(a):
            return a
    return None


def _local_form(a: str) -> bool:
    return a in (".", "..") or a.startswith(("/", "~", "./", "../")) or a.casefold().startswith("file:")


def git_positionals(args):
    """(the repository word or None, a word in the local form or None) of a git network command's
    arguments: options and their values, redirects and their files are skipped."""
    words = git_words(args)
    return (words[0] if words else None), next((a for a in words if _local_form(a)), None)


def git_words(args, sub=None):
    """The positional words of a gated git network command: every option is one word there (round 11),
    so options are skipped, and redirects with their files."""
    words, i, opts = [], 0, True
    while i < len(args):
        a = args[i]
        i += 1
        if a and all(c in "<>&" for c in a):
            i += 1  # a redirect and its file
            continue
        if opts and a == "--":
            opts = False
            continue
        if opts and a.startswith("-") and a != "-":
            continue
        if a:
            words.append(a)
    return words


def _run_git(folder, *args):
    """(exit code, stdout) of a read-only git command in folder, read as bytes and decoded with
    surrogateescape, so no output can raise (round-11 X3); (-1, "") when it cannot run."""
    try:
        p = subprocess.run(["git", "-C", folder, "-c", "core.fsmonitor=false", *args],
                           capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return -1, ""
    return p.returncode, p.stdout.decode("utf-8", "surrogateescape")


def plain_ascii(s: str) -> bool:
    """True for a non-empty word of printable ASCII with no whitespace (round-11 X3)."""
    return bool(s) and all("!" <= c <= "~" for c in s)


def _git_lines(folder, *args):
    """stdout lines of a read-only git command in folder; [] when it fails."""
    rc, out = _run_git(folder, *args)
    if rc != 0 or not out:
        return []
    return out.removesuffix("\n").split("\n")  # newlines only (round-8 U3)


def _default_remotes(sub, folder):
    """The configured remotes a fetch, pull or push with no repository word goes to (round-7 T2): the
    current branch's remote (push: its pushremote and remote.pushdefault first)."""
    branch = _git_lines(folder, "symbolic-ref", "--short", "-q", "HEAD")
    keys = [f"branch.{branch[0]}.remote"] if branch else []
    if sub == "push":
        keys = ([f"branch.{branch[0]}.pushremote"] if branch else []) + ["remote.pushdefault"] + keys
    return [v for k in keys for v in _git_lines(folder, "config", "--includes", "--get-all", k)]


def _remotes(folder):
    """(every configured remote and its URLs (url and pushurl), the names with a url), read with -z so a
    name holding spaces, dots or colons parses (round-8 U3; round-12 Y2)."""
    rc, out = _run_git(folder, "config", "--includes", "-z", "--get-regexp", r"^remote\..*\.(url|pushurl)$")
    remotes, with_url = {}, set()
    for item in out.split("\0") if rc == 0 else []:
        key, _, url = item.partition("\n")
        if key.startswith("remote.") and "." in key[7:]:
            name = key[7:key.rfind(".")]
            remotes.setdefault(name, []).append(url)
            if key.endswith(".url"):
                with_url.add(name)
    return remotes, with_url


def _group(folder, name) -> list:
    """The members of the remote group `remotes.<name>`, looked up as git does: every value, split
    on space, tab and newline only (git get_remote_group, round-10 W1)."""
    rc, out = _run_git(folder, "config", "--includes", "-z", "--get-all", f"remotes.{name}")
    values = out.split("\0") if rc == 0 else []
    return [m for v in values for m in re.split(r"[ \t\n]+", v) if m]


_HOST = r"[A-Za-z0-9][A-Za-z0-9.-]*"
_USER = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_LOGIN = rf"(?:{_USER}@)?"  # kept apart: written inline after ssh:// it reads as a URL credential
NETWORK_URL_RE = re.compile(  # round 11: the only repository forms a gated line may reach
    rf"https://{_HOST}(?::[0-9]{{1,5}})?(?:/\S*)?"
    rf"|ssh://{_LOGIN}{_HOST}(?::[0-9]{{1,5}})?/\S*"
    rf"|{_USER}@{_HOST}:[^/\s]\S*")


def network_url(url: str) -> bool:
    """True for a URL in a network form: https://host/..., ssh://[user@]host/..., user@host:path; a
    host or user starts with a letter or digit (never `-`, an ssh option)."""
    return plain_ascii(url) and NETWORK_URL_RE.fullmatch(url) is not None


def local_repository(sub, args, folder, patterns=None, trusted=frozenset()):
    """Why an unsandboxed git network command may reach something other than a network repository,
    or None. Round 11 (allow-list, no disk heuristics): a repository word is a configured remote, a
    remote group (fetch and pull, two members or more, as git cmd_fetch), or a network URL; every
    URL and push URL of every remote reached is a network URL; names, members and URLs are printable
    ASCII. Defaults (no repository word) are configured remotes, never expanded as groups.
    Round 13 (F2): with `patterns` (approved), every URL reached, named on the line or configured, is
    also an approved repository, so a fetch cannot reach any host; a remote in `trusted` (the allowed
    bare names, given only in the brain's own repository) counts as approved, as for push."""
    def unapproved(url):
        return patterns is not None and not approved_url(url, patterns)
    words = git_words(args)
    local = next((a for a in words if _local_form(a)), None)
    if local:
        return f"the local repository {local!r}"
    if sub not in ("fetch", "pull", "ls-remote", "push"):
        return None
    repos = words[:1]
    if _run_git(folder, "rev-parse", "--git-dir")[0] != 0:
        # not a repository: fetch, pull and push stop there; ls-remote takes any word as a URL or path
        bad = next((r for r in repos if sub == "ls-remote" and not network_url(r)), None)
        if bad is not None:
            return f"the word {bad!r}, which is not a network URL (a local repository?)"
        far = next((r for r in repos if network_url(r) and unapproved(r)), None)  # round 13 re-review
        return None if far is None else f"{norm_git_url(far)}, which is not a repository this brain may reach. {REACH_HELP}"
    remotes, with_url = _remotes(folder)
    if sub in ("fetch", "pull") and "--all" in args:
        names = list(remotes)
    elif repos:
        names = repos
    else:
        defaults = _default_remotes(sub, folder) or ["origin"]  # git falls back to origin (round-12 Y2)
        names = defaults if sub == "push" else list(remotes) + defaults
    reached = []
    for name in dict.fromkeys(names):
        if not plain_ascii(name):
            return f"the remote {name!r}, whose name is not printable ASCII without spaces"
        members = _group(folder, name) if sub in ("fetch", "pull") and name in repos else []
        if len(members) >= 2:
            for member in members:
                if not plain_ascii(member):
                    return f"the remote group {name!r}, whose member {member!r} is not printable ASCII"
                if len(_group(folder, member)) >= 2:
                    return f"the remote group {name!r}, whose member {member!r} is itself a remote group"
                if member not in remotes:
                    return f"the remote group {name!r}, whose member {member!r} is not a plain remote"
                reached.append(member)
            if name in remotes:
                reached.append(name)
            continue
        if name in remotes:
            reached.append(name)
        elif not (name in repos and network_url(name)):  # also a default with no config (round-12 Y2)
            return (f"the word {name!r}, which is neither a configured remote, a remote group nor a "
                    "https://, ssh:// or user@host: URL (a local repository?)")
        elif unapproved(name):
            return f"{norm_git_url(name)}, which is not a repository this brain may reach. {REACH_HELP}"
    for name in dict.fromkeys(reached):
        if name not in with_url:  # git would fall back to legacy remote files or take the name as a path
            return f"the remote {name!r}, which has no url (a local repository?)"
        for url in remotes[name]:
            if not network_url(url):
                return (f"remote {name!r}, whose URL {url!r} is not a https://, ssh:// or user@host: URL "
                        "(a local repository?)")
            if name not in trusted and unapproved(url):
                return (f"remote {name!r}, whose URL {norm_git_url(url)} is not a repository this brain may "
                        f"reach. {REACH_HELP}")
    return None


def excluded_git_subs(root) -> set:
    """The git subcommands sandbox.excludedCommands names (`git -C <folder> push` counts as push);
    `*` when an entry leaves the subcommand open."""
    subs = set()
    for entry in excluded_entries(root):
        words = entry.split()
        if not words or words[0] != "git":
            continue
        k = 1
        while k < len(words) and words[k].startswith("-"):
            k += 2 if words[k] in GIT_GLOBAL_WITH_VALUE else 1
        subs.add(words[k] if k < len(words) and "*" not in words[k] else "*")
    return subs


GATED_HELP = ("run the gated command alone, with plain words; quote text in single quotes; "
              "an apostrophe cannot be written there: rephrase the text without it")
PLAIN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _./:@=+,%~-")


def plain_line(cmd: str) -> bool:
    """True when a line the sandbox runs outside the sandbox is one simple command of plain bytes
    (round-8 U1, an allow-list after three rounds of shell tricks): outside single quotes only letters,
    digits, spaces and `_ . / : @ = + , % ~ -`; each single-quoted span closed, printable ASCII, on
    one line. No double quote, backslash, `$`, backtick, bracket of any kind, glob, `!`, `#`, `;`,
    `&`, `|`, `<`, `>`, newline or non-ASCII byte can then reach the shell."""
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == "'":
            j = cmd.find("'", i + 1)
            if j < 0 or not all(" " <= c <= "~" for c in cmd[i + 1:j]):
                return False
            i = j + 1
            continue
        if ch not in PLAIN_CHARS:
            return False
        i += 1
    return True


def command_index(seg) -> int:
    """Index of the command word of a simple command: environment assignments and prefix words skipped."""
    i = 0
    while i < len(seg):
        if ASSIGN_RE.match(seg[i]):
            i += 1
        elif seg[i] in PREFIX_WORDS:
            i += 1
            while i < len(seg) and seg[i].startswith("-"):
                i += 2 if seg[i] == "-u" else 1
        else:
            break
    return i


PY_HEAD_RE = re.compile(r"python[\d.]*")


def python_script_index(seg, names, root):
    """Index of the excluded script a simple command runs, or None (round-6 S2, S5): the command word is
    python*, and the interpreter's first argument after its options is a `.py` whose name is one of
    `names`. `-m` and `-c` end the search (the script is then an argument), and an absolute path outside
    the brain under a temp folder is a scratch copy the sandbox handles; any other absolute path still
    names the excluded script and must run bare."""
    i = command_index(seg)
    if i >= len(seg) or not PY_HEAD_RE.fullmatch(os.path.basename(seg[i])):
        return None
    j = i + 1
    while j < len(seg) and seg[j].startswith("-") and seg[j] != "-":
        a = seg[j]
        j += 1
        if a.startswith("--"):
            j += a == "--check-hash-based-pycs"
            continue
        for k, ch in enumerate(a[1:], 1):
            if ch in "mc":
                return None
            if ch in "WX":
                j += k == len(a) - 1  # the value is the next word
                break
    if j >= len(seg) or not seg[j].endswith(".py") or Path(seg[j]).stem not in names:
        return None
    w = os.path.expanduser(seg[j])
    if os.path.isabs(w):
        real = os.path.realpath(w)
        if not _under(real, os.path.realpath(str(root))) and any(
                _under(real, os.path.realpath(t)) for t in _temp_roots()):
            return None
    return j


def _temp_roots():
    import tempfile
    return {tempfile.gettempdir(), os.environ.get("TMPDIR") or "/tmp", "/tmp", "/private/tmp",
            "/private/var/folders"}


def git_boundary(root, cfg, cmd, cwd=None):
    """None when the line may run; otherwise why not."""
    text = without_heredocs(cmd)
    if SUBSTITUTED_PUSH_RE.search(text) or NESTED_SHELL_PUSH_RE.search(text):
        return "a git push inside another command cannot be checked; rerun it as one plain command"
    segments = shell_segments(cmd)
    if segments is None:
        if NETWORK_MENTION_RE.search(text):
            return f"cannot parse this git command; {GATED_HELP}"
        return None
    folder, exported, unsandboxed = str(cwd or root), False, None
    for seg in segments:
        i, env_names, via_xargs = 0, [], False
        while i < len(seg):
            if ASSIGN_RE.match(seg[i]):
                env_names.append(seg[i].split("=")[0])
                i += 1
            elif seg[i] in PREFIX_WORDS:
                via_xargs = via_xargs or seg[i] == "xargs"
                i += 1
                while i < len(seg) and seg[i].startswith("-"):
                    i += 2 if seg[i] == "-u" else 1
            else:
                break
        if i >= len(seg):
            continue
        head = os.path.basename(seg[i])
        if head in ("cd", "pushd") and i + 1 < len(seg):
            folder = os.path.join(folder, os.path.expanduser(seg[i + 1]))
            continue
        if head in ("export", "declare", "typeset"):
            exported = exported or any(t.startswith("GIT_") and t.split("=")[0] not in SAFE_GIT_ENV for t in seg[i + 1:])
            continue
        if head != "git":
            continue
        i += 1
        here, redirected = folder, False
        while i < len(seg) and seg[i].startswith("-"):
            opt = seg[i]
            name = opt.split("=", 1)[0]
            if name == "-C" and i + 1 < len(seg):
                here = os.path.join(here, os.path.expanduser(seg[i + 1]))
            elif name != "--no-pager":
                redirected = redirected or name in GIT_GLOBAL_WITH_VALUE
            if name in ("-c", "--config-env"):
                value = seg[i + 1] if opt in GIT_GLOBAL_WITH_VALUE and i + 1 < len(seg) else opt
                if "alias." in value.casefold():
                    return "a git alias set on the line can hide any command; use the plain command"
            i += 2 if opt in GIT_GLOBAL_WITH_VALUE else 1
        if i >= len(seg):
            continue
        sub, args = seg[i], seg[i + 1:]
        if sub in GIT_LOW_LEVEL:
            return f"git {sub} works around the push checks; use a plain git push"
        if sub not in GIT_NETWORK:
            continue
        if unsandboxed is None:
            unsandboxed = excluded_git_subs(root)
        # Only a git command sandbox.excludedCommands can match runs outside the sandbox; any other has
        # the sandbox as its edge (`git clone /local/repo "$TMPDIR/x"` is ordinary work).
        outside = bool({sub, "*"} & unsandboxed)
        if outside:
            # Round-8 U1: the whole line must be one simple command of plain bytes, a chained push
            # included (ask:git is inert here; commits and pushes go through brain_push.py).
            if len(segments) > 1 or not plain_line(cmd):
                return f"git {sub}: {GATED_HELP}"
            if sub in GATED_SHORT:  # round 11: options by allow-list
                bad = gated_option(sub, args)
                if bad:
                    return (f"git {sub} option {bad} is not on the guard's list for lines that run outside the "
                            "sandbox; write options in full with any value after '=' (merge strategy: "
                            f"--strategy={'|'.join(sorted(MERGE_STRATEGIES))})")
        for a in args:
            if runs_program(sub, a):
                return f"git option {a.split('=')[0]} can run another program outside the sandbox"
        if redirected or exported or any(n.startswith("GIT_") and n not in SAFE_GIT_ENV for n in env_names):
            return f"a git {sub} with -c, --git-dir or GIT_* settings can change what it runs or where it goes; use the plain command"
        if via_xargs:
            return f"git {sub} through xargs gets arguments that cannot be checked; use the plain command"
        patterns, trusted = (None, set()) if sub == "push" else approved(cfg, "git_fetch_allow")  # push: push_reason
        if trusted and not (outside and root_repository(root, here)):
            trusted = set()
        local = local_repository(sub, args, here, patterns, trusted) if outside else None
        if local and REACH_HELP in local:
            return f"git {sub} to {local}"
        if local:
            return (f"git {sub} from {local} runs outside the sandbox with that repository's programs and "
                    "files; name a remote that points to a URL (origin) instead")
        if outside and sub in ("fetch", "pull") and "--no-recurse-submodules" not in args:
            # the whole repository's index (":/", --full-name), not only the folder's part; fail closed
            rc, out = _run_git(here, "ls-files", "--stage", "--full-name", "--", ":/")
            if rc != 0 and _run_git(here, "rev-parse", "--git-dir")[0] != 128:  # 128: not a repository
                return (f"git {sub}: the guard could not list this repository's files to look for submodules; "
                        "add --no-recurse-submodules")
            gitlink = next((ln.split("\t", 1)[-1] for ln in out.split("\n") if ln.startswith("160000 ")), None)
            if gitlink:  # round 13 (F4): a submodule's own config and hooks would run outside the sandbox
                return (f"git {sub}: this repository has the submodule {gitlink!r}; add --no-recurse-submodules "
                        "so git does not run inside it outside the sandbox")
        if sub in ("push", "fetch", "pull", "ls-remote"):
            why = repo_runs_programs(root, here)
            if why:
                return why
        if sub != "push":
            continue
        target, bad = push_target(args)
        if bad:
            return f"git push option {bad.split('=')[0]} is not on the guard's list: it can change where the push goes"
        why = push_reason(root, cfg, target, here)
        if why:
            return f"{why}. {BOUNDARY_HELP}"
    return None


GH_CREATE_VALUE = {"-t", "--title", "-n", "--notes", "--target", "-R", "--repo"}
GH_CREATE_FLAGS = {"--draft", "-d", "--prerelease", "-p", "--latest", "--verify-tag", "--generate-notes"}
GH_CREATE_MENTION_RE = re.compile(r"\bgh\b.*\brelease\b.*\bcreate\b", re.S)


def release_repos(root, entries=None) -> set:
    """The repositories (-R/--repo) of every `gh release create` entry in sandbox.excludedCommands."""
    repos = set()
    for entry in excluded_entries(root) if entries is None else entries:
        words = entry.split()
        if words[:3] != ["gh", "release", "create"]:
            continue
        for k, w in enumerate(words):
            if w in ("-R", "--repo") and k + 1 < len(words):
                repos.add(words[k + 1])
            elif w.startswith("--repo="):
                repos.add(w.split("=", 1)[1])
    return repos


def _release_create_reason(args, repos):
    tag, named = None, []
    j = 0
    while j < len(args):
        a = args[j]
        j += 1
        if a and all(c in "<>&" for c in a):
            return "a redirect on gh release create cannot be checked; rerun it plain"
        if a.startswith("-"):
            name, eq, val = a.partition("=")
            if name in GH_CREATE_VALUE:
                if not eq:
                    if j >= len(args):
                        return f"gh option {name} has no value"
                    val = args[j]
                    j += 1
                if name in ("-R", "--repo"):
                    named.append(val)
            elif name not in GH_CREATE_FLAGS:
                return (f"gh release create option {name} is not on the guard's list (--notes-file and asset "
                        "files could upload any local file); use --title and --notes")
        elif tag is None:
            tag = a
        else:
            return (f"gh release create takes no asset file ({a!r}): it runs outside the sandbox and could "
                    "upload any local file")
    if tag is None:
        return "gh release create needs its tag"
    if not named or any(r not in repos for r in named):
        return f"gh release create goes only to {', '.join(sorted(repos))}, named once with -R"
    return None


def gh_boundary(root, cmd, entries=None):
    """None when the line may run; otherwise why not (round-5 review R3). `gh release create` for a
    repository in sandbox.excludedCommands runs outside the sandbox, where its extra arguments are asset
    files and --notes-file reads a file: any local file could be published. Only the tag and plain flags
    pass. With no such entry the command runs sandboxed and this check stays out of the way."""
    segments = shell_segments(cmd)
    if segments is None:
        if GH_CREATE_MENTION_RE.search(without_heredocs(cmd)) and release_repos(root, entries):
            return f"cannot parse this gh command; {GATED_HELP}"
        return None
    repos = None
    for seg in segments:  # the words the shell runs: g''h and g\h are gh (round-6 S2)
        i = command_index(seg)
        if i >= len(seg) or os.path.basename(seg[i]) != "gh":
            continue
        rest = seg[i + 1:]
        # Only the first two words that are not options decide (round-7 T4): `gh pr create --base release`
        # names a branch, not a release.
        if [w for w in rest if not w.startswith("-")][:2] != ["release", "create"]:
            continue
        repos = release_repos(root, entries) if repos is None else repos
        if not repos:
            return None
        if len(segments) > 1 or not plain_line(cmd):  # round-8 U1
            return f"gh release create: {GATED_HELP}"
        if rest[:2] != ["release", "create"]:
            return "write gh release create in its plain form: gh release create <tag> -R <repo> --notes ..."
        why = _release_create_reason(rest[2:], repos)
        if why:
            return why
    return None


HISTORY_VERBS = r"(?:push|reset|filter-branch|filter-repo|branch|tag|reflog|update-ref|checkout|switch|config)"
HISTORY_MENTION_RE = re.compile(r"\bgit\b.*\b" + HISTORY_VERBS + r"\b", re.S)
SUBST_RE = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")  # inner text of $(...) and `...`
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
SHORT_CLUSTER_RE = re.compile(r"-[A-Za-z]+")
VALUE_LONGS = {"--sort", "--format"}  # their value may look like a cluster: `--sort -taggerdate`


def _has_long(longs: set, *names: str, min_len: int = 4) -> bool:
    """git accepts an unambiguous prefix of a long option: `--ha` is `--hard`."""
    return any(n.startswith(o) and len(o) >= min_len for o in longs for n in names)


def _history_reason(sub: str, args: list) -> str | None:
    """Why `git <sub> <args>` changes what `git revert` cannot restore (migration 0054), or None."""
    shorts = "".join(a[1:] for k, a in enumerate(args)
                     if SHORT_CLUSTER_RE.fullmatch(a) and not (k and args[k - 1] in VALUE_LONGS))
    longs = {a.split("=", 1)[0] for a in args if a.startswith("--")}
    has = lambda *names: _has_long(longs, *names)  # noqa: E731
    if sub == "push":
        if has("--force", "--force-with-lease", "--mirror", "--prune", "--delete") or set(shorts) & set("fd"):
            return "push that forces, mirrors, prunes or deletes remote refs"
        if any(a[:1] in "+:" and len(a) > 1 for a in args if not a.startswith("-")):
            return "push with a forced (+) or deleting (:) refspec"
    elif sub == "reset" and has("--hard"):
        return "reset --hard"
    elif sub in ("filter-branch", "filter-repo", "update-ref"):
        return f"git {sub} rewrites refs"
    elif sub == "branch" and (set(shorts) & set("DMCf") or has("--force")):
        return "branch deletion or forced move"
    elif sub == "tag" and (set(shorts) & set("df") or has("--delete", "--force")):
        return "tag deletion or forced move"
    elif sub == "checkout" and "B" in shorts:
        return "checkout -B resets a branch"
    elif sub == "switch" and ("C" in shorts or _has_long(longs, "--force-create", min_len=8)):  # not --force
        return "switch -C resets a branch"
    elif sub == "reflog" and args[:1] and args[0] in ("expire", "delete"):
        return "reflog expiry or deletion"
    elif (sub == "config" and any(a.casefold().startswith("alias.") for a in args)
          and not has("--get", "--get-all", "--get-regexp", "--list") and "l" not in shorts):
        return "a git alias can hide a history rewrite"
    return None


def git_history(cmd: str, depth: int = 0) -> str | None:
    """None when no git call on the line rewrites history or deletes refs; otherwise why.
    Parsed as tokens, so quoted flags and operators right after a flag count, and words inside a
    commit message or a search pattern do not. The text of `$(...)`, backticks, `sh -c` and
    `eval` is checked the same way. A line that cannot be parsed fails closed."""
    text = without_heredocs(cmd)
    if depth > 3:
        return "git nested too deep to check; rerun it as one plain command" if HISTORY_MENTION_RE.search(text) else None
    for m in SUBST_RE.finditer(text):
        why = git_history(m.group(1) if m.group(1) is not None else m.group(2), depth + 1)
        if why:
            return why
    segments = shell_segments(cmd)
    if segments is None:
        return "cannot parse this git command; rerun it as one plain command" if HISTORY_MENTION_RE.search(text) else None
    for seg in segments:
        for j, t in enumerate(seg):
            inner = None
            if t == "eval":
                inner = " ".join(seg[j + 1:])
            elif os.path.basename(t) in SHELLS:
                k = next((k for k in range(j + 1, len(seg)) if re.fullmatch(r"-\w*c\w*", seg[k])), None)
                inner = seg[k + 1] if k is not None and k + 1 < len(seg) else None
            if inner:
                why = git_history(inner, depth + 1)
                if why:
                    return why
    # Every `git` token starts a call: wrappers (xargs -n1, time -p, env -i, sudo -u x, nice,
    # timeout 60) and their options cannot hide it. Quoted text is one token, so a message is not.
    calls = [seg[j:] for seg in segments for j, t in enumerate(seg) if os.path.basename(t) == "git"]
    for seg in calls:
        i = 1
        while i < len(seg) and seg[i].startswith("-"):
            opt = seg[i]
            if opt.split("=", 1)[0] in ("-c", "--config-env"):
                value = seg[i + 1] if opt in GIT_GLOBAL_WITH_VALUE and i + 1 < len(seg) else opt
                if "alias." in value.casefold():
                    return "a git alias set on the line can hide a history rewrite"
            i += 2 if opt in GIT_GLOBAL_WITH_VALUE else 1
        if i < len(seg):
            why = _history_reason(seg[i], seg[i + 1:])
            if why:
                return why
    return None


def filtered_test_run(cmd: str) -> bool:
    """A test command whose exit code a pipe hides. Only a real run counts, not a mention."""
    text = without_heredocs(cmd)
    return bool(TEST_PIPE_RE.search(text)) and "pipefail" not in text


# Scripts that sandbox.excludedCommands runs outside the Bash sandbox (plan 0.3.64 item 20, work-brain
# diary 20261117-112508): a session that can edit one can run anything unsandboxed through it.
SCRIPT_SUFFIXES = (".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl")
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")


def excluded_entries(root, home=None) -> list:
    """Every sandbox.excludedCommands entry of the brain's shared and local settings and the user's."""
    home = Path(home) if home is not None else Path(os.path.expanduser("~"))
    out = []
    for f in [Path(root) / n for n in SETTINGS_FILES] + [home / ".claude/settings.json"]:
        try:
            cfg = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sb = cfg.get("sandbox") if isinstance(cfg, dict) else None
        ex = sb.get("excludedCommands") if isinstance(sb, dict) else None
        out += [e for e in ex if isinstance(e, str)] if isinstance(ex, list) else []
    return out


def excluded_scripts(root, entries) -> dict:
    """Real path -> entry, for each script file an entry names: a word ending in a script suffix,
    or a first word holding a slash (the program itself). Relative paths are the brain's."""
    found = {}
    for entry in entries:
        try:
            words = shlex.split(entry)
        except ValueError:
            continue
        for i, w in enumerate(words):
            w = w[:-2] if w.endswith(":*") else w.rstrip("*")
            if not w or w.startswith("-") or not (w.endswith(SCRIPT_SUFFIXES) or (i == 0 and "/" in w)):
                continue
            try:  # a NUL in an entry makes realpath raise: such an entry names no file
                p = Path(os.path.expanduser(w))
                found.setdefault(os.path.realpath(p if p.is_absolute() else Path(root) / p), entry)
            except (ValueError, OSError):
                continue
    return found


FOLD_CASE = sys.platform in ("darwin", "win32")  # their volumes ignore case by default


def path_key(p: str) -> str:
    """A path as the volume compares it, so `Scripts/Run.sh` cannot walk around `scripts/run.sh`."""
    return p.casefold() if FOLD_CASE else p


def same_path(a: str, b: str) -> bool:
    return path_key(a) == path_key(b)


def _under(path: str, base: str) -> bool:
    path, base = path_key(path), path_key(base)
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def exposed_scripts(root, cfg, entries) -> list:
    """(path, entry, why) for each excluded script a session can edit: inside the brain but outside
    .claude/ (which Claude Code and the guard protect), or under a guards.write_outside entry."""
    brain = os.path.realpath(str(root))
    outside = [e for e in _guards(cfg).get("write_outside") or [] if isinstance(e, str) and e]
    out = []
    for real, entry in sorted(excluded_scripts(root, entries).items()):
        if _under(real, brain):
            if not _under(real, os.path.join(brain, ".claude")):
                out.append((real, entry, "inside the brain, outside .claude/"))
            continue
        for w in outside:
            try:  # a NUL in a config entry must not take the whole guard down (it fails open)
                w = os.path.expanduser(w)
                hit = fnmatch.fnmatchcase(path_key(real), path_key(w)) if "*" in w else _under(real, os.path.realpath(w))
            except (ValueError, OSError):
                continue
            if hit:
                out.append((real, entry, "under guards.write_outside"))
                break
    return out


def names_exposed_script(root, cfg, cmd: str, cwd=None):
    """(path, entry) of an exposed script that a shell line names, or None. Each word (and the part
    after `=`, as in dd's `of=`) is resolved against the working folder; when the line changes
    folder (`cd`, `pushd`), a word is also matched by file name alone. Best effort, like the rest."""
    exposed = exposed_scripts(root, cfg, excluded_entries(root))
    if not exposed:
        return None
    text = without_heredocs(cmd)
    words = _tokens(text) or re.split(r"[\s'\"<>;&|()]+", text)
    base = Path(cwd) if cwd else Path(root)
    moves = bool({"cd", "pushd"} & set(words))
    for word in words:
        for w in [word] + ([word.split("=", 1)[1]] if "=" in word else []):
            if not w or w.startswith("-"):
                continue
            try:
                p = Path(os.path.expanduser(w))
                real = os.path.realpath(p if p.is_absolute() else base / p)
            except (ValueError, OSError):
                continue
            for path, entry, _why in exposed:
                if same_path(real, path) or (moves and same_path(os.path.basename(w), os.path.basename(path))):
                    return path, entry
    return None
