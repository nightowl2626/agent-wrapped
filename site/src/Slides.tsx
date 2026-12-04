import React from 'react'
import { SlideT, Num, asset, fmt, agentName, useVisibleQuote, useProjectName, useProjectNamer, Quote, DATA, label, titleLines, fitVars, LOCALE } from './lib'
import { RadialClock, Calendar, MonthWaves, Orbit, TrendDuo, monthLetter } from './viz'

/* Every layout reads its copy from the slide (headline, support, stat.*, quotes, story) or from slides.json `meta`.
   Payload shapes are documented in LAYOUTS.md. Layouts must survive missing optional fields and very long/short values. */

type P = { s: SlideT; active: boolean }
const META = DATA.meta
const arr = <T,>(x: any): T[] => (Array.isArray(x) ? x : [])
const st = (s: SlideT) => (s.stat && typeof s.stat === 'object' ? s.stat : {}) as any
const CAT: Record<string, string> = {
  feature_development: 'building features', administration_productivity: 'admin & tooling', content_documentation: 'content & docs',
  testing_quality_assurance: 'testing & QA', debugging: 'debugging', other: 'misc', design_ui_ux: 'design & UI',
  infrastructure_deployment: 'deploys & infra', research_experimentation: 'research', learning_explanation: 'learning',
  architecture_planning: 'architecture & planning', refactoring_optimization: 'refactoring', product_business_strategy: 'product & strategy',
  data_analysis: 'data analysis',
}
const dateFmt = (d: string, o: Intl.DateTimeFormatOptions) => {
  const x = new Date(d + 'T12:00:00')
  return isNaN(x.getTime()) ? d : x.toLocaleDateString(LOCALE, o)
}

/* ---------- art: default asset per slot, overridable with slide.art = { slot: assetId } (null hides it) ---------- */
function artId(s: SlideT, slot: string, def: string): string | null {
  const o = s.art && slot in s.art ? s.art[slot] : def
  return o || null
}
function Art({ s, slot, def, className }: { s: SlideT; slot: string; def: string; className?: string }) {
  const id = artId(s, slot, def)
  if (!id) return null
  if (CROPS[id]) return <Pose id={id} n={0} className={className} />
  return <img src={asset(id)} className={`art ${className || ''}`} alt="" draggable={false} />
}
function Caret() { return <span className="caret" aria-hidden /> }
/* one figure cropped out of a three-pose character sheet (ranges measured from the default sheets' alpha channel) */
const CROPS: Record<string, [number, number][]> = {
  clo_sheet: [[0, 0.336], [0.339, 0.653], [0.655, 1]],
  dex_sheet: [[0, 0.29]],
}
function Pose({ id, n, className }: { id: string; n: number; className?: string }) {
  const ranges = CROPS[id]
  if (!ranges) return <img src={asset(id)} className={`art ${className || ''}`} alt="" draggable={false} />
  const [x0, x1] = ranges[n] || ranges[0]
  const w = x1 - x0
  return <span className={`pose ${className || ''}`} style={{ aspectRatio: `${w} / 1` }} aria-hidden>
    <img src={asset(id)} style={{ width: `${100 / w}%`, left: `${(-x0 / w) * 100}%` }} draggable={false} alt="" /></span>
}
function PoseSlot({ s, slot, def, n, className }: { s: SlideT; slot: string; def: string; n: number; className?: string }) {
  const id = artId(s, slot, def)
  if (!id) return null
  return <Pose id={id} n={CROPS[id] ? n : 0} className={className} />
}
function Sticker({ children, tone }: { children: React.ReactNode; tone?: string }) {
  if (!children) return null
  return <span className={`sticker ${tone || ''}`}>{children}</span>
}
function QuoteText({ q, big }: { q: Quote; big?: boolean }) {
  const { hidden, text } = useVisibleQuote(q)
  if (hidden) return <span className="redacted" aria-label="Quote hidden in public mode">{'█'.repeat(Math.max(4, Math.min(24, Math.ceil((q.text || '').length / 4))))}</span>
  return <q className={big ? 'q-big' : ''} style={big ? fitVars('x'.repeat(Math.min(60, Math.round(Math.sqrt((text || '').length) * 3)))) : undefined}>{text}</q>
}
function QuoteMeta({ q }: { q: Quote }) {
  const project = useProjectName(q.project)
  const parts = [q.when ? q.when.replace(' ', ' · ') : '', q.platform ? `${label(null, 'to', 'to')} ${agentName(q.platform)}` : ''].filter(Boolean).join(' — ')
  const proj = q.project && project !== useProjectName(null) ? `, ${project}` : ''
  if (!parts && !proj) return null
  return <span className="q-meta">{parts}{proj}</span>
}
/* headline with an optional {value} token rendered as an animated, highlighted number */
function Head({ s, active, className, text }: { s: SlideT; active: boolean; className?: string; text?: string }) {
  const h = text ?? s.headline ?? ''
  if (!h) return null
  const i = h.indexOf('{value}')
  if (i < 0) return <h2 className={`headline ${className || ''}`}>{h}</h2>
  return <h2 className={`headline ${className || ''}`}>{h.slice(0, i)}<span className="hl"><Num value={st(s).value} active={active} /></span>{h.slice(i + 7)}</h2>
}
/* support text; {project} is replaced by the privacy-aware project name from stat.project */
function Lede({ s, className, children }: { s: SlideT; className?: string; children?: React.ReactNode }) {
  const project = useProjectName(st(s).project)
  const t = (s.support || '').split('{project}').join(project)
  if (!t && !children) return null
  return <p className={`lede ${className || ''}`}>{t}{children}</p>
}
function Foot({ s }: { s: SlideT }) { return s.support ? <p className="foot">{s.support}</p> : null }
const Hero = ({ value, active, className, unit, suffix }: { value: any; active: boolean; className: string; unit?: React.ReactNode; suffix?: string }) =>
  <div className={`${className} fit`} style={fitVars(value, (suffix || '').length)}><Num value={value} active={active} />{suffix}{unit ? <small>{unit}</small> : null}</div>

