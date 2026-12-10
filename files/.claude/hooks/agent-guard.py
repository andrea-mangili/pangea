#!/usr/bin/env python3
"""PreToolUse guard for the brain's custom agents (R6, migration 0014).

Declared in each agent's own frontmatter, so it runs only while that agent is
active:  python3 -B "$CLAUDE_PROJECT_DIR"/.claude/hooks/agent-guard.py <agent>

In a bypass session an agent inherits bypass and its `tools` list is its only
own restriction (AGENTS.md § 11). This guard turns the agents' written rules
into deterministic checks. It fails closed: an unknown agent, a tool outside
the policy, missing input or a path it cannot resolve is denied.

Policies (POLICIES below):
- researcher, source-verifier: Bash runs exactly one command,
  `python3 [-B] [<root>/].claude/skills/deep-study/scripts/research_fetch.py
  scrape|search ...`, or one read-only search command, `grep`, `find` or
  `ls` (learn-056: this harness build has no Grep/Glob tools, so a local
  snapshot could not be searched); `find` without -exec/-ok/-delete/-fprint*/
  -fls, no argument naming a secret file (the sandbox read-deny still covers
  .env/.key/.pem inside a recursive grep); Read, Grep, Glob anywhere except
  secret-named files.
- golden-runner (blindness is what makes a golden run count):
  Read, Grep, Glob only inside a temp root (/private/tmp, /private/var/folders:
  scratch installs) or this brain's `.brain/evals/fixtures/` and
  `.claude/skills/`, with an explicit path; never a golden folder
  (`.brain/evals/golden/`, any case) or a folder that contains one at any
  depth (Grep and Glob); patterns may not name `golden` (any case), `..` or
  start with `/`.
  Bash runs exactly one skill script of a scratch install,
  `python3 [-B] <temp root>/.claude/skills/<skill>/scripts/<name>.py ...`,
  never brain_push.py or research_fetch.py, no argument naming `golden`.
- code-reviewer (read-only reviewer, may consult Codex): Read, Grep, Glob
  anywhere except secret-named files. Bash runs one read-only search
  (`grep`, `find`, `ls`, as above), one read-only git command (`status`,
  `diff`, `log`, `show`, `rev-parse`, `ls-files`, `blame`; no `-c`, `-C`,
  `--output`, `--ext-diff`, `--textconv`, `--exec`), or one Codex review in
  the isolated box (migration 0034): `python3 [-B] <this brain>/.claude/hooks/
  tools/codex_box.py review` with exactly one of `--scope working-tree` or
  `--base <ref>`, optionally `--focus <text>`, nothing else; or one attack on
  a decision brief (plan item 39): `codex_box.py attack --brief
  projects/<id>/decisions/<name>.md`, one small file with no secret. The Codex
  plugin's companion (`node ... codex-companion.mjs`) is always denied: it
  runs Codex on the host, where it can read the whole disk. Before a Codex call the guard
  lists the paths that review would send (working tree, untracked included;
  plus `<ref>...HEAD` with `--base`) and denies unless every one is code:
  a code suffix, or `.md` under `.claude/`, `.brain/evals/`, `.brain/mods/`,
  and none under journal/, memory/, raw/, wiki/, audits/, reports/,
  .handoffs.nosync/ (private brain content never reaches OpenAI).
- mutation-tester (independent test writer, migration 0062): Read, Grep,
  Glob anywhere except secret-named files; Write/Edit only inside a temp
  folder (its test overlay); Bash runs one read-only search, one read-only
  git command (as the code-reviewer), or `python3 [-B] <this brain>/.claude/
  skills/brain-lint/scripts/mutate.py ...`, which mutates a temp copy only.
- test-author (acceptance tests before the code, migration 0075): Read, Grep,
  Glob, Write, Edit; no Bash. Read and Grep are denied on uncommitted code
  (a code path in `git status`, untracked included) and on any folder that
  holds some, so the change in progress stays hidden; Glob lists names only.
  Write/Edit only inside a temp folder, as the mutation-tester.
- code-reviewer may also run this brain's `acceptance_lock.py verify
  [--task <id>]` (read-only), to grade a change against its locked tests.
- Agent memory (migration 0041): a path under `.claude/agent-memory/` is
  decided first by `_lib/agent_memory.py`: the agent's own directory only,
  and only when its definition sets `memory:`; Read/Grep/Glob there, Write/
  Edit of `.md` files whose resulting text has no secret, e-mail address or
  phone number and fits the size limits.
- A brain's own agent the Pangea migration gave Write/Edit for its memory
  (`<agent> --memory-only`, 0.3.60): agent memory as above; Write, Edit,
  MultiEdit, NotebookEdit and Bash anywhere else denied; every other tool
  passes, as before the migration.
- All agents: ToolSearch (it only loads tool schemas) and SubagentHandback
  (it only returns the report to the lead, learn-054) are allowed; Bash
  arguments may not contain ; & | < > ` $ \\ or a newline.

Limits: Bash checks are string matching; they hold only with the
no-metacharacter rule and exact script paths. WebFetch/WebSearch pass (the
network is the research agents' job). Settings deny rules, the sandbox and
the project hooks still apply on top of this guard.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

# a helper that fails to import must deny, not exit 1 (a non-blocking hook error lets the call go
# ahead); main() reads _IMPORT_ERROR first (round-13 review L4)
_IMPORT_ERROR = None
try:
    import agent_memory  # noqa: E402
    from brain_common import BrainError, emit, find_root, read_stdin_json  # noqa: E402
    from secret_patterns import SECRET_FILE_RE  # noqa: E402
except Exception as _exc:  # noqa: BLE001 - any failure of a helper refuses every call
    _IMPORT_ERROR = _exc

# Whole past sessions, redacted by patterns that cannot catch every secret: no agent reads them
# (security review 0.3.64, finding 2; the main session is held off by a permission deny).
TRANSCRIPTS = ".brain/runtime.nosync/transcripts"
ARCHIVE_REASON = "the session transcript archive is never read by agents"
ARCHIVE_GLOB_HINT = ("; this glob can match the archive from where the search starts: narrow it (e.g. "
                     "`*.md`, `wiki/**`) or start the search in a folder beside .brain/")


GLOB_MAX_LEN, GLOB_MAX_WILD, GLOB_MAX_GROUPS, GLOB_MAX_DEPTH = 512, 16, 16, 8  # past these: refused
GLOB_MAX_PARTS = 256  # distinct parts of a glob list; more is refused (round-8 U6)
# Every file the archive writes (_lib/transcripts.py: `<stem>.jsonl`, `<stem>/subagents/<name>.jsonl`,
# the `.<name>.<random>.tmp` of an unfinished copy) ends with one of these; test_agent_guard_round8
# fails if that stops being true
ARCHIVE_FILE_SUFFIXES = (".jsonl", ".tmp")
# Work budget of the archive judgement for one tool call, in steps (a step: one character tried on
# one edge, one state moved by one character, one position moved by one glob node). A count, not a
# timer, so a slower machine refuses the same globs, never more (round-9 review V2; measured
# speed and the margin: test_agent_guard_round9)
# Every closure expansion, alternative (empty ones too) and built state counts (round-10 W3).
# Measured on the M6 Mac with the counted class matcher (round 11), the slowest input (positive
# classes) runs at ~0.97M steps/s: the cap is ~0.62 s there idle, ~3x that under a loaded 12-job
# suite, ~3.1 s on a machine 5x slower, where the GLOB_MAX_SECONDS backstop also holds;
# the costliest pin (round-7 star alternation) ~234k; lists of ~150+ ordinary parts are refused
GLOB_MAX_STEPS = 600_000
GLOB_MAX_SECONDS = 3.0  # wall-clock backstop of the same budget (round-11 review X4)
ARCHIVE_COST_REASON = (ARCHIVE_REASON + "; this glob is too costly to judge against the transcript "
                       "archive: narrow it, use fewer parts or split the search into several calls")


class _GlobBudget(Exception):
    """The archive judgement of one tool call ran out of steps (the caller refuses)."""


class _Steps:
    """The step budget of one tool call, with a wall-clock backstop: past GLOB_MAX_SECONDS from
    its creation it runs out too, so work the steps miss cannot outrun the hook's timeout; on a
    slow machine that refuses more, the safe side (round-11 review X4)."""

    def __init__(self, n: int = GLOB_MAX_STEPS, seconds: float = GLOB_MAX_SECONDS):
        self.left = n
        self.deadline = time.monotonic() + seconds
        self.calls = 0

    def take(self, n: int = 1) -> None:
        self.left -= n
        self.calls += 1
        if self.left < 0 or ((n > 1000 or not self.calls % 256) and time.monotonic() > self.deadline):
            raise _GlobBudget()


class _Cls:
    """A glob class matched without a regex (round-11 review X4: compiling a wide Unicode class
    with re.IGNORECASE was work no step counted): single code points and (lo, hi) ranges,
    compared by code point; a character fits when it or its one-character lower, upper or
    casefold form is in the class; each test charges 1 + the number of items."""

    def __init__(self, raw: str, neg: bool):
        self.neg, self.singles, self.ranges = neg, set(), []
        k = 0
        while k < len(raw):
            if k + 2 < len(raw) and raw[k + 1] == "-":
                lo, hi = raw[k], raw[k + 2]
                if ord(lo) > ord(hi):
                    raise ValueError("reversed class range")
                self.ranges.append((ord(lo), ord(hi)))
                k += 3
            else:
                self.singles.add(raw[k])
                k += 1
        self.cost = 1 + len(self.ranges)

    def fits(self, ch: str, steps: "_Steps") -> bool:
        # each case form is judged on its own and any form that fits counts, for a negated class
        # too: `[^R]` matches `r` in ripgrep's case-sensitive globs (round-13 review H1; "no form
        # in the body" let `.brain/[!R]untime.nosync` past)
        steps.take(self.cost)
        forms = {ch} | {f for f in (ch.lower(), ch.upper(), ch.casefold()) if len(f) == 1}
        return any((f in self.singles or any(lo <= ord(f) <= hi for lo, hi in self.ranges)) != self.neg
                   for f in forms)


def archive_file_name(name: str) -> bool:
    """Whether a (casefolded) file name has the shape of a file the archive writes."""
    return name.endswith(ARCHIVE_FILE_SUFFIXES)


def _suffix_state(suf: str, ch: str) -> str:
    """The longest end of suf + ch that begins an archive file suffix."""
    s = suf + ch
    while s and not any(t.startswith(s) for t in ARCHIVE_FILE_SUFFIXES):
        s = s[1:]
    return s


class _GlobNFA:
    """A parsed glob as a small automaton (round-8 U4), so the guard can ask whether what is left
    of the glob, once it has matched a path down to the archive, can still match some path below
    it: any directories at any depth, ending in a file named like the archive's files (or in the
    folder itself). Polynomial: (glob states × suffix states), each wildcard edge tried over a
    few representative characters."""

    def __init__(self, alts: list, text: str, steps: "_Steps"):
        self.eps, self.edges = [[]], [[]]
        self.steps = steps
        self.final = self._new()
        self.members = set()
        for alt in alts:
            a = self._new()
            self.eps[0].append(a)
            self.eps[self._build(alt, a)].append(self.final)
        # characters that behave differently for some edge or for the suffix automaton; any
        # other character behaves like one of the three outsiders. A positive class adds its
        # members and range ends; a negated class is not judged on samples at all (round-9 V1)
        self.alphabet = sorted(set(text) | set(text.casefold()) | self.members | set("/." + "".join(ARCHIVE_FILE_SUFFIXES))
                               | {"\x01", "☃", "\U0010fffd"})
        self._closure = {}

    def _new(self) -> int:
        self.steps.take()
        self.eps.append([])
        self.edges.append([])
        return len(self.eps) - 1

    def _build(self, seq: list, cur: int) -> int:
        for node in seq:
            kind = node[0]
            if kind in ("lit", "any", "cls"):
                if kind == "cls" and not node[2]:
                    self.members |= node[3]
                s = self._new()
                self.edges[cur].append((node, s))
                cur = s
            elif kind == "star":
                s = self._new()
                self.eps[cur].append(s)
                self.edges[s].append((("any",), s))
                cur = s
            elif kind == "dstar":
                loop, end = self._new(), self._new()
                self.eps[cur] += [end, loop]
                self.edges[loop] += [(("any",), loop), (("lit", "/"), end)]
                cur = end
            else:
                end = self._new()
                for alt in node[1]:
                    a = self._new()
                    self.eps[cur].append(a)
                    self.eps[self._build(alt, a)].append(end)
                cur = end
        return cur

    def closure(self, states) -> frozenset:
        key = frozenset(states)
        if key not in self._closure:
            seen, todo = set(key), list(key)
            while todo:
                x = todo.pop()
                self.steps.take(1 + len(self.eps[x]))
                for t in self.eps[x]:
                    if t not in seen:
                        seen.add(t)
                        todo.append(t)
            self._closure[key] = frozenset(seen)
        return self._closure[key]

    def _fits(self, node, ch: str) -> bool:
        return node[0] == "any" or (node[0] == "lit" and node[1] == ch) \
            or (node[0] == "cls" and node[1].fits(ch, self.steps))

    def run(self, states, text: str) -> frozenset:
        for ch in text:
            self.steps.take(len(states) + 1)
            states = self.closure({t for s in states for node, t in self.edges[s] if self._fits(node, ch)})
            self.steps.take(len(states))
            if not states:
                break
        return states

    def accepts_some(self, states, basename: bool) -> bool:
        """Whether, from states, the glob can match some name below: basename, one file name
        shaped like an archive file; else any path of folders ending in such a file, or nothing,
        or a folder ending in `/`."""
        start = (False, "")
        seen = {(s, start) for s in states}
        todo = list(seen)
        while todo:
            s, (nonempty, suf) = todo.pop()
            if s == self.final and (suf in ARCHIVE_FILE_SUFFIXES or (not basename and not nonempty)):
                return True
            for node, t in self.edges[s]:
                # a negated class counts as `?` (any character but `/`, unless it matches `/`):
                # it may leave out every sample and still match ordinary characters (round-9 V1)
                neg = node[0] == "cls" and node[2]
                for ch in ([node[1]] if node[0] == "lit" else self.alphabet):
                    self.steps.take()  # a class test charges its own cost (round-11 X4)
                    if not (neg and ch != "/") and not self._fits(node, ch):
                        continue
                    if ch == "/":
                        if basename or not nonempty:
                            continue
                        lstate = (False, "")
                    else:
                        lstate = (True, _suffix_state(suf, ch))
                    reach = self.closure({t})
                    self.steps.take(len(reach))  # every expansion is work (round-10 W3)
                    for u in reach:
                        if (u, lstate) not in seen:
                            seen.add((u, lstate))
                            todo.append((u, lstate))
        return False


def _split_globs(glob: str) -> list:
    """A glob list split on any Unicode whitespace, U+FEFF (JavaScript's \\s has it) and commas
    outside braces (round-7 review T7, round-8 U5); linear in the glob's length (U6)."""
    parts, cur, depth, esc = [], [], 0, False
    for ch in glob:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            cur.append(ch)
            esc = True
        elif ch.isspace() or ch == "﻿" or (ch == "," and depth == 0):
            parts.append("".join(cur))
            cur = []
        else:
            depth = depth + 1 if ch == "{" else max(depth - 1, 0) if ch == "}" else depth
            cur.append(ch)
    parts.append("".join(cur))
    return [p for p in parts if p]


# Port of the Grep tool's glob split, pinned to Claude Code 2.1.337 (function Ufs in the shipped
# binary, read 2026-12-09); re-check it when Claude Code changes (round-13 review H2, L3).
_JS_SPACE = re.compile("[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")
_TOOL_TOKENS = (re.compile(r"\\.|\[[!^]?\]?[^\]]*\]|[{},]"),     # macOS and Linux
                re.compile(r"\\,|\[[!^]?\]?[^\]]*\]|[{},]"))     # Windows


def _tool_split(glob: str) -> list:
    """The glob list as the Grep tool splits it: on JavaScript whitespace; a piece without both
    `{` and `}` on every comma (classes and backslashes do not protect one); a piece with both on
    the commas outside braces, `\\x` and `[...]` read as single tokens. Both platform variants
    are returned; the guard judges them and its own split, so no split can hide a part."""
    out = []
    for piece in _JS_SPACE.split(glob):
        if not ("{" in piece and "}" in piece):
            out += piece.split(",")
            continue
        for tokens in _TOOL_TOKENS:
            depth = start = 0
            for m in tokens.finditer(piece):
                tok = m.group()
                if tok == "{":
                    depth += 1
                elif tok == "}":
                    depth = max(0, depth - 1)
                elif tok == "," and depth == 0:
                    out.append(piece[start:m.start()])
                    start = m.end()
            out.append(piece[start:])
    return list(dict.fromkeys(p for p in out if p))


def _parse_glob(g: str, i: int = 0, depth: int = 0) -> tuple:
    """ripgrep's glob syntax parsed into a sequence of nodes (round-7 review T6, T8): `**/` may be
    empty, `*` and `?` may cross `/` (errs toward refusing), `[!…]` and `[^…]` negate, `\\x` is a
    literal x, `{a,b}` (nested) is an alternation, so no expansion cap can be outrun. Returns
    (alternatives, next index); raises ValueError on a glob ripgrep would reject or that is too
    large to judge (the caller fails closed)."""
    alts, seq = [], []
    while i < len(g):
        ch = g[i]
        if ch == "\\":
            if i + 1 == len(g):
                raise ValueError("trailing backslash")
            seq.extend(("lit", c) for c in g[i + 1].casefold())  # case folded here, not before (round-12 Y1)
            i += 2
            continue
        if g.startswith("**/", i):
            seq.append(("dstar",))
            i += 3
            continue
        if ch == "*":
            while i < len(g) and g[i] == "*":
                i += 1
            seq.append(("star",))
            continue
        if ch == "?":
            seq.append(("any",))
        elif ch == "[":
            j = i + 1
            neg = j < len(g) and g[j] in "!^"
            j += neg
            body = ""
            if j < len(g) and g[j] == "]":
                body, j = "\\]", j + 1
            while j < len(g) and g[j] != "]":
                body += "\\" + g[j] if g[j] in "\\^[" else g[j]
                j += 1
            if j >= len(g) or not body:
                raise ValueError("unclosed class")
            raw = g[i + 1 + neg:j]  # members and range ends, both cases (round-9 V1)
            seq.append(("cls", _Cls(raw, bool(neg)),
                        bool(neg), frozenset(raw) | frozenset(raw.upper()) | frozenset(raw.lower())))
            i = j
        elif ch == "{":
            if depth >= GLOB_MAX_DEPTH:
                raise ValueError("braces nested too deep")
            inner, i = _parse_glob(g, i + 1, depth + 1)
            if i >= len(g) or g[i] != "}":
                raise ValueError("unclosed brace")
            seq.append(("alt", inner))
        elif ch == "}":
            if not depth:
                raise ValueError("unopened brace")
            return alts + [seq], i
        elif ch == "," and depth:
            alts, seq = alts + [seq], []
        else:
            seq.extend(("lit", c) for c in ch.casefold())
        i += 1
    if depth:
        raise ValueError("unclosed brace")
    return alts + [seq], i


def _has_sep(alts: list) -> bool:
    """Whether some alternative of a parsed glob holds a `/` outside a class (a literal or `**/`)."""
    return any(node[0] == "dstar" or (node[0] == "lit" and node[1] == "/")
               or (node[0] == "alt" and _has_sep(node[1])) for seq in alts for node in seq)


def _glob_ends(seq: list, s: str, starts: set, steps: "_Steps") -> set:
    """Every position of s where seq can end, from any of starts: one pass per node, so the cost
    stays polynomial whatever the glob (a backtracking regex took minutes on `*{s,,/}*…`)."""
    n, pos = len(s), set(starts)
    for node in seq:
        if not pos:
            break
        steps.take(len(pos) + (n if node[0] in ("star", "dstar") else 0))
        kind = node[0]
        if kind == "lit":
            pos = {p + 1 for p in pos if p < n and s[p] == node[1]}
        elif kind == "any":
            pos = {p + 1 for p in pos if p < n}
        elif kind == "star":
            pos = set(range(min(pos), n + 1))
        elif kind == "dstar":
            pos = pos | {q + 1 for q in range(min(pos), n) if s[q] == "/"}
        elif kind == "cls":
            pos = {p + 1 for p in pos if p < n and node[1].fits(s[p], steps)}
        else:
            steps.take(len(node[1]) * (len(pos) + 1))  # empty alternatives too (round-10 W3)
            pos = set().union(*(_glob_ends(alt, s, pos, steps) for alt in node[1]))
    return pos


def glob_reaches_archive(glob: str, arch_rel: str, steps: "_Steps | None" = None) -> bool:
    """Whether a Grep glob or Glob pattern (a list too), read from the search root, can match the
    transcript archive (arch_rel: its path from the search root, casefolded), its runtime folder,
    a file in it or in a subfolder, or any tail of these paths (a glob without a slash matches a
    name at any depth); a folder glob reaches what is in it. Case-insensitive. A part that starts
    with `!` only excludes, so it never reaches; a glob that cannot be judged reaches (fails
    closed). The round-5 name test stays as a floor the matcher cannot lower (round-7 review T6).
    steps: the work budget of the whole tool call, shared by every glob it carries; raises
    _GlobBudget when it runs out (round-9 review V2)."""
    steps = steps if steps is not None else _Steps()
    steps.take(len(glob) + 1)  # casefold, floor test and split are linear in it (round-11 X4)
    g = glob.casefold()
    if "runtime.nosync" in g.replace("\\", "") or "transcripts" in g.replace("\\", ""):
        return True
    parent = arch_rel.rsplit("/", 1)[0] if "/" in arch_rel else arch_rel
    targets = (parent, arch_rel, arch_rel + "/x.jsonl", arch_rel + "/a/x.jsonl")
    cands = {"/".join(t.split("/")[i:]) for t in targets for i in range(len(t.split("/")))}
    # parsed from the original text: casefolding first shrank `[Z-z]` to `[z-z]` (round-12 Y1);
    # literals are folded by the parser, classes fold each candidate character
    parts = list(dict.fromkeys(_split_globs(glob) + _tool_split(glob)))  # both splits (round-13 H2)
    if len(parts) > GLOB_MAX_PARTS:
        return True
    tails = sorted({"/".join(arch_rel.split("/")[i:]) for i in range(len(arch_rel.split("/")))})
    for part in parts:
        if part.startswith("!"):
            continue
        part = part.lstrip("/").removeprefix("./")
        if (len(part) > GLOB_MAX_LEN or len(re.findall(r"\*+|\?|\[", part)) > GLOB_MAX_WILD
                or part.count("{") > GLOB_MAX_GROUPS):
            return True
        try:
            alts, _ = _parse_glob(part)
        except (ValueError, re.error):
            return True
        for c in cands:
            ends = set().union(*(_glob_ends(seq, c, {0}, steps) for seq in alts))
            if len(c) in ends or any(e < len(c) and c[e] == "/" for e in ends):
                return True
        nfa = _GlobNFA(alts, part, steps)
        # a basename glob matches a file name at any depth (round-8 U4); a `/` only inside a class
        # may not count as a separator, so such a glob is judged both ways (round-9 V1)
        if not _has_sep(alts) and nfa.accepts_some(nfa.closure({0}), basename=True):
            return True
        if "/" not in part:
            continue
        for tail in tails:  # anything at any depth under the archive (round-8 U4)
            states = nfa.run(nfa.closure({0}), tail + "/")
            if states and nfa.accepts_some(states, basename=False):
                return True
    return False

VERSION = "0.5.0"
BAD_ARG = re.compile(r"[;&|<>`$\\\n\r]")
# macOS temp roots resolve under /private; Linux uses /tmp, plus whatever TMPDIR points to
# (2026-11-02: a Linux workstation install failed the golden-runner scratch tests).
TEMP_ROOTS = tuple({Path("/private/tmp"), Path("/private/var/folders"), Path("/tmp").resolve(),
                    Path(tempfile.gettempdir()).resolve()})
GOLDEN_PARTS = (".brain", "evals", "golden")
RESEARCH_SUBCOMMANDS = {"scrape", "search"}
READ_ONLY_COMMANDS = {"grep", "find", "ls"}
FIND_WRITE_ACTIONS = re.compile(r"^-(exec|execdir|ok|okdir|delete|fprint0?|fprintf|fls)$")
GOLDEN_DENIED_SCRIPTS = {"brain_push", "research_fetch"}
GIT_READ_SUBCOMMANDS = {"status", "diff", "log", "show", "rev-parse", "ls-files", "blame"}
GIT_DENIED_OPTION = re.compile(r"^(-c|-C|--output|--ext-diff|--textconv|--exec|--git-dir|--work-tree)(=|$)")
CODEX_BOX_REL = Path(".claude/hooks/tools/codex_box.py")
PRIVATE_PREFIXES = ("journal/", "memory/", "raw/", "wiki/", "audits/", "reports/", ".handoffs.nosync/")
CODE_SUFFIXES = {".py", ".mjs", ".cjs", ".js", ".jsx", ".ts", ".tsx", ".sh", ".zsh", ".json",
                 ".toml", ".yml", ".yaml", ".css", ".html", ".sql", ".r", ".ipynb", ".swift",
                 ".go", ".rs", ".java", ".kt", ".c", ".h", ".cpp", ".m"}
CODE_MD_PREFIXES = (".claude/", ".brain/evals/", ".brain/mods/")

POLICIES = {
    "researcher": {"tools": {"Read", "Grep", "Glob", "Bash", "WebFetch", "WebSearch"},
                   "bash": "research", "reads": "repo"},
    "source-verifier": {"tools": {"Read", "Grep", "Glob", "Bash", "WebFetch"},
                        "bash": "research", "reads": "repo"},
    "golden-runner": {"tools": {"Read", "Grep", "Glob", "Bash"},
                      "bash": "scratch-skill", "reads": "blind"},
    "code-reviewer": {"tools": {"Read", "Grep", "Glob", "Bash"},
                      "bash": "review", "reads": "repo"},
    "mutation-tester": {"tools": {"Read", "Grep", "Glob", "Bash", "Write", "Edit"},
                        "bash": "mutate", "reads": "repo", "writes": "temp"},
    "test-author": {"tools": {"Read", "Grep", "Glob", "Write", "Edit"},
                    "reads": "committed", "writes": "temp"},
    # grades a blinded copy of golden runs (evals-observability R9): the copy in a temp folder only,
    # never the brain (the run key, the golden files, the lead's notes)
    "golden-grader": {"tools": {"Read"}, "reads": "temp"},
}
# A brain's own agent with no guard of its own, to which the Pangea migration added Write and Edit for its
# agent memory (0.3.60): `agent-guard.py <agent> --memory-only` keeps those writes in its memory directory and
# leaves every other tool as it was before the migration.
MEMORY_ONLY = "--memory-only"
WRITING_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash"}
MUTATE_REL = Path(".claude/skills/brain-lint/scripts/mutate.py")
LOCK_REL = Path(".claude/skills/brain-lint/scripts/acceptance_lock.py")
TASK_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ALWAYS_ALLOWED = {"ToolSearch", "SubagentHandback"}


def deny(agent: str, reason: str) -> int:
    emit({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"[brain:agent-guard:{agent}] {reason}",
    }})
    return 0


