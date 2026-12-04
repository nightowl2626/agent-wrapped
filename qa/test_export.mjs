// End-to-end check of the in-browser PNG export (html-to-image), navigation, explorer and archive.
// Usage (from site/, with a preview server running):  node ../qa/test_export.mjs
// Env: BASE (default http://localhost:5189/), OUT (default qa/screens). Exits 1 on console errors or wrong export sizes.
import { createRequire } from 'node:module'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
const here = path.dirname(fileURLToPath(import.meta.url))
const { chromium } = createRequire(path.resolve(here, '..', 'site', 'package.json'))('playwright')
const BASE = process.env.BASE || 'http://localhost:5189/'
const out = path.resolve(process.env.OUT || path.join(here, 'screens')); fs.mkdirSync(out, { recursive: true })
const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1280, height: 860 }, acceptDownloads: true })
const errors = []; p.on('pageerror', e => errors.push(String(e))); p.on('console', m => { if (m.type() === 'error') errors.push(m.text()) })
await p.goto(BASE + '#/s/0'); await p.waitForTimeout(800)
for (let k = 0; k < 3; k++) await p.keyboard.press('ArrowRight')
const counter = await p.textContent('.controls .counter')
const demoBadge = await p.locator('.demo-badge').count()
await p.getByRole('button', { name: 'Export card' }).click()
const results = [], expected = { Story: [1080, 1920], Portrait: [1080, 1350], Square: [1080, 1080] }
for (const label of Object.keys(expected)) {
  await p.getByRole('radio', { name: new RegExp(label) }).check()
  const [dl] = await Promise.all([p.waitForEvent('download', { timeout: 60000 }), p.getByRole('button', { name: 'Download PNG' }).click()])
  const file = `${out}/export-${label.toLowerCase()}.png`; await dl.saveAs(file)
  const buf = fs.readFileSync(file); results.push({ label, w: buf.readUInt32BE(16), h: buf.readUInt32BE(20), bytes: buf.length, name: dl.suggestedFilename() })
}
let summary = null
if (await p.getByRole('button', { name: 'Download summary card' }).count()) {
  const [dl] = await Promise.all([p.waitForEvent('download'), p.getByRole('button', { name: 'Download summary card' }).click()])
  await dl.saveAs(`${out}/export-summary.png`); summary = dl.suggestedFilename()
}
await p.keyboard.press('Escape')
await p.goto(BASE + '#/explore'); await p.waitForTimeout(500)
const explorerItems = await p.locator('.ex-item').count()
if (explorerItems) { await p.locator('.ex-item button').first().click(); await p.screenshot({ path: `${out}/explorer.png` }) }
await p.goto(BASE + '#/archive'); await p.waitForTimeout(500)
const archiveQuotes = await p.locator('.q-card').count()
await p.screenshot({ path: `${out}/archive.png` })
const sizesOk = results.every(r => r.w === expected[r.label][0] && r.h === expected[r.label][1] && r.bytes > 20000)
console.log(JSON.stringify({ counter, demoBadge, exports: results, summary, explorerItems, archiveQuotes, sizesOk, errors }, null, 1))
await b.close()
process.exit(errors.length || !sizesOk || !explorerItems ? 1 : 0)
