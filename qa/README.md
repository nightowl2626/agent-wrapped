# QA for the site

These scripts check the built site in a real browser and scan the bundle for leaks. Output goes to `qa/screens/`,
which is gitignored.

The Node scripts use the `playwright` installed in `site/node_modules`. If no browser is installed yet, run
`npx playwright install chromium` once in `site/`.

```bash
cd site
npm run build
npx vite preview --port 5189 --strictPort &      # keep it running while you test

node ../qa/screenshots.mjs            # every slide: desktop + mobile + story/portrait/square cards (public mode)
node ../qa/screenshots.mjs 0 7 12     # only some slides (0-based)
node ../qa/test_export.mjs            # real PNG downloads in all 3 sizes + summary card, explorer and archive
python ../qa/contact_sheet.py         # tiles the screenshots into qa/screens/sheets/*.png (needs: pip install pillow)
python ../qa/check_bundle.py          # leak scan of site/dist
```

| script | env / args | exit 1 when |
|---|---|---|
| `screenshots.mjs` | `BASE` (default `http://localhost:5189/`), `OUT`, `SLIDES` (path to slides.json), `VIEWS=desktop,mobile,story,portrait,square`, slide indexes | any console or page error |
| `test_export.mjs` | `BASE`, `OUT` | console errors, an export with the wrong size, or an empty explorer |
| `contact_sheet.py` | `--dir`, `--prefix`, `--cols`, `--width`, `--per` | never (it is a viewer helper) |
| `check_bundle.py` | `[dist dir]` | it finds the OpenRouter key, session or message ids, e-mails, home paths or personal identifiers |

## What to look for on the contact sheets
Open the sheets and look at every tile, in all three card formats:
- **Text:** clipped or overlapping text, especially long headlines, long numbers and long quotes.
- **Empty areas:** an empty chart usually means a missing `stat` field. `tools/validate_slides.py` warns about these.
- **Contrast:** palette and layout pairs with poor contrast (see the recommended palettes in `site/LAYOUTS.md`).
- **Privacy:** private quotes and project names leaking onto public cards. Card renders use public mode, so you should
  see redaction bars and `#n`.
- **Badge:** the yellow "Demo data" badge appears only while the site runs on the demo data.

`check_bundle.py` reads the key from `OPENROUTER_API_KEY` or a `.env` file at runtime, only to compare against it. It
never prints the key. For a hosted build, run it on the output of `VITE_PUBLIC=1 npm run build`.