def resolve(fp: str, root: Path, cwd: str | None) -> Path:
    p = Path(os.path.expanduser(fp))  # an unknown ~user stays as written (rb-176)
    if not p.is_absolute():
        p = Path(cwd or str(root)) / p
    return p.resolve()


def in_temp(p: Path) -> bool:
    return any(p.is_relative_to(t) for t in TEMP_ROOTS)


def golden_near(p: Path) -> bool:
    """True if p is inside a golden folder or is a folder that contains one. Parts compare case
    folded: macOS disks ignore case, so `.BRAIN/EVALS/GOLDEN` is the golden folder (round-13 Y6)."""
    parts = tuple(x.casefold() for x in p.parts)
    for i in range(len(parts) - 2):
        if parts[i:i + 3] == GOLDEN_PARTS:
            return True
    if not p.is_dir():
        return False
    if p.joinpath(*GOLDEN_PARTS).exists():
        return True
    if parts[-1:] == (".brain",) and p.joinpath("evals", "golden").exists():
        return True
    return parts[-2:] == (".brain", "evals") and (p / "golden").exists()


GOLDEN_WALK_MAX = 20_000  # folders walked under a blind search root before refusing (round-13 Y6)
# wall-clock limit of the same walk, well under the golden-runner's 15 s hook timeout: a hook that
# times out is a non-blocking error and the call would go ahead (round-13 review L1)
GOLDEN_WALK_SECONDS = 3.0


