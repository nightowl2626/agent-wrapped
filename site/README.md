# Agent Wrapped: the site

The site is an interactive, Wrapped-style story of a developer's year with Claude Code and Codex. It shows slides
grouped into chapters, with two mascots (Clo and Dex). It also has a findings explorer (`#/explore`) and a quote and
story archive (`#/archive`). Any slide can be exported as a PNG card.

Everything runs locally. Viewing and exporting need no AI calls and no API key.

Stack: Vite 6, React 18 and TypeScript. The layouts are in `src/Slides.tsx`, the charts in `src/viz.tsx`, the
helpers and privacy logic in `src/lib.tsx`, and the player, explorer, archive and exporter in `src/App.tsx`.

## Run it
```bash
cd site
npm install
npm run dev                     # http://localhost:5178
npm run build && npx vite preview --port 5189      # production build
```

**Navigation:**
- Use ← and →, swipe, or tap the left and right edges to move between slides.
- Space plays or pauses; Home jumps to the start.
- *Chapter*, *How we counted* (method and caveats for the current slide) and *Export card* are in the control bar.

## Demo data vs your data
The site reads three files in `src/data/`. They are gitignored, because they are personal.

| file | written by | content |
|---|---|---|
| `slides.json` | you or your agent (see `tools/example_build_slides.py`) | campaign `meta`, `chapters` and `slides` (schema: `slides.schema.json`, layouts: `LAYOUTS.md`) |
| `explorer.json` | `python -I tools/build_archive.py` | every ranked candidate finding, with its method, sample size and limits |
| `archive.json` | `python -I tools/build_archive.py` | curated quotes and stories, all private by default |

**Demo data.** `npm run dev` and `npm run build` first run `tools/ensure-data.mjs`. It copies any missing file from
`demo-data/`, which holds a clearly fictional developer with invented projects and quotes, and uses every layout once.
While `meta.demo` is `true`, the site shows a yellow **Demo data** badge. The script never overwrites existing files.
To go back to the demo, run `npm run demo`.

**Your data.** After the analysis phases have filled `<workspace>/analysis/`, the steps are:
```bash
python -I tools/build_archive.py                # explorer.json + archive.json
python -I tools/example_build_slides.py         # a STARTING POINT for slides.json: rewrite it for the person
python -I tools/validate_slides.py              # must print OK before you share anything
npm run dev
```
`tools/slide_data.py` has the helpers that turn the unified history into slide payloads:
- the hourly clock and quiet window;
- the daily calendar and streak;
- busiest days;
- monthly activity per agent;
- project planets, the graveyard and dormancy;
- quarterly trends, prompt length and repeated messages;
- verified quote excerpts.

The creative choices, such as the campaign name, the headlines and which findings make the cut, follow
`docs/creative_direction.md`.

## Validate
`python -I tools/validate_slides.py [slides.json] [--demo]` checks:
- the JSON schema;
- that chapters and layout ids exist;
- that every quote is an **exact substring** of one of your messages in `unified_history.sqlite`;
- that every `sources[].finding` exists in `findings.json`;
- that every referenced asset exists;
- privacy: no session or evidence ids, home paths, e-mails, or your user name, home folder or git identity.

`--demo` skips the database and findings checks. The analysis folder comes from `wrapped.config.json` (`workspace`)
or the `WRAPPED_WORKSPACE` environment variable.

## Exporting cards
Click **Export card**, pick a format (Story 1080×1920, Portrait 1080×1350 or Square 1080×1080), then choose
**Download PNG** or **Download summary card**.

**Privacy:**
- **Public by default.** Exported cards hide quotes and project names unless you approve them in *Quotes & stories*.
  Approvals are stored in this browser's localStorage. Setting `private: false` on a quote in `slides.json` approves it.
- **Ids.** Session and evidence ids never appear on slides or cards, and `build_archive.py` strips them from the
  bundled data.
- **Hosting.** If you host the site, run `VITE_PUBLIC=1 npm run build`. This removes private quote text, project
  names and the archive from the files themselves, and disables the archive view. Afterwards run
  `python -I ../qa/check_bundle.py`, which scans `dist/` for your OpenRouter key, evidence ids, e-mails, home paths and
  personal identifiers.

## Art
The default pack is in `public/assets/gen/`. It has 20 text-free PNGs: the mascots Clo and Dex, scenes, objects and
backgrounds. It is ready to use and costs nothing.

To restyle it or add art:
1. Edit `tools/asset_manifest.json`. Keep prompts abstract: no names, no projects, no quotes.
2. Run the generator:
   ```bash
   python -I tools/generate_images.py --dry-run                  # what would be generated, and the estimated cost
   python -I tools/generate_images.py --phase concept   # look at these first, then:
   python -I tools/generate_images.py --phase batch                # unchanged assets are cached and skipped
   python -I tools/generate_images.py --only relay --force       # redo one asset
   ```
The key `OPENROUTER_API_KEY` is read from the environment or the nearest `.env` (`site/`, then the kit root). It is
never printed, logged or shipped to the browser. The budget defaults to `image_budget_usd` in `wrapped.config.json`,
and `--budget` overrides it. Use new art in a slide with `"art": {"<slot>": "<asset id>"}` (see `LAYOUTS.md`).

## Visual QA
See `../qa/README.md`. The short version:
```bash
npm run build && npx vite preview --port 5189 &
node ../qa/screenshots.mjs && node ../qa/test_export.mjs && python -I ../qa/contact_sheet.py
python -I ../qa/check_bundle.py
```

## Docs
- `LAYOUTS.md`: every layout, its payload, its art slots and its caveats.
- `slides.schema.json`: the JSON Schema for `slides.json`.
- `docs/creative_direction.md`: the concept, characters, type, palettes, motion, image rules and privacy model.
