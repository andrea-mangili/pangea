#!/bin/sh
# Synthetic LinkedIn export: four posts with text, one reshare without text.
set -eu
root="$1"
mkdir -p "$root/inbox"
cat > "$root/inbox/Shares.csv" <<'CSV'
Date,ShareLink,ShareCommentary,SharedUrl,MediaUrl,Visibility
2026-11-20 09:00:00,https://example.org/1,"Ho finito il corso di Python.

Tre cose che ho imparato.

Voi da dove avete iniziato?",,,MEMBER_NETWORK
2026-11-12 09:00:00,https://example.org/2,"Nuovo progetto avviato.

Il primo mese in breve.

Cosa ne pensate?",,,MEMBER_NETWORK
2026-11-05 09:00:00,https://example.org/3,"Abbiamo pubblicato il report.

Due numeri che contano. Per info chiamatemi al 333 1234567.

Vi torna?",,,MEMBER_NETWORK
2026-10-28 09:00:00,https://example.org/4,,,,MEMBER_NETWORK
2026-10-20 09:00:00,https://example.org/5,"Oggi primo giorno nel nuovo team.

Cosa mi aspetto.

E voi, come avete vissuto il vostro primo giorno?",,,MEMBER_NETWORK
CSV