def golden_under(p: Path) -> bool:
    """True if a golden folder lies anywhere under the search root p (any case), or if p holds
    more than GOLDEN_WALK_MAX folders or takes longer than GOLDEN_WALK_SECONDS to walk, so it
    cannot be cleared (fails closed). A search rooted above a scratch install reaches its golden
    files whatever its glob (round-13 review Y6)."""
    if not p.is_dir():
        return False
    seen, deadline = 0, time.monotonic() + GOLDEN_WALK_SECONDS
    for dirpath, dirnames, _ in os.walk(p):
        seen += 1
        if seen > GOLDEN_WALK_MAX or time.monotonic() >= deadline:
            return True
        here = tuple(x.casefold() for x in Path(dirpath).parts[-2:])
        if any(d.casefold() == "golden" for d in dirnames) and here[-2:] == (".brain", "evals"):
            return True
    return False


def split_python(cmd: str) -> tuple[str, str] | None:
    """`python3 [-B] <script> <args>` -> (script, args), or None."""
    m = re.match(r'^python3(?: -B)? (?P<q>"?)(?P<script>[^"\s][^"]*?\.py)(?P=q)(?P<args>(?:[ \t].*)?)$',
                 cmd.strip(), re.S)
    if not m:
        return None
    return m.group("script"), m.group("args")


