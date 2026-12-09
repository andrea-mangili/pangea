# Claude Code changelog (SYNTHETIC FIXTURE — not a real release)

> Synthetic data for the source-watch golden tasks. Version numbers are
> fictional (9.x) so they can never be confused with real releases.

<Update label="9.0.2" description="January 2, 2099">
  * Added `PreCompact` hook field `trigger_reason` so hooks can tell manual from automatic compaction
  * Changed `permissions.deny` rules for `Edit(...)` to also apply to the Bash sandbox write list by default
  * Fixed the Windows installer showing a blank progress bar
  * Fixed a rendering glitch of the spinner in the VS Code extension dark theme
  * Added `mantle-v2` upstream provider to the Claude apps gateway
  * Fixed routines ignoring the Custom network allowlist when a connector was also enabled
  * Added `OTEL_SPAN_BATCH_SIZE` to tune OpenTelemetry export batching
  * Changed skill frontmatter: `when_to_use` is now merged into `description` for the listing budget
</Update>

<Update label="9.0.1" description="January 1, 2099">
  * Fixed a typo in the `/help` output
</Update>
