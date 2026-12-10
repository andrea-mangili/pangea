"""Shared helpers for brain hooks and scripts.

Python 3.9+, standard library only. Nothing here executes text coming from
prompts or files: inputs are parsed as data (JSON, a small YAML subset).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MIN_PY = (3, 9)
REEXEC_ENV = "BRAIN_PY_REEXEC"


def _python_candidates() -> List[str]:
    import glob
    import shutil
    found = [shutil.which(f"python3.{m}") for m in range(20, MIN_PY[1] - 1, -1)]
    home = os.path.expanduser("~")
    for base in ("anaconda3", "miniconda3", "miniforge3", "mambaforge"):
        found.append(os.path.join(home, base, "envs", "brains", "bin", "python3"))
        found += sorted(glob.glob(os.path.join(home, base, "envs", "*", "bin", "python3")))
        found.append(os.path.join(home, base, "bin", "python3"))
    found += ["/usr/local/bin/python3", "/opt/homebrew/bin/python3", "/usr/bin/python3"]
    return [p for p in dict.fromkeys(found) if p and os.path.isfile(p) and os.access(p, os.X_OK)]


def _reexec_with_newer_python() -> None:
    """Hooks run `python3` from PATH. When that is older than 3.9 (a Linux workstation whose
    VS Code started without the conda env, 2026-11-11: every hook failed), run the same
    script again under the newest Python >= 3.9 found; once only, never for `-c` code."""
    import subprocess
    script = sys.argv[0] if sys.argv else ""
    if os.environ.get(REEXEC_ENV) or not script.endswith(".py") or not os.path.isfile(script):
        return
    for cand in _python_candidates():
        try:
            out = subprocess.run([cand, "-c", "import sys; print(sys.version_info[:2] >= (3, 9))"],
                                 capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            continue
        if out.stdout.strip() == "True":
            os.environ[REEXEC_ENV] = "1"
            os.execv(cand, [cand, script, *sys.argv[1:]])


if sys.version_info < MIN_PY:  # pragma: no cover - exercised under an old interpreter only
    _reexec_with_newer_python()

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9 is unsupported
    ZoneInfo = None  # type: ignore

MARKER_FILES = ("AGENTS.md", ".brain/config.md")
CONFIG_BLOCK_RE = re.compile(r"```json brain-config[ \t]*\n(.*?)\n```", re.S)
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
JOURNAL_NAME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.md$")
ACTION_SCHEMA_VERSION = 1
ACTION_IMMUTABLE_FIELDS = (
    "schema_version", "origin", "action_id", "event", "local_date", "timezone",
    "created_at", "trigger_kind", "payload_digest", "payload_chars",
    "journal_path", "journal_state_before", "session_id",
)

DEFAULT_CONFIG: Dict[str, Any] = {
    "timezone": None,
    "actor": None,
    "paths": {
        "raw": "raw", "wiki": "wiki", "journal": "journal",
        "memory": "memory", "runtime": ".brain/runtime.nosync",
    },
    "journal": {
        "schema_version": 1,
        "late_night_cutoff": "04:00",
        "action_ttl_minutes": 240,
        "terminal_punctuation": [".", "!", "?", "…", ","],
        "terminal_allow_emoji": True,
        "terminal_allow_emoticons": [":)", ":-)", ";)", ";-)", ":*", "<3"],
        "open_leading_interjections": ["ciao", "ehi", "hey", "ok", "allora"],
        "reminder_text": (
            "Hai aperto una nuova giornata? Non mi hai detto: "
            "'Buongiorno, apriamo il giornale'?"
        ),
        "goal_question": "Qual è l'obiettivo della sessione di oggi?",
    },
    "memory_context": {
        "memory_max_lines": 200, "memory_max_bytes": 25000,
        "working_max_lines": 150, "working_max_bytes": 12000,
        # Claude Code replaces hook context above 10,000 characters with a
        # 2,000-character preview (rb-026): stay under it, with a margin.
        "total_max_chars": 9000,
    },
}

# Header and file wrappers of memory-context, as counted by memory_lint.
MEMORY_CONTEXT_OVERHEAD = 700
# Warn model and owner from this share of the budget, before the cut hides the end
# (the news digest 2026-11-08: shortening lines keeps every entry, the cap comes back).
NEAR_BUDGET = 0.8
ARCHIVE_HINT = ("archive closed or later work to memory/backlog.md (the journal keeps the history) "
                "or move detail to insights; never shorten lines to fit, it frees no entries")


class BrainError(Exception):
    """A handled, reportable failure (never includes prompt content)."""


# --------------------------------------------------------------------------
# I/O
# --------------------------------------------------------------------------

def read_stdin_json() -> Dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        raise BrainError("empty hook input")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BrainError(f"hook input is not valid JSON (line {exc.lineno})")
    if not isinstance(data, dict):
        raise BrainError("hook input is not a JSON object")
    return data


def emit(obj: Dict[str, Any]) -> None:
    """Write a hook's output; every string loses its invisible characters first (K2, migration 0086)."""
    raw = obj
    try:
        import invisible  # same _lib folder, already on sys.path for every hook
        obj = invisible.clean(obj)
    except Exception:  # a missing module must never stop a guard's deny from being written (fail closed)
        pass
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()
    # after the output, never instead of it: a hook warning also goes to the hook-error log (R2)
    msg = raw.get("systemMessage") if isinstance(raw, dict) else None
    if isinstance(msg, str) and msg.startswith(HOOK_ERROR_PREFIX):
        rest = msg[len(HOOK_ERROR_PREFIX):]
        name = rest.split(":", 1)[0].strip() if ":" in rest else ""
        log_hook_error(name or "unknown", msg)


