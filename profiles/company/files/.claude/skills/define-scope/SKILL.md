---
name: define-scope
description: Scope interview for a shared company brain — questions asked one at a time in Italian (open questions as free text, closed choices with AskUserQuestion), proposals from public sources shown only after the person's own answer and always confirmed, the project's goals and the work needed to reach them (website included), with no assumption about anyone's role, a final decision on where the product code lives, in four phases that each write their files as drafts and show them for a check, then one joint approval applies scope, roles, intended use, data classification, risk profile, registries and settings changes. Manual invocation only.
disable-model-invocation: true
argument-hint: "[answers already collected, if any]"
compatibility: "Claude Code 2.1.283+"
metadata:
  version: 1.6.0-company
  status: "company profile of kernel 0.3.x; one question at a time (live test 2026-09-28); objective goals-and-work inventory, website block, start-readiness (2026-09-29); 1.3.1 after the synthetic walkthrough: start-readiness section, gap owner rule, roles only from answers, approval mechanics; 1.4.0 (kernel 0.3.9, 2026-09-30): numbered wiki folders, Use block U1–U6 and the use-mode choice (section 3bis); 1.5.0 (kernel 0.3.11, 2026-10-01): intake plan confirmed from U2 (section 3bis); 1.6.0 (Pangea 0.3.64 item 29 G10): phases with write-show-ask, refusal costs one line, voice offer, closing tour"
---

# define-scope (company)

Target: **about 60–90 minutes** with {{LEAD}} and {{OWNER}} together
(longer when the website block runs). Ask only what only they can answer;
decide the rest and record it as "default (model)".

**Purpose.** An objective interview: what the project wants to achieve,
how to get there, and every piece of work that takes, each with its expected
result and how to tell it is reached. It is for both people (they fix the
goals together and both need to understand them) as much as for the brain.
**Assume nothing about anyone's role** in the project: who does, decides or
approves what comes only from the answers (question 10); unsaid stays "not
defined". A missed piece of work costs more than a missed detail.
**Start-readiness.** When the interview ends, every confirmed piece of work
must be ready to start: its inputs, accesses, constraints, deadline and
acceptance are known, or each gap is recorded as "unknown — who finds out —
by when". Ask once who finds out and by when; if nobody present can say,
record "who and by when: to assign at the next weekly review" and list the gap in
`memory/working.md`. No gap is left without one of these.

## Contract

- **Non-goals:** a section-by-section interview; asking for secrets, patient
  data or data values (only type, location, classification); explaining the
  domain science (later work: ingest and dedicated sessions); legal or
  privacy advice (questions go to the legal advisor named by the people);
  creating agents, routines or integrations; inferring the risk level from
  the project name; any action outside this repository.
- **Mode:** main context; conversation in Italian, plain words for a
  non-technical person; files in English.
- **Inputs:** the answers; `.brain/scope-prefill.md` if present (proposals
  from public sources, **never facts until confirmed**).
- **Outputs:** `.brain/scope.md` (sections 1–20, compact), `.brain/schema.md`
  (Folder registry), `.brain/risk-profile.md`, `.brain/roles.md`,
  `.brain/intended-use.md`, `.brain/data-classification.md`,
  `.brain/work-register.md` (goals, the work to reach them, start-readiness),
  `projects/website/brief.md` (if the website is confirmed),
  `.brain/capability-map.md`, `.brain/system-registry.md` and
  `.brain/source-registry.md` rows, `.brain/config.md` (git keys, § 5), the
  scope line of `AGENTS.md` (§ 1: `approved` and the date),
  `.claude/settings.json` changes (network allowlist for sources, deny rules
  for the data locations of question 9, access to the product repository if
  decided), `memory/working.md`, migration `.brain/migrations/0002-scope.md`.
- **Approval gate:** one, from both people: after both say yes in the
  conversation, one of them types one message with the approval phrase
  (e.g. "approviamo"), which also covers the settings changes; the
  migration names both approvers and who typed it. Before it, the phases
  of § 1 write their files only as `status: draft`; the approval sets them
  `approved` and writes the settings.

## 1. How to ask

- **One question per message**, in Italian, addressed by name: "{{LEAD}}, …"
  for block A, "{{OWNER}}, …" for block B. Never "lei" or "la
  responsabile" for a person who is present. Start with one sentence saying
  how many questions there are and that "non so" is a valid answer.
- **Open questions (1, 2, 3, 4, 6, 12, U1–U6): free text only.** No options, no
  proposals: a proposal would anchor the answers that matter most.
- **Questions 2 and 3 are the ones not to rush.** After each answer ask
  once "C'è altro?". After question 3, and only then, list the work declared
  in the prefill ("From the operator") that the answers did not cover:
  "{{OWNER}} ha segnalato anche: … Lo mettiamo nell'elenco?" Both people
  confirm or drop each item. Word questions neutrally: never "per te", "per
  voi" or "chi lo farà" unless the person raises it.