def check_read_only(cmd: str) -> str | None:
    """`grep|find|ls <args>` with no metacharacters, find actions or secret-named paths."""
    if BAD_ARG.search(cmd):
        return "no pipes, redirects, chaining, substitutions, $ or newlines (write paths out in full)"
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return "arguments cannot be parsed"
    if tokens[0] == "find" and any(FIND_WRITE_ACTIONS.match(t) for t in tokens[1:]):
        return "find may not run -exec, -ok, -delete, -fprint or -fls"
    if any(SECRET_FILE_RE.search(t) for t in tokens[1:]):
        return "secret-named files are never read"
    if any(TRANSCRIPTS in t for t in tokens[1:]):
        return ARCHIVE_REASON
    return None


def is_code_path(rel: str) -> bool:
    if rel.startswith(PRIVATE_PREFIXES) or "/../" in f"/{rel}":
        return False
    suffix = Path(rel).suffix.lower()
    if suffix in CODE_SUFFIXES:
        return True
    return suffix == ".md" and rel.startswith(CODE_MD_PREFIXES)


BRIEF_RE = re.compile(r"^projects/[A-Za-z0-9._-]+/decisions/[A-Za-z0-9._-]+\.md$")
BRIEF_MAX_BYTES = 16000


def read_brief(root: Path, rel: str) -> tuple[bytes | None, str | None]:
    """A decision brief Codex may attack (plan item 39): one regular file under
    projects/<id>/decisions/, no symlink anywhere on the path, small, no secret. Read once:
    the caller sends exactly the bytes checked here. Returns (bytes, None) or (None, why)."""
    import os
    import stat
    parts = rel.split("/")
    if not BRIEF_RE.match(rel) or ".." in parts or "." in parts:
        return None, "the brief must be projects/<id>/decisions/<name>.md"
    # Open each part relative to the folder opened before it, never following a symlink: a
    # folder swapped for a link after a check cannot redirect the read; O_NONBLOCK keeps a
    # FIFO from hanging the hook (code-reviewer, 2026-11-26).
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            try:
                st = os.stat(part, dir_fd=fd, follow_symlinks=False)
            except OSError:
                return None, "the brief is missing"
            if stat.S_ISLNK(st.st_mode):
                return None, f"symlink on the brief's path: {'/'.join(parts[:i + 1])}"
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | (0 if last else os.O_DIRECTORY)
            try:
                nfd = os.open(part, flags, dir_fd=fd)
            except OSError:
                return None, f"the brief's path cannot be opened safely at {'/'.join(parts[:i + 1])}"
            os.close(fd)
            fd = nfd
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return None, "the brief is not a regular file"
        data = fh.read(BRIEF_MAX_BYTES + 1)
    if len(data) > BRIEF_MAX_BYTES:
        return None, f"the brief is over {BRIEF_MAX_BYTES} bytes"
    from secret_patterns import scan_secrets
    if scan_secrets(data.decode("utf-8", errors="replace")):
        return None, "the brief holds a possible secret"
    return data, None


