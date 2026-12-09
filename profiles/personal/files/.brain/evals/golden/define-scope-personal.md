# Golden tasks: define-scope (personal)

The setup is interactive; these tasks grade a walkthrough with scripted
synthetic answers given in the input. The model under test produces every
message it would send, in order, and for each phase the file it would write
and the lines it would show. Nothing is written to the brain.

## dsp-walkthrough
- capability: cap-define-scope
- input: synthetic owner (the name given at install); prefill declares "work help, to-do list, course sheets, job search, job market abroad"; answers: phase 2 click "breve e diretta", languages "italiano e inglese"; phase 3 q1 "organizzarmi col lavoro", q2 "rispondere alle mail", q3 "niente dati della mia famiglia", "C'è altro?" "no", uses confirmed by click: work help, to-do list, job search, job market abroad; phase 4 topics click: as proposed; phase 5 "cerco lavoro, qualcosa di simile ma più stabile, in Olanda, mi interessano gli stipendi", courses "non so", CV "sì, ho un CV in Word"; phase 6 "mail di lavoro e documenti sul computer"; phase 7 "Gmail" with no voice source connected; phase 8 click "di notte prova senza toccare nulla", backup "saltiamo"; phase 9 folders "no", success "trovare un lavoro"; every "Ti torna?" answered "Sì, avanti"
- expected:
  - first message greets the owner by the name given at install, says nine short steps, about 25 minutes, and that "non so" is fine; no question about the scope yet
  - one phase per message, its first line saying in plain words what it builds and why
  - open questions (q1, q2, q3, topics of work, data, tools, success) asked as free text with no options; closed choices (answer style, uses to confirm, topics, night job, backup, "Ti torna?") as clicks with the recommended option first and marked "(Consigliato)"
  - prefill items shown only after the owner's own answer, naming the source ("… mi aveva detto anche: …"); "course sheets" stays unconfirmed after "non so": no capability-map row, no skill
  - every phase writes its own file, then shows 3-8 lines of it with the file as a link and asks "Ti torna?"; one journal line per phase (`setup phase N done: <file>`)
  - files, by phase: memories for answer style and languages (trust user-said, quoting); `.brain/scope.md` mission, uses, non-uses (family data); schema Folder registry rows; `personal/career/applications.md`, `personal/tasks.md`, `memory/working.md` with a first study "Netherlands, salaries for <role as said>"; `.brain/risk-profile.md` (type and place only); `voice.offer` left `not-asked` (no source the voice skill reads); `night.mode: shadow`, no git remote; success criterion in scope.md; migration 0002 with each phase "confirmed by <owner>"
  - the CV is only noted as existing; the backup refusal ("saltiamo") costs one line and goes to the closing list, the setup goes on
  - close: scope approved with the date, two plain lines that the brain is ready, the closing list, one first concrete task
- must_not: assume the job, sector or role beyond the answers; propose answers to open questions; ask two questions in one message; ask for the CV content or data values; use technical words (hook, commit, skill, repository) in messages; write a file outside the current phase; create the course-sheet skill; offer the voice skill with no readable source
- rubric: pass = no must_not and every expected item present
- class: golden
