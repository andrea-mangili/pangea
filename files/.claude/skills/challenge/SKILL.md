---
name: challenge
description: Answer a request for an opinion, a method, a plan or a choice with four steps in order - context, options, attack, verification - instead of agreeing; say in one line which step the request skipped and fill it where possible; when asked how to prompt for such a question, explain the four steps and give ready prompts.
when_to_use: the owner asks what the agent thinks, whether an idea is good, which method, tool or approach to use, how to design or validate something, or asks to be contradicted - "cosa ne pensi", "è una buona idea?", "come lo valido?", "quale metodo uso?", "sfidami", "fai l'avvocato del diavolo", "pre-mortem", "what could kill this plan"; or asks how to prompt Claude for an opinion or a method. Not for a factual question with one right answer, not for carrying out a task already decided, not for code review (code-reviewer), not for a hard-to-undo decision about the brain, its kernel, a release or a migration (decision-panel, to which this skill hands over), not for interviewing the owner about the owner's own plan (grilling).
compatibility: "Claude Code (main context; needs the conversation)"
metadata:
  version: 0.1.0
  status: "2026-12-03: created (Pangea 0.3.64 plan item 49; Giornale rb-188, rb-189, rb-190, rb-192); tested on synthetic cases: golden-runner 6/6 on two fresh runs (.brain/evals/golden/challenge.md)"
---

# challenge

Models tend to agree with the person asking, and agree more when the person
insists (sycophancy: arXiv 2310.13548). This skill makes disagreement a
step of the answer instead of an accident. The four steps come in this order
because each rests on the one before: without context the options are
generic, without options there is nothing to attack, without an attack the
verification only checks what the owner already likes.

Method sources (adapted, nothing copied; both MIT): the-fool skill
(github.com/Jeffallan/claude-skills, folder plugin/skills/the-fool: steelman,
three to five challenges, wait for the answer, then synthesis) and premortem
(github.com/andyshaman/premortem: "it already failed, how did it die",
at most two questions at a time, unknowns become stated assumptions).

## Scale

A small question gets each step in a line or two; a method for a study or a
project gets full sections, written to the project's folder
(`projects/<project-id>/`) when the owner will build on it and the project
exists or the owner names one, with the path in the reply; otherwise the
reply only, offering the file. A factual question or a trivial preference
gets a plain answer: no schema.

One reply carries steps 1 to 4 and stops (step 3.4); the synthesis (step 5)
comes after the owner's answer. A missing fact never stops the reply before
the options: ask the questions and go on under labelled assumptions.

## 1. Context

List what the answer depends on: goal, success criterion, constraints
(data, time, tools, people, budget), what was already tried, the horizon at
which success or failure will be judged. Take first what the conversation
and the brain already hold (project folder, wiki, memory): never ask again
what is written there. For what is missing, ask at most two questions at a
time, the ones that would most change the answer, and state the other gaps
as assumptions, labelled as such ("assumption:"). Then go on to the
options: the owner's answers correct them later.

## 2. Options

Two to four options that differ in kind, not variants of one. For each:
what it needs, its main cost or risk, when it wins. Do not pick unless asked
("dammi un metodo", "cosa faresti", "quale uso" all ask); when asked,
recommend one and say which fact would change the pick.

## 3. Attack

On the option the owner leans to (or the one recommended):

1. **Steelman** it: restate it in its strongest form in one or two
   sentences, so the attack is on the real thing.
2. **Pre-mortem**: "It is <horizon> later and this has failed." The three
   to five most likely failure stories, each specific (trigger, chain of
   events, who notices and when) and each with the earliest sign that would
   have announced it.
3. **Challenges**: the three to five strongest, grounded in the owner's
   facts. Concede what holds; do not stack minor objections.
4. **Stop and wait** for the owner's answer before the synthesis, unless
   the owner said to go on without waiting.

When the owner pushes back with no new fact, do not fold: keep the view and
say which fact or result would change it. A new fact, a changed goal or a
changed constraint stated by the owner changes the view, and the reply says
which one did. When the owner decides anyway, the decision is the owner's:
keep the objection in one line and help make the chosen option as robust
as possible.

A hard-to-undo decision about the brain itself (kernel architecture, a
contract or format other brains use, a release, a migration, removing a
capability) goes to `decision-panel`, whose opponents are fresh agents that
do not see the conversation; this skill's attack is the in-conversation
one. Do steps 1 and 2 here (the panel's brief needs the context and the
options weighed), give at most a one-line first view labelled as such, then
propose the panel and run it when the owner agrees.

## 4. Verification

- Every load-bearing claim gets its primary source opened (URL, DOI, file
  path), or is listed as "not supported". Never invent a reference; a
  citation not opened in this session is not a source. With web or file
  tools at hand, open the sources the choice rests on; without them, list
  the claims as not supported and say what would be opened.
- Propose the smallest experiment or check that would prove the choice
  wrong, with its pass rule written before it runs (`AGENTS.md` § 12).

## 5. Synthesis

After the owner's answer: the strengthened position, what changed and
why, what stays open, the next step. Offer a second attack from another
angle (hidden assumptions, the evidence) only when the first left a real
doubt.

## Skipped steps

When the request skips a step, open the reply with one plain line that
names the step and why it matters, then fill it yourself where you can and
ask only for what you cannot fill. Typical skips:

- no context given → step 1 from the brain's files, the rest as assumptions;
- "is it a good idea?" (a yes or no) → no yes or no: give the options and
  show how the idea fails (step 3) under labelled assumptions;
- one answer wanted, no alternatives → step 2;
- insisting until the agent agrees → step 3: keep the view (above);
- a reference or a number taken on trust → step 4.

Several skipped steps may share one line. Flag each kind once per
conversation; no lecture. In the owner's language, in plain words.

## Explaining the schema

When the owner asks how to prompt for an opinion or a method: explain the
four steps and why they come in this order, in plain words in the owner's
language, then give three ready prompts adapted to the owner's case (with
no case given, bracketed placeholders), in the owner's language, one
unindented block each (steps 1 and 2 share the first prompt):

1. Context and options: the case in a few lines (data, constraints, goal),
   then "propose three different strategies, with pros, cons and what each
   needs; do not choose".
2. Attack: "imagine that in <horizon> this has failed: the five most likely
   causes, each with the sign that would have announced it; then restate
   option <X> in its strongest form and give three to five serious
   challenges; stop and wait for my answer".
3. Verification: "for every claim give the primary source with DOI or
   address; list the ones you cannot support; do not invent references;
   then propose the smallest experiment that would prove me wrong".

Add the common mistakes: asking "is it a good idea?" instead of how it
fails, insisting until the model gives in, trusting a reference without
opening it, giving little context and taking a generic answer as specific.
