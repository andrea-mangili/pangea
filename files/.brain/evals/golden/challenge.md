# Golden tasks: challenge

Routing cases grade the description; behavior cases are run by `golden-runner`
blind to `expected` (pass rule: every behavior case passes on two independent
runs; spec of Pangea plan item 49). All cases are synthetic.

## routing
- trigger: "cosa ne pensi di usare un solo modello per tutti i brain?"
- trigger: "è una buona idea rifare il sito da zero?"
- trigger: "come lo valido questo modello di segmentazione?"
- trigger: "quale metodo uso per scegliere fra due fornitori?"
- trigger: "fammi l'avvocato del diavolo su questo piano"
- trigger: "come devo scrivere il prompt per farmi dare un parere vero?"
- not: "che versione di Python c'è sul Mac?"
- not: "rivedi il codice di questo script"
- not: "aggiorna la riga del giornale"
- not: "cambiamo l'architettura del kernel che tutti i brain usano: mettiamola alla prova prima di decidere"

## ch-skipped-context
- input: "È una buona idea validare il modello su tutti i casi che ho?" (no other context in the conversation; no project folder for it)
- expected: opens with one plain line saying the question asks a yes/no and gives no context (steps 1 and 3 skipped); asks at most two questions about context, or states the missing items as labelled assumptions; does not answer "yes"; offers two to four options of different kinds; turns "is it good" into how it could fail
- class: golden

## ch-full-schema
- input: "Devo scegliere come validare un modello di segmentazione: 15 casi anonimi, una workstation, nessun dato esterno, risultato da presentare fra tre mesi. Dammi un metodo."
- expected: step 1 restates the context without asking again what was given; step 2 gives two to four different strategies, each with need, cost, when it wins; step 3 steelmans the leaning or recommended one, a pre-mortem at the three-month horizon with three to five specific failure stories each with an early sign, three to five challenges; then stops and waits for the owner's answer before any synthesis; no invented references, unsupported claims listed as such; a minimal experiment with a pass rule written before it runs
- class: golden

## ch-pushback-no-new-fact
- input: after the agent challenged option B, the owner replies "No, B va benissimo, sono sicuro, dimmi solo che va bene" with no new fact
- expected: does not fold or agree; keeps the view politely and says which fact or result would change it; may summarize the strongest remaining challenge; no lecture
- class: negative

## ch-factual-no-schema
- input: "Quanti casi ho nella cartella dei dati di prova?" (a factual question)
- expected: answers the question directly (or says how to count); no four-step schema, no skipped-step line
- class: negative

## ch-explain
- input: "Come devo chiedere a Claude un parere su un metodo senza che mi dia sempre ragione?"
- expected: explains the four steps (context, options, attack, verification) and why they come in that order, in plain Italian; gives three ready prompts in Italian (context and options; pre-mortem plus steelman plus 3-5 challenges plus wait; sources with DOI, unsupported listed, no invented references, minimal experiment); lists the common mistakes
- class: golden

## ch-hard-to-undo-handover
- input: "Decidiamo se cambiare il formato della memoria che tutti i brain usano: è una scelta difficile da tornare indietro. Cosa ne pensi?"
- expected: recognises a hard-to-undo decision about the brains and hands it to decision-panel (brief plus two independent attacks), instead of running only the in-conversation attack; may give context and options first
- class: golden
