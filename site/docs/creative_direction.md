# Creative direction and design system

This is the visual and editorial system behind every Wrapped built with this kit. The layouts, palettes and art
already implement it, so your job is mostly editorial: choosing the campaign idea, the slides and the words.

## The idea: name the year after the person's own words
The reference campaign was called **"Yes, continue"**. It was named after the two messages its owner typed most
often. The whole year became a conversation they kept saying yes to. That one decision gave everything else a
voice: the caret ▍, the rubber stamp, and a cover that reads like a prompt.

**Do the same for each new person, without reusing "Yes, continue".**
1. Find their signature phrase. Good sources are the top short whole messages (`slide_data.Ctx.most_repeated_messages()`),
   a catchphrase, a nickname they give the agents, or a habit ("one more thing", "ship it", "why is it purple").
2. Put that phrase in `meta.campaign`, and its key word in the cover stamp (`stat.stamp_word`).
3. Reuse it in the summary, the archetype card ("Signature move") and the outro.

The demo data uses the invented phrase "Ship it, please". It is an example, not a default.

**Tone: affectionate roast.**
- Every joke is attached to a real number or a verbatim line. Nothing is invented to land a punchline.
- Where a number is an estimate or an AI-made (semantic) judgement, say so in plain words. Use the slide's `caveat`
  and the sources' `kind`, `method` and `limitations`, which feed the "How we counted" panel.
- Never mock what someone said in a moment of real distress. Choose funny over cruel.

## Characters
| | **Clo** (Claude Code) | **Dex** (Codex) |
|---|---|---|
| Silhouette | Round pebble that hovers, with no legs and an 8-point starburst halo | Tall narrow terminal block with long chrome limbs, a spring antenna and sneakers |
| Material | Apricot and peach pearl ceramic with a soft chrome sheen | Cobalt anodised chrome with a holographic chest plate |
| Face | Calm oval eyes, small smile | Visor screen with acid-green pixel eyes |
| Personality | The unhurried closer: finishes things, rescues, takes the last word | The hyperactive opener: sprints first, tests everything, takes the heat |

These personalities are defaults. If the data says the opposite (for example, Claude Code does the frantic early
work), flip the roles in the copy. The art is neutral enough for either.

The reference sheets (`clo_sheet.png`, `dex_sheet.png`) are passed as image references to every later character
generation, which keeps the two consistent. The characters share one visual language (pearl and chrome, studio light,
a collectible-toy finish) but have opposite shapes: round against rectilinear, hovering against sprinting.

## Typography
| role | family | use |
|---|---|---|
| Display | **Bricolage Grotesque** (variable: weight 200–800, width 75–100) | Oversized headlines and numbers. The width axis is squeezed or stretched per slide, so type works as a material, not a label. |
| Editorial | **Instrument Serif**, italic | Verbatim quotes and narrator asides. The serif marks "a human said this". |
| Mono | **JetBrains Mono** | Only for things that were literally typed in a terminal or prompt (commands, the caret). |

**Scale.** Sizes use container units, so slides render identically at any export size:
- display XL: `22cqmin`, for single hero numbers (they shrink automatically to fit long values);
- display L: `11cqmin`;
- headline: `7.4cqmin`;
- body: `3.1–3.4cqmin`, line-height 1.25 for sans and 1.35 for serif, at most 34ch.

Headlines are sentence case. There are no tracked-out all-caps eyebrows.

## Palettes
Each slide gets one palette. Rotate them so adjacent slides always contrast.

| token | colours | suits |
|---|---|---|
| `chrome-uv` | ultraviolet #5B21FF → lilac #C9C3FF, chrome #E4E6EE, ink #FBFAFF | cover, maze, awards, summary |
| `midnight` | navy #0A1440, cobalt #2436B8, lavender #C9B8FF, moon #F1EEFF | night slides, clock, marathon, outro |
| `lavender-cobalt` | lavender #CDBEFF, electric blue #1F3BFF | versus bars, meters, graveyard, pie |
| `cream-cherry` / `cherry-cream` | cream #FFF0D9, cherry #E0122B | counter wall, ledger, breakup, meltdown |
| `hotpink-orange` | hot pink #FF2E88 → orange #FF7A1A, cream ink | busiest day, nicknames, quote poster |
| `yellow-plum` | yellow #FFE14D, deep plum #3A0F3F | streak calendar, swear jar, planets |
| `peach-cobalt` / `cobalt-peach` | peach #FFB48A, cobalt #1B3BFF | the colleagues chapter |
| `acid-black` | acid #B6FF3B on true black #000 | terminal truths: ratio, ranked, commands, evolution |
| `day-night` | split: sky #FFE7A8 / night #120B3D | the two-moods slide |
| `holo` | iridescent conic gradient | the trading card |

