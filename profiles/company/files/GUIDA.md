# Guida all'uso del brain

Per le persone che usano questo brain. Le regole vere stanno in `AGENTS.md`
(in inglese): questa guida spiega come lavorarci ogni giorno. Per usare
bene Claude Code, e spendere meno, leggi anche `GUIDA-CLAUDE-CODE.md`.

## Cos'è

Una cartella condivisa (una repository GitHub privata) che contiene la
conoscenza del progetto: fonti, pagine di sintesi, decisioni, regole del
metodo, registro di ciò che il prodotto può affermare, stato del lavoro.
Claude la legge a ogni sessione, quindi ricorda il contesto fra un giorno
e l'altro e fra un computer e l'altro. Ognuno lavora sulla propria copia e
le copie si allineano da sole tramite GitHub.

## Tre regole che non cambiano mai

1. **Nessun dato di pazienti.** Niente referti, nomi, codici fiscali, file
   di sequenziamento o questionari compilati: né nei messaggi, né nei file,
   né negli screenshot. Solo dati inventati o aggregati senza identificativi.
   Il brain blocca i codici fiscali, ma tutto il resto dipende da noi.
2. **Il brain non interpreta casi reali.** Aiuta a costruire il metodo e il
   software; non dà un'interpretazione clinica per un paziente vero.
3. **Fuori dal brain agisce una persona.** Claude non invia, pubblica,
   acquista né modifica sistemi esterni: prepara, e decidete voi.

## La prima volta su un computer

Con la cartella già scaricata da GitHub (`git clone`), apri il Terminale
nella cartella e lancia, una volta sola:

```bash
python3 .claude/skills/brain-lint/scripts/attach_machine.py
python3 .claude/skills/brain-lint/scripts/doctor.py
```

Il primo crea solo impostazioni locali e deve finire con `"ok": true`. Il
secondo controlla il brain e, per ogni problema, dice come risolverlo. Poi apri
la cartella in VS Code e avvia una sessione: la prima scarica gli
aggiornamenti e apre il giornale.

## Ogni giorno

