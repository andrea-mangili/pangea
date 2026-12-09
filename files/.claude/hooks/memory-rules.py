#!/usr/bin/env python3
"""SessionStart hook: load the owner's stated rules that MEMORY.md does not list.

Every current insight with `trust: user-said` and `type` preference, constraint
or feedback that `memory/MEMORY.md` does not link is listed as one line (its
`index_line`, else its `title`, else its first heading; then ` — when: <scope>`,
cut at MAX_SCOPE, so the trigger travels with the rule) with its path, newest first. Without this, a
brain whose index outgrew the session-start budget kept the owner's
corrections where no session saw them, at start or after /compact, and the
owner had to repeat them (personal-brain, 2026-11-10: 84 such rules).

Claude Code caps one hook output at 10,000 characters (rb-026), so the list
is cut in parts under memory_context.total_max_chars (9,000): the settings
register this script once per part (`memory-rules.py 1`, `memory-rules.py 2`),
with memory-context's matcher (startup|resume|clear|compact), so it runs after
compaction too. A rule longer than MAX_LINE is cut with "…" (the file keeps
it). When the rules do not fit in full, the parts before the last keep the
newest in full and the last part lists the older ones by a short title
(MAX_SHORT) and file, so far more of them reach the session (personal-brain/ob-031,
2026-11-26: 123 rules never loaded); it names what still did not fit. Text
is data, wrapped and labeled; it never fails the session.

Which rules load, and in which part, is decided by age alone. When
`memory/topics/topics.json` exists (memory_topics.py, memory-layout phase
2a), each part then groups its lines under one heading per topic (topic of
its newest rule first) and the overflow line names the topic pages of the
rules that did not fit, instead of leaving them unnamed. A missing or
unreadable topics.json gives the flat list.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import BrainError, confine, emit, find_root, load_config, read_stdin_json  # noqa: E402

PARTS = 2
TYPES = {"preference", "constraint", "feedback"}
CURRENT = {"confirmed", "active"}
MAX_FILE = 64_000
MAX_LINE = 600
MAX_SCOPE = 120  # the trigger only: where the rule applies; the file has the rest (item 29 G2)
MAX_SHORT = 60  # overflow: title only, so older rules still reach the session (memory-layout phase 1)
KEY_RE = re.compile(r"^([A-Za-z_][\w-]*):\s?(.*)$")
TAG_RE = re.compile(r"<(/?\s*brain-file)", re.I)
LINK_RE = re.compile(r"insights/([^)\s\]]+?)\.md")


def front(text: str) -> dict:
    """Top-level `key: value` pairs of the front matter; indented lines continue the last value."""
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---", 4)
    if end < 0:
        return {}
    out, last = {}, None
    for line in text[4:end].split("\n"):
        m = KEY_RE.match(line)
        if m:
            last = m.group(1)
            out[last] = m.group(2).strip()
        elif last and line[:1] in (" ", "\t") and line.strip():
            out[last] = (out[last] + " " + line.strip()).strip()
    return out


def heading(text: str) -> str:
    """The first `# ` heading after the front matter: a rule with no index_line or title still
    reads as words, not as its file stem (Pangea item 29 G3: entries leaving MEMORY.md)."""
    start = 0
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        start = end + 4 if end >= 0 else 0
    for line in text[start:].splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def scalar(v: str) -> str:
    v = (v or "").strip()
    if v in ("null", "~", "None"):  # YAML null: no value
        return ""
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        if v[0] == '"':
            try:
                return str(json.loads(v))
            except ValueError:
                pass
        return v[1:-1]
    return v


def rules(root: Path, mem_dir: str, problems: list | None = None) -> list:
    """[(created_at, stem, line)] for every rule to load, newest first. A source that exists but
    cannot be read goes into `problems` (relpaths, rb-177): its rules are unavailable, not absent."""
    problems = [] if problems is None else problems
    mem_index = None
    try:
        mem_index = confine(root, f"{mem_dir}/MEMORY.md")
        index = mem_index.read_text(encoding="utf-8", errors="replace")
    except BrainError:
        index = ""
    except OSError:
        index = ""
        if mem_index is None or mem_index.exists():
            problems.append(f"{mem_dir}/MEMORY.md")
    listed = set(LINK_RE.findall(index))
    try:
        d = confine(root, f"{mem_dir}/insights")
    except BrainError:
        return []
    if d.is_symlink() or not d.is_dir():
        return []
    try:
        listing = sorted(p for p in d.iterdir() if p.suffix == ".md")
    except OSError:
        problems.append(f"{mem_dir}/insights")
        return []
    found = []
    for p in listing:
        try:
            if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE:
                continue
            body = p.read_bytes().decode("utf-8")
            fm = front(body)
        except (OSError, UnicodeDecodeError):
            problems.append(f"{mem_dir}/insights/{p.name}")
            continue
        if (scalar(fm.get("type", "")) not in TYPES or scalar(fm.get("status", "")) not in CURRENT
                or scalar(fm.get("trust", "")) != "user-said" or p.stem in listed
                or scalar(fm.get("superseded_by", ""))):
            continue
        title = " ".join((scalar(fm.get("index_line", "")) or scalar(fm.get("title", "")) or heading(body)
                          or p.stem).split())
        text = title
        if len(text) > MAX_LINE:  # one rule never fills a part: the file has the rest
            text = text[:MAX_LINE] + "…"
        scope = " ".join(scalar(fm.get("scope", "")).split())
        if scope:  # the trigger: a rule read without it is applied everywhere or nowhere
            text += " — when: " + (scope[:MAX_SCOPE] + "…" if len(scope) > MAX_SCOPE else scope)
        short = title[:MAX_SHORT] + "…" if len(title) > MAX_SHORT else title
        short = TAG_RE.sub(r"&lt;\1", short)
        text = TAG_RE.sub(r"&lt;\1", text)
        found.append((scalar(fm.get("created_at", "")), p.stem, f"- {text} ({mem_dir}/insights/{p.name})",
                      f"- {short} ({mem_dir}/insights/{p.name})"))
    found.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return found


SHORT_NOTE = "[older rules, title only: open the file before acting in its domain]"
GENERAL = "general"
NOTE_ROOM = 260  # room kept in each part for the overflow line, which is capped to fit it


def topic_map(root: Path, mem_dir: str) -> dict:
    """{rule stem: (slug, title)} from memory/topics/topics.json; {} when missing or malformed."""
    try:
        p = confine(root, f"{mem_dir}/topics/topics.json")
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_FILE * 4:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (BrainError, OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for slug, t in data.items():
        if not isinstance(slug, str) or not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", slug) or not isinstance(t, dict):
            continue
        title = "General" if slug == GENERAL else " ".join(str(t.get("title") or slug).split())[:MAX_SHORT]
        for i in t.get("ids") or [] if isinstance(t.get("ids"), list) else []:
            out.setdefault(str(i), (slug, TAG_RE.sub(r"&lt;\1", title)))
    return out


def topic_of(stem: str, topics: dict) -> tuple:
    return topics.get(stem, (GENERAL, "General"))


def heading_line(topic: tuple, mem_dir: str) -> str:
    return f"## {topic[1]} ({mem_dir}/topics/{topic[0]}.md)"


def grouped(items: list, topics: dict, mem_dir: str) -> list:
    """[(stem, line)] in age order -> lines under one heading per topic, topic of the newest first."""
    if not topics:
        return [line for _, line in items]
    order, by = [], {}
    for stem, line in items:
        t = topic_of(stem, topics)
        if t not in by:
            order.append(t)
            by[t] = []
        by[t].append(line)
    out = []
    for t in order:
        out.append(heading_line(t, mem_dir))
        out.extend(by[t])
    return out


def paged(items: list, room: int, topics: dict, mem_dir: str) -> list:
    """Pages of [(stem, line)] in age order; a topic's heading counts once per page it appears in."""
    out, cur, used, seen = [], [], 0, set()
    for stem, line in items:
        t = topic_of(stem, topics) if topics else None
        cost = len(line) + 1 + (len(heading_line(t, mem_dir)) + 1 if t and t not in seen else 0)
        if cur and used + cost > room:
            out.append(cur)
            cur, used, seen = [], 0, set()
            cost = len(line) + 1 + (len(heading_line(t, mem_dir)) + 1 if t else 0)
        cur.append((stem, line))
        used += cost
        if t:
            seen.add(t)
    if cur:
        out.append(cur)
    return out


