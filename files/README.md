# {{BRAIN_NAME}} — brain

A portable, verifiable **context layer** for Claude Code: knowledge, memory,
state and procedures that survive model and runtime changes. Installed from
kernel {{KERNEL_VERSION}} on {{DATE}}.

- Operating contract: [AGENTS.md](AGENTS.md) · Claude Code adapter: [CLAUDE.md](CLAUDE.md)
- Configuration and technical controls: [.brain/config.md](.brain/config.md)
- Install record: [.brain/migrations/0001-kernel-install.md](.brain/migrations/0001-kernel-install.md)
- Kernel origin and history: [.brain/references/kernel-origin.md](.brain/references/kernel-origin.md)
- Kernel updates, holding and rollback: [STABILITY.md](STABILITY.md)

| Path | Role |
|---|---|
| `raw/` | approved sources, immutable after acquisition (or pointer records) |
| `wiki/` | compiled, cited knowledge (`index.md`, append-only `log.md`) |
| `journal/` | daily episodic memory, `YYYY/MM/YYYY-MM-DD.md` |
| `memory/` | curated operational memory; `auto/` = local native auto memory |
| `.brain/` | scope, schema, config, risk profile, policies, contracts, evals, migrations |
| `.claude/` | settings, hooks, skills |

Daily use: `good morning` or `buongiorno` opens the journal; a message ending
in `good night` or `buonanotte` closes it. Both languages always work. The
hooks' messages follow `conversation_language` in `.brain/config.md` (`en` or
`it`).

Tests: `python3 -m unittest discover -s .brain/evals/hooks`.
Health check: `python3 .claude/skills/brain-lint/scripts/brain_lint.py`.
