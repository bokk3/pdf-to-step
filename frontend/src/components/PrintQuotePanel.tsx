import { useEffect, useState } from 'react'
import { api, type PrintQuoteResult, type PrintSettings } from '../api/client'

interface Props {
  jobId: string
  settings: PrintSettings
  hasBrep: boolean
  refreshKey?: number
}

function fmtMinutes(min: number): string {
  const h = Math.floor(min / 60)
  const m = Math.round(min % 60)
  return h > 0 ? `${h}u ${String(m).padStart(2, '0')}m` : `${m} min`
}

export default function PrintQuotePanel({ jobId, settings, hasBrep, refreshKey = 0 }: Props) {
  const [quote, setQuote] = useState<PrintQuoteResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [cncBusy, setCncBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = async () => {
    setBusy(true)
    setError(null)
    try {
      setQuote(await api.quotePrint(jobId, settings))
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, settings.printer_id, settings.filament_id, settings.infill_pct, settings.layer_height_mm, settings.supports, refreshKey])

  const computeCncComparison = async () => {
    setCncBusy(true)
    try {
      await api.computeQuoteV2(jobId, {})
      await load()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setCncBusy(false)
    }
  }

  return (
    <section className="panel">
      <div className="panel-title">
        <span>3D-Print Offerte &amp; Staffel (FDM)</span>
        <button type="button" className="btn !px-2 !py-1 text-xs" disabled={busy} onClick={() => void load()}>
          {busy ? 'Berekenen…' : 'Herbereken'}
        </button>
      </div>

      <div className="space-y-3 p-4 text-sm">
        {error && (
          <div className="rounded-md border border-rose-800 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}

        {quote && (
          <>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <div className="rounded-md border border-slate-800 bg-slate-950/60 p-2.5">
                <div className="text-[11px] uppercase text-slate-400">Stuksprijs (1×)</div>
                <div className="mt-0.5 font-mono text-lg font-bold text-emerald-300">
                  €{quote.unit_cost_qty1_eur.toFixed(2)}
                </div>
                <div className="text-[11px] text-slate-400">{quote.printer_name}</div>
              </div>
              <div className="rounded-md border border-slate-800 bg-slate-950/60 p-2.5">
                <div className="text-[11px] uppercase text-slate-400">Printtijd (1×)</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-slate-100">
                  {fmtMinutes(quote.estimated_time_min)}
                </div>
                <div className="text-[11px] text-slate-400">
                  {quote.tier === 'orcaslicer_cli'
                    ? 'OrcaSlicer exact'
                    : quote.tier === 'prusaslicer_cli'
                      ? 'PrusaSlicer exact'
                      : quote.tier === 'cura_cli'
                        ? 'CuraEngine exact'
                        : 'Tier 1 schatting'}
                </div>
              </div>
              <div className="rounded-md border border-slate-800 bg-slate-950/60 p-2.5">
                <div className="text-[11px] uppercase text-slate-400">Filament</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-slate-100">
                  {quote.total_grams.toFixed(1)} g
                </div>
                <div className="text-[11px] text-slate-400">
                  {quote.filament_name} (€{quote.material_cost_eur.toFixed(2)})
                </div>
              </div>
              <div className="rounded-md border border-slate-800 bg-slate-950/60 p-2.5">
                <div className="text-[11px] uppercase text-slate-400">Bouwplaat-nesting</div>
                <div className="mt-0.5 font-mono text-base font-semibold text-slate-100">
                  {quote.parts_per_plate}× / plaat
                </div>
                <div className="text-[11px] text-slate-400">Automatische serieverdeling</div>
              </div>
            </div>

            {/* Cost breakdown */}
            <div className="flex flex-wrap gap-3 rounded-md border border-slate-800/80 bg-slate-950/40 px-3 py-2 text-xs text-slate-300">
              <span>Materiaal: €{quote.material_cost_eur.toFixed(2)}</span>
              <span>Machine: €{quote.machine_cost_eur.toFixed(2)}</span>
              <span>Voorbereiding/supports: €{quote.setup_post_cost_eur.toFixed(2)}</span>
              <span>Overhead: €{quote.overhead_cost_eur.toFixed(2)}</span>
            </div>

            {/* Side-by-side CNC vs 3D Print comparison */}
            {hasBrep && (
              <div className="rounded-md border border-sky-800/50 bg-sky-500/5 p-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-sky-200">Vergelijking: 3D-Print vs. CNC Verspanen</span>
                  {!quote.cnc_comparison?.available && (
                    <button
                      type="button"
                      className="btn !px-2 !py-0.5 text-xs"
                      disabled={cncBusy}
                      onClick={() => void computeCncComparison()}
                    >
                      {cncBusy ? 'CNC-offerte berekenen…' : 'Bereken CNC-vergelijking'}
                    </button>
                  )}
                </div>
                {quote.cnc_comparison?.available && quote.cnc_comparison.cnc_unit_cost_qty1_eur != null ? (
                  <div className="mt-1.5 grid gap-2 sm:grid-cols-3">
                    <div>
                      <span className="text-slate-400">3D-Print (1×):</span>{' '}
                      <strong className="font-mono text-emerald-300">€{quote.unit_cost_qty1_eur.toFixed(2)}</strong>
                    </div>
                    <div>
                      <span className="text-slate-400">CNC ({quote.cnc_comparison.cnc_machine_label ?? 'CNC'}, 1×):</span>{' '}
                      <strong className="font-mono text-slate-100">
                        €{quote.cnc_comparison.cnc_unit_cost_qty1_eur.toFixed(2)}
                      </strong>
                    </div>
                    <div>
                      <span className="text-slate-400">Verschil (1×):</span>{' '}
                      <strong className="font-mono text-sky-300">
                        {(quote.cnc_comparison.savings_qty1_eur ?? 0) >= 0
                          ? `€${quote.cnc_comparison.savings_qty1_eur!.toFixed(2)} goedkoper in 3D-print`
                          : `€${Math.abs(quote.cnc_comparison.savings_qty1_eur ?? 0).toFixed(2)} goedkoper in CNC`}
                      </strong>
                    </div>
                  </div>
                ) : (
                  <p className="mt-1 text-slate-400">
                    Klik op <em>Bereken CNC-vergelijking</em> om direct te zien wat dit onderdeel in metaal kost op de CNC-bank.
                  </p>
                )}
              </div>
            )}

            {/* Quantity breaks table */}
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-slate-400">
                    <th className="py-1.5 pr-3">Aantal</th>
                    <th className="py-1.5 pr-3">Platen</th>
                    <th className="py-1.5 pr-3">Totale tijd</th>
                    <th className="py-1.5 pr-3 text-right">Per stuk</th>
                    <th className="py-1.5 text-right">Totaal</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono">
                  {quote.quantity_breaks.map((b) => (
                    <tr key={b.quantity}>
                      <td className="py-1.5 pr-3 font-semibold text-slate-100">{b.quantity}×</td>
                      <td className="py-1.5 pr-3 text-slate-300">{b.plates_needed}</td>
                      <td className="py-1.5 pr-3 text-slate-300">{fmtMinutes(b.total_time_min)}</td>
                      <td className="py-1.5 pr-3 text-right text-emerald-300">€{b.unit_cost_eur.toFixed(2)}</td>
                      <td className="py-1.5 text-right text-slate-200">€{b.total_cost_eur.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  )
}