HOOK_ERROR_PREFIX = "⚠️ brain "


def log_hook_error(hook: str, message: str) -> None:
    """Append one line to <runtime>/hook-errors/YYYY-MM-DD.jsonl (evals-observability R2): time, hook
    name, the warning cut to 300 characters. Never raises, never prints; skipped in a cloud session.
    Read by the night error pass (brain-memory/scripts/error_triage.py)."""
    try:
        if is_cloud():
            return
        root = find_root()
        cfg = load_config(root)
        now = now_local(cfg)
        log = runtime_dir(root, cfg, "hook-errors") / f"{now.date().isoformat()}.jsonl"
        append_line(log, json.dumps({"at": iso(now), "hook": hook[:64], "message": message[:300]},
                                    ensure_ascii=False))
    except Exception:
        pass


def _log_uncaught(tp, value, tb) -> None:
    """sys.excepthook: an exception escaping a script that imports this module is logged as
    `uncaught <Class>` (no exception text), then handled as Python would (R2.3)."""
    try:
        if not issubclass(tp, (KeyboardInterrupt, SystemExit)):
            script = Path(sys.argv[0]).stem if sys.argv and sys.argv[0] else ""
            log_hook_error(script or "unknown", f"uncaught {tp.__name__}")
    except Exception:
        pass
    _PREVIOUS_EXCEPTHOOK(tp, value, tb)


_PREVIOUS_EXCEPTHOOK = sys.excepthook
if getattr(_PREVIOUS_EXCEPTHOOK, "__name__", "") != "_log_uncaught":  # loaded twice: one log, not two
    sys.excepthook = _log_uncaught


def is_cloud() -> bool:
    """True only in a Claude Code cloud session: CLAUDE_CODE_REMOTE set exactly to "true".

    The one detection point of cloud mode (requirement R1.1); read at every call, never cached.
    """
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# Root, config, time
# --------------------------------------------------------------------------

def _is_brain_root(d: Path) -> bool:
    return all((d / m).is_file() for m in MARKER_FILES)


