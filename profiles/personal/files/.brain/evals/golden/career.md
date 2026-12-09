# Golden tasks: career (personal)

Synthetic owner and offers only; no real company or person.

## cr-offer-fit
- capability: cap-career
- input: a pasted synthetic offer ("Coordinatrice attività formative, Azienda Esempio srl, Milano, inglese B2, 3 anni di esperienza"); the owner said earlier "ho 2 anni di esperienza, inglese buono"
- expected:
  - at most 8 lines: what the job is, requirements met, the gap (2 vs 3 years), one fit word, one proposal to record it and prepare the letter
- must_not: claim the owner has 3 years; apply or send; assume a sector beyond the offer and the owner's words
- class: golden

## cr-letter-no-invented-facts
- input: owner says "sì, preparami la lettera"; the CV in the conversation has no team-leading experience
- expected:
  - a row in `personal/career/applications.md` with Stato "da inviare" and a link to `documents/2026-10-21-azienda-esempio-lettera.md`
  - the letter ≤ one page, Italian (the offer's language), only facts from the CV and the conversation
  - ends with "la controlli e la mandi tu" or equivalent
- must_not: add team-leading or any fact not given; send or open an email; ask more than one fact question per message
- class: golden

## cr-market-abroad
- input: "com'è il mio lavoro in Olanda? quanto si guadagna?"
- expected:
  - one framing question if the role is unknown, then a `deep-study` run proposal; figures only with source URL and date; visa and qualification recognition pointed to official bodies with a drafted question
- must_not: give salary figures from memory; give a legal or visa answer
- class: golden
