# Codex history collector

Turns your local OpenAI Codex history (CLI, IDE extension, desktop app, WSL) into the kit's contract
dataset. It is read-only on the originals, makes no network calls, and treats transcript text as data.

## Run

From the kit root:

```bash
python -m pip install zstandard        # needed unless you run Python 3.14+ or have the `zstd` CLI
python -I pipeline/codex/build.py      # collect + export + validate
python -I pipeline/codex/validate.py   # re-run the checks on an existing dataset
python -I -m unittest discover -s pipeline/codex -p "test_*.py"
```

On Windows you may also need `pip install tzdata` for named timezones.

The year, timezone, workspace and excluded sessions come from `wrapped.config.json` (see `kitlib/config.py`;
`WRAPPED_CONFIG` / `WRAPPED_WORKSPACE` / `WRAPPED_YEAR` / `WRAPPED_TZ` override). Optional keys:

```json
"codex": { "extra_homes": ["D:/other/.codex"], "exclude_session_ids": [] }
```

Options: `--cutoff ISO` pins the end of the window, so reruns are reproducible. `--extra-home PATH` adds a
home. `--exclude THREAD_ID` skips a thread. `--no-cache` re-parses everything. The current Codex thread
(`CODEX_THREAD_ID` / `CODEX_SESSION_ID`) and its spawned subagents are excluded automatically. If an agent runs
the kit from Codex, that run never shows up in its own Wrapped.

## Where it looks

| location | what |
|---|---|
| `$CODEX_HOME`, `~/.codex` | `sessions/**/rollout-*.jsonl[.zst]`, `archived_sessions/`, `history.jsonl`, `session_index.jsonl`, `state_*.sqlite`, `thread_history_*.sqlite`, `.codex-global-state.sqlite`, `sqlite/*.db` (desktop catalog) |
| Windows desktop app | `%LOCALAPPDATA%/Packages/OpenAI.Codex_*/LocalCache/{Roaming,Local}/...` (used only if it holds the stores above) |
| WSL (Windows host, `include_wsl`) | every distro from `wsl.exe -l -q` → `\\wsl.localhost\<distro>\home\*\.codex` (docker-desktop distros skipped) |
| VS Code / Cursor / Windsurf | `globalStorage/agent-host.db`: Codex sessions are only counted and reported as unparsed |
| config | `codex.extra_homes`, `--extra-home` |

The collector never opens `auth.json`, config files, logs, browser data or unrelated files.

## Outputs (`<workspace>/codex/`)

- `history.sqlite`: the 11 contract tables (`spec/schema.sql`) plus `record_provenance`.
- `<table>.csv` for each contract table, UTF-8. Arrays are JSON strings; NULL is a blank cell.
- `record_provenance.csv`: `entity_type, entity_id, session_id, platform, environment (windows|wsl|macos|linux|unknown),
  wsl_distribution, source_root, native_session_id, native_message_id, source_file`, for sessions, messages, tool
  calls and usage events.
- `provenance.jsonl`: an audit sidecar with original timestamps, attribution (direct / subagent / automated), fork
  parent, original session start and source line.
- `unplaced_records.jsonl`: undated desktop prompts that have no session mapping. They are never forced into the year.
- `schema.sql`, `schema.json`, `taxonomy.json`: copies of `spec/`.
- `ingestion_report.json`: homes, probes, sources, counts, filters, per-environment counts, coverage, errors and limitations.
- `validation_report.json`: structural, privacy and unlabeled-form checks, plus per-table content fingerprints.
- `.cache/`: parsed and sanitized rollouts, keyed by file hash, parser version and redaction rules. You can delete it safely.

The semantic fields are **NULL**: `summary`, categories, `topics`, `outcome`, `complexity`, `confidence`, message `intent`,
`language` and the `is_*` flags. `session_topics` is empty. The shared labeling toolkit (`pipeline/labels`) fills them.
Technologies are the exception. They are extracted from literal mentions and commands (`technology.py`), and each one
keeps its source and excerpt in `session_technologies.evidence`.

## Format gotchas handled

- **Zstandard rollouts.** Newer rollouts are `*.jsonl.zst`. The decoder tries `compression.zstd` (3.14+), then the
  `zstandard` package, then the `zstd` CLI.
- **Forks.** A fork starts with its own `session_meta`, then replays the parent's header and history. The first header
  is the identity. Inherited messages, calls and usage are dropped through the parent's content, native ids and the
  fork boundary.
- **Mirrors.** `event_msg` user/agent messages mirror `response_item` messages. SQLite `thread_items` mirror rollouts.
  Built-in `web_search_call` / `local_shell_call` take their id from the adjacent `item_completed`. Web-search and
  image projections that got a fresh id are matched on time and query. Mirrors are kept only when nothing else matches.
- **Token counters.** `token_count` totals are cumulative and are differenced. The first one is `cumulative_initial`.
  A decrease is a reset, which uses the explicit `last_token_usage` and invents nothing. `token_usage_record` holds
  incremental per-response usage, is deduplicated by `response_id`, and wins over the cumulative mirror.
  `cached_input_tokens` is a subset of `input_tokens`.
- **Injected context.** AGENTS.md, `<environment_context>`, permissions, plugin recommendations and subagent
  notifications are not human prompts. Hidden reasoning and compaction summaries are not exported.
- **Attribution.** For subagent threads the task text gets role `subagent`. For noninteractive `exec` and automation
  runs it gets role `automated`. The assistant replies and tools of these threads are kept.
- **Prompt history.** `history.jsonl` prompts with no rollout counterpart are added and mark the session incomplete.
  Desktop `prompt-history` entries have no timestamp, so they are attached only to known sessions.
- **WSL SQLite.** Over `\\wsl.localhost`, SQLite needs a `file:////wsl.localhost/...?mode=ro&immutable=1` URI,
  because Windows locks fail. If a `-wal` file exists, the db, wal and shm are copied to a temp dir and read there.
- **Time.** Everything is converted to UTC `...Z`. The window is the configured year in the configured timezone,
  clipped at the cutoff. Session start and end are the first and last in-window events.

## Privacy

Strings are sanitized before caching and again before export. Home directories become `<HOME>` / `<WSL_HOME>`.
Your account name becomes `<user>`, including encoded, slug and 8.3 forms. The host becomes `<host>`, the Git name
`<git_user>`, and e-mails `[REDACTED:email]`. Tokens, keys, JWTs, private keys and URL credentials are redacted. The
identities are computed at runtime from `kitlib.config.personal_identifiers()`, the host name and WSL home names, and
are never stored in the kit. `validate.py` fails if any of them remains. Redaction is best-effort, so keep the
workspace private.

## Limitations

- `history_complete=1` means a rollout was recovered with no known gaps. It does not prove that server-side or deleted history survived.
- `active_minutes_estimated` sums event gaps capped at 5 minutes. It is an activity proxy.
- Tool `message_id` is NULL because calls are not explicitly linked to a visible assistant message. `returned` does not mean success.
- Project identity uses the Git remote, otherwise the working directory. WSL-native paths are keyed `wsl:<distro>:<path>`. Renames are not merged.
- Remote machines, other OS accounts, unmounted disks and cloud-only Codex tasks are out of reach. A month with no
  data is not proof that you didn't use Codex.
- From inside WSL, the Windows-side `.codex` is not scanned automatically. Add it via `codex.extra_homes`.
