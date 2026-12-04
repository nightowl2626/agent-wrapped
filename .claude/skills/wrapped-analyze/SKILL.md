---
name: wrapped-analyze
description: Use when turning the collected and labelled agent history into Wrapped findings, fun statistics, verified quotes, stories and ranked candidates, or when a finding's number, denominator or quote needs checking.
---

# Analysis for the Wrapped

## Overview
The analysis produces **evidence**, not slides. Every finding carries method, denominator, sample size, filters,
limitations and supporting record ids, and is tagged `measured`, `estimate`, `semantic` or `editorial`. The
creative phase may only use what exists here.

## Stages (`analysis/run_all.py`)
| Stage | What it does | Needs |
|---|---|---|
| `quant` | Unify the platform datasets into `unified_history.sqlite`; metrics; deterministic insights | Phase 1 datasets |
| `prep` | Write message-enrichment batches and story dossiers, with rendered prompts | `quant` |
| (subagents) | Label the enrichment batches; narrate the stories (see `wrapped-label`) | `prep` |
| `all` | Semantic findings, quotes, stories, then assemble `findings.json` + `wrapped_candidates.json` + report | Labelled batches (partial is fine: missing parts are reported) |

Details: `analysis/README.md`. Metric definitions: `analysis/METHODOLOGY.md`.

## Definitions that matter
- **Prompt:** a `role='user'` message, which is human by contract. **Session:** a contract session.
- **Active day:** a local date (configured timezone) with at least one prompt. **Streak:** consecutive active days.
- **Active time:** event gaps capped at 5 minutes, overlaps merged across sessions. It is an *estimate*; say so.
- **Late night:** 00:00–04:00 local. Report the empty hours too; "zero prompts 04–08" is a great slide.
- **Projects:** unscoped directories (home, Downloads, Desktop) are not projects. Resurrection needs enough
  activity on both sides of the gap (for example 20+ prompts), or a 2-prompt project "comes back from the dead".
- **Comparing agents:** normalize per prompt or per session and mention coverage gaps. If one agent's transcripts
  were cleaned up, its outcomes and tokens are not comparable.

## What makes a good candidate
Rank on novelty, personal relevance, reliability, humour and visual potential. The best ones:
- **Make the user recognize themselves:** a nickname they use, an hour they never code, a command they type 1,000
  times.
- **Contain a contradiction or a twist:** "polite to one agent, swears at the other"; "prompts got shorter as
  delegation grew".
- **Stand on a number from a clear denominator,** with the caveat written in plain words.

## Quotes
- **Exact text.** A quote is an exact substring of a human message. The validators check this. Never fix typos and
  never merge two messages.
- **Excerpts.** Prefer sentence-bounded excerpts of at most 240 characters.
- **Privacy.** Skip anything that contains secrets, third-party personal data or someone else's name.
- **Private by default.** Every quote is `private: true` until the user approves it for public cards.

## Common mistakes
- **Treating semantic labels as measurements.** Write "labelled as frustrated", not "were frustrated".
- **Reading completion rates as model quality.** Task mix and coverage differ between agents.
- **Small samples presented as trends.** "3 of 5" is a story, not a statistic.
- **Inventing to land a joke.** If the funny version isn't true, find a different joke.
- **Ignoring vetoes.** Respect `workspace/creative/vetoes.json` from the user checkpoint.
