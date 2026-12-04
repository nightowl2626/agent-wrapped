import React from 'react'

const MONTH_LETTERS = 'JFMAMJJASOND'
export const monthLetter = (ym: string) => MONTH_LETTERS[(parseInt(ym.slice(5, 7)) || 1) - 1] || '?'
const safeMax = (xs: number[]) => Math.max(1, ...xs.filter(x => isFinite(x)))
const inRange = (h: number, r?: [number, number] | null) => !!r && (r[0] <= r[1] ? h >= r[0] && h < r[1] : h >= r[0] || h < r[1])

/* 24-hour radial clock: one petal per hour, length = prompts. `night` hours are highlighted,
   `quiet` hours (the quietest window) are drawn empty with a dashed arc. Both optional. */
export function RadialClock({ hourly, night, quiet, label }: { hourly: number[]; night?: [number, number] | null; quiet?: [number, number] | null; label?: string }) {
  const hrs = Array.from({ length: 24 }, (_, h) => Number(hourly?.[h]) || 0)
  const max = safeMax(hrs)
  const R0 = 18, R1 = 48
  const ang = (h: number) => (h / 24) * Math.PI * 2 - Math.PI / 2
  return (
    <svg viewBox="-50 -50 100 100" className="viz radial" role="img" aria-label={label || 'Prompts per hour of the day on a 24-hour clock'}>
      <circle r={R0 - 3} className="radial-core" />
      {hrs.map((n, h) => {
        const a = ang(h), a2 = ang(h + 0.82)
        const r = R0 + (R1 - R0) * (n / max)
        const p = (an: number, rad: number) => `${Math.cos(an) * rad},${Math.sin(an) * rad}`
        return (
          <path key={h} className={`petal ${inRange(h, quiet) ? 'dead' : ''} ${inRange(h, night) ? 'night' : ''}`} style={{ ['--i' as any]: h }}
            d={`M${p(a, R0)} L${p(a, r)} A${r},${r} 0 0 1 ${p(a2, r)} L${p(a2, R0)} Z`} />
        )
      })}
      {[0, 6, 12, 18].map(h => (
        <text key={h} x={Math.cos(ang(h)) * 11} y={Math.sin(ang(h)) * 11 + 1.4} className="radial-label">{String(h).padStart(2, '0')}</text>
      ))}
      {quiet && (() => {
        const span = ((quiet[1] - quiet[0]) + 24) % 24 || 24
        const a1 = ang(quiet[0]), a2 = ang(quiet[0] + span), r = 49.5
        return <path className="deadzone-arc" d={`M${Math.cos(a1) * r},${Math.sin(a1) * r} A${r},${r} 0 ${span > 12 ? 1 : 0} 1 ${Math.cos(a2) * r},${Math.sin(a2) * r}`} />
      })()}
    </svg>
  )
}

/* Calendar strip: week columns x 7 rows (Mon..Sun), starting at the first day of `daily`; streak days highlighted */
export function Calendar({ daily, start, end, label }: { daily: { d: string; n: number }[]; start?: string; end?: string; label?: string }) {
  const days = (daily || []).filter(x => x && x.d).slice().sort((a, b) => (a.d < b.d ? -1 : 1))
  if (!days.length) return null
  const max = safeMax(days.map(x => x.n))
  const first = new Date(days[0].d + 'T12:00:00')
  const off = (first.getDay() + 6) % 7
  const dayIdx = (d: string) => Math.round((new Date(d + 'T12:00:00').getTime() - first.getTime()) / 864e5)
  const cols = Math.max(1, Math.ceil((dayIdx(days[days.length - 1].d) + off + 1) / 7))
  return (
    <svg viewBox={`0 0 ${cols} 7`} className="viz calendar" role="img" aria-label={label || 'Prompts per day'}>
      {days.map(x => {
        const k = dayIdx(x.d) + off, col = Math.floor(k / 7), row = k % 7
        const inStreak = !!start && !!end && x.d >= start && x.d <= end
        const lvl = !x.n ? 0 : Math.min(4, 1 + Math.floor((x.n / max) * 4))
        return <rect key={x.d} x={col + 0.08} y={row + 0.08} width={0.84} height={0.84} rx={0.18}
          className={`cal l${lvl} ${inStreak ? 'streak' : ''}`} style={{ ['--i' as any]: col }}><title>{`${x.d}: ${x.n}`}</title></rect>
      })}
    </svg>
  )
}

/* Monthly prompts by agent: two mirrored waves (codex above the axis, claude below) */
export function MonthWaves({ monthly, label }: { monthly: { month: string; claude: number; codex: number }[]; label?: string }) {
  const ms = (monthly || []).filter(m => m && m.month)
  if (!ms.length) return null
  const max = safeMax(ms.map(m => Math.max(+m.claude || 0, +m.codex || 0)))
  const W = 100, H = 40, step = ms.length > 1 ? W / (ms.length - 1) : 0
  const x = (i: number) => (ms.length > 1 ? i * step : W / 2)
  const pts = (k: 'claude' | 'codex', sign: 1 | -1) =>
    ms.map((m, i) => `${x(i)},${H / 2 - sign * ((+m[k] || 0) / max) * (H / 2 - 2)}`).join(' ')
  const x0 = ms.length > 1 ? 0 : W / 2 - 4, x1 = ms.length > 1 ? W : W / 2 + 4
  return (
    <svg viewBox={`-3 0 ${W + 6} ${H + 6}`} className="viz waves" role="img" aria-label={label || 'Prompts per month by agent'}>
      <polygon className="wave codex" points={`${x0},${H / 2} ${pts('codex', 1)} ${x1},${H / 2}`} />
      <polygon className="wave claude" points={`${x0},${H / 2} ${pts('claude', -1)} ${x1},${H / 2}`} />
      <line x1="0" x2={W} y1={H / 2} y2={H / 2} className="wave-axis" />
      {ms.map((m, i) => <text key={m.month} x={x(i)} y={H + 5} className="wave-label">{monthLetter(m.month)}</text>)}
    </svg>
  )
}