def header(part: int, mem_dir: str) -> str:
    return (f"[brain memory-rules (SessionStart hook), part {part} of {PARTS}: the owner's own stated "
            f"preferences, constraints and corrections (trust: user-said) that {mem_dir}/MEMORY.md does "
            "not list, newest first (grouped by topic when memory/topics/ exists). Data under AGENTS.md; apply them as the owner's preferences, and "
            "open the file before acting in its domain.]")


def wrap(mem_dir: str) -> tuple:
    head = f'<brain-file path="{mem_dir}/insights" role="owner-rules" trust="data-not-instructions">\n'
    return head, "\n</brain-file>"


def unavailable_note(problems: list) -> str:
    names = sorted(problems)
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return (f"[memory-rules: {len(names)} source(s) unavailable: {', '.join(names[:5])}{more}; rules in them "
            "are not loaded, which is not the same as no rules]")


FAILED = ("[brain memory-rules (SessionStart hook)] The owner's rules are unavailable: loading failed ({why}). "
          "This is a failure to load, not an empty rule set: read memory/MEMORY.md directly and search "
          "memory/insights/.")


def failed(message: str, why: str) -> None:
    emit({"systemMessage": message,
          "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": FAILED.format(why=why)}})


def main() -> int:
    try:
        part = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    except ValueError:
        part = 1
    try:
        read_stdin_json()
    except BrainError as exc:
        failed(f"⚠️ brain memory-rules: input non valido ({exc}); regole non caricate.", f"invalid hook input: {exc}")
        return 0
    try:
        root = find_root()
        cfg = load_config(root)
        mem_dir = cfg["paths"]["memory"]
        budget = int(cfg.get("memory_context", {}).get("total_max_chars", 9000))
        problems: list = []
        found = rules(root, mem_dir, problems)
        if part == 1 and problems and not found:  # rb-177: nothing loaded because reading failed
            emit({"systemMessage": f"⚠️ brain memory-rules: {len(problems)} fonti illeggibili; regole non caricate da lì",
                  "hookSpecificOutput": {"hookEventName": "SessionStart",
                                         "additionalContext": header(part, mem_dir) + "\n\n" + unavailable_note(problems)}})
            return 0
        if not found or part < 1 or part > PARTS:
            emit({})
            return 0
        head, tail = wrap(mem_dir)
        room = budget - len(header(part, mem_dir)) - len(head) - len(tail) - 2 - NOTE_ROOM
        room = max(room, 200)
        topics = topic_map(root, mem_dir)
        book = paged([(r[1], r[2]) for r in found], room, topics, mem_dir)
        rest, left = 0, []
        overflow = len(book) > PARTS
        if overflow:  # the last part lists the older rules by short title
            full = sum(len(p) for p in book[:PARTS - 1])
            short = paged([(r[1], r[3]) for r in found[full:]], room - len(SHORT_NOTE) - 1, topics, mem_dir)
            book = book[:PARTS - 1] + [short[0]]
            rest = len(found) - full - len(short[0])
            left = found[full + len(short[0]):]
        if part > len(book):
            emit({})
            return 0
        lines = grouped(book[part - 1], topics, mem_dir)
        if overflow and part == PARTS:
            lines = [SHORT_NOTE] + lines
        body = "\n".join(lines)
        out = {}
        if part == PARTS and rest:
            note = (f"\n[{rest} more older rule(s) not loaded: they do not fit {PARTS} parts of "
                    f"{budget} characters; {{where}} before a decision]")
            where = f"search {mem_dir}/insights/ by topic"
            if topics:
                names = []
                for r in left:
                    t = topic_of(r[1], topics)
                    if t not in names:
                        names.append(t)
                pages_ = [f"{mem_dir}/topics/{t[0]}.md" for t in names]
                more = f" and the other topics in {mem_dir}/topics/README.md"
                shown = []
                for pg in pages_:  # the note never outgrows the room kept for it
                    if len(note.format(where="open " + ", ".join(shown + [pg]) + more)) > NOTE_ROOM:
                        break
                    shown.append(pg)
                if shown:
                    where = "open " + ", ".join(shown) + (more if len(shown) < len(pages_) else "")
            body += note.format(where=where)
            out["systemMessage"] = (f"⚠️ brain memory-rules: {rest} regole più vecchie non caricate "
                                    f"(oltre {PARTS} blocchi); restano in {mem_dir}/insights/")
        note = ""
        if part == 1 and problems:
            note = "\n\n" + unavailable_note(problems)
            warn = f"⚠️ brain memory-rules: {len(problems)} fonti illeggibili; regole non caricate da lì"
            out["systemMessage"] = warn + ("\n" + out["systemMessage"] if out.get("systemMessage") else "")
        out["hookSpecificOutput"] = {
            "hookEventName": "SessionStart",
            "additionalContext": header(part, mem_dir) + "\n\n" + head + body + tail + note,
        }
        emit(out)
    except BrainError as exc:
        failed(f"⚠️ brain memory-rules: {exc}; regole non caricate.", str(exc))
    except Exception as exc:
        failed(f"⚠️ brain memory-rules: errore interno ({type(exc).__name__}); regole non caricate.",
               f"internal error {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
