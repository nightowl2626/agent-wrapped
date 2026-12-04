// Renders docs/banner/banner.html to docs/banner/social-preview.jpg (1280x640, GitHub social preview size).
// Needs site deps installed: npm --prefix site install && npx --prefix site playwright install chromium
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
const here = path.dirname(fileURLToPath(import.meta.url))
const { chromium } = createRequire(path.resolve(here, '../../site/package.json'))('playwright')
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1280, height: 640 } })
await page.goto(pathToFileURL(path.join(here, 'banner.html')).href)
await page.evaluate(() => document.fonts.ready)
await page.waitForTimeout(300)
await page.screenshot({ path: path.join(here, 'social-preview.jpg'), type: 'jpeg', quality: 90 })
await browser.close()
console.log('wrote', path.join(here, 'social-preview.jpg'))
