---
name: wrapped-collect
description: Use when extracting Claude Code or Codex conversation history into the shared Wrapped dataset, or when collector counts look wrong (zero prompts, everything prompt-only, duplicated sessions, absurd token totals, WSL history missing).
---

# Collecting agent history

## Overview
The collectors in `pipeline/` already know the 2026 storage formats. Run them, then **verify them against the raw
files**. The core rule: `role='user'` means a *human typed it*. Everything else that lives in user-role records is
not a prompt.

## Run
```bash
python -I pipeline/claude_code/build.py     # all environments -> workspace/claude_code/
python -I pipeline/codex/build.py           # -> workspace/codex/
python -I pipeline/align.py                 # provenance + cross-environment projects
```
Options and outputs: `pipeline/README.md` (Claude Code, align, labels) and `pipeline/codex/README.md`.

## Where history lives
| Platform | Full transcripts | Prompt-only fallback | Notes |
|---|---|---|---|
| Claude Code | `~/.claude/projects/<encoded-cwd>/*.jsonl`, subagents in `<session>/subagents/` | `~/.claude/history.jsonl` (+ `paste-cache/` for `[Pasted text #N]`) | Transcripts are deleted after `cleanupPeriodDays` (default 30). Read it, never change it |
| Codex | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl[.zst]`, `archived_sessions/` | `~/.codex/history.jsonl`, `session_index.jsonl` | Also `state_*.sqlite` / `thread_history_*.sqlite`; the desktop app keeps a separate home under its package folder |
| WSL (Windows) | Same paths under `\\wsl.localhost\<distro>\home\<user>\` | Same | `wsl.exe -l -q` prints UTF-16LE. Open SQLite over UNC as `file:////wsl.localhost/...?mode=ro&immutable=1` |

## Not human prompts (must be excluded from `role='user'`)
- `tool_result` blocks inside user records;
- `isMeta` records, `<command-name>` / `<local-command-stdout>` wrappers and slash-command expansions;
- system reminders, injected AGENTS.md / CLAUDE.md / environment context, memory, hook output;
- compaction and continuation summaries ("This session is being continued…");
- subagent prompts (keep their tool calls, flagged as subagent work);
- Codex `exec` and automated sessions, and recovery or daemon turns.

## Dedup and token traps
- **Prompts in history and transcript.** Join on session and timestamp plus a text hash; count once.
- **Forks and resumes.** Codex forks and Claude resumes copy parent history. Keep the original record, drop the
  inherited copies.
- **Claude assistant messages** are split over several records that share one API message id. Their usage repeats
  on every block, so take it once per API message.
- **Codex `token_count` events are cumulative.** Difference them per session. Never sum the totals.
- **Mirrored Codex records.** Built-in web searches are stored twice, in the rollout and in the SQLite projection,
  with different ids. Dedup on query plus timestamp.
- **Cross-environment duplicates.** The same prompt in Windows and WSL is a duplicate only if native ids or
  timestamp and hash match. Identical text alone is not enough.

## Sanity checks before reporting
- Human prompts per session around 1–30. Zero everywhere means the filter is too strict.
- The share of `history_complete=0` sessions matches the cleanup window: old months prompt-only, recent months full.
- Tokens: no session with more than 10⁹ input tokens (a sign of a cumulative counter summed).
- Spot-check 8+ sessions against the raw files: oldest, newest, longest, forked, subagent, compacted, prompt-only,
  WSL.

## Common mistakes
- **Trusting the parser on a new tool version.** Print 3 raw records of each type first.
- **Reading this session.** Its id must be in `exclude_session_ids`.
- **Hard-coding a username or distro.** Derive them at runtime (`kitlib.config.personal_identifiers()`,
  `wsl.exe -l -q`).
- **Writing anything back into `~/.claude` or `~/.codex`.** Don't, ever.
