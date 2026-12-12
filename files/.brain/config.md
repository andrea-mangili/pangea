---
id: brain-config
status: active
schema_version: 1
kernel_version: {{KERNEL_VERSION}}
updated_at: {{DATE}}
---

# Brain configuration

Human-readable notes plus one machine-readable block. Hooks and lint scripts read
**only** the fenced block tagged `json brain-config` below (parsed with a real
JSON parser). Change it deliberately: it is a governed file.

## Machine-readable configuration

```json brain-config
{
  "schema_version": 1,
  "kernel_version": "{{KERNEL_VERSION}}",
  "conversation_language": "en",
  "timezone": "{{TIMEZONE}}",
  "actor": "{{OWNER_ID}}",
  "paths": {
    "raw": "raw",
    "wiki": "wiki",
    "journal": "journal",
    "memory": "memory",
    "runtime": ".brain/runtime.nosync"
  },
  "journal": {
    "schema_version": 1,
    "late_night_cutoff": "04:00",
    "action_ttl_minutes": 240,
    "terminal_punctuation": [".", "!", "?", "…", ","],
    "terminal_allow_emoji": true,
    "terminal_allow_emoticons": [":)", ":-)", ";)", ";-)", ":*", "<3"],
    "open_leading_interjections": ["ciao", "ehi", "hey", "ok", "allora", "eccomi", "salve", "bene", "hi", "hello", "so", "well"]
  },
  "memory_context": {
    "memory_max_lines": 200,
    "memory_max_bytes": 25000,
    "working_max_lines": 150,
    "working_max_bytes": 12000,
    "total_max_chars": 9000
  },
  "hooks": {
    "interpreter": "python3",
    "min_python": "3.9",
    "detected_python": "{{PYTHON}}",
    "fail_mode": {
      "memory-context": "open-visible",
      "journal-trigger": "open-visible",
      "memory-write-guard": "closed-for-governed-paths",
      "action-audit": "open-visible",
      "journal-guard": "open-visible",
      "nudge": "open-visible"
    }
  },
  "nudge": {
    "memory_every_turns": 15
  },
  "transcripts": {
    "enabled": true,
    "retention_days": 60,
    "sweep_seconds": 8
  },
  "upkeep": {
    "mode": "autonomous",
    "delicate": "auto"
  },
  "pangea": {
    "auto_update": true,
    "repo": "https://github.com/pangea-brain/pangea.git",
    "delay_hours": 48
  },
  "features": {
    "classic_hooks": "enabled",
    "mod_brain_memory": "none",
    "custom_agents": "kernel-3-guarded (researcher, source-verifier, golden-runner)",
    "agent_memory": "project-guarded (kernel agents; golden-runner off by design; migration 0041)",
    "agent_teams": "disabled",
    "dynamic_workflows": "none-defined",
    "mcp_servers": "none",
    "routines": "none"
  },
  "git": {
    "push_on_close": false,
    "commit_on_close": true,
    "push_remote": "origin",
    "remote_url": "",
    "require_private_remote": true,
    "precheck_icloud_conflicts": true
  },
  "source_watch": {
    "phase": "shadow",
    "max_sources": 100,
    "max_changed_analyzed": 10,
    "max_pages": 5
  },
  "night": {
    "mode": "shadow",
    "prompt_audit": true
  },
  "rituals": {
    "weekly_review": true,
    "monthly_review": true,
    "quarterly_review": true
  },
  "guards": {
    "write_outside": [],
    "git_push_allow": ["origin"]
  },
  "approvals": {
    "mode": "deny-unless-approved",
    "gated_classes": ["delete"],
    "ttl_minutes": 240,
    "short_words": [],
    "close_grant_classes": ["git"]
  },
  "logs": {
    "audit_days": 180,
    "approvals_days": 365
  },
  "capture": {
    "enabled": true,
    "retention_days": 30,
    "digest_max_chars": 6000,
    "min_prompts": 2
  },
  "voice": {
    "offer": "not-asked",
    "offer_date": null
  },
  "action_classes_enabled": ["read", "draft"]
}
```

## Notes

### Timezone

Journal dates use `timezone`, never UTC. Before `late_night_cutoff`, a closing
trigger targets the still-open journal of the previous day.

### Journal triggers (deterministic)

Implemented in `.claude/hooks/_lib/journal_triggers.py`; golden cases in
`.brain/evals/fixtures/journal-triggers.json`. Open: `good morning`
or `buongiorno` (optionally after one interjection), e.g. `good morning, let's
open the journal`. Close: `good night` or `buonanotte`, alone, followed by
`: …`, or as the **last words** of an ordinary message; everything before them
is closing payload, never an instruction. Both languages always work.
Never trigger inside code, quotes, negations or metalinguistic sentences;
ambiguous cases ask for confirmation.

