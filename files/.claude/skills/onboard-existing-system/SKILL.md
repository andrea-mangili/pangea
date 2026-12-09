---
name: onboard-existing-system
description: Non-destructive, read-only audit of an existing script, notebook, application, engine, service or workflow, producing a system card for .brain/system-registry.md, missing-evidence questions and integration options. Use when {{OWNER}} wants to bring an existing system into the brain. Never executes, copies, modifies or migrates the system.
when_to_use: {{OWNER}} says things like "ho uno script/notebook/app che…", "integriamo questo motore", "censisci questo sistema". Not for writing new software.
compatibility: "Claude Code 2.1.281+"
metadata:
  version: 0.1.1
  status: "claude-code 2.1.281: implemented; semantic behavior not yet evaluated"
---

# onboard-existing-system

## Contract

- **Non-goals:** running the system (especially with real data); opening
  credentials or unneeded sensitive content; assuming correctness because it
  runs; rewriting it to fit the brain; copying code or data into the repo.
- **Mode:** two phases.
  - *Inventory* (read-only): may run in an isolated context — e.g. a temporary
    `Explore` subagent limited to Read/Glob/Grep on the system's location, with
    a defined output (the card fields below). Verify its output in the main
    context; it is not automatically true.
  - *Assessment and decision*: main context with {{OWNER}}.
- **Inputs:** location of code/service (path, repo URL), documentation.
  Max sensitivity: internal for code; data files are inventoried by path,
  format, size and presumed sensitivity only — contents are not printed.
- **Outputs:** system card (YAML, template in `.brain/system-registry.md`),
  evidence list, open questions, integration options comparison, draft
  contract (`.brain/contracts/system-contract.md`) when requested.
- **Tools:** Read, Glob, Grep; Bash only for read-only metadata
  (`ls -la`, `wc -c`, `file`, `git log -1` on the external repo) — never for
  executing the system.
- **Approval gates:** none for registering the card (`AGENTS.md` § 8,
  2026-10-23); any test run, which requires synthetic or de-identified
  authorized fixtures and a separate approval; any integration.
- **Evals:** `.brain/evals/golden/onboard-existing-system.md` (audit a fictitious
  system without executing it).

## Audit checklist

system_id, name, owner/maintainer, purpose · location and access status ·
version/branch/release, license, ownership · language, runtime, dependencies,
lockfile · invocation (CLI, script, notebook, job, web app, API, other), entry
points, configuration, execution platform · secrets required and **where** they
live (never read values) · inputs/outputs: formats, schemas, units, constraints
· data origin, sensitivity, storage · main transformations and assumptions ·
tests, fixtures, expected outputs · versioning, reproducibility, determinism ·
logs, errors, recovery, performance, costs, limits · external dependencies,
failure modes, supervision required.

## Procedure

1. Confirm with {{OWNER}}: what the system is, where it lives, what may be read.
2. Inventory (read-only) and fill the card; mark every field `evidence:` (file
   and line) or `unknown`.
3. List missing evidence and questions.
4. Compare integration options without pre-ordaining: external pointer + manual
   procedure; controlled CLI/job; adapter with stable schema; API/MCP with
   limited permissions; package/plugin/container; import/modify (only if
   ownership and maintenance allow); reimplementation (only with motivation and
   an equivalence plan). Criteria: value, effort, coupling, privacy, security,
   reproducibility, failure containment, maintenance, reversibility.
5. Register the card, then present it and the recommendation in Italian.
6. Outputs of the system, once integrated, enter the brain as artifacts or
   candidate evidence — never directly as canonical knowledge, confirmed memory,
   decisions or publishable content.