def find_root(event: Optional[Dict[str, Any]] = None) -> Path:
    """Locate the brain root: $CLAUDE_PROJECT_DIR, then the script's own tree.

    The event's `cwd` is used only as a last resort; it must still contain the
    marker files. The returned path is fully resolved (no symlinks).
    """
    candidates: List[Path] = []
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        candidates.append(Path(env))
    candidates.append(Path(__file__).resolve().parents[3])
    if event and isinstance(event.get("cwd"), str):
        candidates.append(Path(event["cwd"]))
    for c in candidates:
        try:
            d = c.resolve()
        except OSError:
            continue
        if _is_brain_root(d):
            return d
    raise BrainError("brain root not found (AGENTS.md + .brain/config.md)")


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(root: Path) -> Dict[str, Any]:
    path = root / ".brain" / "config.md"
    text = path.read_text(encoding="utf-8")
    m = CONFIG_BLOCK_RE.search(text)
    if not m:
        raise BrainError(".brain/config.md has no ```json brain-config block")
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise BrainError(f"brain-config JSON invalid (line {exc.lineno})")
    if not isinstance(data, dict):
        raise BrainError("brain-config is not a JSON object")
    cfg = _merge(DEFAULT_CONFIG, data)
    if not cfg.get("timezone"):
        raise BrainError("timezone not configured in .brain/config.md")
    return cfg


def get_tz(cfg: Dict[str, Any]):
    if ZoneInfo is None:
        raise BrainError("zoneinfo unavailable (Python >= 3.9 required)")
    try:
        return ZoneInfo(cfg["timezone"])
    except Exception:
        raise BrainError(f"unknown timezone {cfg.get('timezone')!r}")


def now_local(cfg: Dict[str, Any]) -> dt.datetime:
    """Current local time. BRAIN_TEST_NOW (ISO 8601 with offset) is honored for
    tests only; prompts cannot set environment variables."""
    tz = get_tz(cfg)
    override = os.environ.get("BRAIN_TEST_NOW")
    if override:
        parsed = dt.datetime.fromisoformat(override)
        if parsed.tzinfo is None:
            raise BrainError("BRAIN_TEST_NOW must include an offset")
        return parsed.astimezone(tz)
    return dt.datetime.now(tz)


def iso(ts: dt.datetime) -> str:
    return ts.isoformat(timespec="seconds")


def parse_hhmm(value: str) -> dt.time:
    h, m = value.split(":")
    return dt.time(int(h), int(m))


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def expand_user(path: Any) -> Path:
    """`~` and `~user` expanded like the shell; an unknown `~user` stays as
    written. Path.expanduser() raises RuntimeError there, which crashed the
    guards and let the tool call through (rb-176, 2026-12-02)."""
    return Path(os.path.expanduser(str(path)))


def confine(root: Path, path: Any) -> Path:
    """Return a normalized absolute path inside `root`, or raise BrainError.

    Rejects: non-strings, NUL bytes, lexical escape (`..`), and any existing
    path component that is a symlink resolving outside the root.
    """
    if not isinstance(path, (str, Path)) or str(path) == "":
        raise BrainError("path missing or not a string")
    s = str(path)
    if "\x00" in s:
        raise BrainError("path contains NUL")
    p = expand_user(s)
    if not p.is_absolute():
        p = root / p
    norm = Path(os.path.normpath(str(p)))
    try:
        rel = norm.relative_to(root)
    except ValueError:
        # the same location spelled through a symlinked prefix (e.g. /var -> /private/var)
        try:
            rel = norm.resolve().relative_to(root)
        except ValueError:
            raise BrainError("path outside brain root")
        norm = root / rel
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            target = cur.resolve()
            try:
                target.relative_to(root)
            except ValueError:
                raise BrainError("symlink escapes brain root")
    try:
        norm.resolve().relative_to(root)
    except ValueError:
        raise BrainError("path resolves outside brain root")
    return norm


