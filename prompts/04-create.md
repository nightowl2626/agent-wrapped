# Phase 4–6: Creative direction, art and the website

You are an award-winning digital creative director, editorial designer, data storyteller and frontend engineer.
Create an exceptionally polished, personalized, interactive Wrapped experience from the user's analysis.

The analysis is done. Don't redo it. Use the skills `wrapped-story`, `wrapped-art` and `wrapped-site-qa`.

## 1. Existing data (`workspace/analysis/`)
**Read:**
- `wrapped_candidates.json`, `memorable_quotes.json`, `memorable_stories.json`;
- `findings.json`, `analysis_report.md`, `methodology.md`;
- `unified_history.sqlite` and the CSV exports;
- `workspace/creative/vetoes.json`, if the user set any.

**Review every candidate yourself.** The ranking is only a suggestion. Select on:
- personal relevance, humour, surprise and emotional impact;
- visual potential, statistical reliability and narrative value.

## 2. Creative vision
**The brief:** an original annual campaign in the spirit of Spotify Wrapped, crossed with experimental graphic
design, digital maximalism, Y2K retrofuturism, internet culture and playful editorial illustration. It should feel
like a premium creative campaign, not a SaaS dashboard.

**Use:**
- oversized type; full-bleed compositions and unexpected layouts;
- saturated colours, iridescent gradients, chrome objects and liquid shapes;
- grain; playful 3D illustration; geometric patterns; distorted type;
- developer culture; animated data viz; recurring motifs; tasteful humour.

**Avoid:**
- generic dark-purple AI pages and excessive glassmorphism;
- dashboard cards and repetitive layouts;
- stock photos, glowing brains and meaningless charts;
- corporate motivation;
- copying Spotify branding.

## 3. Visual identity (the design system document comes first)
**The campaign name** should come from the user's own data: their signature phrase, most-typed word or defining
habit. The example campaign in `site/docs/creative_direction.md`, "Yes, continue", is named after its original
user's two most-typed messages. Find this user's equivalent.

**Define:**
- display, supporting and monospace type;
- 8–12 contrasting palettes and a gradient library;
- illustration style, shape language and recurring elements;
- motion principles and composition principles;
- the mascots.

**Palette ideas:**
- acid green and black; electric blue and lavender; hot pink and orange; cherry and cream;
- chrome and ultraviolet; peach and cobalt; yellow and plum.

Write `workspace/creative/creative_direction.md` (identity and design system, based on the template
`site/docs/creative_direction.md`) before building slides.

## 4. Recurring characters
Use two mascots, one per agent (or one, if the user only used one agent):
- **Distinct.** They need different silhouettes and personalities; not identical robots in two colours.
- **Throughout the story.** They appear for collaboration, switching, debugging, rivalry, praise, frustration,
  rescues, hand-offs and late nights.
- **Consistent.** Keep their reference sheets and reuse them as references for every later generation.

The default pack ships **Clo** (Claude) and **Dex** (Codex) with 20 scenes. Reuse them, or design new characters
if the user wants their own.

## 5. Narrative structure
**Size:** 25–35 main slides, in **chapters**, not a random stat list.

**Example chapters** (reorder or replace them based on the strongest real findings):
- **Intro**: scale.
- **Rhythm**: when they code.
- **The colleagues**: agent vs agent.
- **The drama**: their relationship with AI.
- **The multiverse**: what they built.
- **The evolution**: how they changed.
- **Finale**: archetype, awards, summary card, outro.

**Example treatments** (inspiration, not requirements):
- **Night owl:** a chrome moon with orbiting clocks.
- **Frustration after midnight:** a calm mascot next to a chaotic one.
- **Nicknames:** inflatable speech bubbles.
- **Gratitude:** an editorial ledger of "thanks" vs "yes" vs "continue".
- **Who opens, who closes:** a relay race.
- **Agent switching:** a breakup scene with verified quotes.
- **Scope creep:** a line turning into a maze.
- **Projects:** a planetary system.
- **A meltdown:** a punk glitch collage of real messages.
- **Prompt evolution:** shrinking type.
- **Archetype:** a collectible trading card built from real behavioural findings.

## 6. Slide manifest: `site/src/data/slides.json`
The format is in `site/slides.schema.json`, the layouts are catalogued in `site/LAYOUTS.md`, and the helpers are
in `site/tools/slide_data.py`.