def brief_problem(root: Path, rel: str) -> str | None:
    return read_brief(root, rel)[1]


def git_lines(args: list[str], cwd: str) -> list[str] | None:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return [p for p in r.stdout.split("\0") if p]


def review_paths(cwd: str, base: str | None) -> list[str] | None:
    """Repo-relative paths a Codex review would send, or None if git fails."""
    top = git_lines(["rev-parse", "--show-toplevel"], cwd)
    if not top:
        return None
    top = [top[0].rstrip("\n")]
    entries = git_lines(["status", "--porcelain=v1", "-z", "--untracked-files=all"], top[0])
    if entries is None:
        return None
    paths = [e[3:] if len(e) > 3 and e[2] == " " else e for e in entries]  # rename source = bare entry
    if base is not None:
        branch = git_lines(["diff", "--name-only", "-z", f"{base}...HEAD", "--"], top[0])
        if branch is None:
            return None
        paths += branch
    return paths


def check_git(tokens: list[str]) -> str | None:
    if len(tokens) < 2 or tokens[1] not in GIT_READ_SUBCOMMANDS:
        return f"git: only {', '.join(sorted(GIT_READ_SUBCOMMANDS))}"
    if any(GIT_DENIED_OPTION.match(t) for t in tokens[1:]):
        return "git: no -c, -C, --output, --ext-diff, --textconv, --exec, --git-dir, --work-tree"
    if any(SECRET_FILE_RE.search(t.rsplit(":", 1)[-1]) for t in tokens[2:]):  # also <rev>:<path>
        return "secret-named files are never read"
    return None