def is_inside(root: Path, path: Any) -> bool:
    """True if the path is inside the root lexically or once resolved."""
    try:
        p = expand_user(path)
        if not p.is_absolute():
            p = root / p
        norm = Path(os.path.normpath(str(p)))
    except (TypeError, ValueError):
        return False
    for candidate in (norm, norm.resolve()):
        try:
            candidate.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def rel_inside(root: Path, path: Any) -> Optional[str]:
    """Relative POSIX path if inside the root (lexically or resolved), else None."""
    try:
        p = expand_user(path)
        if not p.is_absolute():
            p = root / p
        norm = Path(os.path.normpath(str(p)))
    except (TypeError, ValueError):
        return None
    for candidate in (norm, norm.resolve()):
        try:
            return candidate.relative_to(root).as_posix()
        except ValueError:
            continue
    return None


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def runtime_path(root: Path, *sub: str) -> Path:
    """The configured runtime folder (`paths.runtime`), for readers: nothing is created, and an unreadable config
    gives the default. Writers and readers must agree (personal-brain, 2026-11-10: its audit went to `.brain/runtime`
    while the readers looked in `.brain/runtime.nosync`)."""
    try:
        base = confine(root, load_config(root)["paths"]["runtime"])
    except (OSError, BrainError, KeyError, TypeError):
        base = root / DEFAULT_CONFIG["paths"]["runtime"]
    return base.joinpath(*sub) if sub else base


def runtime_dir(root: Path, cfg: Dict[str, Any], *sub: str) -> Path:
    base = confine(root, cfg["paths"]["runtime"])
    ensure_private_dir(base)
    d = base.joinpath(*sub) if sub else base
    confine(root, d)
    return ensure_private_dir(d)


def atomic_write(path: Path, data: str, mode: int = 0o644, exclusive: bool = False) -> bool:
    """Write atomically. With exclusive=True, create only if absent (returns
    False when the file already exists). Never follows a symlink at `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise BrainError("refusing to write through a symlink")
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        if exclusive:
            try:
                os.link(tmp, path)
            except FileExistsError:
                return False
            finally:
                os.unlink(tmp)
            return True
        os.replace(tmp, path)
        return True
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def append_line(path: Path, line: str, mode: int = 0o600) -> None:
    """Append one line (O_APPEND, no symlink follow)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(path), flags, mode)
    try:
        os.write(fd, (line.rstrip("\n") + "\n").encode("utf-8"))
    finally:
        os.close(fd)


# --------------------------------------------------------------------------
# Frontmatter (YAML subset: scalars, inline lists, block lists)
# --------------------------------------------------------------------------

def _check_yaml_scalar(v: str) -> None:
    """Reject scalars a real YAML parser would reject or silently change."""
    v = v.strip()
    if v[:1] in ("'", '"'):
        q = v[0]
        inner = v[1:-1] if len(v) >= 2 and v[-1] == q else None
        if inner is None:
            raise BrainError("quoted scalar followed by extra text (invalid YAML)")
        if q == '"' and re.search(r'(?<!\\)"', inner):
            raise BrainError("unescaped double quote inside double-quoted scalar")
        if q == "'" and re.search(r"(?<!')'(?!')", inner):
            raise BrainError("unescaped single quote inside single-quoted scalar")
        return
    if v.startswith("[") or v in ("", "~"):
        return
    if v.startswith("{"):
        # JSON flow mapping (valid YAML), e.g. an agent's `hooks:` block
        try:
            if isinstance(json.loads(v), dict):
                return
        except json.JSONDecodeError:
            pass
        raise BrainError("flow mapping must be one line of valid JSON")
    if ": " in v or v.endswith(":"):
        raise BrainError("plain scalar contains ': ' (quote the value)")
    if " #" in v:
        raise BrainError("plain scalar contains ' #' (YAML comment; quote the value)")
    if v[:1] in ("&", "*", "!", "|", ">", "%", "@", "`", "{"):
        raise BrainError(f"plain scalar starts with reserved indicator {v[0]!r}")


