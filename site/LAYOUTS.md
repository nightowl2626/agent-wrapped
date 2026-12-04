# Layout catalogue

Every slide in `slides.json` picks one of these 35 layouts (`slide.layout`). Layouts hold no copy of their own: they
arrange the slide's `headline`, `support`, `stat`, `quotes` / `story`, and campaign `meta`. The demo data
(`demo-data/slides.json`) uses every layout once, so open the demo to see each one.

## Conventions shared by all layouts

| field | meaning |
|---|---|
| `headline` | Main line. In any layout that renders a headline, `{value}` becomes `stat.value` as an animated, highlighted number. |
| `support` | Body copy (optional everywhere). `{project}` becomes the privacy-aware `stat.project`. |
| `stat` | Layout payload, described below. Missing optional fields simply don't render. |
| `stat.labels` | Overrides for generic UI words, such as `{ "prompts_to": "prompts sent to", "days": "jours" }`. Campaign-wide overrides go in `meta.labels`. |
| `quotes[]` | `{text, when, platform, project, quote_id, private}`. The text must be verbatim from the user's messages (the validator enforces this). It shows as a redaction bar on public cards unless the item is approved in the archive or set to `private: false`. |
| `art` | Per-slot art override `{slot: assetId}`, or `null` to hide that art. The slots are listed below. If an asset is not a character sheet, it is drawn whole. |
| `assets[]` | The art ids a slide uses. They are checked by `validate_slides.py` and are useful for docs. |
| `palette` | One of: `chrome-uv`, `midnight`, `lavender-cobalt`, `cream-cherry`, `cherry-cream`, `hotpink-orange`, `yellow-plum`, `peach-cobalt`, `cobalt-peach`, `acid-black`, `day-night`, `holo`. Use the recommended one below unless you've checked contrast. |
| `gradient` / `typography` | Optional overrides. `gradient` takes `liquid-uv`, `sunset`, `holo`, `night-sky` or `peach-cobalt-split`. `typography` takes `serif`, `mono`, `wide` or `condensed`. |
| `shareable` | Set it to `false` for personal slides. The exporter then shows a warning. |

**Hero numbers shrink to fit.** Numbers like 7 and 7,036,298 both fit, and long words are scaled down too.

**Formats.** All layouts render in Story (9:16), Portrait (4:5) and Square (1:1). Wider formats switch to a second
arrangement through `@container (aspect-ratio > 0.7)` in `styles.css`. The caveats column lists the known limits.

**Shareability** means how safe the slide is on a public card by default. *Public*: numbers only. *Redacted*: quotes
or project names are hidden until you approve them. *Personal*: the slide is about private content, so mark it
`shareable: false`.

## Intro

| layout | for | stat payload (required → optional) | other fields | default art (slots) | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `cover` | Title slide. The campaign name comes from `meta.campaign` (or `meta.title_lines`). | → `value`, `stamp_word` (the rubber stamp shows `stamp_word ×value`) | `support` = subtitle | `bg_iridescent_uv` (background), `clo_sheet` (left, pose 3), `dex_sheet` (right) | chrome-uv | public | Keep `stamp_word` to 8 characters or fewer. In square, the stamp sits lower. |
| `counter-wall` | Scale of the year: 1 to 6 big counters. | `items[{value, label}]` | `support` = foot note | none | cream-cherry | public | The first item spans the full width. With 5 or 6 items in square, labels get small. |
| `ratio` | Two numbers and what one implies about the other. | `a`, `b` → `a_label`, `b_label`, `value` | headline with `{value}` | none | acid-black | public | `a` and `b` use a mono font: keep them to 7 digits or fewer. |

## Rhythm

