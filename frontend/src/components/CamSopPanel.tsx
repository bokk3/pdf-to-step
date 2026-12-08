import { useCallback, useEffect, useMemo, useState } from 'react'
import { fmtCamTime, stampedFilename } from '../lib/camTime'
import {
  api,
  type CAMBackendId,
  type CAMHealthStatus,
  type MachineProfile,
  type SOPExecutionPlan,
  type SOPOperation,
  type SOPRecipe,
  type SOPRunHistoryItem,
} from '../api/client'

interface StepMeta {
  num: number
  key: string
  title: string
  subtitle: string
}

const SEVEN_STEPS: StepMeta[] = [
  { num: 1, key: 'face_mill', title: '1. Vlakken Z+1,0 → Z0,0', subtitle: '1 vaste richting (meelopend), geen teruggaande strepen' },
  { num: 2, key: 'outer_perimeter_rough', title: '2. Omtrek ruwfrezen (+0,2 mm)', subtitle: 'Volle snijvoeding, veilig boven klembekken' },
  { num: 3, key: 'outer_perimeter_finish', title: '3. Omtrek nafrezen (0,0 mm)', subtitle: 'Lagere voeding (0,65×), contour met RL/RR - TNC rekent met R + DR' },
  { num: 4, key: 'contours_rough_finish', title: '4. Contouren (+0,2 → 0,0 mm)', subtitle: 'Open contouren, schouders & eilanden ruw + na' },
  { num: 5, key: 'pockets_rough_finish', title: '5. Kamers (+0,2 → 0,0 mm)', subtitle: 'Helix/adaptief ruw + pocket-nafrees met wandgang (blijft altijd binnen de kamer)' },
  { num: 6, key: 'hole_sequence', title: '6. Centreren, boren, ruimen & tappen', subtitle: 'Gegroepeerd per gereedschap, peck > 3×D, star tappen' },
  { num: 7, key: 'chamfer_all', title: '7. Alles chamferen', subtitle: '90° afschuinfrees, tip-offset ≥ 1,2 mm & wandvrijloop' },
]

function highlightNcLine(line: string): string {
  const t = line.trim()
  if (/^\d+\s*;/.test(t) || t.startsWith(';') || t.startsWith('(') || t.startsWith('%')) return 'text-slate-400 italic'
  if (/\b(BEGIN PGM|END PGM|BLK FORM|O\d+)\b/.test(line)) return 'text-sky-300 font-semibold'
  if (/\b(TOOL CALL|M06|G54|G43|M29)\b/.test(line)) return 'text-amber-300 font-semibold'
  if (/\b(CYCL DEF|CYCL CALL|G81|G83|G84|M30)\b/.test(line)) return 'text-emerald-300 font-semibold'
  if (/^\s+Q\d+=/.test(line)) return 'text-cyan-200'
  return 'text-slate-100'
}

interface Props {
  jobId: string
  version?: number
  profiles: MachineProfile[]
  health: Record<CAMBackendId, CAMHealthStatus> | null
  onRunFinished?: () => void
}

