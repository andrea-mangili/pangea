# Claude Code in VS Code: come ottenere output migliori e spendere meno

Guida pratica per chi lavora con questo brain. Tutto quello che segue
viene dalla documentazione ufficiale di Claude Code (fonti in fondo, lette
il 2026-09-28, Claude Code 2.1.283). Le frasi marcate **(consiglio)** sono
indicazioni pratiche, non regole della documentazione.

## L'idea che spiega tutto il resto

A ogni messaggio Claude Code rimanda al modello **l'intera conversazione**:
messaggi, file letti, output dei comandi. Il prompt caching rende più
economica la parte già vista, ma una domanda di una riga in una
conversazione aperta da ore consuma quota per tutta la conversazione. E un
contesto pieno di cose non pertinenti peggiora anche la qualità delle
risposte. Quasi ogni consiglio qui sotto serve a tenere il contesto
**piccolo e pertinente**.

## 1. Preparare VS Code

- **Apri la cartella del brain come workspace** (File → Apri cartella).
  Il brain è la cartella: da lì Claude Code carica `CLAUDE.md`, le
  impostazioni e gli hook.
- **Installa anche la CLI**, non solo l'estensione. L'estensione usa una
  copia privata e non mette `claude` nel terminale; servirà per
  l'installazione del brain e per i comandi da terminale.
- **Scorciatoie utili (Mac):**

  | Tasto | Cosa fa |
  |---|---|
  | `Cmd+Esc` | passa dall'editor al riquadro di Claude e viceversa |
  | `Option+K` | inserisce un riferimento `@file#righe` alla selezione |
  | `Shift+Enter` | va a capo senza inviare |
  | `Esc` | ferma Claude a metà lavoro (il contesto resta) |
  | passa il mouse su un messaggio | pulsante di riavvolgimento (checkpoint) |

  Su macOS Tahoe `Cmd+Esc` può essere preso dall'overlay giochi: la
  documentazione spiega come liberarlo.
- **Claude vede il file aperto e il testo selezionato.** Il testo
  selezionato viene inviato; del file aperto vede almeno il nome. Chiudi o
  deseleziona ciò che non deve entrare nel contesto. **(consiglio)** Non
  tenere mai aperto nell'editor un referto o un file di pazienti mentre
  parli con Claude.
- **Modalità permessi:** dalla versione 2.1.283 l'estensione parte in
  modalità Auto. Le regole deny e gli hook del brain valgono in ogni
  modalità.
- **Focus view** (`Ctrl+Option+F`) nasconde chiamate ai tool e ragionamenti
  dietro righe espandibili: la conversazione resta leggibile.
- Alcuni comandi esistono solo nella CLI (per esempio la scorciatoia `!`
  per Bash). Se ti serve, apri il terminale integrato e lancia `claude`:
  estensione e CLI condividono la cronologia (`claude --resume`).

## 2. Un compito, una conversazione

- **`/clear` quando cambi compito.** Non costa nulla e toglie il contesto
  vecchio da ogni messaggio successivo. Prima usa `/rename`, così la ritrovi
  con `/resume` o col pulsante *Session history*.
- **Dopo due correzioni fallite, ricomincia.** `/clear` e un nuovo prompt
  iniziale che contiene quello che hai imparato. Correggere all'infinito
  riempie il contesto di tentativi sbagliati.
- **Domande laterali con `/btw`.** La risposta non entra nella
  conversazione.
- **`/compact <cosa conservare>` solo se ti serve continuità.** La
  compattazione legge tutta la conversazione, quindi è essa stessa una
  richiesta grossa. Se vuoi ripartire da zero, `/clear` è gratis.
- **Occhio all'orologio della cache** accanto all'indicatore di contesto.
  Con un abbonamento la cache dura un'ora: il primo messaggio dopo una pausa
  più lunga rilegge tutto a prezzo pieno. **(consiglio)** Se il compito era
  finito, apri una conversazione nuova invece di riprendere quella vecchia.
- **Nel brain:** a fine giornata chiudi il giornale (`buonanotte`); se il
  contesto si riempie a metà lavoro, chiedi un *handoff* e riparti in una
  sessione nuova.

## 3. Prompt che funzionano

