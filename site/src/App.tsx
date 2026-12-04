import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { toPng } from 'html-to-image'
import { DATA, PrivacyProvider, usePrivacy, useReducedMotion, StaticCtx, agentName, SlideT, slug, LOCALE } from './lib'
import { SlideView } from './Slides'
import explorerData from './data/explorer.json'
import archiveData from './data/archive.json'

const SLIDES = DATA.slides
const META = DATA.meta
const explorer: any[] = Array.isArray(explorerData) ? (explorerData as any[]) : []
const archive: { quotes: any[]; stories: any[] } = { quotes: (archiveData as any)?.quotes || [], stories: (archiveData as any)?.stories || [] }
if (typeof document !== 'undefined') document.title = [META.campaign, META.title].filter(Boolean).join(' — ')
const PUBLIC_BUILD = (import.meta as any).env?.VITE_PUBLIC === '1' // hosted build: quotes/projects hidden unless approved, no archive
const FORMATS = [{ id: 'story', w: 1080, h: 1920, label: 'Story 1080×1920' }, { id: 'portrait', w: 1080, h: 1350, label: 'Portrait 1080×1350' },
  { id: 'square', w: 1080, h: 1080, label: 'Square 1080×1080' }]

function useHashRoute() {
  const [h, setH] = useState(location.hash || '#/')
  useEffect(() => { const f = () => setH(location.hash || '#/'); addEventListener('hashchange', f); return () => removeEventListener('hashchange', f) }, [])
  return h
}

export default function App() {
  const route = useHashRoute()
  return (
    <PrivacyProvider forcePublic={PUBLIC_BUILD || undefined}>
      <nav className="topnav" aria-label="Views">
        <a href="#/" aria-current={route.startsWith('#/') && !route.startsWith('#/explore') && !route.startsWith('#/archive') ? 'page' : undefined}>Story</a>
        <a href="#/explore" aria-current={route.startsWith('#/explore') ? 'page' : undefined}>Explore<span className="long"> all {explorer.length} findings</span></a>
        {!PUBLIC_BUILD && <a href="#/archive" aria-current={route.startsWith('#/archive') ? 'page' : undefined}>Quotes &amp; stories</a>}
        {META.demo && <span className="demo-badge" role="note" title="This site is showing the fictional sample data shipped with the kit. Build your own slides.json to replace it.">Demo data</span>}
      </nav>
      {route.startsWith('#/render/') ? <RenderCard route={route} /> : route.startsWith('#/explore') ? <Explorer /> : route.startsWith('#/archive') && !PUBLIC_BUILD ? <Archive /> : <Player initial={parseInt(route.split('/')[2] || '0') || 0} />}
    </PrivacyProvider>
  )
}

/* static card render (QA + print): #/render/<index>/<w>x<h>[/public] */
function RenderCard({ route }: { route: string }) {
  const [, , idx, size, pub] = route.split('/')
  const [w, h] = (size || '1080x1920').split('x').map(Number)
  const s = SLIDES[Math.min(SLIDES.length - 1, parseInt(idx) || 0)]
  return (
    <div style={{ width: w, height: h }} className="render-host">
      <PrivacyProvider forcePublic={pub === 'public'}><StaticCtx.Provider value={true}><SlideView s={s} active exporting /></StaticCtx.Provider></PrivacyProvider>
    </div>
  )
}

