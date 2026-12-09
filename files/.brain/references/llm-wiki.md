---
id: ref-llm-wiki
title: LLM Wiki
file_name: llm-wiki.md
gist_created: 2026-04-04
retrieved_at: 2026-09-26
retrieval_method: Claude Code WebFetch tool (three calls; model-mediated markdown rendering)
byte_exact_copy: false
role: primary specification of the knowledge layer pattern
status: reference
---

# Reference record: LLM Wiki

This is a reference record, **not a copy** of the Gist. The summary below is in
our own words. Local extensions are listed separately and must not be
attributed to the original Gist. If the Gist changes, a comparison is proposed before
any change here.

## Sections read (complete, through "Note")

1. LLM Wiki (introduction)
2. The core idea
3. Architecture
4. Operations
5. Indexing and logging
6. Optional: CLI tools
7. Tips and tricks
8. Why this works
9. Note

Nothing follows "Note" in the document body (only user comments, which were
ignored).

## Faithful summary

- The document is an "idea file" meant to be handed to an LLM agent, which then
  builds the specifics together with the user.
- Instead of RAG-style retrieval that rediscovers knowledge on each query, an LLM
  incrementally builds and maintains a **persistent, interlinked wiki of Markdown
  files** between the user and the raw sources. New sources are read and
  integrated: pages updated, contradictions noted, synthesis revised. The wiki is
  a compounding artifact.
- Division of labor: the human curates sources, explores and asks questions; the
  LLM does summarizing, cross-referencing, filing and bookkeeping. Example setup:
  agent on one side, Obsidian on the other ("Obsidian is the IDE; the LLM is the
  programmer; the wiki is the codebase").
- Applicable contexts include personal tracking, research, reading a book,
  business/team wikis, and any long-running knowledge accumulation.
- **Three layers:** (1) raw sources — curated, immutable, the source of truth;
  (2) the wiki — LLM-generated pages the LLM owns entirely; (3) the schema — a
  document such as CLAUDE.md or AGENTS.md describing structure, conventions and
  workflows, co-evolved by user and LLM.
- **Operations:** *ingest* (read a source, discuss takeaways, write a summary,
  update index, entity/concept pages and log; one source may touch many pages;
  one-at-a-time with involvement is the author's preference); *query* (search
  pages, synthesize with citations; good answers can be filed back as pages);
  *lint* (contradictions, stale claims, orphans, missing pages and
  cross-references, data gaps, suggested questions and sources).
- **index.md** is a content catalog (link, one-line summary, optional metadata,
  organized by category), read first at query time; adequate at moderate scale.
  **log.md** is an append-only chronological record; a consistent heading prefix
  such as `## [YYYY-MM-DD] ingest | Title` makes it greppable.
- Optional CLI tools, especially search (e.g. qmd, with CLI and MCP) once the
  index is no longer enough.
- Tips: web clipping to Markdown, downloading images locally, graph view, Marp
  slides, Dataview over frontmatter; the wiki is a git repo.
- Why it works: maintenance cost drops to near zero because the LLM does the
  bookkeeping.
- The document is intentionally abstract: directory structure, schema, formats
  and tooling depend on domain and preferences; everything is optional and
  modular.

## Operational requirements derived for this brain

| # | Requirement | Where implemented |
|---|---|---|
| R1 | Three layers: `raw/` immutable, `wiki/` compiled, schema document | `raw/`, `wiki/`, `.brain/schema.md` + `AGENTS.md` |
| R2 | Ingest integrates a source into existing pages, index and log | `llm-wiki` skill (ingest) |
| R3 | Query starts from the index/wiki and cites | `llm-wiki` skill (query) |
| R4 | Valuable answers can be filed back | `llm-wiki` query → new page as `emergent` candidate |
| R5 | Lint for contradictions, staleness, orphans, missing links | `llm-wiki` lint + `wiki_lint.py` |
| R6 | `wiki/index.md` catalog; `wiki/log.md` append-only with greppable prefix | files + guard + lint |
| R7 | Structure decided with the user, not imposed | `define-scope` before any taxonomy |

## Local extensions (not from the Gist)

- Human promotion and lifecycle `emergent → validated → canonical → deprecated →
  archived` (the Gist says the LLM owns the wiki entirely; this brain
  deliberately deviates: the LLM drafts, {{OWNER}} promotes).
- Provenance frontmatter, sensitivity classes, raw sidecar records with sha256.
- Schema split: operating contract in `AGENTS.md`, taxonomy in `.brain/schema.md`.
- Daily journal (episodic memory) with deterministic triggers.
- Curated operational memory with candidates and promotion.
- Four planes (knowledge, data, computation, action) and action classes.
- Capability map, system registry, contracts, evals, shadow mode, learning log.
- Claude Code hooks, skills and the experimental Mod.
- Not adopted for now: Obsidian-specific settings, qmd/search tooling, Marp,
  Dataview (all optional in the Gist; candidates in the capability map).