| layout | for | stat payload | other | art | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `moon` | A night-owl count. | `value` | headline (serif) | `obj_moon` (object) | midnight | public | The headline sits over the art. Keep it short. |
| `clock` | Activity by hour on a 24-hour radial clock. | `hourly[24]` → `night:[start,end]` (highlighted hours), `quiet:[start,end]` (empty hours with a dashed arc), `value` + `label` (the big count under the text) | | `night_duo` (art) | midnight | public | `slide_data.quiet_window()` finds the quietest window. |
| `versus-bars` | Two bars, such as midnight vs breakfast. | `a`, `b`, `a_label`, `b_label` → `a_icon`, `b_icon` (emoji) | | none | lavender-cobalt | public | The smaller bar keeps a minimum height so its number stays readable. |
| `calendar` | A streak over a heat strip of the year. | `value`, `daily[{d:"YYYY-MM-DD", n}]` → `start`, `end` (streak, highlighted) | | none | yellow-plum | public | Weeks are columns starting on Monday. Any date range works. |
| `spike` | The busiest day as a giant number. | `value` → `top[[date, n], ...]` (entries 2 to 4 become runner-up chips), `date` | headline = "prompts in one day." | none | hotpink-orange | public | The number is translucent (overlay blend), so it needs a bright palette. |
| `split-mood` | Day you vs night you, as two percentages. | `a`, `b`, `a_label`, `b_label` → `unit` (default `%`) | | `dex_calm` (day), `dex_chaos` (night) | day-night | public | In square, the halves sit side by side. |

## Colleagues

| layout | for | stat payload | other | art | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `colleagues` | Prompts per agent, plus the monthly waves. | `claude`, `codex` → `monthly[{month:"YYYY-MM", claude, codex}]` | | `bg_peach_cobalt` (background), `clo_sheet` (claude), `dex_sheet` (codex) | peach-cobalt | public | Works when one agent is at 0. A single month draws a narrow wedge. |
| `job-split` | Category mix per agent. | `claude[[category, pct]]` and/or `codex[[category, pct]]` (up to 6 each) | `stat.labels.claude_title` / `codex_title` | none | peach-cobalt | public | Taxonomy ids from `spec/taxonomy.json` get friendly names. An empty side is hidden. |
| `relay` | Who starts and who finishes shared tasks. | `items[{value, label}]` (2) | | `relay` (art) | cobalt-peach | public | The lede is hidden in wide formats. |
| `breakup` | Agent switching, told as soap-opera drama. | `value` | | `breakup` (art) | cherry-cream | public | The ghost number is decorative and is cropped on purpose. |
| `quote-stack` | Up to 3 quote cards, such as cross-agent rescues. | → `value` | `quotes` (1 to 3) | `rescue` (art) | cobalt-peach | redacted | Keep quotes to about 140 characters or fewer. |

## Drama

| layout | for | stat payload | other | art | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `bubbles` | Nicknames or pet words, as bubbles. | `items[{word, n}]` (the first is the hero, up to 9) | | `obj_bubbles` (object) | hotpink-orange | public | A very long hero word shrinks. |
| `ledger` | Word counts sized by frequency, such as "please" vs "yes". | `items[{word, n, highlight?}]` (up to 6) | headline (serif) | none | cream-cherry | public | `highlight` turns a row cherry. |
| `swear-jar` | Profanity with a censor bar. | `top{word, n}` → `censor` (default `true`: first letter plus up to 6 stars) | | `obj_swearjar` (object) | yellow-plum | public (censored) | `×n` wraps to a new line for long words. |
| `meters` | Up to 4 "impatience" counters with spinners. | `items[{n, label}]` | headline gets a caret | none | lavender-cobalt | public | The second number is uppercased and the third is outlined (style only). |
| `glitch-collage` | A meltdown told through up to 5 quotes. | → `days` | `quotes` (1 to 5), `shareable: false` | `bg_punk` (background), `dex_chaos` (art) | cherry-cream | personal | Long quotes overlap. Keep each to about 90 characters or fewer. |
| `quote-poster` | One quote as a poster. | none | `quotes[0]`, headline = date/time line | none | hotpink-orange | personal | Big type scales with quote length. Aim for about 60 characters or fewer. |
| `story` | One reconstructed story. | none | `story{title, platform, beats[{time:"YYYY-MM-DD HH:MM", event}], quotes[{text, quote_id}], outcome}` | `clo_sheet` (art, pose 2) | peach-cobalt | personal | Shows 4 beats and 2 quotes. Use `duration` 10 to 12. |

## Multiverse (projects)