/* Project system: bubbles sized by prompts, packed with a deterministic relaxation so they spread over the panel */
export function Orbit({ planets, nameOf, labelCount = 6, label }: { planets: { name: string; prompts: number; claude?: number; codex?: number }[]; nameOf: (n: string, i: number) => string; labelCount?: number; label?: string }) {
  const ps = (planets || []).filter(p => p && p.name).slice(0, 60)
  const max = safeMax(ps.map(p => +p.prompts || 0))
  const W = 100, H = 120
  const nodes = React.useMemo(() => {
    const golden = Math.PI * (3 - Math.sqrt(5))
    const scale = ps.length > 30 ? 8 : 11
    const ns = ps.map((p, i) => ({ r: 2 + scale * Math.sqrt((+p.prompts || 0) / max), x: Math.cos(i * golden) * (4 + i * 1.15), y: Math.sin(i * golden) * (4 + i * 1.35) }))
    for (let it = 0; it < 400; it++) {
      for (let i = 0; i < ns.length; i++) for (let j = i + 1; j < ns.length; j++) {
        const a = ns[i], b = ns[j], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 0.01, min = a.r + b.r + 1.6
        if (d < min) { const k = (min - d) / 2 / d; a.x -= dx * k; a.y -= dy * k; b.x += dx * k; b.y += dy * k }
      }
      for (const n of ns) {
        n.x *= 0.995; n.y *= 0.995
        n.x = Math.max(-W / 2 + n.r + 1, Math.min(W / 2 - n.r - 1, n.x)); n.y = Math.max(-H / 2 + n.r + 1, Math.min(H / 2 - n.r - 4, n.y))
      }
    }
    return ns
  }, [ps, max])
  const short = (t: string) => (t.length > 14 ? t.slice(0, 13) + '…' : t)
  return (
    <svg viewBox={`${-W / 2} ${-H / 2} ${W} ${H}`} className="viz orbit" role="img" aria-label={label || 'Projects sized by number of prompts'}>
      {ps.map((p, i) => {
        const n = nodes[i], c = +(p.claude ?? 0), x = +(p.codex ?? 0), mix = c + x > 0 ? c / (c + x) : 0.5
        const nm = short(nameOf(p.name, i))
        const fs = Math.min(2.6, (n.r * 2.1) / Math.max(4, nm.length) * 1.7)
        return (
          <g key={p.name + i} className="planet" style={{ ['--i' as any]: i }} transform={`translate(${n.x},${n.y})`}>
            <circle r={n.r} style={{ fill: `color-mix(in oklab, var(--claude) ${Math.round(mix * 100)}%, var(--codex))` }} />
            {i < labelCount && <text y={fs * 0.4} className="planet-label" style={{ fontSize: `${Math.max(1.6, fs)}px` }}>{nm}</text>}
          </g>
        )
      })}
    </svg>
  )
}

/* Two lines over N periods (quarters, months...) with value labels */
export function TrendDuo({ a, b, label }: { a: { q: string; pct: number }[]; b: { q: string; pct: number }[]; label?: string }) {
  const A = a || [], B = b || []
  const n = Math.max(A.length, B.length)
  if (!n) return null
  const max = safeMax([...A.map(x => +x.pct || 0), ...B.map(x => +x.pct || 0)]) * 1.15
  const X = (i: number) => (n > 1 ? 8 + i * (84 / (n - 1)) : 50), Y = (v: number) => 38 - (v / max) * 34
  const line = (s: typeof A) => s.map((x, i) => `${X(i)},${Y(+x.pct || 0)}`).join(' ')
  const showLabels = n <= 8
  return (
    <svg viewBox="0 0 100 46" className="viz trend" role="img" aria-label={label || 'Two trends over time'}>
      <polyline className="trend-line a" points={line(A)} pathLength={1} />
      <polyline className="trend-line b" points={line(B)} pathLength={1} />
      {A.map((x, i) => {
        const below = B[i] != null && x.pct <= B[i].pct
        return <g key={'a' + i}><circle cx={X(i)} cy={Y(x.pct)} r={1.4} className="dot a" />
          {showLabels && <text x={X(i)} y={Y(x.pct) + (below ? 5.2 : -2.8)} className="dot-label a">{x.pct}%</text>}</g>
      })}
      {B.map((x, i) => {
        const above = A[i] == null || x.pct > A[i].pct
        return <g key={'b' + i}><circle cx={X(i)} cy={Y(x.pct)} r={1.4} className="dot b" />
          {showLabels && <text x={X(i)} y={Y(x.pct) + (above ? -2.8 : 5.2)} className="dot-label b">{x.pct}%</text>}</g>
      })}
      {(A.length >= B.length ? A : B).map((x, i) => <text key={x.q + i} x={X(i)} y={45} className="q-label">{x.q}</text>)}
    </svg>
  )
}
