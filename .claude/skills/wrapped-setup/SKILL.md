---
name: wrapped-setup
description: Use when starting the Agent Wrapped kit on a new machine or for a new user, before collecting any AI coding history - covers prerequisites, wrapped.config.json, timezone, and excluding the running session.
---

# Wrapped setup

## Overview
Every later number depends on three settings: **year**, **timezone** and **excluded sessions**. Get them confirmed
by the user before any collection.

## Quick reference
| Need | Command or fix |
|---|---|
| Show resolved config | `python -I kitlib/config.py` |
| Windows: "Unknown timezone" | `pip install tzdata` |
| Codex rollouts are `.zst` on Python < 3.14 | `pip install zstandard` (3.14+ uses stdlib `compression.zstd`) |
| Screenshots | `cd site && npm install && npx playwright install chromium` |
| Override without editing the config | env `WRAPPED_CONFIG`, `WRAPPED_YEAR`, `WRAPPED_TZ`, `WRAPPED_WORKSPACE` |

## Steps
1. `cp wrapped.config.example.json wrapped.config.json`.
2. Ask for the year, the timezone (IANA), the platforms and WSL use. Confirm what `kitlib/config.py` resolves:
   `auto` maps the Windows timezone to a representative IANA zone with the same rules. If the user names a city,
   write that city's zone explicitly.
3. **Exclude yourself.** Find the id of the session you are running in:
   - Claude Code: the newest `*.jsonl` in `~/.claude/projects/<encoded>/`, where `<encoded>` is this folder's absolute path with **every non-alphanumeric character** (separators, spaces, dots, accents, `:`) replaced by `-`.
     The filename without `.jsonl` is the id.
   - Codex: the id in the newest rollout filename under `~/.codex/sessions/YYYY/MM/DD/`.

   Put it in `exclude_session_ids`. Without this, the kit's own prompts ("run phase 3…") show up in the user's
   stats.
4. Set `include_wsl` to `false` if they don't use WSL (default `true`; ignored outside Windows).
5. Explain that the image key, if any, goes in `.env` (gitignored) and is optional.

## Common mistakes
- **Using the machine timezone silently.** The user may travel. Ask.
- **Forgetting the exclusion.** Then the busiest day of the year turns out to be "today".
- **Personal data outside `workspace/`.** It belongs there; `workspace/` is gitignored for that reason.