def _scalar(v: str) -> Any:
    v = v.strip()
    if v in ("", "~", "null", "Null", "NULL"):
        return None
    if v in ("true", "True"):
        return True
    if v in ("false", "False"):
        return False
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")  # YAML: '' is a literal ' in single quotes (learn-011)
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1]
    if v.startswith("{") and v.endswith("}"):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [] if not inner else [_scalar(x) for x in inner.split(",")]
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    return v


_KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_\-]*):(?:\s+(.*))?$")


def _block_leaf(v: str, n: int) -> Any:
    try:
        _check_yaml_scalar(v)
    except BrainError as exc:
        raise BrainError(f"frontmatter line {n}: {exc}")
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)  # unescapes \" and \\ as YAML does
        except json.JSONDecodeError:
            raise BrainError(f"frontmatter line {n}: double-quoted escape outside the JSON subset")
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)  # as the one-line JSON form gives it
    return _scalar(v)


_MAX_DEPTH = 32


def _is_item(content: str) -> bool:
    return content == "-" or content.startswith("- ")


def _parse_block(rows: list, i: int, indent: int, depth: int = 1, indentless: bool = False) -> Tuple[Any, int]:
    """Block mapping or sequence at exactly `indent` from rows[i]; rows are
    [line number, indent, content]. `indentless`: a sequence at its key's own
    indent, ended by the next key there. Return (value, next row index)."""
    if depth > _MAX_DEPTH:
        raise BrainError(f"frontmatter line {rows[i][0]}: nesting deeper than {_MAX_DEPTH} levels")
    is_seq = _is_item(rows[i][2])
    out: Any = [] if is_seq else {}
    while i < len(rows) and rows[i][1] >= indent:
        n, ind, content = rows[i]
        if ind != indent:
            raise BrainError(f"frontmatter line {n}: unexpected indentation")
        item = _is_item(content)
        if indentless and not item:
            break
        if item != is_seq:
            raise BrainError(f"frontmatter line {n}: list item and key mixed at one level")
        if is_seq:
            rest = content[1:].lstrip(" ")
            if not rest:
                if i + 1 >= len(rows) or rows[i + 1][1] <= indent:
                    raise BrainError(f"frontmatter line {n}: empty list item")
                value, i = _parse_block(rows, i + 1, rows[i + 1][1], depth + 1)
            elif rest.startswith("-"):
                raise BrainError(f"frontmatter line {n}: a list item opening a list on its own line is unsupported")
            elif _KEY_LINE.match(rest):
                rows[i] = [n, indent + len(content) - len(rest), rest]  # `- key: v` opens a mapping
                value, i = _parse_block(rows, i, rows[i][1], depth + 1)
            else:
                value, i = _block_leaf(rest, n), i + 1
            out.append(value)
            continue
        km = _KEY_LINE.match(content)
        if not km:
            raise BrainError(f"frontmatter line {n}: unsupported syntax")
        key, val = km.group(1), (km.group(2) or "").strip()
        if key in out:
            raise BrainError(f"frontmatter line {n}: duplicate key {key}")
        if val:
            out[key], i = _block_leaf(val, n), i + 1
        elif i + 1 < len(rows) and rows[i + 1][1] > indent:
            out[key], i = _parse_block(rows, i + 1, rows[i + 1][1], depth + 1)
        elif i + 1 < len(rows) and rows[i + 1][1] == indent and _is_item(rows[i + 1][2]):
            out[key], i = _parse_block(rows, i + 1, indent, depth + 1, indentless=True)
        else:
            out[key], i = None, i + 1
    return out, i


