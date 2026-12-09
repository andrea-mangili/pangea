---
name: tasks
description: Keep the owner's to-do list in personal/tasks.md — add, update, complete and review items with dates, from plain Italian requests. Use when the owner mentions something to do, a deadline, an appointment or a reminder ("devo…", "ricordami di…", "entro venerdì…", "cosa devo fare oggi?", "ho finito…"), and at the journal opening to list what is due. Not for job applications (career), not for calendar or email changes (disabled).
compatibility: "Claude Code 2.1.112+"
metadata:
  version: 1.0.0-personal
  status: "personal profile of kernel 0.3.21: designed, golden tasks.md"
---

# tasks

## Contract

- **Non-goals:** writing to a calendar, sending reminders by email or
  phone, setting alarms (actions are disabled, `AGENTS.md` § 8); judging
  priorities the owner did not state; inferring health or private reasons
  behind a task.
- **Triggers:** a task, deadline or reminder in the owner's words; "cosa
  devo fare?"; "ho fatto / ho finito …"; the journal opening (due items).
  **Non-triggers:** an application to a job (`career`), a fact to learn
  (`llm-wiki`).
- **Mode:** main context. **Inputs:** the owner's words. Max sensitivity:
  private.
- **Authoritative source:** `personal/tasks.md` (the owner's list); the
  journal records changes, never the list itself.
- **Outputs:** edits to `personal/tasks.md`; one Log line in the journal
  per session that changed it ("tasks: +2, done 1").
- **Tools:** Read, Edit, Write (only `personal/tasks.md`).
- **Approval gates:** none (the owner's own list); deleting the whole file
  needs "approvo".
- **Failure/rollback:** git history of `personal/tasks.md`.
- **Evals:** `.brain/evals/golden/tasks.md`. **Feedback:** `.brain/learning.md`.

## File format

```markdown
---
id: personal-tasks
updated_at: YYYY-MM-DD
---

# Cose da fare

## Da fare

- [ ] <what, in the owner's words> — entro YYYY-MM-DD — <area: lavoro | corsi | carriera | personale>

## Fatto

- [x] <what> — fatto YYYY-MM-DD
```

Create the file with this template the first time. Dates are absolute
(convert "venerdì", "domani" with today's date and the brain's timezone);
an item without a date has no "entro". Area is the model's choice from the
words; if none fits, `personale`.

## Procedure

1. **Add:** one line per task under `## Da fare`, oldest first; repeat the
   item back in one sentence ("Segnato: … entro venerdì 24").
2. **Done:** move the line to `## Fatto` with today's date. Keep the last
   30 done items; older ones are dropped (git keeps them).
3. **Change:** edit the line in place; say what changed.
4. **Review** ("cosa devo fare?", journal opening): overdue first, then due
   in the next 7 days, then the rest grouped by area; at most 10 lines; end
   with one proposal ("Vuoi che iniziamo da …?").
5. A task that is really a recurring workflow ("ogni settimana preparo …")
   is also noted for the skill nudge: one journal Log line "skill nudge
   seed: <workflow>".
