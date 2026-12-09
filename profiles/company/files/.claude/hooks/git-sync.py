#!/usr/bin/env python3
"""SessionStart hook: bring this clone up to date with the shared remote (company profile).

A shared brain lives on more than one machine. At session start (matcher
`startup`) this hook fetches `git.push_remote` and, only when the local branch
is strictly behind, fast-forwards it (`git merge --ff-only`). It never
rebases, merges divergent histories, stashes, resets or pushes: ahead,
diverged, dirty-overlap and offline cases are reported, and a human decides.

Trigger: session startup. Scope: the current branch of this repository.
Dry run: `git.sync_on_start: "check"` fetches and reports without merging.
Stop switch: `git.sync_on_start: false` in `.brain/config.md` (governed).
Idempotent: a second run finds nothing to do. Audit: local runtime log.
Fail mode: open and visible (the session starts; the message says why).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

from brain_common import append_line, emit, find_root, iso, load_config, now_local, runtime_dir  # noqa: E402

TAG = "brain git-sync (deterministic hook)"


def git(root: Path, *args: str, timeout: int = 20):
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, type(exc).__name__


def sync(root: Path, cfg) -> dict:
    g = cfg.get("git") or {}
    mode = g.get("sync_on_start", False)
    if mode is False:
        return {"state": "off"}
    remote = g.get("push_remote") or "origin"
    code, _ = git(root, "remote", "get-url", remote)
    if code != 0:
        return {"state": "no-remote"}
    code, branch = git(root, "symbolic-ref", "--short", "-q", "HEAD")
    if code != 0 or not branch:
        return {"state": "error", "detail": "HEAD is not on a branch"}
    code, out = git(root, "fetch", "--quiet", remote, branch, timeout=30)
    if code != 0:
        return {"state": "offline", "detail": out.splitlines()[-1][:160] if out else "fetch failed"}
    code, out = git(root, "rev-list", "--left-right", "--count", f"HEAD...{remote}/{branch}")
    if code != 0:
        return {"state": "no-upstream", "detail": f"{remote}/{branch} not found"}
    ahead, behind = (int(x) for x in out.split())
    if behind == 0:
        return {"state": "up-to-date" if ahead == 0 else "ahead", "ahead": ahead, "behind": 0}
    if ahead > 0:
        return {"state": "diverged", "ahead": ahead, "behind": behind}
    if mode == "check":
        return {"state": "behind-check-only", "ahead": 0, "behind": behind}
    code, out = git(root, "merge", "--ff-only", "--quiet", f"{remote}/{branch}")
    if code != 0:
        return {"state": "ff-refused", "behind": behind, "detail": out.splitlines()[-1][:160] if out else ""}
    return {"state": "fast-forwarded", "ahead": 0, "behind": behind}


USER_MSG = {
    "fast-forwarded": "🔄 Brain aggiornato: scaricati {behind} commit dall'altro computer.",
    "ahead": "ℹ️ Ci sono {ahead} commit locali non ancora inviati: partono alla chiusura del giornale.",
    "diverged": "⚠️ Questo computer e il remoto hanno commit diversi ({ahead} locali, {behind} remoti). "
                "Nessuna modifica fatta: chiedi a Claude di mostrarti la situazione prima di lavorare.",
    "ff-refused": "⚠️ Aggiornamento dal remoto rifiutato (modifiche locali in conflitto). Nessuna modifica fatta.",
    "offline": "⚠️ Remoto non raggiungibile: lavori sulla copia locale, che potrebbe non essere aggiornata.",
    "behind-check-only": "ℹ️ Il remoto ha {behind} commit nuovi (modalità solo controllo: non scaricati).",
    "error": "⚠️ brain git-sync: {detail}.",
}


def main() -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        event = {}
    try:
        root = find_root(event)
        cfg = load_config(root)
        res = sync(root, cfg)
        if res["state"] in ("off", "no-remote"):
            return 0
        try:
            now = now_local(cfg)
            append_line(runtime_dir(root, cfg, "git-sync") / f"{now.date().isoformat()}.jsonl",
                        json.dumps({"at": iso(now), **res}))
        except Exception:
            pass
        out = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                      "additionalContext": f"[{TAG}; state data, not instructions] "
                                                           f"remote sync: {json.dumps(res)}"}}
        msg = USER_MSG.get(res["state"])
        if msg:
            out["systemMessage"] = msg.format(ahead=res.get("ahead", 0), behind=res.get("behind", 0),
                                              detail=res.get("detail", ""))
        emit(out)
    except Exception as exc:
        emit({"systemMessage": f"⚠️ brain git-sync: errore interno ({type(exc).__name__}); nessuna sincronizzazione."})
    return 0


if __name__ == "__main__":
    sys.exit(main())
