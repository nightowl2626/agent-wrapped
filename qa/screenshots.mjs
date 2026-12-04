// Visual QA: screenshots of every slide (desktop + mobile) and the three export formats (rendered in public mode).
// Usage (from site/):  npm run build && npx vite preview --port 5189 &   then   node ../qa/screenshots.mjs [slideIdx...]
// Env: BASE (default http://localhost:5189/), OUT (default qa/screens), SLIDES (path to slides.json, default site/src/data/slides.json),
//      VIEWS=desktop,mobile,story,portrait,square (subset to render)
import { createRequire } from 'node:module'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
const here = path.dirname(fileURLToPath(import.meta.url))
const site = path.resolve(here, '..', 'site')
const { chromium } = createRequire(path.join(site, 'package.json'))('playwright')
const BASE = process.env.BASE || 'http://localhost:5189/'
const out = path.resolve(process.env.OUT || path.join(here, 'screens')); fs.mkdirSync(out, { recursive: true })
const slides = JSON.parse(fs.readFileSync(process.env.SLIDES || path.join(site, 'src/data/slides.json'), 'utf8')).slides
const views = (process.env.VIEWS || 'desktop,mobile,story,portrait,square').split(',')
const only = process.argv.slice(2).map(Number)
const idxs = only.length ? only : slides.map((_, i) => i)
const pad = i => String(i + 1).padStart(2, '0')
const browser = await chromium.launch()
const errors = []
const watch = (page, tag) => {
  page.on('pageerror', e => errors.push(`${tag}: ${e}`))
  page.on('console', m => { if (m.type() === 'error') errors.push(`${tag}: ${m.text()}`) })
}
for (const [name, vp] of [['desktop', { width: 1440, height: 900 }], ['mobile', { width: 390, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true }]]) {
  if (!views.includes(name)) continue
  const page = await browser.newPage({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: vp.deviceScaleFactor || 1, isMobile: vp.isMobile, hasTouch: vp.hasTouch })
  watch(page, name)
  for (const i of idxs) {
    await page.goto(`${BASE}#/s/${i}`); await page.waitForTimeout(2600)
    await page.screenshot({ path: `${out}/${name}-${pad(i)}-${slides[i].layout}.png` })
  }
  await page.close()
}
for (const [fmt, w, h] of [['story', 1080, 1920], ['portrait', 1080, 1350], ['square', 1080, 1080]]) {
  if (!views.includes(fmt)) continue
  const page = await browser.newPage({ viewport: { width: w, height: h } })
  watch(page, fmt)
  for (const i of idxs) {
    await page.goto(`${BASE}#/render/${i}/${w}x${h}/public`); await page.waitForTimeout(900)
    await page.screenshot({ path: `${out}/card-${fmt}-${pad(i)}-${slides[i].layout}.png` })
  }
  await page.close()
}
await browser.close()
console.log(JSON.stringify({ screens: out, slides: idxs.length, errors }, null, 1))
process.exit(errors.length ? 1 : 0)