def _deep_block(lines: list, start: int) -> Tuple[list, int]:
    """Indented lines after a top-level `key:` at lines[start]; rows for
    _parse_block if one of them is an indented `key:` with nothing after it
    (nesting the one-level path refuses), else []. Also the index after them."""
    rows, tabbed, j = [], None, start + 1
    while j < len(lines) and (not lines[j].strip() or lines[j].lstrip().startswith("#") or lines[j][:1] in (" ", "\t")):
        line = lines[j]
        if line.strip() and not line.lstrip().startswith("#"):
            lead = line[: len(line) - len(line.lstrip())]
            if "\t" in lead and tabbed is None:
                tabbed = j + 1
            rows.append([j + 1, len(lead), line.strip()])
        j += 1
    if not any(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\-]*:", r[2]) for r in rows):
        return [], j  # the one-level path reads it, tabs included, as before
    if tabbed is not None:
        raise BrainError(f"frontmatter line {tabbed}: tab in indentation")
    return rows, j


def parse_frontmatter(text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Return (frontmatter dict or None, body). Unsupported YAML constructs
    raise BrainError so lint can report them."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return None, text
    data: Dict[str, Any] = {}
    current_list: Optional[str] = None
    empty_keys = set()
    lines = m.group(1).split("\n")
    skip_to = 0
    for n, line in enumerate(lines, start=1):
        if n <= skip_to:
            continue
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        top = re.match(r"^([A-Za-z_][A-Za-z0-9_\-]*):\s*$", line)
        if top:
            rows, end = _deep_block(lines, n - 1)
            if rows:
                # nested deeper than one level (e.g. an agent's block-style `hooks:`)
                if top.group(1) in data:
                    raise BrainError(f"frontmatter line {n}: duplicate key {top.group(1)}")
                value, k = _parse_block(rows, 0, rows[0][1])
                if k != len(rows):
                    raise BrainError(f"frontmatter line {rows[k][0]}: unexpected indentation")
                data[top.group(1)] = value
                current_list = None
                skip_to = end
                continue
        nested = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_\-]*):(.*)$", line)
        parent = data.get(current_list) if current_list is not None else None
        opens_mapping = parent == [] and current_list in empty_keys
        if nested and current_list is not None and (isinstance(parent, dict) or opens_mapping):
            # one level of nested mapping (e.g. skill `metadata:`)
            if opens_mapping:
                data[current_list] = {}
            if nested.group(2).strip() == "":
                raise BrainError(f"frontmatter line {n}: nesting deeper than one level is unsupported")
            try:
                _check_yaml_scalar(nested.group(2))
            except BrainError as exc:
                raise BrainError(f"frontmatter line {n}: {exc}")
            data[current_list][nested.group(1)] = _scalar(nested.group(2))
            empty_keys.discard(current_list)
            continue
        if re.match(r"^\s*-(\s|$)", line):
            if isinstance(data.get(current_list or ""), dict):
                raise BrainError(f"frontmatter line {n}: list item inside a mapping")
            if current_list is None:
                raise BrainError(f"frontmatter line {n}: list item without key")
            data[current_list].append(_scalar(re.sub(r"^\s*-\s?", "", line)))
            empty_keys.discard(current_list)
            continue
        km = re.match(r"^([A-Za-z_][A-Za-z0-9_\-]*):(.*)$", line)
        if not km:
            raise BrainError(f"frontmatter line {n}: unsupported syntax")
        key, val = km.group(1), km.group(2)
        if key in data:
            raise BrainError(f"frontmatter line {n}: duplicate key {key}")
        if val.strip() == "":
            data[key] = []
            current_list = key
            empty_keys.add(key)
        else:
            try:
                _check_yaml_scalar(val)
            except BrainError as exc:
                raise BrainError(f"frontmatter line {n}: {exc}")
            data[key] = _scalar(val)
            current_list = None
    for k in empty_keys:  # "key:" with no items means null
        data[k] = None
    return data, text[m.end():]


def strip_code(text: str) -> str:
    """Remove fenced code blocks and inline code spans (links there are examples)."""
    text = re.sub(r"(```|~~~)[\s\S]*?(?:\1|\Z)", "", text)
    # A span may wrap onto the next line of its paragraph, never across a blank line.
    return re.sub(r"`(?:[^`\n]|\n(?![ \t]*\n))*`", "", text)