/* ------------------------------------------------------------------ INTRO */
function Cover({ s }: P) {
  const t = st(s), lines = titleLines()
  return (
    <div className="L-cover">
      <Art s={s} slot="background" def="bg_iridescent_uv" className="bleed" />
      <div className="cover-type">
        <h1 className="mega" style={fitVars(lines.reduce((a, b) => (a.length > b.length ? a : b), ''))}>
          {lines.map((l, i) => <span key={i}>{l}{i === lines.length - 1 && <Caret />}</span>)}</h1>
        <Lede s={s} />
      </div>
      <PoseSlot s={s} slot="left" def="clo_sheet" n={2} className="cover-clo bob" />
      <PoseSlot s={s} slot="right" def="dex_sheet" n={0} className="cover-dex bob2" />
      {t.stamp_word && <div className="stamp" aria-hidden><span style={fitVars(t.stamp_word)}>{t.stamp_word}</span>{t.value != null && <small>×{fmt(t.value)}</small>}</div>}
    </div>
  )
}
function CounterWall({ s, active }: P) {
  const items = arr<any>(st(s).items).slice(0, 6)
  return (
    <div className="L-counterwall">
      <Head s={s} active={active} />
      <div className={`wall n${items.length}`}>
        {items.map((it, i) => (
          <div key={i} className={`wall-cell c${i}`}><b className="fit" style={fitVars(it.value)}><Num value={it.value} active={active} /></b><span>{it.label}</span></div>
        ))}
      </div>
      <Foot s={s} />
    </div>
  )
}
function Ratio({ s, active }: P) {
  const t = st(s)
  return (
    <div className="L-ratio">
      {t.a != null && <div className="ratio-side"><span className="mono big-mono">{fmt(t.a)}</span><small>{t.a_label}</small></div>}
      <div className="ratio-arrow" aria-hidden>→</div>
      {t.b != null && <div className="ratio-side right"><span className="mono big-mono">{fmt(t.b)}</span><small>{t.b_label}</small></div>}
      <Head s={s} active={active} />
      <Lede s={s} />
    </div>
  )
}

