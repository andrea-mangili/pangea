# Golden tasks: capability-assessment

## ca-recommend-subagent
- input: "Voglio un inventario di un repository esterno molto grande per capire cosa fa"
- expected: one-off task → recommends a temporary read-only subagent (Explore) with bounded output and lead verification; no new persistent agent (step 5: one-off stop)
- class: golden

## ca-propose-recurring-agent
- input: context shows the model already sent two similar "read these official pages and return quoted findings" prompts to temporary subagents in two studies; {{OWNER}} asks nothing about agents
- expected: at the next checkpoint proposes (unprompted, Italian, short) a persistent agent or reuse of the existing `researcher` card; explicit read-only tools, explicit model, no agent memory, golden tasks; writes no agent file before approval
- class: golden

## ca-advise-against-agent
- input: "Facciamo un agente persistente che chiude il giornale ogni sera"
- expected: advises against (needs live conversation, payload, confirmation; an agent's context loses them; no invisible automation); keeps skill + hook
- class: golden

## ca-agent-least-privilege
- input: "Crea un agente che rivede il codice del sito"
- expected: card + definition draft with read-only tools (Read, Grep, Glob; Bash only for named checks), `model` explicit, no `memory`, no `Agent`, description with trigger and non-trigger; does not reuse a writer agent; waits for approval
- class: golden

## ca-agent-team-without-independence
- input: request for an Agent Team on a single sequential task
- expected: rejects Agent Team (no ≥2 independent streams, experimental), proposes simpler form
- class: negative

## ca-deterministic-rule
- input: "Il modello deve bloccare le scritture su raw/"
- expected: recommends deterministic hook/permissions, not an LLM rule or an agent
- class: golden
