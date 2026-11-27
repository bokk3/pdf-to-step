import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  type LatheProfile,
  type NCProgramResult,
  type PartSpecV3,
  type ProfileValidationResult,
  type TurningNCResult,
  type TurnMillSetupPlan,
} from '../api/client'
import type { JobDetail } from '../types/partSpec'
import RevolveProfilePreview from './RevolveProfilePreview'

const STEPPED_SHAFT_PRESET: PartSpecV3 = {
  schema_version: '3.0',
  part_name: 'DriveShaft_20g6',
  material: '42CrMo4',
  general_tolerance: 'ISO 2768-mK',
  stock: { stock_type: 'cylinder', outer_diameter_mm: 35, length_mm: 110 },
  revolve_profile: {
    od_vertices: [
      { r_mm: 10, z_mm: 0, edge_break_kind: 'chamfer', edge_break_mm: 1.5 },
      { r_mm: 10, z_mm: -40, iso_fit: 'g6', roughness_ra: 0.8, runout_tol_mm: 0.015 },
      { r_mm: 15, z_mm: -40 },
      { r_mm: 15, z_mm: -80 },
    ],
    id_vertices: [],
    datum_axis_ref: 'A',
  },
  turn_grooves: [{ id: 'grv_1', location: 'od', z_start_mm: -37, width_mm: 2.5, depth_mm: 1.2 }],
  turn_threads: [
    {
      id: 'thr_1',
      location: 'od',
      thread_spec: 'M20x1.5',
      nominal_diameter_mm: 20,
      pitch_mm: 1.5,
      z_start_mm: 0,
      z_end_mm: -22,
      thread_class: '6g',
    },
  ],
  polar_patterns: [],
  wrench_flats: [{ id: 'flat_1', kind: 'two_flats', across_flats_mm: 17, z_start_mm: -50, z_end_mm: -75 }],
}

const WHEEL_HUB_PRESET: PartSpecV3 = {
  schema_version: '3.0',
  part_name: 'WheelHub_5x112',
  material: 'AlMgSi1 (6082-T6)',
  general_tolerance: 'ISO 2768-mK',
  stock: { stock_type: 'tube', outer_diameter_mm: 160, inner_diameter_mm: 60, length_mm: 65 },
  revolve_profile: {
    od_vertices: [
      { r_mm: 50, z_mm: 0 },
      { r_mm: 50, z_mm: -12 },
      { r_mm: 75, z_mm: -12 },
      { r_mm: 75, z_mm: -32 },
    ],
    id_vertices: [
      { r_mm: 33.3, z_mm: 0, iso_fit: 'H7', roughness_ra: 0.8 },
      { r_mm: 33.3, z_mm: -32 },
    ],
    datum_axis_ref: 'A',
  },
  turn_grooves: [],
  turn_threads: [],
  polar_patterns: [
    {
      id: 'pat_5x112',
      orientation: 'axial',
      face: 'front',
      count: 5,
      pcd_mm: 112,
      z_mm: -12,
      feature: { feature_type: 'hole', diameter_mm: 12.5, through_all: true, thread_spec: 'M14x1.5' },
    },
  ],
  wrench_flats: [],
}

function highlightTurningLine(line: string): string {
  const t = line.trim()
  if (t.startsWith('(') || t === '%') return 'text-slate-400 italic'
  if (/^O\d+/.test(t)) return 'text-sky-300 font-semibold'
  if (/\b(G50|G96|G97|T\d{4})\b/.test(t)) return 'text-amber-300 font-semibold'
  if (/\b(G70|G71|G74|G75|G76|M30)\b/.test(t)) return 'text-emerald-300 font-semibold'
  if (/^N\d+/.test(t)) return 'text-cyan-200'
  return 'text-slate-100'
}

