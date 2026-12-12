---
id: brain-intake-plan
status: draft
schema_version: 1
updated_at: {{DATE}}
---

# Intake plan

Materials the people will give the brain, in the order the brain asks for
them. Rows are confirmed at scope (`define-scope` § 5, from the Use block
U2); afterwards the brain keeps this file current. Types and locations
only, never contents. Data rules: `AGENTS.md` § 14 and
`.brain/data-classification.md`.

**How the brain uses it.** At each journal opening, and right after the
step named in "When", the brain checks the rows whose "Before" conditions
are all met and asks {{LEAD}} for the next one, by name, in one Italian
line: what, why now, what to check first. It never asks for a `never` row
and refuses it if offered (`AGENTS.md` § 14). It asks for one item at a
time; a row becomes `received` only after the checks in "Before" passed.

Status: `expected` · `asked` · `received` · `deferred` · `never`.

| ID | Material | When | Before (checks by the person) | Then (what the brain does) | Status |
|---|---|---|---|---|---|
| IN-1 | `memoria-personale.md`: answer of the personal assistant to the migration prompt | scope approved (phase C2) | {{LEAD}} marked outdated items; no patient or third-party data | read as L0 private data, never copied; candidates and questions only | expected |
| IN-2 | Specification for anonymising report PDFs (Markdown) | first session on the anonymiser work row, after scope | no real values from reports (names, dates, codes, results) used as examples | requirements of the anonymiser; questions on gaps | expected |
| IN-3 | Existing anonymiser script (code only) | same session, after IN-2 | code files only, no PDFs or outputs in the folder | `onboard-existing-system` (read, never run); system card | expected |
| IN-4 | Report layouts: public sample reports of each lab, synthetic reports, or masked skeletons from a local script the brain writes | after IN-2 and IN-3 | {{LEAD}} checked each file: no real value left | fixtures; anonymiser and extractor built and tested on these only | expected |
| IN-5 | Work log (Word, about 650 pages) | after IN-4, once the brain has written and tested a local converter and identifier check | {{LEAD}} ran the converter on the original Word on their own Mac; check reports zero identifiers; patients replaced by a generic placeholder, no pseudonym key | ingested in parts (`llm-wiki`), as a private source | expected |
| IN-6 | De-identified real reports | only if the advisor's written decision allows it, recorded in `.brain/data-classification.md`, and the anonymiser passed its tests | the anonymiser's check passed on that file; {{LEAD}} reviewed it | as the decision allows; until then, never | deferred |
| IN-7 | Pseudonym key tables (any file linking codes to patients) | never | — | refuse; say it stays off the brain, the repository and Claude | never |
