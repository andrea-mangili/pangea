# Memory log

Append-only record of memory operations: write, supersede, expire, merge
(older entries: capture, promote, reject, before migration 0038). Format:
`## [YYYY-MM-DD] <operation> | <memory-id>` followed by actor, sources,
trust and reason. Never delete entries.

## [{{DATE}}] bootstrap | kernel
- actor: kernel install ({{KERNEL_VERSION}})
- reason: memory layer initialized; no memories captured
