---
id: guide-claude-design
language: it
source: "https://support.claude.com/en/articles/14604416-get-started-with-claude-design (read 2026-09-29); https://www.anthropic.com/news/claude-design-anthropic-labs (2026-04-17)"
freshness: "Claude Design is in beta and changes often. Before guiding someone, the brain re-reads the help page above and tells the person what changed."
---

# Guida a Claude Design (per chi non è designer)

Claude Design crea design, prototipi interattivi e pagine (anche landing page)
**chattando con Claude**: tu descrivi, Claude disegna su una tela accanto
alla chat, poi si rifinisce insieme. Non serve saper disegnare né
programmare. Quando il design è pronto lo si passa a **Claude Code**, che lo
trasforma nel sito vero.

## 1. Dove si apre

È incluso nei piani Pro, Max, Team ed Enterprise (beta; su Team è attivo di
default). Quattro modi, stesso risultato:

- in una **chat** di claude.ai: chiedi un design, oppure nel box del
  messaggio scegli **Output → Design**;
- nella scheda **Artifacts**: scegli un modello **Design**;
- su **claude.ai/design** (l'esperienza separata, sempre disponibile);
- da **Claude Code**, con il comando `/design`.

Usa il web o l'app desktop: dal telefono si può chiedere e guardare, ma non
modificare la tela.

## 2. Il percorso tipico (7 passi)

1. Apri un nuovo progetto di design.
2. Collega il **design system**, se c'è: colori, font e componenti del
   progetto. Per il nostro sito lo prepara il brain (i "token" del piano di
   design); da Claude Code si importa con `/design-sync`.
3. Aggiungi il **contesto**: gli screenshot dei siti di riferimento, il
   logo, le foto che abbiamo i diritti di usare, il piano di design che ti
   dà il brain.
4. **Descrivi cosa vuoi.** Il brain ti prepara il testo da incollare. Un
   buon prompt dice: **obiettivo** (cosa costruiamo), **layout** (come è
   disposto), **contenuti** (cosa c'è scritto) e **pubblico** (per chi è).
   Se manca qualcosa, Claude fa domande.
5. **Guarda** cosa ha generato sulla tela.
6. **Rifinisci**, in tre modi:
   - **chat** per i cambi grandi ("sposta le prove di fiducia sopra i
     prezzi", "fammi 2–3 alternative di questa pagina");
   - **commenti** cliccando su un punto preciso ("più spazio attorno a
     questo bottone"). Se un commento sembra ignorato, incollalo in chat:
     è un problema noto;
   - **modifica diretta** sulla tela: trascina, ridimensiona, allinea.
7. **Esporta o condividi** quando va bene.

## 3. Consigli che funzionano

- **Parti semplice**: prima struttura e testi, poi dettagli e rifiniture.
- **Sii preciso**: "non mi piace" non aiuta; "riduci lo spazio tra i campi
  a 8 px" sì. Se non sai come dirlo, descrivilo al brain e lui lo traduce.
- **Chiedi alternative**: 2–3 opzioni da confrontare sono più rapide che
  indovinare.
- **Chiedi una revisione**: Claude può controllare accessibilità, contrasto,
  gerarchia delle informazioni e usabilità.
- **Pensa subito al telefono**: dillo se la pagina deve funzionare su
  mobile e desktop (per un sito, sempre).
- **Salva prima di cambiare strada**: "Salva quello che abbiamo e prova un
  approccio completamente diverso". Non c'è ancora una cronologia delle
  versioni, quindi salva tu i punti buoni.
- **Una persona alla volta**: la modifica contemporanea in due è ancora
  poco affidabile.

## 4. Condividere e passare a Claude Code

- I design nascono **privati**. Con **Share** scegli chi può vedere,
  commentare o modificare: così chi deve approvare può guardare e
  commentare.
- **Export** (in alto a destra): .zip, PDF, PPTX, HTML, oppure invio ad
  altri strumenti. Per il nostro sito **non** usiamo l'invio diretto a
  hosting come Netlify, Vercel o Wix: pubblicare è un'azione che fa una
  persona, dopo i controlli del brain.
- **Handoff to Claude Code** → **Send to local coding agent**: passa il
  design al Claude Code sul tuo Mac, che continua dal tuo lavoro invece di
  ripartire da uno screenshot. In alternativa, da Claude Code, `/design`
  importa un design nel codice del sito (la pagina ufficiale: "From Claude
  Code, use /design to import a design into your codebase"). Il brain poi
  costruisce, controlla con gli screenshot e prepara l'anteprima (skill
  `website`, passi 6–9).

## 5. Limiti da sapere

- Consuma gli **stessi limiti di utilizzo** di Claude e Claude Code: una
  sessione lunga di design riduce quello che resta per il resto.
- È in **beta**: se compare "chat upstream error", apri una nuova scheda di
  chat nello stesso progetto.
- L'import di un design system è buono quanto la sua fonte.
- **Mai** dati di pazienti, referti o screenshot con dati personali nel
  contesto di un design.

## 6. Cosa fa il brain per te

- Prepara il piano di design e il prompt da incollare (passo 4).
- Ti dice, passo per passo, dove cliccare, e ricontrolla la pagina ufficiale
  se qualcosa è cambiato.
- Traduce i tuoi "non mi convince" in richieste precise.
- Dopo l'handoff, fa tutto il resto fino all'anteprima; la pubblicazione la
  fai tu (o chi decidete).
