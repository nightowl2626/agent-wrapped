---
name: wrapped-art
description: Use when deciding on or generating illustrations, mascots, objects or backgrounds for the Agent Wrapped site, including OpenRouter image generation, reference sheets, transparency, budgets and cropping poses from character sheets.
---

# Wrapped art

## Overview
Art is decoration and character, **never information**. All words and numbers are HTML. The default pack in
`site/public/assets/gen/` costs nothing: mascots Clo (Claude) and Dex (Codex), plus scenes, objects and
backgrounds, listed in `site/tools/asset_manifest.json`. Generate only what the story needs and the pack lacks.

## Generation (OpenRouter)
```bash
python -I site/tools/generate_images.py --dry-run                 # plan + cost estimate, no spend
python -I site/tools/generate_images.py --phase concept           # 3-4 concepts first: LOOK at them
python -I site/tools/generate_images.py --phase batch --budget 5  # cached: unchanged prompts are skipped
python -I site/tools/generate_images.py --only <asset_id> --force # redo one asset
```
- **Key and logs.** The key comes from `OPENROUTER_API_KEY` in the environment or `.env`, and is never printed. A
  log of models, prompts, reference hashes, costs and image hashes goes to
  `public/assets/gen/generation_log.json`.
- **Docs and models.** Before choosing models, read the current OpenRouter image docs and list the models. They
  change; don't trust a hard-coded id.
- **Proven set-up (2026):**
  - API: the dedicated Images API (`POST /api/v1/images`) with `background: "transparent"` for cut-outs;
  - character references as `input_references` data URLs;
  - one model for characters (good reference adherence), a cheaper one for backgrounds and objects;
  - cost: about $0.02–0.06 per image; a full 20-asset set came to about $0.70.

## Prompt rules
| Rule | Why |
|---|---|
| Abstract and sanitized: no names, projects, quotes or numbers | Privacy: prompts leave the machine |
| "No text, letters, numbers or logos" in every prompt | Models love adding fake UI text |
| Background prompts say "no characters, no figures" | Otherwise a toy mascot appears in your backdrop |
| Characters on transparent backgrounds, against reference sheets | Consistency, and they can be layered and animated |
| Backgrounds leave negative space where the text goes | The type sits on the art |
| One concept round before the batch | A bad style costs 20× if you skip it |

## Using sheets in the site
- **A sheet holds 3 poses side by side.** Equal-thirds cropping breaks when poses overlap (you get a neighbour's
  foot). Measure the figure columns from the alpha channel, then crop per pose:
```python
from PIL import Image
a = Image.open("dex_sheet.png").getchannel("A"); w, h = a.size; px = a.load()
cols = [any(px[x, y] > 40 for y in range(0, h, 2)) for x in range(w)]   # figure present in column x?
# runs of True = figures; record (start/w, end/w) per pose in the CROPS table of src/Slides.tsx
```
- **Overlapping poses.** If two poses overlap, use only the clean pose, or regenerate the sheet with more spacing.
- **Check transparency.** Confirm it via the PNG alpha channel, not by eye on a white background.

## Common mistakes
- **Whole slides as images.** Never; slides are HTML.
- **A batch over budget.** The script stops at the budget; don't raise it without asking.
- **Unlogged regeneration.** Overwriting assets by hand breaks the cache and the cost report.