export default function CamSopPanel({ jobId, version, profiles, health, onRunFinished }: Props) {
  const [recipes, setRecipes] = useState<SOPRecipe[]>([])
  const [sopId, setSopId] = useState<string>('')
  const [profileId, setProfileId] = useState<string>('')
  const [setupIndex, setSetupIndex] = useState<number>(1)
  const [clampBiteMm, setClampBiteMm] = useState<number>(4.0)
  const [stepEnabled, setStepEnabled] = useState<Record<string, boolean>>({
    face_mill: true,
    outer_perimeter_rough: true,
    outer_perimeter_finish: true,
    contours_rough_finish: true,
    pockets_rough_finish: true,
    hole_sequence: true,
    chamfer_all: true,
  })

  const [plan, setPlan] = useState<SOPExecutionPlan | null>(null)
  const [runs, setRuns] = useState<SOPRunHistoryItem[]>([])
  const [previewBusy, setPreviewBusy] = useState(false)
  const [runBusy, setRunBusy] = useState<'freecad_headless' | 'fusion_bridge' | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [ncPreview, setNcPreview] = useState<{ filename: string; code: string; url: string } | null>(null)

  useEffect(() => {
    api
      .listCamSops()
      .then((res) => setRecipes(res.recipes))
      .catch((e: Error) => setErr(`SOP-recepten laden mislukt: ${e.message}`))
  }, [])

  useEffect(() => {
    if (profiles.length && !profileId) {
      setProfileId(profiles[0].id)
    }
  }, [profiles, profileId])

  const loadRuns = useCallback(() => {
    api.listCamSopRuns(jobId).then(setRuns).catch(() => setRuns([]))
  }, [jobId])

  const loadPreview = useCallback(async () => {
    setPreviewBusy(true)
    setErr(null)
    try {
      const res = await api.previewCamSop(jobId, {
        sop_id: sopId || null,
        setup_index: setupIndex,
        clamp_bite_mm: clampBiteMm,
        machine_profile_id: profileId || null,
        step_overrides: stepEnabled,
      })
      setPlan(res.plan)
      if (!sopId && res.plan.sop_id) setSopId(res.plan.sop_id)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setPreviewBusy(false)
    }
  }, [jobId, sopId, setupIndex, clampBiteMm, profileId, stepEnabled])

  useEffect(() => {
    setNcPreview(null)
    loadRuns()
  }, [jobId, version, loadRuns])

  useEffect(() => {
    const t = window.setTimeout(() => {
      void loadPreview()
    }, 120)
    return () => window.clearTimeout(t)
  }, [loadPreview])

  // Poll while any Fusion / FreeCAD SOP run is still QUEUED or RUNNING
  useEffect(() => {
    const active = runs.some((r) => r.status === 'QUEUED' || r.status === 'RUNNING')
    if (!active) return
    const id = window.setInterval(loadRuns, 2500)
    return () => window.clearInterval(id)
  }, [runs, loadRuns])

  const opsByStep = useMemo(() => {
    const map: Record<number, SOPOperation[]> = {}
    for (const op of plan?.operations ?? []) {
      ;(map[op.sop_step] ??= []).push(op)
    }
    return map
  }, [plan])

  const onRun = async (backend: 'freecad_headless' | 'fusion_bridge') => {
    setRunBusy(backend)
    setErr(null)
    try {
      const res = await api.runCamSop(jobId, {
        backend,
        sop_id: sopId || null,
        setup_index: setupIndex,
        clamp_bite_mm: clampBiteMm,
        machine_profile_id: profileId || null,
        step_overrides: stepEnabled,
      })
      setPlan(res.execution_plan)
      loadRuns()
      onRunFinished?.()
      if (res.cam_result.status === 'FAILED' && res.cam_result.error_message) {
        setErr(res.cam_result.error_message)
      } else if (res.nc_download_url && res.cam_result.nc_filename) {
        void openNcPreview(res.nc_download_url, res.cam_result.nc_filename)
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setRunBusy(null)
    }
  }

  const openNcPreview = async (url: string, filename: string) => {
    try {
      const resp = await fetch(`${url}${url.includes('?') ? '&' : '?'}inline=true`)
      if (!resp.ok) return
      const code = await resp.text()
      setNcPreview({ filename, code, url })
    } catch {
      /* ignore */
    }
  }

  const fcOnline = Boolean(health?.freecad_headless?.available)
  const f360Online = Boolean(health?.fusion_bridge?.available)

  return (
    <div className="space-y-3">
      {/* Recipe, Machine & Clamp Bite Controls */}
      <div className="grid gap-2 rounded-md border border-slate-800 bg-slate-950/70 p-2.5 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block">
          <span className="field-label">SOP-Recept (data/cam_sops/)</span>
          <select
            className="sel-input w-full"
            value={sopId}
            onChange={(e) => setSopId(e.target.value)}
          >
            {recipes.map((r) => (
              <option key={r.sop_id} value={r.sop_id}>
                {r.name}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <span className="field-label">Machineprofiel</span>
          <select
            className="sel-input w-full"
            value={profileId}
            onChange={(e) => setProfileId(e.target.value)}
          >
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.file_extension})
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <span className="field-label">Opspanning (Setup)</span>
          <select
            className="sel-input w-full"
            value={setupIndex}
            onChange={(e) => {
              const next = Number(e.target.value)
              setSetupIndex(next)
              setClampBiteMm(next >= 2 ? 0.0 : 4.0)
            }}
          >
            <option value={1}>Op 1 (Machineklem)</option>
            <option value={2}>Op 2 (Softjaws / Opspanplaat)</option>
            <option value={3}>Op 3 (Nabewerking)</option>
          </select>
        </label>

        <label className="block">
          <span className="field-label">Klemhoogte clamp_bite (mm)</span>
          <div className="flex items-center gap-1.5">
            <input
              type="number"
              min={0}
              max={30}
              step={0.5}
              className="num-input w-24"
              value={clampBiteMm}
              onChange={(e) => setClampBiteMm(Math.max(0, Number(e.target.value)))}
            />
            {plan && (
              <span
                className="rounded border border-sky-800 bg-sky-950/60 px-1.5 py-0.5 font-mono text-[10px] text-sky-200"
                title="Veilige maximale omtrekdiepte boven klembekken"
              >
                Max Z {plan.max_safe_perimeter_z_mm.toFixed(1)}
              </span>
            )}
          </div>
        </label>
      </div>

      {/* Warnings & Safety Rules */}
      {plan && plan.warnings.length > 0 && (
        <ul className="space-y-1 rounded-md border border-amber-700/70 bg-amber-950/30 px-3 py-2 text-xs text-amber-200">
          {plan.warnings.map((w, i) => (
            <li key={i}>⚠ {w}</li>
          ))}
        </ul>
      )}

      {err && (
        <div className="rounded-md border border-rose-700 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">{err}</div>
      )}

      {/* Visual 7-Step SOP Checklist & Live Operations */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-[11px] text-slate-400">
          <span className="font-semibold uppercase tracking-wider text-slate-300">
            Vaste 7-Staps Werkplaatsvolgorde ({plan?.operations.length ?? 0} operaties)
          </span>
          {previewBusy && <span className="text-sky-300">Plan herberekenen…</span>}
        </div>

        <div className="divide-y divide-slate-800/90 rounded-md border border-slate-800 bg-slate-950/60">
          {SEVEN_STEPS.map((st) => {
            const ops = opsByStep[st.num] ?? []
            const checked = stepEnabled[st.key] ?? true
            return (
              <div key={st.key} className="p-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="flex cursor-pointer items-center gap-2 text-xs">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => setStepEnabled((prev) => ({ ...prev, [st.key]: e.target.checked }))}
                    />
                    <span className={`font-semibold ${checked ? 'text-slate-100' : 'text-slate-500 line-through'}`}>
                      {st.title}
                    </span>
                    <span className="hidden text-[11px] text-slate-400 sm:inline">— {st.subtitle}</span>
                  </label>
                  <span
                    className={`rounded-full px-2 py-0.5 font-mono text-[10px] ${
                      !checked
                        ? 'bg-slate-800 text-slate-500'
                        : ops.length > 0
                          ? 'bg-emerald-950/70 text-emerald-300'
                          : 'bg-slate-800/80 text-slate-400'
                    }`}
                  >
                    {!checked ? 'Uit' : ops.length > 0 ? `${ops.length} op(s)` : 'n.v.t.'}
                  </span>
                </div>

                {ops.length > 0 && (
                  <div className="mt-2 space-y-1 pl-5">
                    {ops.map((op) => {
                      const isFinish = op.sub_phase.endsWith('_finish')
                      const isTap = op.sub_phase === 'hole_tap'
                      return (
                        <div
                          key={op.op_index}
                          className="flex flex-wrap items-center justify-between gap-2 rounded border border-slate-800/80 bg-slate-900/60 px-2 py-1 text-[11px]"
                        >
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-mono font-semibold text-sky-300">{op.op_name}</span>
                            <span
                              className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                                op.is_placeholder_tool
                                  ? 'bg-amber-950 text-amber-300'
                                  : 'bg-slate-800 text-slate-200'
                              }`}
                            >
                              T{op.tool_number} Ø{op.tool_diameter_mm} ({op.tool_id})
                            </span>
                            {op.radial_stock_mm > 0 && (
                              <span className="rounded bg-amber-950/70 px-1.5 py-0.5 font-mono text-[10px] text-amber-200">
                                +{op.radial_stock_mm} mm overmaat
                              </span>
                            )}
                            {isFinish && (
                              <span className="rounded bg-emerald-950/70 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                                0,0 mm · {String(op.params.cutter_comp ?? 'wear')}
                              </span>
                            )}
                            {isTap && (
                              <span className="rounded bg-violet-950/70 px-1.5 py-0.5 font-mono text-[10px] text-violet-200">
                                {String(op.params.thread_spec ?? 'Tap')} (P={String(op.params.pitch_mm ?? '')})
                              </span>
                            )}
                            {op.sub_phase === 'chamfer_all' && (
                              <span className="rounded bg-cyan-950/70 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                                {String(op.params.chamfer_width_mm ?? 0.4)}×45° · tip-offset {String(op.params.tip_offset_mm ?? 1.5)} mm
                              </span>
                            )}
                          </div>
                          <div className="flex items-center gap-2 font-mono text-[11px] text-slate-300">
                            <span>
                              Z {op.z_top_mm.toFixed(1)}→{op.z_bottom_mm.toFixed(1)}
                            </span>
                            <span className="text-slate-400">S{op.rpm}</span>
                            <span className={isFinish ? 'font-semibold text-cyan-300' : 'text-slate-100'}>
                              F{op.feed_mm_min.toFixed(0)}
                            </span>
                          </div>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </div>

      {/* 2 Prominent Dispatch Buttons: FreeCAD 1.1 Headless & Fusion 360 Bridge */}
      <div className="grid gap-2 sm:grid-cols-2">
        <button
          type="button"
          className="btn btn-primary flex items-center justify-center gap-2 py-2.5 text-xs font-semibold"
          disabled={runBusy !== null || !plan || plan.operations.length === 0}
          onClick={() => void onRun('freecad_headless')}
        >
          <span>{runBusy === 'freecad_headless' ? 'FreeCAD 1.1 draait 7-staps SOP…' : '⚙ Genereer in FreeCAD (Headless)'}</span>
          <span
            className={`rounded-full px-1.5 py-0.5 text-[10px] ${
              fcOnline ? 'bg-emerald-950/80 text-emerald-300' : 'bg-slate-800 text-slate-400'
            }`}
          >
            {fcOnline ? `v${health?.freecad_headless?.version ?? '1.1'}` : 'Offline'}
          </span>
        </button>

        <button
          type="button"
          className="btn flex items-center justify-center gap-2 border-sky-600/80 bg-sky-950/40 py-2.5 text-xs font-semibold text-sky-100 hover:bg-sky-900/50"
          disabled={runBusy !== null || !plan || plan.operations.length === 0}
          onClick={() => void onRun('fusion_bridge')}
        >
          <span>{runBusy === 'fusion_bridge' ? 'Naar Fusion 360 wachtrij…' : '☁ Genereer in Fusion (.f3d)'}</span>
          <span
            className={`rounded-full px-1.5 py-0.5 text-[10px] ${
              f360Online ? 'bg-emerald-950/80 text-emerald-300' : 'bg-amber-950/80 text-amber-200'
            }`}
          >
            {f360Online ? 'Online' : 'Wachtrij'}
          </span>
        </button>
      </div>

      {/* Inline NC Preview */}
      {ncPreview && (
        <div className="rounded-md border border-slate-700 bg-slate-950 p-2.5">
          <div className="mb-1.5 flex items-center justify-between text-xs">
            <span className="font-mono font-semibold text-sky-300">{ncPreview.filename}</span>
            <div className="flex gap-1.5">
              <a className="btn btn-primary text-[11px]" href={ncPreview.url} download={ncPreview.filename}>
                Download NC
              </a>
              <button className="btn text-[11px]" onClick={() => setNcPreview(null)}>
                Sluiten
              </button>
            </div>
          </div>
          <pre className="scroll-thin max-h-64 overflow-auto font-mono text-[11px] leading-relaxed">
            {ncPreview.code.split('\n').map((ln, idx) => (
              <div key={idx} className={highlightNcLine(ln)}>
                {ln}
              </div>
            ))}
          </pre>
        </div>
      )}

      {/* Prior SOP Runs Table */}
      {runs.length > 0 && (
        <div className="space-y-1.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Eerdere 7-Staps SOP Runs ({runs.length})
          </div>
          <div className="divide-y divide-slate-800 rounded-md border border-slate-800 bg-slate-950/50 text-xs">
            {runs.map((r) => (
              <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 px-2.5 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      r.status === 'COMPLETED'
                        ? 'bg-emerald-950 text-emerald-300'
                        : r.status === 'FAILED'
                          ? 'bg-rose-950 text-rose-300'
                          : 'bg-amber-950 text-amber-200'
                    }`}
                  >
                    {r.status}
                  </span>
                  <span className="font-semibold text-slate-200">
                    {r.backend === 'freecad_headless' ? 'FreeCAD 1.1' : 'Fusion 360'}
                  </span>
                  <span className="font-mono text-[11px] text-slate-400">
                    {r.sop_id} · Op {r.setup_index} · klem {r.clamp_bite_mm} mm
                  </span>
                  {fmtCamTime(r.completed_at ?? r.created_at) && (
                    <span
                      className="font-mono text-[11px] text-sky-300"
                      title={r.completed_at ? 'Klaar op' : 'Gestart op'}
                    >
                      🕒 {fmtCamTime(r.completed_at ?? r.created_at)}
                    </span>
                  )}
                  {r.error_message && <span className="text-[11px] text-rose-300">{r.error_message}</span>}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {r.project_download_url && r.project_filename && (
                    <a
                      className="btn text-[11px]"
                      href={r.project_download_url}
                      download={stampedFilename(r.project_filename, r.completed_at ?? r.created_at)}
                    >
                      Download {r.project_filename.endsWith('.f3d') ? '.f3d' : '.FCStd'}
                    </a>
                  )}
                  {r.nc_download_url && r.nc_filename && (
                    <>
                      <button
                        className="btn text-[11px]"
                        onClick={() => void openNcPreview(r.nc_download_url!, r.nc_filename!)}
                      >
                        Bekijk NC
                      </button>
                      <a className="btn btn-primary text-[11px]" href={r.nc_download_url} download={r.nc_filename}>
                        {r.nc_filename}
                      </a>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
