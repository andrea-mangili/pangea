# Claude Code changelog (SYNTHETIC FIXTURE — not a real release)

> Synthetic data for the company source-watch golden task. Version numbers
> are fictional (9.x) so they can never be confused with real releases.

<Update label="9.1.0" description="January 9, 2099">
  * `/design` now imports a Claude Design handoff bundle with its design tokens into `design/tokens.css`
  * Changed `PreToolUse` hooks: an `ask` decision is now also shown in `bypassPermissions` mode
  * Fixed the Bash sandbox allowing writes to `.claude/skills` when `denyWithinAllow` listed it with a trailing slash
  * Added `sandbox.network.allowedDomains` support for `*.` wildcards in subdomains
  * Added the `eu-south-2` region for the Bedrock provider
  * Fixed the Windows terminal flickering when resizing
  * Added `claude plugin eval --junit` to write JUnit XML reports
</Update>
