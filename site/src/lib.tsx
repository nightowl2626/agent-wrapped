import React, { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import slidesData from './data/slides.json'

export type Quote = { text: string; when?: string; platform?: string; project?: string | null; quote_id: string; private?: boolean; excerpt?: boolean }
export type Source = { finding: string; method: string; kind: string; n?: number | null; limitations?: string | null }
export type SlideT = {
  id: string; chapter: string; purpose?: string; layout: string; palette: string; gradient?: string | null; typography?: string | null
  headline: string; support?: string; stat?: any; sources: Source[]; assets?: string[]; art?: Record<string, string>; viz?: any
  motion?: string; caveat?: string | null; shareable?: boolean; duration?: number; mobile?: string; quotes?: Quote[]; story?: any
}
export type Meta = {
  campaign: string; title?: string; year?: number | string; timezone?: string; demo?: boolean; archetype?: string
  title_lines?: string[]; methodology_note?: string; export_prefix?: string; locale?: string; labels?: Record<string, string>
}
type Data = { meta?: Meta; campaign?: string; chapters: { id: string; title: string }[]; slides: SlideT[] }
const RAW = slidesData as unknown as Data
const META: Meta = { ...(RAW.meta || { campaign: RAW.campaign || 'Agent Wrapped' }) }
if (!META.campaign) META.campaign = RAW.campaign || 'Agent Wrapped'
export const DATA = { meta: META, chapters: RAW.chapters || [], slides: (RAW.slides || []).map(s => ({ ...s, sources: s.sources || [], duration: s.duration || 7 })) }

export const LOCALE = META.locale || 'en-US'
export const asset = (id: string) => `./assets/gen/${id}.png`
export const fmt = (n: any) => {
  if (typeof n !== 'number' || !isFinite(n)) return n == null ? '' : String(n)
  return Number.isInteger(n) ? n.toLocaleString(LOCALE) : n.toLocaleString(LOCALE, { maximumFractionDigits: 1 })
}
export const AGENTS: Record<string, string> = { claude_code: 'Claude Code', codex: 'Codex' }
export const agentName = (p?: string) => (p ? AGENTS[p] || p : '')
/** UI microcopy: slide-level stat.labels, then meta.labels, then the generic English default */
export const label = (s: SlideT | null, key: string, fallback: string) => s?.stat?.labels?.[key] ?? META.labels?.[key] ?? fallback
/** campaign title split into display lines ("Yes, continue" -> ["Yes,", "continue"]) unless meta.title_lines is set */
export function titleLines(): string[] {
  if (META.title_lines?.length) return META.title_lines
  const c = META.campaign.trim()
  const comma = c.indexOf(', ')
  if (comma > 0) return [c.slice(0, comma + 1), c.slice(comma + 2)]
  const sp = c.lastIndexOf(' ')
  return sp > 0 && c.length > 12 ? [c.slice(0, sp), c.slice(sp + 1)] : [c]
}
export const slug = (t: string) => t.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'wrapped'
/** CSS custom property with the rendered character count, so hero numbers can shrink to fit long values */
export const fitVars = (v: any, extra = 0): React.CSSProperties => ({ ['--chars' as any]: Math.max(1, String(fmt(v)).length + extra) })

/* ---------- privacy: quotes / private project names need explicit approval for public exports ---------- */
type Privacy = { publicMode: boolean; setPublicMode: (b: boolean) => void; approved: Set<string>; toggle: (id: string) => void }
const PrivacyCtx = createContext<Privacy>({ publicMode: false, setPublicMode: () => {}, approved: new Set(), toggle: () => {} })
const STORE = 'wrapped-approved'
function readApproved(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(STORE) || '[]')) } catch { return new Set() }
}
export function PrivacyProvider({ children, forcePublic }: { children: React.ReactNode; forcePublic?: boolean }) {
  const [publicMode, setPublicMode] = useState(false)
  const [approved, setApproved] = useState<Set<string>>(readApproved)
  const toggle = (id: string) => setApproved(prev => {
    const n = new Set(prev); n.has(id) ? n.delete(id) : n.add(id)
    try { localStorage.setItem(STORE, JSON.stringify([...n])) } catch { /* storage disabled */ }
    return n
  })
  const v = useMemo(() => ({ publicMode: forcePublic ?? publicMode, setPublicMode, approved, toggle }), [publicMode, approved, forcePublic])
  return <PrivacyCtx.Provider value={v}>{children}</PrivacyCtx.Provider>
}
export const usePrivacy = () => useContext(PrivacyCtx)
export function useVisibleQuote(q?: Quote) {
  const { publicMode, approved } = usePrivacy()
  if (!q) return { hidden: true, text: '' }
  const hidden = publicMode && q.private !== false && !approved.has(q.quote_id)
  return { hidden, text: q.text }
}
export const PRIVATE_PROJECT = () => label(null, 'a_project', 'a project')
export function projectName(name: string | null | undefined, publicMode: boolean, approved: Set<string>, isPrivate = true) {
  if (!name) return PRIVATE_PROJECT()
  return publicMode && isPrivate && !approved.has('project:' + name) ? PRIVATE_PROJECT() : name
}
export function useProjectName(name?: string | null, isPrivate = true) {
  const { publicMode, approved } = usePrivacy()
  return projectName(name, publicMode, approved, isPrivate)
}
export function useProjectNamer() {
  const { publicMode, approved } = usePrivacy()
  return (name?: string | null, isPrivate = true) => projectName(name, publicMode, approved, isPrivate)
}

/* ---------- motion helpers ---------- */
export function useReducedMotion() {
  const [r, setR] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    const m = window.matchMedia('(prefers-reduced-motion: reduce)')
    const f = () => setR(m.matches); m.addEventListener('change', f); return () => m.removeEventListener('change', f)
  }, [])
  return r
}
export const StaticCtx = createContext(false) // true while exporting: render final states, no animation
export function useCountUp(target: number, active: boolean, ms = 1200) {
  const reduced = useReducedMotion(); const isStatic = useContext(StaticCtx)
  const [v, setV] = useState(reduced || isStatic ? target : 0)
  const raf = useRef(0)
  useEffect(() => {
    if (reduced || isStatic) { setV(target); return }
    if (!active) { setV(0); return }
    const t0 = performance.now()
    const tick = (t: number) => {
      const p = Math.min(1, (t - t0) / ms); const e = 1 - Math.pow(2, -10 * p)
      setV(p >= 1 ? target : target * e); if (p < 1) raf.current = requestAnimationFrame(tick)
    }
    raf.current = requestAnimationFrame(tick); return () => cancelAnimationFrame(raf.current)
  }, [target, active, reduced, isStatic, ms])
  return v
}
/** animated number; non-numeric values (e.g. "n/a") are rendered as-is */
export function Num({ value, active, decimals }: { value: any; active: boolean; decimals?: number }) {
  const n = typeof value === 'number' && isFinite(value) ? value : NaN
  const v = useCountUp(isNaN(n) ? 0 : n, active)
  if (isNaN(n)) return <bdi className="num">{value == null ? '' : String(value)}</bdi>
  const d = decimals ?? (Number.isInteger(n) ? 0 : 1)
  return <bdi className="num">{v.toLocaleString(LOCALE, { minimumFractionDigits: d, maximumFractionDigits: d })}</bdi>
}
