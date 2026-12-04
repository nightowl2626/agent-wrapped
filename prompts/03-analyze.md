# Phase 3: Analysis

Turn the datasets into a deeply personal, evidence-based analysis of the user's year as an AI-assisted developer.
It is the factual foundation of a Wrapped experience: genuine engineering insights, behavioural discoveries,
humour and real memorable quotes.

**Scope:** don't build the website yet. Discover what is genuinely interesting first. Use the skill
`wrapped-analyze`; the code is in `analysis/` (`run_all.py quant` → `prep` → enrichment subagents → `prep` again (story selection uses enrichment) → narrator subagents → `all`; see `analysis/README.md`).

## 1. Unify and validate
- **Merge.** Merge the platform datasets into `workspace/analysis/unified_history.sqlite`, keeping platform and
  environment provenance.
- **Deduplicate and resolve.** Deduplicate any overlap, and resolve project aliases across environments and
  agents.
- **Document the gaps:** missing periods, incomplete history and schema inconsistencies.

## 2. Quantitative analysis
- **Volume:**
  - totals for sessions, human prompts, assistant messages and tool calls;
  - active days, longest streak, busiest days and longest sessions;
  - estimated active time, without double counting overlaps.
- **Rhythm and usage:**
  - monthly, weekly, daily and hourly distributions;
  - weekday vs weekend, late-night and early-morning activity;
  - platform and environment usage over time;
  - tokens and cache, only where reliable.
- **Projects and work:**
  - project rankings, lifecycles, new, abandoned and resurrected projects;
  - technologies and recurring combinations;
  - task categories over time;
  - tool failures, recurring errors and repeated commands.

All local-time analysis uses the configured timezone.

## 3. Semantic enrichment of human messages (subagent batches)
Use semantic judgement, not keyword matching. Treat pasted technical errors differently from the user's own
frustration. Keep evidence quotes, timestamps and confidence, and allow uncertain labels.

**Label for:**
- tone: sentiment, frustration, impatience, excitement, satisfaction, affection;
- manners: politeness, praise, apologies, gratitude;
- address: nicknames for agents;
- language: profanity, insults, sarcasm, humour;
- pushback: corrections, rejections, repeated instructions, undo requests;
- comparisons: comparisons between agents, and blame;
- direction: scope changes, new ideas, tangents;
- requests for planning, implementation, verification and autonomy.

## 4. Comparing the agents (if both are used)
**Compare how they are used:**
- categories, projects, technologies, time of day;
- prompt length, tone, corrections, praise, autonomy, tools, observed outcomes.

**Agent switching.** Detect switching on the same task: rescue missions, complaints about the other agent, second
opinions and repeated requests. Reconstruct the best switching stories from real messages.

**Caution.** Raw completion rates are not model quality. Consider complexity, project mix and history coverage.

## 5. Personal behaviour
Investigate how habits changed over the year:
- **Habits:** planning before implementing; prompt precision; delegation and autonomy; testing and verification
  requests.
- **Patterns:** frustration vs time of day or session length; scope creep; revived projects; environment
  differences; agents for different stages; phrases that predict long sessions.

Explore freely. Unexpected patterns and contradictions are the best material. Find things specific to *this*
person.

## 6. Fun statistics (grounded in evidence)
Examples (use only those the data supports):
- favourite agent nickname when frustrated;
- most frequent swear word;
- who gets more compliments;
- politeness decay;
- agent "betrayals";
- most repeated instruction;
- longest rant;
- biggest rabbit hole;
- most resurrected project;
- most chaotic session;
- famous last words before a long debug;
- longest correction streak;
- most absurd scope creep;
- favourite hour;
- a developer archetype.

Prioritize things that make the user laugh because they're recognizable. **Never invent quotes, events or stats to
make a joke work.**

## 7. Quotes and stories
- **Quotes:** funny, frustrated, ambitious or memorable lines, with:
  - the exact sanitized text;
  - timestamp, platform and project;
  - session id;
  - context, and why it is interesting.
- **Stories:** longer narratives, such as a debugging disaster, a breakthrough, a resurrection or an
  agent-switching incident.
- **Redaction.** Redact secrets and third parties' private information.

## 8. Reliability
For every metric, record:
- the method and denominator;
- the sample size and filters;
- missing-data limitations;
- supporting records.

Separate **measured** statistics from **estimates**, **semantic interpretations** and **editorial** jokes. Do not
treat agent-reported success as verified.

## 9. Deliverables (in `workspace/analysis/`)
- **Data:**
  - `unified_history.sqlite`;
  - the CSV exports (enriched messages, task episodes, project lifecycles, daily and hourly activity, platform
    comparison, technology usage, emotional analysis, agent switches).
- **Findings:** `memorable_quotes.json`, `memorable_stories.json`, `findings.json`.
- **Candidates:** `wrapped_candidates.json`, with **100+ candidates** if the data supports them. Each has a title,
  category, headline stat, supporting data, evidence, confidence, a suggested visual and a narrative. They are
  ranked by novelty, personal relevance, reliability, humour and visual potential.
- **Reports:** `analysis_report.md`, `methodology.md`.

## Checkpoint
Present the top ~30 candidates and the best quotes and stories. Ask whether any topic is off-limits (a project, a
person or a habit they would rather not see). Record vetoes in `workspace/creative/vetoes.json` (format in `AGENTS.md`).
