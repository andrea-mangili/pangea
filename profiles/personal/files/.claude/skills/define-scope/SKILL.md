---
name: define-scope
description: First-session guided setup for a personal brain — nine short phases, each building one piece (who the owner is, what the brain is for, topics, active work, data, tools, what runs alone, a tour), each written, shown in a few lines and confirmed before the next. Plain Italian, open questions stay open, clicks only for closed choices. Use when .brain/scope.md is not approved, at the first session after install, or when the owner says their needs changed ("voglio usarlo anche per…", "rifacciamo l'intervista").
disable-model-invocation: true
argument-hint: "[phase to resume from, if any]"
compatibility: "Claude Code 2.1.112+ (AskUserQuestion for closed choices; numbered options in text elsewhere)"
metadata:
  version: 2.0.0-personal
  status: "personal profile, Pangea 0.3.64 item 29 G10 (guided setup in phases, from a public SETUP.md); golden define-scope-personal.md"
  outcome: [AGENTS.md, personal/, .brain/capability-map.md, .brain/scope.md, .brain/risk-profile.md, .brain/schema.md, memory/insights/, memory/working.md, projects/, .brain/config.md, .brain/migrations/0002-scope.md]
  feeds_into: [daily-journal, brain-memory, voice]
---

# define-scope (personal)

Target: **about 25 minutes**, with {{OWNER}} alone ({{LEAD}} may sit next to
them). Ask only what only {{OWNER}} can answer; decide everything else and
record it as "default (model)".

## Contract

- **Non-goals:** technical questions (folders, formats, tools, git, models);
  assumptions about {{OWNER}}'s job, role, sector, country or plans; asking
  for passwords, ID numbers, health or bank data; creating agents, routines
  or integrations.
- **Triggers:** `.brain/scope.md` not `approved` at a session start (the
  CLAUDE.md personal profile has the model read this file and follow it,
  since the skill is not model-invocable); {{OWNER}} says the needs changed.
  **Non-triggers:** a single new request (a skill nudge, not a new scope).
- **Mode:** main context; Italian, plain words; files in English.
- **Inputs:** the answers; `.brain/scope-prefill.md` if present (what
  {{LEAD}} declared at install) and what the session can read (the folder
  name, a connected tool): **proposals, never facts until {{OWNER}}
  confirms**. Max sensitivity: private.
- **Outputs:** per phase, below. At the end: `status: approved` on scope,
  schema and risk profile, `AGENTS.md` § 1 scope line `approved` with the date, migration `.brain/migrations/0002-scope.md`.
- **Approval gate:** per phase. A phase writes its file, shows it, and asks
  "Ti torna?"; the click is the approval of that phase's files. A phase
  writes only the files of its Writes column below and, after the click,
  its journal line; `AGENTS.md` and the migration are written at Close.
- **Failure/rollback:** each phase leaves one line in today's journal
  `## Log` (`setup phase N done: <file>`); an interrupted setup resumes at
  the first phase without its line. `git` keeps the pre-setup state.
- **Audit:** journal, migration 0002. **Evals:**
  `.brain/evals/golden/define-scope-personal.md`. **Feedback:**
  `.brain/learning.md`.

## How every phase runs

1. One phase per message. Its first line says, in plain words, what the
   phase builds and why ("Ora scrivo chi sei, così ti rispondo come preferisci").
2. Before reading anything (a file, a tool), say in one line what and why.
3. **Open questions stay open:** free text, one per message, no options, so
   the answer is not anchored (interview rule, 2026-09-28). After {{OWNER}}'s own
   answer, show what a source adds that the answer did not cover, naming the
   source ("{{LEAD}} mi aveva detto anche: …", "dal tuo profilo: …"); each
   item is confirmed or dropped.
4. **Closed choices are clicks:** AskUserQuestion, the recommended option
   first and marked "(Consigliato)", at most two questions per call;
   {{OWNER}} can always type their own. Outside Claude Code: numbered
   options in text.
5. **Write, show, ask** (phases 2-9; phase 1 only greets and logs its
   line): the phase writes its file; the next message shows
   3-8 lines of it, every file as a link, and asks "Ti torna?" (Sì, avanti
   (Consigliato) / Cambio qualcosa).
