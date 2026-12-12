import { useCallback, useEffect, useRef, useState } from 'react'
import { api, useJobEvents, type FilamentProfile, type Health, type PrintSettings, type PrinterProfile } from './api/client'
import DfmWarningsPanel from './components/DfmWarningsPanel'
import FeatureEditor from './components/FeatureEditor'
import IsoDrawing, { DrawingSourceToggle, withTick, type DrawingSource } from './components/IsoDrawing'
import JobList from './components/JobList'
import Accessibility5AxPanel from './components/Accessibility5AxPanel'
import CamOrchestratorPanel from './components/CamOrchestratorPanel'
import Dfm3DOverlayPanel, { type DfmHighlightMap } from './components/Dfm3DOverlayPanel'
import DualInputUpload, { ComplexityGatekeeperBanner } from './components/DualInputUpload'
import FemStressOverlay from './components/FemStressOverlay'
import MissingDimensionsModal from './components/MissingDimensionsModal'
import MultiSetupHandoffCard from './components/MultiSetupHandoffCard'
import PrintDfmPanel from './components/PrintDfmPanel'
import PrintQuotePanel from './components/PrintQuotePanel'
import PrintWorkspacePanel from './components/PrintWorkspacePanel'
import QcReportPanel from './components/QcReportPanel'
import QuoteV2Panel from './components/QuoteV2Panel'
import StepFaceBinder from './components/StepFaceBinder'
import StepImportNote from './components/StepImportNote'
import TurnMillSetupPanel, { TurnMillUploadCard } from './components/TurnMillSetupPanel'
import MobileShell from './components/MobileShell'
import PdfViewer from './components/PdfViewer'
import PipelineProgress, { STATUS_LABEL } from './components/PipelineProgress'
import ProcessFlow from './components/ProcessFlow'
import FusionLivePanel from './components/FusionLivePanel'
import NcBackplot from './components/NcBackplot'
import Step3DViewer from './components/Step3DViewer'
import UploadDropzone from './components/UploadDropzone'
import { NavLinks } from './components/BatchDashboard'
import VerifyButton from './components/VerifyButton'
import SetupPlanPanel from './components/SetupPlanPanel'
import V2Actions from './components/V2Actions'
import Menu, { MenuLabel } from './components/Menu'
import NcSkeletonPanel from './components/NcSkeletonPanel'
import SoftjawModal from './components/SoftjawModal'
import { MOBILE_QUERY, useMediaQuery } from './hooks/useMediaQuery'
import { navigate } from './router'
import type { JobDetail, JobSummary, ManufacturingMode, PipelineEvent } from './types/partSpec'
import { TERMINAL } from './types/partSpec'
import BrandLogo from './components/BrandLogo'

const SOURCE_LABEL: Record<string, string> = {
  extraction: 'AI-extractie',
  reextract: 'AI-herextractie',
  vector: 'PDF-vectoren',
  self_heal: 'zelfherstel',
  critic: 'visuele correctie',
  complex_code: 'fallbackcode',
  user_edit: 'operator',
  dxf: 'DXF-import',
  step: 'STEP-import',
  sketch: 'schets',
  template: 'sjabloon',
  manual: '2D-schetsbord',
}

function readHashJob(): string | null {
  const m = window.location.hash.match(/job=([a-f0-9]+)/)
  return m ? m[1] : null
}

