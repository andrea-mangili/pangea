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
the official site, never from model memory. The rows present at install
(company profile) were verified in the kernel's origin brain on the dates
shown; the scope adds the domain sources. `fetch_source.py` fetches only
hosts that appear in an `active` row. `Last ingested` is the date of the
latest raw record.

## Followed sources

| id | Source | Authority | URL (verified) | Verified at | Last ingested | Status |
|---|---|---|---|---|---|---|
| src-cc-changelog | Claude Code changelog (docs page generated from `anthropics/claude-code` `CHANGELOG.md`; dated versions) | L1 | https://code.claude.com/docs/en/changelog.md | 2026-09-27 | — | active |
| src-cc-best-practices | Claude Code docs: Best practices | L1 | https://code.claude.com/docs/en/best-practices.md | 2026-09-27 | — | active |
| src-cc-settings | Claude Code docs: Settings files and precedence | L1 | https://code.claude.com/docs/en/settings.md | 2026-09-27 | — | active |
| src-cc-permissions | Claude Code docs: Configure permissions | L1 | https://code.claude.com/docs/en/permissions.md | 2026-09-27 | — | active |
| src-cc-sandboxing | Claude Code docs: Configure the sandboxed Bash tool | L1 | https://code.claude.com/docs/en/sandboxing.md | 2026-09-27 | — | active |
| src-cc-hooks-guide | Claude Code docs: Automate actions with hooks | L1 | https://code.claude.com/docs/en/hooks-guide.md | 2026-09-27 | — | active |
| src-cc-skills | Claude Code docs: Extend Claude with skills | L1 | https://code.claude.com/docs/en/skills.md | 2026-09-27 | — | active |
| src-cc-artifacts | Claude Code docs: Artifacts (previews; `/design`) | L1 | https://code.claude.com/docs/en/artifacts.md | 2026-09-29 | — | active |
| src-cc-chrome | Claude Code docs: Use Claude Code with Chrome (design verification) | L1 | https://code.claude.com/docs/en/chrome.md | 2026-09-29 | — | active |
| src-claude-design-help | Claude Help Center: Get started with Claude Design (beta; changes often) | L1 | https://support.claude.com/en/articles/14604416-get-started-with-claude-design | 2026-09-29 | — | active |
| src-frontend-design-blog | Claude blog: Improving frontend design through Skills | L1 | https://claude.com/blog/improving-frontend-design-through-skills | 2026-09-29 | — | active |
| src-models-overview | Claude Platform docs: Models overview (current models, model IDs, which to choose) | L1 | https://platform.claude.com/docs/en/about-claude/models/overview.md | 2026-09-30 | — | active |
| src-model-deprecations | Claude Platform docs: Model deprecations (lifecycle, retirement dates, replacements) | L1 | https://platform.claude.com/docs/en/about-claude/model-deprecations.md | 2026-09-30 | — | active |
| src-cc-model-config | Claude Code docs: Model configuration (aliases such as `sonnet` follow the latest model; default model per account) | L1 | https://code.claude.com/docs/en/model-config.md | 2026-09-30 | — | active |

## L3 admission log

Admission requires: primary sources cited, record of correct technical content,
original material. One entry per admitted source with evidence.

_None yet._

## Excluded sources

SEO aggregators; AI-generated summaries without primary links; leaked or
paywalled content; clickbait without sources.
