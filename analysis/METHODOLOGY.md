# Methodology: AI Coding Wrapped, analysis phase

To reproduce everything from the aligned datasets, run `python -I analysis/run_all.py all`. It runs
unify → metrics → enrichment batches → semantic → insights → story dossiers → assemble. The semantic steps reuse the
LLM checkpoint files that exist, so a re-run gives identical results. `analysis/sql/core_metrics.sql` holds
plain-SQL versions of the headline numbers. All local times use the timezone set in `wrapped.config.json`.

## 1. Data foundation
| step | script | what it does |
|---|---|---|
| unify | `unify.py` | Unions the Claude Code and Codex contract tables into `unified_history.sqlite` (read-only on the sources). Attaches provenance (`environment`, `wsl_distribution`, native ids), the cross-platform `project_key` from the project crosswalk, and local-time fields (`ts_local`, `local_date`, `local_hour`, `weekday`, `iso_week`, `month`). Drops sessions listed in `exclude_session_ids` and activity outside the configured year. |
| dedup | `unify.py` | Counts ids shared across platforms (sessions, messages, tool calls, usage) and identical human text sent in the same minute on both platforms. Expected: 0. Within-platform and cross-environment deduplication happens upstream in the pipeline. |
| projects | crosswalk | `git:<remote>`, otherwise the repository root / working directory, otherwise the path. WSL-native folders without a remote are keyed `wsl:<distro>:<path>`. Folders that are not projects (home, standard home folders such as Downloads/Desktop/Documents, temp folders, and any folder that contains at least 3 other project folders) are flagged `is_unscoped_folder` and excluded from project rankings. |
| issues | `data_issues` table | Records without a timestamp, sessions whose path has no project alias, a missing crosswalk. Untimed records are kept in counts but excluded from time-based analyses. |

## 2. Definitions
- **Human prompt:** `messages.role='user'`. Injected context, tool output, compaction summaries and built-in
  commands are excluded upstream. Sub-agent tasks (`role='subagent'`) and scripted inputs (`role='automated'`) are
  separate.
- **Active day:** a local date with at least one human prompt.
- **Streak:** consecutive active days.
- **Longest break:** the most consecutive calendar days without a prompt between two active days.
- **Active time (estimate):** within each session, the gap between two consecutive events (any message or tool call)
  counts as activity when it is 5 minutes or less. Intervals are then **merged across all sessions and platforms**,
  so parallel sessions are not double counted (the overlap removed is reported). Prompt-only history contributes
  about 0, so this is a lower bound.
- **Task episode (estimate):** sessions on the same `project_key` where the next one starts at most 3 h after the
  previous one ends.
- **Agent switch:** consecutive sessions inside an episode that are on different platforms.
- **Resurrection:** more than 30 days between two active days of a project.
- **Late night:** 00:00–04:59 local time. **Early morning:** 05:00–07:59.
- **Weekend intensity:** (weekend prompts / weekend days) ÷ (weekday prompts / weekdays), calendar days from 1 January
  to the last active day.
- **Record completeness:** `full_transcript`, `partial_transcript` or `prompt_only`, per session.