def check_codex(tokens: list[str], root: Path, cwd: str | None) -> str | None:
    """`python3 [-B] <root>/.claude/hooks/tools/codex_box.py review <scope> [--focus <text>]`."""
    rest = tokens[1:]
    if rest[:1] == ["-B"]:
        rest = rest[1:]
    if not rest:
        return "codex: missing script"
    try:
        sp = resolve(rest[0], root, cwd)
    except OSError:
        return "codex: script path cannot be resolved"
    if sp != (root / CODEX_BOX_REL).resolve():
        return f"python3 runs only this brain's {CODEX_BOX_REL.as_posix()} (Codex in the isolated box)"
    rest = rest[1:]
    if rest[:1] == ["attack"]:
        if len(rest) != 3 or rest[1] != "--brief":
            return "codex: attack takes exactly --brief <projects/<id>/decisions/<name>.md>"
        problem = brief_problem(root, rest[2])
        return f"codex: {problem}" if problem else None
    if not rest or rest[0] != "review":
        return "codex: only codex_box.py review or attack"
    opts, i = {}, 1
    while i < len(rest):
        if rest[i] not in ("--scope", "--base", "--focus") or rest[i] in opts:
            return "codex: only --scope working-tree or --base <ref>, plus --focus <text>"
        if i + 1 >= len(rest) or rest[i + 1].startswith("-"):
            return f"codex: {rest[i]} needs a value"
        opts[rest[i]] = rest[i + 1]
        i += 2
    if ("--scope" in opts) == ("--base" in opts):
        return "codex: give exactly one of --scope working-tree or --base <ref>"
    if opts.get("--scope", "working-tree") != "working-tree":
        return "codex: --scope takes only working-tree"
    base = opts.get("--base")
    paths = review_paths(cwd or str(root), base)
    if paths is None:
        return "codex: cannot list the paths the review would send (git failed)"
    if not paths:
        return "codex: nothing to review"
    private = [p for p in paths if not is_code_path(p)]
    if private:
        shown = ", ".join(private[:5]) + (" ..." if len(private) > 5 else "")
        return f"codex: the review would send non-code or private paths to OpenAI: {shown}"
    return None


def check_review(cmd: str, root: Path, cwd: str | None) -> str | None:
    if BAD_ARG.search(cmd):
        return "no pipes, redirects, chaining, substitutions, $ or newlines (write paths out in full)"
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return "arguments cannot be parsed"
    if not tokens:
        return "missing command"
    if tokens[0] in READ_ONLY_COMMANDS:
        return check_read_only(cmd)
    if tokens[0] == "git":
        return check_git(tokens)
    if tokens[0] == "python3":
        rest = tokens[2:] if tokens[1:2] == ["-B"] else tokens[1:]
        try:
            lock = bool(rest) and resolve(rest[0], root, cwd) == (root / LOCK_REL).resolve()
        except OSError:
            lock = False
        if lock:
            ok = rest[1:2] == ["verify"] and (len(rest) == 2 or (
                len(rest) == 4 and rest[2] == "--task" and TASK_RE.match(rest[3])))
            return None if ok else "acceptance_lock.py: only verify [--task <id>]"
        return check_codex(tokens, root, cwd)
    if tokens[0] == "node":
        return "codex: the plugin companion is denied; use codex_box.py review (isolated box)"
    return "Bash runs one grep/find/ls, one read-only git command, or one Codex review"


def check_mutate(cmd: str, root: Path, cwd: str | None) -> str | None:
    """One grep/find/ls, one read-only git command, or this brain's mutate.py (migration 0062)."""
    if BAD_ARG.search(cmd):
        return "no pipes, redirects, chaining, substitutions, $ or newlines (write paths out in full)"
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return "arguments cannot be parsed"
    if not tokens:
        return "missing command"
    if tokens[0] in READ_ONLY_COMMANDS:
        return check_read_only(cmd)
    if tokens[0] == "git":
        return check_git(tokens)
    rest = tokens[1:]
    if tokens[0] == "python3" and rest[:1] == ["-B"]:
        rest = rest[1:]
    if tokens[0] != "python3" or not rest:
        return "Bash runs one grep/find/ls, one read-only git command, or mutate.py"
    try:
        sp = resolve(rest[0], root, cwd)
    except OSError:
        return "script path cannot be resolved"
    if sp != (root / MUTATE_REL).resolve():
        return f"python3 runs only this brain's {MUTATE_REL.as_posix()}"
    if any(SECRET_FILE_RE.search(t) for t in rest[1:]):
        return "secret-named files are never read"
    return None


def check_write(ti: dict, root: Path, cwd: str | None) -> str | None:
    """mutation-tester: Write/Edit only inside a temp folder (its test overlay), never secrets."""
    fp = ti.get("file_path")
    if not isinstance(fp, str) or not fp:
        return "missing file_path"
    try:
        p = resolve(fp, root, cwd)
    except OSError:
        return "path cannot be resolved"
    if SECRET_FILE_RE.search(p.as_posix()):
        return "secret-named files are never written"
    if not in_temp(p):
        return "writes only inside a temp folder (the test overlay); the lead applies tests to the repository"
    return None


