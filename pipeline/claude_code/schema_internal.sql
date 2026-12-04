-- INTERNAL staging schema of the Claude Code extractor (former provisional schema).
-- The published contract is spec/schema.sql (shared with Codex).
-- schema_version: internal-1
-- Conventions:
--   * Timestamps: ISO-8601 UTC strings 'YYYY-MM-DDTHH:MM:SS.sssZ'. *_local columns use the
--     machine's IANA timezone recorded in ingestion_report.json (local_timezone).
--   * Unknown / unavailable values are NULL. A token count of 0 means "recorded as zero";
--     NULL means "not recorded". Never substitute 0 for unknown.
--   * Booleans are INTEGER 0/1.
--   * Session, message, tool-call and usage-event ids are '<platform>:<source id>'.
--   * project_id and technology_id are platform-neutral slugs so platforms merge on them.
--   * Categorical columns use identifiers from taxonomy.json only.

PRAGMA foreign_keys = ON;

CREATE TABLE projects (
    project_id            TEXT PRIMARY KEY,          -- platform-neutral slug, e.g. 'my-app'
    canonical_name        TEXT NOT NULL,
    root_path             TEXT,                      -- home directory replaced by '~'
    is_unscoped           INTEGER NOT NULL DEFAULT 0, -- 1 = home/Downloads/temp, not a real project
    first_seen_at         TEXT,
    last_seen_at          TEXT,
    session_count         INTEGER NOT NULL DEFAULT 0,
    human_prompt_count    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE project_aliases (
    alias                 TEXT NOT NULL,             -- redacted path / encoded dir / repo name
    alias_type            TEXT NOT NULL,             -- 'cwd' | 'encoded_dir' | 'git_root' | 'relocated_cwd' | 'history_project'
    project_id            TEXT NOT NULL REFERENCES projects(project_id),
    platform              TEXT NOT NULL,
    PRIMARY KEY (alias, alias_type, platform)
);

CREATE TABLE sessions (
    session_id                TEXT PRIMARY KEY,      -- 'claude_code:<sessionId>' or 'claude_code:hist:<hash>'
    platform                  TEXT NOT NULL,
    source_session_id         TEXT,                  -- native id, NULL for synthetic prompt-history groups
    project_id                TEXT REFERENCES projects(project_id),
    parent_session_id         TEXT,                  -- fork / continuation parent (session_id form)
    record_completeness       TEXT NOT NULL,         -- taxonomy.record_completeness
    interface                 TEXT NOT NULL,         -- taxonomy.interfaces
    title                     TEXT,
    started_at                TEXT NOT NULL,
    ended_at                  TEXT NOT NULL,
    started_at_local          TEXT,
    start_date_local          TEXT,                  -- 'YYYY-MM-DD'
    duration_seconds          REAL,                  -- first to last record
    active_duration_seconds   REAL,                  -- sum of gaps <= 30 min between records
    human_prompt_count        INTEGER NOT NULL DEFAULT 0,
    assistant_message_count   INTEGER,               -- NULL when not recoverable (prompt_only)
    tool_call_count           INTEGER,
    tool_error_count          INTEGER,
    subagent_count            INTEGER,
    compaction_count          INTEGER,
    git_branch                TEXT,
    primary_model             TEXT,
    input_tokens_uncached     INTEGER,
    cache_read_tokens         INTEGER,
    cache_write_tokens        INTEGER,
    output_tokens             INTEGER,
    reasoning_tokens          INTEGER,               -- subset of output_tokens when reported separately
    primary_category          TEXT,                  -- taxonomy.task_categories
    category_confidence       REAL,
    classification_method     TEXT,                  -- taxonomy.classification_methods
    summary                   TEXT                   -- short neutral description (LLM pass) or NULL
);

CREATE TABLE messages (
    message_id                TEXT PRIMARY KEY,      -- 'claude_code:<uuid>' / 'claude_code:hist:<hash>'
    session_id                TEXT NOT NULL REFERENCES sessions(session_id),
    platform                  TEXT NOT NULL,
    source_message_id         TEXT,
    parent_message_id         TEXT,
    timestamp                 TEXT NOT NULL,
    timestamp_local           TEXT,
    role                      TEXT NOT NULL,         -- taxonomy.message_roles
    message_kind              TEXT NOT NULL,         -- taxonomy.message_kinds
    is_human_prompt           INTEGER NOT NULL,
    prompt_origin             TEXT,                  -- taxonomy.prompt_origins (human prompts only)
    is_subagent               INTEGER NOT NULL DEFAULT 0,
    agent_id                  TEXT,
    source_type               TEXT NOT NULL,         -- 'transcript' | 'prompt_history' | 'transcript+prompt_history'
    model                     TEXT,
    text                      TEXT,                  -- redacted; NULL for tool results / hidden reasoning
    text_char_count           INTEGER,               -- length before truncation
    text_truncated            INTEGER NOT NULL DEFAULT 0,
    image_count               INTEGER NOT NULL DEFAULT 0,
    pasted_content_status     TEXT,                  -- 'none' | 'inline' | 'recovered' | 'missing'
    tool_call_count           INTEGER NOT NULL DEFAULT 0,
    input_tokens_uncached     INTEGER,
    cache_read_tokens         INTEGER,
    cache_write_tokens        INTEGER,
    output_tokens             INTEGER,
    category                  TEXT,                  -- taxonomy.task_categories (human prompts)
    prompt_act                TEXT,                  -- taxonomy.prompt_acts (human prompts)
    category_confidence       REAL,
    classification_method     TEXT
);

CREATE TABLE tool_calls (
    tool_call_id              TEXT PRIMARY KEY,      -- 'claude_code:<tool_use_id>'
    session_id                TEXT NOT NULL REFERENCES sessions(session_id),
    message_id                TEXT REFERENCES messages(message_id),   -- invoking assistant message
    result_message_id         TEXT,                  -- message carrying the result
    platform                  TEXT NOT NULL,
    timestamp                 TEXT NOT NULL,
    tool_name                 TEXT NOT NULL,
    tool_category             TEXT NOT NULL,         -- taxonomy.tool_categories
    mcp_server                TEXT,
    input_summary             TEXT,                  -- redacted, <= 200 chars
    status                    TEXT NOT NULL,         -- taxonomy.tool_statuses
    result_char_count         INTEGER,
    duration_seconds          REAL,
    is_subagent               INTEGER NOT NULL DEFAULT 0,
    agent_id                  TEXT
);

CREATE TABLE usage_events (
    usage_event_id            TEXT PRIMARY KEY,      -- 'claude_code:usage:<api message id>'
    session_id                TEXT NOT NULL REFERENCES sessions(session_id),
    message_id                TEXT REFERENCES messages(message_id),
    platform                  TEXT NOT NULL,
    timestamp                 TEXT NOT NULL,
    model                     TEXT,
    granularity               TEXT NOT NULL,         -- 'per_response' | 'per_turn' | 'cumulative_delta'
    input_tokens_uncached     INTEGER,
    cache_read_tokens         INTEGER,
    cache_write_tokens        INTEGER,
    output_tokens             INTEGER,
    reasoning_tokens          INTEGER,
    total_input_tokens        INTEGER,               -- uncached + cache_read + cache_write (NULL if any part NULL)
    is_subagent               INTEGER NOT NULL DEFAULT 0,
    agent_id                  TEXT
);

CREATE TABLE session_models (
    session_id                TEXT NOT NULL REFERENCES sessions(session_id),
    model                     TEXT NOT NULL,
    assistant_message_count   INTEGER NOT NULL,
    input_tokens_uncached     INTEGER,
    cache_read_tokens         INTEGER,
    cache_write_tokens        INTEGER,
    output_tokens             INTEGER,
    first_used_at             TEXT,
    last_used_at              TEXT,
    subagent_only             INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, model)
);