- **Sii specifico.** "Aggiungi la validazione dell'input a
  `parse_report()` in `@src/parser.py`" invece di "migliora il codice". Le
  richieste vaghe fanno leggere molti file.
- **Indica i file con `@`** invece di descriverli.
- **Dai un modo per verificare:** test da far passare, output atteso,
  screenshot. Senza verifica, l'errore lo scopri tu dopo.
- **Esplora, pianifica, poi scrivi.** Per modifiche su più file usa la
  modalità piano (`/plan <compito>`): in VS Code il piano si apre come
  documento e puoi commentarlo riga per riga prima di approvarlo.
- **Per funzioni grandi fatti intervistare:** chiedi a Claude di farti
  domande e di scrivere una specifica (`SPEC.md`), poi implementala in una
  sessione nuova, con il contesto pulito.
- **Delimita le ricerche.** "Cerca solo in `src/parser/`" invece di
  "indaga". Un'esplorazione senza confini legge centinaia di file.
- **Fermati presto.** Se Claude prende la strada sbagliata: `Esc`, poi
  correggi. Il riavvolgimento ripristina conversazione e file, ma non le
  azioni esterne (push, messaggi inviati).

## 4. Modello e sforzo

- **Sonnet costa meno e basta per la maggior parte del codice. Opus serve
  per architettura e ragionamenti complessi.** Cambi con `/model`.
- **Livello di sforzo (`/effort`):** più basso è più veloce ed economico,
  più alto ragiona di più. Opus 5.5 parte da `medium`. Nel selettore,
  `Invio` salva il livello come predefinito, `s` lo applica solo a questa
  sessione. `max` vale sempre solo per la sessione.
- **Subagenti, workflow e agent team consumano quota a parte.** Un agent
  team usa circa 7 volte i token di una sessione normale. `ultracode`
  orchestra workflow: non usarlo per compiti semplici.

## 5. Tenere piccolo il contesto di base

- **`/context`** mostra cosa occupa il contesto. **`/usage`** mostra le
  barre del piano e segnala i comportamenti che pesano almeno il 10% del
  consumo recente (contesto lungo, cache scaduta...).
- **`CLAUDE.md` corto** (sotto le 200 righe): viene caricato a ogni
  sessione. Le procedure specifiche vanno nelle skill, che si caricano solo
  quando servono.
- **Server MCP:** disattiva quelli che non usi (`/mcp`). Gli strumenti da
  riga di comando (`gh`, `git`) sono più leggeri.

## 6. Abitudini di sicurezza in questo brain

- **Testo incollato:** scrivi sempre una riga tua prima di incollare un
  prompt o un documento ("Esegui questo prompt, l'ho scritto io:"). Claude
  Code tratta i testi incollati lunghi come dati, anche in VS Code.
- **Dati dei pazienti:** mai nei messaggi, nei file o negli screenshot.
  L'hook blocca i codici fiscali, non nomi, date o altri identificativi.
- **Niente `/feedback`** nel brain aziendale: la segnalazione può inviare
  la conversazione ad Anthropic.
- **Approvazioni:** "approvo" o "procedi" vale solo per il turno in cui lo
  scrivi.

## Promemoria rapido

| Situazione | Cosa fare |
|---|---|
| Cambio argomento | `/rename`, poi `/clear` |
| Claude sbaglia due volte | `/clear` e prompt migliore |
| Domanda al volo | `/btw …` |
| Lavoro lungo su più file | `/plan …`, commenta il piano, approva |
| Contesto quasi pieno | handoff e sessione nuova (o `/compact <focus>`) |
| Pausa di più di un'ora | conversazione nuova se il compito è chiuso |
| Quanto sto consumando? | `/usage`, `/context` |
| Compito semplice | Sonnet o sforzo più basso |

## Fonti (documentazione ufficiale, lette il 2026-09-28)

- Best practices: https://code.claude.com/docs/en/best-practices
- Manage costs effectively: https://code.claude.com/docs/en/costs
- Use Claude Code in VS Code: https://code.claude.com/docs/en/vs-code
- Model configuration (effort): https://code.claude.com/docs/en/model-config
- Terminal configuration (pasted text): https://code.claude.com/docs/en/terminal-config
- Explore the context window: https://code.claude.com/docs/en/context-window
