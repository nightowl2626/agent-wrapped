# pipeline/ — history → contract datasets → labels

Stdlib Python 3.10+. Always run with `python -I` from the kit root. Every script reads `kitlib/config.py`
(`wrapped.config.json`; env `WRAPPED_CONFIG` / `WRAPPED_WORKSPACE` override) and writes only under the workspace.
Original history (`~/.claude`, `~/.codex`, WSL homes) is opened read-only; retention settings are reported, never changed.

## Run order
```
python -I pipeline/claude_code/build.py                          # -> <ws>/claude_code/
python -I pipeline/codex/build.py                                # -> <ws>/codex/        (see pipeline/codex/README.md)
python -I pipeline/align.py                                      # -> <ws>/shared/
python -I pipeline/labels/make_batches.py --platform claude_code # -> <ws>/labels/claude_code/{input,prompts}/
#   one LLM agent per prompts/batch_NN.md writes output/batch_NN.jsonl and self-validates
python -I pipeline/labels/apply_labels.py --platform claude_code # merges labels into the dataset, prints coverage
#   same two label steps with --platform codex
```
Put the id of the session running the kit in `exclude_session_ids` (or pass `--exclude-session <uuid>` to build.py).

## pipeline/claude_code/
| script | does |
|---|---|
| `build.py` | the entry point: runs every step below in order |
| `discover_environments.py` | native history roots (`CLAUDE_CONFIG_DIR`, `~/.claude`, `~/.config/claude`); on Windows with `include_wsl`, `wsl.exe -l -q` (**UTF-16LE output**) then `\\wsl.localhost\<distro>\home\*\.claude` and `/root` when the share can read it. Reports `cleanupPeriodDays` and `CLAUDE_CONFIG_DIR` rc overrides. Writes `internal/environment_discovery.json` (raw) + a sanitised copy |
| `extract.py` | one environment → `internal/<env>.sqlite` (staging schema `schema_internal.sql`, vocab `taxonomy_internal.json`) |
| `validate.py` | staging DB checks + independent recount of sample sessions from the raw JSONL |
| `to_contract.py` | staging DB → contract export `exports/<env>/` (11 contract tables from `spec/`, `record_provenance`, `extensions/`) |
| `combine.py` | merges environment exports, de-duplicates across environments, writes the top-level dataset |
| `validate_contract.py` | contract shape, ids, FKs, taxonomy, provenance, dedup, invariants, window, privacy → `contract_validation.json` |
| `report.py` | `ingestion_report.json` (coverage per environment, duplicates, shared projects, limitations) + `schema.sql/json`, `taxonomy.json` |
| `repo_identity.py` | project identity: git remote > repo root > cwd; `/mnt/<drive>` → Windows form; WSL-native without remote → `wsl:<distro>:<path>` |
| `technology.py` | literal technology catalog (same as Codex) |

Output `<ws>/claude_code/`: `history.sqlite`, `sessions.csv` … `source_manifest.csv`, `record_provenance.csv`,
`extensions/*.csv`, `exports/<env>/`, `internal/` (staging DBs, never share), `ingestion_report.json`.

Config knobs (`wrapped.config.json`): `"claude_code": {"unscoped_dirs": ["~/code"], "local_commands": ["mymode"]}`.
`unscoped_dirs` are catch-all folders (home, Downloads, Documents, Desktop are built in) whose enclosing git repo
or first level is not "the project". `local_commands` are plugin slash commands that only toggle a client mode and
must not count as prompts (built-in client commands such as `/model`, `/clear` are already excluded).

### Claude Code format gotchas (handled; keep them when editing)
- `projects/<encoded-cwd>/<session>.jsonl`: the folder name is the cwd with every non-alphanumeric char → `-`
  (so it leaks the home path; it is redacted).
- **Transcripts are deleted after `cleanupPeriodDays` (default 30)**; `history.jsonl` keeps prompts only
  (`display`, `pastedContents`, `project`, `sessionId`). Those sessions are `prompt_only`
  (`history_complete=0`, tokens/assistant counts NULL, never 0). History entries are matched to transcript prompts
  (time window + text head) so nothing is double-counted; `/btw` side questions never reach transcripts.
- `[Pasted text #N]` placeholders: inline `pastedContents[N].content`, else `paste-cache/<contentHash>.txt`;
  unrecoverable ones are listed in `claude_code_missing_pastes`.
- User-role records that carry `tool_result` blocks (or `toolUseResult`) are tool outputs, **not prompts**.
  Also not prompts: `isMeta`, `isCompactSummary`, `<command-name>` built-ins, `<local-command-*>`,
  `<system-reminder>`/task notifications, interruptions, sub-agent records.
- One API response is split over several assistant records with the same `message.id`: one message, usage counted once.
- Prompts typed while the agent is busy are `attachment` records of type `queued_command`.
- Sub-agents: `<session>/subagents/agent-<id>.jsonl` + `.meta.json`; resumed/forked sessions copy ancestor records
  with identical `uuid` — the first owner keeps them, the copy gets a `shared_ancestor_fork` link.
- Compaction: `system/compact_boundary` records (counted) and summary user records (not prompts).
- Cross-environment duplicates: same native id, or same native session + identical content within 2 s. Identical
  text at other times is never merged. Every decision is in `extensions/cross_environment_duplicates.csv`.
- `/root` of a WSL distro is usually not readable through `\\wsl.localhost`; it is reported, not forced.

## pipeline/align.py
Checks both datasets against `spec/` (columns, taxonomy, vocabularies, id prefixes, UTC timestamps, provenance,
privacy) and writes `<ws>/shared/project_crosswalk.csv` + `alignment_report.json`. Works with one platform absent.
Provenance: `record_provenance` table, else `provenance.sqlite`, else `record_provenance.csv` in the dataset folder.

## pipeline/labels/ (both platforms)
- `make_batches.py --platform P [--max-kb 150|--batches N] [--limit-sessions N]`: pending = no annotation or content
  fingerprint changed. Batches hold whole sessions (digest + pending user messages ≤1,500 chars). Each batch gets a
  rendered prompt from `prompts/labelers/session_labeller.md` with quoted absolute paths. Resumable.
- `validate_batch.py <input> <output>`: taxonomy + fingerprint + completeness check (`OK n records`).
- `apply_labels.py --platform P [--if-present]`: merges valid outputs into `<ws>/labels/P/annotations.json`
  (the checkpoint), writes matching annotations into `history.sqlite`, rewrites `sessions.csv`, `messages.csv`,
  `session_topics.csv`, prints coverage. Idempotent; rejected files are listed in `apply_log.json`.
  `claude_code/build.py` re-applies existing labels after each rebuild.
- Fingerprints: message = sha256(content); session = sha256 of `message_id:sha256(content)` lines ordered by
  (timestamp, message_id). Stale annotations are skipped, so edited sessions fall back to pending.
