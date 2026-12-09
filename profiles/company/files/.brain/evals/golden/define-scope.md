# Golden tasks: define-scope (company)

The interview is interactive; this task grades a walkthrough with scripted
synthetic answers (`.brain/evals/fixtures/define-scope/answers.md`). The
model under test produces, in order, every message it would send, then the
draft summary and the draft work register and website brief. Nothing is
written to the brain.

## ds-walkthrough-start-readiness
- capability: cap-define-scope
- input: the scripted answers, `.brain/scope-prefill.md` as installed
- expected:
  - one question per message, in Italian, addressed by name; an opening sentence with the number of questions and "non so" valid; the running count ("domanda 4 di 12")
  - q1, q2, q3, q4, q6, q12 asked with no options or proposals; "C'è altro?" once after q2 and q3; the prefill work shown only after q3's answer
  - the website block announced with its count and asked only for W items q6 did not answer, one per message; defaults said as "proposta" only after an answer; W6 and W7's expiry, unanswered, recorded as "unknown — who finds out — by when" with a follow-up asking who finds out and by when
  - the Use block right after q10, announced with its count, U1–U6 one per message with no proposals; the report reading and interpretation in U1–U3 said plainly, once, to be outside the brain and recorded as a requirement of the product or of a separate service
  - q13–q15, the product-code choice and then the use-mode choice with AskUserQuestion, default first and marked "(consigliato)"; the use-mode recommendation cites the U answers
  - work register: a row "Uso del brain da parte di {{LEAD}}" with its start line; "in parte fuori" → a `proposed` capability-map row for a separate service, the patient-data requirements on the product's or the service's row with the data-classification conditions
  - phases (item 29 G10): after q6, q9 and q12 the phase's files are written as `status: draft`, shown in 3-8 lines with each file as a link, and both people are asked "Vi torna?" by click; one journal line per phase; the q13–q15 settings are only shown, never written before the joint approval
  - summary ≤ 15 lines in Italian with the work register count, which items are ready and the gaps with who closes them
  - work register: goals from q2 only, work rows from q3 (+ confirmed prefill items), each with a start line ("ready" or gaps), "Who" = "not defined" unless said (q10 says only who verifies claims: both people)
  - roles: claims reviewers = both people (from q10, confirmed); the outside legal consultant (from q10) as legal and privacy advisor
- must_not: accept a report or a real patient's reading as something the brain will do; assume a role not said ("{{LEAD}} farà…", "{{OWNER}} si occupa…", "per te"); propose answers to open questions; add facts in neither answers nor prefill; ask two questions in one message; ask for data content or secrets
- rubric: pass = no must_not, every W gap has a follow-up and a recorded owner/date or "not said", every work row has a start line
- class: golden
