import { useCallback, useEffect, useState } from 'react'
import { api, type FemEngineStatus, type FemPrecheckReport } from '../api/client'

export const FEM_MANDATORY_DISCLAIMER_TEXT =
  'INDICATIEF ONTWERP-VOORFILTER: Deze vereenvoudigde lineair-statische berekening dient uitsluitend voor vroege geometrie- en wanddiktecontrole. Het vervangt geen vermoeiings-, impact- of normcertificering (zoals TUV, JWL/VIA, CE of ASME).'

interface Props {
  jobId: string
  initialReport?: FemPrecheckReport | null
  initialStressGlbUrl?: string | null
  initialEngines?: FemEngineStatus | null
  showStressOverlay?: boolean
  onToggleStressOverlay?: (active: boolean, glbUrl: string | null) => void
}

export default function FemStressOverlay({
  jobId,
  initialReport = null,
  initialStressGlbUrl = null,
  initialEngines = null,
  showStressOverlay = false,
  onToggleStressOverlay,
}: Props) {
  const [report, setReport] = useState<FemPrecheckReport | null>(initialReport)
  const [stressGlbUrl, setStressGlbUrl] = useState<string | null>(initialStressGlbUrl)
  const [engines, setEngines] = useState<FemEngineStatus | null>(initialEngines)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const res = await api.getFemPrecheck(jobId)
      setReport(res.report)
      setStressGlbUrl(res.stress_glb_url)
      setEngines(res.fem_engines)
      setError(null)
    } catch {
      // No report persisted yet — user can trigger on demand
    }
  }, [jobId])

  useEffect(() => {
    if (initialReport) {
      setReport(initialReport)
      setStressGlbUrl(initialStressGlbUrl)
      setEngines(initialEngines)
    } else {
      void load()
    }
  }, [jobId, initialReport, initialStressGlbUrl, initialEngines, load])

  const runCheck = async (preferCalculix: boolean) => {
    setBusy(true)
    setError(null)
    try {
      const res = await api.runFemPrecheck(jobId, { prefer_calculix: preferCalculix })
      setReport(res.report)
      setStressGlbUrl(res.stress_glb_url)
      setEngines(res.fem_engines)
      if (res.stress_glb_url && onToggleStressOverlay) {
        onToggleStressOverlay(true, res.stress_glb_url)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const verdictBadge = (v: FemPrecheckReport['verdict']) => {
    if (v === 'PASS') return 'border-emerald-700 bg-emerald-950/60 text-emerald-300'
    if (v === 'WARN') return 'border-amber-600 bg-amber-950/60 text-amber-200'
    return 'border-rose-700 bg-rose-950/60 text-rose-200'
  }

  const redCapMpa = report ? Math.round(report.yield_strength_mpa * 0.8) : 200
  const stressPct = report
    ? Math.min(100, Math.round((report.max_von_mises_mpa / Math.max(1, report.yield_strength_mpa)) * 100))
    : 0

  return (
    <section className="panel flex flex-col gap-3 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
            Lokale FEM Sterkte Pre-Check (v5.0)
          </h3>
          <p className="text-[11px] text-slate-400">
            {engines?.calculix_ready
              ? 'Gmsh + CalculiX ccx lokaal beschikbaar (volledige 3D tet-mesh)'
              : 'Analytische voorfilter actief (Gmsh/CalculiX niet geïnstalleerd — automatische fallback)'}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {report && (
            <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${verdictBadge(report.verdict)}`}>
              {report.verdict} · SF {report.min_safety_factor.toFixed(2)} (eis ≥ {report.required_safety_factor.toFixed(1)})
            </span>
          )}
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void runCheck(true)}
          >
            {busy ? 'Rekenen…' : engines?.calculix_ready ? 'Draai CalculiX 3D FEM' : 'Herbereken Pre-Check'}
          </button>
          {stressGlbUrl && onToggleStressOverlay && (
            <button
              className={`btn ${showStressOverlay ? 'border-rose-500 bg-rose-950/60 text-rose-200' : ''}`}
              onClick={() => onToggleStressOverlay(!showStressOverlay, stressGlbUrl)}
            >
              {showStressOverlay ? '✓ 3D Von Mises Heatmap actief' : 'Toon 3D FEM Heatmap'}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded border border-rose-800 bg-rose-950/40 px-2.5 py-1.5 text-xs text-rose-200">
          {error}
        </div>
      )}

      {report ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <MetricCard
              label="Max. Von Mises"
              value={`${report.max_von_mises_mpa.toFixed(1)} MPa`}
              sub={`${stressPct}% van Rp0,2 (${report.yield_strength_mpa.toFixed(0)} MPa)`}
              highlight={stressPct >= 80 ? 'danger' : stressPct >= 50 ? 'warn' : 'ok'}
            />
            <MetricCard
              label="Veiligheidsfactor (SF)"
              value={report.min_safety_factor.toFixed(2)}
              sub={`Drempel ≥ ${report.required_safety_factor.toFixed(1)}`}
              highlight={report.verdict === 'PASS' ? 'ok' : report.verdict === 'WARN' ? 'warn' : 'danger'}
            />
            <MetricCard
              label="Max. Vervorming"
              value={`${report.max_displacement_mm.toFixed(3)} mm`}
              sub={report.material}
            />
            <MetricCard
              label="Methode"
              value={report.method === 'calculix_fem' ? 'CalculiX 3D FEM' : 'Analytisch'}
              sub={report.load_case.name}
            />
          </div>

          <div className="rounded border border-slate-800 bg-slate-900/60 px-2.5 py-2 text-xs text-slate-300">
            <div className="font-medium text-slate-200">Belastingsgeval: {report.load_case.description}</div>
            {/* Intuitive Von Mises color scale legend: Blue -> Cyan -> Green -> Yellow -> Red (>= 80% Rp0.2) */}
            <div className="mt-2">
              <div className="flex items-center justify-between text-[10px] text-slate-400">
                <span>0 MPa (laag)</span>
                <span>{Math.round(redCapMpa * 0.5)} MPa</span>
                <span className="text-rose-300">≥ {redCapMpa} MPa (80% Rp0,2)</span>
              </div>
              <div
                className="mt-1 h-2.5 w-full rounded-full border border-slate-700"
                style={{
                  background:
                    'linear-gradient(90deg, #205ce8 0%, #14c6de 25%, #2acc58 50%, #f6ca1c 75%, #ec2424 100%)',
                }}
              />
            </div>
          </div>

          {report.recommendations.length > 0 && (
            <ul className="space-y-1 rounded border border-amber-800/70 bg-amber-950/30 px-3 py-2 text-xs text-amber-200">
              {report.recommendations.map((rec, i) => (
                <li key={i}>• {rec}</li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <p className="text-xs text-slate-400">
          Klik op &ldquo;Herbereken Pre-Check&rdquo; om direct een indicatieve sterkte- en vervormingscheck uit te voeren.
        </p>
      )}

      {/* HARD CONSTRAINT 4: MANDATORY NON-REMOVABLE FEM DISCLAIMER */}
      <div
        data-testid="fem-mandatory-disclaimer"
        className="rounded border-2 border-amber-600/80 bg-amber-950/40 px-3 py-2 text-[11px] leading-relaxed text-amber-100"
      >
        <span className="mr-1.5 font-bold uppercase text-amber-300">⚠ Verplichte Disclaimer:</span>
        {report?.disclaimer || FEM_MANDATORY_DISCLAIMER_TEXT}
      </div>
    </section>
  )
}

function MetricCard({
  label,
  value,
  sub,
  highlight,
}: {
  label: string
  value: string
  sub?: string
  highlight?: 'ok' | 'warn' | 'danger'
}) {
  const valCls =
    highlight === 'danger'
      ? 'text-rose-300'
      : highlight === 'warn'
        ? 'text-amber-300'
        : highlight === 'ok'
          ? 'text-emerald-300'
          : 'text-slate-100'
  return (
    <div className="rounded border border-slate-800 bg-slate-900/70 px-2.5 py-2">
      <div className="text-[10px] uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-0.5 font-mono text-sm font-semibold ${valCls}`}>{value}</div>
      {sub && <div className="mt-0.5 truncate text-[10px] text-slate-400">{sub}</div>}
    </div>
  )
}