**Fields per slide:**
- id, chapter, purpose;
- headline, support;
- stat, with `sources` pointing at finding ids;
- layout, palette, gradient, typography;
- assets, viz spec, motion, duration;
- mobile notes, shareable, caveat;
- quotes (verbatim, private by default).

Mix the layout types: hero stats, split comparisons, editorial posters, animated charts, quote posters, timelines,
character scenes, collages, kinetic type, story sequences, ranked lists and award cards. Never repeat one layout
on two neighbouring slides.

If the layout you need does not exist, add it to `site/src/Slides.tsx` and `styles.css`, document it in
`LAYOUTS.md`, and follow the existing container-query conventions.

## 7. Art: `wrapped-art`
**Default:** use the bundled pack in `site/public/assets/gen/`. It costs nothing.

**Custom art** (if the user opted in and provided `OPENROUTER_API_KEY`):
1. **Read the docs first.** Read the current OpenRouter image documentation and list the available models before
   choosing one.
2. **Manifest.** Write or extend `site/tools/asset_manifest.json`. Each entry has a prompt, the slides it serves,
   aspect ratio, composition, palette, purpose and references.
3. **Estimate cost.** Estimate the spend before generating anything.
4. **Concepts first.** Generate 3–4 concepts, *look at them*, show the user, then run the batch.
5. **Budget.** Respect the budget (default $5, never exceeded). Cache all outputs, and log the model, prompt,
   reference hashes, settings and cost.

**Prompt and image rules:**
- **No text in images.** Never generate whole slides; never put numbers, quotes or headings in images.
- **Transparent cut-outs.** Generate characters and objects on transparent backgrounds. Leave negative space in
  backgrounds.
- **Abstract prompts only.** Prompts must never contain the user's names, project names, quotes or any
  identifiable data.

## 8. Website (template in `site/`)
**The template already provides:**
- a full-screen story with transitions, animated stats, swipe, keyboard, prev/next and chapters;
- progress, pause/resume, replay, autoplay and reduced motion;
- local assets only, with no API calls at runtime;
- a findings explorer, a quote and story archive, and PNG export at 1080×1920, 1080×1350 and 1080×1080 plus a
  summary card.

**Your job:**
- **Generate the data.** Run `python -I site/tools/build_archive.py` (explorer and archive data), then write
  `slides.json`.
- **Adapt the template.** Change layouts and styles where the story needs it.
- **Keep the privacy defaults:**
  - exported cards are public by default: aggregates only;
  - quotes and project names appear only after the user approves them in the archive;
  - session and evidence ids never appear;
  - `VITE_PUBLIC=1` for any hosted build.

## 9. Accuracy
**Sources.** Every number comes from the findings or a reproducible query. Never invent values or quotes, and run
`site/tools/validate_slides.py`.

**Keep these distinctions on the slides themselves**, with detail in the "How we counted" panel:
- active time is an estimate;
- missing history affects comparisons;
- agent-claimed completion is not verified;
- small samples are not trends;
- emotional labels are interpretations;
- the archetype is playful.

Be funny without being misleading.

## 10. Quality control (`wrapped-site-qa`)
**Phases:**
1. Audit the data and select the narrative.
2. Set the identity.
3. Write the manifest.
4. Make concepts and art.
5. Build.
6. **Screenshot every slide** at mobile, desktop and the 3 export sizes, and look at them.
7. Fix and iterate.
8. Validate stats, quotes, privacy, navigation and responsiveness.
9. Run the bundle leak check.

**Look for:**
- clipped text, awkward wrapping, low contrast (light text on light chrome is a common trap);
- overlapping elements in the square and 4:5 formats;
- badly cropped art;
- inconsistent mascots;
- repetitive or boring slides;
- broken navigation, missing assets, wrong numbers and privacy leaks.

**Deliverables:**
- the working site, `creative_direction.md` and the design system;
- `workspace/creative/storyboard.md`, `slides.json`, the asset manifest and assets;
- the cost report (`workspace/creative/generation_cost_report.md`);
- the explorer, archive and export;
- a short note to the user on how to open it (`npm --prefix site run dev`).

**The goal** isn't to tell them they used AI a lot. It's to make them recognize themselves, laugh at their own
habits and discover things about their year they never noticed. Be creative. Surprise them.
