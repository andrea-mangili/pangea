---
id: website-web-knowledge
source: "study-company-website-2026-09-29 in the origin-brain brain (claims re-read on raw page text 2026-09-29)"
freshness: "Re-verify product facts (Claude Design, Claude Code, hosting plans) before relying on them; standards and research change slowly. When the website domain exists in the wiki, ingest the L1 sources there and point to them from here."
---

# Web knowledge for the website skill

`[L1]` official or primary, `[L2]` recognised practitioner or research,
`(inference)` the model's reading. Quotes are verbatim.

## Building with Claude

- Without guidance an LLM landing page "will almost always conform to Inter
  fonts, purple gradients on white backgrounds, and minimal animations";
  Claude is "highly steerable with the right prompting". [L1]
  claude.com/blog/improving-frontend-design-through-skills (2025-11-12)
- Name the defaults to avoid: "Overused font families (Inter, Roboto, Arial,
  system fonts)", "purple gradients on white", "Predictable layouts"; use CSS
  variables for consistency. [L1]
  platform.claude.com/cookbook/coding-prompting-for-frontend-aesthetics
- The official `frontend-design` skill works "in two passes": a short design
  plan reviewed against the brief so nothing "reads like the generic
  default", and "Only after … should you start to write the code". [L1]
  github.com/anthropics/claude-code, plugins/frontend-design
- "Give Claude a check it can run: tests, a build, a screenshot to compare";
  "take a screenshot of the result and compare it to the original"; "Use
  plan mode to separate exploration from execution"; for larger features
  "have Claude interview you and write a spec". [L1]
  code.claude.com/docs/en/best-practices
- Claude in Chrome: "Design verification: build a UI from a Figma mock, then
  open it in the browser to verify it matches"; needs a direct Anthropic plan
  and `/login` (not API keys). [L1] code.claude.com/docs/en/chrome
- Anthropic's own harness: Claude "gravitates toward safe, predictable
  layouts"; an evaluator with the Playwright MCP screenshots the page; graded
  on design quality, originality, craft, functionality. [L1]
  anthropic.com/engineering/harness-design-long-running-apps
- Claude Design → Claude Code handoff "continues from your existing work
  instead of starting over from a screenshot". [L1]
  support.claude.com/en/articles/14604416
- An artifact "is one self-contained page with no backend": previews, not the
  site. A recorded design system has "higher precedence than its own
  choices". [L1] code.claude.com/docs/en/artifacts

## Design fundamentals

- Contrast (WCAG 2.2 SC 1.4.3, AA): text "at least 4.5:1"; large-scale text
  "at least 3:1". [L1] w3.org/TR/WCAG22
- Body text "15–25 pixels on the web", line spacing "120–145%", line length
  "45–90 characters"; "Use centered text sparingly". [L2]
  practicaltypography.com/summary-of-key-rules.html
- Trust: "design quality, up-front disclosure, comprehensive and current
  content, and connection to the rest of the web". [L2]
  nngroup.com/articles/trustworthy-design
- "Make it easy to verify the accuracy of the information on your site";
  "Show that there's a real organization behind your site". [L2]
  credibility.stanford.edu/guidelines (2002)
- Design tokens: named values (colours, type sizes, spacing) defined once and
  reused; a W3C Community Group format exists (draft). (inference: they keep
  an AI consistent across pages)

## Messaging

- Positioning starts from "competitive alternatives, or what would customers
  do if our solution didn't exist"; then differentiated capabilities, value,
  target customers, market category. [L2]
  aprildunford.com/post/a-quickstart-guide-to-positioning
- "Treat your homepage as an elevator pitch…"; a "concise tagline … who you
  are and what you do"; CTAs "specific", not "Click Here, Explore, or Learn
  More". [L2] nngroup.com/articles/homepage-design-principles
- Health is a "Your Money or Your Life" topic; in E-E-A-T "trust is most
  important"; ask "Who, How, and Why"; content "written or reviewed by an
  expert". [L1] developers.google.com/search/docs/fundamentals/creating-helpful-content
- AI content is fine if it adds value; "many pages without adding value …
  may violate Google's spam policy on scaled content abuse". [L1]
  developers.google.com/search/docs/fundamentals/using-gen-ai-content

## Stack (proposals, to confirm in the brief)

- Astro: "the web framework for building content-driven websites like blogs,
  marketing, and e-commerce"; zero JS by default. [L1 vendor]
  docs.astro.build/en/concepts/why-astro
- Vercel Hobby is "non-commercial personal use only"; commercial use needs
  Pro or Enterprise. [L1] vercel.com/docs/limits/fair-use-guidelines
- Cloudflare Pages Free: 500 builds/month, 20,000 files, 25 MiB per asset
  (2026-09-05); commercial terms to check. [L1]
  developers.cloudflare.com/pages/platform/limits
- Git-based CMS for a non-technical editor: Decap CMS ("for your Git
  workflow", editor UI), Keystatic (Markdown/JSON/YAML "editable by humans",
  no database). [L1 vendor]
- (inference) Moving hosting must not break the domain's email: check the
  DNS records (MX) before changing anything.

## Rules for a health professional in Italy (questions, not answers)

- FNOB code of ethics (2024-10-30), "Pubblicità informativa": allowed on
  titles, specialisations, "le caratteristiche del servizio offerto nonché il
  prezzo"; excluded "qualsiasi elemento di carattere attrattivo e suggestivo,
  tra cui comunicazioni contenenti offerte, sconti e promozioni". [L1]
  fnob.it/wp-content/uploads/2024/10/CODICE-DEONTOLOGICO.pdf
- L. 145/2018 art. 1 c. 525 (same exclusion for health professions): current
  text and scope for biologists not verified; legal advisor.
- Analytics without consent only if aggregate, single-site and unable to
  "single out" a person (Garante cookie guidelines 2021, § 7.2). [L1]
  garanteprivacy.it docweb 9677876
- Health data is a special category (GDPR Art. 9): forms must not invite it
  unless the legal advisor sets a basis. [L1]
- Accessibility Act: "Microenterprises providing services shall be exempt"
  (Directive 2019/882 Art. 4(5)); Italian transposition to check. WCAG is
  good practice anyway. [L1]