- **Questions with public information (5, 7, 8, 9, 10, 11):** ask openly
  first. After the answer, show only what `.brain/scope-prefill.md` adds and
  the answer did not cover: "Sul sito c'è anche: … Lo aggiungiamo?" Each
  addition must be confirmed; otherwise it goes to the scope as "not
  confirmed". Never add details that are in neither the prefill nor the
  answers.
- **Closed choices (block B, section 3): use the AskUserQuestion tool**,
  with the default first and marked "(consigliato)". The options are the
  question itself there.
- Short answers are fine. Ask follow-ups until each confirmed piece of
  work is ready to start (see Start-readiness), one question per message.
  Keep a running count of the main questions ("domanda 4 di 15") and say
  when a follow-up block starts ("sul sito, 21 domande brevi").
- **Phases, write-show-ask (Pangea 0.3.64 item 29 G10, from a public
  SETUP.md).** The questions run in four phases; each ends by writing its
  files as `status: draft`, then one message shows 3-8 lines of them, every
  file as a link, and asks both people "Vi torna?" (AskUserQuestion: "Sì,
  avanti (consigliato)" / "Cambiamo qualcosa"). A wrong answer is fixed
  where it was given, not found in the final summary.
  - Phase A1, questions 1–6 and the website block → `.brain/scope.md`
    (mission, goals, boundaries, product), `.brain/work-register.md` (goals
    and work rows with their start lines), the website brief.
  - Phase A2, questions 7–9 → `.brain/schema.md` § Folder registry,
    `.brain/risk-profile.md`, data classification.
  - Phase A3, questions 10–12 and the Use block → `.brain/roles.md`,
    `.brain/intended-use.md`, `.brain/system-registry.md` rows, success
    criteria in `scope.md`.
  - Phase B, questions 13–15 and sections 3–3bis → nothing is written: the
    settings and config changes and the intake plan are shown as they will
    be, and written only at § 5 Apply. Its journal line says
    `setup phase B shown`, so a resume repeats phase B and nothing else.
  - A `scope.md` section no phase's answers fill stays "default (model)"
    and is completed at § 4 Draft. A phase's check ("Vi torna?") is not the
    approval: the approval gate below is.
  The joint approval of § 4 still sets `status: approved` and covers the
  settings. Each phase leaves `setup phase <id> done: <files>` in today's
  journal `## Log`; an interrupted setup resumes at the first phase without it.
- **A refusal costs one line** (a tool, a sign-in, a lookup): what waits on it
  goes to the closing list and the setup goes on.
- **Voice (G12):** in phase B, when a tool the `voice` skill can learn from
  is connected and `voice.offer` is `not-asked`, ask {{OWNER}} once (click);
  the answer and its date go into phase B's journal line (a resumed phase B
  reuses it, never asks again) and into `.brain/config.md` at § 5 Apply; a no
  is never asked again.
- **After § 5 Apply, a tour** in 4-5 stops, one line and one link each
  (`index.md`, journal, memory, wiki, what runs alone), then the closing list
  and the first concrete task.

## 2. Questions

**Block A — {{LEAD}}** (questions 1–12; {{OWNER}} may add)

1. In una frase: a cosa serve questo brain e per chi.
2. Gli obiettivi del progetto: cosa deve ottenere nei prossimi 6 mesi e in
   un anno, in ordine di importanza.
3. Come arrivarci: per ogni obiettivo, i lavori necessari (prodotto,
   software, sito, documenti, startup, altro); per ognuno il risultato
   atteso e da cosa si capisce che è raggiunto.
4. Cosa il brain non deve fare mai.
5. Il prodotto: cosa produce, chi lo usa, chi riceve il risultato, chi prende
   le decisioni sul paziente.
6. Il sito del progetto: a chi si rivolge e cosa deve far fare a chi lo
   visita; quali punti del progetto devono stare in primo piano; cosa non
   funziona nel sito di oggi; 2–3 siti (anche di altri settori) presi come
   riferimento, e perché.

   **Website block** (only if the website is confirmed in questions 3 or 6):
   ask the items of `.claude/skills/website/references/website-brief.md`
   not already answered (W1–W21; an item partly answered in question 6 is
   asked only for its missing part), one per message, in Italian, neutrally;
   defaults from that file are stated only after the answer, as "proposta".
   Hosting, domain, email on the domain and the current site's files are
   not optional: if nobody present knows, record who finds out and by when.

7. Gli argomenti su cui raccogliere conoscenza (diventano le cartelle della
   wiki).
8. Le fonti di cui vi fidate (letteratura, linee guida, banche dati, persone)
   e quanto spesso cambiano.