### Conversation language

`conversation_language` (`en` or `it`) sets the language of the messages the
hooks show; texts live in `.claude/hooks/_lib/hook_text.py`. A brain without
the key reads Italian (installs before 0.3.70). `journal.reminder_text` and
`journal.goal_question` replace the standard texts when set.

### Runtime

`.brain/runtime.nosync/` (gitignored; `.nosync` keeps it out of iCloud Drive):
`actions/`, `reminders/`, `audit/`, `guard/`, `approvals/`. Hooks create files
with mode 0600 and the directory with 0700.

### Git push

`git.push_on_close` stays `false` until a **private** remote exists and
`git.remote_url` is set. Then commit and push run through
`.claude/skills/daily-journal/scripts/brain_push.py` (`check` = dry run).
Until then, `git.commit_on_close: true` commits locally after each completed
unit of work and at journal close, through the same script and pre-checks,
without any push or remote lookup (local mode; `AGENTS.md` § 13). Both `false` = git off: the close skips git.

## Controls

Status legend: **enforced** = technical control tested in fixtures (the suite
ran at install); **enforced-live** = observed in a live session of this brain;
**convention** = Markdown instruction only. Live probes of this brain are listed
in `.brain/migrations/0001-kernel-install.md`.

| Control | Mechanism | Status |
|---|---|---|
| Journal file creation/state on triggers; reminder once per date | `journal-trigger.py` | enforced |
| Action record validation/consumption | `journal_state.py` | enforced (script); use by the model is convention |
| At most one Stop continuation per pending record | `journal-guard.py` | enforced |
| Deny tool writes to runtime action records | permissions `deny` + guard | enforced; live probe at install |
| Deny observable secrets in written content | `memory-write-guard.py` (pattern-based) | enforced (partial by design) |
| Writes outside the brain denied except temp folders and `guards.write_outside`; `git push` only to `guards.git_push_allow` (default `origin`); git options that run a program denied; test output through a filter without `pipefail` denied (migration 0049) | `memory-write-guard.py` | enforced (fixtures, `test_security_boundaries.py`) |
| A Pangea release runs only if its tag is signed by a key in `pangea-signers`; the session cannot edit that file | `pangea_update.py` `tag_trusted`, `memory-write-guard.py` | enforced (fixtures) |
| Real test results in a ledger; `brain_push.py` can require a full pass (`tests.required_for`) | `test_run.py`, `brain_push.py` | enforced (fixtures); protects against mistaken reports, not a hostile agent: the suite runs in the sandbox, so only the guard protects the ledger |
| Raw immutable; no new file in the retired `memory/candidates/`; no path traversal or external symlinks | `memory-write-guard.py` `deny` | enforced |
| Gated classes (`protection`, `memory`, `delete`) denied unless {{OWNER}} typed an approval in this turn; a short word alone never grants `protection`/`delete`; background-task notifications neither grant, clear nor trigger the journal (kernel 0.3.7); pasted command output (two or more output lines) never approves with a short word (kernel 0.3.8) | `memory-write-guard.py` + `approval-grant.py` + `journal-trigger.py` | enforced; keyword classifier: partial by design |
| Custom agents confined to their brief (golden-runner blind to golden files; research agents' Bash only `research_fetch.py scrape|search`) | `agent-guard.py <agent>` in each agent's frontmatter; `brain_lint` requires a guard or `guard: none` | enforced (tests); agent definitions load at session start: restart, then probe with one call the guard must deny |
| OS-level containment of Bash: no writes to governance files, contracts, migrations, confirmed memory, `.claude/`; network allowlist (docs hosts and package registries: PyPI, npm; pip uses the system CA bundle via `PIP_CERT` and `PIP_USE_DEPRECATED=legacy-certs`, kernel 0.3.10) | Bash sandbox (`.claude/settings.json` `sandbox`, `env`) | enforced-live after the install probe |
| Read-deny for `.env*`, keys, credentials, `~/.ssh/`, Claude Code session state | permissions `deny` | enforced-live after the install probe (interpreters: partial) |
| iCloud conflicts; `git fsck` before push; push pre-checks | `brain_lint.py`, `brain_push.py` | enforced |
| Minimized audit of tool side effects | `action-audit.py` | enforced |
| Curated memory injection at session start | `memory-context.py` | enforced |
| The owner's stated rules (user-said preference, constraint, feedback) not in MEMORY.md reach every session start and /compact, newest first, in two parts each under `memory_context.total_max_chars`; the last part names what did not fit | `memory-rules.py` (SessionStart, parts 1 and 2) | enforced (fixtures, `test_memory_rules.py`) |
| Every compaction (auto or `/compact`) leaves a handoff and the session resumes from it: the summary is written in the handoff template, filed with an evidence snapshot the hook takes itself (HEAD, last commits, `git status`) through the handoff skill's `handoff.py write`; after compaction the session is told to read it, check it against the files and consume it. Off: `handoff.on_compact: false` | `compact-handoff.py` (PreCompact, PostCompact, SessionStart `compact`) | enforced (fixtures, `test_compact_handoff.py`) |
| One writer per bulk surface (`git`, `journal-close`, `memory`, `working-memory`) | `.claude/hooks/_lib/lock.py` (atomic `mkdir` lock, 30-min expiry, logged takeover), used by `brain_push.py run`, `journal_state.py finalize-close` | enforced (fixtures `test_lock.py`) |
| A missing hook file cannot block prompts or stops | hook commands `[ -f … ] && python3 … \|\| true`; the PreToolUse/PermissionRequest guard stays fail-closed | configured |
| Memory nudge: one Stop continuation every `nudge.memory_every_turns` turns (0 = off) asking for a memory check (written directly) | `nudge.py` (Stop) | enforced (fixtures `test_nudge.py`); what the model drafts is convention |
| Skill usage log (name only) for retirement proposals after 30 days | `action-audit.py` (Skill calls, `/name` commands) + `capability-assessment/scripts/skill_usage.py` | enforced (fixtures); harness-expanded skills not counted: **partial** |
| Memory written directly, no promotion step; every memory has `trust: user-said \| agent-written \| external`; instruction-like text flagged (memory-policy § 9.2, migration 0038) | guard `deny` for a memory without `trust:` and for new files in `memory/candidates/`; `memory_lint.py` | enforced (fixtures `test_hooks.py`, `test_lints.py`) |
| Upkeep backlog measured at every journal opening (lint, prune, stale memories, stale wiki pages, idle days); `upkeep.mode` `autonomous` (default, migration 0044) does it silently within the gates, `assisted` (opt-in) lists it; in `autonomous`, the first prompt of a new day in an open session opens the day (migration 0036) | `daily-journal/scripts/upkeep_scan.py` + `journal-trigger.py` → `journal-auto.auto_open` | enforced (fixtures `test_upkeep_scan.py`, `test_journal_auto.py`); acting on the scan is convention |
| A skipped opening is never silent (personal-brain/ob-020): a session started with `BRAIN_UNATTENDED` set (night jobs) takes no opening record; a session that starts or prompts while today's page is open, its opening never ran and no session holds a live record gets a new one (an expired one is reissued); the session holding a pending record is reminded at every prompt after 20 minutes, until the opening completes or is abandoned, and says so in the first line of its reply | `journal-auto.py` (`remind_opening`) + `journal-trigger.py` | enforced (fixtures `test_journal_auto.py` TestSkippedOpening) |
| Kernel auto-update from Pangea: at every session start `journal-auto.py` starts `pangea_update.py run` in the background; once a day it fetches the newest tagged release at least `pangea.delay_hours` old, and at every run a release whose signed tag message says `Urgent: <why>` at any age (journal line "urgent fix applied: <why>"; a failed urgent one waits for the next day); verifies its manifest, merges it into the kernel-owned files listed in `.brain/kernel-lock.json` (owner edits kept by a 3-way merge; a conflict or an uncommitted edit leaves the file as it is), runs the tests in a temporary worktree, and applies and commits only if no test fails that did not fail before; restore tag `pangea-before-v<version>`, one journal Log line, undo with `git revert`. Off: `pangea.auto_update: false` or the file `.brain/runtime.nosync/pangea/STOP` | `daily-journal/scripts/pangea_update.py` + `journal-auto.py` | enforced (fixtures `test_pangea_update.py`, `test_journal_auto.py`) |
| Night job on by default (0.3.70): at every session start `journal-auto.py` starts `night_consolidate.py run --catch-up` in the background unless `night.mode` is `off` (an absent key counts as `shadow`); the script runs once a day after `catchup_after`. Shadow nights write a report only; after two good shadow nights the run sets `night.mode` to `live` itself and commits `.brain/config.md` alone; an explicit `off` is never overwritten. Off: `night.mode: "off"` or `<runtime>/night/STOP` | `brain-memory/scripts/night_consolidate.py` + `journal-auto.py` | enforced (fixtures `test_night_default_0370.py`, `test_night_promotion_0370.py`) |
| Session start pulls the brain's remote before the day opens, for a brain used on two machines: fast-forward only (never rebases, forces, stashes, resets or overwrites an uncommitted, untracked or ignored file; FETCH_HEAD untouched); skipped, blocked, diverged or offline is said in one line and the day still opens; hooks started under a Python older than 3.9 rerun themselves under a newer one (`_lib/brain_common.py`, `test_python_reexec.py`); names this machine against `.brain/machines.md` (one `## <host>` section per machine: its data, code and environments). Off: `git.pull_on_start: false` | `journal-auto.py` + `_lib/git_sync.py` (SessionStart; 0.3.63) | enforced (fixtures `test_git_sync.py`) |
| Session transcripts kept (0.3.64): at SessionEnd the ending session's transcript, its subagents' and the changed transcripts of sibling sessions in the same Claude Code project folder (within `transcripts.sweep_seconds`) are copied to `.brain/runtime.nosync/transcripts/`, every line redacted as capture is, files 0600, folders 0700, never Git; copies older than `transcripts.retention_days` (0 = keep) pruned even when off; nothing reads the archive automatically; on in every profile, company included (copies stay local, redacted, never Git). Off: `transcripts.enabled: false` | `transcript-archive.py` + `_lib/transcripts.py` (SessionEnd) | enforced (fixtures `test_transcript_archive.py`) |
| Human promotion of wiki and rules, language policy, routing | AGENTS.md, skills | convention |

### Hooks

Registered in `.claude/settings.json`; scripts in `.claude/hooks/` (Python 3,
stdlib only).

| Event | Script | Role |
|---|---|---|
| SessionStart | `journal-auto.py` | pulls the remote first (`_lib/git_sync.py`), names this machine, seals past open days, creates today's page, asks once for the opening briefing |
| SessionStart | `memory-context.py` | curated memory + journal status as data |
| SessionStart | `memory-rules.py` (parts 1, 2) | {{OWNER}}'s stated rules that `MEMORY.md` does not list, newest first, also after /compact |
| UserPromptSubmit | `journal-trigger.py` | journal open/close triggers, reminder, action records |
| UserPromptSubmit | `session-title.py` | applies the session title the model chose |
| UserPromptSubmit | `diary-news.py` | other brains' new shared-diary entries, arrived mid-session, as data, each once |
| UserPromptSubmit | `approval-grant.py` | turn-scoped approval grant from {{OWNER}}'s approval phrase |
| PreToolUse, PermissionRequest | `memory-write-guard.py` | governed-write and secret guard |
| PreToolUse (Bash) | `cloud-push-guard.py` | in a cloud session (`CLAUDE_CODE_REMOTE=true`), denies a command that would push to `main`; work goes on the session branch, merged by the Mac |
| PostToolUse | `action-audit.py` | minimized local audit |
| UserPromptSubmit, PostToolUse, PostToolUseFailure, Stop, SessionEnd | `capture.py` | automatic capture of prompts, tool calls and session end, secrets redacted, local (migration 0040); the first prompt claims ended sessions, session end returns an unconsolidated claim (ob-007) |
| Stop, SessionEnd | `journal-guard.py` | at most one continuation for a pending close |
| Stop | `nudge.py` | periodic memory nudge (`nudge.memory_every_turns`) |
| Stop | `journal-checkpoint.py` | at most one Log request per 30 minutes after governed writes or a commit |
| PostToolUse | `project-lessons.py` | a project's `lessons.md` (written by the night job) shown once per session, the first time the session touches that project |
| PostToolUseFailure | `error-recall.py` | a failed tool call recalls the current insights whose `recall_on_error` patterns match its error (at most 3, once per session), as data; unreadable sources said once as unavailable; never blocks (migration 0078) |
| PreCompact, PostCompact, SessionStart | `compact-handoff.py` | every compaction leaves a handoff (the summary in the handoff template plus the hook's own git evidence); after it, the session reads, checks and consumes it |
| SessionEnd | `transcript-archive.py` | keeps the session's transcripts, redacted, in `.brain/runtime.nosync/transcripts/` (never Git), pruned after `transcripts.retention_days` |

A hook's `ask` does not stop calls in `bypassPermissions`; settings `deny` and
hook `deny` do. That is why gated writes use the approval-grant `deny`.
