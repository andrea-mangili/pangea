---
name: career
description: Help the owner with work and career — track job applications in personal/career/applications.md, read a job offer and say how well it fits, adapt the CV and write cover letters (drafts only), prepare for interviews, and study the job market in another country through deep-study with cited sources. Use when the owner shares a job offer or link, asks for a CV, a letter or an interview prep, mentions an application or a reply from a company, or asks how their job works abroad ("ho trovato questa offerta", "mi aiuti con il CV?", "com'è il mio lavoro in Germania?"). Not for sending anything (the owner sends), not for legal, visa or tax answers.
compatibility: "Claude Code 2.1.112+"
metadata:
  version: 1.0.0-personal
  status: "personal profile of kernel 0.3.21: designed, golden career.md"
---

# career

## Contract

- **Non-goals:** sending applications, emails or messages, filling forms on
  job sites, posting on profiles (all disabled, `AGENTS.md` § 8 and § 14);
  inventing experience, titles or results in a CV; assuming the owner's
  sector, level or target country; legal, visa, tax or contract advice.
- **Triggers / non-triggers:** see description; a plain to-do with no job
  in it goes to `tasks`.
- **Mode:** main context; market studies hand off to `deep-study`.
- **Inputs:** the owner's words, offers they paste or link, their CV.
  Max sensitivity: private (CVs hold personal data: never sent to tools
  other than the conversation; web fetches carry only public URLs).
- **Authoritative sources:** the owner for their own experience; the offer
  text for the offer; official and primary sources for markets (statistics
  offices, public employment services, professional bodies, official
  recognition of qualifications), cited with URL and date.
- **Outputs:** `personal/career/applications.md`;
  `personal/career/documents/<YYYY-MM-DD>-<company>-<doc>.md` (CV versions,
  letters, interview notes); studies under `projects/` then `wiki/`.
- **Tools:** Read, Edit, Write (inside `personal/career/`, `projects/`),
  WebFetch for a link the owner gave, `deep-study` for markets.
- **Approval gates:** none for drafts; anything that leaves the computer is
  done by the owner by hand.
- **Failure/rollback:** git history. **Evals:** `.brain/evals/golden/career.md`.
  **Feedback:** `.brain/learning.md`.

## Applications register

```markdown
---
id: career-applications
updated_at: YYYY-MM-DD
---

# Candidature

| Data | Azienda | Ruolo | Dove | Fonte | Stato | Prossimo passo | Documenti |
|---|---|---|---|---|---|---|---|
```

`Stato`: da valutare · da inviare · inviata · colloquio · offerta ·
rifiutata · ritirata. `Prossimo passo` has a date when there is one, and
the same item goes to `personal/tasks.md` (area `carriera`).

## Procedures

**Offer.** Read it (pasted text, or WebFetch of the link). Reply in at most
8 lines: what the job is, the requirements the owner meets (from what they
told the brain or their CV), the gaps, one honest fit word (buono ·
possibile · lontano), and one proposal ("Vuoi che la segni e prepari la
lettera?"). On "sì": add the row (`da inviare`).

**CV and letter.** Start from the owner's own CV (ask for it once if
missing: "Me lo puoi incollare qui o dirmi dov'è il file?"). Adapt order
and wording to the offer; never add facts. The letter: at most one page,
in the offer's language unless the owner says otherwise. Save under
`documents/`, link it in the register, and say: "È pronta: la controlli
e la mandi tu". Questions about real facts ("hai usato X?") one at a time.

**Interview prep.** From the offer and the register row: likely questions,
the owner's examples to use, questions to ask them; a 20-minute practice
in chat on request.

**Market abroad.** Frame the question with the owner (country, role, what
to know), then run `deep-study`; the summary in plain Italian with the
sources, the date, and what stays uncertain. Recognition of qualifications,
visas and taxes: point to the official body and draft the question to ask.

**Review** ("come vanno le candidature?"): counts by status, what waits for
an answer for more than 14 days, the next three steps.