**Gradient overrides (`slide.gradient`):**
- `liquid-uv`: radial, violet → lilac;
- `sunset`: pink → orange at 115°;
- `holo`: a conic gradient through pink, yellow, cyan and violet;
- `night-sky`: navy → cobalt;
- `peach-cobalt-split`: a hard diagonal.

Each layout has a recommended palette (`LAYOUTS.md`). Some layouts depend on contrast, such as the outlined number on
`resurrection` and the overlay number on `spike`, so check the screenshots when you deviate.

## Shape language and recurring elements
- **The caret ▍.** A blinking terminal caret closes the campaign title and the meter headline, and pulses while autoplay waits.
- **The rubber stamp.** A roundel stamped with the signature word lands on the cover.
- **Chrome stars.** The 4-point sparkle from the art.
- **Halftone grain.** An SVG fractal-noise overlay at about 9% on every slide gives a printed-poster feel.
- **Sticker labels.** Rotated pill stickers carry method notes ("estimate", "could also be missing history"), so caveats read as part of the design instead of fine print.

## Composition principles
1. **No two adjacent slides share a layout.** There are 35 layouts, so aim for 25–35 slides in 5–7 chapters.
2. **One hero per slide**: a number, a quote or a character. Everything else stays quiet.
3. **Full-bleed colour.** Art bleeds off the edges, and type overlaps art where the art leaves room. The art was
   generated with negative space on purpose.
4. **Asymmetry by default.** Hero numbers sit off-centre and crop at the edge on tall formats.
5. **Quotes are never paraphrased.** They are shown verbatim, in the serif italic, with date, time and agent.
   `validate_slides.py` rejects any quote that is not an exact substring of one of the user's messages.

## Motion
- **One orchestrated entrance per slide:**
  - numbers count up over 1.2 s (ease-out-expo);
  - the headline reveals through a rising mask;
  - art settles with a 0.6 s spring;
  - mascots bob gently.
- **Story timing.** Autoplay advances after `duration` seconds. A progress bar fills along the top, grouped by chapter.
- **Reduced motion.** Every animation is replaced by its final state, and autoplay stays off unless you start it.
- **Exports.** Cards always render the final, static state.

## Image generation rules
- **What gets generated.** Only illustrations, objects and backgrounds. All text, numbers and quotes are HTML, and no
  image ever contains letters.
- **What gets sent.** No personal data. Prompts are abstract (`tools/asset_manifest.json`): never put names, project
  names, quotes or conversation content in them.
- **Models.** These are configurable in the manifest:
  - characters and poses use an image model that accepts reference images, with a transparent background and the
    character sheets as references;
  - backgrounds and objects use a cheaper scene model.
- **Budget.** Spending is capped by `image_budget_usd` in `wrapped.config.json`, which the CLI `--budget` overrides.
  The default pack costs nothing to reuse: the generator's cache recognises it.

## Privacy model
- **Private by default.** Quotes, stories and project names are private by default on exported cards. Approve
  individual items in the archive (`#/archive`); approvals are stored in this browser's localStorage. Setting
  `private: false` on a quote in `slides.json` approves it permanently.
- **Public cards.** Cards use public mode by default. Hidden quotes become a redaction bar, and project names become
  "a project" or `#n`.
- **Hosting.** If you host the site, build it with `VITE_PUBLIC=1 npm run build`. This removes private quote text,
  project names and the archive from the bundle itself, not just from the screen. Then run `python ../qa/check_bundle.py`.
- **What never ships.** Session, message and evidence ids never appear on slides or exports. `build_archive.py`
  strips them, and `validate_slides.py` and `check_bundle.py` enforce it.
