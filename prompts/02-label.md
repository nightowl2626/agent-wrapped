# Phase 2: Semantic labelling

Classify every recoverable session and every genuine human message with the taxonomy in `spec/taxonomy.json`
(categories, intents, outcomes, complexity, topics, message flags, confidence). Use the skill `wrapped-label`.

## Requirements
- **Judge content by reading it.** Read the actual conversation content. Filenames, titles, keyword rules or
  regexes are **not** classification. A script may *write out* labels you decided; it may not *decide* them.
- **Outcome evidence.** Outcome needs direct evidence: a confirmed fix, passing tests, the user's approval, or a
  visible unresolved error. An agent's claim of success is not verification.
- **Confidence.** Use confidence values that reflect real uncertainty. Unknown stays null.
- **Batches.** Work in batches with checkpoints:
  - `pipeline/labels/make_batches.py` writes the inputs and a rendered prompt per batch;
  - subagents label in parallel, then `validate_batch.py` must print OK;
  - `apply_labels.py` merges the labels and reports coverage.
- **Unfinished work.** If you cannot finish everything in this run, keep all records, checkpoint what is done and
  report the exact remaining coverage. Never fill the gap with defaults.

## Checkpoint
Show:
- the coverage per platform;
- the category distribution;
- 5 random session labels, with their summaries, so the user can sanity-check them.
