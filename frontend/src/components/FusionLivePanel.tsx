import { useEffect, useRef, useState } from 'react'
import { useRates } from './MaterialPicker'
import { sopFor } from '../lib/materials'
import { api, type CAMHealthStatus, type CAMTaskRecord, type CamProgress, type CamProgressOp } from '../api/client'
import { fmtCamTime, stampedFilename } from '../lib/camTime'
import { TOOL_KIND_NL, fmtDuration, ncCheckLine, opPhase, toolColor } from '../lib/heidenhain'

// "What is Fusion doing right now?" - for the machinist watching: stage, progress, every operation with its tool,
// cycle and state, and when it is done: the NC check and the button to play the program on the TNC-style graphics.

const STAGES_FALLBACK = ['Gereedschap', 'Model laden', 'Bewerkingen opbouwen', 'Freesbanen berekenen', 'Controleren',
  'Postprocessor', 'Uploaden']

export default function FusionLivePanel({ jobId, onPlay, partMaterial }: {
  jobId: string
  onPlay: (taskId: string) => void
  /** the PartSpec material: picks the aluminium / steel cutting data by default */
  partMaterial?: string | null
}) {
  const [tasks, setTasks] = useState<CAMTaskRecord[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [progress, setProgress] = useState<CamProgress | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [fusion, setFusion] = useState<CAMHealthStatus | null>(null)
  const rates = useRates()
  const [material, setMaterial] = useState<'alu' | 'staal'>('alu')
  useEffect(() => {
    setMaterial(sopFor(partMaterial, rates))
  }, [partMaterial, rates])
  const [starting, setStarting] = useState(false)
  const [startErr, setStartErr] = useState<string | null>(null)

  useEffect(() => {
    let stop = false
    const load = () => api.getCamHealth().then((h) => { if (!stop) setFusion(h.fusion_bridge ?? null) }).catch(() => {})
    load()
    const id = window.setInterval(load, 10000)
    return () => { stop = true; window.clearInterval(id) }
  }, [])

  const start = async () => {
    setStarting(true)
    setStartErr(null)
    try {
      await api.runCamSop(jobId, {
        backend: 'fusion_bridge',
        sop_id: material === 'alu' ? 'standard_milling_alu_v1' : 'standard_milling_steel_v1',
        machine_profile_id: 'hh_tnc640_5ax',
      })
      setSelected(null)
      const t = await api.listCamTasks(jobId)
      setTasks([...t].filter((x) => x.backend === 'fusion_bridge')
        .sort((a, b) => String(b.created_at ?? '').localeCompare(String(a.created_at ?? ''))))
    } catch (e) {
      setStartErr(e instanceof Error ? e.message : String(e))
    } finally {
      setStarting(false)
    }
  }

  useEffect(() => {
    let stop = false
    const load = () => api.listCamTasks(jobId).then((t) => {
      if (stop) return
      const sorted = [...t].filter((x) => x.backend === 'fusion_bridge')
        .sort((a, b) => String(b.created_at ?? '').localeCompare(String(a.created_at ?? '')))
      setTasks(sorted)
    }).catch(() => {})
    load()
    const id = window.setInterval(load, 2000)
    return () => { stop = true; window.clearInterval(id) }
  }, [jobId])

  const task = tasks.find((t) => t.task_id === selected) ?? tasks[0] ?? null
  const running = task?.status === 'RUNNING'

  useEffect(() => {
    if (!task) { setProgress(null); return }
    let stop = false
    const load = () => api.getCamTaskProgress(jobId, task.task_id).then((p) => { if (!stop) setProgress(p) }).catch(() => {})
    load()
    if (!running) return () => { stop = true }
    const id = window.setInterval(load, 1500)
    return () => { stop = true; window.clearInterval(id) }
  }, [jobId, task?.task_id, running])

  useEffect(() => {
    if (!running && task?.status !== 'QUEUED') return
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [running, task?.status])

  const busy = !!tasks[0] && (tasks[0].status === 'RUNNING' || tasks[0].status === 'QUEUED')
  const startBar = (
    <div className="flex flex-wrap items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/50 p-2">
      <div className="flex overflow-hidden rounded-md border border-slate-700" role="group" aria-label="Materiaal">
        {(['alu', 'staal'] as const).map((m) => (
          <button key={m} type="button" onClick={() => setMaterial(m)} disabled={busy || starting}
            className={`px-3 py-2 text-sm ${material === m ? 'bg-slate-200 font-semibold text-slate-900' : 'text-slate-300 hover:bg-slate-800'}`}>
            {m === 'alu' ? 'Aluminium' : 'Staal'}
          </button>
        ))}
      </div>
      <button type="button" className="btn btn-primary px-5 py-2 text-base" disabled={busy || starting || (fusion !== null && !fusion.available)}
        onClick={() => void start()} title="7-staps SOP: vlakken, omtrek, contouren, kamers, gaten, afschuinen">
        {starting ? 'Naar Fusion…' : busy ? 'Fusion is bezig…' : '▶ Genereer in Fusion'}
      </button>
      <span className="text-xs text-slate-400">7-staps SOP · Heidenhain TNC 640{partMaterial ? ` · werkstuk: ${partMaterial}` : ''}</span>
      <span className={`ml-auto flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs ${fusion === null
        ? 'bg-slate-800 text-slate-400' : fusion.available ? 'bg-emerald-500/10 text-emerald-200' : 'bg-rose-500/10 text-rose-200'}`}
        title={fusion?.detail ?? ''}>
        <span className={`h-2 w-2 rounded-full ${fusion === null ? 'bg-slate-500' : fusion.available ? 'bg-emerald-400' : 'bg-rose-400'}`} />
        {fusion === null ? 'Fusion controleren…'
          : fusion.available ? `Fusion verbonden${fusion.version ? ` · ${fusion.version}` : ''}` : 'Fusion niet verbonden'}
      </span>
      {startErr && <span className="w-full text-xs text-rose-300">{startErr}</span>}
    </div>
  )

  if (!task) {
    return (
      <section className="panel">
        <div className="panel-title"><span>Fusion live</span></div>
        <div className="space-y-3 p-3">
          {startBar}
          <p className="text-sm text-slate-400">
            Nog geen Fusion-run voor dit onderdeel. Druk op <b className="text-slate-200">▶ Genereer in Fusion</b>: je volgt
            hier dan elke bewerking live, en daarna speel je het Heidenhain-programma af op de TNC-grafiek.
          </p>
        </div>
      </section>
    )
  }

  const stages = progress?.stages ?? STAGES_FALLBACK
  const stageIdx = task.status === 'COMPLETED' ? stages.length : task.status === 'QUEUED' ? -1 : progress?.stage_index ?? 0
  const done = progress?.done ?? 0
  const total = progress?.total ?? 0
  const pct = task.status === 'COMPLETED' ? 100 : total ? Math.round((done / total) * 100) : 0
  const startIso = task.started_at ?? task.created_at
  const started = startIso ? Date.parse(startIso) : null
  const ended = task.completed_at ? Date.parse(task.completed_at) : null
  const elapsed = started ? ((ended ?? now) - started) / 1000 : null
  const check = ncCheckLine(task.warnings)
  const failedOps = task.warnings.filter((w) => /: (FOUT|geen geldige toolpath)/.test(w))
  const otherWarnings = task.warnings.filter((w) => !w.startsWith('NC-controle') && !/: (FOUT|geen geldige toolpath)/.test(w)
    && !w.startsWith('diagnose') && !/dichtstbijzijnde boor/.test(w))

  return (
    <section className="panel overflow-hidden">
      <div className="panel-title">
        <span className="flex items-center gap-2">
          Fusion live
          <StatusPill status={task.status} />
        </span>
        <span className="flex items-center gap-2 normal-case tracking-normal">
          <span className="dro text-xs text-slate-300">⏱ {fmtDuration(elapsed)}</span>
          {tasks.length > 1 && (
            <select className="sel-input" value={task.task_id} onChange={(e) => setSelected(e.target.value)} aria-label="Kies een run">
              {tasks.map((t) => (
                <option key={t.task_id} value={t.task_id}>{fmtCamTime(t.completed_at ?? t.created_at)} · {t.status}</option>
              ))}
            </select>
          )}
        </span>
      </div>

      <div className="space-y-3 p-3">
        {startBar}
        {/* add-in stages */}
        <ol className="scroll-thin flex gap-1 overflow-x-auto pb-1">
          {stages.map((s, i) => {
            const state = i < stageIdx ? 'done' : i === stageIdx ? 'active' : 'todo'
            return (
              <li key={s} className={`flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
                state === 'done' ? 'border-emerald-700 bg-emerald-500/10 text-emerald-200'
                  : state === 'active' ? 'border-sky-500 bg-sky-500/15 text-sky-100' : 'border-slate-800 text-slate-500'}`}>
                <span className={`flex h-4 w-4 items-center justify-center rounded-full text-xs font-bold ${
                  state === 'done' ? 'bg-emerald-500 text-slate-950' : state === 'active' ? 'bg-sky-400 text-slate-950 ring-pulse' : 'bg-slate-800'}`}>
                  {state === 'done' ? '✓' : i + 1}
                </span>
                {s}
              </li>
            )
          })}
        </ol>

        {/* progress */}
        <div>
          <div className="mb-1 flex items-baseline justify-between text-sm">
            <span className="text-slate-200">
              {task.status === 'QUEUED' ? 'Wacht tot Fusion vrij is…'
                : task.status === 'FAILED' ? <span className="text-rose-300">Mislukt: {task.error_message}</span>
                  : task.status === 'COMPLETED' ? 'Klaar' : progress?.message || progress?.stage || 'Fusion werkt…'}
            </span>
            {total > 0 && <span className="dro text-sm text-slate-300">{done}/{total} bewerkingen</span>}
          </div>
          <div className="h-3 overflow-hidden rounded-full bg-slate-800">
            <div className={`h-full rounded-full transition-all duration-700 ${task.status === 'FAILED' ? 'bg-rose-500'
              : task.status === 'COMPLETED' ? (failedOps.length ? 'bg-amber-500' : 'bg-emerald-500') : 'bg-sky-500 bar-stripes'}`}
              style={{ width: `${task.status === 'QUEUED' ? 4 : Math.max(pct, running ? 3 : 0)}%` }} />
          </div>
        </div>

        {/* operations per setup */}
        {progress?.setups?.map((st) => (
          <div key={st.name} className="rounded-md border border-slate-800">
            <div className="flex items-center justify-between border-b border-slate-800 bg-slate-950/40 px-3 py-1.5 text-xs">
              <span className="font-semibold text-slate-200">{st.name}</span>
              <span className="dro text-slate-400">
                {st.ops.filter((o) => o.state === 'klaar' || o.state === 'waarschuwing').length}/{st.ops.length}
              </span>
            </div>
            <ul className="scroll-thin max-h-[340px] divide-y divide-slate-800/70 overflow-y-auto">
              {st.ops.map((o) => <OpRow key={o.name} op={o} />)}
            </ul>
          </div>
        ))}

        {/* result */}
        {task.status === 'COMPLETED' && (
          <div className="space-y-2">
            {check && (
              <div className={`rounded-md border px-3 py-2 text-sm ${check.ok
                ? 'border-emerald-700 bg-emerald-500/10 text-emerald-100' : 'border-amber-600 bg-amber-500/10 text-amber-100'}`}>
                <span className="mr-1">{check.ok ? '✅' : '⚠️'}</span>{check.text}
              </div>
            )}
            {!task.nc_filename && (
              <div className="rounded-md border border-sky-800 bg-sky-500/10 px-3 py-2 text-sm text-sky-100">
                🛡 Geen NC rechtstreeks: 5-assig (3+2) of houder-check. Simuleer het <b>.f3d</b> in Fusion en post daar.
              </div>
            )}
            {failedOps.length > 0 && (
              <details className="rounded-md border border-amber-800 bg-amber-500/5 px-3 py-2 text-sm text-amber-100">
                <summary className="cursor-pointer">{failedOps.length} bewerking(en) niet gelukt</summary>
                <ul className="mt-1 list-disc pl-5 text-xs">{failedOps.map((w) => <li key={w}>{w}</li>)}</ul>
              </details>
            )}
            {otherWarnings.length > 0 && (
              <details className="rounded-md border border-slate-800 px-3 py-2 text-xs text-slate-300">
                <summary className="cursor-pointer text-slate-400">{otherWarnings.length} opmerking(en)</summary>
                <ul className="mt-1 list-disc pl-5">{otherWarnings.map((w) => <li key={w}>{w}</li>)}</ul>
              </details>
            )}
            <div className="flex flex-wrap gap-2">
              {task.nc_filename && (
                <button className="btn btn-primary px-4 py-2 text-sm" onClick={() => onPlay(task.task_id)}>
                  ▶ Freesbaan afspelen (TNC-grafiek)
                </button>
              )}
              {task.project_download_url && task.project_filename && (
                <a className="btn px-4 py-2 text-sm" href={task.project_download_url}
                  download={stampedFilename(task.project_filename, task.completed_at ?? task.created_at)}>⬇ .f3d (Fusion)</a>
              )}
              {task.nc_download_url && task.nc_filename && (
                <a className="btn px-4 py-2 text-sm" href={task.nc_download_url} download={task.nc_filename}>⬇ {task.nc_filename}</a>
              )}
              {task.estimated_cycle_sec ? (
                <span className="ml-auto self-center text-xs text-slate-400">geschatte bewerkingstijd
                  <b className="dro ml-1 text-slate-200">{fmtDuration(task.estimated_cycle_sec)}</b></span>
              ) : null}
            </div>
          </div>
        )}
      </div>
    </section>
  )
}

function StatusPill({ status }: { status: CAMTaskRecord['status'] }) {
  const cls = {
    QUEUED: 'bg-amber-500/20 text-amber-200', RUNNING: 'bg-sky-500/20 text-sky-200',
    COMPLETED: 'bg-emerald-500/20 text-emerald-200', FAILED: 'bg-rose-500/20 text-rose-200',
  }[status]
  const label = { QUEUED: 'wachtrij', RUNNING: 'rekent', COMPLETED: 'klaar', FAILED: 'mislukt' }[status]
  return (
    <span className={`flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-bold normal-case ${cls}`}>
      {status === 'RUNNING' && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-sky-300" />}
      {label}
    </span>
  )
}

function OpRow({ op }: { op: CamProgressOp }) {
  const ph = opPhase(op.name)
  const prev = useRef(op.state)
  const [flash, setFlash] = useState(false)
  useEffect(() => {
    if (prev.current !== op.state && (op.state === 'klaar' || op.state === 'waarschuwing')) {
      setFlash(true)
      const id = window.setTimeout(() => setFlash(false), 1500)
      prev.current = op.state
      return () => window.clearTimeout(id)
    }
    prev.current = op.state
  }, [op.state])
  const state = {
    wacht: <span className="text-slate-600">○</span>,
    rekent: <span className="inline-block animate-spin text-sky-300">◌</span>,
    klaar: <span className="pop-in inline-block text-emerald-400">✓</span>,
    waarschuwing: <span className="pop-in inline-block text-amber-300" title={op.msg}>!</span>,
    fout: <span className="pop-in inline-block text-rose-400" title={op.msg}>✕</span>,
  }[op.state]
  return (
    <li className={`flex items-center gap-3 px-3 py-2 text-sm ${op.state === 'rekent' ? 'row-working' : ''} ${flash ? 'row-flash' : ''}
      ${op.state === 'wacht' ? 'opacity-60' : ''}`}>
      <span className="w-5 text-center text-base text-slate-400" aria-hidden>{ph.icon}</span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-slate-100">
          <b className="font-semibold">{ph.phase}</b>{ph.detail && <span className="text-slate-400"> · {ph.detail}</span>}
          {op.tilted && <span className="ml-2 rounded bg-violet-500/20 px-1.5 py-px text-xs font-bold text-violet-200">3+2</span>}
        </span>
        <span className="block truncate font-mono text-xs text-slate-500">{op.name}{ph.cycle ? ` · ${ph.cycle}` : ''}</span>
        {op.msg && op.state !== 'klaar' && <span className="block truncate text-xs text-amber-300">{op.msg}</span>}
      </span>
      {op.tool !== undefined && (
        <span className="hidden shrink-0 items-center gap-1.5 rounded-md border border-slate-700 px-2 py-0.5 text-xs sm:flex"
          title={op.tool_name}>
          <span className="h-2.5 w-2.5 rounded-full" style={{ background: toolColor(op.tool) }} />
          <span className="dro text-slate-100">T{op.tool}</span>
          {op.d !== undefined && <span className="dro text-slate-400">Ø{op.d}</span>}
          <span className="text-slate-500">{TOOL_KIND_NL[op.tool_type ?? ''] ?? op.tool_type}</span>
        </span>
      )}
      <span className="w-5 text-center text-lg" aria-label={op.state}>{state}</span>
    </li>
  )
}