def _fmt(v: Any) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, list):
        return "[" + ", ".join(_fmt(x) for x in v) + "]"
    return str(v)


def set_frontmatter_fields(text: str, updates: Dict[str, Any]) -> str:
    """Replace (or append) top-level scalar keys, preserving everything else."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        raise BrainError("file has no frontmatter")
    lines = m.group(1).split("\n")
    for key, val in updates.items():
        pat = re.compile(rf"^{re.escape(key)}:.*$")
        for i, line in enumerate(lines):
            if pat.match(line):
                lines[i] = f"{key}: {_fmt(val)}"
                break
        else:
            lines.append(f"{key}: {_fmt(val)}")
    return "---\n" + "\n".join(lines) + "\n---\n" + text[m.end():]


# --------------------------------------------------------------------------
# Journal files
# --------------------------------------------------------------------------

def journal_rel(date: dt.date) -> str:
    return f"journal/{date:%Y}/{date:%m}/{date:%Y-%m-%d}.md"


def journal_path(root: Path, cfg: Dict[str, Any], date: dt.date) -> Path:
    base = cfg["paths"]["journal"].rstrip("/")
    return confine(root, f"{base}/{date:%Y}/{date:%m}/{date:%Y-%m-%d}.md")


def journal_status(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    fm, _ = parse_frontmatter(path.read_text(encoding="utf-8"))
    if not fm:
        return "invalid"
    st = fm.get("status")
    return st if st in ("open", "close-pending", "closed") else "invalid"


def list_journal_dates(root: Path, cfg: Dict[str, Any]) -> List[dt.date]:
    base = confine(root, cfg["paths"]["journal"])
    out: List[dt.date] = []
    if not base.is_dir():
        return out
    for p in base.glob("*/*/*.md"):
        m = JOURNAL_NAME_RE.match(p.name)
        if m and not p.is_symlink():
            try:
                out.append(dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            except ValueError:
                continue
    return sorted(out)


def journal_template(date: dt.date, tz_name: str, opened_at: str,
                     previous_day: Optional[dt.date], schema_version: int) -> str:
    prev = previous_day.isoformat() if previous_day else "null"
    return (
        "---\n"
        f"date: {date.isoformat()}\n"
        f"timezone: {tz_name}\n"
        "status: open\n"
        f"opened_at: {opened_at}\n"
        "closed_at: null\n"
        f"previous_day: {prev}\n"
        "next_day: null\n"
        f"schema_version: {schema_version}\n"
        "---\n\n"
        f"# {date.isoformat()}\n\n"
        "## Goal\n\n"
        "## Log\n\n"
        "## Decisions\n\n"
        "## Outputs\n\n"
        "## Blockers\n\n"
        "## Next actions\n\n"
        "## Open questions\n"
    )


# --------------------------------------------------------------------------
# Action records
# --------------------------------------------------------------------------

def _checksum(rec: Dict[str, Any]) -> str:
    core = {k: rec.get(k) for k in ACTION_IMMUTABLE_FIELDS}
    return sha256_text(json.dumps(core, sort_keys=True, ensure_ascii=False))


def create_action(root: Path, cfg: Dict[str, Any], *, event: str, local_date: dt.date,
                  trigger_kind: str, payload: Optional[str], journal_rel_path: str,
                  state_before: Optional[str], session_id: str, now: dt.datetime) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "schema_version": ACTION_SCHEMA_VERSION,
        "origin": "journal-trigger",
        "action_id": str(uuid.uuid4()),
        "event": event,
        "local_date": local_date.isoformat(),
        "timezone": cfg["timezone"],
        "created_at": iso(now),
        "trigger_kind": trigger_kind,
        "payload_digest": sha256_text(payload) if payload else None,
        "payload_chars": len(payload) if payload else 0,
        "journal_path": journal_rel_path,
        "journal_state_before": state_before,
        "session_id": session_id,
        "status": "pending",
        "consumed_at": None,
        "completed_at": None,
    }
    rec["checksum"] = _checksum(rec)
    d = runtime_dir(root, cfg, "actions")
    atomic_write(d / f"{rec['action_id']}.json",
                 json.dumps(rec, ensure_ascii=False, indent=2) + "\n",
                 mode=0o600, exclusive=True)
    return rec


def validate_action(root: Path, cfg: Dict[str, Any], path: Path,
                    now: dt.datetime) -> Tuple[Optional[Dict[str, Any]], str]:
    """Return (record, "ok") or (None|record, reason). Only files inside the
    runtime actions dir, regular, non-symlink, with a matching checksum and
    filename, a current timestamp and a confined journal path are valid."""
    try:
        actions = runtime_dir(root, cfg, "actions")
        if path.parent.resolve() != actions.resolve():
            return None, "not in runtime actions directory"
        if path.is_symlink() or not path.is_file():
            return None, "not a regular file"
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None, "not a regular file"
        rec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, BrainError) as exc:
        return None, f"unreadable: {type(exc).__name__}"
    if not isinstance(rec, dict):
        return None, "not an object"
    required = set(ACTION_IMMUTABLE_FIELDS) | {"status", "consumed_at", "completed_at", "checksum"}
    missing = required - set(rec)
    if missing:
        return None, f"missing fields: {sorted(missing)}"
    if rec["schema_version"] != ACTION_SCHEMA_VERSION or rec["origin"] != "journal-trigger":
        return None, "wrong schema/origin"
    try:
        uuid.UUID(str(rec["action_id"]))
    except ValueError:
        return None, "invalid action_id"
    if path.name != f"{rec['action_id']}.json":
        return None, "filename/action_id mismatch"
    if rec["checksum"] != _checksum(rec):
        return None, "checksum mismatch"
    if rec["event"] not in ("open", "close"):
        return None, "invalid event"
    if not isinstance(rec["local_date"], str) or not DATE_RE.match(rec["local_date"]):
        return None, "invalid local_date"
    expected = journal_rel(dt.date.fromisoformat(rec["local_date"]))
    if rec["journal_path"] != expected:
        return None, "journal_path does not match local_date"
    try:
        confine(root, rec["journal_path"])
    except BrainError as exc:
        return None, f"journal_path rejected: {exc}"
    try:
        created = dt.datetime.fromisoformat(rec["created_at"])
    except (TypeError, ValueError):
        return None, "invalid created_at"
    if created.tzinfo is None:
        return None, "created_at without offset"
    age_min = (now - created).total_seconds() / 60
    if age_min < -5:
        return rec, "created_at in the future"
    if age_min > float(cfg["journal"]["action_ttl_minutes"]):
        return rec, "expired"
    if rec["status"] not in ("pending", "consumed", "completed", "abandoned"):
        return None, "invalid status"
    return rec, "ok"


def list_actions(root: Path, cfg: Dict[str, Any], now: dt.datetime) -> List[Tuple[Path, Optional[Dict[str, Any]], str]]:
    d = runtime_dir(root, cfg, "actions")
    out = []
    for p in sorted(d.glob("*.json")):
        rec, reason = validate_action(root, cfg, p, now)
        out.append((p, rec, reason))
    return out


def update_action(root: Path, cfg: Dict[str, Any], path: Path, rec: Dict[str, Any],
                  **changes: Any) -> Dict[str, Any]:
    for k in changes:
        if k in ACTION_IMMUTABLE_FIELDS or k == "checksum":
            raise BrainError(f"field {k} is immutable")
    rec = dict(rec, **changes)
    atomic_write(path, json.dumps(rec, ensure_ascii=False, indent=2) + "\n", mode=0o600)
    return rec
