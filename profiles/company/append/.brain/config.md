
### Company profile controls

| Control | Mechanism | Status |
|---|---|---|
| Prompts containing an Italian tax code (valid check character) are blocked before they are sent | `patient-data-guard.py` (UserPromptSubmit `block`) | enforced; live probe at install |
| Tool inputs containing one are denied (writes, commands, fetches) | `patient-data-guard.py` (PreToolUse `deny`) | enforced |
| Tax codes in tool output are redacted before the model sees them (the tool has already run) | `patient-data-guard.py` (PostToolUse `updatedToolOutput`) | enforced; live probe at install |
| Names, dates of birth, sample IDs, clinical free text | none | **not detected**: convention (`AGENTS.md` § 14) |
| Read-deny for sequencing/analysis files (`*.fastq*`, `*.fq*`, `*.bam`, `*.sam`, `*.cram`, `*.vcf*`, `*.biom`), Mail and Messages; data folders added at scope | permissions `deny` (also applied to the Bash sandbox) | enforced-live after the install probe |
| Data file types never versioned | `.gitignore` | enforced (Git) |
| Clone fast-forwarded from the shared remote at session start; never merge/rebase/force | `git-sync.py` | enforced |
| Error reports and feedback surveys off (surveys can offer transcript sharing) | settings `env` | enforced |
| Roles and approvals by role; claims registry; no clinical interpretation for real patients | `AGENTS.md` § 14, `.brain/roles.md` | convention |
