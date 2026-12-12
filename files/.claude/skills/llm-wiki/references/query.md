# Query procedure

1. Read `wiki/index.md` first; open the relevant pages; follow links.
2. For each claim you intend to use, trace it to the page's `sources:` and, when
   precision matters, to the `raw/` item itself.
3. Weigh status: `canonical` > `validated` > `emergent`; flag `deprecated`,
   stale (`review_due_at` past) or inference-only claims.
4. Answer in Italian with citations as repository paths
   (`wiki/<page>.md`, `raw/<source>`). Separate facts, interpretation and
   inference. A fact that moves (a date, a price, a version, a status)
   carries the date of the page or source it came from. When two pages
   disagree on it, the newer one leads and both are named with their dates,
   so the older can be corrected (Pangea item 29 G11, from a public query).
5. Distinguish:
   - **absence of evidence** — "La wiki non contiene informazioni su X";
   - **negative evidence** — "La fonte S afferma che non X";
   - **insufficient/conflicting evidence** — say so; abstain if needed.

   Say what you searched exactly as the tool calls show it: name a folder as
   searched only if it exists and a call covered it. If `raw/` (or any folder
   you would mention) is missing, say "`raw/` non esiste" instead of "ho
   cercato anche in `raw/`": a search of a missing folder is not evidence
   (PB4 plugin-eval runs of 2026-09-29, 11:03 UTC and 18:52 local).
6. **Filing back** (Gist: good answers can become pages): if the answer is a
   valuable synthesis, propose it as a new `emergent` page with `sources:`
   listing the pages/raw items used (and `inference` where applicable). Write it
   only after {{OWNER}} agrees; update index and log
   (`## [YYYY-MM-DD] query-filed | <page-id>`).
7. Never answer from `memory/` as if it were wiki knowledge; memory can point to
   pages but is not a source of facts.
8. **Gap analysis** (gbrain `think`; migration 0018): end every answer with
   a short section "Cosa la wiki non sa", listing only what this query
   actually hit:
   - parts of the question with no page (absence of evidence);
   - pages used whose `review_due_at` is past, or whose claim rests only on
     `inference`;
   - pages that contradict each other on the point;
   - a `raw/` source cited by a page but newer in `raw/` than the page.

   Each gap ends with its proposed next step and bucket (`.brain/memory-policy.md`
   § 9): ingest a named source or update a page (**auto-apply**, done after
   the answer and logged), or **ask {{OWNER}}** (a preference they never stated,
   an action outside the repository). Nothing is fetched or written by this
   step. "Nessuna lacuna trovata per questa domanda" is a valid section.
9. Close with one line `Controllato:` (in the answer's language): the pages
   and files opened and the searches run, as the tool calls show them, so
   {{OWNER}} can check the answer in one look.
