
## Folder numbering (company profile)

This section replaces the "No numbered folders" default above ({{OWNER}}'s
request, 2026-09-30): the people browse the wiki in their order of priority.

- **Numbered:** folders under `wiki/`, at both levels (domain, topic).
  Name: `<N>-<name>`, with `N` from 0 in the order set at scope (question
  7) and `<name>` in kebab-case (e.g. `wiki/0-nutrition/1-proteins/`). One
  digit while a level has at most 10 folders; a level planned at scope with
  more than 10 uses two digits (`00-`) from the start.
- **Stable:** a number is never reused or reassigned, because links, page
  `id`s and `domain` values depend on the folder name (the folder name is
  the domain slug). A new folder, at scope or at ingest, takes the next
  free number of its level; a dropped folder keeps its number in the
  Folder registry with status `dropped`. Reordering is a `page-move` of
  every page in the folder, logged, and only on the people's request.
- **Not numbered:** the kernel folders (`raw/`, `journal/`, `memory/`,
  `reports/`, `projects/`, `.brain/`, `.claude/`) and the paths fixed in
  skills (e.g. `projects/website/`): hooks, guards, tests and the
  protection probes check them by name.
