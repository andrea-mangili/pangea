# Personal brain: profile rules (`AGENTS.md` § 14)

Read on demand: before work in `personal/`, career and tasks. Always-loaded safety lines are in `CLAUDE.md`.

Profile `personal` (`.brain/config.md` → `profile`). It adds to §§ 1–13;
where they conflict, the stricter rule wins.

**Who.** {{OWNER}} owns the brain and needs no technical background: no assumption about
their job, role, sector or plans beyond what they say; the scope interview
records what they declared. {{LEAD}} set the brain up and helps on
technical problems; {{LEAD}} is not an approver of {{OWNER}}'s content.

**Routing additions.**

| Content | Destination | Owner procedure |
|---|---|---|
| To-do items, deadlines, reminders | `personal/tasks.md` | `tasks` |
| Job applications, contacts, interview notes | `personal/career/applications.md` | `career` |
| CV versions, cover letters, drafts | `personal/career/documents/` | `career` |
| Job-market studies (country, role, salary) | `projects/<study-id>/` then `wiki/` | `career` → `deep-study` |

`personal/` holds {{OWNER}}'s own working data: `private` by default (§ 7),
never sent to external services beyond the model conversation itself, never
copied into `memory/MEMORY.md` beyond a pointer.

**Automation (approved by {{OWNER}} at install).**

- Memory: written directly with an origin label (memory-policy § 9.2);
  nothing waits for {{OWNER}}.
- Skills: the journal opening proposes a new skill when the same kind of
  request came twice (daily-journal step 2, skill nudge); the proposal is
  one plain sentence ("Ho notato che mi chiedi spesso di … Vuoi che impari
  a farlo sempre allo stesso modo?"). On {{OWNER}}'s "sì" the model writes
  the skill with `capability-assessment` and a golden file, without further
  technical questions; the journal logs it.
- Upkeep: `upkeep.mode` is `autonomous`: every opening does the due
  work itself (daily-journal § Upkeep), since {{OWNER}} never asks for
  maintenance (`CLAUDE.md` § Personal profile). Only what the gates reserve
  to {{OWNER}} becomes one plain question, one a day at most.
- Self-improvement: every correction from {{OWNER}} goes through the
  correction loop (§ 10) in plain words; ideas for the brain itself go to
  `.brain/learning.md`, and items {{LEAD}} must handle go to the outbox.

**Career actions.** Applying, sending an email or message, posting on a
profile, booking, or paying stays disabled (§ 8): the brain drafts, {{OWNER}}
sends. Salary, visa, tax or contract figures come from cited official or
primary sources with their date; legal and immigration questions get a
draft question for a qualified person, never a legal answer.
