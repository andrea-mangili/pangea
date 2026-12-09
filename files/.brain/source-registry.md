---
id: brain-source-registry
status: active
schema_version: 1
updated_at: {{DATE}}
---

# Source registry

Sources this brain follows, with authority level (L1 official docs … L4
community) and last-ingest date. The scope (`define-scope`) sets which
sources and levels apply. URLs enter this table only after verification on
the official site, never from model memory. `fetch_source.py` fetches only
hosts that appear in an `active` row. `Last ingested` is the date of the
latest raw record.

## Followed sources

| id | Source | Authority | URL (verified) | Verified at | Last ingested | Status |
|---|---|---|---|---|---|---|

## L3 admission log

Admission requires: primary sources cited, record of correct technical content,
original material. One entry per admitted source with evidence.

_None yet._

## Excluded sources

SEO aggregators; AI-generated summaries without primary links; leaked or
paywalled content; clickbait without sources.
