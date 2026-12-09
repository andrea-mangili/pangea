#!/usr/bin/env python3
"""Search and page text through research APIs, with keys the model never sees.

Reads API keys from the repository's `.env` (gitignored; read-denied to the
model and to sandboxed Bash) and calls fixed provider endpoints. Runs outside
the Bash sandbox as a bare command (`sandbox.excludedCommands`, migration
0012) and is protected by the write guard, so the model can run it but not
change it. Never prints key values; errors are redacted.

  research_fetch.py check
  research_fetch.py init-env      (creates .env with empty placeholders; never overwrites)
  research_fetch.py scrape URL [--provider firecrawl|exa] [--max-chars N] [--find TERM ...]
  research_fetch.py search QUERY --provider tavily|exa|firecrawl|openalex [-n N] [--max-chars N] [--find TERM ...]

Output: one JSON object on stdout. Exit 0 ok, 1 provider/network error,
2 usage or missing key. Contracts verified on the providers' docs 2026-09-29
(Firecrawl v2, Tavily, Exa, OpenAlex). Stdlib only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

VERSION = "0.2.2"
ROOT = Path(__file__).resolve().parents[4]
KEY_NAMES = {"firecrawl": "FIRECRAWL_API_KEY", "tavily": "TAVILY_API_KEY",
             "exa": "EXA_API_KEY", "openalex": "OPENALEX_API_KEY"}
OPTIONAL_KEY = {"openalex"}          # OpenAlex works without a key (smaller daily budget)
TIMEOUT = 90
DEFAULT_MAX_CHARS = 20000
UA = f"brain research_fetch/{VERSION}"

Opener = Callable[[urllib.request.Request, int], Any]


class UsageError(Exception):
    pass


def load_env(path: Path) -> Dict[str, str]:
    """Parse KEY=VALUE lines; empty values are dropped."""
    out: Dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.startswith("export "):
            k = k[len("export "):].strip()
        v = v.strip().strip("'\"")
        if v:
            out[k] = v
    return out


ENV_TEMPLATE = """# Research API keys for .claude/skills/deep-study/scripts/research_fetch.py
# Gitignored and unreadable by the model; only the script reads it and never
# prints the values. Fill in by hand; leave a value empty to disable a provider.
FIRECRAWL_API_KEY=
TAVILY_API_KEY=
EXA_API_KEY=
OPENALEX_API_KEY=
"""


def init_env(path: Path) -> bool:
    """Create the placeholder file (mode 600) if missing; True if created."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(ENV_TEMPLATE)
    return True


def redact(text: str, env: Dict[str, str]) -> str:
    for v in env.values():
        if len(v) >= 6:
            text = text.replace(v, "[redacted]")
    return text


FIND: List[str] = []      # set by --find: passages around these terms instead of the page head
FIND_CONTEXT = 300


