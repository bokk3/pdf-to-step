import { useCallback, useEffect, useState } from 'react'
import {
  api,
  type FilamentProfile,
  type FleetStatusResponse,
  type PrintQueueItemView,
  type PrinterControlAction,
  type PrinterLiveStatus,
  type PrinterProfile,
} from '../api/client'
import type { JobSummary } from '../types/partSpec'
import { PageHeader } from '../components/BatchDashboard'
import { navigate } from '../router'

const PROTOCOL_BADGE: Record<string, string> = {
  moonraker: 'Moonraker / Klipper',
  octoprint: 'OctoPrint',
  prusalink: 'PrusaLink',
  bambu_lan: 'Bambu LAN (FTPS/MQTT)',
  none: 'Handmatig (SD/USB)',
}

const STATE_META: Record<string, { label: string; cls: string }> = {
  printing: { label: 'Printen', cls: 'border-sky-700/70 bg-sky-500/15 text-sky-200' },
  paused: { label: 'Gepauzeerd', cls: 'border-amber-700/70 bg-amber-500/15 text-amber-200' },
  finished: { label: 'Klaar · Bed vrijgeven', cls: 'border-emerald-700/70 bg-emerald-500/15 text-emerald-200' },
  idle: { label: 'Vrij', cls: 'border-emerald-800/70 bg-emerald-500/10 text-emerald-300' },
  error: { label: 'Fout', cls: 'border-rose-700/70 bg-rose-500/15 text-rose-200' },
  offline: { label: 'Offline', cls: 'border-slate-700 bg-slate-800/80 text-slate-400' },
  unconfigured: { label: 'Niet gekoppeld', cls: 'border-slate-800 bg-slate-900 text-slate-500' },
}

const QUEUE_STATUS_META: Record<string, { label: string; cls: string }> = {
  queued: { label: 'In wachtrij', cls: 'bg-slate-800 text-slate-200' },
  waiting_bed_clear: { label: 'Wacht op bed leeg', cls: 'bg-amber-500/20 text-amber-200' },
  printing: { label: 'Printen', cls: 'bg-sky-500/20 text-sky-200' },
  completed: { label: 'Voltooid', cls: 'bg-emerald-500/20 text-emerald-200' },
  failed: { label: 'Mislukt', cls: 'bg-rose-500/20 text-rose-200' },
  cancelled: { label: 'Geannuleerd', cls: 'bg-slate-800 text-slate-500' },
}

function fmtDuration(sec: number | null | undefined): string {
  if (sec == null || sec < 0) return '—'
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  if (h > 0) return `${h}u ${String(m).padStart(2, '0')}m`
  return `${m} min`
}

function fmtTemp(actual: number | null, target: number | null): string {
  if (actual == null && target == null) return '—'
  const a = actual != null ? `${actual.toFixed(0)}°C` : '—'
  const t = target != null && target > 0 ? ` / ${target.toFixed(0)}°C` : ''
  return `${a}${t}`
}

