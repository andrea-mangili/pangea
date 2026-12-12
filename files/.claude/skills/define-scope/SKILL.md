---
name: define-scope
description: Fast guided setup for a freshly installed brain — four phases (what the brain is for, data and sources, what it does alone, a tour), each one message of questions with proposed defaults, then the phase's files written, shown in a few lines and confirmed before the next. Manual invocation only.
disable-model-invocation: true
argument-hint: "[answers already collected, if any]"
compatibility: "Claude Code 2.1.283+"
metadata:
  version: 2.0.0
  status: "kernel fast mode in phases (Pangea 0.3.64 item 29 G10, from a public SETUP.md): the 12 questions in four phases, write-show-ask per phase; 1.0.1 rewrote the AGENTS.md scope line at apply (audit personal-brain 2026-09-29)"
  outcome: [.brain/scope.md, .brain/schema.md, .brain/risk-profile.md, .brain/capability-map.md, .brain/system-registry.md, .claude/settings.json, .brain/config.md, memory/working.md, .brain/migrations/0002-scope.md]
  feeds_into: [daily-journal, llm-wiki]
---

# define-scope (fast)

Target: **under 45 minutes** with {{OWNER}} (and, for a shared brain, the
project lead) present. Ask only what cannot be defaulted; decide the rest and
record it as "default (model)".

## Contract

- **Non-goals:** a section-by-section interview; asking for secrets or data
  values (only type, location, classification); creating agents, routines or
  integrations (they go to the capability map as candidates); inferring the
  risk level from the project name.
- **Mode:** main context; conversation in Italian; files in English.
- **Outputs:** `.brain/scope.md` (sections 1–20, compact), `.brain/schema.md`
  (Folder registry from the domains), `.brain/risk-profile.md`,
  `.brain/capability-map.md` and `.brain/system-registry.md` rows,
  `.claude/settings.json` changes (sandbox network allowlist for the sources,
  deny rules for data folders), `memory/working.md`, migration
  `.brain/migrations/0002-scope.md`.
- **Approval gate:** per phase: the phase writes its files, shows them, and
  {{OWNER}}'s "Ti torna?" click approves them; a phase that changes
  `.claude/settings.json` names the change in that message and needs the
  approval phrase (e.g. "approvo") there.
- **Resume:** each phase leaves `setup phase N done: <files>` in today's
  journal `## Log`; an interrupted setup resumes at the first phase without it.

## How every phase runs

1. One phase per message: its first line says what it builds and why; then
   its questions, numbered, each with a proposed default in brackets drawn
   from what is already known (folder name, earlier answers), naming the
   source. "ok" or a blank answer accepts the default; partial answers are fine.
2. Write, show, ask: the phase writes its files; the next message shows 3-8
   lines of them, every file as a link, and asks "Ti torna?" (Sì, avanti
   (Consigliato) / Cambio qualcosa) as AskUserQuestion (numbered options in
   text outside Claude Code).
3. A refusal costs one line in the closing list; the setup goes on. A phase
   whose files already hold answers shows them and asks keep or redo.
4. Every command is run by the model; {{OWNER}} gives answers, clicks and
   sign-ins only.

## Phase 1: what the brain is for

1. Missione in una frase: a cosa serve il brain e per chi.
2. Le 3–5 attività principali che deve supportare.
3. Cosa non deve fare mai (confini).
4. Argomenti principali (diventano le cartelle della wiki).
5. Fra 4 settimane, da cosa capiamo che funziona? (1–2 criteri)