**Chi tiene il giornale ({{OWNER}}, impostato all'installazione):**

1. Apri VS Code sulla cartella. All'avvio il brain si allinea da solo con
   GitHub e ti avvisa se ha scaricato qualcosa o se qualcosa non torna.
2. Scrivi `buongiorno`: si apre il giornale del giorno con il riepilogo.
3. Lavora. Un compito per conversazione (`/clear` quando cambi).
4. Chiudi con un messaggio che termina con `buonanotte`: il giornale si
   chiude e le modifiche vengono salvate e inviate a GitHub.

**Chi non tiene il giornale:**

1. Apri VS Code sulla cartella. L'allineamento con GitHub è automatico.
2. Chiedi quello che ti serve, in italiano, senza comandi speciali. Il
   giornale non ti riguarda.
3. Se hai fatto modifiche da conservare, alla fine scrivi: "salva e invia
   le mie modifiche".

## Cosa si può chiedere (esempi)

- "Aggiungi questa fonte: <link o file>. È una linea guida per il
  distretto intestinale."
- "Cosa sappiamo su <argomento>? Cita le fonti."
- "Registra questa decisione: <decisione>, perché <motivo>."
- "Metti per iscritto la regola del metodo per <caso>: te la spiego."
- "Proponi le affermazioni che il prodotto fa su <tema>, con le prove."
- "Analizza lo script in <cartella>, solo il codice, senza aprire dati."
- "Ricordati che <preferenza o vincolo>."
- "Com'è andata la settimana?" (dal giornale)
- "Cosa c'è di nuovo in Claude Code e Claude Design?"
- "Come faccio a … in Claude Design?" (risponde dalla documentazione
  ufficiale, riletta al momento)
- "Studia … e proponimi la soluzione migliore."

## Tenere il brain aggiornato (lo fa da solo, tu approvi)

- **Ogni settimana**, alla revisione settimanale, chiedi "cosa c'è di
  nuovo?". Il brain controlla le fonti ufficiali del registro
  (`.brain/source-registry.md`: Claude Code, Claude Design, i modelli di
  Claude e le fonti del progetto), scrive un rapporto in `reports/weekly/`
  e ti dice in poche righe solo cosa conta.
- **Nuovi modelli.** Il brain sa quali modelli usa e dove
  (`.brain/system-registry.md`, sezione Models in use). Se un modello in
  uso viene ritirato, mette la data come scadenza nel registro dei lavori.
  Se esce un modello nuovo, propone di provarlo con i suoi test prima di
  fidarsi; il cambio lo decidete voi. Il prodotto usa sempre un modello
  fissato e cambia solo dopo le sue prove e la revisione di chi verifica le
  affermazioni.
- **Se qualcosa conta, propone**: aggiorna la conoscenza (wiki), scrive in
  `.brain/learning.md` le modifiche utili alle sue skill o impostazioni, e
  valuta nuove capacità. Le impostazioni e le protezioni cambiano solo dopo
  il tuo "approvo", nello stesso messaggio; il resto lo vedi nel giornale.
- **Quando chiedi aiuto** ("come faccio…", "cosa si consiglia oggi…")
  rilegge la documentazione ufficiale invece di rispondere a memoria. Per
  le ricerche servono le chiavi degli strumenti di ricerca nel `.env` di
  quel Mac (vedi la guida di installazione).
- **Quando sbaglia, diglielo**: corregge subito e propone la regola da
  scrivere perché non ricapiti.
- **"Controlla il brain"** esegue il controllo di salute (struttura,
  impostazioni, segreti, giornale).
- **"Segui anche questa fonte: <link>"** la aggiunge al registro dopo averla
  verificata sul sito ufficiale.
- **Non fa mai da solo**: pubblicare, inviare, cancellare fuori dal brain,
  cambiare impostazioni o protezioni senza approvazione.

## Chi approva cosa

In `.brain/roles.md`, deciso all'intervista (domanda 10): chi approva il
contenuto scientifico, l'uso previsto, la classificazione dei dati, le
affermazioni del prodotto e del sito, la parte tecnica. Le domande legali e
sulla privacy vanno al consulente indicato in `roles.md`: il brain prepara
la domanda, non la risposta. Per approvare scrivi "approvo" nello
stesso messaggio: vale solo per quel turno.

## Messaggi che puoi vedere

| Messaggio | Cosa significa | Cosa fare |
|---|---|---|
| 🔄 Brain aggiornato | scaricate modifiche dall'altro computer | niente |
| ⚠️ commit diversi / aggiornamento rifiutato | le due copie non coincidono | non lavorare su quei file; chiedi al brain di mostrare le differenze e avvisa l'altra persona |
| ⚠️ Remoto non raggiungibile | niente rete o GitHub non risponde | puoi lavorare; si allinea la volta dopo |
| 🛑 Messaggio bloccato: codice fiscale | il messaggio conteneva un identificativo | riscrivilo senza dati di pazienti |
| ⚠️ Oscurati N codici fiscali | un file letto conteneva identificativi | fermati; quel file non va usato nel brain |

## Dove stanno le cose

| Cartella / file | Contenuto |
|---|---|
| `wiki/` | conoscenza sintetizzata, con fonti; cartelle numerate (`0-…`, `1-…`) nell'ordine di priorità dato allo scope, numeri che non cambiano mai |
| `raw/` | fonti originali o puntatori |
| `journal/` | cosa è successo ogni giorno |
| `memory/` | preferenze, vincoli, stato del lavoro |
| `.brain/scope.md` | a cosa serve il brain e i suoi confini |
| `.brain/roles.md` | persone, ruoli, approvazioni |
| `.brain/intended-use.md` | uso previsto del prodotto |
| `.brain/data-classification.md` | quali dati, dove, cosa può entrare |
| `.brain/claims-registry.md` | cosa il prodotto può affermare, con le prove |
| `.brain/work-register.md` | obiettivi del progetto e lavori per arrivarci: risultato atteso e quando sono fatti |
| `.brain/system-registry.md` | software esistente e dove sta il codice del prodotto |
| `.claude/skills/website/` | il lavoro sul sito; `references/guida-claude-design.md` è la guida passo passo a Claude Design |
