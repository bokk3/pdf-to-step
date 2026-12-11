import { useEffect, useState } from 'react'
import { api, type MultiMachineQuoteResult } from '../api/client'
import { familyMeta } from '../lib/materials'
import MaterialPicker from './MaterialPicker'

interface Props {
  jobId: string
  refreshKey?: number
}

/** v4.8 Agent 36: Multi-Machine Quoting Engine v2 panel with MRR vs CAM-verified badge, staffels 1..100 & ERP export. */
export default function QuoteV2Panel({ jobId, refreshKey = 0 }: Props) {
  const [quote, setQuote] = useState<MultiMachineQuoteResult | null>(null)
  const [material, setMaterial] = useState<string>('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  useEffect(() => {
    setErr(null)
    api
      .getQuoteV2(jobId)
      .then((q) => {
        setQuote(q)
        setMaterial(q.material)
      })
      .catch(() => setQuote(null))
  }, [jobId, refreshKey])

  const runQuote = async (mat = material) => {
    setBusy(true)
    setErr(null)
    try {
      const q = await api.computeQuoteV2(jobId, { material: mat.trim() || undefined })
      setQuote(q)
      setMaterial(q.material)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="panel space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--hairline)] pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-base font-semibold text-slate-100">Offerte</h3>
          {quote && (
            <span
              className={`rounded border px-2 py-0.5 text-xs font-semibold ${
                quote.source === 'cam_verified'
                  ? 'border-emerald-600 bg-emerald-500/20 text-emerald-200'
                  : 'border-amber-600 bg-amber-500/15 text-amber-200'
              }`}
            >
              {quote.source === 'cam_verified' ? '✓ CAM-geverifieerd (Fusion)' : 'MRR-schatting'}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <a className="btn" href={`/api/jobs/${jobId}/export/erp.json`} target="_blank" rel="noreferrer">ERP JSON</a>
          <a className="btn" href={`/api/jobs/${jobId}/export/erp.csv`} target="_blank" rel="noreferrer">ERP CSV</a>
        </div>
      </div>

      <div className="grid items-end gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
        <div>
          <label className="field-label" htmlFor={`mat-${jobId}`}>Materiaal</label>
          <MaterialPicker id={`mat-${jobId}`} value={material || null}
            onChange={(m) => { setMaterial(m); void runQuote(m) }} />
        </div>
        <button type="button" className="btn btn-primary px-5 py-2.5 text-base" disabled={busy} onClick={() => void runQuote()}>
          {busy ? 'Berekenen…' : quote ? 'Herbereken' : 'Bereken offerte'}
        </button>
      </div>

      {err && <div className="rounded border border-rose-800 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-200">{err}</div>}

      {quote ? (
        <>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4 text-xs">
            <div className="rounded border border-slate-800 bg-slate-950/70 p-2">
              <div className="field-label">Materiaal · {familyMeta(quote.matched_material_key).label}</div>
              <div className="font-mono text-sm font-semibold text-amber-200">
                € {quote.material_cost_per_part_eur.toFixed(2)} / st
              </div>
              <div className="text-xs text-slate-400">
                Ruw {quote.raw_weight_kg.toFixed(2)} kg → Gereed {quote.finished_weight_kg.toFixed(2)} kg (spaan{' '}
                {quote.chip_weight_kg.toFixed(2)} kg)
              </div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/70 p-2">
              <div className="field-label">Eenmalig (Instellen + CAM)</div>
              <div className="font-mono text-sm font-semibold text-sky-200">
                € {quote.total_one_time_setup_prog_eur.toFixed(2)}
              </div>
              <div className="text-xs text-slate-400">Afgeschreven over seriegrootte</div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/70 p-2">
              <div className="field-label">Cyclustijd / stuk</div>
              <div className="font-mono text-sm font-semibold text-emerald-300">
                {quote.total_cycle_minutes_per_part.toFixed(1)} min
              </div>
              <div className="text-xs text-slate-400">{quote.setup_lines.length} machine-opspanning(en)</div>
            </div>
            <div className="rounded border border-slate-800 bg-slate-950/70 p-2">
              <div className="field-label">Eindcontrole (QC)</div>
              <div className="font-mono text-sm font-semibold text-slate-100">
                € {quote.qc_cost_per_part_eur.toFixed(2)} / st
              </div>
              <div className="text-xs text-slate-400">EN ISO 286 kritische maten</div>
            </div>
          </div>

          {/* Per-setup cost lines */}
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400">
                  <th className="py-1 pr-2">Opspanning</th>
                  <th className="py-1 pr-2">Machine</th>
                  <th className="py-1 pr-2 text-right">Tarief</th>
                  <th className="py-1 pr-2 text-right">Instel/Prog</th>
                  <th className="py-1 pr-2 text-right">Cyclus/st</th>
                  <th className="py-1 pr-2 text-right">Eenmalig</th>
                  <th className="py-1 text-right">Per stuk</th>
                </tr>
              </thead>
              <tbody>
                {quote.setup_lines.map((sl) => (
                  <tr key={sl.setup_index} className="border-b border-slate-800/70">
                    <td className="py-1.5 pr-2 text-slate-100">
                      Op {sl.setup_index} · {sl.name}
                    </td>
                    <td className="py-1.5 pr-2 text-sky-300">{sl.machine_class}</td>
                    <td className="py-1.5 pr-2 text-right text-slate-300">€{sl.hourly_rate_eur}/u</td>
                    <td className="py-1.5 pr-2 text-right text-slate-400">
                      {sl.setup_minutes}m / {sl.programming_minutes}m
                    </td>
                    <td className="py-1.5 pr-2 text-right text-emerald-300">
                      {sl.cycle_minutes_per_part.toFixed(1)}m{' '}
                      <span className="text-xs text-slate-500">
                        ({sl.cycle_time_source === 'cam_verified' ? 'CAM' : 'MRR'})
                      </span>
                    </td>
                    <td className="py-1.5 pr-2 text-right text-slate-200">€ {sl.one_time_cost_eur.toFixed(2)}</td>
                    <td className="py-1.5 text-right text-slate-100">€ {sl.recurring_cost_per_part_eur.toFixed(2)}</td>
                  </tr>
                ))}
                {(quote.secondary_processes ?? []).map((sp) => (
                  <tr key={sp.id} className="border-b border-slate-800/70 bg-cyan-500/5">
                    <td className="py-1.5 pr-2 text-cyan-200">
                      Laag-0 · {sp.label} ({sp.target})
                    </td>
                    <td className="py-1.5 pr-2 text-cyan-300">{sp.process}</td>
                    <td className="py-1.5 pr-2 text-right text-slate-400">—</td>
                    <td className="py-1.5 pr-2 text-right text-slate-400">+{sp.lead_hours}u</td>
                    <td className="py-1.5 pr-2 text-right text-slate-400">{sp.note || '—'}</td>
                    <td className="py-1.5 pr-2 text-right text-slate-200">€ {sp.one_time_cost_eur.toFixed(2)}</td>
                    <td className="py-1.5 text-right text-slate-100">€ {sp.recurring_cost_per_part_eur.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Quantity Breaks 1..100 */}
          <div className="overflow-x-auto">
            <table className="w-full text-left font-mono text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-slate-400">
                  <th className="py-1 pr-3">Staffel (stuks)</th>
                  <th className="py-1 pr-3 text-right">Stukprijs ({quote.currency})</th>
                  <th className="py-1 pr-3 text-right">Totaalprijs</th>
                  <th className="py-1 text-right">Doorlooptijd</th>
                </tr>
              </thead>
              <tbody>
                {quote.quantity_breaks.map((qb) => (
                  <tr key={qb.quantity} className="border-b border-slate-800/70">
                    <td className="py-1.5 pr-3 font-semibold text-slate-100">{qb.quantity}×</td>
                    <td className="py-1.5 pr-3 text-right font-semibold text-emerald-300">
                      € {qb.unit_price_eur.toFixed(2)}
                    </td>
                    <td className="py-1.5 pr-3 text-right text-slate-200">€ {qb.total_price_eur.toFixed(2)}</td>
                    <td className="py-1.5 text-right text-slate-400">{qb.lead_hours_total.toFixed(1)} uur</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <div className="text-xs text-slate-500">
          Klik op &ldquo;Bereken Offerte v2&rdquo; voor een multi-machine kostprijsberekening (draaibank + 3/5-asser) en staffelprijzen 1..100 stuks.
        </div>
      )}
    </section>
  )
}
