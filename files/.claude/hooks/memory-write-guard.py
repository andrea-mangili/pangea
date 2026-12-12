#!/usr/bin/env python3
"""PreToolUse / PermissionRequest hook: governed-write and secret guard.

Deterministic rules (no LLM). It does not replace Claude Code permissions,
sandboxing or backups; Bash coverage is best-effort pattern matching.

PreToolUse:        deny | ask | (no output = normal permission flow)
Governance asks carry a class ("ask:<class>"); with approvals.mode
"deny-unless-approved" (migration 0006) they become deny unless a turn grant
written by the approval-grant hook covers the class.
PermissionRequest: deny only for hard violations; never auto-allows.
Fail mode: closed (deny) for paths inside governed layers, open elsewhere.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import (  # noqa: E402
    BrainError, confine, emit, find_root, is_inside, load_config, now_local,
    parse_frontmatter, read_stdin_json, rel_inside,
)
from secret_patterns import SECRET_FILE_RE, scan_secrets  # noqa: E402
import approvals  # noqa: E402
from hook_text import safe_config, text  # noqa: E402
import shell_guard  # noqa: E402

RELEASE_SIGNERS = ".claude/skills/daily-journal/pangea-signers"
PATH_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path",
              "NotebookEdit": "notebook_path"}
GOVERNANCE_FILES = {
    "AGENTS.md", "CLAUDE.md", ".gitignore", ".brain/config.md", ".brain/scope.md",
    ".brain/schema.md", ".brain/risk-profile.md", ".brain/memory-policy.md",
    ".brain/capability-map.md", ".brain/system-registry.md",
}
GOVERNANCE_PREFIXES = (".claude/", ".brain/contracts/")
# The brain's own protections (permissions, sandbox, hooks): class "protection",
# kept gated when the other governance classes are not (migration 0009).
PROTECTION_FILES = {".claude/settings.json", ".claude/settings.local.json",
                    # run outside the Bash sandbox (sandbox.excludedCommands) or imported there
                    ".claude/skills/daily-journal/scripts/journal_state.py",
                    ".claude/skills/daily-journal/scripts/brain_push.py",
                    ".claude/skills/deep-study/scripts/research_fetch.py",
                    ".claude/skills/brain-lint/scripts/brain_lint.py",
                    ".claude/skills/brain-lint/scripts/test_run.py",
                    ".claude/skills/llm-wiki/scripts/wiki_lint.py",
                    ".claude/skills/brain-memory/scripts/memory_lint.py",
                    # added 2026-11-24 (code-reviewer, item 29 G3): excluded or imported there too;
                    # test_guard_protection_list derives the set from settings and imports
                    ".claude/skills/brain-lint/scripts/drift_lint.py",
                    ".claude/skills/brain-lint/scripts/brain_index.py",  # brain_lint imports it (G1)
                    ".claude/skills/brain-lint/scripts/brain_move.py",
                    ".claude/skills/brain-lint/scripts/reorganise.py",
                    ".claude/skills/brain-prune/scripts/prune_apply.py",
                    ".claude/skills/mac-security/scripts/mac_security.py",
                    # test_run imports it (Pangea item 30)
                    ".claude/skills/brain-lint/scripts/compute_profile.py",
                    # brain_lint imports it (migration 0075)
                    ".claude/skills/brain-lint/scripts/acceptance_lock.py",
                    # MCP server registration, pre-approved tools (migration 0082)
                    ".mcp.json"}
PROTECTION_PREFIXES = (".claude/hooks/", ".claude/mcp/", ".brain/mods/brain-memory/hooks/",
                       ".brain/mods/brain-memory/.claude-plugin/")
GOVERNED_LAYER_PREFIXES = ("raw/", "wiki/", "memory/", "journal/", ".brain/", ".claude/")
WIKI_GATED = {"validated", "canonical", "deprecated", "archived"}
MEMORY_TRUST = {"user-said", "agent-written", "external"}
BASH_WRITE_RE = re.compile(
    r"(>>?|\btee\b|\bmv\b|\bcp\b|\brm\b|\brmdir\b|\bsed\s+(-[a-zA-Z]*i|--in-place)|\bperl\s+-[a-zA-Z]*i"
    r"|\btruncate\b|\bdd\b|\bchmod\b|\bchown\b|\bln\b|\btouch\b|\bunlink\b"
    r"|\bgit\s+(checkout|restore|reset|clean|rm|mv|stash|apply))")
BASH_SECRET_READ_RE = re.compile(
    r"\b(cat|less|more|head|tail|bat|grep|rg|sed|awk|cp|scp|curl|base64|xxd|strings|open)\b[^|;&]*"
    r"(\.env\b|\.pem\b|credentials\.json|token\.json|id_rsa|\.key\b)")
BASH_GIT_PUBLISH_RE = re.compile(r"\bgit\s+(add|commit|push)\b")
JOURNAL_GATED_CMD_RE = re.compile(r"journal_state\.py\s+(reopen|retro-create)\b")
BASH_RM_RF_RE = re.compile(r"\brm\s+-[a-zA-Z]*[rR][a-zA-Z]*f|\brm\s+-[a-zA-Z]*f[a-zA-Z]*[rR]")
TEMP_DELETE_UNSAFE_RE = re.compile(r"[;&|`<>\n]|\$\(")
# Scripts in sandbox.excludedCommands run outside the sandbox only when the command is exactly
# `python3 .claude/skills/<skill>/scripts/<name>.py ...` (migrations 0009/0010); anything else
# runs sandboxed and fails (2026-11-02: a pipe sank complete-open and a commit in one session).
LEGACY_EXCLUDED = ("journal_state", "brain_push", "research_fetch")
EXCLUDED_BARE_RE = re.compile(r"^python3 \.claude/skills/[\w-]+/scripts/(journal_state|brain_push|research_fetch)\.py(\s|$)")
QUOTED_RE = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'[^']*'")


def excluded_python(root) -> dict:
    """{script name: [paths as written]} for the `python3 <path>.py` entries of sandbox.excludedCommands."""
    out = {}
    for entry in shell_guard.excluded_entries(root):
        words = entry.split()
        if len(words) >= 2 and words[0] == "python3" and words[1].endswith(".py"):
            paths = out.setdefault(Path(words[1]).stem, [])
            if words[1] not in paths:
                paths.append(words[1])
    return out


def own_script(word, excluded, root, cwd) -> bool:
    """True when `word` is the brain's own script that only shares its file name with an excluded one
    (Pangea 0.3.70): an existing file inside the brain, outside `.claude/`, whose path does not end like
    an excluded path (from another folder the bare form would run it) and whose bytes are not those of an
    excluded script. Anything that cannot be told apart is not."""
    try:
        p = os.path.expanduser(word)
        if not os.path.isabs(p):
            if cwd is None:
                return False
            p = os.path.join(str(cwd), p)
        real, brain = os.path.realpath(p), os.path.realpath(str(root))
        if not os.path.isfile(real) or not shell_guard._under(real, brain) \
                or shell_guard._under(real, os.path.join(brain, ".claude")):
            return False
        spellings = [shell_guard.path_key(x) for x in (real, os.path.normpath(p))]
        for rel in excluded:
            tail = os.sep + shell_guard.path_key(os.path.normpath(rel)).lstrip(os.sep)
            if any(s.endswith(tail) for s in spellings):
                return False
            target = os.path.realpath(os.path.join(brain, os.path.expanduser(rel)))
            if shell_guard.same_path(target, real):
                return False
            if os.path.exists(target) and Path(target).read_bytes() == Path(real).read_bytes():
                return False
        return True
    except (OSError, ValueError):
        return False


def known_place(head, root, cwd) -> bool:
    """The script of a `script_heredoc_head` line is inside the brain or in ~/.claude/skills. Known limit:
    a brain script that runs its own input as commands is not told apart."""
    word = next(w for w in head.split(" ")[1:] if w and not w.startswith("-"))
    path = os.path.normpath(os.path.join(str(cwd or root), os.path.expanduser(word)))
    skills = os.path.expanduser("~/.claude/skills") + os.sep
    return path.startswith(skills) or os.path.realpath(path).startswith(os.path.realpath(str(root)) + os.sep)


def excluded_not_bare(cmd, scripts=None, root=None, cwd=None):
    """(script name, why) when cmd invokes an excluded script in a form the guard refuses, else None.
    An excluded entry runs outside the sandbox only in the exact `python3 <path>.py ...` form; its
    path is relative, so it is read from the shell's folder: from anywhere but the brain root it may
    name a copy the session wrote (round-5 review R1). Hence only the bare form from the brain root:
    no environment prefix, interpreter option, other interpreter or shell operator."""
    scripts = scripts or {}
    names = set(scripts) | set(LEGACY_EXCLUDED)
    segments = shell_guard.shell_segments(cmd)
    if segments is None:  # quoting the shell would reject: refuse only when it may name a script
        text = shell_guard.without_heredocs(cmd)
        hit = next((n for n in sorted(names) if f"{n}.py" in text), None) if "python" in text else None
        return (hit, "shape") if hit else None
    # Decided on the words the shell runs, not on the raw text (round-6 S2): `p'ython3'`, `\python3`,
    # `brain_mo've'.py` are the same command. Only the script as the interpreter's first argument counts (S5).
    root_s = str(root) if root is not None else os.getcwd()
    # a `cd` on the line moves the folder a relative path is read from: such a path is not looked up
    moves = any(w in ("cd", "pushd", "popd") for s in segments for w in s)
    for seg in segments:
        j = shell_guard.python_script_index(seg, names, root_s)
        if j is None:
            continue
        name = Path(seg[j]).stem
        rel = scripts.get(name)
        known = rel or [str(p.relative_to(root_s)) for p in
                        sorted(Path(root_s).glob(f".claude/skills/*/scripts/{name}.py"))]
        if not (moves and not os.path.isabs(os.path.expanduser(seg[j]))) and own_script(seg[j], known, root_s, cwd):
            continue
        if len(segments) > 1 or not shell_guard.plain_line(cmd):  # round-8 U1: plain bytes, one command
            return name, "plain"
        shape = (j == 1 and seg[0] == "python3"
                 and (seg[1] in rel if rel else bool(EXCLUDED_BARE_RE.match(f"python3 {seg[1]}")))
                 and not any(t and all(c in "<>&" for c in t) for t in seg)
                 and not (name == "research_fetch" and "-B" in seg[2:]))
        if not shape:
            return name, "shape"
        if rel and (cwd is None or root is None or not shell_guard.same_path(
                os.path.realpath(cwd), os.path.realpath(str(root)))):
            return name, "folder"
    return None


def temp_roots():
    """Claude Code's per-user temp area and this process's TMPDIR, as realpaths."""
    roots = {os.path.realpath(f"/tmp/claude-{os.getuid()}")}
    if os.environ.get("TMPDIR"):
        roots.add(os.path.realpath(os.environ["TMPDIR"]))
    return roots


def temp_only_delete(cmd, root=None):
    """True for a single `rm` whose every target lies strictly inside a temp root
    or, since migration 0040, strictly inside the brain root (not `.git`).

    Session scratch, test copies and fixtures are regenerable (AGENTS.md § 8
    storage hygiene; {{OWNER}}, 2026-10-23); inside the brain, git is the undo
    ({{OWNER}}, 2026-10-27). Anything chained, substituted or escaping with `..`
    or relative stays gated."""
    if TEMP_DELETE_UNSAFE_RE.search(cmd):
        return False
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False
    if not tokens or tokens[0] != "rm":
        return False
    targets = [t for t in tokens[1:] if not t.startswith("-")]
    if not targets:
        return False
    roots = temp_roots()
    brain = os.path.realpath(str(root)) if root is not None else None
    for t in targets:
        t = re.sub(r"^\$\{?TMPDIR\}?(?=/|$)", os.environ.get("TMPDIR", "/nonexistent"), t)
        if not t.startswith("/") or ".." in t.split("/"):
            return False  # relative: the shell's cwd is unknown here
        glob = re.search(r"[*?\[]", t)
        check = os.path.dirname(t[:glob.start()]) if glob else t
        real = os.path.realpath(check)
        # A plain target must lie strictly below a root; a glob may list a root's entries.
        if any(real.startswith(r + os.sep) or (glob and real == r) for r in roots):
            continue
        if brain and real.startswith(brain + os.sep) and \
                not (real + os.sep).startswith(os.path.join(brain, ".git") + os.sep):
            continue
        return False
    return True


def trust_of(text):
    try:
        fm, _ = parse_frontmatter(text or "")
    except BrainError:
        return None
    return (fm or {}).get("trust")


def status_of(text):
    try:
        fm, _ = parse_frontmatter(text or "")
    except BrainError:
        return "invalid-frontmatter"
    return (fm or {}).get("status")


def resulting_text(tool, ti, current):
    """Best-effort simulation of the file content after the tool runs."""
    if tool == "Write":
        return ti.get("content") if isinstance(ti.get("content"), str) else None
    if tool == "Edit":
        old, new = ti.get("old_string"), ti.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or current is None:
            return None
        if old not in current:
            return None
        return current.replace(old, new) if ti.get("replace_all") else current.replace(old, new, 1)
    if tool == "MultiEdit":
        text = current
        for e in ti.get("edits") or []:
            if text is None or not isinstance(e, dict):
                return None
            old, new = e.get("old_string"), e.get("new_string")
            if not isinstance(old, str) or not isinstance(new, str) or old not in text:
                return None
            text = text.replace(old, new) if e.get("replace_all") else text.replace(old, new, 1)
        return text
    return None


def new_content_fragments(tool, ti):
    if tool == "Write":
        return [ti.get("content")]
    if tool == "Edit":
        return [ti.get("new_string")]
    if tool == "MultiEdit":
        return [e.get("new_string") for e in (ti.get("edits") or []) if isinstance(e, dict)]
    if tool == "NotebookEdit":
        return [ti.get("new_source")]
    return []


def guards_conf(cfg) -> dict:
    g = cfg.get("guards")
    return g if isinstance(g, dict) else {}


def under_path(path: str, base: str) -> bool:
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def write_allowed_outside(cfg, raw_path: str) -> bool:
    """Migration 0049: outside the brain only temp folders, Claude Code's own plan and
    transcript folders, and what `guards.write_outside` lists (a folder or a glob)."""
    expanded = os.path.expanduser(raw_path)
    if expanded.startswith("~"):
        # an unknown ~user does not expand; realpath would read it against this
        # process's cwd, which may sit in an allowed folder (rb-176, 2026-12-02)
        return False
    real = os.path.realpath(expanded)
    bases =["/tmp", "/private/tmp", "/private/var/folders", tempfile.gettempdir(),
             "~/.claude/plans", "~/.claude/projects"]
    for base in bases:
        if under_path(real, os.path.realpath(os.path.expanduser(base))):
            return True
    for entry in guards_conf(cfg).get("write_outside") or []:
        if not isinstance(entry, str) or not entry:
            continue
        if "*" in entry:
            if fnmatch.fnmatchcase(real, os.path.expanduser(entry)):
                return True
        elif under_path(real, os.path.realpath(os.path.expanduser(entry))):
            return True
    return False


def same_or_under(path, base) -> bool:
    """On the real path, ignoring case: macOS volumes do, so a spelling cannot walk around a rule."""
    return under_path(os.path.realpath(path).casefold(), os.path.realpath(base).casefold())


def exposed_reason(name, entry):
    return (f"{name} runs outside the Bash sandbox (sandbox.excludedCommands `{entry}`), so no session "
            "may edit it: the owner edits it in a terminal, or moves it under .claude/ (plan 0.3.64 item 20)")


def decide_path(root, cfg, tool, ti):
    raw_path = ti.get(PATH_TOOLS[tool])
    if not isinstance(raw_path, str) or not raw_path:
        return None, None
    target = Path(os.path.expanduser(raw_path))
    real = os.path.realpath(target if target.is_absolute() else Path(root) / target)
    for path, entry, _why in shell_guard.exposed_scripts(root, cfg, shell_guard.excluded_entries(root)):
        if shell_guard.same_path(real, path):
            return "deny", exposed_reason(raw_path, entry)
    if not is_inside(root, raw_path):
        starts_inside = (not Path(raw_path).is_absolute()) or raw_path.startswith(str(root) + os.sep)
        if ".." in Path(raw_path).parts and starts_inside:
            return "deny", "path traversal out of the brain root"
        if write_allowed_outside(cfg, raw_path):
            return None, None
        return "deny", (f"{raw_path} is outside the brain. If the owner wants this, add the folder to "
                        "guards.write_outside in .brain/config.md (migration 0049)")
    if raw_path.startswith("~") and not write_allowed_outside(cfg, raw_path):
        return "deny", (f"{raw_path} is outside the brain. If the owner wants this, add the folder to "
                        "guards.write_outside in .brain/config.md (migration 0049)")
    try:
        p = confine(root, raw_path)
    except BrainError as exc:
        return "deny", f"path rejected ({exc})"
    rel = p.relative_to(root).as_posix()
    runtime = cfg["paths"]["runtime"].rstrip("/") + "/"

    if SECRET_FILE_RE.search(rel):
        return "deny", "writing secret/credential files inside the brain is not allowed"
    for frag in new_content_fragments(tool, ti):
        hit = scan_secrets(frag)
        if hit:
            return "deny", f"content looks like a secret ({hit}); secrets never enter the repository"
    if same_or_under(p, root / ".git") or any(part.casefold() == ".git" for part in Path(rel).parts):
        return "deny", "git's own files (config, hooks) can run programs outside the sandbox (migration 0049)"
    if same_or_under(p, root / RELEASE_SIGNERS):
        return "deny", ("the keys trusted for Pangea releases change only by a signed release or by the "
                        "owner by hand in a terminal (migration 0049)")
    if rel.startswith(runtime + "actions/") or rel == runtime + "actions":
        return "deny", "journal action records are written only by the journal-trigger hook"
    if rel.startswith(runtime) and not rel.startswith(runtime + "session-title/"):
        # session-title/: the one file a session writes (CLAUDE.md § Parallel sessions).
        return "deny", "runtime state is owned by hooks and scripts"

    current = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
    after = resulting_text(tool, ti, current)

    if rel.startswith("raw/") and rel != "raw/.gitkeep":
        if current is not None or tool != "Write":
            return "deny", "raw sources are immutable after acquisition; add a new version as a new file"
        return None, None

    if rel in ("wiki/log.md", "memory/log.md"):
        if current is not None and (after is None or not after.startswith(current)):
            return "ask:log", f"{rel} is append-only; this change rewrites existing entries"
        return None, None

    if rel.startswith("wiki/") and rel.endswith(".md") and rel != "wiki/index.md":
        before_st = status_of(current) if current is not None else None
        after_st = status_of(after) if after is not None else before_st
        if before_st == "canonical":
            return "ask:wiki", "editing a canonical wiki page requires {{OWNER}}'s confirmation"
        if after_st in WIKI_GATED and after_st != before_st:
            return "ask:wiki", f"wiki lifecycle transition to '{after_st}' requires {{OWNER}}'s confirmation"
        return None, None

    # Migration 0038 (direct-write model): memory is written directly, no promotion gate;
    # every memory carries an origin label instead.
    if rel.startswith("memory/candidates/") and rel != "memory/candidates/.gitkeep":
        if after is not None:
            return "deny", "memory/candidates/ is retired (migration 0038): write the memory in memory/insights/ with a trust: label"
        return None, None

    if rel.startswith("memory/insights/") and rel != "memory/insights/.gitkeep" and after is not None:
        if trust_of(after) not in MEMORY_TRUST:
            return "deny", "every memory needs trust: " + " | ".join(sorted(MEMORY_TRUST)) + " (migration 0038)"
        return None, None

    if rel.startswith("journal/") and rel != "journal/index.md":
        before_st = status_of(current) if current is not None else None
        after_st = status_of(after) if after is not None else before_st
        if current is not None and after_st != before_st:
            return "deny", "journal status transitions go through daily-journal/scripts/journal_state.py"
        if current is None:
            return "deny", "journal day files are created by the journal-trigger hook or journal_state.py"
        if before_st == "closed":
            return "ask:journal", "this journal day is closed; changing it requires {{OWNER}}'s confirmation"
        return None, None

    if rel in PROTECTION_FILES or rel.startswith(PROTECTION_PREFIXES):
        return "ask:protection", f"{rel} holds the brain's protections; changes require {{OWNER}}'s confirmation"
    if rel in GOVERNANCE_FILES or rel.startswith(GOVERNANCE_PREFIXES):
        return "ask:governance", f"{rel} is a governance file; changes require {{OWNER}}'s confirmation"
    return None, None


BENIGN_REDIRECT_RE = re.compile(r"\d*>&\d+|&>\s*/dev/null|\d*>>?\s*/dev/null")


def decide_bash(root, cfg, ti, cwd=None):
    cmd = ti.get("command")
    if not isinstance(cmd, str) or not cmd:
        return None, None
    runtime = cfg["paths"]["runtime"].rstrip("/")
    if BASH_SECRET_READ_RE.search(cmd):
        return "deny", "reading secret/credential files is not allowed"
    scripts = excluded_python(root)
    bad = excluded_not_bare(cmd, scripts, root, cwd)
    if bad:
        script, kind = bad
        if kind == "plain":
            return "deny", f"{script}.py runs outside the Bash sandbox: {shell_guard.GATED_HELP}."
        if kind == "folder":
            return "deny", (f"{script}.py runs outside the Bash sandbox, so it runs only from the brain root "
                            f"({root}): its path is read from the shell's folder ({cwd or 'unknown'}). "
                            f"Run `cd {root}` alone first, then the command alone.")
        return "deny", (f"{script}.py must run as a bare command, or the Bash sandbox catches it: exactly "
                        f"`python3 {scripts.get(script, [f'.claude/skills/<skill>/scripts/{script}.py'])[0]} <args>` "
                        "from the brain root: no environment prefix, interpreter option, other python, pipe, "
                        "&&, ;, cd, redirect or absolute path. Rerun it alone.")
    why = shell_guard.git_boundary(root, cfg, cmd, cwd)
    if why:
        return "deny", why
    why = shell_guard.gh_boundary(root, cmd)
    if why:
        return "deny", why
    if shell_guard.filtered_test_run(cmd):
        return "deny", ("a pipe hides the test command's exit code (the pipe's last command answers). "
                        "Send the output to a file instead, or use the skill script test_run.py (migration 0049)")
    writes = BASH_WRITE_RE.search(BENIGN_REDIRECT_RE.sub(" ", cmd))
    if writes and runtime + "/test-ledger" in cmd:
        return "deny", "the test ledger is written only by test_run.py"
    if writes and runtime + "/actions" in cmd:
        return "deny", "journal action records are written only by the journal-trigger hook"
    exposed = shell_guard.names_exposed_script(root, cfg, cmd, cwd) if writes else None
    if exposed:
        return "deny", exposed_reason(exposed[0], exposed[1])
    if runtime + "/grants" in cmd:
        return "deny", "approval grants are written only by the approval-grant hook"
    text = shell_guard.command_text(cmd)  # quoted text that only names a command is data (ob-019)
    if JOURNAL_GATED_CMD_RE.search(text):
        return "ask:reopen", "reopening or retro-creating a journal day requires {{OWNER}}'s confirmation"
    head = shell_guard.script_heredoc_head(cmd)  # the body is a script's input: only its line is read
    if head is not None and not known_place(head, root, cwd):
        head = None
    if BASH_RM_RF_RE.search(text if head is None else shell_guard.command_text(head)) and not temp_only_delete(cmd, root):
        return "ask:delete", ("recursive forced deletion requires {{OWNER}}'s confirmation. Inside a temp root or "
                              "the brain it needs none, but only as one bare `rm` with absolute paths: no `;`, "
                              "`&&`, pipe or redirect in the same command")
    history = shell_guard.git_history(cmd)
    if history:
        return "ask:history", (f"{history}: force push, history rewrite and ref deletion cannot be undone "
                               "with git revert; they require the owner's approval in this turn")
    if BASH_GIT_PUBLISH_RE.search(text):
        return "ask:git", "staging/committing/pushing requires {{OWNER}}'s explicit request"
    # The former best-effort "ask" on shell writes to governed layers was
    # dropped in migration 0009: the Bash sandbox (0007) denies those writes.
    return None, None


def gate(root, cfg, event, decision, reason, target):
    """Resolve "ask:<class>" (migration 0006). Mode "ask": plain ask (pre-0006).
    Mode "deny-unless-approved": a valid turn grant for the class keeps the
    guard silent (normal permission flow); otherwise deny. PermissionRequest
    never gets a gated deny (the PreToolUse decision already applied)."""
    if not decision or not decision.startswith("ask:"):
        return decision, reason
    cls = decision.split(":", 1)[1]
    s = approvals.settings(cfg)
    if s["mode"] != "deny-unless-approved":
        return "ask", reason
    session_id = event.get("session_id") if isinstance(event.get("session_id"), str) else ""
    now = now_local(cfg)
    if cls not in s["gated_classes"]:
        if (event.get("hook_event_name") or "PreToolUse") != "PermissionRequest":
            approvals.log_use(root, cfg, session_id, cls, target or "", "ungated", now)
        return None, None
    if (event.get("hook_event_name") or "PreToolUse") == "PermissionRequest":
        return "ask", reason
    if approvals.valid_grant(root, cfg, session_id, cls, now):
        approvals.log_use(root, cfg, session_id, cls, target or "", "allowed-by-grant", now)
        return None, None
    approvals.log_use(root, cfg, session_id, cls, target or "", "denied-no-grant", now)
    return "deny", (f"{reason}. Blocked: no approval from {{OWNER}} in this turn (class {cls}). "
                    f"Ask {{OWNER}} in Italian; after they approve (e.g. 'approvo', 'procedi') retry.")


def respond(event_name, decision, reason):
    if not decision:
        return
    msg = f"[brain memory-write-guard] {reason}"
    if event_name == "PermissionRequest":
        if decision == "deny":
            emit({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                         "decision": {"behavior": "deny", "message": msg}}})
        return  # ask/none: leave the decision to the human prompt
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                 "permissionDecision": decision,
                                 "permissionDecisionReason": msg}})


GATED_MENTION_RE = re.compile(r"\bgit\b|\bgh\b|\.claude/(?:skills|hooks)/")


def gated_mention(cmd) -> bool:
    """True when a Bash line mentions a head that can run outside the sandbox (git, gh or a brain
    script); True as well when even that cannot be told."""
    try:
        return not isinstance(cmd, str) or GATED_MENTION_RE.search(cmd) is not None
    except Exception:
        return True


def main() -> int:
    try:
        event = read_stdin_json()
    except BrainError as exc:
        emit({"systemMessage": text("hook.invalid_input", safe_config(), hook="memory-write-guard", exc=exc)})
        return 0
    event_name = event.get("hook_event_name") or "PreToolUse"
    tool = event.get("tool_name")
    ti = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    root = None
    try:
        root = find_root(event)
        cfg = load_config(root)
        if tool in PATH_TOOLS:
            decision, reason = decide_path(root, cfg, tool, ti)
            target = rel_inside(root, ti.get(PATH_TOOLS[tool])) if isinstance(ti.get(PATH_TOOLS[tool]), str) else None
        elif tool == "Bash":
            cwd = event.get("cwd") if isinstance(event.get("cwd"), str) and event.get("cwd") else None
            decision, reason = decide_bash(root, cfg, ti, cwd)
            target = "Bash: " + str(ti.get("command", ""))[:80]
        else:
            decision, reason, target = None, None, None
        decision, reason = gate(root, cfg, event, decision, reason, target)
        respond(event_name, decision, reason)
    except Exception as exc:
        if tool == "Bash" and gated_mention(ti.get("command")):
            # Round-11 X3: a line that may run outside the sandbox is denied when judging it fails.
            respond(event_name, "deny", f"guard error ({type(exc).__name__}) while checking a command that may run "
                    "outside the sandbox; failing closed. Rerun it as one plain command.")
            return 0
        target = ti.get(PATH_TOOLS[tool]) if tool in PATH_TOOLS else None
        governed = False
        rel = rel_inside(root, target) if root is not None and isinstance(target, str) and target else None
        if rel is not None:
            governed = rel in GOVERNANCE_FILES or rel.startswith(GOVERNED_LAYER_PREFIXES)
        if governed:
            respond(event_name, "deny", f"guard error ({type(exc).__name__}); failing closed for a governed path")
        else:
            emit({"systemMessage": text("guard.internal_error", safe_config(), hook="memory-write-guard",
                                        exc=type(exc).__name__)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
