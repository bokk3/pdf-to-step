import { useEffect, useState } from 'react'
import {
  api,
  type ISO286LookupResponse,
  type QCInspectionPlan,
  type QCSessionSummary,
} from '../api/client'
import { navigate } from '../router'

const STATUS_BADGE: Record<string, string> = {
  PASSED: 'bg-emerald-500/20 text-emerald-300 border-emerald-600/60',
  FAILED: 'bg-rose-500/20 text-rose-300 border-rose-600/60',
  IN_PROGRESS: 'bg-amber-500/20 text-amber-200 border-amber-600/60',
}

/** v3.0 Agent 20: ballooned EN ISO 286 QC inspection plan, quick fit lookup, PDF export & session list. */
export default function QcReportPanel({
  jobId,
  version,
  kiosk = false,
}: {
  jobId: string
  version?: number
  kiosk?: boolean
}) {
  const [plan, setPlan] = useState<QCInspectionPlan | null>(null)
  const [sessions, setSessions] = useState<QCSessionSummary[]>([])
  const [err, setErr] = useState<string | null>(null)

  // Quick ISO 286 lookup helper
  const [nom, setNom] = useState<string>('20')
  const [fit, setFit] = useState<string>('H7')
  const [lookup, setLookup] = useState<ISO286LookupResponse | null>(null)
  const [lookupErr, setLookupErr] = useState<string | null>(null)

  useEffect(() => {
    setErr(null)
    api.getQcPlan(jobId, version).then(setPlan).catch((e: Error) => setErr(e.message))
    api.listQcSessions(jobId).then(setSessions).catch(() => setSessions([]))
  }, [jobId, version])

  const onLookup = async () => {
    setLookupErr(null)
    try {
      const res = await api.lookupIso286(Number(nom), fit.trim())
      setLookup(res)
    } catch (e) {
      setLookup(null)
      setLookupErr(e instanceof Error ? e.message : String(e))
    }
  }

  const btnCls = kiosk ? 'btn min-h-[48px] px-4 text-base font-semibold' : 'btn'

  return (
    <section className="panel space-y-3 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className={kiosk ? 'text-lg font-bold text-slate-100' : 'text-sm font-semibold text-slate-100'}>
            Eindcontrole &amp; EN ISO 286 Meetrapport (QC)
          </h3>
          <p className="text-xs text-slate-400">
            Geballonneerd meetplan ({plan?.general_tolerance ?? 'ISO 2768-mK'}) · exacte µm-grenzen.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <a
            className={btnCls}
            href={`/api/jobs/${jobId}/qc/plan.pdf${version ? `?version=${version}` : ''}`}
            target="_blank"
            rel="noreferrer"
          >
            Blanco meetrapport PDF
          </a>
          <a
            className={`${btnCls} btn-primary`}
            href={`/jobs/${jobId}/qc`}
            onClick={(e) => {
              e.preventDefault()
              navigate(`/jobs/${jobId}/qc`)
            }}
          >
            Start / Open QC-meting
          </a>
        </div>
      </div>

      {err && <p className="text-xs text-rose-300">{err}</p>}

      {/* Ballooned inspection table */}
      {plan && (
        <div className="scroll-thin max-h-[300px] overflow-auto rounded border border-slate-800">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-900 text-[11px] uppercase text-slate-400">
              <tr>
                <th className="px-2 py-1.5">Ballon</th>
                <th className="px-2 py-1.5">Kenmerk</th>
                <th className="px-2 py-1.5">Nominaal</th>
                <th className="px-2 py-1.5">Klasse</th>
                <th className="px-2 py-1.5">Min / Max (mm)</th>
                <th className="px-2 py-1.5">Meetmiddel</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/80">
              {plan.items.map((it) => (
                <tr key={it.balloon_id} className={it.critical ? 'bg-sky-950/25' : ''}>
                  <td className="px-2 py-1.5 font-mono font-semibold text-sky-300">{it.balloon_id}</td>
                  <td className="px-2 py-1.5 text-slate-100">
                    {it.label}
                    {it.critical && (
                      <span className="ml-1.5 rounded bg-amber-500/20 px-1 py-0.5 text-[10px] text-amber-200">
                        KRITISCH
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-slate-200">
                    {it.nominal_mm !== null ? it.nominal_mm.toFixed(3) : '—'}
                  </td>
                  <td className="px-2 py-1.5 font-mono text-slate-300">{it.tolerance_class ?? '—'}</td>
                  <td className="px-2 py-1.5 font-mono text-slate-200">
                    {it.min_mm !== null && it.max_mm !== null
                      ? `${it.min_mm.toFixed(3)} .. ${it.max_mm.toFixed(3)}`
                      : it.check_type === 'thread_gauge'
                        ? 'GO / NO-GO'
                        : 'OK / NOK'}
                  </td>
                  <td className="px-2 py-1.5 text-slate-400">{it.suggested_instrument}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Recorded QC sessions */}
      {sessions.length > 0 && (
        <div className="space-y-1.5">
          <div className="field-label">Geregistreerde QC-meetsessies ({sessions.length})</div>
          <div className="divide-y divide-slate-800 rounded border border-slate-800 bg-slate-950/60">
            {sessions.map((s) => (
              <div key={s.id} className="flex flex-wrap items-center justify-between gap-2 px-2.5 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`rounded border px-1.5 py-0.5 font-semibold ${STATUS_BADGE[s.overall_status] ?? ''}`}>
                    {s.overall_status}
                  </span>
                  <span className="font-mono font-semibold text-slate-100">SN: {s.serial_number}</span>
                  {s.batch_id && <span className="text-slate-400">Batch {s.batch_id}</span>}
                  <span className="text-slate-400">
                    {s.passed_count}/{s.total_items} OK · {s.failed_count} NOK · {s.inspector}
                  </span>
                </div>
                <div className="flex gap-1.5">
                  <a
                    className="btn text-xs"
                    href={`/jobs/${jobId}/qc?session=${s.id}`}
                    onClick={(e) => {
                      e.preventDefault()
                      navigate(`/jobs/${jobId}/qc?session=${s.id}`)
                    }}
                  >
                    Openen
                  </a>
                  <a className="btn btn-primary text-xs" href={s.report_pdf_url} target="_blank" rel="noreferrer">
                    Klant-PDF
                  </a>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Quick EN ISO 286 Calculator */}
      <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-2 text-xs">
        <span className="font-semibold text-slate-300">Snelle EN ISO 286 check:</span>
        <input
          className="num-input w-20"
          type="number"
          step="0.1"
          value={nom}
          onChange={(e) => setNom(e.target.value)}
          aria-label="Nominaal mm"
        />
        <input
          className="txt-input w-20 font-mono"
          value={fit}
          onChange={(e) => setFit(e.target.value)}
          aria-label="Passing"
          placeholder="H7"
        />
        <button className="btn" onClick={() => void onLookup()}>
          Bereken
        </button>
        {lookup && (
          <span className="font-mono text-emerald-300">
            Ø{lookup.nominal_mm} {lookup.fit_class}: {lookup.min_mm.toFixed(4)} .. {lookup.max_mm.toFixed(4)} mm (
            {lookup.lower_dev_um >= 0 ? `+${lookup.lower_dev_um}` : lookup.lower_dev_um} /{' '}
            {lookup.upper_dev_um >= 0 ? `+${lookup.upper_dev_um}` : lookup.upper_dev_um} µm)
          </span>
        )}
        {lookupErr && <span className="text-rose-300">{lookupErr}</span>}
      </div>
    </section>
  )
}
