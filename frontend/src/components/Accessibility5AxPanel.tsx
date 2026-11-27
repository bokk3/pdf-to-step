import { useCallback, useEffect, useState } from 'react'
import { api, type AccessibilityReport, type RecommendedMachineRoute } from '../api/client'

const ORIENTATION_PALETTE = [
  '#38bdf8', // sky
  '#818cf8', // indigo
  '#22d3ee', // cyan
  '#a78bfa', // violet
  '#34d399', // emerald
  '#fbbf24', // amber
]
const SIMULTANEOUS_5AX_HEX = '#d946ef' // vivid magenta

const ROUTE_LABEL: Record<RecommendedMachineRoute, { text: string; cls: string }> = {
  '3_axis': { text: '3-Assig Frezen', cls: 'border-emerald-700 bg-emerald-500/15 text-emerald-200' },
  '3plus2_5axis': { text: '5-Assig (3+2 Geïndexeerd)', cls: 'border-sky-600 bg-sky-500/15 text-sky-200' },
  '5axis_simultaneous': { text: '5-Assig Simultaan', cls: 'border-fuchsia-600 bg-fuchsia-500/20 text-fuchsia-200' },
  lathe_plus_3axis: { text: 'Op 1 Draaien → Op 2 3-Assig', cls: 'border-cyan-600 bg-cyan-500/15 text-cyan-200' },
  lathe_plus_5axis: { text: 'Op 1 Draaien → Op 2 5-Assig', cls: 'border-fuchsia-600 bg-fuchsia-500/20 text-fuchsia-200' },
}

interface Props {
  jobId: string
  onFaceColorsChange?: (colors: Record<number, string>) => void
  onAnalyzed?: (report: AccessibilityReport) => void
}

