import { useCallback, useEffect, useState } from 'react'
import {
  api,
  type CAMBackendId,
  type CAMHealthStatus,
  type CAMRecommendation,
  type CAMTaskRecord,
  type MachineProfile,
} from '../api/client'
import { navigate } from '../router'
import { fmtCamTime, stampedFilename } from '../lib/camTime'
import CamSopPanel from './CamSopPanel'

const TIER_META: Record<CAMBackendId, { label: string; short: string; desc: string }> = {
  cycle_template: {
    label: 'Tier 1 · Cyclus-Templates',
    short: 'Tier 1 (Jinja2)',
    desc: 'Deterministische Heidenhain CYCL DEF / ISO G-code (< 0,5 s)',
  },
  freecad_headless: {
    label: 'Tier 2 · FreeCAD 1.1 Headless',
    short: 'Tier 2 (FreeCAD)',
    desc: 'Vrije contouren, Adaptive Clearing & 3D OpenCAMLib (.FCStd + NC)',
  },
  fusion_bridge: {
    label: 'Tier 3 · Fusion 360 Bridge',
    short: 'Tier 3 (Fusion)',
    desc: 'XCAF STEP -> .f3dhsm-template -> bewerkbare .f3d + post-process',
  },
}

function fmtCycle(sec: number | null): string {
  if (sec === null || sec === undefined) return '—'
  const m = Math.floor(sec / 60)
  const s = Math.round(sec % 60)
  return m > 0 ? `${m}m ${s}s` : `${s}s`
}

function highlightNcLine(line: string): string {
  const t = line.trim()
  if (/^\d+\s*;/.test(t) || t.startsWith(';') || t.startsWith('(') || t.startsWith('%')) return 'text-slate-400 italic'
  if (/\b(BEGIN PGM|END PGM|BLK FORM|O\d+)\b/.test(line)) return 'text-sky-300 font-semibold'
  if (/\b(TOOL CALL|PLANE SPATIAL|PLANE RESET|M06|G54|G43)\b/.test(line)) return 'text-amber-300 font-semibold'
  if (/\b(CYCL DEF|CYCL CALL|CALL LBL|LBL|G81|G83|G84|M30)\b/.test(line)) return 'text-emerald-300 font-semibold'
  if (/^\s+Q\d+=/.test(line)) return 'text-cyan-200'
  return 'text-slate-100'
}