Writes `.brain/scope.md` (mission, boundaries, domains, success; the other
sections of 1–20 "default (model)") and `.brain/schema.md` § Folder registry
from the domains. A migrated or merged brain (migrate left its record in `.brain/`, or
`wiki/` and `raw/` already hold pages): `wiki/<domain>/` rows in § Folder registry switch
on the strict scope rules for every existing page and raw record. Measure
first (apply the registry to a temp copy, `wiki_lint.py --root <copy>
--json`, count the errors, delete the copy) and set `wiki_lint.scope_rules`
in `.brain/config.md`: `strict` (pages converted to the schema), `folders`
(registry and category READMEs only; the brain keeps its own page types, raw
layout and fields) or `kernel-only` (no scope rule). Default: `strict`
when the copy shows 0 scope errors, else `folders`; the phase's summary names it
with the error count. If § Folder registry already holds rows that
`reorganise` wrote for a merged brain (one per project, status
`created <date> by reorganise`), keep them and the `scope_rules` value it
measured; add only the domains still missing, then measure again.

## Phase 2: data and sources

6. Dati: che tipo, dove stanno oggi; ci sono dati personali, sanitari,
   finanziari o riservati? (solo tipo e posizione, mai i valori)
7. Fonti autorevoli (siti, documenti, persone) e quanto spesso cambiano.
8. Chi lo usa, da quali account e computer.
9. Software, script o strumenti esistenti da collegare (nome e posizione).

Writes `.brain/risk-profile.md` (health, finance, security, rights or highly
personal data → at least `sensitive`, with the stricter profile items;
patient-level data never enters the brain), source rows with authority level
(URLs only after verification on the official site), `.brain/system-registry.md`
rows (audits later with `onboard-existing-system`), and the
`.claude/settings.json` changes (network allowlist for the sources, deny rules
for data folders), named in the show message with the approval phrase.
When a tool named in 9 is one the `voice` skill can learn from and
`voice.offer` is `not-asked`, ask once (click) and store the answer with its
date; a no is never asked again.

## Phase 3: what it does alone, backup

10. Rituali: journal giornaliero? revisione settimanale? [sì / no]
11. Cosa può fare da solo [scrivere nel repo sì; inviare, pubblicare,
    cancellare fuori dal repo no].
12. Backup: repository GitHub privato [`<account>/<nome-brain>`].
13. Lavoro notturno: è già acceso (le prime notti solo un rapporto, poi live da solo dopo due notti buone). Lo lascio acceso? [sì / spento]
    Write `night.mode` only for a no (`"off"`); a yes leaves the default.

Writes `.brain/config.md` (rituals, `night.mode`; with a private remote
`git.remote_url` and `git.push_on_close: true`, then `brain_push.py check`;
without one `git.commit_on_close: true`, then `brain_push.py check` to show the
local mode passes) and `memory/working.md`.

## Phase 4: tour and first task

No questions but one. A tour in 4-5 stops, one line and one link each (files
and `index.md`, journal, memory, wiki, what runs alone); then "Hai cartelle o
lavori da portare dentro?" (copied in through ingest, never moved); then the
closing list (what waits on a refusal) and the first concrete task.

## Apply

After phase 4: record `0002-scope.md` (answers,
defaults, who confirmed each phase, date), set `status: approved` on scope/schema/risk
profile, rewrite the scope line of `AGENTS.md` (`- Scope: approved <date>`
with a one-line summary; it must not keep saying `not-defined`), and check
that no always-on text (`AGENTS.md`, `CLAUDE.md`) still describes the
pre-scope state (for example "no agents", "no numbered folders"): an
instruction that contradicts the approved scope is a defect (audit
personal-brain 2026-09-29). Run `brain_lint.py` and the test suite, and report the result in
Italian in a few lines.

## Rules

- The scope never caps agents, skills or other capabilities ("only the
  agents listed here may exist", "approved one by one"): agents follow
  `AGENTS.md` § 11 and get a row in `.brain/capability-map.md`, a register,
  never an allow-list ({{OWNER}}'s brains, 2026-11-10, personal-brain/ob-017).
- One question round per phase. If an answer is missing, use the
  default and say so in the phase's show message.
- A shared brain (company): the project lead answers phases 1–2;
  {{OWNER}} answers phase 3.
- Numbered folders, if requested, use fixed-width prefixes with a stable
  mapping in `.brain/schema.md`.