export default function App() {
  const mobile = useMediaQuery(MOBILE_QUERY)
  const [health, setHealth] = useState<Health | null>(null)
  const [jobs, setJobs] = useState<JobSummary[]>([])
  const [jobId, setJobId] = useState<string | null>(readHashJob())
  const [viewVersion, setViewVersion] = useState<number | null>(null)
  const [job, setJob] = useState<JobDetail | null>(null)
  const [selectedFeature, setSelectedFeature] = useState<string | null>(null)
  const [epoch, setEpoch] = useState(0)
  const [renderTick, setRenderTick] = useState(0)
  const [drawingSource, setDrawingSource] = useState<DrawingSource>('original')
  const [softjawsOpen, setSoftjawsOpen] = useState(false)
  const [dfmHighlights, setDfmHighlights] = useState<DfmHighlightMap>({})
  const [accFaceColors, setAccFaceColors] = useState<Record<number, string>>({})
  const [femStressUrl, setFemStressUrl] = useState<string | null>(null)
  const [femOverlayOn, setFemOverlayOn] = useState(false)
  const [overhangGlbUrl, setOverhangGlbUrl] = useState<string | null>(null)
  const [overhangOverlayOn, setOverhangOverlayOn] = useState(false)
  const [printers, setPrinters] = useState<PrinterProfile[]>([])
  const [filaments, setFilaments] = useState<FilamentProfile[]>([])
  const [printSettings, setPrintSettings] = useState<PrintSettings>({
    printer_id: '',
    filament_id: '',
    nozzle_mm: 0.4,
    layer_height_mm: 0.2,
    perimeters: 3,
    infill_pct: 20,
    supports: 'buildplate',
    brim_mm: 0,
    resolution: 'standard',
    rotation_xyz_deg: [0, 0, 0],
  })
  const [printExportBusy, setPrintExportBusy] = useState(false)
  const [defaultMode, setDefaultModeState] = useState<ManufacturingMode>(() => {
    try {
      return localStorage.getItem('pts.defaultProcessMode') === 'fdm_print' ? 'fdm_print' : 'cnc'
    } catch {
      return 'cnc'
    }
  })
  const setDefaultMode = (m: ManufacturingMode) => {
    setDefaultModeState(m)
    try { localStorage.setItem('pts.defaultProcessMode', m) } catch { /* private mode */ }
  }
  const [qcTick, setQcTick] = useState(0)
  const [quoteTick, setQuoteTick] = useState(0)
  const [backplotTask, setBackplotTask] = useState<string | null>(null)
  const refreshTimer = useRef<number | undefined>(undefined)
  const [tab, setTabState] = useState<JobTab>(() => {
    try {
      return (localStorage.getItem('pts.jobTab') as JobTab) || 'drawing'
    } catch {
      return 'drawing'
    }
  })
  const setTab = (t: JobTab) => {
    setTabState(t)
    try { localStorage.setItem('pts.jobTab', t) } catch { /* private mode */ }
  }
  const [showLog, setShowLog] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [collapseStepper, setCollapseStepperState] = useState<boolean>(() => {
    try { return localStorage.getItem('chamfer.ui.collapseStepper') === '1' } catch { return false }
  })
  const [collapsePipeline, setCollapsePipelineState] = useState<boolean>(() => {
    try { return localStorage.getItem('chamfer.ui.collapsePipeline') === '1' } catch { return false }
  })
  const [collapseUpload, setCollapseUploadState] = useState<boolean>(() => {
    try { return localStorage.getItem('chamfer.ui.collapseUpload') === '1' } catch { return false }
  })
  const toggleCollapseStepper = () => setCollapseStepperState((prev) => {
    const next = !prev
    try { localStorage.setItem('chamfer.ui.collapseStepper', next ? '1' : '0') } catch { /* ignore */ }
    return next
  })
  const toggleCollapsePipeline = () => setCollapsePipelineState((prev) => {
    const next = !prev
    try { localStorage.setItem('chamfer.ui.collapsePipeline', next ? '1' : '0') } catch { /* ignore */ }
    return next
  })
  const toggleCollapseUpload = () => setCollapseUploadState((prev) => {
    const next = !prev
    try { localStorage.setItem('chamfer.ui.collapseUpload', next ? '1' : '0') } catch { /* ignore */ }
    return next
  })
  const [newModal, setNewModal] = useState<'dual' | 'turn' | null>(null)

  const loadJobs = useCallback(() => api.listJobs().then(setJobs).catch(() => undefined), [])
  const loadJob = useCallback(async () => {
    if (!jobId) return setJob(null)
    try {
      setJob(await api.getJob(jobId, viewVersion))
    } catch {
      setJob(null)
    }
  }, [jobId, viewVersion])

  useEffect(() => {
    api.health(true).then(setHealth).catch(() => setHealth(null))
    api
      .getPrinters()
      .then((lib) => {
        setPrinters(lib.profiles)
        if (lib.profiles.length > 0) {
          setPrintSettings((cur) =>
            cur.printer_id && lib.profiles.some((p) => p.id === cur.printer_id)
              ? cur
              : { ...cur, printer_id: lib.profiles[0].id, nozzle_mm: lib.profiles[0].nozzle_mm },
          )
        }
      })
      .catch(() => undefined)
    api
      .getFilaments()
      .then((lib) => {
        setFilaments(lib.filaments)
        if (lib.filaments.length > 0) {
          setPrintSettings((cur) =>
            cur.filament_id && lib.filaments.some((f) => f.id === cur.filament_id)
              ? cur
              : { ...cur, filament_id: lib.filaments.find((f) => f.id === 'petg')?.id ?? lib.filaments[0].id },
          )
        }
      })
      .catch(() => undefined)
    void loadJobs()
  }, [loadJobs])

  useEffect(() => {
    const busy = jobs.some((j) => j.running || !TERMINAL.includes(j.status))
    const t = window.setInterval(loadJobs, busy ? 3000 : 15000)
    return () => window.clearInterval(t)
  }, [jobs, loadJobs])

  useEffect(() => {
    window.location.hash = jobId ? `job=${jobId}` : ''
    setSelectedFeature(null)
    setDfmHighlights({})
    setAccFaceColors({})
    setFemOverlayOn(false)
    setFemStressUrl(null)
    setOverhangOverlayOn(false)
    setOverhangGlbUrl(null)
    setPrintSettings((cur) => ({ ...cur, rotation_xyz_deg: [0, 0, 0] }))
  }, [jobId])

  useEffect(() => { // shared links / back button: #job=<id> selects that job without a reload
    const onHash = () => {
      const id = readHashJob()
      if (id) setJobId((cur) => (cur === id ? cur : id))
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  useEffect(() => {
    void loadJob()
  }, [loadJob])

  const scheduleRefresh = useCallback(() => {
    window.clearTimeout(refreshTimer.current)
    refreshTimer.current = window.setTimeout(() => {
      void loadJob()
      void loadJobs()
    }, 250)
  }, [loadJob, loadJobs])

  const onEvent = useCallback(
    (e: PipelineEvent) => {
      const d = e.data as { renders?: boolean; drawing?: unknown } | null
      if (d && (d.renders || d.drawing)) setRenderTick((t) => t + 1) // deferred ortho render / regenerated drawing
      scheduleRefresh()
    },
    [scheduleRefresh],
  )
  const { events, live } = useJobEvents(jobId, epoch, onEvent, scheduleRefresh)

  const running = !!job && (job.running || !TERMINAL.includes(job.status))
  const spec = job?.part_spec ?? null
  const report = job?.dfm_report ?? null
  const art = job?.artifacts ?? {}
  const g = report?.geometry
  const bboxMax = g ? (g.bbox_max_mm.map((v, i) => v - g.bbox_min_mm[i]) as [number, number, number]) : undefined
  const bust = (u?: string) => withTick(u, renderTick)
  const isoUrl = art['drawing.pdf']
  const originalUrl = art['original.pdf']
  const shown = !originalUrl ? 'iso' : isoUrl ? drawingSource : 'original'
  const pdfUrl = shown === 'iso' && isoUrl ? bust(isoUrl) : originalUrl
  const sourceToggle = (
    <DrawingSourceToggle value={shown} onChange={setDrawingSource} isoAvailable={!!isoUrl} originalAvailable={!!originalUrl} />
  )
  const onDrawing = () => {
    setRenderTick((t) => t + 1)
    setDrawingSource('iso')
    setEpoch((e) => e + 1) // resubscribe: the stream of a finished job has closed, replay shows the new event
    void loadJob()
  }

  const selectJob = (id: string) => {
    setViewVersion(null)
    setJobId(id)
  }
  const onUploaded = (id: string) => {
    setViewVersion(null)
    setJobId(id)
    setEpoch((e) => e + 1)
    void loadJobs()
  }
  const onRebuilt = (detail: JobDetail) => {
    setViewVersion(null)
    setJob(detail)
    setEpoch((e) => e + 1) // resubscribe: log + deferred ortho render event
    void loadJobs()
  }
  const onReextract = () => {
    setViewVersion(null)
    setEpoch((e) => e + 1)
    scheduleRefresh()
  }
  const onDelete = async () => {
    if (!job || !confirm(`Job ${job.filename} en alle bestanden verwijderen?`)) return
    await api.deleteJob(job.job_id)
    setJobId(null)
    void loadJobs()
  }
  const onCancel = async (targetId?: string) => {
    const id = targetId ?? job?.job_id
    if (!id) return
    setCancelling(true)
    try {
      await api.cancelJob(id)
      await Promise.all([loadJob(), loadJobs()])
    } catch {
      /* ignore if already finished */
    } finally {
      setCancelling(false)
    }
  }

  if (mobile) {
    return (
      <MobileShell
        health={health} jobs={jobs} job={job} events={events} live={live} running={running}
        viewVersion={viewVersion} setViewVersion={setViewVersion}
        selectedFeature={selectedFeature} setSelectedFeature={setSelectedFeature}
        orthoUrl={bust(art['ortho_check.png'])} bboxMax={bboxMax} floorZ={g?.bbox_min_mm[2] ?? 0}
        onSelectJob={selectJob} onUploaded={onUploaded} onDelete={() => void onDelete()}
        onCancel={() => void onCancel()}
        onRebuilt={onRebuilt} onReextract={onReextract} onReload={() => void loadJob()}
        renderTick={renderTick} pdfUrl={pdfUrl} sourceToggle={sourceToggle} onDrawing={onDrawing}
      />
    )
  }

  const mode = job?.input_mode ?? 'pdf'
  const mfgMode: ManufacturingMode = job?.manufacturing_mode === 'fdm_print' ? 'fdm_print' : 'cnc'
  const isPrintMode = mfgMode === 'fdm_print'
  const isMeshJob = mode === 'mesh'
  const classic = !!job && mode !== 'dual_input' && mode !== 'turn_mill' && mode !== 'parametric_family' && !isMeshJob
  const built = !!job && job.current_version > 0 && job.status === 'ready'
  const hasBrep = !!art['model.step'] && !isMeshJob

  const switchJobMode = async (next: ManufacturingMode) => {
    if (!job || next === mfgMode) return
    try {
      const updated = await api.setManufacturingMode(job.job_id, next)
      setJob(updated)
      void loadJobs()
    } catch {
      /* ignore */
    }
  }

  const quickExport3mfStl = async (downloadKind: '3mf' | 'stl') => {
    if (!job) return
    setPrintExportBusy(true)
    try {
      const res = await api.exportPrintFiles(job.job_id, printSettings)
      const url = downloadKind === '3mf' ? res.threemf_url : res.stl_url
      window.location.href = url
      void loadJob()
    } finally {
      setPrintExportBusy(false)
    }
  }

  const tabs: { key: JobTab; label: string; enabled: boolean; hint?: string }[] = isPrintMode
    ? [
        { key: 'drawing', label: '1 · Model & Printbaarheid', enabled: true },
        ...(classic ? [{ key: 'spec' as JobTab, label: '2 · PartSpec & controle', enabled: !!spec, hint: 'De PartSpec verschijnt na de extractie' }] : []),
        { key: 'cam', label: `${classic ? 3 : 2} · Slicing & Printer`, enabled: built, hint: 'Beschikbaar zodra het 3D-model klaar is' },
        { key: 'qc', label: `${classic ? 4 : 3} · Offerte & controle`, enabled: built, hint: 'Beschikbaar zodra het 3D-model klaar is' },
      ]
    : [
        { key: 'drawing', label: classic ? '1 · Tekening & 3D' : mode === 'dual_input' ? '1 · STEP & vlakken' : mode === 'turn_mill' ? '1 · Draaiprofiel & 3D' : '1 · Model & FEM', enabled: true },
        ...(classic ? [{ key: 'spec' as JobTab, label: '2 · PartSpec & controle', enabled: !!spec, hint: 'De PartSpec verschijnt na de extractie' }] : []),
        { key: 'cam', label: `${classic ? 3 : 2} · CAM & NC`, enabled: built, hint: 'Beschikbaar zodra de STEP klaar is' },
        { key: 'qc', label: `${classic ? 4 : 3} · QC & offerte`, enabled: built, hint: 'Beschikbaar zodra de STEP klaar is' },
      ]
  const activeTab: JobTab = tabs.find((t) => t.key === tab && t.enabled) ? tab : 'drawing'
  const failed = !!job && job.status === 'failed'

  return (
    <div className="flex h-full flex-col">
      {backplotTask && job && (
        <NcBackplot jobId={job.job_id} taskId={backplotTask} glbUrl={art['preview.glb']} onClose={() => setBackplotTask(null)} />
      )}
      <header className="flex items-center gap-3 border-b border-[var(--hairline)] bg-[var(--surface)] px-5 py-2.5">
        <a href="/" className="flex items-center text-slate-100" aria-label="Chamfer – overzicht"
          onClick={(e) => { e.preventDefault(); setJobId(null); navigate('/') }}>
          <BrandLogo className="h-[26px] w-auto" />
        </a>
        <NavLinks />
        <a
          href="/health"
          onClick={(e) => { e.preventDefault(); navigate('/health') }}
          className="flex items-center gap-2 rounded-md border border-transparent px-2 py-1 text-xs transition hover:border-slate-700 hover:bg-slate-800/70"
          aria-label="Systeemstatus bekijken"
          title="Klik voor volledig systeem- en serviceoverzicht (/health)"
        >
          <Dot ok={!!health?.occt?.ok} label="CAD" title={health?.occt?.ok ? `OCCT · build123d ${health.occt.build123d}` : 'CAD-kernel niet bereikbaar'} />
          <Dot ok={!!health && !health.deepseek.mock && health.deepseek.reachable !== false} warn={!!health?.deepseek.mock} label="AI"
            title={!health ? 'API offline' : health.deepseek.mock ? 'DeepSeek niet geconfigureerd (offline mock)' : `DeepSeek · ${health.deepseek.vision_model}`} />
          {health?.version && <span className="hidden font-mono text-[11px] text-slate-400 xl:inline">v{health.version}</span>}
          {!health && <span className="text-rose-300">API offline</span>}
        </a>
      </header>

      <div className="flex min-h-0 flex-1">
        <aside className="scroll-thin flex w-80 shrink-0 flex-col gap-3 overflow-y-auto border-r border-[var(--hairline)] bg-[var(--surface)] p-4">
          <div className="flex items-center justify-between gap-2 rounded-md border border-slate-800 bg-slate-950/60 px-2.5 py-1.5">
            <span className="text-[11px] font-medium text-slate-400">Proces:</span>
            <div className="inline-flex rounded bg-slate-900 p-0.5" role="group" aria-label="Standaard productieproces">
              <button type="button" onClick={() => setDefaultMode('cnc')} title="Substractief verspanen (CNC frezen / draaien)"
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${defaultMode === 'cnc' ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-slate-200'}`}>
                Verspanen
              </button>
              <button type="button" onClick={() => setDefaultMode('fdm_print')} title="Additief (3D-printen)"
                className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${defaultMode === 'fdm_print' ? 'bg-emerald-600 text-white' : 'text-slate-400 hover:text-slate-200'}`}>
                3D-Printen
              </button>
            </div>
            <button
              type="button"
              onClick={toggleCollapseUpload}
              className="rounded px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              title={collapseUpload ? 'Uploadvak tonen' : 'Uploadvak inklappen voor langere projectlijst'}
              aria-expanded={!collapseUpload}
            >
              {collapseUpload ? '▾ Upload' : '▴'}
            </button>
          </div>
          {!collapseUpload && (
            <>
              <UploadDropzone onUploaded={onUploaded} showBlank={false} defaultMode={defaultMode} />
              <Menu label="+ Nieuw onderdeel" align="left" title="Zonder tekening beginnen, of een STEP / draaiwerk inlezen">
                <MenuLabel>Zonder AI</MenuLabel>
                <button className="btn" onClick={() => {
                  void api.blankJob({ manufacturing_mode: defaultMode } as Parameters<typeof api.blankJob>[0]).then((r) => {
                    try { localStorage.setItem('pts.sketchpad', '1') } catch { /* private mode */ }
                    setTab('spec')
                    onUploaded(r.job_id)
                  })
                }}>Leeg onderdeel (2D-schetsbord)</button>
                <a className="btn" href="/templates" onClick={(e) => { e.preventDefault(); navigate('/templates') }}>Uit een sjabloon</a>
                <a className="btn" href="/families" onClick={(e) => { e.preventDefault(); navigate('/families') }}>Productfamilie</a>
                <MenuLabel>Andere invoer</MenuLabel>
                <button className="btn" onClick={() => setNewModal('dual')}>STEP + PDF (klant-3D)</button>
                <button className="btn" onClick={() => setNewModal('turn')}>Draaiwerk / turn-mill</button>
              </Menu>
            </>
          )}
          <div className="mt-1 min-h-0 flex-1">
            <JobList jobs={jobs} selectedId={jobId} onSelect={selectJob} onCancel={(id) => void onCancel(id)} />
          </div>
        </aside>

        <main className="flex min-h-0 min-w-0 flex-1 flex-col">
          {!job ? (
            <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center text-slate-500">
              <p className="text-lg text-slate-300">Sleep een werktekening links in het uploadvak</p>
              <p className="max-w-lg text-sm">
                PDF, foto, schets, DXF of STEP. De AI leest de tekening; daarna bouwt deterministische code de STEP, de
                ISO-tekening, het CAM-plan en de NC. Of begin zonder tekening via <em>+ Nieuw onderdeel</em>.
              </p>
            </div>
          ) : (
            <>
              {/* job header: identity, version, the 3 everyday actions; everything else under "Acties" */}
              <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 bg-slate-950/60 px-3 py-2">
                <h2 className="max-w-[40ch] truncate text-base font-semibold text-slate-100" title={job.filename}>{job.filename}</h2>
                <span className={`rounded px-1.5 py-0.5 text-xs ${running ? 'bg-sky-500/15 text-sky-200' : job.status === 'ready' ? 'bg-emerald-500/15 text-emerald-300' : job.status === 'cancelled' ? 'bg-slate-700/60 text-slate-300' : (job.status === 'awaiting_dimensions' || job.status === 'awaiting_step') ? 'bg-amber-500/15 text-amber-200' : 'bg-rose-500/15 text-rose-300'}`}>
                  {STATUS_LABEL[job.status] ?? job.status}
                </span>
                {mode === 'dual_input' && <span className="rounded border border-indigo-700/70 bg-indigo-500/15 px-1.5 py-0.5 text-xs text-indigo-200">STEP+PDF</span>}
                {mode === 'turn_mill' && <span className="rounded border border-cyan-700/70 bg-cyan-500/15 px-1.5 py-0.5 text-xs text-cyan-200">Draaiwerk</span>}
                {isMeshJob && <span className="rounded border border-emerald-700/70 bg-emerald-500/15 px-1.5 py-0.5 text-xs text-emerald-200">Mesh STL/3MF</span>}
                {spec?.part_name && <span className="truncate font-mono text-xs text-slate-400">{spec.part_name}</span>}
                {/* 1-click switchable Manufacturing Lens: Subtractive (CNC) <-> Additive (3D Print) */}
                <div className="inline-flex rounded-md border border-slate-700 bg-slate-900 p-0.5" role="group" aria-label="Productieproces">
                  <button
                    type="button"
                    disabled={isMeshJob}
                    title={isMeshJob ? 'Mesh-uploads (STL/3MF) zijn voor additief (3D-printen); upload een STEP of PDF voor substractief verspanen' : 'Substractief verspanen (CNC frezen / draaien)'}
                    onClick={() => void switchJobMode('cnc')}
                    className={`rounded px-2 py-0.5 text-xs font-medium transition ${!isPrintMode ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-slate-200 disabled:opacity-40'}`}
                  >
                    Verspanen
                  </button>
                  <button
                    type="button"
                    title="Additief (3D-printen) — zonder verspaningsdata te verliezen"
                    onClick={() => void switchJobMode('fdm_print')}
                    className={`rounded px-2 py-0.5 text-xs font-medium transition ${isPrintMode ? 'bg-emerald-600 text-white' : 'text-slate-400 hover:text-slate-200'}`}
                  >
                    3D-Printen
                  </button>
                </div>
                <div className="ml-auto flex flex-wrap items-center gap-1.5">
                  {running && (
                    <button
                      type="button"
                      disabled={cancelling}
                      onClick={() => void onCancel()}
                      className="btn border-amber-700/70 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25"
                      title="Lopende pipeline-job annuleren zonder te verwijderen"
                    >
                      {cancelling ? 'Annuleren…' : '■ Annuleren'}
                    </button>
                  )}
                  {classic && job.versions.length > 0 && (
                    <select className="sel-input" aria-label="Versie" value={viewVersion ?? ''} onChange={(e) => setViewVersion(e.target.value === '' ? null : Number(e.target.value))}>
                      <option value="">actueel (v{job.current_version})</option>
                      {[...job.versions].reverse().map((v) => (
                        <option key={v.version} value={v.version}>v{v.version} · {SOURCE_LABEL[v.source] ?? v.source}</option>
                      ))}
                    </select>
                  )}
                  {isPrintMode && built && (
                    <>
                      <button type="button" className="btn btn-primary" disabled={printExportBusy} onClick={() => void quickExport3mfStl('3mf')}>
                        {printExportBusy ? 'Exporteren…' : '3MF'}
                      </button>
                      <button type="button" className="btn" disabled={printExportBusy} onClick={() => void quickExport3mfStl('stl')}>
                        STL
                      </button>
                    </>
                  )}
                  {art['model.step'] && (
                    <a className={`btn ${isPrintMode ? '' : 'btn-primary'}`} href={art['model.step']}>
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2}
                        strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                        <path d="M12 4v11m0 0-4-4m4 4 4-4M5 20h14" />
                      </svg>
                      STEP v{job.version}
                    </a>
                  )}
                  {classic && !isPrintMode && <IsoDrawing job={job} running={running} tick={renderTick} onGenerated={onDrawing} />}
                  {classic && !isPrintMode && <VerifyButton job={job} running={running} onDone={() => void loadJob()} />}
                  <Menu label="Acties">
                    {built && !isPrintMode && (
                      <>
                        <button className="btn" disabled={printExportBusy} onClick={() => void quickExport3mfStl('3mf')}>Exporteer .3MF (3D-print)</button>
                        <button className="btn" disabled={printExportBusy} onClick={() => void quickExport3mfStl('stl')}>Exporteer .STL (3D-print)</button>
                      </>
                    )}
                    {art['setup_sheet.pdf'] && <a className="btn" href={bust(art['setup_sheet.pdf'])} target="_blank" rel="noreferrer">Instelblad (PDF)</a>}
                    {classic && <a className="btn" href={`/shopfloor/${job.job_id}`} target="_blank" rel="noreferrer">Werkplaatsweergave (tablet)</a>}
                    {classic && <V2Actions job={job} running={running} softjawsOpen={softjawsOpen} setSoftjawsOpen={setSoftjawsOpen} full hostSoftjawModal={false} />}
                    <button className="btn" onClick={() => setShowLog((s) => !s)}>{showLog ? 'Verberg pipeline-log' : 'Toon pipeline-log'}</button>
                    <button className="btn btn-danger" disabled={running} onClick={() => void onDelete()}>Job verwijderen</button>
                  </Menu>
                </div>
              </div>

              <div className="space-y-2 px-3 pt-2">
                {failed && job.error && (
                  <div className="rounded-md border border-rose-800 bg-rose-500/10 px-3 py-2 text-sm text-rose-200">{job.error}</div>
                )}
                <ComplexityGatekeeperBanner job={job} onReload={() => { setEpoch((e) => e + 1); void loadJob(); void loadJobs() }} />
                <MissingDimensionsModal job={job} onRebuilt={onRebuilt} onReextract={onReextract} />
                {job.step_import && <StepImportNote complete={job.step_import.complete} />}
                <ProcessFlow
                  job={job}
                  events={events}
                  collapsed={collapseStepper}
                  onToggleCollapsed={toggleCollapseStepper}
                  onNavigate={(t) => {
                    if (tabs.find((x) => x.key === t && x.enabled)) setTab(t)
                  }}
                />
                {running || failed || job.status === 'cancelled' || showLog ? (
                  <PipelineProgress
                    job={job}
                    events={events}
                    live={live}
                    iterations={job.iteration_logs}
                    collapsed={collapsePipeline}
                    onToggleCollapsed={toggleCollapsePipeline}
                  />
                ) : (
                  <button className="flex w-full items-center gap-2 rounded-md border border-slate-800 bg-slate-900/60 px-3 py-1.5 text-left text-xs text-slate-400 hover:bg-slate-800/60"
                    onClick={() => { setShowLog(true); if (collapsePipeline) toggleCollapsePipeline() }} title="Pipeline-log tonen">
                    <span className="h-2 w-2 rounded-full bg-emerald-400" />
                    {job.message ?? 'Klaar'}
                    <span className="ml-auto text-slate-500">log ▸</span>
                  </button>
                )}
              </div>

              <div className="flex flex-wrap gap-1 border-b border-slate-800 px-3 pt-2" role="tablist" aria-label="Werkstappen">
                {tabs.map((t) => (
                  <button key={t.key} role="tab" aria-selected={activeTab === t.key} disabled={!t.enabled} title={t.enabled ? undefined : t.hint}
                    onClick={() => setTab(t.key)}
                    className={`-mb-px rounded-t-md border px-3 py-1.5 text-sm transition ${activeTab === t.key
                      ? 'border-slate-700 border-b-slate-950 bg-slate-950 font-medium text-slate-100'
                      : 'border-transparent text-slate-400 hover:text-slate-200 disabled:cursor-not-allowed disabled:opacity-40'}`}>
                    {t.label}
                  </button>
                ))}
              </div>

              <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-3" role="tabpanel">
                {activeTab === 'drawing' && (
                  isPrintMode && built ? (
                    <div className="grid gap-3 xl:h-full xl:min-h-[420px] xl:grid-cols-[1fr_440px]">
                      <div className="h-[62vh] min-h-[360px] xl:h-full">
                        <Step3DViewer
                          glbUrl={overhangOverlayOn && overhangGlbUrl ? bust(overhangGlbUrl) : bust(art['preview.glb'])}
                          keepMaterials={overhangOverlayOn && !!overhangGlbUrl}
                          hideOrtho
                        />
                      </div>
                      <PrintDfmPanel
                        job={job}
                        settings={printSettings}
                        printers={printers}
                        filaments={filaments}
                        overhangOverlayOn={overhangOverlayOn}
                        onToggleOverhangOverlay={(active, url) => {
                          setOverhangOverlayOn(active)
                          if (url) setOverhangGlbUrl(url)
                          setRenderTick((t) => t + 1)
                        }}
                        onSettingsChange={(patch) => setPrintSettings((cur) => ({ ...cur, ...patch }))}
                        onRepaired={(detail) => {
                          setJob(detail)
                          setRenderTick((t) => t + 1)
                          void loadJobs()
                        }}
                      />
                    </div>
                  ) : mode === 'dual_input' ? (
                    <div className="space-y-3">
                      <StepFaceBinder job={job} dfmHighlights={dfmHighlights} extraFaceColors={accFaceColors}
                        onBindingsUpdated={() => void loadJob()}
                        onXcafExported={() => { setQcTick((t) => t + 1); void loadJob() }} />
                      <Dfm3DOverlayPanel jobId={job.job_id} onHighlightsChange={setDfmHighlights} />
                    </div>
                  ) : mode === 'turn_mill' ? (
                    <div className="grid h-full gap-3 2xl:grid-cols-2">
                      <TurnMillSetupPanel job={job} onCompiled={() => { setRenderTick((t) => t + 1); setQcTick((t) => t + 1); void loadJob() }} />
                      <div className="h-[60vh] min-h-[320px]"><Step3DViewer glbUrl={bust(art['preview.glb'])} hideOrtho /></div>
                    </div>
                  ) : mode === 'parametric_family' ? (
                    <div className="grid h-full gap-3 xl:grid-cols-[1fr_380px]">
                      <div className="h-full min-h-[340px]">
                        <Step3DViewer glbUrl={femOverlayOn && femStressUrl ? bust(femStressUrl) : bust(art['preview.glb'])}
                          keepMaterials={femOverlayOn && !!femStressUrl} hideOrtho />
                      </div>
                      <FemStressOverlay jobId={job.job_id} showStressOverlay={femOverlayOn}
                        onToggleStressOverlay={(active, url) => { setFemOverlayOn(active); setFemStressUrl(url) }} />
                    </div>
                  ) : (
                    <div className="grid gap-3 xl:h-full xl:min-h-[420px] xl:grid-cols-2">
                      <div className="h-[62vh] min-h-[360px] xl:h-full">
                        {pdfUrl ? <PdfViewer url={pdfUrl} header={sourceToggle} /> : (
                          <section className="panel flex h-full items-center justify-center p-4 text-sm text-slate-500">
                            {running ? 'De ISO-tekening wordt gemaakt…' : 'Geen tekening voor deze versie.'}
                          </section>
                        )}
                      </div>
                      <div className="h-[62vh] min-h-[360px] xl:h-full">
                        <Step3DViewer glbUrl={art['preview.glb']} orthoUrl={bust(art['ortho_check.png'])} bboxMax={bboxMax} floorZ={g?.bbox_min_mm[2] ?? 0} />
                      </div>
                    </div>
                  )
                )}

                {activeTab === 'spec' && classic && (
                  <div className="grid h-full min-h-[480px] gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(320px,1fr)]">
                    <div className="h-full min-h-[480px]">
                      {spec ? (
                        <FeatureEditor jobId={job.job_id} spec={spec} version={job.version} report={report}
                          selectedId={selectedFeature} onSelect={setSelectedFeature} busy={running}
                          onRebuilt={onRebuilt} onReextract={onReextract} />
                      ) : <section className="panel p-3 text-sm text-slate-500">De PartSpec verschijnt na de extractie.</section>}
                    </div>
                    <div className="h-full min-h-[320px]">
                      <DfmWarningsPanel report={report} ambiguities={spec?.ambiguities ?? []}
                        critic={viewVersion === null ? job.critic : null} selectedFeature={selectedFeature} onSelectFeature={setSelectedFeature} />
                    </div>
                  </div>
                )}

                {activeTab === 'cam' && built && (
                  isPrintMode ? (
                    <PrintWorkspacePanel
                      jobId={job.job_id}
                      settings={printSettings}
                      printers={printers}
                      filaments={filaments}
                      onSettingsChange={(patch) => setPrintSettings((cur) => ({ ...cur, ...patch }))}
                      onSliced={() => {
                        setQuoteTick((t) => t + 1)
                        void loadJob()
                      }}
                    />
                  ) : (
                    <div className="space-y-3">
                      <FusionLivePanel jobId={job.job_id} onPlay={setBackplotTask} partMaterial={spec?.material ?? null} />
                      {classic && <SetupPlanPanel jobId={job.job_id} version={job.version} tick={renderTick} onSoftjaws={() => setSoftjawsOpen(true)} />}
                      <details className="panel group">
                        <summary className="panel-title cursor-pointer list-none select-none">
                          <span>Meer CAM-opties <span className="font-normal text-slate-400">· SOP-instellingen per stap, FreeCAD, NC-skelet zonder CAD</span></span>
                          <span className="text-slate-400 transition group-open:rotate-180">▾</span>
                        </summary>
                        <div className="grid gap-4 p-4 2xl:grid-cols-2">
                          <CamOrchestratorPanel jobId={job.job_id} version={job.version} />
                          {mode !== 'turn_mill' && <NcSkeletonPanel jobId={job.job_id} version={job.version} />}
                        </div>
                      </details>
                      <details className="panel group" open={mode === 'dual_input'}>
                        <summary className="panel-title cursor-pointer list-none select-none">
                          <span>5-assig &amp; meerdere opspanningen <span className="font-normal text-slate-400">· bereikbaarheid, 3+2-CAM voor vrije-vormdelen</span></span>
                          <span className="text-slate-400 transition group-open:rotate-180">▾</span>
                        </summary>
                        <div className="grid gap-4 p-4 xl:grid-cols-2">
                          <Accessibility5AxPanel jobId={job.job_id} onFaceColorsChange={mode === 'dual_input' ? setAccFaceColors : undefined} />
                          <MultiSetupHandoffCard jobId={job.job_id} onHandoffChanged={() => setQuoteTick((t) => t + 1)} />
                        </div>
                      </details>
                    </div>
                  )
                )}

                {activeTab === 'qc' && built && (
                  isPrintMode ? (
                    <div className="grid gap-3 2xl:grid-cols-2">
                      <PrintQuotePanel jobId={job.job_id} settings={printSettings} hasBrep={hasBrep} refreshKey={quoteTick} />
                      <QcReportPanel key={`${job.job_id}-${qcTick}`} jobId={job.job_id} version={job.version} />
                    </div>
                  ) : (
                    <div className="grid gap-3 2xl:grid-cols-2">
                      <QuoteV2Panel jobId={job.job_id} refreshKey={quoteTick} />
                      <QcReportPanel key={`${job.job_id}-${qcTick}`} jobId={job.job_id} version={job.version} />
                    </div>
                  )
                )}
              </div>
              {softjawsOpen && <SoftjawModal jobId={job.job_id} version={job.version} onClose={() => setSoftjawsOpen(false)} />}
            </>
          )}
        </main>
      </div>

      {newModal && (
        <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true" onClick={() => setNewModal(null)}>
          <div className="w-full max-w-md" onClick={(e) => e.stopPropagation()}>
            {newModal === 'dual'
              ? <DualInputUpload onUploaded={(id) => { setNewModal(null); onUploaded(id) }} />
              : <TurnMillUploadCard onUploaded={(id) => { setNewModal(null); onUploaded(id) }} />}
            <button className="btn mt-2 w-full" onClick={() => setNewModal(null)}>Sluiten</button>
          </div>
        </div>
      )}
    </div>
  )
}

type JobTab = 'drawing' | 'spec' | 'cam' | 'qc'

function Dot({ ok, warn, label, title }: { ok: boolean; warn?: boolean; label: string; title: string }) {
  const color = ok ? 'bg-emerald-400' : warn ? 'bg-amber-400' : 'bg-rose-500'
  return (
    <span className="flex items-center gap-1 text-slate-400" title={title}>
      <span className={`h-2 w-2 rounded-full ${color}`} aria-hidden />{label}
    </span>
  )
}