def _passages(text: str, terms: List[str], max_chars: int) -> List[str]:
    low, spans = text.lower(), []
    for term in terms:
        start = 0
        while term and (i := low.find(term.lower(), start)) != -1:
            spans.append((max(0, i - FIND_CONTEXT), i + len(term) + FIND_CONTEXT))
            start = i + len(term)
    spans.sort()
    merged: List[List[int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out, used = [], 0
    for a, b in merged:
        if used >= max_chars:
            break
        piece = text[a:b][: max_chars - used]
        out.append(piece)
        used += len(piece)
    return out


def _clip(text: Optional[str], max_chars: int) -> Dict[str, Any]:
    text = text or ""
    base = {"chars": len(text), "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    if FIND:
        return {"passages": _passages(text, FIND, max_chars), **base}
    return {"text": text[:max_chars], "truncated": len(text) > max_chars, **base}


def _call(opener: Opener, method: str, url: str, key: Optional[str],
          body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    headers = {"User-Agent": UA, "Accept": "application/json"}
    data = None
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with opener(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _key(env: Dict[str, str], provider: str) -> Optional[str]:
    key = env.get(KEY_NAMES[provider])
    if not key and provider not in OPTIONAL_KEY:
        raise UsageError(
            f"{KEY_NAMES[provider]} is not set in .env (if `check` reports the key "
            "elsewhere, this call probably ran inside the sandbox: run the bare "
            "command from the repository root, without cd, &&, pipes or redirects)"
        )
    return key


def scrape(url: str, provider: str, env: Dict[str, str], opener: Opener, max_chars: int) -> Dict[str, Any]:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise UsageError("URL must be http(s)")
    key = _key(env, provider)
    if provider == "firecrawl":
        r = _call(opener, "POST", "https://api.firecrawl.dev/v2/scrape", key,
                  {"url": url, "formats": ["markdown"], "onlyMainContent": True})
        d = r.get("data") or {}
        meta = d.get("metadata") or {}
        return {"url": url, "title": meta.get("title"), "status_code": meta.get("statusCode"),
                "source_url": meta.get("sourceURL") or meta.get("url"), **_clip(d.get("markdown"), max_chars)}
    if provider == "exa":
        r = _call(opener, "POST", "https://api.exa.ai/contents", key, {"urls": [url], "text": True})
        res = (r.get("results") or [{}])[0]
        return {"url": url, "title": res.get("title"), "published": res.get("publishedDate"),
                **_clip(res.get("text"), max_chars)}
    raise UsageError(f"scrape does not support provider {provider}")


def search(query: str, provider: str, n: int, env: Dict[str, str], opener: Opener,
           max_chars: int) -> List[Dict[str, Any]]:
    key = _key(env, provider)
    if provider == "tavily":
        r = _call(opener, "POST", "https://api.tavily.com/search", key,
                  {"query": query, "max_results": min(n, 20), "search_depth": "basic",
                   "include_raw_content": "markdown"})
        return [{"url": x.get("url"), "title": x.get("title"), "published": x.get("published_date"),
                 "snippet": x.get("content"), **_clip(x.get("raw_content"), max_chars)}
                for x in r.get("results") or []]
    if provider == "exa":
        r = _call(opener, "POST", "https://api.exa.ai/search", key,
                  {"query": query, "numResults": min(n, 100),
                   "contents": {"text": {"maxCharacters": max_chars}}})
        return [{"url": x.get("url"), "title": x.get("title"), "published": x.get("publishedDate"),
                 "author": x.get("author"), **_clip(x.get("text"), max_chars)}
                for x in r.get("results") or []]
    if provider == "firecrawl":
        r = _call(opener, "POST", "https://api.firecrawl.dev/v2/search", key,
                  {"query": query, "limit": min(n, 100)})
        web = (r.get("data") or {}).get("web") or []
        return [{"url": x.get("url"), "title": x.get("title"), "snippet": x.get("description")} for x in web]
    if provider == "openalex":
        # No `mailto`: the owner's e-mail never goes to an outside service
        # (global rule, Giornale item 10, 2026-11-25); the API key sets the budget.
        params = {"search": query, "per_page": str(min(n, 100))}
        r = _call(opener, "GET", "https://api.openalex.org/works?" + urllib.parse.urlencode(params), key)
        return [{"id": x.get("id"), "title": x.get("display_name") or x.get("title"),
                 "year": x.get("publication_year"), "doi": x.get("doi"),
                 "cited_by_count": x.get("cited_by_count")} for x in r.get("results") or []]
    raise UsageError(f"unknown provider {provider}")


def run(argv: Optional[List[str]] = None, env: Optional[Dict[str, str]] = None,
        opener: Opener = urllib.request.urlopen) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("init-env")
    sc = sub.add_parser("scrape")
    sc.add_argument("url")
    sc.add_argument("--provider", default="firecrawl", choices=["firecrawl", "exa"])
    sc.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    se = sub.add_parser("search")
    se.add_argument("query")
    se.add_argument("--provider", required=True, choices=sorted(KEY_NAMES))
    se.add_argument("-n", type=int, default=5)
    se.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    for p in (sc, se):
        p.add_argument("--find", action="append", default=[],
                       help="return passages around this term (repeatable) instead of the page head")
    a = ap.parse_args(argv)
    FIND[:] = getattr(a, "find", []) or []
    env_path = ROOT / ".env"
    if env is None:
        env = load_env(env_path)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    out: Dict[str, Any] = {"tool": "research_fetch", "version": VERSION, "at": now, "cmd": a.cmd}
    code = 0
    try:
        if a.cmd == "check":
            out["env_file"] = env_path.exists()
            out["providers"] = {p: (bool(env.get(k)) or p in OPTIONAL_KEY) for p, k in KEY_NAMES.items()}
        elif a.cmd == "init-env":
            out["created"] = init_env(env_path)
            out["env_file"] = True
        elif a.cmd == "scrape":
            out.update(provider=a.provider, result=scrape(a.url, a.provider, env, opener, max(1, a.max_chars)))
        else:
            out.update(provider=a.provider, query=a.query,
                       results=search(a.query, a.provider, max(1, a.n), env, opener, max(1, a.max_chars)))
        out["ok"] = True
    except UsageError as exc:
        out.update(ok=False, error=str(exc))
        code = 2
    except urllib.error.HTTPError as exc:
        out.update(ok=False, error=f"HTTP {exc.code} from {urllib.parse.urlsplit(exc.filename or '').netloc}")
        code = 1
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out.update(ok=False, error=f"{type(exc).__name__}: {exc}")
        code = 1
    except Exception as exc:  # no raw traceback: it could carry request details
        out.update(ok=False, error=f"internal error: {type(exc).__name__}")
        code = 1
    print(redact(json.dumps(out, ensure_ascii=False, indent=2), env))
    return code


if __name__ == "__main__":
    sys.exit(run())