def check_bash(agent: str, kind: str, cmd: str, root: Path, cwd: str | None) -> str | None:
    first = cmd.strip().split(maxsplit=1)[:1]
    if kind == "review":
        return check_review(cmd.strip(), root, cwd)
    if kind == "mutate":
        return check_mutate(cmd.strip(), root, cwd)
    if kind == "research" and first and first[0] in READ_ONLY_COMMANDS:
        return check_read_only(cmd.strip())
    parsed = split_python(cmd)
    if parsed is None:
        return "Bash runs one `python3 <script>.py ...` command only"
    script, args = parsed
    if BAD_ARG.search(script) or BAD_ARG.search(args):
        return "no pipes, redirects, chaining, substitutions, $ or newlines (write paths out in full)"
    try:
        tokens = shlex.split(args)
    except ValueError:
        return "arguments cannot be parsed"
    try:
        sp = resolve(script, root, cwd)
    except OSError:
        return "script path cannot be resolved"
    if kind == "research":
        allowed = (root / ".claude/skills/deep-study/scripts/research_fetch.py").resolve()
        if sp != allowed:
            return "Bash runs only .claude/skills/deep-study/scripts/research_fetch.py"
        if tokens[:1] and tokens[0] not in RESEARCH_SUBCOMMANDS:
            return "research_fetch.py: only the scrape and search subcommands"
        if not tokens:
            return "research_fetch.py needs scrape or search"
        return None
    # scratch-skill
    if not in_temp(sp):
        return "Bash runs only skill scripts of a scratch install under the temp folder"
    parts = sp.parts
    if len(parts) < 5 or parts[-5:-3] != (".claude", "skills") or parts[-2] != "scripts":
        return "Bash runs only <root>/.claude/skills/<skill>/scripts/<name>.py"
    if sp.stem in GOLDEN_DENIED_SCRIPTS:
        return f"{sp.name} is not available to the golden-runner (push or network)"
    if any("golden" in t for t in tokens):
        return "arguments may not name golden files"
    return None


GOLDEN_WORD = re.compile("".join(f"[{c}?]" for c in "golden"))


def pattern_ok(pat, blind: bool) -> bool:
    """A Grep glob or Glob pattern may not climb (`..`), start at `/` or `~`, nor (blind agents)
    name golden; judged on the text and on the text without escapes, braces, commas and class
    brackets, with `?` standing for any letter of `golden` (round-13 review L2)."""
    if pat is None:
        return True
    if not isinstance(pat, str):
        return False
    bare = re.sub(r"[\\{}\[\],]", "", pat)
    if pat.startswith(("/", "~")) or bare.startswith(("/", "~")) or ".." in pat.split("/") or ".." in bare:
        return False
    if blind and ("golden" in pat.casefold() or GOLDEN_WORD.search(bare.casefold())):
        return False
    # each brace alternative, classes and escaped syntax read as one wildcard character: no
    # alternative may climb, start at / or ~, or (blind) have a folder or file name that can
    # spell `golden` (round-13 re-review: ranges, negation, `*` and braces spelled it)
    try:
        alts = _pattern_alternatives(pat)
    except ValueError:
        # too many alternatives or malformed: refused for a blind agent or when `~` is in it;
        # otherwise the text checks above (`..` and `/` seen through braces) have judged it
        return not (blind or "~" in pat)
    for alt in alts:
        if alt.startswith(("/", "~")) or ".." in alt.split("/"):
            return False
        if blind and any(_may_spell_golden(seg) for seg in alt.split("/")):
            return False
    return True


PATTERN_MAX_ALTERNATIVES = 256
_PAT_TOKEN = re.compile(r"\\.|\[[!^]?\]?[^\]]*\]|.", re.S)


def _pattern_alternatives(pat: str) -> list:
    """The brace alternatives of a pattern, casefolded, with each class and each escaped
    `{ } , * ? [` turned into `?` (one character, any) and other escapes into their character;
    ValueError past PATTERN_MAX_ALTERNATIVES or on an unclosed brace."""
    toks = []
    for t in _PAT_TOKEN.findall(pat.casefold()):
        if t.startswith("[") and len(t) > 1:
            toks.append("?")
        elif t.startswith("\\") and len(t) == 2:
            toks.append("?" if t[1] in "{},*?[" else t[1])
        else:
            toks.append(t)

    def expand(i: int, depth: int) -> tuple:
        alts, cur = [], [""]
        while i < len(toks):
            t = toks[i]
            if t == "{":
                inner, i = expand(i + 1, depth + 1)
                cur = [c + x for c in cur for x in inner]
            elif t == "}" and depth:
                return alts + cur, i + 1
            elif t == "," and depth:
                alts, cur = alts + cur, [""]
                i += 1
            else:
                cur = [c + t for c in cur]
                i += 1
            if len(alts) + len(cur) > PATTERN_MAX_ALTERNATIVES:
                raise ValueError("too many alternatives")
        if depth:
            raise ValueError("unclosed brace")
        return alts + cur, i

    return expand(0, 0)[0]


def _may_spell_golden(seg: str) -> bool:
    """Whether a name, with `?` as any one character and `*` as any run, can contain `golden`
    with at least one of its letters written in the name: wildcards alone (`*.md`) are left to
    the folder walk, any literal letter that can join them is refused."""
    if not any(c in "golden" for c in seg):
        return False
    word = "golden"  # six distinct letters: after a mismatch, progress restarts at 0 (or 1 on `g`)

    def step(k: int, ch: str) -> int:
        return 6 if k == 6 else k + 1 if ch == word[k] else 1 if ch == "g" else 0

    def any_char(state: tuple) -> set:
        k, used = state
        return {(6, used)} if k == 6 else {(k + 1, used), (0, False), (1, False)}

    states = {(0, False)}  # (progress in `word`, whether a written letter is part of it)
    for c in seg:
        if c == "?":
            states = {n for s in states for n in any_char(s)}
        elif c == "*":
            todo = list(states)
            while todo:
                for n in any_char(todo.pop()):
                    if n not in states:
                        states.add(n)
                        todo.append(n)
        else:
            nxt = set()
            for k, used in states:
                n = step(k, c)
                # a written letter that advances (or restarts at `g`) is part of the attempt
                nxt.add((6, used) if k == 6 else (n, n > 0))
            states = nxt
        if (6, True) in states:
            return True
    return False


