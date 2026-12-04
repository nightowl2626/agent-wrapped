---
name: wrapped-story
description: Use when choosing which Wrapped findings become slides, naming the campaign, designing chapters, or writing site/src/data/slides.json for the Agent Wrapped site.
---

# From findings to a story (slides.json)

## Overview
The template site renders whatever `slides.json` says. The quality of the Wrapped is decided **here**: which 25–35
findings, in what order, with what joke and what picture. Generic stats ("you sent many prompts") are filler. Look
for the findings that would make this person laugh or say "wait, really?".

## Process
1. **Read everything:** all candidates, quotes, stories, the report and vetoes. Shortlist about 50 and score them:
   recognizability, surprise, humour, reliability, visual idea.
2. **Name the campaign** after the user's own signature (most-typed phrase, defining habit, a recurring word). Write
   it into `workspace/creative/creative_direction.md` (start from the template `site/docs/creative_direction.md`)
   with the palettes, type and mascots.
3. **Chapters** (6–8). A good arc:
   - scale;
   - rhythm (when);
   - colleagues (agents);
   - drama (feelings and language);
   - what they built;
   - how they changed;
   - finale (archetype card, awards, summary, outro).
4. **Write `workspace/creative/storyboard.md` first.** One line per slide: headline, stat, layout, palette, art, caveat. Show it to
   the user (checkpoint).
5. **Build `slides.json`.** Use `site/tools/slide_data.py` helpers to pull viz payloads and verified quote excerpts
   from the database; `site/tools/example_build_slides.py` shows the pattern. Rewrite it for this person; don't
   ship the example's choices.
6. **Validate.** Run `python -I site/tools/build_archive.py`, then `python -I site/tools/validate_slides.py` until
   it passes.

## Slide rules
| Rule | Why |
|---|---|
| Headline is a sentence with a point of view; the number is the hero | "The moon knows you." beats "Late-night activity" |
| Every stat has `sources[]` pointing at finding ids | Powers the "How we counted" panel and validation |
| Caveat on the slide when it is an estimate or semantic | Funny without misleading |
| No layout twice in a row; rotate palettes light/dark | Avoids the dashboard feel |
| Quotes are verbatim and `private: true` | Public cards redact them until approved |
| Project names are private by default | Show "a project" publicly unless approved |
| A slide with nothing surprising is cut | 28 great slides beat 35 with filler |

Layouts available: `site/LAYOUTS.md`. If the story needs a new one, add it (component, CSS with `cqmin`/`cqh`
units, a square and 4:5 override) and document it.

## Common mistakes
- **Refilling the demo slides** with the user's numbers. Their story is different; start from their findings.
- **Archetype as a horoscope.** It must be built from 3–4 real behaviour stats shown on the card.
- **Joking about a vetoed topic,** or about third parties named in quotes.
- **Rounding that changes meaning** (0.7% shown as 1%). Keep one decimal under 10%.
