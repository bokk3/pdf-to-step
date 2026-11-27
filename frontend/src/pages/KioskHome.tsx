import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type KioskJobItem, type TailscaleUser } from '../api/client'
import CamOrchestratorPanel from '../components/CamOrchestratorPanel'
import NcSkeletonPanel from '../components/NcSkeletonPanel'
import PdfViewer from '../components/PdfViewer'
import QcReportPanel from '../components/QcReportPanel'
import Step3DViewer from '../components/Step3DViewer'
import { navigate } from '../router'
import type { JobDetail } from '../types/partSpec'

interface BarcodeDetectorLike {
  detect: (source: HTMLVideoElement) => Promise<{ rawValue?: string }[]>
}
type BarcodeDetectorCtor = new (opts?: { formats?: string[] }) => BarcodeDetectorLike

type KioskTab = '3d' | 'docs' | 'nc' | 'qc'

function extractJobIdFromScan(raw: string): string | null {
  const txt = raw.trim()
  const mUrl = txt.match(/\/(?:shopfloor|jobs|quote)\/([a-f0-9]{8,24})/i)
  if (mUrl) return mUrl[1]
  const mHash = txt.match(/#job=([a-f0-9]{8,24})/i)
  if (mHash) return mHash[1]
  if (/^[a-f0-9]{8,24}$/i.test(txt)) return txt
  return null
}

/** v3.0 Agent 20: High-contrast tablet Shopfloor Kiosk (/kiosk) with 4 large touch tabs. */
export default function KioskHome() {
  const [user, setUser] = useState<TailscaleUser | null>(null)
  const [query, setQuery] = useState('')
  const [qrInput, setQrInput] = useState('')
  const [showQrModal, setShowQrModal] = useState(false)
  const [cameraActive, setCameraActive] = useState(false)
  const [cameraErr, setCameraErr] = useState<string | null>(null)
  const videoRef = useRef<HTMLVideoElement>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const [jobs, setJobs] = useState<KioskJobItem[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<JobDetail | null>(null)
  const [tab, setTab] = useState<KioskTab>('3d')
  const [docSource, setDocSource] = useState<'setup' | 'drawing'>('setup')

  const stopCamera = useCallback(() => {
    streamRef.current?.getTracks().forEach((t) => t.stop())
    streamRef.current = null
    if (videoRef.current) videoRef.current.srcObject = null
    setCameraActive(false)
  }, [])

  useEffect(() => {
    if (!showQrModal) {
      stopCamera()
      setCameraErr(null)
    }
  }, [showQrModal, stopCamera])

  useEffect(() => {
    if (!cameraActive) return
    let cancelled = false
    let timer: number | undefined

    const start = async () => {
      setCameraErr(null)
      const BarcodeDetectorApi = (window as unknown as { BarcodeDetector?: BarcodeDetectorCtor }).BarcodeDetector
      if (!navigator.mediaDevices?.getUserMedia) {
        setCameraErr('Camera niet beschikbaar (vereist HTTPS/Tailscale). Gebruik de USB/Bluetooth scanner of plak een Job-ID.')
        setCameraActive(false)
        return
      }
      if (!BarcodeDetectorApi) {
        setCameraErr('Live QR-herkenning wordt door deze browser niet ondersteund. Gebruik Chrome/Edge of een USB/Bluetooth scanner.')
        setCameraActive(false)
        return
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } })
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop())
          return
        }
        streamRef.current = stream
        if (videoRef.current) {
          videoRef.current.srcObject = stream
          await videoRef.current.play().catch(() => undefined)
        }
        const detector = new BarcodeDetectorApi({ formats: ['qr_code'] })
        timer = window.setInterval(() => {
          const vid = videoRef.current
          if (!vid || vid.readyState < 2) return
          void detector
            .detect(vid)
            .then((codes) => {
              for (const c of codes) {
                if (!c.rawValue) continue
                const foundId = extractJobIdFromScan(c.rawValue)
                if (foundId) {
                  setSelectedId(foundId)
                  setShowQrModal(false)
                  setQrInput('')
                  stopCamera()
                  break
                }
              }
            })
            .catch(() => undefined)
        }, 250)
      } catch (e) {
        if (!cancelled) {
          setCameraErr(`Camera starten mislukt: ${e instanceof Error ? e.message : String(e)}`)
          setCameraActive(false)
        }
      }
    }

    void start()
    return () => {
      cancelled = true
      if (timer !== undefined) window.clearInterval(timer)
      streamRef.current?.getTracks().forEach((t) => t.stop())
      streamRef.current = null
    }
  }, [cameraActive, stopCamera])

  const loadJobs = useCallback((q: string) => {
    api.kioskJobs(q).then((list) => {
      setJobs(list)
      setSelectedId((prev) => prev ?? list[0]?.job_id ?? null)
    }).catch(() => undefined)
  }, [])

  useEffect(() => {
    api.getAuthMe().then(setUser).catch(() => undefined)
    loadJobs('')
  }, [loadJobs])

  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      return
    }
    api.getJob(selectedId).then(setDetail).catch(() => setDetail(null))
  }, [selectedId])

  const onSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const directId = extractJobIdFromScan(query)
    if (directId) {
      setSelectedId(directId)
      return
    }
    loadJobs(query)
  }

  const onQrSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const id = extractJobIdFromScan(qrInput)
    if (id) {
      setSelectedId(id)
      setShowQrModal(false)
      setQrInput('')
    }
  }

  const art = detail?.artifacts ?? {}
  const g = detail?.dfm_report?.geometry
  const bboxMax: [number, number, number] = g ? g.bbox_max_mm : [100, 60, 20]
  const docUrl =
    docSource === 'setup'
      ? (typeof art['setup_sheet.pdf'] === 'string' ? art['setup_sheet.pdf'] : typeof art['drawing.pdf'] === 'string' ? art['drawing.pdf'] : null)
      : (typeof art['drawing.pdf'] === 'string' ? art['drawing.pdf'] : typeof art['original.pdf'] === 'string' ? art['original.pdf'] : null)

  return (
    <div className="flex h-full flex-col bg-slate-950 text-slate-100">
      {/* High-contrast kiosk top bar */}
      <header className="flex flex-wrap items-center gap-3 border-b-2 border-slate-700 bg-slate-900 px-4 py-2.5">
        <button
          className="btn min-h-[48px] px-3 text-base font-bold"
          onClick={() => navigate('/')}
        >
          ← Engineering
        </button>
        <div className="text-lg font-extrabold tracking-tight text-sky-300">SHOPFLOOR KIOSK</div>

        <form onSubmit={onSearchSubmit} className="flex min-w-[240px] flex-1 gap-2">
          <input
            className="txt-input min-h-[48px] flex-1 border-2 border-slate-600 bg-slate-950 px-3 text-base"
            placeholder="Zoek onderdeel, tekeningnr, klant of scan QR…"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              loadJobs(e.target.value)
            }}
          />
          <button
            type="button"
            className="btn btn-primary min-h-[48px] px-4 text-base font-bold"
            onClick={() => setShowQrModal((v) => !v)}
          >
            QR-Scan
          </button>
        </form>

        {user && (
          <div className="rounded border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-300">
            <div className="font-semibold text-slate-100">{user.name}</div>
            <div className="font-mono text-[11px] uppercase text-sky-400">{user.role}</div>
          </div>
        )}
      </header>

      {showQrModal && (
        <div className="space-y-2 border-b border-sky-700 bg-sky-950/60 px-4 py-3">
          <form onSubmit={onQrSubmit} className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold text-sky-200">
              Scan QR-code met camera/scanner of plak URL/Job-ID:
            </span>
            <input
              autoFocus
              className="txt-input min-h-[48px] min-w-[240px] flex-1 font-mono text-base"
              placeholder="https://.../shopfloor/abc123def456 of abc123def456"
              value={qrInput}
              onChange={(e) => setQrInput(e.target.value)}
            />
            <button
              className={`btn min-h-[48px] px-4 text-base font-bold ${cameraActive ? 'border-rose-600 text-rose-200' : 'border-sky-500 text-sky-200'}`}
              type="button"
              onClick={() => (cameraActive ? stopCamera() : setCameraActive(true))}
            >
              {cameraActive ? 'Stop camera' : 'Camera QR'}
            </button>
            <button className="btn btn-primary min-h-[48px] px-4 text-base font-bold" type="submit">
              Open job
            </button>
            <button className="btn min-h-[48px] px-3 text-base" type="button" onClick={() => setShowQrModal(false)}>
              Sluiten
            </button>
          </form>
          {cameraErr && <div className="text-xs text-amber-300">{cameraErr}</div>}
          {cameraActive && (
            <div className="flex items-center gap-3">
              <video
                ref={videoRef}
                playsInline
                muted
                autoPlay
                className="h-44 w-64 rounded-lg border-2 border-sky-500 bg-black object-cover"
              />
              <p className="text-xs text-sky-200">Richt de tabletcamera op de QR-code van het instelblad of meetrapport…</p>
            </div>
          )}
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {/* Left job selector list (touch-friendly) */}
        <aside className="scroll-thin max-h-56 w-full shrink-0 overflow-y-auto border-b border-slate-800 bg-slate-900/60 p-2 md:max-h-none md:w-72 md:border-b-0 md:border-r">
          <div className="mb-2 px-1 text-xs font-bold uppercase tracking-wide text-slate-400">
            Actieve werkbonnen ({jobs.length})
          </div>
          <div className="space-y-1.5">
            {jobs.map((j) => {
              const active = j.job_id === selectedId
              return (
                <button
                  key={j.job_id}
                  onClick={() => setSelectedId(j.job_id)}
                  className={`flex min-h-[56px] w-full flex-col rounded-lg border-2 p-2.5 text-left transition ${
                    active
                      ? 'border-sky-400 bg-sky-950/60 text-white'
                      : 'border-slate-800 bg-slate-950/80 text-slate-200 hover:border-slate-600'
                  }`}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <span className="truncate text-sm font-bold">{j.part_number || j.part_name}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                        j.qc_status === 'PASSED'
                          ? 'bg-emerald-500/20 text-emerald-300'
                          : j.qc_status === 'FAILED'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'bg-slate-800 text-slate-300'
                      }`}
                    >
                      QC: {j.qc_status}
                    </span>
                  </div>
                  <div className="mt-0.5 flex w-full items-center justify-between text-xs text-slate-400">
                    <span className="truncate">{j.material || j.filename}</span>
                    <span className="font-mono">v{j.current_version}</span>
                  </div>
                </button>
              )
            })}
            {jobs.length === 0 && (
              <div className="p-4 text-center text-sm text-slate-500">Geen jobs gevonden.</div>
            )}
          </div>
        </aside>

        {/* Main 4-tab Kiosk workspace */}
        <main className="flex min-h-0 flex-1 flex-col">
          {detail ? (
            <>
              {/* 4 large touch tabs */}
              <div className="grid grid-cols-2 gap-2 border-b-2 border-slate-800 bg-slate-900/90 p-2.5 lg:grid-cols-4">
                {([
                  ['3d', '1. 3D & Maten'],
                  ['docs', '2. Tekening & Opspanblad'],
                  ['nc', '3. NC-Skelet'],
                  ['qc', '4. Eindcontrole (QC)'],
                ] as const).map(([k, label]) => (
                  <button
                    key={k}
                    onClick={() => setTab(k)}
                    className={`min-h-[54px] rounded-lg border-2 px-3 text-base font-bold transition ${
                      tab === k
                        ? 'border-sky-400 bg-sky-600 text-white shadow'
                        : 'border-slate-700 bg-slate-950 text-slate-200 hover:border-slate-500'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-3">
                {tab === '3d' && (
                  <div className="space-y-3">
                    <div className="grid gap-2 rounded-lg border border-slate-700 bg-slate-900 p-3 sm:grid-cols-4">
                      <div>
                        <div className="field-label">Onderdeel</div>
                        <div className="text-base font-bold">{detail.part_spec?.part_name || detail.filename}</div>
                      </div>
                      <div>
                        <div className="field-label">Materiaal</div>
                        <div className="text-base font-semibold text-sky-300">{detail.part_spec?.material || '—'}</div>
                      </div>
                      <div>
                        <div className="field-label">Buitenmaten (mm)</div>
                        <div className="font-mono text-base font-bold">
                          {detail.part_spec
                            ? `${detail.part_spec.stock.length_x} × ${detail.part_spec.stock.width_y} × ${detail.part_spec.stock.thickness_z}`
                            : '—'}
                        </div>
                      </div>
                      <div>
                        <div className="field-label">Tolerantie</div>
                        <div className="font-mono text-base">{detail.part_spec?.general_tolerance || 'ISO 2768-mK'}</div>
                      </div>
                    </div>
                    <div className="h-[58vh] min-h-[360px]">
                      <Step3DViewer
                        glbUrl={
                          typeof art['preview.glb'] === 'string'
                            ? art['preview.glb']
                            : typeof art['preview_faces.glb'] === 'string'
                              ? art['preview_faces.glb']
                              : undefined
                        }
                        orthoUrl={typeof art['ortho_check.png'] === 'string' ? art['ortho_check.png'] : undefined}
                        bboxMax={bboxMax}
                        floorZ={g?.bbox_min_mm[2] ?? 0}
                      />
                    </div>
                  </div>
                )}

                {tab === 'docs' && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap gap-2">
                      <button
                        className={`btn min-h-[48px] px-4 text-base font-semibold ${docSource === 'setup' ? 'btn-primary' : ''}`}
                        onClick={() => setDocSource('setup')}
                      >
                        Opspanblad (setup_sheet.pdf)
                      </button>
                      <button
                        className={`btn min-h-[48px] px-4 text-base font-semibold ${docSource === 'drawing' ? 'btn-primary' : ''}`}
                        onClick={() => setDocSource('drawing')}
                      >
                        EN ISO Tekening (drawing.pdf)
                      </button>
                    </div>
                    <div className="h-[62vh] min-h-[400px]">
                      {docUrl ? (
                        <PdfViewer url={docUrl} />
                      ) : (
                        <div className="panel flex h-full items-center justify-center text-slate-400">
                          Geen PDF beschikbaar voor deze job.
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {tab === 'nc' &&
                  (detail.input_mode === 'dual_input' ? (
                    <CamOrchestratorPanel jobId={detail.job_id} version={detail.version} />
                  ) : (
                    <NcSkeletonPanel jobId={detail.job_id} version={detail.version} kiosk />
                  ))}
                {tab === 'qc' && <QcReportPanel jobId={detail.job_id} version={detail.version} kiosk />}
              </div>
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center p-8 text-center text-lg text-slate-400">
              Selecteer een werkbon links of scan een QR-code om te starten.
            </div>
          )}
        </main>
      </div>
    </div>
  )
}
