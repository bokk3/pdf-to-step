import { useEffect, useState } from 'react'
import {
  api,
  type FilamentProfile,
  type OrientationCandidate,
  type PrintAnalysisReport,
  type PrintSettings,
  type PrinterProfile,
} from '../api/client'
import type { JobDetail } from '../types/partSpec'

interface Props {
  job: JobDetail
  settings: PrintSettings
  printers: PrinterProfile[]
  filaments: FilamentProfile[]
  overhangOverlayOn: boolean
  onToggleOverhangOverlay: (active: boolean, glbUrl: string | null) => void
  onSettingsChange: (patch: Partial<PrintSettings>) => void
  onRepaired: (detail: JobDetail) => void
}

export default function PrintDfmPanel({
  job,
  settings,
  printers,
  filaments,
  overhangOverlayOn,
  onToggleOverhangOverlay,
  onSettingsChange,
  onRepaired,
}: Props) {
  const [report, setReport] = useState<PrintAnalysisReport | null>(null)
  const [busy, setBusy] = useState(false)
  const [repairBusy, setRepairBusy] = useState(false)
  const [repairNotes, setRepairNotes] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)

  const runAnalysis = async (nextSettings: PrintSettings = settings) => {
    setBusy(true)
    setError(null)
    try {
      const r = await api.analyzePrint(job.job_id, nextSettings)
      setReport(r)
      if (overhangOverlayOn && r.overhang_glb_url) {
        onToggleOverhangOverlay(true, r.overhang_glb_url)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    setReport(null)
    setRepairNotes([])
    setError(null)
    let cancelled = false
    setBusy(true)
    api
      .getPrintAnalysis(job.job_id, settings.printer_id, settings.filament_id)
      .then((r) => {
        if (!cancelled) {
          setReport(r)
          if (r.overhang_glb_url) {
            onToggleOverhangOverlay(true, r.overhang_glb_url)
          }
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      })
      .finally(() => {
        if (!cancelled) setBusy(false)
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job.job_id, job.version])

  const applyOrientation = (cand: OrientationCandidate) => {
    const next: PrintSettings = { ...settings, rotation_xyz_deg: cand.rotation_xyz_deg }
    onSettingsChange({ rotation_xyz_deg: cand.rotation_xyz_deg })
    void runAnalysis(next)
  }

  const doRepair = async (scaleFactor = 1.0) => {
    setRepairBusy(true)
    setError(null)
    try {
      const res = await api.repairMesh(job.job_id, { fill_holes: true, fix_normals: true, scale_factor: scaleFactor })
      setRepairNotes(res.notes)
      setReport(res.analysis)
      onRepaired(res.job)
      if (res.analysis.overhang_glb_url) {
        onToggleOverhangOverlay(overhangOverlayOn, res.analysis.overhang_glb_url)
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setRepairBusy(false)
    }
  }

  const isMeshJob = (job.input_mode ?? '') === 'mesh'

  return (
    <section className="panel flex h-full flex-col overflow-hidden">
      <div className="panel-title">
        <span>Printbaarheid &amp; oriëntatie (FDM)</span>
        <div className="flex items-center gap-1.5">
          {report?.overhang_glb_url && (
            <button
              type="button"
              className={`btn !px-2 !py-1 text-xs ${overhangOverlayOn ? 'btn-primary' : ''}`}
              onClick={() => onToggleOverhangOverlay(!overhangOverlayOn, report.overhang_glb_url)}
              title="Toon/verberg overhang-heatmap op het 3D-model"
            >
              {overhangOverlayOn ? 'Heatmap aan' : 'Overhang-heatmap'}
            </button>
          )}
          <button
            type="button"
            className="btn !px-2 !py-1 text-xs"
            disabled={busy}
            onClick={() => void runAnalysis()}
          >
            {busy ? 'Analyseren…' : 'Heranalyseer'}
          </button>
        </div>
      </div>

      <div className="scroll-thin flex-1 space-y-3 overflow-y-auto p-3 text-sm">
        {/* Quick printer + filament selector synced with Slicing & Quote */}
        <div className="grid grid-cols-2 gap-2">
          <label className="block">
            <span className="field-label">3D-printer</span>
            <select
              className="sel-input w-full"
              value={settings.printer_id}
              onChange={(e) => {
                const next = { ...settings, printer_id: e.target.value }
                onSettingsChange({ printer_id: e.target.value })
                void runAnalysis(next)
              }}
            >
              {printers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.bed_x_mm}×{p.bed_y_mm}×{p.bed_z_mm})
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="field-label">Filament</span>
            <select
              className="sel-input w-full"
              value={settings.filament_id}
              onChange={(e) => {
                const next = { ...settings, filament_id: e.target.value }
                onSettingsChange({ filament_id: e.target.value })
                void runAnalysis(next)
              }}
            >
              {filaments.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name} ({f.polymer})
                </option>
              ))}
            </select>
          </label>
        </div>

        {/* Heatmap legend */}
        {overhangOverlayOn && (
          <div className="flex flex-wrap items-center gap-3 rounded-md border border-slate-800 bg-slate-950/60 px-2.5 py-1.5 text-xs text-slate-300">
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-emerald-400" /> Op bouwplaat
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-amber-400" /> Overhang 45–60°
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full bg-rose-500" /> Steile overhang (&gt;60°, supports)
            </span>
          </div>
        )}

        {error && (
          <div className="rounded-md border border-rose-800 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">{error}</div>
        )}

        {report && (
          <>
            {/* Key mesh & printability stats */}
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <StatCard
                label="Afmetingen"
                value={`${report.mesh.bbox_mm[0].toFixed(1)}×${report.mesh.bbox_mm[1].toFixed(1)}×${report.mesh.bbox_mm[2].toFixed(1)}`}
                sub={report.fits_bed ? 'Past op bouwplaat' : 'Te groot voor bed!'}
                tone={report.fits_bed ? 'ok' : 'err'}
              />
              <StatCard
                label="Overhang"
                value={`${report.overhang_pct.toFixed(1)}%`}
                sub={`${report.overhang_area_cm2.toFixed(1)} cm² (> ${report.overhang_threshold_deg}°)`}
                tone={report.overhang_pct >= 12 ? 'warn' : 'ok'}
              />
              <StatCard
                label="Bedcontact"
                value={`${report.bed_contact_cm2.toFixed(1)} cm²`}
                sub={report.recommended_brim_mm > 0 ? `Advies: ${report.recommended_brim_mm} mm brim` : 'Goede hechting'}
                tone={report.bed_contact_cm2 < 2 ? 'warn' : 'ok'}
              />
              <StatCard
                label="Mesh & volume"
                value={`${report.mesh.volume_cm3.toFixed(1)} cm³`}
                sub={
                  report.mesh.watertight
                    ? `${report.mesh.triangles.toLocaleString()} △ · waterdicht`
                    : `${report.mesh.open_boundary_edges} open randen`
                }
                tone={report.mesh.watertight ? 'ok' : 'err'}
              />
            </div>

            {/* Mesh repair & unit scale helpers for uploaded STL / 3MF */}
            {isMeshJob && (
              <div className="rounded-md border border-slate-800 bg-slate-900/50 p-2.5">
                <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-slate-300">
                  <span>Mesh-onderhoud (STL / 3MF)</span>
                  <span className="text-slate-500">Maakt nieuwe versie zonder origineel te verliezen</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    className="btn !px-2.5 !py-1 text-xs"
                    disabled={repairBusy}
                    onClick={() => void doRepair(1.0)}
                  >
                    {repairBusy ? 'Bezig…' : 'Herstel gaten & normalen'}
                  </button>
                  <button
                    type="button"
                    className="btn !px-2.5 !py-1 text-xs"
                    disabled={repairBusy}
                    onClick={() => void doRepair(25.4)}
                    title="Schaal inch-STL om naar millimeters"
                  >
                    Schaal ×25,4 (inch → mm)
                  </button>
                  <button
                    type="button"
                    className="btn !px-2.5 !py-1 text-xs"
                    disabled={repairBusy}
                    onClick={() => void doRepair(1000.0)}
                    title="Schaal meter-STL om naar millimeters"
                  >
                    Schaal ×1000 (m → mm)
                  </button>
                </div>
                {repairNotes.length > 0 && (
                  <p className="mt-1.5 text-xs text-emerald-300">✓ {repairNotes.join(' · ')}</p>
                )}
              </div>
            )}

            {/* Auto-Orientation Advisor */}
            {report.orientations.length > 0 && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
                    Auto-oriëntatie advies (laat STEP-nulpunt ongewijzigd)
                  </h3>
                  <span className="font-mono text-xs text-slate-500">
                    rotatie: {settings.rotation_xyz_deg.map((a) => `${a}°`).join(', ')}
                  </span>
                </div>
                <div className="space-y-1.5">
                  {report.orientations.map((c, idx) => {
                    const active =
                      Math.abs(c.rotation_xyz_deg[0] - settings.rotation_xyz_deg[0]) < 0.5 &&
                      Math.abs(c.rotation_xyz_deg[1] - settings.rotation_xyz_deg[1]) < 0.5 &&
                      Math.abs(c.rotation_xyz_deg[2] - settings.rotation_xyz_deg[2]) < 0.5
                    return (
                      <div
                        key={c.id}
                        className={`flex flex-wrap items-center justify-between gap-2 rounded-md border px-2.5 py-2 text-xs ${
                          active
                            ? 'border-sky-500/70 bg-sky-500/10'
                            : 'border-slate-800 bg-slate-950/40 hover:border-slate-700'
                        }`}
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 font-medium text-slate-100">
                            {idx === 0 && (
                              <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300">
                                BESTE
                              </span>
                            )}
                            <span>{c.label}</span>
                            {!c.fits_bed && (
                              <span className="rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] text-rose-300">
                                te groot
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 text-slate-400">
                            Overhang {c.overhang_pct.toFixed(1)}% ({c.overhang_area_cm2.toFixed(1)} cm²) · Bed{' '}
                            {c.bed_contact_cm2.toFixed(1)} cm² · Hoogte {c.height_mm.toFixed(1)} mm
                          </div>
                        </div>
                        <button
                          type="button"
                          className={`btn !px-2.5 !py-1 text-xs ${active ? 'btn-primary' : ''}`}
                          disabled={busy || active}
                          onClick={() => applyOrientation(c)}
                        >
                          {active ? 'Actief' : 'Toepassen'}
                        </button>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}

            {/* Print DFM Issues */}
            <div className="space-y-1.5">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
                Printbaarheidscontroles ({report.issues.length})
              </h3>
              {report.issues.length === 0 ? (
                <div className="rounded-md border border-emerald-800/60 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
                  ✓ Geen printbaarheidsproblemen gevonden voor {printers.find((p) => p.id === report.printer_id)?.name ?? report.printer_id}.
                </div>
              ) : (
                report.issues.map((iss, i) => (
                  <div
                    key={`${iss.code}-${i}`}
                    className={`rounded-md border px-2.5 py-2 text-xs ${
                      iss.severity === 'error'
                        ? 'border-rose-800/70 bg-rose-500/10 text-rose-100'
                        : iss.severity === 'warning'
                          ? 'border-amber-700/70 bg-amber-500/10 text-amber-100'
                          : 'border-slate-800 bg-slate-900/60 text-slate-200'
                    }`}
                  >
                    <div className="font-semibold">{iss.title}</div>
                    <p className="mt-0.5 opacity-90">{iss.detail}</p>
                    {iss.recommendation && <p className="mt-1 text-slate-300">→ {iss.recommendation}</p>}
                  </div>
                ))
              )}
            </div>
          </>
        )}
      </div>
    </section>
  )
}

function StatCard({
  label,
  value,
  sub,
  tone,
}: {
  label: string
  value: string
  sub: string
  tone: 'ok' | 'warn' | 'err'
}) {
  const border =
    tone === 'err' ? 'border-rose-700/70' : tone === 'warn' ? 'border-amber-700/70' : 'border-slate-800'
  return (
    <div className={`rounded-md border ${border} bg-slate-950/60 p-2`}>
      <div className="text-[11px] uppercase tracking-wide text-slate-400">{label}</div>
      <div className="mt-0.5 font-mono text-sm font-semibold text-slate-100">{value}</div>
      <div className="mt-0.5 truncate text-[11px] text-slate-400" title={sub}>
        {sub}
      </div>
    </div>
  )
}
