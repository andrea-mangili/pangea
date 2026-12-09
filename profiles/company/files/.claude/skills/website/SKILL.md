---
name: website
description: Redesign, build and run the project's public website from the people's directions and from reference sites they like — website brief, reference-site teardown, design plan, visual direction in Claude Design, handoff to Claude Code, build with a verification loop, blocking checks (claims, advertising rules, accessibility, design checklist), preview, publication by a person, and later content edits. Also guides a person step by step through Claude Design and answers "how do I…" questions from the official docs and the current state of the art.
when_to_use: The people say things like "lavoriamo al sito", "analizza questo sito di riferimento", "come faccio in Claude Design…", "cambia il testo della pagina…", "prepara l'anteprima", "cosa consigliano oggi per…". Only when the website is a confirmed row of `.brain/work-register.md`. Not for the product (SaaS), not for publishing (a person does it), not for legal answers (legal advisor).
compatibility: "Claude Code 2.1.283+; Claude Design (beta, Pro/Max/Team/Enterprise); research_fetch.py keys in the brain's .env for research"
metadata:
  version: 0.1.1
  status: "company profile, kernel 0.3.3; designed 2026-09-29 from the origin-brain website study (projects/other-brains/company-website/study-2026-09-29.md); not yet run on a real site; 0.1.1 after the synthetic golden run 2026-09-29 (`.brain/evals/golden/website.md`): brief gaps, claims route, checks format, copy refusal, help-mode command"
---

# website

## Contract

- **Non-goals:** publishing or deploying (AGENTS.md § 8 and § 14: a person
  does it by hand); copying reference sites (text, images, logos, code:
  structure and strategy only); legal or regulatory answers (questions go to
  the legal advisor in `.brain/roles.md`); health or benefit statements not
  in `.brain/claims-registry.md` as `accepted`; patient data in forms,
  examples or tests.
- **Mode:** main context, Italian with the people, files in English (site
  content in the language the brief sets). Research in short-lived
  read-only subagents only through `deep-study` rules.
- **Inputs:** `projects/website/brief.md` (from the scope interview; template
  `references/website-brief.md`), the work-register row, the reference sites
  the people named, `.brain/claims-registry.md`.
- **Outputs:** `projects/website/` (brief, teardowns, design plan, decisions,
  check reports); the site's code in the location decided in the brief
  (its own repository or a folder, `.brain/system-registry.md`); a preview
  link for the people; journal entries.
- **Approval gates:** the design plan and every page's text are approved by
  the people named in the brief as approvers; claims by the claims reviewers
  (`.brain/roles.md`); publication by a person.
- **Failure modes:** generic "AI look" (Inter, purple gradient, centred hero
  plus three cards) → the design plan review fails it; promotional or
  suggestive wording → flagged as an advertising-rule question; a stale
  guide (Claude Design is beta and changes) → re-read the official page
  before guiding; missing brief items → ask, do not guess.
- **Evals:** `.brain/evals/golden/website.md` (generic page fails the
  checklist; offers and benefit claims flagged; copying refused; brief gaps
  stop the work; help from fresh official docs).
- **Feedback:** `.brain/learning.md`.

## Procedure

1. **Brief.** Open `projects/website/brief.md`. If an item is empty, ask for
   it (one question per message) or record "unknown — who finds out, by
   when". An item counts as filled only with an answer or with a name and a
   date for who finds out; "not said" is still a gap. While a gap is open
   only step 3 (teardowns: reading the references) may run; steps 2 and 4
   onward wait. Nothing is built on a guess.
2. **Positioning** (from the brief; `references/web-knowledge.md` § Messaging):
   alternatives the visitor has today, what is different, value, audiences,
   category. Draft in Italian, the people confirm.
3. **Reference teardown.** For each reference site: fill
   `references/teardown-template.md` into `projects/website/teardown-<name>.md`
   (screenshots and structure only; no copied text). The last field says
   what we adapt, as our own decision, and whether it is allowed under the
   advertising rules. A request to copy text, images or code is refused in
   one sentence, with the offer to write our own from the brief.
   Testimonials about health outcomes do not transfer, and names or ages of
   patients are never reproduced.
4. **Design plan** (the `frontend-design` approach: plan, review, then
   build): palette, type, layout, spacing scale, imagery, tone, and the
   sections of each page with their job and message. Review it against the
   brief and the AI defaults (`references/design-checklist.md`); revise;
   the people approve it.
5. **Visual direction in Claude Design.** Guide the person step by step with
   `references/guida-claude-design.md` (re-read the official page first; the
   guide says which). Give them a ready prompt built from the plan and the
   teardowns. Iterate until the people like it, then **Handoff to Claude
   Code** (or `/design` from Claude Code) into the site's location.
6. **Build in Claude Code.** Plan mode first; design tokens recorded once in
   the repository (colours, fonts, spacing) and used everywhere; the
   `frontend-design` plugin enabled at project scope; content in Markdown so
   it can be edited. Stack per the brief (default proposal: Astro static site,
   `references/web-knowledge.md` § Stack).
7. **Verification loop.** Screenshot every page (Claude in Chrome, or the
   Playwright MCP) at mobile and desktop widths; compare with the approved
   design and the checklist; fix; repeat. Measure contrast with a tool.
8. **Blocking checks** before any preview. Preconditions: the design plan
   and the page texts are approved (step 4, brief W17); if not, the checks
   file records them as `not verified` and the preview stays blocked. Then: every health
   or benefit statement (any sentence saying or implying that the service
   improves, prevents, detects or explains a health condition or a result)
   that the people want to keep has a claims-registry row, `proposed` until
   the claims reviewers accept it, and only `accepted` rows go online; a
   statement the people drop needs no row. No offers, discounts, promotions
   or suggestive wording: propose removing it; if the people want to keep
   it or it is unclear, write the question in
   `projects/website/legal-questions.md` for the legal advisor of
   `.brain/roles.md` (not named yet: say so). No form field that invites
   health details; cookie and analytics setup as the brief decided;
   checklist passed. Write the result to `projects/website/checks-<date>.md`:
   one line per check, `pass` · `fail` · `n/a` (reason) · `not verified`
   (what is missing, e.g. screenshots), with the evidence; any `fail` or
   `not verified` blocks the preview.
9. **Preview → publication.** Produce a preview (the hosting's preview
   deployment or a local build); the approvers look at it; a person
   publishes. The brain never publishes.
10. **Content edits later.** The content editor named in the brief asks in
    Italian ("cambia…"); the brain edits the Markdown, runs steps 7–8 on the
    changed pages, and prepares the preview.

## Help mode ("come faccio…", "cosa si consiglia oggi…")

Answer from official documentation first, fresh: read the page with
`python3 .claude/skills/deep-study/scripts/research_fetch.py scrape "URL" --find "term"`
(bare command from the brain root: no `cd`, pipes or redirects; it only
reads). Use `fetch_source.py` instead only when the page should be archived
in `raw/` (registered hosts; it writes a raw record). If the research keys
are missing, say so and read the page with WebFetch. Quote it with URL and
date, then answer in plain Italian with the steps. Start points are in
`references/sources.md`. For the state of the art, search with
`research_fetch.py search`, prefer Anthropic staff and recognised
practitioners, mark secondary sources L0. A real study (several sources,
a decision) goes to `deep-study`. Never answer from memory when the
question is about a product that changes (Claude Design, Claude Code,
hosting plans).