| layout | for | stat payload | other | art | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `planets` | Projects as bubbles. | `planets[{name, prompts, claude, codex}]` → `value` (total, for `{value}`) | | `obj_planets` (object) | yellow-plum | redacted | Labels the 6 biggest. On public cards they show as `#1`… Up to 60 planets. |
| `ranked` | Top 5 or 6 list. | `items[{name, value, unit?, detail?, private?}]` | `support` = foot | none | acid-black | redacted | `detail` is a free text line, such as "~12 h · 30 days". Hidden names become `#n`. |
| `graveyard` | One-day projects, plus new projects per month. | `value` → `new_per_month{"YYYY-MM": n}`, `hot` (the month to highlight; defaults to the maximum) | | `obj_tombstones` (object) | lavender-cobalt | public | Shows up to 12 months. |
| `resurrection` | The longest dormancy before a project came back. | `value` → `unit` (default "days"), `project`, `sticker` | `support` may use `{project}` | none | acid-black | redacted | The outlined number needs a dark palette. |
| `maze` | A share that kept growing, such as scope creep. | `value` → `unit` (default `%`) | | `obj_maze` (object) | chrome-uv | public | |
| `terminal` | A command on repeat. | `value` → `command` (defaults to the headline), `unit` (default "times"), `others[{cmd, n}]` (up to 5) | when `command` is set, the headline shows under the terminal | none | acid-black | public | Commands must not contain paths. The validator flags home paths. |
| `marathon` | The longest session. | `value` → `unit` (default `h`), `sticker` | `quotes[0]` = the session's first line (verbatim) | none | midnight | redacted | |

## Evolution

| layout | for | stat payload | other | art | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `shrinking-type` | A metric per period drawn as bars of type, such as prompt length. | `series[{q, chars}]` (up to 8) → `unit` (default "chars") | | `bg_acid` (background) | acid-black | public | |
| `trend-duo` | Two lines across periods. | `a[{q, pct}]`, `b[{q, pct}]` (the legacy names `autonomy` and `verify` are accepted) → `a_label`, `b_label` | | none | acid-black | public | Value labels hide beyond 8 points. |
| `pie-plan` | One percentage as a donut. | `value` (0 to 100) | | none | lavender-cobalt | public | |

## Finale

| layout | for | stat payload | other | art | palette | share | caveats |
|---|---|---|---|---|---|---|---|
| `awards` | Up to 6 joke awards backed by real numbers. | `items[{award, winner}]` | `support` = foot | `trophy_duo` (art) | chrome-uv | public | Keep `winner` to about 30 characters or fewer. |
| `trading-card` | The archetype card. | `traits[{label, value}]` (up to 4) → `rarity` (default "Ultra rare · {meta.year}") | headline = archetype name (fallback `meta.archetype`) | `card_owl` (emblem) | holo | public | Flavor text: about 160 characters or fewer. |
| `summary` | The shareable one-card summary (the "Download summary card" button). | `items[{value, label}]` (up to 6) → `archetype` (defaults to `meta.archetype`) | title from `meta.campaign`, subtitle from `meta.title` | `bg_iridescent_uv` (background), `card_owl` (emblem) | chrome-uv | public | Include exactly one summary slide. |
| `outro` | Closing line. | none | headline (mega type) | `night_duo` (art) | midnight | public | Keep the headline to about 4 words. |

## Default art pack (`public/assets/gen/`)

These images contain no text. They are described in `tools/asset_manifest.json`.
- **Mascots:** `clo_sheet` (Clo, the Claude Code mascot, in 3 poses) and `dex_sheet` (Dex, the Codex mascot).
- **Character scenes:** `dex_calm`, `dex_chaos`, `night_duo`, `relay`, `breakup`, `rescue`, `trophy_duo`.
- **Objects:** `obj_moon`, `obj_bubbles`, `obj_swearjar`, `obj_planets`, `obj_maze`, `obj_tombstones`, `card_owl`.
- **Backgrounds:** `bg_iridescent_uv`, `bg_peach_cobalt`, `bg_punk`, `bg_acid`.

New art can be added with `tools/generate_images.py`. Use it from a slide through `art: {slot: "<id>"}`.

## Adding a layout

1. Write a component in `src/Slides.tsx` and register it in `LAYOUTS`.
2. Add its styles under `/* layouts */` in `src/styles.css`, plus a wide-format rule.
3. Add the id to the `layout` enum in `slides.schema.json`.
4. Add its payload hint to `NEEDS` in `tools/validate_slides.py`.
5. Document it here and add a slide that uses it to the demo data.