CREATE TABLE technologies (
    technology_id             TEXT PRIMARY KEY,      -- platform-neutral slug
    name                      TEXT NOT NULL,
    technology_type           TEXT NOT NULL          -- taxonomy.technology_types
);

CREATE TABLE session_technologies (
    session_id                TEXT NOT NULL REFERENCES sessions(session_id),
    technology_id             TEXT NOT NULL REFERENCES technologies(technology_id),
    evidence_type             TEXT NOT NULL,         -- 'file_path' | 'shell_command' | 'prompt_text' | 'llm_semantic'
    evidence_count            INTEGER NOT NULL,
    confidence                REAL NOT NULL,
    PRIMARY KEY (session_id, technology_id)
);

CREATE TABLE session_topics (
    session_id                TEXT NOT NULL REFERENCES sessions(session_id),
    topic_id                  TEXT NOT NULL,         -- taxonomy.topics
    rank                      INTEGER NOT NULL,      -- 1 = primary
    confidence                REAL NOT NULL,
    classification_method     TEXT NOT NULL,
    PRIMARY KEY (session_id, topic_id)
);

CREATE TABLE source_manifest (
    source_id                 TEXT PRIMARY KEY,      -- '<platform>:src:<sha1 of path>'
    platform                  TEXT NOT NULL,
    source_kind               TEXT NOT NULL,
    source_path               TEXT NOT NULL,         -- home directory replaced by '~'
    file_size_bytes           INTEGER,
    sha256                    TEXT,
    modified_at               TEXT,
    record_count              INTEGER,
    parse_error_count         INTEGER,
    first_timestamp           TEXT,
    last_timestamp            TEXT,
    included                  INTEGER NOT NULL,
    exclusion_reason          TEXT,
    completeness              TEXT
);