/** v4.8 Agent 35: 3+2 / 5-Axis Accessibility table with (A, C) / PLANE SPATIAL & 3D face overlays. */
export default function Accessibility5AxPanel({ jobId, onFaceColorsChange, onAnalyzed }: Props) {
  const [report, setReport] = useState<AccessibilityReport | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [aMin, setAMin] = useState<number>(-110)
  const [aMax, setAMax] = useState<number>(110)
  const [selectedOriId, setSelectedOriId] = useState<string | null>(null)
  const [overlayAll, setOverlayAll] = useState<boolean>(false)

  useEffect(() => {
    setReport(null)
    setSelectedOriId(null)
    setOverlayAll(false)
    setErr(null)
    api
      .getAccessibility(jobId)
      .then((rep) => {
        setReport(rep)
        onAnalyzed?.(rep)
      })
      .catch(() => undefined)
  }, [jobId, onAnalyzed])

  const emitColors = useCallback(
    (rep: AccessibilityReport | null, oriId: string | null, allOn: boolean) => {
      if (!onFaceColorsChange) return
      if (!rep || (!oriId && !allOn)) {
        onFaceColorsChange({})
        return
      }
      const next: Record<number, string> = {}
      if (allOn) {
        rep.orientations.forEach((ori, idx) => {
          const col = ORIENTATION_PALETTE[idx % ORIENTATION_PALETTE.length]
          for (const fi of ori.covered_face_indices) next[fi] = col
        })
        for (const fi of rep.simultaneous_5ax_face_indices) next[fi] = SIMULTANEOUS_5AX_HEX
      } else if (oriId === '__5ax__') {
        for (const fi of rep.simultaneous_5ax_face_indices) next[fi] = SIMULTANEOUS_5AX_HEX
      } else {
        const idx = rep.orientations.findIndex((o) => o.orientation_id === oriId)
        if (idx >= 0) {
          const col = ORIENTATION_PALETTE[idx % ORIENTATION_PALETTE.length]
          for (const fi of rep.orientations[idx].covered_face_indices) next[fi] = col
        }
      }
      onFaceColorsChange(next)
    },
    [onFaceColorsChange],
  )

  useEffect(() => {
    emitColors(report, selectedOriId, overlayAll)
  }, [report, selectedOriId, overlayAll, emitColors])

  const runAnalysis = async () => {
    setBusy(true)
    setErr(null)
    try {
      const rep = await api.runAccessibility(jobId, {
        a_min_deg: aMin,
        a_max_deg: aMax,
      })
      setReport(rep)
      setOverlayAll(true)
      setSelectedOriId(null)
      onAnalyzed?.(rep)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const routeMeta = report ? ROUTE_LABEL[report.recommended_route] : null

  return (
    <section className="panel space-y-3 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            3+2 / 5-Assige Bereikbaarheidsanalyse (Kinematica &amp; Set-Cover)
          </h3>
          <p className="text-xs text-slate-400">
            Berekent minimale (A, C) / Heidenhain <code className="text-sky-300">PLANE SPATIAL</code> indexhoeken en 5-assig simultaan zones.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <label className="flex items-center gap-1 text-[11px] text-slate-400">
            A-limiet:
            <input
              type="number"
              className="num-input w-16"
              value={aMin}
              onChange={(e) => setAMin(Number(e.target.value))}
            />
            ..
            <input
              type="number"
              className="num-input w-16"
              value={aMax}
              onChange={(e) => setAMax(Number(e.target.value))}
            />
            °
          </label>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void runAnalysis()}>
            {busy ? 'Analyseren…' : report ? 'Herbereken 5-Ax' : 'Analyseer 5-Ax Bereikbaarheid'}
          </button>
        </div>
      </div>

      {err && <div className="rounded border border-rose-800 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-200">{err}</div>}

      {report ? (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            {routeMeta && (
              <span className={`rounded border px-2 py-0.5 font-semibold ${routeMeta.cls}`}>{routeMeta.text}</span>
            )}
            <span className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono text-slate-200">
              5-As: {report.setup_count_5ax} opspanning(en) · 3-As: {report.setup_count_3ax}
            </span>
            {report.requires_5ax_simultaneous && (
              <button
                type="button"
                onClick={() => {
                  setOverlayAll(false)
                  setSelectedOriId((cur) => (cur === '__5ax__' ? null : '__5ax__'))
                }}
                className={`rounded border px-2 py-0.5 font-semibold transition ${
                  selectedOriId === '__5ax__'
                    ? 'border-fuchsia-400 bg-fuchsia-500/35 text-white'
                    : 'border-fuchsia-600 bg-fuchsia-500/20 text-fuchsia-200'
                }`}
              >
                ● 5-Assig Simultaan ({report.simultaneous_5ax_face_indices.length} vlakken)
              </button>
            )}
            {onFaceColorsChange && (
              <button
                type="button"
                className={`btn ml-auto py-0.5 text-[11px] ${overlayAll ? 'border-sky-500 text-sky-200' : ''}`}
                onClick={() => {
                  setSelectedOriId(null)
                  setOverlayAll((v) => !v)
                }}
              >
                {overlayAll ? '✓ 3D-kleuren actief' : 'Toon 3D-oriëntatiekleuren'}
              </button>
            )}
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-[11px]">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400">
                  <th className="py-1 pr-2">Oriëntatie</th>
                  <th className="py-1 pr-2">A / C (°)</th>
                  <th className="py-1 pr-2">PLANE SPATIAL</th>
                  <th className="py-1 pr-2">Limiet</th>
                  <th className="py-1 pr-2 text-right">Vlakken</th>
                  <th className="py-1 text-right">Oppervlak</th>
                </tr>
              </thead>
              <tbody>
                {report.orientations.map((ori, idx) => {
                  const swatch = ORIENTATION_PALETTE[idx % ORIENTATION_PALETTE.length]
                  const active = selectedOriId === ori.orientation_id
                  return (
                    <tr
                      key={ori.orientation_id}
                      onClick={() => {
                        setOverlayAll(false)
                        setSelectedOriId((cur) => (cur === ori.orientation_id ? null : ori.orientation_id))
                      }}
                      className={`cursor-pointer border-b border-slate-800/70 transition ${
                        active ? 'bg-sky-500/15' : 'hover:bg-slate-900'
                      }`}
                    >
                      <td className="py-1.5 pr-2 text-slate-100">
                        <span
                          className="mr-1.5 inline-block h-2.5 w-2.5 rounded-full align-middle"
                          style={{ backgroundColor: swatch }}
                        />
                        {ori.label}
                      </td>
                      <td className="py-1.5 pr-2 text-sky-200">
                        A{ori.a_deg.toFixed(1)}° · C{ori.c_deg.toFixed(1)}°
                      </td>
                      <td className="py-1.5 pr-2 text-cyan-200">
                        SPA{ori.spa_deg >= 0 ? '+' : ''}
                        {ori.spa_deg.toFixed(1)} SPB{ori.spb_deg >= 0 ? '+' : ''}
                        {ori.spb_deg.toFixed(1)} SPC{ori.spc_deg >= 0 ? '+' : ''}
                        {ori.spc_deg.toFixed(1)}
                      </td>
                      <td className="py-1.5 pr-2">
                        {ori.within_machine_limits ? (
                          <span className="text-emerald-300">✓ Op 1</span>
                        ) : (
                          <span className="text-amber-300">↻ Op 2 omspannen</span>
                        )}
                      </td>
                      <td className="py-1.5 pr-2 text-right text-slate-300">{ori.covered_face_indices.length}</td>
                      <td className="py-1.5 text-right text-slate-400">{ori.covered_area_mm2.toFixed(0)} mm²</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {report.notes.length > 0 && (
            <ul className="list-disc pl-4 text-[11px] text-slate-400 space-y-0.5">
              {report.notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <div className="text-xs text-slate-500">
          Klik op &ldquo;Analyseer 5-Ax Bereikbaarheid&rdquo; om minimale 3+2-indexhoeken en 5-assige zones te berekenen.
        </div>
      )}
    </section>
  )
}
