# Phase 0: Setup

Prepare the kit to run on this machine for this user.

1. **Prerequisites.** Check that these are present, and install only what is missing:
   - Python 3.10+;
   - Node 18+ with npm;
   - Git;
   - on Windows, `pip install tzdata`;
   - for Codex history on Python below 3.14, `pip install zstandard`;
   - for QA screenshots, `npx playwright install chromium`;
   - for contact sheets and sprite cropping, `pip install pillow`.
2. **Config.** Copy `wrapped.config.example.json` to `wrapped.config.json`, then ask the user three things:
   - the **year** to review (default: the current year);
   - their **timezone** (an IANA name). `auto` detection exists, so confirm what `python -I kitlib/config.py`
     prints;
   - which **platforms** they used (`claude_code`, `codex`) and, on Windows, whether they also code inside **WSL**
     (set `include_wsl` accordingly).
3. **Exclude this session.** Find the id of the session you are running in:
   - Claude Code: the newest `.jsonl` under `~/.claude/projects/<this folder, encoded>/`;
   - Codex: the newest rollout file.

   Add it to `exclude_session_ids`. Running the kit would otherwise put its own prompts into the user's Wrapped.
4. **Workspace.** Run `python -I kitlib/config.py` and show the user the resolved settings.
5. **Images and budget.** Ask whether they want **custom generated art**. This needs an OpenRouter key in
   `.env` as `OPENROUTER_API_KEY=...` and a budget; the default is $5, and a full set costs about $1. The
   alternative is the **default art pack**, which is free and already in `site/public/assets/gen/`. They decide
   later in phase 5, but they should know now that the key never leaves `.env`.

**Checkpoint:** a one-paragraph summary of the settings. Don't continue until the user confirms the year and the
timezone.
