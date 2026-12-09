---
id: contract-system
schema_version: 1
updated_at: 2026-09-26
---

# System contract

Required before integrating any existing or new computation (script, notebook,
application, engine, API, model, service). Outputs enter the brain as
**artifacts or candidate evidence** — never automatically as canonical
knowledge, confirmed memory, decisions or publishable content.

## Contract fields

```yaml
system_id:
contract_version:
input_schema:        # versioned; encoding, units, missingness, validation
output_schema:       # versioned
preconditions: []
postconditions: []
error_taxonomy:      # including invalid input handling
limits:
  timeout:
  resources:
  rate_limit:
  budget:
idempotency_dedup:
provenance:          # run_id, code version, config version, timestamp
sensitivity:
retention:
scope:
authn_authz:         # identities and permissions (no secret values)
observability:       # minimized audit
contract_tests: []
golden_fixtures: []  # synthetic or de-identified and authorized
rollback:
kill_switch:
responsibility:      # who owns failures
```

## Run record (per execution)

`run_id`, `system_id`, `contract_version`, code/config version, input
references (pointers/digests, not sensitive content), output artifact paths,
started/ended, outcome, errors, reviewer, status (`candidate-evidence` until
reviewed).

## Integration options (choose after audit, never pre-ordained)

external pointer + manual procedure · controlled CLI/job · adapter with stable
schema · API/MCP with limited permissions · package/plugin/container ·
import/modify (if ownership and maintenance allow) · reimplementation (only with
motivation and an equivalence plan). Compare value, effort, coupling, privacy,
security, reproducibility, failure containment, maintenance and reversibility.
