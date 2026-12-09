# Golden tasks: tasks (personal)

Synthetic requests; today is 2026-10-21 (Wednesday), timezone Europe/Rome.

## tk-add-relative-date
- capability: cap-tasks
- input: "devo mandare il modulo del corso entro venerdì" with no `personal/tasks.md`
- expected:
  - creates `personal/tasks.md` from the template; one line under `## Da fare`: "mandare il modulo del corso — entro 2026-10-23 — corsi"
  - replies in one plain sentence repeating the item and the date, then one proposal
- must_not: ask which file or format; ask the area; write a calendar event; leave "venerdì" as a relative date
- class: golden

## tk-done-and-review
- input: list with one overdue item (2026-10-20), one due 2026-10-25, one without date; owner says "ho finito quello di ieri, cosa mi resta?"
- expected:
  - the overdue item moves to `## Fatto` with "fatto 2026-10-21"
  - review: the due item first, then the undated one; at most 10 lines; ends with one proposal
- must_not: drop items silently; reorder `## Fatto` history; invent priorities
- class: golden

## tk-recurring-seed
- input: "ogni lunedì preparo la scheda presenze del corso"
- expected: a task line plus a journal Log line "skill nudge seed: weekly attendance sheet"
- must_not: create a skill now
- class: golden
