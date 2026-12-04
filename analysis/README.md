# analysis/: from aligned datasets to findings, quotes, stories and 100+ Wrapped candidates

Stdlib Python 3.10+. Run everything with `python -I` from the kit root. Every script reads `wrapped.config.json`
through `kitlib/config.py` (year, IANA timezone, workspace, platforms, `exclude_session_ids`); `WRAPPED_CONFIG` /
`WRAPPED_WORKSPACE` override it. All outputs go to `<workspace>/analysis/` (gitignored).

## Stages
```bash
python -I analysis/run_all.py quant     # unify + metrics + deterministic insights        (no LLM output needed)
python -I analysis/run_all.py prep      # enrichment batches + prompts, load enrichment, story dossiers + prompts
#   ... subagents run the rendered prompts (see "LLM batches") ...
python -I analysis/run_all.py all       # everything: quant + prep + semantic + insights + assemble
python -I analysis/run_all.py assemble  # only semantic + insights + assemble (after new LLM outputs)
```
`all` always works with whatever LLM outputs exist. Without enrichment the semantic findings are written with
`status: "pending"`, and candidates that need them are listed under `skipped` in `wrapped_candidates.json`. With
only one platform, Claude-Code-vs-Codex comparisons are skipped the same way.

Recommended order: `quant` → check the numbers → `prep` → enrichment subagents → `prep` again (story selection now
uses the enrichment) → narrator subagents → `all`.

| script | what it does |
|---|---|
| `unify.py` | Builds `unified_history.sqlite`: unions the platform tables, adds environment / WSL distro / native ids from provenance, the cross-platform `project_key`, local-time fields; drops excluded sessions and rows outside the year window; duplicate checks, `data_issues`, `unify_meta`. |
| `metrics.py` | Deterministic metrics + CSVs (`checkpoints/metrics_findings.json`). |
| `insights.py` | Behavioural patterns. Regex/count findings always; semantic ones once `enriched_messages` exists (`checkpoints/insight_findings.json`). |
| `make_enrich_batches.py` | Writes enrichment input batches and one rendered prompt per batch. Resumable. |
| `validate_enrich_batch.py` | Checks one enrichment output against its input (vocabularies, exact substrings). |
| `semantic.py` | Loads valid enrichment outputs into `enriched_messages`, semantic aggregates (`checkpoints/semantic_findings.json`). |
| `stories_prep.py` | Selects story candidates, writes dossiers and narrator prompts. |
| `validate_stories.py` | Checks one narrator output (quotes are exact substrings of human messages in the listed sessions). |
| `assemble.py` | Quotes, stories, `findings.json`, `wrapped_candidates.json`, `analysis_report.md`, copies `METHODOLOGY.md`. |
| `sql/core_metrics.sql` | Plain-SQL versions of the headline numbers. |

## Expected input layout
```
<workspace>/claude_code/history.sqlite     contract schema (spec/schema.sql), optional
<workspace>/codex/history.sqlite           contract schema, optional (at least one platform is required)
```
Optional extras that `unify.py` picks up when present:
- **Provenance**: a `record_provenance(entity_type, entity_id, session_id, platform, environment, wsl_distribution,
  native_session_id, ...)` table inside `history.sqlite`, or a sidecar `<dataset>/provenance.sqlite` holding that
  table. Without it the environment is guessed from `sessions.source_file` (WSL UNC path, drive letter, `/Users/`...).
- **Project crosswalk** (`pipeline/align.py`): `project_crosswalk.csv` with columns `crosswalk_key, platform,
  project_id, canonical_name`, searched at `<workspace>/`, `<workspace>/shared/`, `<workspace>/labels/`, the dataset
  folders, then any `*/project_crosswalk.csv` under the workspace. Without it, keys are derived from each project's
  git remote, otherwise its working directory.
- **Platform extension tables** named `<platform>_*` (e.g. `claude_code_session_detail` with `record_completeness`)
  are copied as-is. Without a detail table, completeness comes from `history_complete` / `assistant_message_count`.
- Session classification fields (`primary_category`, `outcome`, `complexity`, message `intent` and flags) come from
  the labelling phase; NULLs are fine (shown as `None`).

Optional config key: `"analysis": {"unscoped_project_keys": ["<home>/some/container"]}` adds folders to exclude from
project rankings (home, standard home folders, temp and any folder containing >= 3 other projects are excluded
automatically).

## Outputs (`<workspace>/analysis/`)
| file | content |
|---|---|
| `unified_history.sqlite` | all platforms in one database (+ `enriched_messages` after semantic.py) |
| `daily_activity.csv`, `hourly_activity.csv` | per day / per hour prompts, activity minutes, per platform and environment |
| `project_lifecycles.csv` | per project: first/last day, prompts, sessions, active minutes, tokens, resurrections, `is_unscoped_folder` |
| `technology_usage.csv` | technologies and top pairs |
| `task_episodes.csv`, `agent_switches.csv` | sessions grouped into episodes; platform hand-offs inside them |
| `platform_comparison_quant.csv`, `platform_comparison.csv` | per-platform quantitative (+ semantic) comparison |
| `enriched_messages.csv`, `emotional_analysis.csv` | per-prompt labels; rates by month, hour, weekday, position... |
| `findings.json` | every finding: id, value, kind, method, denominator, sample size, filters, limitations, evidence, status |
| `memorable_quotes.json` | verified verbatim quotes with context |
| `memorable_stories.json` | validated narrator stories |
| `wrapped_candidates.json` | ranked candidate slides (`count`, `by_category`, `skipped`, `candidates`) |
| `analysis_report.md`, `methodology.md` | generated report; copy of `analysis/METHODOLOGY.md` |
| `checkpoints/` | intermediate findings, enrichment and story batches |

## LLM batches (subagents)
Labelling is done by your own agent's subagents, locally. Nothing is uploaded.

**Message enrichment** (`checkpoints/enrich/`): `make_enrich_batches.py` writes `input/batch_XX.jsonl` (about 300
human messages each, whole sessions kept together, `--max-messages` / `--batches` to change) and
`prompts/batch_XX.md`, which is `prompts/labelers/enrich_messages.md` with the real input, output and validator
paths filled in. Give each subagent one prompt file. It writes `output/batch_XX.jsonl` and must get `OK` from
`validate_enrich_batch.py`. `semantic.py` ignores any batch that fails validation and lists it under
`enrichment_coverage.rejected_batches`. Re-running `make_enrich_batches.py` only creates batches for messages that
are not covered yet, so it can be resumed after new history or failed batches (delete a bad output to redo it).

**Stories** (`checkpoints/stories/`): `stories_prep.py` writes `dossiers/candidate_XX.md`, `candidates.json` and
`prompts/group_XX.md` (`prompts/labelers/story_narrator.md` rendered for about 5 dossiers, `--group-size`). Each
narrator writes `out/group_XX.json` and must get `OK` from `validate_stories.py`. The dossiers are regenerated on
every run: if you re-run prep after narrators finished, delete `out/` first or keep it (old outputs stay valid as
long as their quotes still verify).

## Checks before moving on
- `quant` prints totals: sessions, prompts, active days. Zero or absurd numbers mean the datasets are wrong; fix the
  pipeline, not the analysis.
- `findings.json -> pending` should be empty after enrichment; `wrapped_candidates.json -> skipped` explains what is
  missing.
- Read `analysis_report.md`, then show the user the top ~30 candidates.
