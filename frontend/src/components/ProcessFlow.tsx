import { useEffect, useMemo, useState } from 'react'
import { api, type CAMTaskRecord, type CamProgress, type PrintRunRecord } from '../api/client'
import { fmtDuration, ncCheckLine } from '../lib/heidenhain'
import type { JobSummary, PipelineEvent } from '../types/partSpec'

// One line from drawing to the TNC: where is this part now, what happened, what comes next.

type NodeState = 'pending' | 'active' | 'waiting' | 'done' | 'warn' | 'failed' | 'skipped'
type Tab = 'drawing' | 'spec' | 'cam' | 'qc'

interface FlowNode {
  key: string
  label: string
  icon: string
  state: NodeState
  sub: string
  started?: number // epoch s
  ended?: number
  tab?: Tab
  progress?: number // 0..1 inside the node
}

const READ_STAGES = ['queued', 'parsing_pdf']
const SPEC_STAGES = ['extracting_features', 'awaiting_dimensions', 'awaiting_step']
const CAD_STAGES = ['compiling_cad']
const CHECK_STAGES = ['verifying', 'retrying']

function firstTs(events: PipelineEvent[], stages: string[]): number | undefined {
  return events.find((e) => stages.includes(e.stage))?.ts
}

function lastTask(tasks: CAMTaskRecord[]): CAMTaskRecord | null {
  if (!tasks.length) return null
  return [...tasks].sort((a, b) => String(b.created_at ?? '').localeCompare(String(a.created_at ?? '')))[0]
}

const iso = (s?: string | null) => (s ? Date.parse(s) / 1000 : undefined)

