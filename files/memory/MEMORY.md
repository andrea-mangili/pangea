# Memory index

Index of **current** memories, loaded at session start by the
`memory-context` hook as data. Max 200 lines / 25 KB. No transcripts, no daily
detail, no `restricted` items. Each line: `- [id](insights/<id>.md) — type · trust — one-line summary — review_due_at`.
Memory is written directly by the model (migration 0038); `trust` says
where it came from: `user-said` ({{OWNER}}'s own words), `agent-written` (the
model's inference; never quote it as something {{OWNER}} said), `external`.

