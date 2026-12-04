---
name: wrapped-site-qa
description: Use when building, previewing, exporting or reviewing the Agent Wrapped site, when slides look clipped, low-contrast, overlapping or empty, when PNG card exports differ from the screen, or before telling the user the site is done.
---

# Site build and visual QA

## Overview
"It compiles" is not done. **Screenshot every slide in every format and look at the images.** Most defects only
show in one aspect ratio. Iterate until the contact sheets are clean, then run the privacy checks.

## Loop
```bash
cd site && npm install && npm run build
npx vite preview --port 5189 --strictPort   # keep running: separate terminal / background task
node ../qa/screenshots.mjs           # from site/; defaults to http://localhost:5189/            # mobile + desktop + story/portrait/square cards per slide -> qa/screens/
python -I ../qa/contact_sheet.py      # tile them; then READ the sheet images
node ../qa/test_export.mjs            # real PNG downloads at 1080x1920 / 1080x1350 / 1080x1080 + summary card
python -I tools/validate_slides.py    # stats sourced, quotes verbatim, no ids/home paths/names
python -I ../qa/check_bundle.py       # dist/ has no API key, session ids, personal strings
```
`screenshots.mjs` accepts slide indexes to re-shoot only what you changed.

## Architecture facts you need
- **One component, every size.** Slides use container-query units (`cqmin`, `cqh`) on `.slide { container-type:
  size }`, so the same component renders the screen and every export. Square and 4:5 fixes go in
  `@container (aspect-ratio > 0.7)` blocks.
- **Routes:**
  - `#/s/<n>` for a slide;
  - `#/render/<n>/<W>x<H>[/public]` renders one slide statically, which is what the screenshots use;
  - `#/explore`, `#/archive`.
- **Exports render with `forcePublic`.** Quotes become redaction bars and projects become "a project" unless the
  user approved them in the archive (stored in localStorage).
- **`VITE_PUBLIC=1 npm run build`** for anything hosted: forced public mode, no archive.

## Defects seen in practice
| Defect | Fix |
|---|---|
| White text on pale chrome or iridescent art | Dark ink, a translucent panel behind the text, or a text halo |
| Huge number renders tiny | A CSS rule like `.cell span` also hit the number's span; render numbers in their own element (`<bdi class="num">`) |
| Every screenshot shows slide 1 | Hash navigation needs a `hashchange` listener |
| Number wraps as "9.3 / %" | Grid children split; use flex with `white-space: nowrap` |
| Pie or orbit invisible in square | Flex item shrank to 0: `flex-shrink: 0` and an explicit width |
| Labels collide on a two-line chart | Upper series labels above, lower series below, decided per point |
| Bubbles all at the centre | A CSS transform animation overrode the SVG `transform`; animate opacity only |
| Card cut off at the bottom | Size from height (`height: min(88cqh, …)`, `aspect-ratio`), with flexible inner parts |
| Mascot crop shows a neighbour | Crop per pose from measured alpha columns (see `wrapped-art`) |
| Decorative glitch duplicates the title in red | Remove the pseudo-element |

## Before saying done
- No clipped or overlapping text in any of the 5 renders per slide.
- Contrast is readable on every palette; check the light chrome palettes especially.
- Navigation works by keyboard, swipe and tap; autoplay, pause and replay; reduced motion.
- `test_export.mjs` passes with zero console errors; the explorer and archive load.
- `validate_slides.py` and `check_bundle.py` are clean.
- Your report tells the user what is measured, what is estimated and what is interpreted, and how to open the site.
