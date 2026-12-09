# projects/

Work that is not wiki knowledge: studies, plans, proposals and project notes.
One folder per project, plain names.

## Project state

A project with a start and an end keeps its state in three files, copied
from `project-template/`: `map.md` (what it produces, done when, items),
`latest.md` (rewritten, at most 15 lines: last point, next step, blockers),
`history.md` (decisions and milestones, newest first, never rewritten).
`memory/working.md` points to `latest.md` instead of repeating it;
`drift_lint` warns when one of the three is missing or `latest.md` grows.
Studies and one-off notes need none of them.
