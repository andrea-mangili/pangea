"""Visible hook messages in the brain's conversation language (Pangea 0.3.70).

Every text a hook shows the owner (`systemMessage`) comes from MESSAGES through
text(). The effective language is read from `conversation_language` in the
brain config: "it" -> Italian, "en" -> English, key absent -> Italian (every
brain made before 0.3.70 ran Italian hooks and has no key), anything else ->
English. The Italian texts that existed in 0.3.69 are byte-identical to it.
"""
from __future__ import annotations

from typing import Any, Dict

MESSAGES: Dict[str, Dict[str, str]] = {
    # journal-trigger
    "journal.opened": {"it": "📓 Giornale del {date} aperto.", "en": "📓 Journal for {date} opened."},
    "journal.already_open": {"it": "📓 Giornale del {date} già aperto.",
                             "en": "📓 Journal for {date} already open."},
    "journal.closed_no_reopen": {
        "it": "📓 Il giornale del {date} è già chiuso: non lo riapro senza conferma.",
        "en": "📓 The journal for {date} is already closed: I will not reopen it without your confirmation."},
    "journal.invalid_frontmatter": {"it": "⚠️ Giornale {rel} con frontmatter non valido: nessuna modifica.",
                                    "en": "⚠️ Journal {rel} has invalid frontmatter: nothing changed."},
    "journal.no_open_today": {
        "it": ("📓 Non c'è un giornale aperto per oggi: nessuna chiusura eseguita. "
               "Posso proporre una chiusura retroattiva, ma solo con la tua conferma."),
        "en": ("📓 There is no open journal for today: nothing was closed. "
               "I can propose a retroactive close, only with your confirmation.")},
    "journal.already_closed": {"it": "📓 Il giornale del {date} è già chiuso.",
                               "en": "📓 The journal for {date} is already closed."},
    "journal.close_started": {"it": "📓 Chiusura del giornale del {date} avviata (close-pending).",
                              "en": "📓 Closing the journal for {date} (close-pending)."},
    "trigger.invalid_input": {
        "it": "⚠️ brain journal-trigger: input non valido ({exc}); nessuna azione sul giornale.",
        "en": "⚠️ brain journal-trigger: invalid input ({exc}); no journal action."},
    "trigger.error": {"it": "⚠️ brain journal-trigger: {exc}. Stato del giornale invariato.",
                      "en": "⚠️ brain journal-trigger: {exc}. Journal state unchanged."},
    "trigger.internal_error": {
        "it": "⚠️ brain journal-trigger: errore interno ({exc}). Stato del giornale invariato.",
        "en": "⚠️ brain journal-trigger: internal error ({exc}). Journal state unchanged."},
    # generic hook failures (journal-checkpoint, journal-guard, nudge, memory-write-guard, journal-auto)
    "hook.invalid_input": {"it": "⚠️ brain {hook}: input non valido ({exc}).",
                           "en": "⚠️ brain {hook}: invalid input ({exc})."},
    "hook.error": {"it": "⚠️ brain {hook}: {exc}.", "en": "⚠️ brain {hook}: {exc}."},
    "hook.internal_error": {"it": "⚠️ brain {hook}: errore interno ({exc}).",
                            "en": "⚠️ brain {hook}: internal error ({exc})."},
    "guard.internal_error": {"it": "⚠️ brain {hook}: errore interno ({exc}); nessuna decisione.",
                             "en": "⚠️ brain {hook}: internal error ({exc}); no decision."},
    # action-audit
    "audit.invalid_input": {"it": "⚠️ brain action-audit: input non valido ({exc}); evento non registrato.",
                            "en": "⚠️ brain action-audit: invalid input ({exc}); event not recorded."},
    "audit.error": {"it": "⚠️ brain action-audit: {exc}; evento non registrato.",
                    "en": "⚠️ brain action-audit: {exc}; event not recorded."},
    "audit.internal_error": {"it": "⚠️ brain action-audit: errore interno ({exc}); evento non registrato.",
                             "en": "⚠️ brain action-audit: internal error ({exc}); event not recorded."},
    # approval-grant
    "approval.granted": {"it": '✅ Approvazione registrata per questo turno ("{match}"{note}).',
                         "en": '✅ Approval recorded for this turn ("{match}"{note}).'},
    "approval.short_note": {"it": "; parola breve: cancellazioni e protezione escluse",
                            "en": "; short word: deletions and protection excluded"},
    "approval.internal_error": {
        "it": "⚠️ brain approval-grant: errore interno ({exc}); nessuna approvazione registrata.",
        "en": "⚠️ brain approval-grant: internal error ({exc}); no approval recorded."},
    # capture, error-recall, transcripts, usage
    "capture.error": {"it": "⚠️ brain capture: {exc}; osservazione non registrata.",
                      "en": "⚠️ brain capture: {exc}; observation not recorded."},
    "capture.internal_error": {"it": "⚠️ brain capture: errore interno ({exc}); osservazione non registrata.",
                               "en": "⚠️ brain capture: internal error ({exc}); observation not recorded."},
    "recall.internal_error": {"it": "⚠️ brain error-recall: errore interno ({exc}); ricordi non cercati.",
                              "en": "⚠️ brain error-recall: internal error ({exc}); memories not searched."},
    "transcripts.not_archived": {"it": "⚠️ brain transcripts: {n} file non archiviati.",
                                 "en": "⚠️ brain transcripts: {n} files not archived."},
    "transcripts.internal_error": {"it": "⚠️ brain transcripts: errore interno ({exc}).",
                                   "en": "⚠️ brain transcripts: internal error ({exc})."},
    "usage.internal_error": {"it": "⚠️ brain usage: errore interno ({exc}).",
                             "en": "⚠️ brain usage: internal error ({exc})."},
    # memory-context
    "memory.not_loaded.invalid_input": {
        "it": "⚠️ brain memory-context: input non valido ({exc}); memoria non caricata.",
        "en": "⚠️ brain memory-context: invalid input ({exc}); memory not loaded."},
    "memory.not_loaded.error": {"it": "⚠️ brain memory-context: {exc}; memoria non caricata.",
                                "en": "⚠️ brain memory-context: {exc}; memory not loaded."},
    "memory.not_loaded.internal_error": {
        "it": "⚠️ brain memory-context: errore interno ({exc}); memoria non caricata.",
        "en": "⚠️ brain memory-context: internal error ({exc}); memory not loaded."},
    "memory.near_budget": {
        "it": "memoria del brain al {pct} del limite di avvio: archiviare il lavoro chiuso prima di aggiungere",
        "en": "brain memory at {pct} of the session-start limit: archive closed work before adding"},
    "inbox.items": {"it": "📥 inbox: {n} file da sistemare", "en": "📥 inbox: {n} files to sort"},
    # diary
    "diary.news_one": {"it": "📓 diario: {n} voce nuova da altri brain",
                       "en": "📓 diary: {n} new entry from other brains"},
    "diary.news_many": {"it": "📓 diario: {n} voci nuove da altri brain",
                        "en": "📓 diary: {n} new entries from other brains"},
    "diary.changes": {"it": "🛠️ diario: {n} richieste di modifica da valutare",
                      "en": "🛠️ diary: {n} change requests to review"},
    # memory-rules
    "rules.invalid_input": {"it": "⚠️ brain memory-rules: input non valido ({exc}); regole non caricate.",
                            "en": "⚠️ brain memory-rules: invalid input ({exc}); rules not loaded."},
    "rules.error": {"it": "⚠️ brain memory-rules: {exc}; regole non caricate.",
                    "en": "⚠️ brain memory-rules: {exc}; rules not loaded."},
    "rules.internal_error": {"it": "⚠️ brain memory-rules: errore interno ({exc}); regole non caricate.",
                             "en": "⚠️ brain memory-rules: internal error ({exc}); rules not loaded."},
    "rules.unreadable": {"it": "⚠️ brain memory-rules: {n} fonti illeggibili; regole non caricate da lì",
                         "en": "⚠️ brain memory-rules: {n} unreadable sources; rules there not loaded"},
    "rules.older": {"it": ("⚠️ brain memory-rules: {n} regole più vecchie non caricate "
                           "(oltre {parts} blocchi); restano in {where}/insights/"),
                    "en": ("⚠️ brain memory-rules: {n} older rules not loaded "
                           "(beyond {parts} blocks); they stay in {where}/insights/")},
    # journal-auto
    "auto.opened": {"it": "giornale del {date} aperto", "en": "journal for {date} opened"},
    "auto.late_opening": {"it": "l'apertura del giornale di oggi non era stata fatta: la faccio ora",
                          "en": "today's journal opening had not run: running it now"},
    "auto.sealed": {"it": "chiusi in automatico: {dates}", "en": "closed automatically: {dates}"},
    "auto.unfinished": {"it": "chiusura automatica da completare: {dates}",
                        "en": "automatic close to finish: {dates}"},
    "auto.parallel_unchecked": {"it": "lavori paralleli non controllati", "en": "parallel work not checked"},
    "auto.parallel_merged": {"it": "{n} lavori paralleli riuniti", "en": "{n} parallel work items merged"},
    "auto.parallel_waiting": {"it": "{n} lavori paralleli in attesa", "en": "{n} parallel work items waiting"},
    "auto.pulled": {"it": "scaricati {n} commit da GitHub", "en": "{n} commits pulled from GitHub"},
    "auto.sync_failed": {"it": "allineamento con GitHub non fatto", "en": "GitHub sync not done"},
    "auto.remind_opening": {"it": "📓 L'apertura del giornale di oggi non è ancora stata fatta: va fatta adesso.",
                            "en": "📓 Today's journal opening has not run yet: it runs now."},
    # memory-context: files refused, unreadable, missing or cut ({reason} is a technical status)
    "memory.refused": {"it": "{name} rifiutato ({exc})", "en": "{name} refused ({exc})"},
    "memory.not_read": {"it": "{name} non letto ({reason})", "en": "{name} not read ({reason})"},
    "memory.cut_limits": {"it": "{name} tagliato ai limiti ({lines} righe / {bytes} byte)",
                          "en": "{name} truncated to limits ({lines} lines / {bytes} bytes)"},
    "memory.cut_budget": {
        "it": "{name} tagliato al limite di avvio di {budget} caratteri: caricate {kept} righe su {total}",
        "en": "{name} truncated to the session budget of {budget} characters: {kept} of {total} lines loaded"},
    # cloud_catchup (cloud session start)
    "cloud.intro": {
        "it": ("☁️ Sessione cloud: il giornale, la cattura della memoria e i lavori notturni restano sul Mac; "
               "lavora su questo branch di sessione e fai push, il Mac lo unisce a main."),
        "en": ("☁️ Cloud session: the journal, the memory capture and the night jobs stay on the Mac; "
               "work on this session branch and push it, the Mac merges it into main.")},
    "cloud.on_main": {
        "it": ("Questa sessione è su main: passa a un session branch (claude/...) prima di ogni commit; "
               "i branch delle sessioni precedenti non sono stati uniti."),
        "en": ("This session is on main: switch to a session branch (claude/...) before any commit; "
               "earlier sessions' branches were not merged.")},
    "cloud.no_branch": {
        "it": ("Nessun branch corrente (detached HEAD): i branch delle sessioni precedenti non sono stati uniti; "
               "lavora su un session branch."),
        "en": ("No current branch (detached HEAD): earlier sessions' branches were not merged; "
               "work on a session branch.")},
    "cloud.fetch_failed": {
        "it": ("Catch-up non possibile: il fetch di origin è fallito, quindi i branch delle sessioni precedenti "
               "non sono stati uniti; le loro note possono mancare qui."),
        "en": ("Catch-up not possible: fetching origin failed, so earlier sessions' branches were "
               "not merged; their notes may be missing here.")},
    "cloud.refused": {
        "it": ("Non uniti perché git ha rifiutato il merge: {refs}. Risolvi la causa e fai il merge a mano, "
               "oppure leggi le note con `git show <branch>:<path>`."),
        "en": ("Not merged because git refused the merge: {refs}. Fix the cause and merge it by hand, "
               "or read its notes with `git show <branch>:<path>`.")},
    "cloud.timed_out": {
        "it": "tempo scaduto; se git dice che index.lock esiste, cancella .git/index.lock e riprova",
        "en": "timed out; if git says index.lock exists, delete .git/index.lock and retry"},
    "cloud.late": {
        "it": ("Non uniti per mancanza di tempo all'avvio: {refs}; uniscili a mano con "
               "`git merge --no-edit <branch>`."),
        "en": ("Not merged for lack of time at session start: {refs}; merge them by hand with "
               "`git merge --no-edit <branch>`.")},
    "cloud.merged": {"it": "Uniti i branch delle sessioni precedenti: {refs}.",
                     "en": "Merged earlier session branches: {refs}."},
    "cloud.conflicts": {
        "it": ("Non uniti per un conflitto: {refs}. Le note di quella sessione sono sul suo branch; leggile con "
               "`git show <branch>:<path>` (es. `git show {first}:journal/...`)."),
        "en": ("Not merged because of a conflict: {refs}. The earlier session's notes are on that branch; "
               "read them with `git show <branch>:<path>` (e.g. `git show {first}:journal/...`).")},
    "cloud.nothing": {"it": "Nessun branch di sessioni precedenti da unire.",
                      "en": "No earlier session branch to merge."},
    # config texts used when the brain config sets none
    "config.reminder_text": {
        "it": "Hai aperto una nuova giornata? Non mi hai detto: 'Buongiorno, apriamo il giornale'?",
        "en": "Did you start a new day? You did not say: 'Good morning, let's open the journal'?"},
    "config.goal_question": {"it": "Qual è l'obiettivo della sessione di oggi?",
                             "en": "What is the goal of today's session?"},
}


def language(cfg: Any) -> str:
    """Effective language: "it" for "it" or an absent key, "en" for anything else."""
    if not isinstance(cfg, dict) or "conversation_language" not in cfg:
        return "it"
    return "it" if cfg["conversation_language"] == "it" else "en"


def text(key: str, cfg: Any, **values: Any) -> str:
    """The catalog text of `key` in the effective language, formatted with `values`."""
    return MESSAGES[key][language(cfg)].format(**values)


def config_text(cfg: Any, name: str) -> str:
    """journal.reminder_text / goal_question: the brain's own value wins, else the catalog."""
    journal = cfg.get("journal") if isinstance(cfg, dict) else None
    value = journal.get(name) if isinstance(journal, dict) else None
    if isinstance(value, str) and value.strip():
        return value
    return text(f"config.{name}", cfg)


def safe_config(event: Any = None) -> Dict[str, Any]:
    """The brain config for an error message; {} (Italian) when it cannot be read."""
    try:
        from brain_common import find_root, load_config
        return load_config(find_root(event if isinstance(event, dict) else None))
    except Exception:  # noqa: BLE001 - an error message never fails on its language
        return {}