/** v3.5 Agent 24: Unified 3-Tier CAM Studio (Tier 1 Cycles + Tier 2 FreeCAD + Tier 3 Fusion Bridge). */
export default function CamOrchestratorPanel({ jobId, version }: { jobId: string; version?: number }) {
  const [health, setHealth] = useState<Record<CAMBackendId, CAMHealthStatus> | null>(null)
  const [rec, setRec] = useState<CAMRecommendation | null>(null)
  const [profiles, setProfiles] = useState<MachineProfile[]>([])
  const [templates, setTemplates] = useState<string[]>([])
  const [tasks, setTasks] = useState<CAMTaskRecord[]>([])

  const [tab, setTab] = useState<'sop' | 'studio'>('sop')
  const [backend, setBackend] = useState<CAMBackendId>('cycle_template')
  const [profileId, setProfileId] = useState<string>('')
  const [setupIndex, setSetupIndex] = useState<number>(1)
  const [strategy, setStrategy] = useState<'standard' | 'adaptive_rough_finish' | 'surface_3d'>('standard')
  const [fusionTemplate, setFusionTemplate] = useState<string>('')
  const [allowPlaceholder, setAllowPlaceholder] = useState<boolean>(false)

  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [preview, setPreview] = useState<{ filename: string; code: string; taskId: string } | null>(null)
  const [copied, setCopied] = useState(false)

  const loadTasks = useCallback(() => {
    api.listCamTasks(jobId).then(setTasks).catch(() => setTasks([]))
  }, [jobId])

  const loadHealth = useCallback(() => {
    api.getCamHealth().then(setHealth).catch(() => undefined)
  }, [])

  useEffect(() => {
    loadHealth()
    api.getMachines().then((lib) => {
      setProfiles(lib.profiles)
      if (lib.profiles.length) {
        setProfileId((cur) => cur || lib.profiles[0].id)
      }
    }).catch((e: Error) => setErr(`Machineprofielen laden mislukt: ${e.message}`))
    api.getFusionTemplates().then((r) => setTemplates(r.templates)).catch(() => undefined)
    const id = window.setInterval(loadHealth, 10000)
    return () => window.clearInterval(id)
  }, [loadHealth])

  useEffect(() => {
    setPreview(null)
    setErr(null)
    loadTasks()
    api.recommendCam(jobId, setupIndex).then((r) => {
      setRec(r)
      setBackend(r.recommended_backend)
      setStrategy(r.strategy_preset)
    }).catch(() => undefined)
  }, [jobId, version, setupIndex, loadTasks])

  // Poll tasks while any Tier 2 / Tier 3 task is QUEUED or RUNNING
  useEffect(() => {
    const hasPending = tasks.some((t) => t.status === 'QUEUED' || t.status === 'RUNNING')
    if (!hasPending) return
    const id = window.setInterval(loadTasks, 2500)
    return () => window.clearInterval(id)
  }, [tasks, loadTasks])

  const onRun = async (overrideBackend?: CAMBackendId, overrideStrategy?: 'standard' | 'adaptive_rough_finish' | 'surface_3d') => {
    const chosen = overrideBackend ?? backend
    const strat = overrideStrategy ?? strategy
    if (!profileId) return
    setBusy(true)
    setErr(null)
    try {
      const res = await api.runCam(jobId, {
        setup_index: setupIndex,
        backend: chosen,
        machine_profile_id: profileId,
        strategy_preset: strat,
        fusion_template_name: chosen === 'fusion_bridge' && fusionTemplate ? fusionTemplate : null,
        allow_placeholder_tools: allowPlaceholder,
      })
      loadTasks()
      if (res.status === 'FAILED' && res.error_message) {
        setErr(res.error_message)
      } else if (res.status === 'COMPLETED' && res.nc_filename) {
        void openNcPreview(res.task_id, res.nc_filename)
      }
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const openNcPreview = async (taskId: string, filename: string) => {
    try {
      const resp = await fetch(`/api/jobs/${jobId}/cam/tasks/${taskId}/artifact/nc?inline=true`)
      if (!resp.ok) return
      const code = await resp.text()
      setPreview({ filename, code, taskId })
    } catch {
      /* ignore */
    }
  }

  const onCopy = async () => {
    if (!preview) return
    try {
      await navigator.clipboard.writeText(preview.code)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      /* ignore */
    }
  }

  const pillCls = (st: CAMHealthStatus | undefined) => {
    if (!st) return 'border-slate-700 bg-slate-900 text-slate-400'
    if (st.available) {
      const workerSt = String(st.capabilities?.worker_status ?? '')
      if (workerSt === 'BUSY') return 'border-amber-600/80 bg-amber-500/15 text-amber-200'
      return 'border-emerald-600/70 bg-emerald-500/15 text-emerald-200'
    }
    return 'border-slate-700 bg-slate-900/80 text-slate-400'
  }

  return (
    <section className="panel space-y-3 p-3">
      {/* Header & 3-Engine Live Status Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">Hybride 3-Laags CAM Studio (v3.5)</h3>
          <p className="text-xs text-slate-400">
            Deterministische CAM-router — Tier 1 Cyclus-Templates · Tier 2 FreeCAD 1.1 · Tier 3 Fusion Bridge
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          {(['cycle_template', 'freecad_headless', 'fusion_bridge'] as const).map((bid) => {
            const st = health?.[bid]
            const ocl = bid === 'freecad_headless' && Boolean(st?.capabilities?.ocl)
            return (
              <span
                key={bid}
                title={st?.detail ?? ''}
                className={`rounded-full border px-2.5 py-0.5 font-medium ${pillCls(st)}`}
              >
                {TIER_META[bid].short}:{' '}
                {st?.available ? (st.version ? `v${st.version}` : 'Online') : 'Offline'}
                {ocl ? ' + OCL' : ''}
              </span>
            )
          })}
        </div>
      </div>

      {/* Mandatory Simulator Safety Banner */}
      <div className="rounded-md border border-amber-500/80 bg-rose-950/45 px-3 py-2 text-xs text-amber-100">
        <span className="font-bold uppercase text-rose-300">⚠ Veiligheidswaarschuwing: </span>
        Elke NC-output (Tier 1, 2 én 3) bevat de verplichte simulator-header. Simuleer altijd eerst in de TNC-simulator
        of CAM-verifier voordat je op de spil start.
      </div>

      {/* Mode Tabs: v5.5 7-Step CAM SOP vs. v3.5 Free 3-Tier Studio */}
      <div className="flex flex-wrap gap-1.5 border-b border-slate-800 pb-2" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'sop'}
          className={`btn text-xs ${tab === 'sop' ? 'btn-primary' : ''}`}
          onClick={() => setTab('sop')}
        >
          7-Staps CAM SOP (v5.5)
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'studio'}
          className={`btn text-xs ${tab === 'studio' ? 'btn-primary' : ''}`}
          onClick={() => setTab('studio')}
        >
          3-Laags CAM Studio (v3.5)
        </button>
      </div>

      {tab === 'sop' ? (
        <CamSopPanel
          jobId={jobId}
          version={version}
          profiles={profiles}
          health={health}
          onRunFinished={loadTasks}
        />
      ) : (
        <>
      {/* Auto-Recommendation Banner */}
      {rec && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-sky-700/70 bg-sky-950/35 px-3 py-2 text-xs">
          <div>
            <div className="font-semibold text-sky-200">
              Aanbevolen: {TIER_META[rec.recommended_backend].label} ({rec.strategy_preset})
            </div>
            <div className="text-slate-300">{rec.reason}</div>
          </div>
          <button
            className="btn btn-primary"
            disabled={busy || !profileId}
            onClick={() => void onRun(rec.recommended_backend, rec.strategy_preset)}
          >
            {busy ? 'Bezig…' : `Start ${TIER_META[rec.recommended_backend].short}`}
          </button>
        </div>
      )}

      {/* 3 Selectable Tier Cards */}
      <div className="grid gap-2 md:grid-cols-3">
        {(['cycle_template', 'freecad_headless', 'fusion_bridge'] as const).map((bid) => {
          const st = health?.[bid]
          const active = backend === bid
          return (
            <button
              key={bid}
              type="button"
              onClick={() => setBackend(bid)}
              className={`rounded-md border p-2.5 text-left text-xs transition ${
                active
                  ? 'border-sky-400 bg-sky-950/40 text-slate-100'
                  : 'border-slate-800 bg-slate-950/70 text-slate-300 hover:border-slate-600'
              }`}
            >
              <div className="font-semibold">{TIER_META[bid].label}</div>
              <div className="mt-0.5 text-[11px] text-slate-400">{TIER_META[bid].desc}</div>
              {st && (
                <div className={`mt-1 text-[10px] ${st.available ? 'text-emerald-300' : 'text-slate-500'}`}>
                  {st.detail}
                </div>
              )}
            </button>
          )
        })}
      </div>

      {/* Run Parameters */}
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-[200px] flex-1">
          <span className="field-label">Machineprofiel</span>
          <select className="sel-input w-full" value={profileId} onChange={(e) => setProfileId(e.target.value)}>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.file_extension})
              </option>
            ))}
          </select>
        </label>
        <label className="w-24">
          <span className="field-label">Setup</span>
          <select className="sel-input w-full" value={setupIndex} onChange={(e) => setSetupIndex(Number(e.target.value))}>
            <option value={1}>Op 1</option>
            <option value={2}>Op 2</option>
            <option value={3}>Op 3</option>
          </select>
        </label>
        <label className="w-44">
          <span className="field-label">Strategie</span>
          <select
            className="sel-input w-full"
            value={strategy}
            onChange={(e) => setStrategy(e.target.value as 'standard' | 'adaptive_rough_finish' | 'surface_3d')}
          >
            <option value="standard">Standard</option>
            <option value="adaptive_rough_finish">Adaptive Rough + Finish</option>
            <option value="surface_3d">3D Surface (OCL / Fusion)</option>
          </select>
        </label>
        {backend === 'fusion_bridge' && (
          <label className="min-w-[180px]">
            <span className="field-label">Fusion .f3dhsm-template</span>
            <select
              className="sel-input w-full"
              value={fusionTemplate}
              onChange={(e) => setFusionTemplate(e.target.value)}
            >
              <option value="">(Lege CAM-setup)</option>
              {templates.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
        )}
        {backend === 'cycle_template' && (
          <label className="flex cursor-pointer items-center gap-1.5 rounded border border-slate-700 bg-slate-900 px-2.5 py-2 text-xs text-slate-200">
            <input
              type="checkbox"
              checked={allowPlaceholder}
              onChange={(e) => setAllowPlaceholder(e.target.checked)}
            />
            <span>T99 placeholder</span>
          </label>
        )}
        <button className="btn btn-primary" disabled={busy || !profileId} onClick={() => void onRun()}>
          {busy
            ? 'Uitvoeren…'
            : backend === 'fusion_bridge'
              ? 'Stuur naar Fusion'
              : `Start ${TIER_META[backend].short}`}
        </button>
      </div>

      {err && <div className="rounded border border-rose-700 bg-rose-950/50 p-2.5 text-xs text-rose-200">{err}</div>}

      {/* Comparison & Results Table */}
      {tasks.length > 0 && (
        <div className="scroll-thin max-h-[240px] overflow-auto rounded border border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-900 text-[11px] uppercase text-slate-400">
              <tr>
                <th className="px-2 py-1.5">Engine</th>
                <th className="px-2 py-1.5">Status</th>
                <th className="px-2 py-1.5">Tijd</th>
                <th className="px-2 py-1.5">Profiel / Op</th>
                <th className="px-2 py-1.5">Looptijd</th>
                <th className="px-2 py-1.5">Warnings</th>
                <th className="px-2 py-1.5 text-right">Downloads &amp; Acties</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {tasks.map((t) => (
                <tr key={t.task_id}>
                  <td className="px-2 py-1.5 font-semibold text-slate-200">{TIER_META[t.backend]?.short ?? t.backend}</td>
                  <td className="px-2 py-1.5">
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                        t.status === 'COMPLETED'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : t.status === 'FAILED'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'bg-amber-500/20 text-amber-200'
                      }`}
                    >
                      {t.status}
                    </span>
                  </td>
                  <td
                    className="whitespace-nowrap px-2 py-1.5 font-mono text-slate-300"
                    title={t.completed_at ? `Gestart ${fmtCamTime(t.created_at)}` : 'Nog niet klaar'}
                  >
                    {fmtCamTime(t.completed_at ?? t.created_at) || '-'}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-slate-300">
                    {t.machine_profile_id ?? '-'} · Op{t.setup_index}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-slate-300">{fmtCycle(t.estimated_cycle_sec)}</td>
                  <td className="px-2 py-1.5 text-slate-400" title={t.warnings.join('\n') || t.error_message || ''}>
                    {t.status === 'FAILED' ? (
                      <span className="text-rose-300">{(t.error_message ?? 'Fout').slice(0, 48)}</span>
                    ) : (
                      `${t.warnings.length}`
                    )}
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <div className="flex flex-wrap justify-end gap-1">
                      {t.nc_download_url && t.nc_filename && (
                        <>
                          <button
                            className="btn text-[11px]"
                            onClick={() => void openNcPreview(t.task_id, t.nc_filename!)}
                          >
                            Bekijk NC
                          </button>
                          <a className="btn btn-primary text-[11px]" href={t.nc_download_url} download={t.nc_filename}>
                            ↓ {t.nc_filename.split('.').pop()}
                          </a>
                        </>
                      )}
                      {t.project_download_url && t.project_filename && (
                        <a
                          className="btn text-[11px]"
                          href={t.project_download_url}
                          download={stampedFilename(t.project_filename, t.completed_at ?? t.created_at)}
                          title="Bewerkbaar CAM-project"
                        >
                          ↓ .{t.project_filename.split('.').pop()}
                        </a>
                      )}
                      <button
                        className="btn text-[11px]"
                        onClick={() => navigate(`/jobs/${jobId}/qc`)}
                        title="Open eindcontrole (QC)"
                      >
                        QC
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Inline NC Syntax-Highlighted Preview */}
      {preview && (
        <div className="overflow-hidden rounded-md border border-slate-700 bg-slate-950">
          <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1.5 text-xs">
            <span className="font-mono text-slate-200">{preview.filename}</span>
            <div className="flex gap-2">
              <button className="btn text-xs" onClick={() => void onCopy()}>
                {copied ? 'Gekopieerd!' : 'Kopieer'}
              </button>
              <a
                className="btn btn-primary text-xs"
                href={`/api/jobs/${jobId}/cam/tasks/${preview.taskId}/artifact/nc`}
                download={preview.filename}
              >
                Download
              </a>
              <button className="btn text-xs" onClick={() => setPreview(null)}>
                Sluiten
              </button>
            </div>
          </div>
          <pre className="scroll-thin max-h-[340px] overflow-auto p-3 font-mono text-xs leading-5">
            {preview.code.split('\n').map((ln, idx) => (
              <div key={idx} className={highlightNcLine(ln)}>
                {ln || ' '}
              </div>
            ))}
          </pre>
        </div>
      )}
        </>
      )}
    </section>
  )
}