/* ------------------------------------------------------------------ STORY PLAYER */
function Player({ initial }: { initial: number }) {
  const [i, setI] = useState(Math.min(Math.max(initial, 0), SLIDES.length - 1))
  const [playing, setPlaying] = useState(false)
  const [panel, setPanel] = useState<null | 'method' | 'export' | 'chapters'>(null)
  const [t, setT] = useState(0)
  const reduced = useReducedMotion()
  const s = SLIDES[i]
  const go = useCallback((d: number) => { setI(x => Math.min(SLIDES.length - 1, Math.max(0, x + d))); setT(0) }, [])
  useEffect(() => { history.replaceState(null, '', `#/s/${i}`) }, [i])
  useEffect(() => {
    const f = () => { const m = location.hash.match(/^#\/s\/(\d+)/); if (m) { setI(Math.min(SLIDES.length - 1, +m[1])); setT(0) } }
    addEventListener('hashchange', f); return () => removeEventListener('hashchange', f)
  }, [])
  useEffect(() => {
    if (!playing || panel) return
    const t0 = performance.now() - t * s.duration * 1000
    let raf = 0
    const tick = (now: number) => {
      const p = (now - t0) / (s.duration * 1000)
      if (p >= 1) { if (i < SLIDES.length - 1) go(1); else setPlaying(false); return }
      setT(p); raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick); return () => cancelAnimationFrame(raf)
  }, [playing, i, panel])
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input,textarea,select')) return
      if (e.key === 'ArrowRight' || e.key === 'PageDown') go(1)
      else if (e.key === 'ArrowLeft' || e.key === 'PageUp') go(-1)
      else if (e.key === ' ') { e.preventDefault(); setPlaying(p => !p) }
      else if (e.key === 'Home') { setI(0); setT(0) }
      else if (e.key === 'Escape') setPanel(null)
    }
    addEventListener('keydown', k); return () => removeEventListener('keydown', k)
  }, [go])
  const touch = useRef<{ x: number; y: number } | null>(null)
  const chapters = DATA.chapters
  const chapterOf = (idx: number) => SLIDES[idx].chapter
  return (
    <main className="player" data-pal={s.palette} onTouchStart={e => (touch.current = { x: e.touches[0].clientX, y: e.touches[0].clientY })}
      onTouchEnd={e => {
        const st = touch.current; if (!st) return
        const dx = e.changedTouches[0].clientX - st.x, dy = e.changedTouches[0].clientY - st.y
        if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) go(dx < 0 ? 1 : -1)
        touch.current = null
      }}>
      <div className="progress" role="progressbar" aria-valuemin={1} aria-valuemax={SLIDES.length} aria-valuenow={i + 1} aria-label="Story progress">
        {SLIDES.map((x, k) => (
          <span key={x.id} className={`seg ${chapterOf(k) !== (k > 0 ? chapterOf(k - 1) : '') ? 'chapter-start' : ''}`}>
            <i style={{ transform: `scaleX(${k < i ? 1 : k === i ? (playing ? t : 0.04) : 0})` }} />
          </span>
        ))}
      </div>
      <div className="stage" key={s.id}>
        <SlideView s={s} active />
        <button className="tap prev" aria-label="Previous slide" onClick={() => go(-1)} />
        <button className="tap next" aria-label="Next slide" onClick={() => go(1)} />
      </div>
      <div className="controls">
        <button onClick={() => go(-1)} disabled={i === 0} aria-label="Previous">‹</button>
        <button onClick={() => setPlaying(p => !p)} aria-label={playing ? 'Pause autoplay' : 'Start autoplay'}>{playing ? 'Pause' : reduced ? 'Autoplay' : 'Play'}</button>
        <button onClick={() => go(1)} disabled={i === SLIDES.length - 1} aria-label="Next">›</button>
        <button onClick={() => { setI(0); setT(0) }} aria-label="Replay from the start">Replay</button>
        <button onClick={() => setPanel('chapters')}>{chapters.find(c => c.id === s.chapter)?.title}</button>
        {(s.sources.length > 0 || s.caveat) && <button onClick={() => setPanel('method')}>How we counted</button>}
        <button onClick={() => setPanel('export')}>Export card</button>
        <span className="counter">{i + 1} / {SLIDES.length}</span>
      </div>
      {panel && <Panel onClose={() => setPanel(null)} title={panel === 'method' ? 'How we counted' : panel === 'export' ? 'Export this card' : 'Chapters'}>
        {panel === 'method' && <Method s={s} />}
        {panel === 'export' && <Exporter s={s} />}
        {panel === 'chapters' && <ol className="chapters">{chapters.map(c => {
          const first = SLIDES.findIndex(x => x.chapter === c.id)
          return <li key={c.id}><button onClick={() => { setI(first); setT(0); setPanel(null) }}>{c.title}<span>{SLIDES.filter(x => x.chapter === c.id).length} slides</span></button></li>
        })}</ol>}
      </Panel>}
    </main>
  )
}

function Panel({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { ref.current?.focus() }, [])
  return (
    <div className="panel-backdrop" onClick={onClose}>
      <div className="panel" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1} ref={ref} onClick={e => e.stopPropagation()}>
        <header><h2>{title}</h2><button onClick={onClose} aria-label="Close">Close</button></header>
        {children}
      </div>
    </div>
  )
}