def hidden_change(p: Path, root: Path) -> str | None:
    """test-author: no Read/Grep of uncommitted code, nor of a folder that holds some (rb-203)."""
    top = git_lines(["rev-parse", "--show-toplevel"], str(root))
    entries = review_paths(str(root), None)
    if not top or entries is None:
        return "cannot list uncommitted files (git failed); the change in progress stays hidden"
    # git paths are relative to the top level; macOS disks ignore case (code-reviewer 2026-12-03)
    top_s = Path(top[0].rstrip("\n")).resolve().as_posix().casefold()
    p_s = p.as_posix().casefold()
    # a folder above the repository holds the whole of it (security review 0.3.64, finding 5)
    above = p_s == "/" or top_s.startswith(p_s.rstrip("/") + "/")
    if p_s != top_s and not above and not p_s.startswith(top_s + "/"):
        return None  # outside the repository: its temp output folder, other temp copies
    rel = "." if p_s == top_s or above else p_s[len(top_s) + 1:]
    for e in entries:
        if not is_code_path(e):
            continue
        e = e.casefold()
        if rel == "." or e == rel or e.startswith(rel + "/"):
            return f"{e} is uncommitted code: the change in progress is hidden from the test author"
    return None


def check_path(agent: str, policy: dict, tool: str, ti: dict, root: Path, cwd: str | None) -> str | None:
    key = "file_path" if tool == "Read" else "path"
    fp = ti.get(key)
    blind = policy["reads"] == "blind"
    if policy["reads"] == "temp":
        if not isinstance(fp, str) or not fp:
            return f"give an explicit {key} inside the blinded copy"
        try:
            p = resolve(fp, root, cwd)
        except OSError:
            return "path cannot be resolved"
        if not in_temp(p) or p.is_relative_to(root.resolve()):
            return "golden-grader reads only the blinded copy in a temp folder, never the brain"
        return "secret-named files are never read" if SECRET_FILE_RE.search(p.as_posix()) else None
    if not isinstance(fp, str) or not fp:
        if not blind:
            fp = cwd or str(root)
        else:
            return f"give an explicit {key} inside the scratch install or the fixtures"
    try:
        p = resolve(fp, root, cwd)
    except OSError:
        return "path cannot be resolved"
    if SECRET_FILE_RE.search(p.as_posix()):
        return "secret-named files are never read"
    # macOS disks ignore case: `.BRAIN/runtime.nosync/Transcripts` is the archive too (round-5 review R12)
    arch_k = (root / TRANSCRIPTS).resolve().as_posix().casefold()
    p_k = p.as_posix().casefold()
    if p_k == arch_k or p_k.startswith(arch_k + "/"):
        return ARCHIVE_REASON
    if tool in ("Glob", "Grep") and p_k == arch_k.rsplit("/", 1)[0]:
        # rooted inside the ignored runtime folder, the ignore rule no longer hides the archive
        return ARCHIVE_REASON
    if tool in ("Glob", "Grep") and arch_k.startswith(p_k.rstrip("/") + "/"):
        # a search from above the archive skips it (gitignored) unless its glob can match it: by
        # name, wildcard, class, brace or case (round-6 review S4; ripgrep globs override ignores)
        aims = [ti.get("pattern")] if tool == "Glob" else []
        aims.append(ti.get("glob"))
        steps = _Steps()  # one budget for the whole call (round-9 review V2)
        try:
            if any(isinstance(a, str) and glob_reaches_archive(a, arch_k[len(p_k.rstrip("/")) + 1:], steps)
                   for a in aims):
                return ARCHIVE_REASON + ARCHIVE_GLOB_HINT
        except _GlobBudget:
            return ARCHIVE_COST_REASON
    if tool in ("Glob", "Grep"):
        if not pattern_ok(ti.get("pattern") if tool == "Glob" else None, blind) \
                or not pattern_ok(ti.get("glob"), blind):
            return "patterns may not contain '..', start with '/' or (golden-runner) name golden"
    if policy["reads"] == "committed" and tool != "Glob":
        return hidden_change(p, root)
    if not blind:
        return None
    golden = "golden files are closed to the golden-runner (blind run); the run stays valid only if you do not open them"
    if golden_near(p):
        return golden
    ok = (in_temp(p)
          or p.is_relative_to((root / ".brain/evals/fixtures").resolve())
          or p.is_relative_to((root / ".claude/skills").resolve()))
    if not ok:  # before the walk: a root such as / is refused at once, not walked (round-13 review L1)
        return "golden-runner reads only the scratch install, .brain/evals/fixtures/ and .claude/skills/"
    return golden if tool in ("Glob", "Grep") and golden_under(p) else None


def main(argv: list[str]) -> int:
    """Fails closed (round-11 review X4): an uncaught exception would exit 1, a non-blocking hook
    error, and the call would go ahead; any exception while judging denies instead."""
    agent = argv[1] if len(argv) > 1 else "?"
    if _IMPORT_ERROR is not None:
        import json
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"[brain:agent-guard:{agent}] a guard helper failed to load "
                                        f"({type(_IMPORT_ERROR).__name__}); refused"}}))
        sys.stdout.flush()
        return 0
    try:
        return _judge(argv, agent)
    except Exception as exc:  # noqa: BLE001 - every failure of the judgement refuses
        return deny(agent, f"the guard failed while judging this call ({type(exc).__name__}); refused")


def _judge(argv: list[str], agent: str) -> int:
    policy = POLICIES.get(agent)
    if policy is None and argv[2:] == [MEMORY_ONLY] and agent not in ("", "?"):
        policy = {"memory_only": True}
    if policy is None:
        return deny(agent, "no guard policy for this agent")
    try:
        data = read_stdin_json()
    except BrainError as exc:
        return deny(agent, str(exc))
    tool = data.get("tool_name")
    ti = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    if tool in ALWAYS_ALLOWED:
        return 0
    try:
        root = find_root(data)
    except (BrainError, OSError) as exc:
        return deny(agent, f"brain root not found: {exc}")
    # agent memory first: the runtime adds Read/Write/Edit for it (migration 0041)
    handled, reason = agent_memory.guard_decision(data, root, agent)
    if handled:
        return deny(agent, reason) if reason else 0
    if policy.get("memory_only"):
        if tool in WRITING_TOOLS:
            return deny(agent, f"{tool!r} only in your own agent memory directory (the guard the migration gave you)")
        return 0
    if tool not in policy["tools"]:
        return deny(agent, f"tool {tool!r} is not in this agent's policy")
    if tool == "Bash":
        cmd = ti.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            return deny(agent, "missing command")
        reason = check_bash(agent, policy["bash"], cmd, root, cwd)
        return deny(agent, reason) if reason else 0
    if tool in ("Read", "Grep", "Glob"):
        reason = check_path(agent, policy, tool, ti, root, cwd)
        return deny(agent, reason) if reason else 0
    if tool in ("Write", "Edit"):
        if policy.get("writes") != "temp":
            return deny(agent, f"tool {tool!r} is not in this agent's policy")
        reason = check_write(ti, root, cwd)
        return deny(agent, reason) if reason else 0
    return 0  # WebFetch, WebSearch


if __name__ == "__main__":
    sys.exit(main(sys.argv))
