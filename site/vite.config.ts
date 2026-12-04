import { defineConfig, Plugin } from 'vite'
import react from '@vitejs/plugin-react'

/* VITE_PUBLIC=1 (hosted build): strip private content from the bundled data at build time, so it is not merely hidden
   by the UI but absent from the files you upload.
   - slides.json: quotes keep their text only when `private: false`; project names (quotes, planets, ranked, stat.project) removed
   - archive.json: emptied (the archive view is disabled in public builds)
   - explorer.json: raw supporting data and finding values dropped (they can contain names) */
const BAR = (t: string) => '█'.repeat(Math.max(4, Math.min(24, Math.ceil((t || '').length / 4))))
function publicData(): Plugin {
  return {
    name: 'wrapped-public-data',
    enforce: 'pre',
    transform(code, id) {
      const f = id.replace(/\\/g, '/').split('?')[0]
      if (!f.includes('/src/data/') || !f.endsWith('.json')) return null
      const d = JSON.parse(code)
      if (f.endsWith('/archive.json')) return { code: JSON.stringify({ quotes: [], stories: [] }), map: null }
      if (f.endsWith('/explorer.json') && Array.isArray(d)) {
        for (const x of d) { delete x.data; for (const fi of x.findings || []) delete fi.value }
        return { code: JSON.stringify(d), map: null }
      }
      if (f.endsWith('/slides.json')) {
        for (const s of d.slides || []) {
          for (const q of s.quotes || []) { if (q.private !== false) q.text = BAR(q.text); q.project = null }
          if (s.story) {
            for (const q of s.story.quotes || []) if (q.private !== false) q.text = BAR(q.text)
            s.story.project = null
          }
          const st = s.stat
          if (st && typeof st === 'object') {
            if (st.private_project !== false) st.project = null
            if (Array.isArray(st.planets)) st.planets.forEach((p: any, i: number) => { p.name = `#${i + 1}` })
            if (s.layout === 'ranked' && Array.isArray(st.items)) st.items.forEach((it: any, i: number) => { if (it.private !== false) { it.name = `#${i + 1}`; it.private = false } })
          }
        }
        return { code: JSON.stringify(d), map: null }
      }
      return null
    },
  }
}

export default defineConfig(({ mode }) => {
  const isPublic = process.env.VITE_PUBLIC === '1'
  return { plugins: [...(isPublic ? [publicData()] : []), react()], base: './', server: { port: 5178 }, define: {}, mode }
})
