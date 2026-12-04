// Makes sure src/data/{slides,explorer,archive}.json exist before dev/build.
// Missing files are copied from demo-data/ (clearly fictional sample content). Existing files are never overwritten,
// so your real data stays put. `node tools/ensure-data.mjs --demo` forces the demo data back in (overwrites).
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
const site = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const dataDir = path.join(site, 'src', 'data'), demoDir = path.join(site, 'demo-data')
const force = process.argv.includes('--demo')
fs.mkdirSync(dataDir, { recursive: true })
const copied = []
for (const f of ['slides.json', 'explorer.json', 'archive.json']) {
  const dst = path.join(dataDir, f)
  if (force || !fs.existsSync(dst)) { fs.copyFileSync(path.join(demoDir, f), dst); copied.push(f) }
}
let demo = false
try { demo = !!JSON.parse(fs.readFileSync(path.join(dataDir, 'slides.json'), 'utf8')).meta?.demo } catch { /* validated elsewhere */ }
if (copied.length) console.log(`ensure-data: copied demo ${copied.join(', ')} into src/data/`)
console.log(demo ? 'ensure-data: site is using DEMO data (fictional). Build your own slides.json to replace it.' : 'ensure-data: using your data in src/data/')