-- ---------------------------------------------------------------------------
-- Optional Claude Code extension tables (not part of the shared contract)
-- ---------------------------------------------------------------------------

CREATE TABLE claude_code_subagents (
    agent_id                  TEXT PRIMARY KEY,      -- 'claude_code:agent:<agentId>'
    session_id                TEXT NOT NULL,
    parent_tool_call_id       TEXT,
    agent_type                TEXT,
    description               TEXT,
    model                     TEXT,
    spawn_depth               INTEGER,
    started_at                TEXT,
    ended_at                  TEXT,
    message_count             INTEGER,
    tool_call_count           INTEGER
);

CREATE TABLE claude_code_session_links (
    session_id                TEXT NOT NULL,
    related_session_id        TEXT NOT NULL,
    link_type                 TEXT NOT NULL,         -- 'derived_from_compact' | 'shared_ancestor_fork' | 'desktop_wrapper'
    shared_record_count       INTEGER,
    PRIMARY KEY (session_id, related_session_id, link_type)
);

CREATE TABLE claude_code_message_ext (
    message_id                TEXT PRIMARY KEY,
    api_message_id            TEXT,
    request_id                TEXT,
    record_count              INTEGER,               -- JSONL records merged into this message
    entrypoint                TEXT,
    cli_version               TEXT,
    cwd                       TEXT,
    git_branch                TEXT,
    effort                    TEXT,
    stop_reason               TEXT,
    thinking_block_count      INTEGER,               -- hidden reasoning is never stored, only counted
    service_tier              TEXT,
    cache_write_5m_tokens     INTEGER,
    cache_write_1h_tokens     INTEGER,
    web_search_requests       INTEGER,
    source_file               TEXT                   -- sanitised path#Lline
);

CREATE TABLE claude_code_tool_ext (
    tool_call_id              TEXT PRIMARY KEY,
    arguments_redacted        TEXT,
    file_paths                TEXT,                  -- JSON array
    duration_ms_explicit      INTEGER,
    result_is_error           INTEGER,
    interrupted               INTEGER,
    exit_code                 INTEGER,
    result_head               TEXT,
    source_file               TEXT
);

CREATE TABLE claude_code_session_repo (
    session_id                TEXT PRIMARY KEY,
    cwd                       TEXT,                  -- sanitised, as recorded
    cwd_kind                  TEXT,                  -- 'windows' | 'wsl_native' | 'wsl_windows_mount' | 'unknown'
    cwd_normalized            TEXT,                  -- sanitised, Windows form for /mnt/<drive> paths
    git_root                  TEXT,
    git_remote                TEXT,                  -- sanitised, credentials stripped, https form
    project_key               TEXT NOT NULL,         -- 'git:<remote>' or canonical path (Codex recipe)
    resolution                TEXT
);

CREATE TABLE claude_code_environment (
    key                       TEXT PRIMARY KEY,
    value                     TEXT
);

CREATE TABLE claude_code_daily_stats (                -- aggregate-only stats-cache.json (pre-transcript period)
    date_local                TEXT PRIMARY KEY,
    message_count             INTEGER,
    session_count             INTEGER,
    tool_call_count           INTEGER,
    source                    TEXT NOT NULL
);

CREATE TABLE claude_code_daily_model_tokens (         -- stats-cache.json dailyModelTokens; token semantics not documented by source
    date_local                TEXT NOT NULL,
    model                     TEXT NOT NULL,
    tokens_unspecified        INTEGER,
    source                    TEXT NOT NULL,
    PRIMARY KEY (date_local, model)
);

CREATE TABLE claude_code_missing_pastes (
    message_id                TEXT NOT NULL,
    placeholder               TEXT NOT NULL,
    paste_ref                 TEXT,
    reason                    TEXT NOT NULL,
    PRIMARY KEY (message_id, placeholder)
);

CREATE INDEX idx_messages_session ON messages(session_id);
CREATE INDEX idx_messages_human ON messages(is_human_prompt, timestamp);
CREATE INDEX idx_tool_calls_session ON tool_calls(session_id);
CREATE INDEX idx_usage_session ON usage_events(session_id);