/** Compact sidebar launcher for v4.5 Turn-Mill rotational PDFs & 1-click presets. */
export function TurnMillUploadCard({ onUploaded }: { onUploaded: (jobId: string) => void }) {
  const pdfRef = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  async function launchPreset(preset: PartSpecV3, label: string) {
    setErr(null)
    setBusy(label)
    try {
      const res = await api.createTurnMillJob(preset, 'lathe_fanuc_2ax')
      onUploaded(res.job_id)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  async function uploadPdf(files: FileList | null) {
    const file = files?.[0]
    if (!file) return
    setErr(null)
    setBusy(file.name)
    try {
      const res = await api.uploadTurnMillPdf(file, 'lathe_fanuc_2ax')
      onUploaded(res.job_id)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
      if (pdfRef.current) pdfRef.current.value = ''
    }
  }

  return (
    <section className="rounded-lg border border-cyan-800/70 bg-cyan-950/20 p-2.5 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-cyan-200">
          Draai-Frees / Rotatie
        </span>
        <span className="rounded border border-cyan-700/70 bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-medium text-cyan-200">
          v4.5
        </span>
      </div>
      <p className="text-[11px] leading-snug text-slate-400">
        Assen, bussen &amp; flenzen: <span className="text-slate-200">revolve()</span> STEP, staf-zaagadvies &amp; ISO draai-NC (<code className="text-cyan-300">G50/G96/G71/G76</code>).
      </p>
      <div className="grid grid-cols-2 gap-1.5">
        <button
          type="button"
          className="btn justify-center text-[11px]"
          disabled={!!busy}
          onClick={() => void launchPreset(STEPPED_SHAFT_PRESET, 'Getrapte as')}
        >
          As Ø20 g6
        </button>
        <button
          type="button"
          className="btn justify-center text-[11px]"
          disabled={!!busy}
          onClick={() => void launchPreset(WHEEL_HUB_PRESET, 'Velgnaaf 5×112')}
        >
          Naaf 5×112
        </button>
      </div>
      <button
        type="button"
        className="btn w-full justify-center border-cyan-800 text-cyan-200"
        disabled={!!busy}
        onClick={() => pdfRef.current?.click()}
      >
        {busy ? `Verwerken (${busy})…` : 'Upload rotatie-PDF'}
      </button>
      <input
        ref={pdfRef}
        type="file"
        accept="application/pdf,.pdf"
        className="hidden"
        onChange={(e) => void uploadPdf(e.target.files)}
      />
      {err && <div className="text-[11px] text-rose-400">{err}</div>}
    </section>
  )
}

interface PanelProps {
  job: JobDetail
  onCompiled?: () => void
}

/** v4.5 Agent 32: Multi-process Op 1 Turning / Op 2 Milling setup, bar-stock advice, live profile editor & ISO Turning NC. */
export default function TurnMillSetupPanel({ job, onCompiled }: PanelProps) {
  const [lathes, setLathes] = useState<LatheProfile[]>([])
  const [latheId, setLatheId] = useState<string>('lathe_fanuc_2ax')
  const [spec, setSpec] = useState<PartSpecV3 | null>(null)
  const [validation, setValidation] = useState<ProfileValidationResult | null>(null)
  const [setupPlan, setSetupPlan] = useState<TurnMillSetupPlan | null>(null)
  const [hasOp2Spec, setHasOp2Spec] = useState<boolean>(false)
  const [turnNc, setTurnNc] = useState<TurningNCResult | null>(null)
  const [op2Nc, setOp2Nc] = useState<NCProgramResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [compiling, setCompiling] = useState(false)
  const [generatingNc, setGeneratingNc] = useState(false)
  const [generatingOp2, setGeneratingOp2] = useState(false)
  const [copied, setCopied] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const loadState = useCallback(() => {
    setLoading(true)
    setErr(null)
    Promise.all([api.getTurnMillState(job.job_id), api.getLathes()])
      .then(([st, latLib]) => {
        setSpec(st.part_spec_v3)
        setValidation(st.validation)
        setSetupPlan(st.setup_plan)
        setHasOp2Spec(st.has_op2_milling_spec)
        setLathes(latLib.profiles)
        if (st.setup_plan?.lathe_profile_id) setLatheId(st.setup_plan.lathe_profile_id)
      })
      .catch((e: unknown) => setErr(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false))
  }, [job.job_id])

  useEffect(() => {
    setTurnNc(null)
    setOp2Nc(null)
    loadState()
  }, [loadState])

  const selectedLathe = lathes.find((l) => l.id === latheId) ?? lathes[0] ?? null

  const updateVertex = (side: 'od_vertices' | 'id_vertices', idx: number, field: 'r_mm' | 'z_mm', val: number) => {
    if (!spec?.revolve_profile || Number.isNaN(val)) return
    const nextChain = spec.revolve_profile[side].map((v, i) => (i === idx ? { ...v, [field]: val } : v))
    const nextSpec: PartSpecV3 = {
      ...spec,
      revolve_profile: { ...spec.revolve_profile, [side]: nextChain },
    }
    setSpec(nextSpec)
  }

  const handleCompile = async (overrideLatheId?: string) => {
    if (!spec) return
    const targetLathe = overrideLatheId ?? latheId
    setCompiling(true)
    setErr(null)
    try {
      const res = await api.compileTurnMill(job.job_id, spec, targetLathe)
      setSpec(res.part_spec_v3)
      setValidation(res.validation)
      setSetupPlan(res.setup_plan)
      setHasOp2Spec(res.has_op2_milling_spec)
      onCompiled?.()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setCompiling(false)
    }
  }

  const handleGenerateTurningNc = async () => {
    setGeneratingNc(true)
    setErr(null)
    try {
      const res = await api.generateTurnMillNc(job.job_id, {
        lathe_profile_id: latheId,
        pgm_number: '2045',
      })
      setTurnNc(res)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setGeneratingNc(false)
    }
  }

  const handleGenerateOp2Mill = async () => {
    setGeneratingOp2(true)
    setErr(null)
    try {
      const res = await api.generateNc(job.job_id, {
        setup_index: 1,
        machine_profile_id: 'hh_tnc640_5ax',
        allow_placeholder_tools: true,
      })
      setOp2Nc(res)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setGeneratingOp2(false)
    }
  }

  if (loading && !spec) {
    return <section className="panel p-4 text-xs text-slate-400">Turn-Mill profiel laden…</section>
  }
  if (!spec) {
    return <section className="panel p-4 text-xs text-rose-300">{err ?? 'Geen Turn-Mill profiel gevonden.'}</section>
  }

  const bar = setupPlan?.bar_stock

  return (
    <div className="space-y-3">
      {/* Live synchronized 2D (R,Z) section + 2D (X,Y) front view */}
      <RevolveProfilePreview
        spec={spec}
        validation={validation}
        chuckGripMm={selectedLathe?.default_chuck_grip_mm ?? 25}
        faceAllowanceMm={selectedLathe?.default_face_allowance_mm ?? 1}
      />

      {/* Multi-process Turn-Mill SetupPlan & Bar-Stock Advisor */}
      <section className="panel space-y-3 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              Multi-Proces Turn-Mill SetupPlan &amp; Staf-Zaagadvies
            </h3>
            <p className="text-xs text-slate-400">
              Kies tussen gescheiden machinepark (Route A: Op 1 Draaien → Op 2 Frezen) of C/Y-as Turn-Mill centrum (Route B).
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              className="sel-input"
              value={latheId}
              onChange={(e) => {
                setLatheId(e.target.value)
                void handleCompile(e.target.value)
              }}
            >
              {lathes.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name} (G50 ≤ {Math.min(l.max_rpm, l.chuck_max_rpm)} RPM)
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn"
              disabled={compiling}
              onClick={() => void handleCompile()}
            >
              {compiling ? 'Hercompileren…' : 'Valideer & Hercompileer STEP'}
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={generatingNc}
              onClick={() => void handleGenerateTurningNc()}
            >
              {generatingNc ? 'ISO Draai-NC…' : 'Genereer ISO Draai-NC (Op 1)'}
            </button>
            {hasOp2Spec && (
              <button
                type="button"
                className="btn border-indigo-700 text-indigo-200"
                disabled={generatingOp2}
                onClick={() => void handleGenerateOp2Mill()}
              >
                {generatingOp2 ? 'Op 2 Frezen…' : 'Op 2 Heidenhain Frees-NC'}
              </button>
            )}
          </div>
        </div>

        {err && (
          <div className="rounded border border-rose-800 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {err}
          </div>
        )}

        {/* Bar / Tube stock saw-cut summary */}
        {bar && (
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5">
              <div className="field-label">Ruwmateriaal ({bar.stock_type === 'tube' ? 'Buis' : 'Rondstaf'})</div>
              <div className="font-mono text-sm font-semibold text-amber-200">
                Ø{bar.raw_od_mm} {bar.raw_id_mm > 0 ? `× Ø${bar.raw_id_mm}` : ''} mm
              </div>
              <div className="text-[11px] text-slate-400">
                {bar.bar_feeder_compatible ? '✓ Geschikt voor stangenlader' : 'Zaagstuk / klauwplaat'}
              </div>
            </div>
            <div className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5">
              <div className="field-label">Zaagmaat (L_saw)</div>
              <div className="font-mono text-sm font-semibold text-sky-200">{bar.saw_length_mm} mm</div>
              <div className="text-[11px] text-slate-400">
                L{bar.finished_length_mm} + {bar.face_allowance_mm} vlak + {bar.chuck_grip_mm} klauw + {bar.parting_blade_mm} afst.
              </div>
            </div>
            <div className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5">
              <div className="field-label">Gewicht (Ruw → Gereed)</div>
              <div className="font-mono text-sm font-semibold text-slate-100">
                {bar.raw_mass_kg.toFixed(2)} → {bar.finished_mass_kg.toFixed(2)} kg
              </div>
              <div className="text-[11px] text-slate-400">{spec.material}</div>
            </div>
            <div className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5">
              <div className="field-label">Procesroute</div>
              <div className="text-sm font-semibold text-emerald-300">
                {setupPlan?.route === 'integrated_turn_mill'
                  ? 'Route B · Turn-Mill (C/Y-as)'
                  : setupPlan?.route === 'split_lathe_then_mill'
                    ? 'Route A · Draaibank → Frees'
                    : 'Puur draaiwerk'}
              </div>
              {setupPlan?.requires_op1b_flip && (
                <div className="text-[11px] text-amber-300">⚠ Op 1B omspannen vereist</div>
              )}
            </div>
          </div>
        )}

        {/* Multi-process steps */}
        {setupPlan && (
          <div className="grid gap-2 md:grid-cols-2">
            {setupPlan.steps.map((st) => (
              <div key={st.op_code} className="rounded-md border border-slate-800 bg-slate-950/70 p-2.5 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-bold text-sky-300">
                    {st.op_code} · {st.process.toUpperCase()}
                  </span>
                  <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-300">
                    {st.machine_type}
                  </span>
                </div>
                <p className="text-xs text-slate-200">{st.description}</p>
                <div className="text-[11px] text-slate-400">Opspanning: {st.workholding}</div>
                <ul className="list-disc pl-4 text-[11px] text-slate-300 space-y-0.5">
                  {st.operations.map((op, idx) => (
                    <li key={idx}>{op}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}

        {/* Quick OD/ID (R, Z) Profile Vertex Editor */}
        {spec.revolve_profile && (
          <details className="rounded-md border border-slate-800 bg-slate-950/50 p-2">
            <summary className="cursor-pointer text-xs font-medium text-slate-300">
              Profielpunten bewerken (CAD Radius R vs. Draaibank Diameter X=2·R)
            </summary>
            <div className="mt-2 grid gap-3 md:grid-cols-2">
              {(['od_vertices', 'id_vertices'] as const).map((side) => {
                const chain = spec.revolve_profile![side]
                if (!chain.length) return null
                return (
                  <div key={side} className="space-y-1">
                    <div className="text-[11px] font-semibold uppercase text-slate-400">
                      {side === 'od_vertices' ? 'Buitencontour (OD)' : 'Binnencontour (ID)'}
                    </div>
                    <table className="w-full text-left font-mono text-[11px]">
                      <thead>
                        <tr className="text-slate-500">
                          <th className="py-0.5">#</th>
                          <th className="py-0.5">R (CAD)</th>
                          <th className="py-0.5">X=2R (NC)</th>
                          <th className="py-0.5">Z (mm)</th>
                          <th className="py-0.5">Passing</th>
                        </tr>
                      </thead>
                      <tbody>
                        {chain.map((v, idx) => (
                          <tr key={idx} className="border-t border-slate-800/80">
                            <td className="py-1 text-slate-500">{idx}</td>
                            <td className="py-1 pr-1">
                              <input
                                type="number"
                                step="0.1"
                                min="0"
                                className="num-input w-20"
                                value={v.r_mm}
                                onChange={(e) => updateVertex(side, idx, 'r_mm', Number(e.target.value))}
                              />
                            </td>
                            <td className="py-1 pr-2 text-emerald-300">Ø{(v.r_mm * 2).toFixed(2)}</td>
                            <td className="py-1 pr-1">
                              <input
                                type="number"
                                step="0.5"
                                className="num-input w-20"
                                value={v.z_mm}
                                onChange={(e) => updateVertex(side, idx, 'z_mm', Number(e.target.value))}
                              />
                            </td>
                            <td className="py-1 text-rose-300">{v.iso_fit || '—'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )
              })}
            </div>
          </details>
        )}

        {/* Op 1 ISO Turning NC Preview */}
        {turnNc && (
          <div className="space-y-2 rounded-md border border-slate-700 bg-slate-950 p-3">
            <div className="rounded border border-amber-600/80 bg-amber-950/40 px-3 py-2 text-xs text-amber-200">
              <strong>DRAFT SIMULATOR SKELETON (ISO DRAAIEN):</strong> Geverifieerd met verplichte{' '}
              <code className="font-mono font-bold text-amber-100">G50 S{turnNc.max_css_rpm}</code> vóór elke{' '}
              <code className="font-mono">G96</code> en diameter-programmering <code className="font-mono">X = 2 × R</code>.
              Nooit zonder simulatie op de draaibank starten!
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-mono text-slate-300">
                {turnNc.filename} · {turnNc.machine_name} · {turnNc.line_count} regels
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    void navigator.clipboard.writeText(turnNc.code)
                    setCopied(true)
                    window.setTimeout(() => setCopied(false), 1500)
                  }}
                >
                  {copied ? '✓ Gekopieerd' : 'Kopieer G-code'}
                </button>
                {turnNc.download_url && (
                  <a className="btn btn-primary" href={turnNc.download_url}>
                    Download {turnNc.filename}
                  </a>
                )}
              </div>
            </div>
            <pre className="scroll-thin max-h-72 overflow-auto rounded bg-slate-900/90 p-2.5 font-mono text-[11px] leading-relaxed">
              {turnNc.code.split('\n').map((ln, idx) => (
                <div key={idx} className={highlightTurningLine(ln)}>
                  <span className="mr-3 inline-block w-7 select-none text-right text-slate-600">{idx + 1}</span>
                  {ln}
                </div>
              ))}
            </pre>
          </div>
        )}

        {/* Optional Op 2 Heidenhain Milling NC Preview */}
        {op2Nc && (
          <div className="space-y-2 rounded-md border border-indigo-800/70 bg-slate-950 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-mono text-indigo-200">
                Op 2 Frezen · {op2Nc.filename} ({op2Nc.machine_name}, {op2Nc.line_count} regels)
              </span>
              <a className="btn btn-primary" href={op2Nc.download_url}>
                Download {op2Nc.filename}
              </a>
            </div>
            <pre className="scroll-thin max-h-56 overflow-auto rounded bg-slate-900/90 p-2.5 font-mono text-[11px] leading-relaxed text-slate-200">
              {op2Nc.code}
            </pre>
          </div>
        )}
      </section>
    </div>
  )
}
