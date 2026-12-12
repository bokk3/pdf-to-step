import { useCallback, useEffect, useState } from 'react'
import { api, type Health, type ServiceHealthItem } from '../api/client'

const SERVICE_LABELS: Record<string, string> = {
  database: 'SQLite Database',
  storage: 'Opslag (./data)',
  cad_kernel: 'CAD Kernel (build123d / OCCT)',
  deepseek_ai: 'DeepSeek Vision & Code AI',
  frontend_spa: 'Frontend Web-UI (SPA)',
  fusion_bridge: 'Autodesk Fusion Bridge (Tier 3)',
  freecad_headless: 'FreeCAD Headless CAM (Tier 2)',
  fem_solver: 'FEM Solver (Gmsh + CalculiX)',
  slicer_cli: '3D-Print Slicer CLI',
  printer_fleet: '3D-Printer Fleet Manager',
  watchfolder: 'Watch-Folder Ingest',
  webhooks: 'Webhook Outbox Dispatcher',
  remote_bridge: 'Tailscale / Cloudflare Bridge',
}

function badgeClass(status: string): string {
  switch (status) {
    case 'ok':
      return 'border-emerald-700/70 bg-emerald-500/15 text-emerald-300'
    case 'mock':
    case 'fallback':
    case 'manual_only':
    case 'local_only':
      return 'border-sky-700/70 bg-sky-500/15 text-sky-200'
    case 'offline':
    case 'unconfigured':
    case 'disabled':
      return 'border-slate-700 bg-slate-800/80 text-slate-400'
    case 'degraded':
      return 'border-amber-700/70 bg-amber-500/15 text-amber-200'
    default:
      return 'border-rose-700/70 bg-rose-500/15 text-rose-200'
  }
}

function dotClass(status: string): string {
  switch (status) {
    case 'ok':
      return 'bg-emerald-400'
    case 'mock':
    case 'fallback':
    case 'manual_only':
    case 'local_only':
      return 'bg-sky-400'
    case 'offline':
    case 'unconfigured':
    case 'disabled':
      return 'bg-slate-500'
    case 'degraded':
      return 'bg-amber-400'
    default:
      return 'bg-rose-500'
  }
}

function summarizeItem(key: string, item: ServiceHealthItem): string {
  if (item.error) return String(item.error)
  if (key === 'database') return `${item.jobs_count ?? 0} jobs · ${item.ms ?? 0} ms`
  if (key === 'storage') return `${item.free_gb ?? '?'} GB vrij`
  if (key === 'cad_kernel') {
    const ms = typeof item.ms === 'number' ? ` · compile ${item.ms} ms` : ''
    return `build123d ${item.build123d ?? '?'} · OCP ${item.ocp ?? '?'} · ${item.workers ?? 1} workers${ms}`
  }
  if (key === 'deepseek_ai') {
    if (item.mock) return 'Offline mock-modus'
    const base = `${item.vision_model} / ${item.code_model}`
    const eff = item.thinking_effective ? ` · thinking: ${item.thinking_effective}` : ''
    if (item.thinking_dropped) {
      const why = item.thinking_dropped_reason ? ` (${item.thinking_dropped_reason})` : ''
      return `${base}${eff}${why}`
    }
    return `${base}${eff}`
  }
  if (key === 'fusion_bridge') {
    return item.online
      ? `Online (${item.version ?? 'Fusion'} op ${item.hostname ?? '?'})`
      : item.hostname
        ? `Offline (laatst gezien ${item.last_seen_age_s ?? '?'}s geleden op ${item.hostname})`
        : 'Nog geen heartbeat ontvangen'
  }
  if (key === 'freecad_headless') return item.installed ? String(item.executable) : 'Niet geïnstalleerd (optioneel)'
  if (key === 'fem_solver') return item.mode === 'gmsh+calculix' ? 'Gmsh + CalculiX ccx actief' : 'Analytische fallback (< 10 ms)'
  if (key === 'slicer_cli') return item.installed ? `${item.slicer ?? 'CLI'} (${item.version ?? '?'})` : 'Niet geïnstalleerd (optioneel)'
  if (key === 'printer_fleet') {
    const net = Number(item.networked_printers ?? 0)
    const tot = Number(item.configured_printers ?? 0)
    if (typeof item.online_printers === 'number') return `${item.online_printers}/${net} online (${tot} totaal)`
    return `${net} netwerk / ${tot} geconfigureerd`
  }
  if (key === 'remote_bridge') {
    const parts: string[] = []
    if (item.tailscale_configured) parts.push('Tailscale')
    if (item.cloudflare_bridge_configured) parts.push('Cloudflare')
    return parts.length ? parts.join(' + ') : 'Alleen lokaal (127.0.0.1)'
  }
  return item.detail ? String(item.detail) : ''
}

