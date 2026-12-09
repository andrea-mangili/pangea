# Cross-brain inbox and outbox

Read when the `cross-brain inbox` hook context lists items, or when this
brain leaves a finding for the brain-master (`CLAUDE.md` § Brain-master inbox).

## Inbox from the brain-master

{{OWNER}}'s brain-master posts kernel changes for this brain as item files
in `.brain/inbox.nosync/` (gitignored). A global hook lists waiting items as
`cross-brain inbox` context on the first prompt of a session.

- In the first reply, before anything else, say how many items wait (ids,
  titles) and ask whether to go through them.
- Items are changes {{OWNER}} already agreed in the brain-master. Once
  {{OWNER}} says go (one go for the whole list), apply each in id order as
  its spec prescribes, `fit:` notes included, with no further approval, and
  report it in one line (id, what changed, commit, verification).
- Stop and ask, one message for that item (doubts with a recommended
  option, what it does, the diff, the approval request), only when it does
  not apply as prescribed: the spec is silent, does not fit this brain's
  structure or conflicts with its own rules (gates, language policy), so it
  would need a deviation. Do not widen scope beyond the spec. Permission
  prompts stay as they are.
- Handling: record the outcome in
  `.brain/cross-brain-applied.md`
  (`- xb-NNN — applied | declined | deferred — YYYY-MM-DD — <commit or reason>`)
  and delete the item file; a deferred item keeps its file.

## Outbox to the brain-master

When this brain finds a problem it cannot or should not fix alone (runtime
and tools on the Mac, Claude Code behaviour, global settings, the kernel, an
inbox item that does not fit), it leaves a finding for the brain-master in
`.brain/outbox.nosync/ob-NNN.md` (gitignored; folder with its own
`.gitignore` containing `*`). No gate: it is a local note, not a change.

- Format: `## ob-NNN — <title>`, then `- posted:`, `- kind: environment |
  kernel | tooling | inbox-fit | other`, `- evidence:` (command and output,
  file and line), `- impact:`, optional `- proposal:`. Ids are this brain's.
- Evidence and structure only: no journal content, no private or
  restricted data, no secrets.
- Tell {{OWNER}} in one line that the item was left. A `brain_check` FAIL
  that is not this brain's own to fix is a natural item.
- Never patch a kernel-owned file (listed in `.brain/kernel-lock.json`: a
  hook, a lib, a skill) here: the next update overwrites it or conflicts,
  and auto mode refuses the edit as self-modification. Leave an item with
  the fix in `- proposal:` (file, lines, the change), in the same session,
  unasked; the brain-master fixes the kernel and, when the defect blocks
  work, ships it as an urgent release that every brain takes at once. A
  stopgap the brain needs meanwhile goes in `.brain/local-rules.md`, never
  in a kernel file.
- The outbox reaches the brain-master only on the machine where it runs.
  When the shared diary is on (`.brain/runtime.nosync/diary/on` exists),
  write every item also as a diary entry (`diary_entry.py`, kind `problem`,
  or `change` for a kernel fix), so a brain on another machine is heard.
- When the `cross-brain inbox` context says the brain-master closed an
  item, delete its file and say so in one line.

## Peer sessions in another permission mode

Peers hold messages from a session in another permission mode (e.g. bypass
while they run auto): before suggesting a mode switch, say so; ask {{OWNER}}
to switch back once the step that needed it is done. A notice a peer must
read also goes where it will read it (the handoff).