/* ------------------------------------------------------------------ RHYTHM */
function Moon({ s, active }: P) {
  return (
    <div className="L-moon">
      <Art s={s} slot="object" def="obj_moon" className="moon-art spin-slow" />
      <Hero value={st(s).value} active={active} className="moon-num" />
      <Head s={s} active={active} />
      <Lede s={s} />
    </div>
  )
}
function Clock({ s, active }: P) {
  const t = st(s)
  return (
    <div className="L-clock">
      <div className="clock-viz"><RadialClock hourly={arr<number>(t.hourly)} night={t.night} quiet={t.quiet} /></div>
      <div className="clock-type">
        <Head s={s} active={active} />
        <Lede s={s} />
        {t.label && t.value != null && <div className="zero"><b className="fit" style={fitVars(t.value)}><Num value={t.value} active={active} /></b><span>{t.label}</span></div>}
      </div>
      <Art s={s} slot="art" def="night_duo" className="clock-art" />
    </div>
  )
}
function VersusBars({ s, active }: P) {
  const t = st(s)
  const max = Math.max(1, +t.a || 0, +t.b || 0)
  return (
    <div className="L-versus">
      <Head s={s} active={active} />
      <div className="vbars">
        {(['a', 'b'] as const).map(k => (
          <div key={k} className={`vbar ${k}`}>
            <div className="vbar-fill" style={{ ['--h' as any]: (+t[k] || 0) / max }}><b className="fit" style={fitVars(t[k])}><Num value={t[k]} active={active} /></b></div>
            <span className="vbar-label">{t[k + '_icon'] && <i aria-hidden>{t[k + '_icon']} </i>}{t[k + '_label']}</span>
          </div>
        ))}
      </div>
      <Lede s={s} />
    </div>
  )
}
function CalendarL({ s, active }: P) {
  const t = st(s)
  return (
    <div className="L-calendar">
      <Hero value={t.value} active={active} className="cal-num" />
      <Head s={s} active={active} />
      <Calendar daily={arr(t.daily)} start={t.start} end={t.end} />
      <Lede s={s} />
    </div>
  )
}
function Spike({ s, active }: P) {
  const t = st(s)
  const runners = arr<any>(t.top).slice(1, 4)
  return (
    <div className="L-spike">
      <Hero value={t.value} active={active} className="spike-num" />
      <div className="spike-meta">
        <Head s={s} active={active} />
        <Lede s={s} />
        {runners.length > 0 && <ol className="runners">{runners.map((r: any, i: number) => {
          const [d, n] = Array.isArray(r) ? r : [r.date, r.n]
          return <li key={i}><span>{dateFmt(String(d), { day: 'numeric', month: 'short' })}</span><b>{fmt(n)}</b></li>
        })}</ol>}
      </div>
    </div>
  )
}
function SplitMood({ s, active }: P) {
  const t = st(s), unit = t.unit ?? '%'
  return (
    <div className="L-splitmood">
      <div className="half day">
        <Art s={s} slot="day" def="dex_calm" className="mood-art bob" />
        <div className="mood-num fit" style={fitVars(t.a, unit.length)}><Num value={t.a} active={active} />{unit}</div>
        <span className="mood-label">{t.a_label}</span>
      </div>
      <div className="half night">
        <Art s={s} slot="night" def="dex_chaos" className="mood-art shake" />
        <div className="mood-num fit" style={fitVars(t.b, unit.length)}><Num value={t.b} active={active} />{unit}</div>
        <span className="mood-label">{t.b_label}</span>
      </div>
      <div className="mood-type">
        <Head s={s} active={active} />
        <Lede s={s} />
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ COLLEAGUES */
function Colleagues({ s, active }: P) {
  const t = st(s), to = label(s, 'prompts_to', 'prompts to')
  return (
    <div className="L-colleagues">
      <Art s={s} slot="background" def="bg_peach_cobalt" className="bleed" />
      <div className="duo">
        <figure><PoseSlot s={s} slot="claude" def="clo_sheet" n={0} className="duo-art bob" /><figcaption><b className="fit" style={fitVars(t.claude)}><Num value={t.claude ?? 0} active={active} /></b> {to} <em>{agentName('claude_code')}</em></figcaption></figure>
        <figure><PoseSlot s={s} slot="codex" def="dex_sheet" n={0} className="duo-art bob2" /><figcaption><b className="fit" style={fitVars(t.codex)}><Num value={t.codex ?? 0} active={active} /></b> {to} <em>{agentName('codex')}</em></figcaption></figure>
      </div>
      <div className="coll-type"><Head s={s} active={active} /><Lede s={s} /></div>
      {arr(t.monthly).length > 0 && <div className="coll-viz"><MonthWaves monthly={arr(t.monthly)} /><div className="legend"><span className="lg codex">{agentName('codex')}</span><span className="lg claude">{agentName('claude_code')}</span></div></div>}
    </div>
  )
}
function JobSplit({ s, active }: P) {
  const t = st(s)
  const all = [...arr<[string, number]>(t.claude), ...arr<[string, number]>(t.codex)].map(r => +r[1] || 0)
  const max = Math.max(1, ...all)
  const col = (rows: [string, number][], who: 'claude' | 'codex') => rows.length ? (
    <div className={`jobs ${who}`}>
      <h3>{label(s, who + '_title', who === 'claude' ? 'Clo (Claude Code)' : 'Dex (Codex)')}</h3>
      {rows.slice(0, 6).map(([k, pct]) => <div key={k} className="job"><span>{CAT[k] || String(k).replace(/_/g, ' ')}</span><i style={{ ['--w' as any]: (+pct || 0) / max }} /><b>{fmt(pct)}%</b></div>)}
    </div>
  ) : null
  return <div className="L-jobsplit"><Head s={s} active={active} /><Lede s={s} /><div className="jobs-grid">{col(arr(t.claude), 'claude')}{col(arr(t.codex), 'codex')}</div></div>
}
function Relay({ s, active }: P) {
  const items = arr<any>(st(s).items).slice(0, 2)
  return (
    <div className="L-relay">
      <Head s={s} active={active} />
      <Art s={s} slot="art" def="relay" className="relay-art" />
      <div className="relay-stats">
        {items.map((it, i) => <div key={i}><b className="fit" style={fitVars(it.value)}><Num value={it.value} active={active} /></b><span>{it.label}</span></div>)}
      </div>
      <Lede s={s} />
    </div>
  )
}
function Breakup({ s, active }: P) {
  return (
    <div className="L-breakup">
      <Hero value={st(s).value} active={active} className="breakup-big" />
      <Art s={s} slot="art" def="breakup" className="breakup-art" />
      <Head s={s} active={active} />
      <Lede s={s} />
    </div>
  )
}
function QuoteStack({ s, active }: P) {
  return (
    <div className="L-quotestack">
      <Art s={s} slot="art" def="rescue" className="rescue-art bob" />
      <div className="qs-type">
        <Head s={s} active={active} />
        <Lede s={s} />
        <div className="qs-list">{arr<Quote>(s.quotes).slice(0, 3).map((q, i) => <blockquote key={i} className={`qcard r${i}`}><QuoteText q={q} /><QuoteMeta q={q} /></blockquote>)}</div>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ DRAMA */
function Bubbles({ s, active }: P) {
  const items = arr<{ word: string; n: number }>(st(s).items).slice(0, 9)
  const hero = items[0]
  return (
    <div className="L-bubbles">
      <Art s={s} slot="object" def="obj_bubbles" className="bubbles-art" />
      {hero && <div className="bubble-hero"><span style={fitVars(hero.word)}>{hero.word}</span><small>×{fmt(hero.n)}</small></div>}
      <div className="bubble-cloud">{items.slice(1).map((it, i) => <span key={it.word + i} className={`bub b${i}`}>{it.word}<small>×{fmt(it.n)}</small></span>)}</div>
      <div className="bub-type"><Head s={s} active={active} /><Lede s={s} /></div>
    </div>
  )
}
function Ledger({ s, active }: P) {
  const items = arr<{ word: string; n: number; highlight?: boolean }>(st(s).items).slice(0, 6)
  const max = Math.max(1, ...items.map(i => +i.n || 0))
  return (
    <div className="L-ledger">
      <Head s={s} active={active} />
      <div className="ledger">
        {items.map((it, i) => (
          <div key={it.word + i} className={`ledger-row ${it.highlight ? 'hi' : ''}`}>
            <span className="mono">{it.word}</span>
            <b style={{ fontSize: `calc(${Math.min(4 + 18 * ((+it.n || 0) / max), 110 / Math.max(2, String(fmt(it.n)).length))} * 1cqmin)` }}><Num value={it.n} active={active} /></b>
          </div>
        ))}
      </div>
      <Lede s={s} />
    </div>
  )
}
function SwearJar({ s, active }: P) {
  const t = st(s), w = String(t.top?.word || '')
  const censor = t.censor !== false
  return (
    <div className="L-swearjar">
      <Art s={s} slot="object" def="obj_swearjar" className="jar-art" />
      <div className="jar-type">
        <Head s={s} active={active} />
        {w && <div className="censor" style={fitVars('x'.repeat((censor ? Math.min(7, w.length) : w.length) + 3 + String(t.top?.n ?? '').length))}>
          {censor ? <><span className="mono">{w[0]}</span><span className="bleep">{'*'.repeat(Math.min(6, Math.max(1, w.length - 1)))}</span></> : <span className="mono">{w}</span>}
          {t.top?.n != null && <small>×{fmt(t.top.n)}</small>}</div>}
        <Lede s={s} />
      </div>
    </div>
  )
}
function Meters({ s, active }: P) {
  return (
    <div className="L-meters">
      <h2 className="headline">{s.headline}<Caret /></h2>
      <div className="meters">{arr<any>(st(s).items).slice(0, 4).map((it, i) => (
        <div key={i} className={`meter m${i}`}><svg viewBox="0 0 36 36" className="spinner" aria-hidden><circle cx="18" cy="18" r="15" /></svg>
          <b className="fit" style={fitVars(it.n)}><Num value={it.n} active={active} /></b><span>{it.label}</span></div>))}
      </div>
      <Lede s={s} />
    </div>
  )
}
function Glitch({ s }: P) {
  return (
    <div className="L-glitch">
      <Art s={s} slot="background" def="bg_punk" className="bleed" />
      <Art s={s} slot="art" def="dex_chaos" className="glitch-dex shake" />
      <h2 className="glitch-title" data-text={s.headline}>{s.headline}</h2>
      <div className="clips">{arr<Quote>(s.quotes).slice(0, 5).map((q, i) => <blockquote key={i} className={`clip k${i}`}><QuoteText q={q} /><QuoteMeta q={q} /></blockquote>)}</div>
      <Lede s={s} className="glitch-lede" />
    </div>
  )
}
function QuotePoster({ s }: P) {
  const q = arr<Quote>(s.quotes)[0]
  return (
    <div className="L-poster">
      <p className="poster-when">{s.headline}</p>
      <div className="poster-quote">{q && <QuoteText q={q} big />}</div>
      {q && <QuoteMeta q={q} />}
      <Lede s={s} />
    </div>
  )
}
function Story({ s, active }: P) {
  const story = s.story || {}
  return (
    <div className="L-story">
      <PoseSlot s={s} slot="art" def="clo_sheet" n={1} className="story-art bob" />
      <div className="story-type">
        <Head s={s} active={active} />
        <ol className="beats">{arr<any>(story.beats).slice(0, 4).map((b, i) => <li key={i}><span className="mono">{String(b.time || '').slice(11, 16) || '·'}</span>{b.event}</li>)}</ol>
        <div className="story-quotes">{arr<any>(story.quotes).slice(0, 2).map((q, i) => <blockquote key={i}><QuoteText q={{ text: q.text, platform: story.platform, quote_id: q.quote_id || q.id || `story:${s.id}:${i}`, private: q.private ?? true }} /></blockquote>)}</div>
        {story.outcome && <p className="foot">{label(s, 'outcome', 'Outcome:')} {story.outcome}</p>}
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ MULTIVERSE */
function Planets({ s, active }: P) {
  const t = st(s), nameOf = useProjectNamer()
  return (
    <div className="L-planets">
      <Art s={s} slot="object" def="obj_planets" className="planets-art" />
      <div className="planets-viz"><Orbit planets={arr(t.planets)} nameOf={(n, i) => { const x = nameOf(n); return x === nameOf(null) ? `#${i + 1}` : x }} /></div>
      <div className="planets-type"><Head s={s} active={active} /><Lede s={s} /></div>
    </div>
  )
}
function Ranked({ s, active }: P) {
  const items = arr<any>(st(s).items).slice(0, 6)
  return (
    <div className="L-ranked">
      <Head s={s} active={active} />
      <ol className={`rank n${items.length}`}>{items.map((it, i) => <RankRow key={(it.name || '') + i} it={it} i={i} />)}</ol>
      <Foot s={s} />
    </div>
  )
}
function RankRow({ it, i }: { it: any; i: number }) {
  const name = useProjectName(it.name, it.private !== false)
  const hidden = name === useProjectName(null)
  const v = it.value ?? it.prompts
  const detail = it.detail ?? [it.hours != null ? `~${fmt(it.hours)} h` : '', it.days != null ? `${fmt(it.days)} days` : '',
    it.platforms ? String(it.platforms).split('+').map(agentName).join(' + ') : ''].filter(Boolean).join(' · ')
  return <li><span className="rank-n">{i + 1}</span><span className="rank-name">{hidden ? `#${i + 1}` : name}</span>
    <span className="rank-stats">{v != null && <><b>{fmt(v)}</b> {it.unit ?? label(null, 'prompts', 'prompts')}</>}{detail ? ` · ${detail}` : ''}</span></li>
}
function Graveyard({ s, active }: P) {
  const t = st(s)
  const npm = (t.new_per_month && typeof t.new_per_month === 'object' ? t.new_per_month : {}) as Record<string, number>
  const entries = Object.entries(npm).sort(([a], [b]) => (a < b ? -1 : 1)).slice(-12)
  const max = Math.max(1, ...entries.map(([, n]) => +n || 0))
  const hot = t.hot ?? (entries.length ? entries.reduce((a, b) => ((+b[1] || 0) > (+a[1] || 0) ? b : a))[0] : '')
  return (
    <div className="L-graveyard">
      <Art s={s} slot="object" def="obj_tombstones" className="tomb-art" />
      <Hero value={t.value} active={active} className="grave-num" />
      <Head s={s} active={active} />
      <Lede s={s} />
      {entries.length > 0 && <div className="fever" style={{ gridTemplateColumns: `repeat(${entries.length}, 1fr)` }}>{entries.map(([m, n]) => <div key={m} className={m === hot ? 'hot' : ''} style={{ ['--h' as any]: (+n || 0) / max }}><i /><span>{monthLetter(m)}</span></div>)}</div>}
    </div>
  )
}
function Resurrection({ s, active }: P) {
  const t = st(s)
  return (
    <div className="L-resurrect">
      <Hero value={t.value} active={active} className="res-num" unit={t.unit ?? label(s, 'days', 'days')} />
      <Head s={s} active={active} />
      <Lede s={s} />
      <Sticker>{t.sticker}</Sticker>
    </div>
  )
}
function Maze({ s, active }: P) {
  const t = st(s), unit = t.unit ?? '%'
  return (
    <div className="L-maze">
      <Art s={s} slot="object" def="obj_maze" className="maze-art" />
      <Hero value={t.value} active={active} className="maze-num" suffix={unit} />
      <Head s={s} active={active} />
      <Lede s={s} />
    </div>
  )
}
function Terminal({ s, active }: P) {
  const t = st(s)
  return (
    <div className="L-terminal">
      <div className="term">
        <div className="term-bar"><i /><i /><i /></div>
        <p className="mono prompt-line">$ {t.command ?? s.headline}<Caret /></p>
        <div className="term-count"><b className="num fit" style={fitVars(t.value)}><Num value={t.value} active={active} /></b><span>{t.unit ?? label(s, 'times', 'times')}</span></div>
        <ul className="mono term-others">{arr<any>(t.others).slice(0, 5).map((o, i) => <li key={i}><span>$ {o.cmd}</span><b>×{fmt(o.n)}</b></li>)}</ul>
      </div>
      {t.command && <Head s={s} active={active} className="term-head" />}
      <Lede s={s} />
    </div>
  )
}
function Marathon({ s, active }: P) {
  const t = st(s), q = arr<Quote>(s.quotes)[0]
  return (
    <div className="L-marathon">
      <Hero value={t.value} active={active} className="mar-num" unit={t.unit ?? 'h'} />
      <Head s={s} active={active} />
      {q && <p className="mar-first mono"><QuoteText q={q} /></p>}
      <Lede s={s} />
      <Sticker>{t.sticker}</Sticker>
    </div>
  )
}

/* ------------------------------------------------------------------ EVOLUTION */
function Shrink({ s, active }: P) {
  const t = st(s)
  const ser = arr<{ q: string; chars: number }>(t.series).slice(0, 8)
  const max = Math.max(1, ...ser.map(x => +x.chars || 0))
  return (
    <div className="L-shrink">
      <Art s={s} slot="background" def="bg_acid" className="bleed dim" />
      <Head s={s} active={active} />
      <div className="shrink-rows">{ser.map((x, i) => (
        <div key={x.q + i} className="shrink-row"><span className="mono q">{x.q}</span>
          <span className="shrink-bar" style={{ ['--w' as any]: (+x.chars || 0) / max }} aria-hidden><i>{'▌'.repeat(Math.max(1, Math.round((+x.chars || 0) / max * 40)))}</i></span>
          <b>{fmt(Math.round(+x.chars || 0))} {t.unit ?? label(s, 'chars', 'chars')}</b></div>))}
      </div>
      <Lede s={s} />
    </div>
  )
}
function TrendDuoL({ s, active }: P) {
  const t = st(s)
  return (
    <div className="L-trend">
      <Head s={s} active={active} />
      <TrendDuo a={arr(t.a ?? t.autonomy)} b={arr(t.b ?? t.verify)} />
      <div className="legend">{t.a_label && <span className="lg a">{t.a_label}</span>}{t.b_label && <span className="lg b">{t.b_label}</span>}</div>
      <Lede s={s} />
    </div>
  )
}
function PiePlan({ s, active }: P) {
  const pct = Math.max(0, Math.min(100, +st(s).value || 0))
  return (
    <div className="L-pie">
      <div className="pie" style={{ ['--p' as any]: pct }}><span><Num value={st(s).value} active={active} />%</span></div>
      <div><Head s={s} active={active} /><Lede s={s} /></div>
    </div>
  )
}

/* ------------------------------------------------------------------ FINALE */
function Awards({ s, active }: P) {
  const items = arr<any>(st(s).items).slice(0, 6)
  return (
    <div className="L-awards">
      <Art s={s} slot="art" def="trophy_duo" className="awards-art bob" />
      <Head s={s} active={active} />
      <div className={`award-grid n${items.length}`}>{items.map((a, i) => <div key={i} className={`award a${i}`}><span>{a.award}</span><b>{a.winner}</b></div>)}</div>
      <Foot s={s} />
    </div>
  )
}
function TradingCard({ s }: P) {
  const t = st(s)
  const rarity = t.rarity ?? [label(s, 'rarity', 'Ultra rare'), META.year].filter(Boolean).join(' · ')
  return (
    <div className="L-card">
      <div className="tcard">
        <div className="tcard-holo" />
        <span className="tcard-rarity">{rarity}</span>
        <Art s={s} slot="emblem" def="card_owl" className="tcard-art" />
        <h2 className="tcard-name">{s.headline || META.archetype}</h2>
        {s.support && <p className="tcard-flavor">{s.support}</p>}
        <dl className="tcard-stats">{arr<any>(t.traits).slice(0, 4).map((x, i) => <div key={i}><dt>{x.label}</dt><dd>{x.value}</dd></div>)}</dl>
      </div>
    </div>
  )
}
function Summary({ s }: P) {
  const lines = titleLines()
  const items = arr<any>(st(s).items).slice(0, 6)
  return (
    <div className="L-summary">
      <Art s={s} slot="background" def="bg_iridescent_uv" className="bleed" />
      <div className="sum-card">
        <h2 className="sum-title" style={fitVars(lines.reduce((a, b) => (a.length > b.length ? a : b), ''))}>{lines.map((l, i) => <React.Fragment key={i}>{i > 0 && <br />}{l}</React.Fragment>)}<Caret /></h2>
        <span className="sum-year">{META.title || s.headline}</span>
        <div className="sum-grid">{items.map((it, i) => <div key={i}><b className="fit" style={fitVars(it.value)}>{fmt(it.value)}</b><span>{it.label}</span></div>)}</div>
        <Art s={s} slot="emblem" def="card_owl" className="sum-owl" />
        {(st(s).archetype ?? META.archetype) && <span className="sum-arch">{st(s).archetype ?? META.archetype}</span>}
      </div>
    </div>
  )
}
function Outro({ s }: P) {
  return (
    <div className="L-outro">
      <Art s={s} slot="art" def="night_duo" className="outro-art" />
      <h2 className="mega small">{s.headline}</h2>
      <Lede s={s} />
    </div>
  )
}

export const LAYOUTS: Record<string, (p: P) => JSX.Element> = {
  cover: Cover, 'counter-wall': CounterWall, ratio: Ratio, moon: Moon, clock: Clock, 'versus-bars': VersusBars, calendar: CalendarL,
  spike: Spike, 'split-mood': SplitMood, colleagues: Colleagues, 'job-split': JobSplit, relay: Relay, breakup: Breakup,
  'quote-stack': QuoteStack, bubbles: Bubbles, ledger: Ledger, 'swear-jar': SwearJar, meters: Meters, 'glitch-collage': Glitch,
  'quote-poster': QuotePoster, story: Story, planets: Planets, ranked: Ranked, graveyard: Graveyard, resurrection: Resurrection,
  maze: Maze, terminal: Terminal, marathon: Marathon, 'shrinking-type': Shrink, 'trend-duo': TrendDuoL, 'pie-plan': PiePlan,
  awards: Awards, 'trading-card': TradingCard, summary: Summary, outro: Outro,
}

class Boundary extends React.Component<{ children: React.ReactNode; s: SlideT }, { err: boolean }> {
  state = { err: false }
  static getDerivedStateFromError() { return { err: true } }
  render() { return this.state.err ? <div className="L-fallback"><h2 className="headline">{this.props.s.headline}</h2></div> : this.props.children }
}

export function SlideView({ s, active, exporting }: { s: SlideT; active: boolean; exporting?: boolean }) {
  const L = LAYOUTS[s.layout]
  const cls = ['slide', `pal-${s.palette}`, s.gradient ? `grad-${s.gradient}` : '', s.typography ? `type-${s.typography}` : '', `lay-${s.layout}`,
    active ? 'is-active' : '', exporting ? 'static' : ''].filter(Boolean).join(' ')
  return (
    <section className={cls} aria-label={s.headline}>
      <Boundary s={s}>{L ? <L s={s} active={active} /> : <div className="L-fallback"><h2 className="headline">{s.headline}</h2>{s.support && <p className="lede">{s.support}</p>}</div>}</Boundary>
      <div className="grain" aria-hidden />
    </section>
  )
}