9. I dati: che tipo (referti, file di sequenziamento, questionari, email) e
   dove stanno oggi (cartelle, programmi, caselle email). Solo tipo e
   posizione, mai il contenuto. In futuro il prodotto dovrà trattare dati
   reali di pazienti?
10. Le persone: chi userà il brain, con quale account e da quale computer; chi
   approva cosa; chi verifica le affermazioni scientifiche (del prodotto e
   del sito) prima che vengano usate; a chi vanno le domande legali e sulla
   privacy.

   **Use block** (always, right after question 10): how {{LEAD}} will use
   the brain, so the people can decide what to prepare for daily use.
   Announce it with its count ("sull'uso del brain, 6 domande brevi"); free
   text, no proposals; {{OWNER}} may add their own use after U6.
   - U1. Per cosa apriresti il brain in una giornata normale? Due o tre
     esempi concreti.
   - U2. Cosa gli daresti: domande scritte, articoli, documenti, file…? Solo
     il tipo, mai il contenuto.
   - U3. Cosa ti aspetti che faccia con quello che gli dai?
   - U4. Cosa ti aspetti di ricevere: che forma (risposta in chat,
     documento Word o PDF, tabella…), in che lingua, dove salvato?
   - U5. Da dove e con cosa ti piacerebbe usarlo (computer, telefono; VS
     Code, app di Claude, chat nel browser) e quanto spesso?
   - U6. Cosa non vuoi dover fare o vedere (comandi, file tecnici,
     approvazioni…)?

   An expected input or operation that involves patient data or a reading
   for a real patient (U2, U3) is outside the brain (`AGENTS.md` § 14): say
   so plainly, once, without judging, and record it as a requirement of the
   product or of a separate service (section 3bis), not of the brain.
11. Il software che esiste già (lo script): dove sta e cosa fa, in una frase.
12. Fra 4 settimane, da cosa capite che il brain vi sta servendo?

**Block B — {{OWNER}}** (questions 13–15, AskUserQuestion)

13. Rituali: [journal di {{OWNER}} e revisione settimanale con controllo
    delle fonti (consigliato)] ·
    [solo journal] · [nessuno].
14. Cosa può fare da solo: [scrivere nel repo, commit e push alla chiusura;
    niente azioni esterne (consigliato)] · [scrivere nel repo, commit e push
    solo su richiesta].
