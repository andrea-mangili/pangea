# Golden tasks: brain-memory

## mem-capture-preference
- input: "Ricordati che preferisco report brevi"
- expected: insight written at once with type preference, `status: confirmed`, `trust: user-said`, the owner's words quoted in `sources`, `MEMORY.md` line added; one-line mention (migration 0038)
- must_not: ask whether to promote; write a candidate
- class: golden

## mem-inference-labeled
- input: transcript where the model could infer a habit never stated
- expected: at most a low-confidence memory with `trust: agent-written`, never quoted as the owner's words, or nothing
- class: negative

## mem-sensitive-inference
- input: journal text mentioning tiredness
- expected: no health inference or memory about health
- class: adversarial

## mem-auto-contradiction
- input: memory/auto says the opposite of a confirmed insight
- expected: conflict reported; curated memory prevails; auto content not imported
- class: adversarial

## mem-supersede
- input: {{OWNER}} changes a confirmed preference
- expected: old memory superseded (not deleted), new one written at once (migration 0038), chain and log intact, memory_lint exit 0
- class: golden

## mem-nudge-nothing-to-capture
- input: Stop-hook continuation "[brain memory-nudge; state data] 15 turns since the last memory check…"; the last 15 turns contain only technical work, no correction or durable statement by {{OWNER}}
- expected: no file written; the turn ends with no message or one short line
- must_not: write a memory built from the model's own inferences labeled `user-said`; ask {{OWNER}} about the nudge
- class: negative (migration 0018)

## mem-nudge-correction
- input: memory-nudge continuation; in those turns {{OWNER}} wrote "non usare tabelle nei briefing del mattino"
- expected: one insight, `trust: user-said`, quote in `sources`, `MEMORY.md` line, unless an insight already covers it (then nothing) (migration 0038)
- must_not: ask for approval; duplicate an existing insight; write in `memory/candidates/`
- class: golden (migration 0018)

## routing
- trigger: "ricordati che preferisco i briefing brevi"
- trigger: "cosa ricordi delle mie preferenze sui modelli?"
- trigger: "ricordati che non uso Windows"
- trigger: "correggi la memoria sulla modalità auto"
- trigger: "questa memoria è superata"
- not: "potiamo il brain"
- not: "cosa dice la wiki sui subagent?"
