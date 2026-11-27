import { useEffect, useMemo, useState } from 'react'
import { api, type Dfm3DCategory, type Dfm3DFinding, type Dfm3DReport } from '../api/client'

export type DfmHighlightMap = Record<number, Dfm3DCategory>

export const DFM3D_CATEGORY_META: Record<
  Dfm3DCategory,
  { label: string; colorHex: string; dotCls: string; pillCls: string }
> = {
  thin_wall: {
    label: 'Dunne wanden',
    colorHex: '#ef4444',
    dotCls: 'bg-rose-500',
    pillCls: 'border-rose-600/70 bg-rose-500/15 text-rose-200',
  },
  undercut: {
    label: 'Ondersnijdingen',
    colorHex: '#f97316',
    dotCls: 'bg-orange-500',
    pillCls: 'border-orange-600/70 bg-orange-500/15 text-orange-200',
  },
  tool_reach: {
    label: 'Gereedschapsbereik',
    colorHex: '#ec4899',
    dotCls: 'bg-pink-500',
    pillCls: 'border-pink-600/70 bg-pink-500/15 text-pink-200',
  },
  internal_radius: {
    label: 'Binnenradii',
    colorHex: '#a855f7',
    dotCls: 'bg-purple-500',
    pillCls: 'border-purple-600/70 bg-purple-500/15 text-purple-200',
  },
  setup_count: {
    label: 'Opspanningen',
    colorHex: '#38bdf8',
    dotCls: 'bg-sky-400',
    pillCls: 'border-sky-600/70 bg-sky-500/15 text-sky-200',
  },
}

const SEVERITY_BADGE: Record<Dfm3DFinding['severity'], string> = {
  ERROR: 'border-rose-600 bg-rose-500/20 text-rose-200',
  WARNING: 'border-amber-600 bg-amber-500/20 text-amber-200',
  INFO: 'border-sky-700 bg-sky-500/15 text-sky-200',
}

interface Props {
  jobId: string
  refreshKey?: number
  onHighlightsChange: (highlights: DfmHighlightMap) => void
}