export default function SystemHealthPanel() {
  const [health, setHealth] = useState<Health | null>(null)
  const [loading, setLoading] = useState(true)
  const [deepRunning, setDeepRunning] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [checkedAt, setCheckedAt] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async (deep: boolean) => {
    setError(null)
    if (deep) setDeepRunning(true)
    else setLoading(true)
    try {
      setHealth(await api.health(deep))
      setCheckedAt(new Date().toLocaleTimeString('nl-BE', { hour: '2-digit', minute: '2-digit', second: '2-digit' }))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
      setDeepRunning(false)
    }
  }, [])

  useEffect(() => {
    void load(false)
  }, [load])

  useEffect(() => {
    if (!autoRefresh) return
    const id = window.setInterval(() => {
      if (!deepRunning) void load(false)
    }, 15000)
    return () => window.clearInterval(id)
  }, [autoRefresh, deepRunning, load])

  const req = health?.services?.required ?? {}
  const opt = health?.services?.optional ?? {}

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <div className="panel flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold text-slate-100">Chamfer v{health?.version ?? '0.7.0'}</h2>
            {health && (
              <span className={`rounded-full border px-2 py-0.5 text-xs font-medium ${badgeClass(health.status)}`}>
                {health.status.toUpperCase()}
              </span>
            )}
            {health?.runtime && (
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                {health.runtime.environment} · {health.runtime.bind}
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Strict SemVer (<code className="font-mono">0.MINOR.PATCH</code> tot v1.0.0) ·{' '}
            <a
              className="text-sky-400 underline-offset-2 hover:underline"
              href="https://github.com/bokk3/Chamfer/releases"
              target="_blank"
              rel="noreferrer"
            >
              GitHub Releases &amp; Changelog
            </a>
            {health?.runtime ? ` · uptime ${Math.round(health.runtime.uptime_s)}s` : ''}
            {checkedAt ? ` · laatst gecheckt ${checkedAt}` : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
            <input type="checkbox" className="h-3.5 w-3.5 accent-sky-500" checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)} />
            <span>Auto (15s)</span>
          </label>
          <button type="button" className="btn" disabled={loading || deepRunning} onClick={() => void load(false)}>
            Vernieuwen
          </button>
          <button type="button" className="btn btn-primary" disabled={loading || deepRunning} onClick={() => void load(true)}>
            {deepRunning ? 'Diepe controle…' : 'Diepe controle (OCCT / AI / Printers)'}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-md border border-rose-800 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">{error}</div>
      )}

      {loading && !health ? (
        <div className="panel p-4 text-sm text-slate-400">Status ophalen…</div>
      ) : (
        <>
          <section className="panel p-4">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-100">Verplichte kernservices</h3>
              <span className="font-mono text-xs text-slate-400">
                {health?.summary?.required?.ok ?? 0}/{health?.summary?.required?.total ?? 0} OK
              </span>
            </div>
            <div className="grid gap-2 sm:grid-cols-3">
              {Object.entries(req).map(([k, item]) => (
                <div key={k} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 text-xs font-semibold text-slate-200">
                      <span className={`h-2 w-2 shrink-0 rounded-full ${dotClass(item.status)}`} />
                      {SERVICE_LABELS[k] ?? k}
                    </span>
                    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${badgeClass(item.status)}`}>
                      {item.status}
                    </span>
                  </div>
                  <p className="mt-1.5 break-all font-mono text-[11px] text-slate-400">{summarizeItem(k, item)}</p>
                </div>
              ))}
            </div>
          </section>

          <section className="panel p-4">
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-100">Optionele werkplaats- &amp; integratieservices</h3>
              <span className="font-mono text-xs text-slate-400">
                {health?.summary?.optional?.ok ?? 0}/{health?.summary?.optional?.total ?? 0} actief
              </span>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {Object.entries(opt).map(([k, item]) => (
                <div key={k} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2 text-xs font-semibold text-slate-200">
                      <span className={`h-2 w-2 shrink-0 rounded-full ${dotClass(item.status)}`} />
                      {SERVICE_LABELS[k] ?? k}
                    </span>
                    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${badgeClass(item.status)}`}>
                      {item.status}
                    </span>
                  </div>
                  <p className="mt-1.5 break-all font-mono text-[11px] text-slate-400">{summarizeItem(k, item)}</p>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