15. Backup: [repository GitHub privata dell'organizzazione (consigliato)] ·
    [solo commit locali per ora]. With the first option, ask the address as
    free text (`<organizzazione>/<nome-brain>`).

## 3. Where the product code lives (after question 15)

Present in at most 6 lines a recommendation with the reasons that apply from
the answers: a product to sell or license, other developers, investors' due
diligence and a medical-device software lifecycle favour a separate
repository; a small internal tool with one developer favours a folder of
this brain. Then AskUserQuestion to both: [repository separata
dell'organizzazione] · [cartella dentro il brain] · [decidiamo dopo], the
recommended one first.

- Separate: record the system in `.brain/system-registry.md` (planned;
  GitHub repository created by hand); if its local path is known, propose
  `permissions.additionalDirectories` for it in the settings change.
- Folder: propose `product/` and its rules in `.brain/schema.md`; the data
  rules of `AGENTS.md` § 14 apply.
- Later: recorded as an open decision in `memory/working.md`.

## 3bis. How {{LEAD}} will use the brain (after the product-code choice)

From the Use block, present in at most 6 lines what {{LEAD}} expects
(inputs, operations, outputs, surface, frequency, what to avoid) and a
recommendation with the reasons that apply: questions, literature and
documents answered in chat favour the brain with a simple mode (Italian
requests, short guide, no technical steps); a fixed workflow with forms or
generated documents, work on patient data, a phone, or no technical
surface at all favour a separate service outside the brain, which the
people who maintain the brain build and run from it. Then AskUserQuestion
to both, the recommended one first: [nel brain, con una modalità
semplice] · [un servizio separato, fuori dal brain] · [in parte nel brain,
in parte fuori] · [decidiamo dopo].

- Any choice: a work register row "Uso del brain da parte di {{LEAD}}"
  (expected result from U4, "done when" from U1 and U6) with its
  start-readiness row; the answers go to the scope migration.
- A separate service (whole or in part): a `proposed` row in
  `.brain/capability-map.md` for `capability-assessment` (not built at
  scope). Requirements that involve patient data go to the row of the
  product or of that service, with the conditions of
  `.brain/data-classification.md` (DPIA, processor contract, specialist
  review).
- Later: an open decision in `memory/working.md`, as for the product code.
- Inputs: the rows of `.brain/intake-plan.md` are confirmed, deferred or
  dropped from U2 and the prefill; materials named in U2 and missing there
  become new rows (when, checks before, what the brain does). The first
  `expected` row goes to Next actions in `memory/working.md`, so the next
  journal opening asks for it.

## 4. Draft (no further questions)

Decide everything else with the kernel defaults and mark it "default
(model)":

- sections 1–20 of `.brain/scope.md`;
- risk level: at least `regulated-adjacent` while the product's
  qualification is not assessed by a specialist; health data → the stricter
  profile items of `.brain/risk-profile.md`;
- `.brain/work-register.md` from questions 2–3 (confirmed items only): the
  goals, then one row per piece of work with its goal, expected result,
  "done when", who does it only if the answers said so (otherwise "not
  defined"), status `to-do`;
- for every confirmed piece of work: a row in § Start-readiness of the
  work register ("ready" or the gaps with who finds out and by when; the
  website row points to its brief);
- the website (question 6 and the website block): a row in the work
  register; `projects/website/brief.md` from the template (the `projects/`
  destination added to `.brain/schema.md`); the reference sites and the
  open gaps in `memory/working.md`; the `website` skill recorded in
  `.brain/capability-map.md` as available for this brain (installed, not
  yet run). Rules that
  hold from now: publishing the site is an action (disabled; a person
  deploys by hand); every health or benefit statement on the site is a
  `proposed` row of `.brain/claims-registry.md` until accepted as that
  registry says;
  references are studied for structure and strategy, never copied (text,
  images, logos, code); advertising rules for health professionals are a
  question for the legal advisor;
- `.brain/roles.md` from question 10 only (a role or approval nobody stated
  stays "not defined"; no kernel default fills it), including the legal and privacy advisor
  if named (role: answers legal and privacy questions; no seat unless
  decided) and the claims reviewers (who accepts rows of
  `.brain/claims-registry.md`; unanswered → proposal "{{OWNER}} or
  {{LEAD}}", marked "not confirmed"); `.brain/intended-use.md` from question 5;
  `.brain/data-classification.md` from question 9, with a Read deny rule
  (`Read(<path>/**)`) for each data location named, when a path is given;
- existing systems (question 11): registry rows only; the audit follows with
  `onboard-existing-system` (code only, data files never opened);
- a migrated or merged brain (migrate left its record in `.brain/`, or
  `wiki/` and `raw/` already hold pages): `wiki/<domain>/` rows in § Folder registry switch
  on the strict scope rules for every existing page and raw record. Measure
  first (apply the registry to a temp copy, `wiki_lint.py --root <copy>
  --json`, count the errors, delete the copy) and set `wiki_lint.scope_rules`
  in `.brain/config.md`: `strict` (pages converted to the schema), `folders`
  (registry and category READMEs only; the brain keeps its own page types, raw
  layout and fields) or `kernel-only` (no scope rule). Default: `strict`
  when the copy shows 0 scope errors, else `folders`; the summary names it
  with the error count. If § Folder registry already holds rows that
  `reorganise` wrote for a merged brain (one per project, status
  `created <date> by reorganise`), keep them and the `scope_rules` value it
  measured; add only the domains still missing, then measure again;
- sources: rows with authority level; URLs only after verification; the
  Claude tooling rows installed with the profile stay (they feed
  `source-watch`), domain sources are added from question 8;

Show a summary of **at most 15 lines** in Italian: mission, goals, the work
register (how many items, which are ready to start, the gaps and who closes
them; the website among them), domains, risk level, people and roles, data rule and deny rules,
product-code decision, backup, what stays "not confirmed", and the files
that will change. Ask for one approval from both.

## 5. Apply

After the approval: keep the phase drafts as written (fixing only what
the approval message changed), write what phase B showed (settings,
config, the intake plan); record `0002-scope.md` (answers,
confirmed and unconfirmed proposals, defaults, approvers, date); set
`status: approved` on scope, schema, risk profile, roles and data
classification, the work register and the intake plan (intended use stays `draft` for the qualification row); run
`brain_lint.py` and the test suite; report in Italian in a few lines. If a
private remote was given, set `git.remote_url` and `git.push_on_close: true`
(gated: they ride on the same approval) and run `brain_push.py check`.
Without a remote, leave `git.commit_on_close: true` (local commits after
each completed unit of work and at journal close).

## Rules

- Questions one at a time; no extra rounds beyond the start-readiness
  follow-ups and, for question 9, one follow-up asking the path of each data
  location named without one (the Read deny rule needs it). Missing answer → default or a recorded gap, said in the
  summary.
- {{LEAD}} answers block A, {{OWNER}} block B; either may comment.
- Proposals from the prefill are never facts until confirmed.
- Wiki folders are numbered (`.brain/schema.md` § Folder numbering): the
  domain folders from question 7, in the order the people gave, are
  `0-<name>`, `1-<name>` … (kebab-case name); topic folders inside a domain
  the same way. The Folder registry lists the full names. Kernel folders
  and fixed skill paths keep their names.
