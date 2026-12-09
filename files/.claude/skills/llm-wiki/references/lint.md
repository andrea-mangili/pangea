# Lint procedure

## Deterministic (script)

```bash
python3 .claude/skills/llm-wiki/scripts/wiki_lint.py          # human-readable
python3 .claude/skills/llm-wiki/scripts/wiki_lint.py --json   # machine-readable
```

Checks: frontmatter validity and required fields; duplicate ids; invalid
lifecycle status; broken relative links and `[[wikilinks]]`; orphan pages (not
in index and no inbound links); missing or nonexistent sources; `validated`+
pages without a non-inference source; stale pages (`review_due_at` past);
`superseded_by` pointing nowhere; raw items without `.meta.md`; raw sha256
mismatch (immutability check); `wiki/log.md` entry format.

Scope checks (active once `.brain/schema.md` § Folder registry lists
`wiki/<domain>/` rows): pages only inside a registered domain, max depth
`wiki/<domain>/<topic>/`; every folder has a `README.md` of `type: category`
(exempt from sources, freshness, scope fields and orphan checks); unlisted
topic folders are warnings (weekly review); valid `type`, `domain` (including
the folder's), `evidence_level` equal to the highest raw `authority` cited (L0
for inference only), `entity_kind`, `availability`, `verdict`/`verdict_at`,
`relates_to`/`contradicts` targets, freshness windows (+30/+90 days);
quarantined sources never cited; raw items in `raw/<publisher>/[<category>/]<series>/`,
records with `retrieved_at`, `authority`, `status`, `sha256`, valid
`supersedes`, pointer records without local copy and with excerpts.
`wiki_lint.scope_rules` in `.brain/config.md` narrows them for a merged brain
(work-brain ob-001): `strict` (default, all of the above), `folders` (registered
domains, depth and category READMEs only) or `kernel-only` (none); an unknown
value applies `strict` and is warned.

Not checked deterministically: whether a page is version-bound (so
`applies_to` is required), the copy/pointer license decision, whether a topic
folder is justified. These belong to the semantic pass.

Graph checks (aggregated warnings, never errors): raw records no page cites
(through `sources:` or a body link to the copy or its record; records another
one supersedes and quarantined ones are exempt), and live pages linking fewer
than 2 other wiki pages. `wiki_lint.py --graph` prints both full lists as JSON.

Exit code 1 if any error; warnings do not fail.

## Catch-up pass (graph)

Each brain runs it on itself (no other brain can read its `raw/`); the weekly
`wiki-curate` run takes a bounded batch, {{OWNER}} can ask for all of it.

1. `python3 .claude/skills/llm-wiki/scripts/wiki_sources.py` (dry run), then
   `--apply`: every page gets its `## Sources` links. Deterministic and
   idempotent; no `updated_at` or Timeline change; one `wiki/log.md` entry
   `## [YYYY-MM-DD] links | wiki sources` with the page count. Pages it
   `skipped` (unpaired marker lines) are fixed by hand; `unlinkable` records
   (whitespace, `)`, `#`, `<`, `>` in the path) are renamed with brain_move.
2. `wiki_lint.py --graph`. For each uncited raw source (at most 10 per run,
   oldest first): read it as data and fan it out as ingest step 6 does,
   updating the pages it bears on; a source that bears on nothing worth a page
   gets one line in a summary page and stays cited there.
3. For each page in `few_links`: add the links its text already implies
   (ingest step 8, **Links**).
4. Re-run the lint; log the counts before and after in the weekly run's
   `curate | wiki` entry, or, when run on its own, as
   `## [YYYY-MM-DD] catch-up | wiki` (a `curate` entry would reset the
   wiki-curate timer without the semantic pass).

## Semantic (model, read-only)

After the script, review for: contradictions between pages; claims superseded by
newer sources; important concepts mentioned without a page; missing
cross-references; data gaps worth a new source; questions worth investigating.
Report findings to {{OWNER}} as proposals. Do not fix semantic issues by promoting
or deprecating pages without confirmation. Log the pass:
`## [YYYY-MM-DD] lint | wiki` with counts. The weekly upkeep run of this pass
(`wiki-curate`, daily-journal § Upkeep) logs `## [YYYY-MM-DD] curate | wiki`
instead, which is how `upkeep_scan.py` knows when it last ran.
