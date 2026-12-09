---
name: voice
description: Learn how the owner writes, from text they wrote themselves (sent emails, posts, pasted text, drafts they corrected), and keep one rule file per channel that later drafts read. Rules come only from what three items or more do, each with its count; the owner's corrections win over the material.
when_to_use: The owner asks the brain to learn their voice or style, hands over emails or posts for it, accepts the one-time offer, or a draft in their name is about to be written and a voice file exists. Not for writing the draft itself, not for editing someone else's text.
compatibility: "Claude Code 2.1.281+; a mail connector or a LinkedIn export is optional (pasted text works)"
metadata:
  version: 0.1.0
  outcome: [memory/voice/, memory/log.md, .brain/config.md]
  feeds_into: []
  status: "created 2026-11-24 (Pangea 0.3.64 item 29 G12); scripts tested, semantic behavior not yet evaluated"
---

# voice

A draft in the owner's name sounds like them only if the brain knows how they
write. This skill reads what they wrote, finds what repeats, and keeps it as
short rules in `memory/voice/<channel>.md`. Every draft in their name (email,
post, message) reads that file first.

## Contract

- Non-goals: writing the draft itself; editing someone else's text; sending,
  replying or changing anything in a mail tool.
- Mode: main context. Inputs: text the owner wrote (private at most), read-only.
- Outputs: `memory/voice/<channel>.md`, a `memory/log.md` entry, `voice.offer`
  in `.brain/config.md`. Rollback: `git revert`.
- Gates: none beyond the one-time offer; a no is kept.
- Quality: rules need three items; `scripts/personal_data.py` on every file;
  tests `.brain/evals/hooks/test_voice.py`. Feedback: `.brain/learning.md`.

## The offer: once, and a no is kept

`.brain/config.md` → `voice.offer`: `not-asked` (default), `accepted`,
`declined`; `voice.offer_date` holds the day of the answer.

- Offered at setup (define-scope, tools phase) or, later, the first time a
  session sees a source it could learn from (a mail connector or `gws` in the
  session, a LinkedIn export in `raw/`) while `voice.offer` is `not-asked`.
  One question: what it would read, what it writes, that it can be undone.
- The answer is written to `voice.offer` at once, with the date. `declined`
  is never asked again: after a no, only the owner asking the brain to learn
  their voice runs the skill.
- `accepted`: run now when the material is there; otherwise say what brings
  it, and run when it arrives.

## Channels

One file per channel, never mixed: a rule learned from emails never governs a
post. Default channels: `email` (emails, direct messages) and `posts`
(LinkedIn and similar). A brain may add its own (`slides`, `papers`).

## Read: up to 30 items the owner wrote

| Source | Channel | How |
|---|---|---|
| Sent mail | email | the session's mail tool, read-only: sent mail of the last 90 days (`in:sent newer_than:90d`), each thread read whole |
| LinkedIn export | posts | `Shares.csv` from LinkedIn's data export, saved in `raw/`: `scripts/linkedin_posts.py <path>` prints the newest posts |
| Pasted | either | each post or email the owner pastes is one item |
| Corrected drafts | either | a draft the brain wrote and the owner changed (this chat, or a journal line since the last run): the owner's version is the item, the change is a correction |

No mail tool and no export: say so and ask for pasted text. Never ask for a
password or a key; never send, reply or change anything in the mail tool.

**Only the owner's words.** Cut quoted replies (`>` lines, everything below
"On … wrote:" / "Il giorno … ha scritto:"), signatures, forwarded text. Skip
auto-replies, out-of-office, calendar mail, newsletters, one-line replies.
Fewer than 5 items left: stop, write nothing, say what brings more.

## Rules

A rule is something **three items or more** do, written as an instruction
with its count: `Open with the result, never a greeting (5 of 6)`.

- **Words I use**: phrases back in three items or more.
- **Words I never use**: what the owner corrected out, and what is common in
  the channel but absent from every item (hashtags, emojis, "excited to
  announce"), marked `(in none of 6)`.
- **A correction wins**: written `(your correction, YYYY-MM-DD)`, never
  replaced by a count.
- **A re-run merges**: read the file first; counts are updated; a new rule
  needs three items; a rule the new items contradict is reported, never
  changed in silence; corrections stay.

## The file

`memory/voice/<channel>.md`:

    ---
    channel: <channel>
    updated: YYYY-MM-DD
    items: 6 posts, YYYY-MM-DD to YYYY-MM-DD
    trust: user-said
    ---

    # Voice, <channel>

    ## How I open
    ## Length
    ## Sentence shape
    ## Words I use
    ## Words I never use
    ## How I close
    ## Excerpts

**Excerpts**: at most three, two lines each, quoted from the items. No name of
another person or company, no email, phone number or link. After writing, run
`scripts/personal_data.py memory/voice/<channel>.md`; exit 1: remove each line
it names and run it again. It cannot see names: read every excerpt once more.

## Write and report

Write the file (it is the owner's own words and counts: no approval step,
undone with `git revert`), log `## [YYYY-MM-DD] write | voice-<channel>` in
`memory/log.md`, and tell the owner in two lines: how many items, how many
rules, the path. Rules seen in fewer than three items are named as left out.

## Using it

Before any draft in the owner's name, read the channel's file; a draft that
breaks a rule says which and why. When the owner corrects a draft, the change
is a correction for the next run (journal line `voice correction: <channel>`).