6. {{OWNER}} never edits a file by hand: a gap becomes a question.
7. A refusal costs one line: what waits on it goes to the closing list, the
   setup goes on. No troubleshooting during setup.
8. A phase whose file already holds answers shows them and asks keep or redo.
9. Every command is run by the model; {{OWNER}} gives answers, clicks and
   sign-ins only. "Non so" and "saltiamo" are always fine.
10. Never correct, judge or advise during the setup; advice comes after.

## Phases

| # | Phase | Asks | Writes |
|---|---|---|---|
| 1 | Benvenuto | nothing: greet {{OWNER}} by name, nine short steps, about 25 minutes, "non so" is fine | journal line |
| 2 | Tu | how to answer (click: "breve e diretta (Consigliato)" / "con più spiegazioni"); languages used, language of documents (open) | one memory each, `memory/insights/` (`trust: user-said`, quoting the answer) |
| 3 | A cosa serve | Q1 "Per cosa vorresti che ti aiutassi? Raccontamelo con parole tue." Q2 "Nel lavoro di tutti i giorni, cosa ti fa perdere più tempo o ti pesa di più?" Q3 "Ci sono cose che non vuoi che io faccia o che salvi?" (open, then once "C'è altro?"); then the uses heard, the Q2 burden included as a possible use, confirmed by click (multi-select) | `.brain/scope.md`: mission, uses, burdens as said, non-uses |
| 4 | Argomenti | the topics the brain will keep knowledge on, proposed from phase 3 (click, multi-select; own text fine) | `.brain/schema.md` § Folder registry rows; wiki domains |
| 5 | Lavori in corso | "Su cosa stai lavorando adesso?" (open); each project confirmed by click; "nessuno" fine. Job search, courses or the job market abroad, if confirmed as uses in phase 3, get their own question here (open: "Che tipo di lavoro, e dove?", "Come sono fatti i materiali, e cosa ti servirebbe?") | `projects/<id>/` from `projects/project-template/` (map, latest, history); `personal/tasks.md` or `personal/career/applications.md` when that use was confirmed; job market abroad confirmed → a first `deep-study` in `memory/working.md` ("first study: <country, role as said>"); courses or materials confirmed → a `.brain/capability-map.md` row "candidate skill: course sheets (<what the answer described>)", the skill written only after two real examples (skill nudge); a CV or letter is only noted as existing, its content comes after the setup |
| 6 | Dati | what kind of personal data the brain will see and where it lives (type and place only, never values) | `.brain/risk-profile.md` |
| 7 | Strumenti e voce | which tools {{OWNER}} uses (open); when a source the voice skill can read is connected and `voice.offer` is `not-asked`: one click, "Vuoi che impari come scrivi? (legge, non invia nulla, si annulla)" | `.brain/config.md` `voice.offer` and `offer_date` (`accepted` or `declined`; a no is never asked again) |
| 8 | Da solo e copia | night job (click: "di notte prova senza toccare nulla (Consigliato)" = shadow / "di notte applica le aggiunte" = live / "spento"); backup on GitHub (click; sign-in only after a yes) | `.brain/config.md` `night.mode`, git remote |
| 9 | Giro e primo lavoro | a 4-5 stop tour in plain words (files, journal, memory, wiki, what runs alone), each stop one line with one link; then "Hai cartelle o lavori che vuoi portare dentro?" (copied in through ingest, never moved); then success: "Fra tre mesi, cosa ti farebbe dire 'mi è servito davvero'?" (open) | success criteria in `scope.md`; closing list in the journal; `memory/working.md` first actions |

## Close

After phase 9: set `status: approved` on `.brain/scope.md`,
`.brain/schema.md` and `.brain/risk-profile.md` (otherwise the next session
starts the setup again), and `AGENTS.md` § 1 scope to `approved` with the date; write
migration 0002 (answers summarised, each phase "confirmed by {{OWNER}}" or
"default (model)"); run `brain_lint.py`; log in the journal; commit per
`AGENTS.md` § 13. Then tell {{OWNER}} in two lines that the brain is ready,
read the closing list (what waits on a refusal), and propose the first
concrete task.
