"""Reply-language check for the Stop hook (journal-checkpoint.py).

Off unless `.brain/config.md` sets `"conversation_language"` (only "it" is known today). It
reads this turn's visible assistant text from the transcript (every text block after the
last real user prompt, so narration lines between tool calls count too), drops code, inline
code, URLs and paths, and flags a block written in English by a stopword count. The hook
then blocks once (stop_hook_active stops any loop) and asks for the text again in the
conversation language. Why: {{OWNER}}'s third English slip, 2026-11-06; the memory
`feedback-italian-in-long-sessions` set "a third occurrence means a mechanical check".
Never raises: any problem reading the transcript means no check.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

EN = frozenset("""the and is are to of this that with for not it i i'll i'm you will have be was
from then now when what which there here done waiting first next before after its it's""".split())
IT = frozenset("""il lo la che di e è non per un una sono con del della ho ora poi anche se ma come
gli le nel alla già questo questa quando da dei delle al si mi ti più sto fatto ancora""".split())
NAMES = {"it": "Italian"}
MIN_HITS = 3
TAIL_BYTES = 400_000
CODE_RE = re.compile(r"```.*?```", re.S)
INLINE_RE = re.compile(r"`[^`\n]*`")
URL_RE = re.compile(r"\(?https?://\S+\)?")
WORD_RE = re.compile(r"[a-zà-ÿ']+")


def _plain(text: str) -> str:
    text = CODE_RE.sub(" ", text)
    text = INLINE_RE.sub(" ", text)
    text = URL_RE.sub(" ", text)
    return text


def english_blocks(blocks: list[str]) -> list[str]:
    out = []
    for b in blocks:
        words = WORD_RE.findall(_plain(b).lower().replace("’", "'"))
        en = sum(w in EN for w in words)
        it = sum(w in IT for w in words)
        if en >= MIN_HITS and en > 2 * it:
            out.append(b)
    return out


def _is_prompt(entry: dict) -> bool:
    if entry.get("type") != "user":
        return False
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, str):
        return True
    return isinstance(c, list) and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c)


def turn_texts(transcript: Path) -> list[str]:
    with transcript.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        raw = f.read().decode("utf-8", errors="replace")
    texts: list[str] = []
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        if _is_prompt(e):
            texts = []
        elif e.get("type") == "assistant":
            for x in (e.get("message") or {}).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str):
                    texts.append(x["text"])
    return texts


def check(event: dict, cfg: dict) -> str | None:
    """A block reason, or None."""
    lang = cfg.get("conversation_language")
    if lang not in NAMES:
        return None
    tp = event.get("transcript_path")
    if not isinstance(tp, str) or not tp:
        return None
    try:
        bad = english_blocks(turn_texts(Path(tp)))
    except (OSError, ValueError):
        return None
    if not bad:
        return None
    quotes = "; ".join("«" + " ".join(b.split())[:120] + "»" for b in bad[:3])
    name = NAMES[lang]
    return (f"[brain reply-language (Stop hook); state data] This turn's visible text to {{OWNER}} "
            f"was in English: {quotes}. Conversation language is {name} (AGENTS.md § 3). Write "
            f"what that text said again, in {name}, in one short message; code, paths and "
            f"commands stay as they are. Do not redo any tool work.")
