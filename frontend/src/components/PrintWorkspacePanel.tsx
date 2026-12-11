import { useEffect, useState } from 'react'
import {
  api,
  formatBytes,
  type FilamentProfile,
  type MeshResolution,
  type PrintExportResponse,
  type PrintHealth,
  type PrintRunRecord,
  type PrintSettings,
  type PrintSliceResult,
  type PrinterProfile,
  type SupportMode,
} from '../api/client'
import { navigate } from '../router'

interface Props {
  jobId: string
  settings: PrintSettings
  printers: PrinterProfile[]
  filaments: FilamentProfile[]
  onSettingsChange: (patch: Partial<PrintSettings>) => void
  onSliced: () => void
}

function fmtMinutes(min: number): string {
  const h = Math.floor(min / 60)
  const m = Math.round(min % 60)
  return h > 0 ? `${h}u ${String(m).padStart(2, '0')}m` : `${m} min`
}

export default function PrintWorkspacePanel({
  jobId,
  settings,
  printers,
  filaments,
  onSettingsChange,
  onSliced,
}: Props) {
  const [health, setHealth] = useState<PrintHealth | null>(null)
  const [runs, setRuns] = useState<PrintRunRecord[]>([])
  const [lastExport, setLastExport] = useState<PrintExportResponse | null>(null)
  const [lastSlice, setLastSlice] = useState<PrintSliceResult | null>(null)
  const [busy, setBusy] = useState<'export' | 'slice' | 'prusalink' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [prusaMsg, setPrusaMsg] = useState<string | null>(null)
  const [startPrint, setStartPrint] = useState(false)
  const [apiKeyOverride, setApiKeyOverride] = useState('')

  useEffect(() => {
    api.getPrintHealth().then(setHealth).catch(() => setHealth(null))
  }, [])

  useEffect(() => {
    setLastExport(null)
    setLastSlice(null)
    setPrusaMsg(null)
    setError(null)
    api.listPrintRuns(jobId).then(setRuns).catch(() => setRuns([]))
  }, [jobId])

  const selectedPrinter = printers.find((p) => p.id === settings.printer_id) ?? printers[0]
  const selectedFilament = filaments.find((f) => f.id === settings.filament_id) ?? filaments[0]

  const doExport = async () => {
    setBusy('export')
    setError(null)
    try {
      const res = await api.exportPrintFiles(jobId, settings)
      setLastExport(res)
      onSliced()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const doSlice = async () => {
    setBusy('slice')
    setError(null)
    setPrusaMsg(null)
    try {
      const res = await api.slicePrint(jobId, settings, true)
      setLastSlice(res)
      const list = await api.listPrintRuns(jobId)
      setRuns(list)
      onSliced()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const doPrusaLink = async () => {
    setBusy('prusalink')
    setError(null)
    setPrusaMsg(null)
    try {
      const res = await api.sendToPrusaLink(jobId, {
        printer_id: settings.printer_id,
        artifact_key: 'gcode',
        start_print: startPrint,
        api_key_override: apiKeyOverride.trim() || undefined,
      })
      setPrusaMsg(res.detail)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(null)
    }
  }

  const hasGcode = Boolean(lastSlice?.output_files?.gcode || runs.some((r) => r.output_files?.gcode))

  return (
    <div className="space-y-4">
      {/* Live Slicer Tier Health Bar */}
      <div className="panel p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <span className="flex items-center gap-1.5 font-medium text-slate-200">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              Tier 1 · Estimator &amp; 3MF/STL (Online)
            </span>
            <span className="flex items-center gap-1.5 text-slate-300" title={health?.prusaslicer_cli.detail}>
              <span
                className={`h-2 w-2 rounded-full ${
                  health?.prusaslicer_cli.available ? 'bg-emerald-400' : 'bg-amber-400'
                }`}
              />
              Tier 2 · PrusaSlicer CLI:{' '}
              {health?.prusaslicer_cli.available
                ? `Online (${health.prusaslicer_cli.version})`
                : 'Niet geïnstalleerd (3MF openen in PrusaSlicer werkt altijd)'}
            </span>
          </div>
          <button
            type="button"
            className="btn !px-2.5 !py-1 text-xs"
            onClick={() => navigate('/settings/printers')}
          >
            3D-Printers beheren
          </button>
        </div>
      </div>

      {/* Print Parameters + Export / Slice Actions */}
      <section className="panel">
        <div className="panel-title">
          <span>Prusa / FDM Printinstellingen</span>
          <span className="font-mono text-xs text-slate-400">
            oriëntatie: {settings.rotation_xyz_deg.map((a) => `${a}°`).join(', ')}
          </span>
        </div>

        <div className="space-y-4 p-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <label className="block">
              <span className="field-label">Printer</span>
              <select
                className="sel-input w-full"
                value={settings.printer_id}
                onChange={(e) => {
                  const pr = printers.find((p) => p.id === e.target.value)
                  onSettingsChange({
                    printer_id: e.target.value,
                    ...(pr ? { nozzle_mm: pr.nozzle_mm } : {}),
                  })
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
                onChange={(e) => onSettingsChange({ filament_id: e.target.value })}
              >
                {filaments.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.name} · €{f.cost_eur_kg.toFixed(0)}/kg
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="field-label">Laaghoogte (mm)</span>
              <select
                className="sel-input w-full"
                value={settings.layer_height_mm}
                onChange={(e) => onSettingsChange({ layer_height_mm: Number(e.target.value) })}
              >
                {[0.1, 0.15, 0.2, 0.25, 0.3].map((lh) => (
                  <option key={lh} value={lh}>
                    {lh.toFixed(2)} mm {lh === 0.2 ? '(SPEED / standaard)' : lh === 0.15 ? '(DETAIL)' : ''}
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="field-label">Nozzle (mm)</span>
              <select
                className="sel-input w-full"
                value={settings.nozzle_mm}
                onChange={(e) => onSettingsChange({ nozzle_mm: Number(e.target.value) })}
              >
                {(selectedPrinter?.supported_nozzles_mm ?? [0.25, 0.4, 0.6, 0.8]).map((nz) => (
                  <option key={nz} value={nz}>
                    Ø{nz} mm
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="field-label">Infill ({settings.infill_pct}%)</span>
              <input
                type="range"
                min={0}
                max={100}
                step={5}
                className="mt-2 w-full accent-sky-500"
                value={settings.infill_pct}
                onChange={(e) => onSettingsChange({ infill_pct: Number(e.target.value) })}
              />
            </label>

            <label className="block">
              <span className="field-label">Wanden (perimeters)</span>
              <input
                type="number"
                min={1}
                max={12}
                className="num-input w-full"
                value={settings.perimeters}
                onChange={(e) => onSettingsChange({ perimeters: Math.max(1, Number(e.target.value) || 2) })}
              />
            </label>

            <label className="block">
              <span className="field-label">Supports</span>
              <select
                className="sel-input w-full"
                value={settings.supports}
                onChange={(e) => onSettingsChange({ supports: e.target.value as SupportMode })}
              >
                <option value="none">Geen supports</option>
                <option value="buildplate">Alleen vanaf bouwplaat</option>
                <option value="everywhere">Overal (Organic)</option>
              </select>
            </label>

            <label className="block">
              <span className="field-label">Brim (mm) / Mesh-resolutie</span>
              <div className="grid grid-cols-2 gap-1.5">
                <input
                  type="number"
                  min={0}
                  max={20}
                  step={1}
                  className="num-input w-full"
                  value={settings.brim_mm}
                  onChange={(e) => onSettingsChange({ brim_mm: Math.max(0, Number(e.target.value) || 0) })}
                  title="Brim-breedte in mm"
                />
                <select
                  className="sel-input w-full"
                  value={settings.resolution}
                  onChange={(e) => onSettingsChange({ resolution: e.target.value as MeshResolution })}
                  title="B-Rep -> STL/3MF tessellatiekwaliteit"
                >
                  <option value="draft">Draft</option>
                  <option value="standard">Standard</option>
                  <option value="fine">Fine</option>
                </select>
              </div>
            </label>
          </div>

          {selectedFilament && (
            <p className="text-xs text-slate-400">
              <strong className="text-slate-200">{selectedFilament.name}:</strong> {selectedFilament.nozzle_temp_c}°C
              nozzle · {selectedFilament.bed_temp_c}°C bed · {selectedFilament.density_g_cm3} g/cm³ ·{' '}
              {selectedFilament.note}
            </p>
          )}

          {error && (
            <div className="rounded-md border border-rose-800 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!!busy}
              onClick={() => void doSlice()}
            >
              {busy === 'slice'
                ? 'Slicen & berekenen…'
                : health?.prusaslicer_cli.available
                  ? 'Slice met PrusaSlicer + 3MF/STL'
                  : 'Bereken printtijd + genereer 3MF/STL'}
            </button>
            <button type="button" className="btn" disabled={!!busy} onClick={() => void doExport()}>
              {busy === 'export' ? 'Exporteren…' : 'Alleen STL & 3MF exporteren'}
            </button>

            {lastExport && (
              <>
                <a className="btn border-emerald-700/70 text-emerald-200" href={lastExport.threemf_url}>
                  Download .3MF ({formatBytes(lastExport.threemf_bytes)})
                </a>
                <a className="btn" href={lastExport.stl_url}>
                  Download .STL ({formatBytes(lastExport.stl_bytes)})
                </a>
              </>
            )}
          </div>

          {/* Latest Slice Summary */}
          {lastSlice && (
            <div className="rounded-md border border-emerald-800/60 bg-emerald-500/5 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-sm font-semibold text-emerald-200">
                  {lastSlice.tier === 'prusaslicer_cli' ? 'PrusaSlicer G-code gereed' : '3MF/STL + Tier 1 schatting gereed'}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {lastSlice.output_files.threemf && (
                    <a className="btn btn-primary !py-1 text-xs" href={`${lastSlice.output_files.threemf}?download=true`}>
                      Download .3MF (PrusaSlicer)
                    </a>
                  )}
                  {lastSlice.output_files.stl && (
                    <a className="btn !py-1 text-xs" href={`${lastSlice.output_files.stl}?download=true`}>
                      Download .STL
                    </a>
                  )}
                  {lastSlice.output_files.gcode && (
                    <a className="btn border-sky-700 !py-1 text-xs text-sky-200" href={`${lastSlice.output_files.gcode}?download=true`}>
                      Download .GCODE
                    </a>
                  )}
                </div>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                <div>
                  <span className="text-slate-400">Printtijd:</span>{' '}
                  <strong className="font-mono text-slate-100">{fmtMinutes(lastSlice.estimated_time_min)}</strong>
                </div>
                <div>
                  <span className="text-slate-400">Filament:</span>{' '}
                  <strong className="font-mono text-slate-100">
                    {lastSlice.total_grams.toFixed(1)} g ({lastSlice.filament_meters.toFixed(1)} m)
                  </strong>
                </div>
                <div>
                  <span className="text-slate-400">Lagen:</span>{' '}
                  <strong className="font-mono text-slate-100">{lastSlice.layer_count}</strong>
                </div>
                <div>
                  <span className="text-slate-400">Indicatie (1×):</span>{' '}
                  <strong className="font-mono text-slate-100">€{lastSlice.estimated_cost_eur.toFixed(2)}</strong>
                </div>
              </div>
              {lastSlice.warnings.length > 0 && (
                <ul className="mt-2 list-disc pl-4 text-xs text-amber-300">
                  {lastSlice.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {/* Optional PrusaLink direct send */}
          {selectedPrinter && (
            <div className="rounded-md border border-slate-800 bg-slate-950/50 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-semibold text-slate-200">
                    PrusaLink direct naar printer ({selectedPrinter.name})
                  </div>
                  <div className="text-xs text-slate-400">
                    {selectedPrinter.prusalink_url
                      ? `Endpoint: ${selectedPrinter.prusalink_url}`
                      : 'Stel een PrusaLink IP/URL in via Instellingen → 3D-Printers om G-code direct naar je Prusa te sturen.'}
                  </div>
                </div>
                {selectedPrinter.prusalink_url && (
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      type="password"
                      className="txt-input w-40 text-xs"
                      placeholder="API-key (of via env)"
                      value={apiKeyOverride}
                      onChange={(e) => setApiKeyOverride(e.target.value)}
                    />
                    <label className="flex items-center gap-1.5 text-xs text-slate-300">
                      <input
                        type="checkbox"
                        checked={startPrint}
                        onChange={(e) => setStartPrint(e.target.checked)}
                        className="accent-sky-500"
                      />
                      Direct starten
                    </label>
                    <button
                      type="button"
                      className="btn btn-primary !py-1 text-xs"
                      disabled={!!busy || !hasGcode}
                      title={hasGcode ? 'Stuur geslicete G-code naar PrusaLink' : 'Slice eerst met PrusaSlicer CLI (Tier 2)'}
                      onClick={() => void doPrusaLink()}
                    >
                      {busy === 'prusalink' ? 'Uploaden…' : 'Stuur naar PrusaLink'}
                    </button>
                  </div>
                )}
              </div>
              {prusaMsg && <p className="mt-2 text-xs text-emerald-300">✓ {prusaMsg}</p>}
            </div>
          )}
        </div>
      </section>

      {/* Run History */}
      {runs.length > 0 && (
        <section className="panel">
          <div className="panel-title">
            <span>Recente 3D-print runs ({runs.length})</span>
          </div>
          <div className="divide-y divide-slate-800/80 text-xs">
            {runs.slice(0, 6).map((r) => (
              <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                <div>
                  <span className="font-mono text-slate-200">{r.printer_id}</span> ·{' '}
                  <span className="text-slate-300">{r.filament_id}</span> ·{' '}
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">{r.tier}</span>
                  <span className="ml-2 text-slate-400">
                    {fmtMinutes(r.estimated_time_min)} · {r.estimated_grams.toFixed(1)} g · €{r.estimated_cost_eur.toFixed(2)}
                  </span>
                </div>
                <div className="flex gap-1.5">
                  {r.output_files.threemf && (
                    <a className="btn !px-2 !py-0.5 text-[11px]" href={`${r.output_files.threemf}?download=true`}>
                      .3MF
                    </a>
                  )}
                  {r.output_files.stl && (
                    <a className="btn !px-2 !py-0.5 text-[11px]" href={`${r.output_files.stl}?download=true`}>
                      .STL
                    </a>
                  )}
                  {r.output_files.gcode && (
                    <a className="btn !px-2 !py-0.5 text-[11px]" href={`${r.output_files.gcode}?download=true`}>
                      .GCODE
                    </a>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