export default function ProcessFlow({ job, events, onNavigate, collapsed = false, onToggleCollapsed }: {
  job: JobSummary
  events: PipelineEvent[]
  onNavigate?: (tab: Tab) => void
  collapsed?: boolean
  onToggleCollapsed?: () => void
}) {
  const [tasks, setTasks] = useState<CAMTaskRecord[]>([])
  const [printRuns, setPrintRuns] = useState<PrintRunRecord[]>([])
  const [progress, setProgress] = useState<CamProgress | null>(null)
  const [now, setNow] = useState(() => Date.now() / 1000)
  const isPrint = job.manufacturing_mode === 'fdm_print'

  useEffect(() => {
    let stop = false
    if (isPrint) {
      const load = () => api.listPrintRuns(job.job_id).then((r) => { if (!stop) setPrintRuns(r) }).catch(() => {})
      load()
      const id = window.setInterval(load, 4000)
      return () => { stop = true; window.clearInterval(id) }
    }
    const load = () => api.listCamTasks(job.job_id).then((t) => { if (!stop) setTasks(t) }).catch(() => {})
    load()
    const id = window.setInterval(load, 3000)
    return () => { stop = true; window.clearInterval(id) }
  }, [job.job_id, isPrint])

  const task = lastTask(tasks)
  useEffect(() => {
    if (!task || task.status !== 'RUNNING') { setProgress(null); return }
    let stop = false
    const load = () => api.getCamTaskProgress(job.job_id, task.task_id).then((p) => { if (!stop) setProgress(p) }).catch(() => {})
    load()
    const id = window.setInterval(load, 2000)
    return () => { stop = true; window.clearInterval(id) }
  }, [job.job_id, task?.task_id, task?.status])

  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(id)
  }, [])

  const nodes = useMemo<FlowNode[]>(() => {
    const st = job.status
    const failed = st === 'failed'
    const cancelled = st === 'cancelled'
    const lastStage = events.length ? events[events.length - 1].stage : ''

    if (isPrint) {
      const isMesh = (job.input_mode ?? '') === 'mesh' || /\.(stl|3mf)$/i.test(job.filename)
      const latestRun = printRuns[0] ?? null
      const ready = st === 'ready'
      const printNodes: FlowNode[] = [
        {
          key: 'in',
          label: isMesh ? 'Mesh inlezen' : 'Model inlezen',
          icon: '📦',
          state: failed ? 'failed' : cancelled ? 'skipped' : ready ? 'done' : 'active',
          sub: cancelled ? 'geannuleerd' : isMesh ? 'STL / 3MF (geen AI)' : 'PDF / STEP → 3D',
          tab: 'drawing',
        },
        {
          key: 'dfm',
          label: 'Printbaarheid',
          icon: '🔍',
          state: ready ? 'done' : 'pending',
          sub: ready ? 'overhang & oriëntatie' : 'na 3D-model',
          tab: 'drawing',
        },
        {
          key: 'slice',
          label: 'Slicen & 3MF',
          icon: '🧵',
          state: latestRun ? 'done' : ready ? 'waiting' : 'pending',
          sub: latestRun
            ? `${latestRun.tier !== 'estimator' ? 'G-code' : '3MF/STL'} · ${Math.round(latestRun.estimated_time_min)} min · ${latestRun.estimated_grams.toFixed(0)} g`
            : 'kies printer & filament',
          tab: 'cam',
        },
        {
          key: 'quote',
          label: 'Naar 3D-printer',
          icon: '🖨️',
          state: latestRun ? 'done' : 'pending',
          sub: latestRun
            ? latestRun.output_files?.gcode
              ? 'G-code / netwerk klaar'
              : 'Open .3MF in je slicer'
            : '3MF / netwerk',
          tab: 'cam',
        },
      ]
      return printNodes
    }

    const order = [READ_STAGES, SPEC_STAGES, CAD_STAGES, CHECK_STAGES]
    const curIdx = st === 'ready' ? 4 : order.findIndex((g) => g.includes(failed || cancelled ? lastStage : st))
    const stopIdx = (failed || cancelled) ? Math.max(0, order.findIndex((g) => g.includes(lastStage))) : -1
    const isStep = (job.input_mode ?? '').includes('step') || /\.ste?p$/i.test(job.filename)
    const pre = [
      { key: 'read', label: isStep ? 'STEP inlezen' : 'Tekening lezen', icon: '📄', stages: READ_STAGES, tab: 'drawing' as Tab,
        sub: isStep ? 'B-Rep, geen AI' : 'vectoren + maten' },
      { key: 'spec', label: 'PartSpec', icon: '📐', stages: SPEC_STAGES, tab: 'spec' as Tab, sub: 'vormelementen & maten' },
      { key: 'cad', label: '3D-model', icon: '🧊', stages: CAD_STAGES, tab: 'drawing' as Tab, sub: 'STEP compileren' },
      { key: 'check', label: 'Controle', icon: '🔍', stages: CHECK_STAGES, tab: 'drawing' as Tab, sub: 'geometrie & DFM' },
    ]
    const out: FlowNode[] = pre.map((p, i) => {
      let state: NodeState = 'pending'
      if (failed) state = i < stopIdx ? 'done' : i === stopIdx ? 'failed' : 'pending'
      else if (cancelled) state = i < stopIdx ? 'done' : i === stopIdx ? 'skipped' : 'pending'
      else if (curIdx > i || curIdx === -1 && st === 'ready') state = 'done'
      else if (curIdx === i) state = st === 'awaiting_dimensions' || st === 'awaiting_step' ? 'waiting' : 'active'
      const started = firstTs(events, p.stages)
      const next = pre[i + 1] ? firstTs(events, pre[i + 1].stages) : firstTs(events, ['ready'])
      let sub = p.sub
      if (cancelled && i === stopIdx) sub = 'geannuleerd'
      else if (state === 'waiting') sub = st === 'awaiting_step' ? 'wacht op STEP' : 'wacht op maten'
      if (p.key === 'check' && state === 'done' && job.dfm) sub = `${job.dfm.errors} fout · ${job.dfm.warnings} waarsch.`
      return { key: p.key, label: p.label, icon: p.icon, state, sub, started, ended: state === 'done' ? next : undefined, tab: p.tab }
    })

    // CAM (FreeCAD / Fusion / NC-skelet — vendor-neutral)
    const camStarted = iso(task?.started_at ?? task?.created_at)
    let camState: NodeState = 'pending'
    let camSub = st === 'ready' ? 'klik: FreeCAD / CAM / NC' : 'na de STEP'
    let camProg: number | undefined
    const engineLabel =
      task?.backend === 'freecad_headless'
        ? 'FreeCAD'
        : task?.backend === 'fusion_bridge'
          ? 'Fusion'
          : task?.backend === 'cycle_template'
            ? 'NC-skelet'
            : 'CAM'
    if (task) {
      if (task.status === 'QUEUED') { camState = 'active'; camSub = `in wachtrij (${engineLabel})` }
      else if (task.status === 'RUNNING') {
        camState = 'active'
        const d = progress?.done ?? 0
        const t = progress?.total ?? 0
        camSub = progress?.stage ? `${progress.stage}${t ? ` · ${d}/${t}` : ''}` : `${engineLabel} werkt`
        camProg = t ? d / t : undefined
      } else if (task.status === 'COMPLETED') {
        const bad = task.warnings.filter((w) => /: (FOUT|geen geldige toolpath)/.test(w)).length
        camState = bad ? 'warn' : 'done'
        camSub = bad ? `${bad} bewerking(en) niet gelukt` : `${engineLabel} project klaar`
      } else if (task.status === 'FAILED') { camState = 'failed'; camSub = 'mislukt - zie CAM & NC' }
    }
    out.push({ key: 'cam', label: 'CAM-paden', icon: '⚙️', state: camState, sub: camSub, started: camStarted,
      ended: iso(task?.completed_at ?? null), tab: 'cam', progress: camProg })

    // NC check (server-side Z-map replay)
    const check = ncCheckLine(task?.warnings)
    let ncState: NodeState = 'pending'
    let ncSub = 'Z-map tegen het model'
    if (task?.status === 'COMPLETED') {
      if (!task.nc_filename) { ncState = 'skipped'; ncSub = '5-as: simuleren in CAM' }
      else if (!check) { ncState = 'active'; ncSub = 'programma naspelen…' }
      else { ncState = check.ok ? 'done' : 'warn'; ncSub = check.ok ? (check.info ? 'OK (info)' : 'geen insnijdingen') : 'bekijk de bevindingen' }
    }
    out.push({ key: 'nc', label: 'NC-controle', icon: '🧪', state: ncState, sub: ncSub, tab: 'cam' })

    // to the CNC machine (vendor-neutral: ISO / GRBL / LinuxCNC / Heidenhain)
    const ready = ncState === 'done'
    out.push({ key: 'tnc', label: 'Naar machine', icon: '🏭', state: ready ? 'done' : ncState === 'skipped' ? 'waiting' : 'pending',
      sub: ready ? `${task?.nc_filename ?? ''} · simuleer eerst` : ncState === 'skipped' ? 'post vanuit CAM' : 'NC (.nc / .ngc / .h)', tab: 'cam' })
    return out
  }, [job, events, task, progress, isPrint, printRuns])

  const activeNode =
    nodes.find((n) => n.state === 'active' || n.state === 'failed' || n.state === 'waiting' || n.state === 'warn')
    ?? [...nodes].reverse().find((n) => n.state === 'done')
    ?? nodes[0]

  if (collapsed) {
    return (
      <section className="panel overflow-hidden" aria-label="Procesflow (ingeklapt)">
        <div className="flex items-center gap-2 px-3 py-1.5 text-xs">
          <span className="shrink-0 font-semibold uppercase tracking-wide text-slate-400">Procesflow</span>
          <ol className="scroll-thin flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
            {nodes.map((n, i) => (
              <li key={n.key} className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => n.tab && onNavigate?.(n.tab)}
                  className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 transition hover:bg-slate-800/70 ${LABEL[n.state]}`}
                  title={`${n.label}: ${n.sub}`}
                >
                  <span className={`h-1.5 w-1.5 rounded-full ${MINI_DOT[n.state]}`} />
                  <span className={n.key === activeNode?.key ? 'font-semibold' : ''}>{n.label}</span>
                </button>
                {i < nodes.length - 1 && <span className="text-slate-600" aria-hidden>›</span>}
              </li>
            ))}
          </ol>
          {onToggleCollapsed && (
            <button
              type="button"
              onClick={onToggleCollapsed}
              className="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              title="Procesflow uitklappen"
              aria-expanded={false}
            >
              ▾ Uitklappen
            </button>
          )}
        </div>
      </section>
    )
  }

  return (
    <section className="panel relative overflow-hidden" aria-label="Procesflow">
      {onToggleCollapsed && (
        <button
          type="button"
          onClick={onToggleCollapsed}
          className="absolute top-1.5 right-2 z-10 rounded px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-slate-200"
          title="Procesflow inklappen voor meer schermruimte"
          aria-expanded={true}
        >
          ▴ Inklappen
        </button>
      )}
      <ol className="scroll-thin flex items-stretch gap-0 overflow-x-auto px-3 py-3">
        {nodes.map((n, i) => (
          <li key={n.key} className="flex min-w-[118px] flex-1 items-start">
            <button type="button" onClick={() => n.tab && onNavigate?.(n.tab)}
              className="group flex w-full flex-col items-center gap-1 rounded-lg px-1 py-1 text-center transition hover:bg-slate-800/50 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
              title={n.tab ? 'Open dit onderdeel' : undefined}>
              <Dot state={n.state} icon={n.icon} progress={n.progress} />
              <span className={`text-[13px] leading-tight font-semibold ${LABEL[n.state]}`}>{n.label}</span>
              <span className="line-clamp-2 min-h-[2.2em] text-xs leading-tight text-slate-400">{n.sub}</span>
              <span className="dro text-xs text-slate-500">
                {n.state === 'active' && n.started ? fmtDuration(now - n.started)
                  : n.started && n.ended ? fmtDuration(n.ended - n.started) : ' '}
              </span>
            </button>
            {i < nodes.length - 1 && (
              <div className="mt-[22px] w-6 shrink-0 sm:w-10" aria-hidden>
                <div className={`flow-line ${n.state === 'done' && ['active', 'done', 'warn', 'waiting'].includes(nodes[i + 1].state)
                  ? (nodes[i + 1].state === 'active' ? 'active' : 'done') : ''}`} />
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}

const LABEL: Record<NodeState, string> = {
  pending: 'text-slate-500', active: 'text-sky-200', waiting: 'text-amber-200', done: 'text-emerald-200',
  warn: 'text-amber-200', failed: 'text-rose-200', skipped: 'text-slate-400',
}

const MINI_DOT: Record<NodeState, string> = {
  pending: 'bg-slate-600', active: 'bg-sky-400 animate-pulse', waiting: 'bg-amber-400', done: 'bg-emerald-400',
  warn: 'bg-amber-400', failed: 'bg-rose-500', skipped: 'bg-slate-500',
}

function Dot({ state, icon, progress }: { state: NodeState; icon: string; progress?: number }) {
  const ring = {
    pending: 'border-slate-700 bg-slate-900 text-slate-500 grayscale',
    active: 'border-sky-400 bg-sky-500/15 ring-pulse',
    waiting: 'border-amber-400 bg-amber-500/15',
    done: 'border-emerald-500 bg-emerald-500/15',
    warn: 'border-amber-500 bg-amber-500/15',
    failed: 'border-rose-500 bg-rose-500/20',
    skipped: 'border-slate-600 border-dashed bg-slate-900',
  }[state]
  const badge = state === 'done' ? '✓' : state === 'failed' ? '✕' : state === 'warn' ? '!' : null
  const r = 21
  const c = 2 * Math.PI * r
  return (
    <span className={`relative flex h-11 w-11 items-center justify-center rounded-full border-2 text-lg ${ring}`}>
      <span aria-hidden>{icon}</span>
      {state === 'active' && progress !== undefined && (
        <svg className="absolute -inset-[3px] h-[50px] w-[50px] -rotate-90" viewBox="0 0 50 50" aria-hidden>
          <circle cx="25" cy="25" r={r} fill="none" stroke="#38bdf8" strokeWidth="3" strokeLinecap="round"
            strokeDasharray={`${c * progress} ${c}`} className="transition-all duration-700" />
        </svg>
      )}
      {badge && (
        <span key={state} className={`pop-in absolute -right-1 -bottom-1 flex h-5 w-5 items-center justify-center rounded-full text-xs font-bold text-slate-950 ${
          state === 'done' ? 'bg-emerald-400' : state === 'failed' ? 'bg-rose-400' : 'bg-amber-400'}`}>{badge}</span>
      )}
    </span>
  )
}