function Method({ s }: { s: SlideT }) {
  const kinds: Record<string, string> = { measured: 'Measured count', estimate: 'Estimate (heuristic)', semantic: 'Semantic label (AI-judged)', editorial: 'Editorial' }
  return (
    <div className="method">
      {s.caveat && <p className="caveat">{s.caveat}</p>}
      {s.sources.map((x, k) => (
        <div key={k} className="src">
          <h3>{kinds[x.kind] || x.kind}</h3>
          <p>{x.method}</p>
          {x.n != null && <p className="muted">Sample: {Number(x.n).toLocaleString(LOCALE)}</p>}
          {x.limitations && <p className="muted">Limits: {x.limitations}</p>}
          <code>{x.finding}</code>
        </div>
      ))}
      {(META.methodology_note || META.timezone) && <p className="muted">{[META.methodology_note, META.timezone ? `Times are local (${META.timezone}).` : ''].filter(Boolean).join(' ')}</p>}
    </div>
  )
}

/* ------------------------------------------------------------------ PNG EXPORT */
function Exporter({ s }: { s: SlideT }) {
  const { approved } = usePrivacy()
  const [fmt, setFmt] = useState(FORMATS[0].id)
  const [publicOnly, setPublicOnly] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const exportPng = async (slide: SlideT, f = FORMATS.find(x => x.id === fmt)!) => {
    setBusy(true); setErr('')
    const host = document.createElement('div')
    host.className = 'export-host'
    host.style.cssText = `position:fixed;left:-99999px;top:0;width:${f.w}px;height:${f.h}px;`
    document.body.appendChild(host)
    const root = createRoot(host)
    root.render(<PrivacyProvider forcePublic={publicOnly}><StaticCtx.Provider value={true}><SlideView s={slide} active exporting /></StaticCtx.Provider></PrivacyProvider>)
    try {
      await new Promise(r => setTimeout(r, 600))
      await Promise.all([...host.querySelectorAll('img')].map(im => (im as HTMLImageElement).decode().catch(() => {})))
      const url = await toPng(host.firstElementChild as HTMLElement, { width: f.w, height: f.h, pixelRatio: 1, cacheBust: true })
      const a = document.createElement('a'); a.href = url; a.download = `${META.export_prefix || slug(META.campaign)}-${slide.id}-${f.id}.png`; a.click()
    } catch (e: any) { setErr('Export failed: ' + (e?.message || e)) }
    root.unmount(); host.remove(); setBusy(false)
  }
  const hasPrivate = (s.quotes?.length || 0) > 0 || !!s.story || s.layout === 'ranked' || s.layout === 'planets' || !!s.stat?.project
  const summary = SLIDES.find(x => x.layout === 'summary')
  return (
    <div className="exporter">
      <fieldset><legend>Format</legend>{FORMATS.map(f => <label key={f.id}><input type="radio" name="fmt" checked={fmt === f.id} onChange={() => setFmt(f.id)} />{f.label}</label>)}</fieldset>
      <label className="check"><input type="checkbox" checked={publicOnly} onChange={e => setPublicOnly(e.target.checked)} />Public card: hide quotes and project names unless approved in the archive</label>
      {hasPrivate && publicOnly && <p className="muted">This slide has private content. {approved.size} item(s) approved so far — approve quotes or projects in “Quotes &amp; stories”.</p>}
      {s.shareable === false && <p className="muted">This slide is marked personal: consider keeping it private.</p>}
      <div className="row">
        <button className="primary" disabled={busy} onClick={() => exportPng(s)}>{busy ? 'Rendering…' : 'Download PNG'}</button>
        {summary && <button disabled={busy} onClick={() => exportPng(summary)}>Download summary card</button>}
      </div>
      {err && <p className="error">{err}</p>}
    </div>
  )
}