export default function PrinterManagerPage() {
  const [fleet, setFleet] = useState<FleetStatusResponse | null>(null)
  const [queue, setQueue] = useState<PrintQueueItemView[]>([])
  const [printers, setPrinters] = useState<PrinterProfile[]>([])
  const [filaments, setFilaments] = useState<FilamentProfile[]>([])
  const [jobs, setJobs] = useState<JobSummary[]>([])
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [loading, setLoading] = useState(true)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [banner, setBanner] = useState<{ ok: boolean; text: string } | null>(null)

  // Camera snapshot preview toggles + cache-busting tick per printer
  const [openCams, setOpenCams] = useState<Record<string, number>>({})
  const [camErrors, setCamErrors] = useState<Record<string, boolean>>({})

  // Add-to-queue form
  const [newJobId, setNewJobId] = useState('')
  const [newPrinterId, setNewPrinterId] = useState('')
  const [newFilamentId, setNewFilamentId] = useState('')
  const [newCopies, setNewCopies] = useState(1)
  const [newPriority, setNewPriority] = useState(5)
  const [newNotes, setNewNotes] = useState('')

  // Per-queue-item dispatch target & bed-clear confirmation state
  const [dispatchTarget, setDispatchTarget] = useState<Record<string, string>>({})
  const [confirmBedFor, setConfirmBedFor] = useState<{ queueId: string; printerId: string; msg: string } | null>(null)
  const [tempApiKey, setTempApiKey] = useState('')

  const loadStatic = useCallback(async () => {
    const [pLib, fLib, jList] = await Promise.all([
      api.getPrinters().catch(() => ({ schema_version: '1.0', profiles: [] })),
      api.getFilaments().catch(() => ({ schema_version: '1.0', filaments: [] })),
      api.listJobs().catch(() => []),
    ])
    setPrinters(pLib.profiles)
    setFilaments(fLib.filaments)
    const readyJobs = jList.filter((j) => j.status === 'ready')
    setJobs(readyJobs)
    setNewJobId((prev) => prev || readyJobs[0]?.job_id || '')
    setNewFilamentId((prev) => prev || fLib.filaments[0]?.id || '')
  }, [])

  const refreshLive = useCallback(async () => {
    try {
      const [fl, q] = await Promise.all([
        api.getFleetStatus(),
        api.listPrintQueue(true, false),
      ])
      setFleet(fl)
      setQueue(q)
    } catch (e) {
      setBanner({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadStatic()
    void refreshLive()
  }, [loadStatic, refreshLive])

  useEffect(() => {
    if (!autoRefresh) return
    const t = window.setInterval(() => {
      void refreshLive()
    }, 6000)
    return () => window.clearInterval(t)
  }, [autoRefresh, refreshLive])

  const onControl = async (printer: PrinterLiveStatus, action: PrinterControlAction) => {
    if (
      action === 'cancel' &&
      !window.confirm(`Weet je zeker dat je de actieve print op "${printer.printer_name}" wilt annuleren?`)
    ) {
      return
    }
    setBusyKey(`ctrl:${printer.printer_id}:${action}`)
    setBanner(null)
    try {
      const res = await api.controlPrinter(printer.printer_id, {
        action,
        api_key_override: tempApiKey.trim() || undefined,
      })
      setBanner({ ok: true, text: res.detail })
      await refreshLive()
    } catch (e) {
      setBanner({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusyKey(null)
    }
  }

  const onSetBedClear = async (printerId: string, clear: boolean) => {
    setBusyKey(`bed:${printerId}`)
    setBanner(null)
    try {
      await api.setPrinterBedClear(printerId, clear)
      setBanner({
        ok: true,
        text: clear ? 'Bouwbed gemarkeerd als leeg en vrijgegeven.' : 'Bouwbed gemarkeerd als bezet.',
      })
      await refreshLive()
    } catch (e) {
      setBanner({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setBusyKey(null)
    }
  }

  const onAddQueue = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newJobId) return
    setBusyKey('enqueue')
    setBanner(null)
    try {
      await api.enqueuePrintJob({
        job_id: newJobId,
        printer_id: newPrinterId,
        filament_id: newFilamentId,
        copies: Math.max(1, newCopies),
        priority: newPriority,
        notes: newNotes,
      })
      setNewNotes('')
      setNewCopies(1)
      setBanner({ ok: true, text: 'Onderdeel toegevoegd aan de printwachtrij.' })
      await refreshLive()
    } catch (err) {
      setBanner({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusyKey(null)
    }
  }

  const onDispatch = async (item: PrintQueueItemView, confirmBedClear = false) => {
    const chosenPrinter = dispatchTarget[item.id] ?? item.printer_id ?? ''
    setBusyKey(`dispatch:${item.id}`)
    setBanner(null)
    try {
      const res = await api.dispatchPrintQueueItem(item.id, {
        printer_id: chosenPrinter,
        confirm_bed_clear: confirmBedClear,
        api_key_override: tempApiKey.trim() || undefined,
      })
      setConfirmBedFor(null)
      setBanner({ ok: true, text: res.send.detail })
      await refreshLive()
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      if (msg.toLowerCase().includes('bouwbed') && msg.toLowerCase().includes('leeg')) {
        setConfirmBedFor({ queueId: item.id, printerId: chosenPrinter, msg })
      } else {
        setBanner({ ok: false, text: msg })
      }
    } finally {
      setBusyKey(null)
    }
  }

  const onCopyDone = async (item: PrintQueueItemView) => {
    setBusyKey(`done:${item.id}`)
    setBanner(null)
    try {
      const updated = await api.patchPrintQueueItem(item.id, { increment_completed: true })
      setBanner({
        ok: true,
        text:
          updated.status === 'completed'
            ? `${item.job_filename}: alle ${updated.copies} stuks voltooid!`
            : `${item.job_filename}: ${updated.copies_completed}/${updated.copies} klaar — maak het bed leeg voor het volgende stuk.`,
      })
      await refreshLive()
    } catch (err) {
      setBanner({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusyKey(null)
    }
  }

  const onDeleteQueue = async (queueId: string) => {
    setBusyKey(`del:${queueId}`)
    try {
      await api.deletePrintQueueItem(queueId)
      await refreshLive()
    } catch (err) {
      setBanner({ ok: false, text: err instanceof Error ? err.message : String(err) })
    } finally {
      setBusyKey(null)
    }
  }

  const toggleCam = (printerId: string) => {
    setCamErrors((prev) => ({ ...prev, [printerId]: false }))
    setOpenCams((prev) => {
      if (prev[printerId]) {
        const next = { ...prev }
        delete next[printerId]
        return next
      }
      return { ...prev, [printerId]: Date.now() }
    })
  }

  const activeQueueCount = queue.filter((q) => !['completed', 'cancelled'].includes(q.status)).length
  const summary = fleet?.summary ?? {}

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="3D-Printer Manager"
        subtitle="Live vlootstatus, bediening, webcams & printwachtrij (Moonraker · OctoPrint · PrusaLink · Bambu LAN)"
      />

      <div className="scroll-thin min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {/* Top KPI Bar & Global Controls */}
        <section className="panel flex flex-wrap items-center justify-between gap-3 p-3">
          <div className="flex flex-wrap items-center gap-4 text-xs">
            <div>
              <span className="text-slate-400">Printers:</span>{' '}
              <strong className="font-mono text-slate-100">{summary.total ?? printers.length}</strong>
            </div>
            <div>
              <span className="text-slate-400">Online:</span>{' '}
              <strong className="font-mono text-emerald-300">{summary.online ?? 0}</strong>
            </div>
            <div>
              <span className="text-slate-400">Printen:</span>{' '}
              <strong className="font-mono text-sky-300">{summary.printing ?? 0}</strong>
            </div>
            <div>
              <span className="text-slate-400">Vrij &amp; bed leeg:</span>{' '}
              <strong className="font-mono text-emerald-300">{summary.idle_ready ?? 0}</strong>
            </div>
            <div>
              <span className="text-slate-400">Bed vrijgeven:</span>{' '}
              <strong className={`font-mono ${(summary.needs_bed_clear ?? 0) > 0 ? 'text-amber-300' : 'text-slate-300'}`}>
                {summary.needs_bed_clear ?? 0}
              </strong>
            </div>
            <div>
              <span className="text-slate-400">Wachtrij:</span>{' '}
              <strong className="font-mono text-slate-100">{activeQueueCount}</strong>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              type="password"
              className="txt-input w-44 text-xs"
              placeholder="Tijdelijke API-key / Access Code"
              title="Optioneel: overschrijft env-var voor bediening/dispatch in deze sessie"
              value={tempApiKey}
              onChange={(e) => setTempApiKey(e.target.value)}
            />
            <label className="flex items-center gap-1.5 text-xs text-slate-300">
              <input
                type="checkbox"
                className="accent-sky-500"
                checked={autoRefresh}
                onChange={(e) => setAutoRefresh(e.target.checked)}
              />
              Auto-refresh (6s)
            </label>
            <button type="button" className="btn !py-1 text-xs" onClick={() => void refreshLive()}>
              Vernieuwen
            </button>
            <button
              type="button"
              className="btn !py-1 text-xs"
              onClick={() => navigate('/settings/printers')}
            >
              Printers instellen
            </button>
          </div>
        </section>

        {banner && (
          <div
            className={`rounded-md border px-3 py-2 text-xs ${
              banner.ok
                ? 'border-emerald-700/70 bg-emerald-500/10 text-emerald-200'
                : 'border-rose-700/70 bg-rose-500/10 text-rose-200'
            }`}
          >
            {banner.text}
          </div>
        )}

        {/* Fleet Cards Grid */}
        <section className="space-y-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-100">Geconfigureerde 3D-Printers</h2>
            {fleet?.checked_at && (
              <span className="font-mono text-[11px] text-slate-500">Laatste check: {fleet.checked_at}</span>
            )}
          </div>

          {loading ? (
            <p className="text-sm text-slate-400">Live printerstatus ophalen…</p>
          ) : !fleet || fleet.printers.length === 0 ? (
            <div className="panel p-4 text-sm text-slate-400">
              Nog geen 3D-printers geconfigureerd.{' '}
              <button
                type="button"
                className="text-sky-300 underline"
                onClick={() => navigate('/settings/printers')}
              >
                Voeg een printer toe via Instellingen → 3D-Printers
              </button>
              .
            </div>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {fleet.printers.map((p) => {
                const st = STATE_META[p.state] ?? STATE_META.offline
                const camTick = openCams[p.printer_id]
                const needsBedConfirm = !p.bed_clear || p.state === 'finished'
                return (
                  <div key={p.printer_id} className="panel flex flex-col justify-between gap-3 p-3.5">
                    <div className="space-y-2.5">
                      {/* Header */}
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-sm font-semibold text-slate-100">{p.printer_name}</div>
                          <div className="text-[11px] text-slate-400">
                            {p.manufacturer} · <span className="font-mono">{PROTOCOL_BADGE[p.protocol] ?? p.protocol}</span>
                          </div>
                        </div>
                        <span className={`shrink-0 rounded border px-2 py-0.5 text-[11px] font-medium ${st.cls}`}>
                          {st.label}
                        </span>
                      </div>

                      {/* Temperatures */}
                      <div className="grid grid-cols-3 gap-2 rounded-md border border-slate-800/80 bg-slate-950/60 p-2 text-xs">
                        <div>
                          <div className="text-[10px] uppercase text-slate-500">Nozzle</div>
                          <div className="font-mono text-slate-100">{fmtTemp(p.nozzle_temp_c, p.nozzle_target_c)}</div>
                        </div>
                        <div>
                          <div className="text-[10px] uppercase text-slate-500">Bed</div>
                          <div className="font-mono text-slate-100">{fmtTemp(p.bed_temp_c, p.bed_target_c)}</div>
                        </div>
                        <div>
                          <div className="text-[10px] uppercase text-slate-500">Kamer</div>
                          <div className="font-mono text-slate-100">
                            {p.chamber_temp_c != null ? `${p.chamber_temp_c.toFixed(0)}°C` : '—'}
                          </div>
                        </div>
                      </div>

                      {/* Progress / Active Job */}
                      {(p.current_file || p.progress_pct != null) && (
                        <div className="space-y-1 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <span className="truncate font-mono text-slate-200" title={p.current_file ?? ''}>
                              {p.current_file ?? 'Actieve print'}
                            </span>
                            <span className="shrink-0 font-mono font-semibold text-sky-300">
                              {p.progress_pct != null ? `${p.progress_pct.toFixed(1)}%` : ''}
                            </span>
                          </div>
                          {p.progress_pct != null && (
                            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                              <div
                                className="h-full bg-sky-500 transition-all"
                                style={{ width: `${Math.max(0, Math.min(100, p.progress_pct))}%` }}
                              />
                            </div>
                          )}
                          <div className="flex flex-wrap justify-between gap-2 text-[11px] text-slate-400">
                            <span>
                              Verstreken: <strong className="font-mono text-slate-300">{fmtDuration(p.elapsed_sec)}</strong>
                            </span>
                            <span>
                              Resterend: <strong className="font-mono text-slate-300">{fmtDuration(p.remaining_sec)}</strong>
                            </span>
                            {p.layer_current != null && (
                              <span>
                                Laag{' '}
                                <strong className="font-mono text-slate-300">
                                  {p.layer_current}
                                  {p.layer_total ? `/${p.layer_total}` : ''}
                                </strong>
                              </span>
                            )}
                          </div>
                        </div>
                      )}

                      {p.error && (
                        <div className="rounded border border-slate-800 bg-slate-950/70 px-2 py-1 text-[11px] text-amber-300">
                          {p.error}
                        </div>
                      )}

                      {/* Optional Webcam Snapshot Preview */}
                      {camTick && p.camera_snapshot_url && (
                        <div className="space-y-1 rounded-md border border-slate-800 bg-black/50 p-1.5">
                          {camErrors[p.printer_id] ? (
                            <div className="py-6 text-center text-xs text-slate-400">
                              Webcam-snapshot niet bereikbaar.
                            </div>
                          ) : (
                            <img
                              src={`${p.camera_snapshot_url}?t=${camTick}`}
                              alt={`Webcam ${p.printer_name}`}
                              className="max-h-48 w-full rounded object-contain"
                              onError={() => setCamErrors((prev) => ({ ...prev, [p.printer_id]: true }))}
                            />
                          )}
                          <div className="flex justify-end">
                            <button
                              type="button"
                              className="btn !px-2 !py-0.5 text-[11px]"
                              onClick={() => {
                                setCamErrors((prev) => ({ ...prev, [p.printer_id]: false }))
                                setOpenCams((prev) => ({ ...prev, [p.printer_id]: Date.now() }))
                              }}
                            >
                              Snapshot vernieuwen
                            </button>
                          </div>
                        </div>
                      )}
                    </div>

                    {/* Action Footer */}
                    <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-slate-800/80 pt-2.5">
                      <div className="flex flex-wrap gap-1.5">
                        {p.state === 'printing' && (
                          <button
                            type="button"
                            className="btn !px-2.5 !py-1 text-xs"
                            disabled={busyKey !== null}
                            onClick={() => void onControl(p, 'pause')}
                          >
                            Pauzeer
                          </button>
                        )}
                        {p.state === 'paused' && (
                          <button
                            type="button"
                            className="btn btn-primary !px-2.5 !py-1 text-xs"
                            disabled={busyKey !== null}
                            onClick={() => void onControl(p, 'resume')}
                          >
                            Hervat
                          </button>
                        )}
                        {(p.state === 'printing' || p.state === 'paused') && (
                          <button
                            type="button"
                            className="btn btn-danger !px-2.5 !py-1 text-xs"
                            disabled={busyKey !== null}
                            onClick={() => void onControl(p, 'cancel')}
                          >
                            Annuleer
                          </button>
                        )}
                        {needsBedConfirm && p.state !== 'printing' && (
                          <button
                            type="button"
                            className="btn border-emerald-700/80 bg-emerald-500/15 !px-2.5 !py-1 text-xs text-emerald-200"
                            disabled={busyKey !== null}
                            onClick={() => void onSetBedClear(p.printer_id, true)}
                          >
                            ✓ Bed is leeg
                          </button>
                        )}
                      </div>

                      <div className="flex flex-wrap gap-1.5">
                        {p.camera_available && (
                          <button
                            type="button"
                            className="btn !px-2 !py-1 text-xs"
                            onClick={() => toggleCam(p.printer_id)}
                          >
                            {camTick ? 'Verberg cam' : 'Webcam'}
                          </button>
                        )}
                        {p.web_ui_url && (
                          <a
                            className="btn !px-2 !py-1 text-xs"
                            href={p.web_ui_url}
                            target="_blank"
                            rel="noreferrer"
                            title="Open eigen webinterface (Mainsail / Fluidd / OctoPrint / PrusaLink)"
                          >
                            Open UI ↗
                          </a>
                        )}
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </section>

        {/* Print Queue Section */}
        <section className="panel space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Printwachtrij &amp; Automatische Printer-Matching</h2>
              <p className="text-xs text-slate-400">
                Plan onderdelen in met aantallen en prioriteit. Chamfer controleert bouwvolume, behuizing en vereist een &ldquo;Bed leeg&rdquo;-bevestiging vóór de volgende print.
              </p>
            </div>
          </div>

          {/* Add to Queue Form */}
          <form onSubmit={(e) => void onAddQueue(e)} className="grid gap-2 rounded-md border border-slate-800 bg-slate-950/60 p-3 sm:grid-cols-2 lg:grid-cols-6">
            <label className="block lg:col-span-2">
              <span className="field-label">Onderdeel (gereed)</span>
              <select className="sel-input w-full text-xs" value={newJobId} onChange={(e) => setNewJobId(e.target.value)}>
                {jobs.length === 0 && <option value="">Geen gereed 3D-onderdeel gevonden</option>}
                {jobs.map((j) => (
                  <option key={j.job_id} value={j.job_id}>
                    {j.filename} ({j.manufacturing_mode === 'fdm_print' ? '3D-print' : 'CNC'})
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="field-label">Doelprinter</span>
              <select className="sel-input w-full text-xs" value={newPrinterId} onChange={(e) => setNewPrinterId(e.target.value)}>
                <option value="">Auto-match (beste vrije)</option>
                {printers.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}</option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="field-label">Filament</span>
              <select className="sel-input w-full text-xs" value={newFilamentId} onChange={(e) => setNewFilamentId(e.target.value)}>
                {filaments.map((f) => (
                  <option key={f.id} value={f.id}>{f.name}</option>
                ))}
              </select>
            </label>

            <div className="grid grid-cols-2 gap-1.5">
              <label className="block">
                <span className="field-label">Stuks</span>
                <input
                  type="number"
                  min={1}
                  max={500}
                  className="num-input w-full"
                  value={newCopies}
                  onChange={(e) => setNewCopies(Math.max(1, Number(e.target.value) || 1))}
                />
              </label>
              <label className="block">
                <span className="field-label">Prio (1-10)</span>
                <input
                  type="number"
                  min={1}
                  max={10}
                  className="num-input w-full"
                  value={newPriority}
                  onChange={(e) => setNewPriority(Math.min(10, Math.max(1, Number(e.target.value) || 5)))}
                />
              </label>
            </div>

            <div className="flex items-end gap-1.5">
              <input
                className="txt-input min-w-0 flex-1 text-xs"
                placeholder="Notitie…"
                value={newNotes}
                onChange={(e) => setNewNotes(e.target.value)}
              />
              <button type="submit" className="btn btn-primary shrink-0 !py-1.5 text-xs" disabled={!newJobId || busyKey !== null}>
                + Toevoegen
              </button>
            </div>
          </form>

          {/* Bed-Clear Confirmation Safety Gate */}
          {confirmBedFor && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-600/80 bg-amber-500/15 px-3 py-2.5 text-xs text-amber-100">
              <span>⚠ {confirmBedFor.msg}</span>
              <div className="flex gap-2">
                <button
                  type="button"
                  className="btn border-emerald-600 bg-emerald-600/80 !py-1 text-xs text-white"
                  onClick={() => {
                    const item = queue.find((q) => q.id === confirmBedFor.queueId)
                    if (item) void onDispatch(item, true)
                  }}
                >
                  Ja, bed is leeg — start print
                </button>
                <button type="button" className="btn !py-1 text-xs" onClick={() => setConfirmBedFor(null)}>
                  Annuleren
                </button>
              </div>
            </div>
          )}

          {/* Queue Items List */}
          {queue.length === 0 ? (
            <p className="text-xs text-slate-500">
              De printwachtrij is leeg. Voeg hierboven een onderdeel toe of klik op <em>+ In printwachtrij</em> bij een job.
            </p>
          ) : (
            <div className="divide-y divide-slate-800/80 rounded-md border border-slate-800">
              {queue.map((item) => {
                const qm = QUEUE_STATUS_META[item.status] ?? QUEUE_STATUS_META.queued
                const compat = item.compatible_printers.filter((c) => c.compatible)
                const selectedPid = dispatchTarget[item.id] ?? item.printer_id ?? ''
                const isDone = item.status === 'completed' || item.status === 'cancelled'
                return (
                  <div key={item.id} className="flex flex-wrap items-center justify-between gap-3 p-3 text-xs">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <a
                          href={`/#job=${item.job_id}`}
                          className="font-semibold text-sky-300 hover:underline"
                          onClick={(e) => {
                            e.preventDefault()
                            navigate(`/#job=${item.job_id}`)
                          }}
                        >
                          {item.job_filename}
                        </a>
                        <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${qm.cls}`}>{qm.label}</span>
                        <span className="font-mono text-slate-300">
                          {item.copies_completed}/{item.copies} stuks
                        </span>
                        <span className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                          P{item.priority}
                        </span>
                        {item.filament_id && <span className="text-slate-400">{item.filament_id}</span>}
                        {item.has_gcode ? (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">.GCODE</span>
                        ) : item.has_threemf ? (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] text-sky-300">.3MF</span>
                        ) : (
                          <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-300">Nog niet geslicet</span>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                        <span>Compatibel:</span>
                        {compat.length === 0 ? (
                          <span className="text-rose-300">Geen passende printer (bouwvolume/behuizing)</span>
                        ) : (
                          compat.slice(0, 4).map((c) => (
                            <span
                              key={c.printer_id}
                              title={c.reasons.join(' · ')}
                              className={`rounded px-1.5 py-0.5 ${
                                c.ready_now
                                  ? 'bg-emerald-500/15 text-emerald-300'
                                  : 'bg-slate-800 text-slate-300'
                              }`}
                            >
                              {c.printer_name}
                            </span>
                          ))
                        )}
                        {item.notes && <span className="ml-2 italic text-slate-400">“{item.notes}”</span>}
                      </div>

                      {item.last_error && <div className="text-[11px] text-rose-300">⚠ {item.last_error}</div>}
                    </div>

                    {/* Queue Item Actions */}
                    <div className="flex flex-wrap items-center gap-1.5">
                      {!isDone && (
                        <>
                          <select
                            className="sel-input !py-1 text-xs"
                            aria-label="Kies printer voor start"
                            value={selectedPid}
                            onChange={(e) => setDispatchTarget((prev) => ({ ...prev, [item.id]: e.target.value }))}
                          >
                            <option value="">Auto-match</option>
                            {printers.map((p) => (
                              <option key={p.id} value={p.id}>{p.name}</option>
                            ))}
                          </select>
                          <button
                            type="button"
                            className="btn btn-primary !px-2.5 !py-1 text-xs"
                            disabled={busyKey !== null}
                            onClick={() => void onDispatch(item, false)}
                          >
                            {busyKey === `dispatch:${item.id}` ? 'Starten…' : 'Start print'}
                          </button>
                          <button
                            type="button"
                            className="btn border-emerald-700/70 !px-2.5 !py-1 text-xs text-emerald-200"
                            disabled={busyKey !== null}
                            title="Markeer 1 stuk als klaar (vraagt daarna om bed leeg te maken voor volgend stuk)"
                            onClick={() => void onCopyDone(item)}
                          >
                            Stuk klaar ✓
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        className="btn btn-danger !px-2 !py-1 text-xs"
                        disabled={busyKey !== null}
                        onClick={() => void onDeleteQueue(item.id)}
                      >
                        ✕
                      </button>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