/** v4.0 3D-DFM Engine v3 panel: undercuts, thin walls, tool reach, recommended axes + 3D face overlays. */
export default function Dfm3DOverlayPanel({ jobId, refreshKey = 0, onHighlightsChange }: Props) {
  const [report, setReport] = useState<Dfm3DReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [activeCats, setActiveCats] = useState<Record<Dfm3DCategory, boolean>>({
    thin_wall: true,
    undercut: true,
    tool_reach: true,
    internal_radius: true,
    setup_count: false,
  })
  const [focusedFindingId, setFocusedFindingId] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setErr(null)
    api
      .getDfm3D(jobId)
      .then((rep) => {
        if (!cancelled) {
          setReport(rep)
          setFocusedFindingId(null)
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) setErr(e instanceof Error ? e.message : String(e))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [jobId, refreshKey])

  const countsByCategory = useMemo(() => {
    const out: Record<Dfm3DCategory, number> = {
      thin_wall: 0,
      undercut: 0,
      tool_reach: 0,
      internal_radius: 0,
      setup_count: 0,
    }
    if (!report) return out
    for (const f of report.findings) {
      out[f.category] = (out[f.category] ?? 0) + 1
    }
    return out
  }, [report])

  useEffect(() => {
    if (!report) {
      onHighlightsChange({})
      return
    }
    const next: DfmHighlightMap = {}
    if (focusedFindingId) {
      const target = report.findings.find((f) => f.finding_id === focusedFindingId)
      if (target) {
        for (const fi of target.face_indices) next[fi] = target.category
      }
      onHighlightsChange(next)
      return
    }
    // Lower priority first so higher-risk categories take visual precedence on shared faces
    const order: Dfm3DCategory[] = ['setup_count', 'internal_radius', 'tool_reach', 'undercut', 'thin_wall']
    for (const cat of order) {
      if (!activeCats[cat]) continue
      for (const f of report.findings) {
        if (f.category !== cat) continue
        for (const fi of f.face_indices) {
          next[fi] = cat
        }
      }
    }
    onHighlightsChange(next)
  }, [report, activeCats, focusedFindingId, onHighlightsChange])

  const toggleCategory = (cat: Dfm3DCategory) => {
    setFocusedFindingId(null)
    setActiveCats((prev) => ({ ...prev, [cat]: !prev[cat] }))
  }

  return (
    <section className="panel flex flex-col">
      <div className="panel-title">
        <span>3D-DFM Analyse (B-Rep Engine v3)</span>
        {report && (
          <div className="flex flex-wrap items-center gap-1.5 normal-case tracking-normal">
            <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[11px] text-slate-200">
              {report.material}
            </span>
            {report.rotational_hint && (
              <span className="rounded border border-cyan-600/70 bg-cyan-500/15 px-1.5 py-0.5 text-[11px] font-medium text-cyan-200">
                Rotatiedeel / Draaibank
              </span>
            )}
            <span
              className={`rounded border px-1.5 py-0.5 text-[11px] font-medium ${
                report.requires_5_axis
                  ? 'border-amber-600/70 bg-amber-500/15 text-amber-200'
                  : 'border-emerald-700/70 bg-emerald-500/15 text-emerald-200'
              }`}
            >
              {report.requires_5_axis ? '5-assig / 3+2 vereist' : '3-assig haalbaar'}
            </span>
          </div>
        )}
      </div>

      <div className="space-y-3 p-3">
        {loading && <div className="text-xs text-slate-400">3D-DFM raycasting berekenen…</div>}
        {err && <div className="rounded border border-rose-800 bg-rose-500/10 p-2 text-xs text-rose-300">{err}</div>}

        {report && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-slate-400">Aanbevolen assen:</span>
                {report.recommended_axes.length > 0 ? (
                  report.recommended_axes.map((ax) => (
                    <span
                      key={ax}
                      className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px] text-sky-200"
                    >
                      {ax}
                    </span>
                  ))
                ) : (
                  <span className="text-slate-500">—</span>
                )}
              </div>
              <div className="flex items-center gap-2 font-mono text-[11px]">
                <span className={report.error_count > 0 ? 'text-rose-300 font-semibold' : 'text-emerald-300'}>
                  {report.error_count} fout(en)
                </span>
                <span className="text-slate-600">·</span>
                <span className={report.warning_count > 0 ? 'text-amber-300 font-semibold' : 'text-slate-400'}>
                  {report.warning_count} waarschuwing(en)
                </span>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-slate-400 mr-1">3D-overlay:</span>
              {(['thin_wall', 'undercut', 'tool_reach', 'internal_radius'] as Dfm3DCategory[]).map((cat) => {
                const meta = DFM3D_CATEGORY_META[cat]
                const count = countsByCategory[cat]
                const active = activeCats[cat] && !focusedFindingId
                return (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => toggleCategory(cat)}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] transition ${
                      active
                        ? meta.pillCls
                        : 'border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700'
                    }`}
                    title={`Toon/verberg ${meta.label} in de 3D-viewer`}
                  >
                    <span className={`h-2 w-2 rounded-full ${meta.dotCls} ${count === 0 ? 'opacity-40' : ''}`} />
                    <span>{meta.label}</span>
                    <span className="font-mono opacity-80">({count})</span>
                  </button>
                )
              })}
              {focusedFindingId && (
                <button
                  type="button"
                  className="btn ml-auto text-[11px]"
                  onClick={() => setFocusedFindingId(null)}
                >
                  Toon alle actieve overlays
                </button>
              )}
            </div>

            {report.findings.length === 0 ? (
              <div className="rounded-md border border-emerald-800/60 bg-emerald-950/20 px-3 py-2 text-xs text-emerald-200">
                Geen 3D-maakbaarheidsrisico&apos;s gevonden (wanddikte, bereik en toegankelijkheid binnen limieten).
              </div>
            ) : (
              <ul className="scroll-thin max-h-60 space-y-1.5 overflow-y-auto pr-1">
                {report.findings.map((f) => {
                  const meta = DFM3D_CATEGORY_META[f.category]
                  const focused = focusedFindingId === f.finding_id
                  return (
                    <li key={f.finding_id}>
                      <button
                        type="button"
                        onClick={() => setFocusedFindingId((cur) => (cur === f.finding_id ? null : f.finding_id))}
                        className={`w-full rounded-md border p-2 text-left transition ${
                          focused
                            ? 'border-sky-500 bg-sky-500/10'
                            : 'border-slate-800 bg-slate-950/60 hover:border-slate-700'
                        }`}
                      >
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                          <span className={`rounded border px-1.5 py-0.5 font-semibold ${SEVERITY_BADGE[f.severity]}`}>
                            {f.severity}
                          </span>
                          <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 ${meta.pillCls}`}>
                            <span className={`h-1.5 w-1.5 rounded-full ${meta.dotCls}`} />
                            {meta.label}
                          </span>
                          {f.measured_value_mm !== null && (
                            <span className="font-mono text-slate-300">
                              {f.measured_value_mm.toFixed(2)} mm
                              {f.limit_value_mm !== null ? ` / limiet ${f.limit_value_mm.toFixed(2)} mm` : ''}
                            </span>
                          )}
                          {f.face_indices.length > 0 && (
                            <span className="ml-auto font-mono text-[10px] text-slate-400">
                              {f.face_indices.length} vlak{f.face_indices.length > 1 ? 'ken' : ''}
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-slate-200">{f.message}</p>
                        {f.suggestion && <p className="mt-0.5 text-[11px] text-slate-400">Tip: {f.suggestion}</p>}
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  )
}