/* ------------------------------------------------------------------ EXPLORER */
type Ex = any
function Explorer() {
  const cats = useMemo(() => [...new Set(explorer.map(x => String(x.category || 'other')))].sort(), [])
  const [cat, setCat] = useState('all'); const [kind, setKind] = useState('all'); const [qtext, setQ] = useState(''); const [open, setOpen] = useState<string | null>(null)
  const rows = explorer.filter(x => (cat === 'all' || x.category === cat) && (kind === 'all' || x.kind === kind) &&
    (!qtext || `${x.title} ${x.headline} ${x.narrative}`.toLowerCase().includes(qtext.toLowerCase())))
  return (
    <main className="explorer">
      <header className="ex-head">
        <h1>Every finding, with its receipts.</h1>
        <p>All {explorer.length} candidate insights from the analysis, ranked by their score. Open one to see the method, sample size and limits behind it.</p>
        <div className="filters">
          <select value={cat} onChange={e => setCat(e.target.value)} aria-label="Category"><option value="all">All categories</option>{cats.map(c => <option key={c}>{c}</option>)}</select>
          <select value={kind} onChange={e => setKind(e.target.value)} aria-label="Kind of result">
            <option value="all">All kinds</option><option value="measured">Measured</option><option value="estimate">Estimate</option><option value="semantic">Semantic</option><option value="editorial">Editorial</option></select>
          <input type="search" placeholder="Search findings" value={qtext} onChange={e => setQ(e.target.value)} aria-label="Search findings" />
          <span>{rows.length} shown</span>
        </div>
      </header>
      <ol className="ex-list">{rows.map((x: Ex) => (
        <li key={x.id} className={`ex-item k-${x.kind}`}>
          <button onClick={() => setOpen(open === x.id ? null : x.id)} aria-expanded={open === x.id}>
            <span className="ex-rank">#{x.rank}</span><span className="ex-title">{x.title}</span><span className="ex-head-stat">{x.headline}</span>
            <span className={`ex-kind`}>{x.kind}</span>
          </button>
          {open === x.id && <div className="ex-detail">
            <p>{x.narrative}</p>
            <p className="muted">Confidence {x.confidence} · suggested visual: {x.visualization} · category {x.category}</p>
            {(x.findings || []).map((f: any) => <div key={f.id} className="src"><h3>{f.id} <small>({f.kind})</small></h3><p>{f.method}</p>{f.n != null && <p className="muted">Sample: {Number(f.n).toLocaleString(LOCALE)}</p>}
              {f.limitations && <p className="muted">Limits: {f.limitations}</p>}<pre>{f.value}</pre></div>)}
            <details><summary>Supporting data</summary><pre>{x.data}</pre></details>
          </div>}
        </li>))}
      </ol>
    </main>
  )
}

/* ------------------------------------------------------------------ ARCHIVE */
function Archive() {
  const { approved, toggle } = usePrivacy()
  const [tab, setTab] = useState<'quotes' | 'stories'>('quotes')
  const [tag, setTag] = useState('all')
  const tags = [...new Set(archive.quotes.map(q => q.tag || 'other'))]
  return (
    <main className="archive">
      <header className="ex-head">
        <h1>Quotes &amp; stories.</h1>
        <p>Verbatim lines you wrote and the stories reconstructed from your sessions. Everything here is private by default; approve an item to allow it on exported public cards.</p>
        <div className="filters">
          <button className={tab === 'quotes' ? 'on' : ''} onClick={() => setTab('quotes')}>{archive.quotes.length} quotes</button>
          <button className={tab === 'stories' ? 'on' : ''} onClick={() => setTab('stories')}>{archive.stories.length} stories</button>
          {tab === 'quotes' && <select value={tag} onChange={e => setTag(e.target.value)} aria-label="Quote type"><option value="all">All types</option>{tags.map(t => <option key={t}>{t}</option>)}</select>}
        </div>
      </header>
      {tab === 'quotes' ? (
        <div className="q-grid">{archive.quotes.filter(q => tag === 'all' || (q.tag || 'other') === tag).map(q => (
          <article key={q.id} className={`q-card t-${q.tag || 'other'}`}>
            <q>{q.text}</q>
            <p className="q-meta">{[q.when, agentName(q.platform), q.environment, q.project || 'no project'].filter(Boolean).join(' · ')}</p>
            <p className="muted">{q.why}</p>
            <label className="check"><input type="checkbox" checked={approved.has(q.id)} onChange={() => toggle(q.id)} />Allow on public cards</label>
          </article>))}
        </div>
      ) : (
        <div className="s-list">{archive.stories.map(st => (
          <details key={st.id} className="s-card">
            <summary><b>{st.title}</b><span>{[String(st.kind || '').replace(/_/g, ' '), (st.platforms || []).map(agentName).join(' + '), st.time_span].filter(Boolean).join(' · ')}</span></summary>
            <p>{st.summary}</p>
            <ol className="beats">{(st.beats || []).map((b: any, k: number) => <li key={k}><span className="mono">{(b.time || '').slice(0, 16)}</span> {b.event}</li>)}</ol>
            {(st.quotes || []).map((q: any, k: number) => <blockquote key={k}><q>{q.text}</q><small>{q.why}</small></blockquote>)}
            <p className="muted">What the evidence shows: {st.outcome || 'unknown'}</p>
          </details>))}
        </div>
      )}
    </main>
  )
}