## 3. Semantic enrichment (`checkpoints/enrich/`)
- **Coverage:** every human prompt is sent to LLM reviewers (your agent's subagents) in batches, following
  `prompts/labelers/enrich_messages.md`. Prompts are grouped by session and read in order, together with the end of
  the agent's previous reply.
- **Fields:** sentiment, tone and emotions, frustration (0–3), politeness, thanks, praise, apology, nickname,
  profanity, insult, sarcasm, humour, correction, rejection, repeat, undo, comparison with another agent, blame,
  scope change, new idea, tangent, technical error paste, request type, quotability, evidence and confidence.
- **Frustration rule:** pasted error logs are labelled `tech_error_paste` and do not count as frustration.
  Frustration must come from the human's own words.
- **Validation** (`validate_enrich_batch.py`): fixed vocabularies; evidence, nicknames and swear words must be
  **exact substrings** of the message. A batch with any error is ignored until fixed.
- **Other semantic fields:** per-session `primary_category`, `outcome`, `complexity` and per-message `intent` and
  flags come from the earlier labelling phase.
- **Interpretation:** these are judgements. Aggregate them, and read individual labels with their `conf`.

## 4. Stories and quotes
- **Story selection** (`stories_prep.py`) is data-driven. Candidates come from: the highest summed frustration; the
  longest correction streaks; frustration followed by praise; the longest sessions; episodes with many agent
  switches; explicit agent comparisons; the longest debugging episodes; resurrections; ambitious prompts. Before
  enrichment exists, the contract flags (`is_correction`, `is_rejected_output`, `is_positive_feedback`) and the
  quantitative signals are used instead.
- **Dossiers** contain the human messages verbatim (up to 700 characters) and excerpts of the agent's replies.
- **Narrators** (subagents following `prompts/labelers/story_narrator.md`) write 0–1 story per dossier and skip
  dossiers without an arc.
- **Story validation** (`validate_stories.py`): every quote must be an exact substring of a human message, and that
  message must belong to one of the story's sessions. `verified_outcome` separates evidence from the agent's claims.
- **Quotes** (`memorable_quotes.json`): messages rated quotable (score ≥ 2), or score 1 with frustration ≥ 2, with
  near-duplicates removed. Each is re-checked as an exact substring and stored with timestamp, platform,
  environment, project, session, the agent's previous reply and the next human message as context.

## 5. Kinds of results
Every finding in `findings.json` records its kind, method, denominator, sample size, filters, limitations, evidence
ids, status (`ok` / `pending`) and source script:
- **measured:** a direct count or aggregate of recorded data.
- **estimate:** a measured quantity computed with an explicit heuristic (5-minute gaps, 3-hour episodes, lift ratios).
- **semantic:** an aggregate of LLM labels.
- **editorial:** humour or interpretation. Only in `wrapped_candidates.json` (archetypes, narratives).

## 6. Wrapped candidates
- **Sources:** `assemble.py` runs a fixed set of candidate generators (volume, rhythm, agents, language, emotions,
  evolution, projects, technology, tokens, archetypes) plus up to 40 quotes and every validated story. A generator
  whose findings are missing or too thin is skipped and listed in `skipped`.
- **Narratives:** templates filled with computed values. Their wording branches on the data (which agent leads,
  rising vs falling trend, night owl vs daylight coder); nothing is written about a specific person in advance.
  Narratives address "you"; pronouns in LLM text are neutralised.
- **Scores:** novelty, personal relevance, reliability, humour and visual potential are editorial 1–5 judgements.
  The rank is `1.0*novelty + 1.3*personal + 1.1*reliability + 1.2*humour + 0.8*visual`.

## 7. Known limitations (read before quoting a number)
1. **Uneven coverage.** Each tool keeps different history for different lengths of time. Claude Code deletes
   transcripts after about 30 days by default, so older months may be prompt history only (prompts, but no replies,
   tools or tokens). `coverage_by_platform` in `findings.json` shows the real windows. Comparisons of tokens, tools,
   outcomes or replies between agents are biased by those windows, and the per-month platform mix partly reflects
   retention.
2. **Missing months:** a month with no data is not proof of no usage. Other machines, cloud sessions and deleted
   files are out of scope.
3. **Outcomes:** LLM labels of what the content shows; "completed" often means the agent said so. Not a measure of
   model quality: project mix, task difficulty and history completeness differ.
4. **Active time:** a proxy based on activity events, not keyboard time.
5. **Technologies:** detected from literal mentions in a fixed catalog. A mention does not prove use.
6. **Tool status:** platforms report errors differently (explicit flags vs exit codes and patterns), so error rates
   are only roughly comparable.
7. **Tokens:** input includes cached input; some platforms report no cache-write figures.
8. **Small samples:** praise, profanity, nickname and comparison counts are often small. Treat differences as
   anecdotes.
9. **Privacy:** secrets, home paths, usernames, the hostname and git identity are redacted upstream. Quotes can
   still name third parties. Review them before sharing anything publicly.
