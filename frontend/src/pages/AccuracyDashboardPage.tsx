import { useCallback, useEffect, useState } from 'react'
import {
  api,
  type AccuracyDashboard,
  type CalibrationDashboard,
  type CalibrationProposal,
  type CorrectionRow,
  type PromptVersion,
} from '../api/client'
import { type JobSummary } from '../types/partSpec'
import { PageHeader } from '../components/BatchDashboard'

const pct = (v: number | null | undefined) => (v == null ? '–' : `${Math.round(v * 100)} %`)

const fmtVal = (v: unknown, unit = '') => {
  if (typeof v === 'boolean') return v ? 'Aan' : 'Uit'
  if (typeof v === 'number') return `${v}${unit ? ` ${unit}` : ''}`
  return String(v ?? '–')
}

/** v2.5 AI Accuracy + v6.5 Closed-Loop Shopfloor Optimization (QC & Cycle-Time Calibration). */
export default function AccuracyDashboardPage() {
  const [tab, setTab] = useState<'ai' | 'calibration'>('ai')
  const [days, setDays] = useState(90)
  const [pver, setPver] = useState('')
  const [d, setD] = useState<AccuracyDashboard | null>(null)
  const [cal, setCal] = useState<CalibrationDashboard | null>(null)
  const [jobs, setJobs] = useState<JobSummary[]>([])
  const [rows, setRows] = useState<CorrectionRow[]>([])
  const [prompts, setPrompts] = useState<PromptVersion[]>([])
  const [promoting, setPromoting] = useState<CorrectionRow | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [bench, setBench] = useState<{ run_id: string; status: string } | null>(null)
  const [applyingId, setApplyingId] = useState<string | null>(null)

  // Quick cycle-time entry form state
  const [logJobId, setLogJobId] = useState('')
  const [logMachine, setLogMachine] = useState<'mill_3ax' | 'mill_5ax' | 'lathe_2ax' | 'turnmill_cy'>('mill_3ax')
  const [logMat, setLogMat] = useState<'aluminum' | 'steel' | 'stainless' | 'plastic' | 'brass_copper'>('aluminum')
  const [logEstMin, setLogEstMin] = useState('12')
  const [logActMin, setLogActMin] = useState('14.5')
  const [logSetupMin, setLogSetupMin] = useState('')
  const [logNotes, setLogNotes] = useState('')
  const [logging, setLogging] = useState(false)

  const load = useCallback(() => {
    api.dashboard(days, pver || undefined).then(setD).catch((e: Error) => setMsg({ ok: false, text: e.message }))
    api.getCalibrationDashboard(days).then(setCal).catch(() => undefined)
    api.listJobs().then((list) => {
      setJobs(list)
      setLogJobId((cur) => cur || list[0]?.job_id || '')
    }).catch(() => undefined)
    api.corrections(100).then((r) => setRows(r.items)).catch(() => undefined)
    api.prompts().then((r) => setPrompts(r.versions)).catch(() => undefined)
  }, [days, pver])
  useEffect(() => load(), [load])
  useEffect(() => {
    if (!bench || bench.status !== 'running') return
    const t = window.setInterval(() => api.benchStatus(bench.run_id).then((s) => setBench(s)).catch(() => undefined), 5000)
    return () => window.clearInterval(t)
  }, [bench])

  const activate = async (v: string) => {
    if (!confirm(`Promptversie ${v} actief maken voor alle nieuwe extracties?`)) return
    setPrompts((await api.activatePrompt(v)).versions)
    load()
  }
  const runBench = async () => {
    if (!confirm('Benchmark op de gouden dataset starten (few-shot aan én uit)? Dit doet echte DeepSeek-aanroepen per geval.')) return
    try {
      setBench(await api.runGoldenBench(['on', 'off']))
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    }
  }

  const onApplyProposal = async (p: CalibrationProposal) => {
    if (!confirm(`Kalibratie toepassen op ${p.target_id}?\n${p.parameter_path}: ${fmtVal(p.current_value, p.unit)} → ${fmtVal(p.proposed_value, p.unit)}`)) return
    setApplyingId(p.proposal_id)
    setMsg(null)
    try {
      await api.applyCalibration({
        proposal_id: p.proposal_id,
        target_kind: p.target_kind,
        target_id: p.target_id,
        parameter_path: p.parameter_path,
        new_value: p.proposed_value,
        sample_count: p.sample_count,
        rationale: p.rationale,
      })
      setMsg({ ok: true, text: `Toegepast: ${p.title}` })
      load()
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setApplyingId(null)
    }
  }

  const onLogCycle = async () => {
    const est = Number(logEstMin.replace(',', '.'))
    const act = Number(logActMin.replace(',', '.'))
    const setup = logSetupMin.trim() ? Number(logSetupMin.replace(',', '.')) : null
    if (!logJobId || !Number.isFinite(est) || est <= 0 || !Number.isFinite(act) || act <= 0) {
      setMsg({ ok: false, text: 'Vul een geldige job en geschatte/werkelijke cyclustijd (> 0 min) in.' })
      return
    }
    setLogging(true)
    setMsg(null)
    try {
      await api.logCycleTime({
        job_id: logJobId,
        machine_class: logMachine,
        material_group: logMat,
        estimated_cycle_sec: Math.round(est * 60),
        actual_cycle_sec: Math.round(act * 60),
        actual_setup_min: setup != null && Number.isFinite(setup) ? setup : null,
        notes: logNotes.trim(),
      })
      setLogNotes('')
      setMsg({ ok: true, text: 'Werkelijke cyclustijd opgeslagen — kalibratie opnieuw berekend.' })
      load()
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) })
    } finally {
      setLogging(false)
    }
  }

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Nauwkeurigheid & Werkplaats-Kalibratie"
        subtitle="AI-extractiecorrecties + closed-loop QC- & cyclustijdkalibratie (v6.5)"
      />
      <div className="scroll-thin min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex overflow-hidden rounded-lg border border-slate-700 bg-slate-900 text-xs">
            <button
              className={`px-3 py-1.5 font-medium transition ${tab === 'ai' ? 'bg-sky-600 text-white' : 'text-slate-300 hover:bg-slate-800'}`}
              onClick={() => setTab('ai')}
            >
              AI-Extractie
            </button>
            <button
              className={`flex items-center gap-1.5 px-3 py-1.5 font-medium transition ${tab === 'calibration' ? 'bg-sky-600 text-white' : 'text-slate-300 hover:bg-slate-800'}`}
              onClick={() => setTab('calibration')}
            >
              Werkplaats-Kalibratie (v6.5)
              {cal && cal.summary.proposal_count > 0 && (
                <span className="rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-bold text-slate-950">
                  {cal.summary.proposal_count}
                </span>
              )}
            </button>
          </div>
          <select className="sel-input" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Periode">
            {[30, 90, 365, 3650].map((n) => <option key={n} value={n}>{n === 3650 ? 'alles' : `${n} dagen`}</option>)}
          </select>
          {tab === 'ai' && (
            <select className="sel-input" value={pver} onChange={(e) => setPver(e.target.value)} aria-label="Promptversie">
              <option value="">alle promptversies</option>
              {prompts.map((p) => <option key={p.version} value={p.version}>{p.version}</option>)}
            </select>
          )}
          {msg && <span className={`text-sm ${msg.ok ? 'text-emerald-300' : 'text-rose-300'}`}>{msg.text}</span>}
        </div>

        {tab === 'ai' && (
          <>
            {d && (
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <Tile label="Gecontroleerde jobs" value={String(d.total_verified_jobs)} />
                <Tile label="Ongewijzigd goedgekeurd" value={pct(d.untouched_pass_rate)} />
                <Tile label="Gouden dataset" value={`${d.golden_cases_count} gevallen`} />
                <Tile label="Actieve prompt" value={d.active_prompt_version} />
              </div>
            )}

            {d && (
              <section className="panel overflow-x-auto">
                <div className="panel-title">Per featuretype</div>
                <table className="w-full min-w-[640px] text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
                    <tr><th className="px-3 py-1.5">Type</th><th>Geverifieerd</th><th>Exact goed</th><th>Precisie</th><th>Recall</th><th>MAE</th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {d.by_feature_type.map((m) => (
                      <tr key={m.feature_type}>
                        <td className="px-3 py-1.5 font-mono text-slate-200">{m.feature_type}</td>
                        <td className="font-mono text-slate-400">{m.verified_count}</td>
                        <td><Bar v={m.exact_match_rate} /></td>
                        <td className="font-mono text-slate-300">{pct(m.precision)}</td>
                        <td className="font-mono text-slate-300">{pct(m.recall)}</td>
                        <td className="font-mono text-slate-300">{m.mae_mm == null ? '–' : `${m.mae_mm.toFixed(2)} mm`}</td>
                      </tr>
                    ))}
                    {d.by_feature_type.length === 0 && <tr><td className="px-3 py-2 text-slate-500" colSpan={6}>Nog geen gecontroleerde jobs in deze periode.</td></tr>}
                  </tbody>
                </table>
              </section>
            )}

            {d && d.top_failure_modes.length > 0 && (
              <section className="panel">
                <div className="panel-title">Terugkerende fouten</div>
                <ul className="divide-y divide-slate-800 text-sm">
                  {d.top_failure_modes.map((f) => (
                    <li key={f.tag} className="flex flex-wrap items-center gap-2 px-3 py-1.5">
                      <span className="text-slate-200">{f.message}</span>
                      <span className="font-mono text-xs text-slate-500">{f.tag} · {f.occurrences}× in {f.jobs} job(s)</span>
                      {f.promoted_to_golden > 0 && <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-xs text-amber-200">{f.promoted_to_golden} in gouden dataset</span>}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section className="panel overflow-x-auto">
              <div className="panel-title">Correcties van operators</div>
              <table className="w-full min-w-[720px] text-sm">
                <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
                  <tr><th className="px-3 py-1.5">Job</th><th>Actie</th><th>Wijzigingen</th><th>Prompt</th><th /></tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {rows.map((r) => (
                    <tr key={r.id}>
                      <td className="px-3 py-1.5"><a className="text-sky-300 hover:underline" href={`/#job=${r.job_id}`}>{r.filename ?? r.job_id}</a> <span className="text-xs text-slate-500">v{r.version}</span></td>
                      <td className="text-xs text-slate-400">{r.action === 'verified' ? 'gecontroleerd' : 'bewerkt'} · {new Date(r.created_at * 1000).toLocaleDateString('nl-NL')}</td>
                      <td className="max-w-[340px] truncate font-mono text-xs text-slate-300" title={r.field_diffs.map((f) => `${f.path}: ${JSON.stringify(f.before)} → ${JSON.stringify(f.after)}`).join('\n')}>
                        {r.field_diffs.slice(0, 3).map((f) => f.path).join(', ')}{r.field_diffs.length > 3 ? ` +${r.field_diffs.length - 3}` : ''}
                      </td>
                      <td className="font-mono text-xs text-slate-400">{r.prompt_version ?? '–'}</td>
                      <td className="pr-3 text-right">
                        {r.golden_case_id ? <span className="text-xs text-amber-200">★ gouden geval</span>
                          : <button className="btn" disabled={!r.has_ai_reading} title={r.has_ai_reading ? '' : 'Geen AI-lezing (DXF / STEP / sjabloon)'}
                            onClick={() => setPromoting(r)}>Naar gouden dataset</button>}
                      </td>
                    </tr>
                  ))}
                  {rows.length === 0 && <tr><td className="px-3 py-2 text-slate-500" colSpan={5}>Nog geen correcties.</td></tr>}
                </tbody>
              </table>
            </section>

            <section className="panel">
              <div className="panel-title">
                <span>Promptversies</span>
                <button className="btn normal-case tracking-normal" disabled={bench?.status === 'running'} onClick={() => void runBench()}>
                  {bench?.status === 'running' ? 'Benchmark loopt…' : 'Benchmark gouden dataset (few-shot aan/uit)'}
                </button>
              </div>
              <ul className="divide-y divide-slate-800 text-sm">
                {prompts.map((p) => (
                  <li key={p.version} className="flex flex-wrap items-center gap-2 px-3 py-2">
                    <span className="font-mono text-slate-100">{p.version}</span>
                    {p.is_active ? <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-xs text-emerald-300">actief</span>
                      : <button className="btn" onClick={() => void activate(p.version)}>Activeren</button>}
                    <span className="text-xs text-slate-400">{p.notes}</span>
                    {p.last_benchmark_score && <span className="w-full font-mono text-xs text-slate-500">laatste score: {JSON.stringify(p.last_benchmark_score.variants ?? p.last_benchmark_score)}</span>}
                  </li>
                ))}
              </ul>
              {bench && <p className="px-3 pb-2 text-xs text-slate-400">Run {bench.run_id}: {bench.status}</p>}
            </section>
          </>
        )}

        {tab === 'calibration' && cal && (
          <>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <Tile label="Gemeten cyclustijden" value={String(cal.summary.cycle_log_count)} />
              <Tile
                label="Gem. tijdafwijking"
                value={cal.summary.overall_cycle_error_pct == null ? '–' : `${cal.summary.overall_cycle_error_pct >= 0 ? '+' : ''}${cal.summary.overall_cycle_error_pct.toFixed(1)} %`}
              />
              <Tile label="QC-meetpunten" value={`${cal.summary.qc_measurement_count} (${pct(cal.summary.overall_qc_pass_rate)})`} />
              <Tile label="Werkplaatsbuffer" value={`${cal.summary.current_shopfloor_buffer.toFixed(2)}× · ${cal.summary.proposal_count} voorstel(len)`} />
            </div>

            {/* Actionable 1-click proposals */}
            <section className="panel">
              <div className="panel-title">
                <span>Kalibratievoorstellen (SOP-recepten & Calculatie v2)</span>
                <span className="text-xs font-normal text-slate-400">Nooit blind automatisch — 1-klik goedkeuring door werkvoorbereider</span>
              </div>
              {cal.proposals.length === 0 ? (
                <p className="px-3 py-3 text-sm text-slate-400">
                  Geen kalibratievoorstellen op dit moment (of nog minder dan 2 metingen per groep). Log werkelijke machinetijden of voer QC-metingen in om de terugkoppeling te vullen.
                </p>
              ) : (
                <ul className="divide-y divide-slate-800">
                  {cal.proposals.map((p) => (
                    <li key={p.proposal_id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5">
                      <div className="min-w-[260px] flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold uppercase ${
                            p.severity === 'high' ? 'bg-rose-500/20 text-rose-300'
                              : p.severity === 'recommended' ? 'bg-amber-500/20 text-amber-200'
                                : 'bg-sky-500/20 text-sky-200'
                          }`}>
                            {p.target_kind === 'quoting_v2' ? 'Calculatie v2' : '7-Staps SOP'}
                          </span>
                          <span className="font-medium text-slate-100">{p.title}</span>
                          <span className="font-mono text-xs text-slate-400">n={p.sample_count}</span>
                        </div>
                        <p className="mt-1 text-xs text-slate-400">{p.rationale}</p>
                        <div className="mt-1 font-mono text-[11px] text-slate-500">
                          {p.target_id} · {p.parameter_path}: <span className="text-slate-300">{fmtVal(p.current_value, p.unit)}</span> → <span className="text-emerald-300">{fmtVal(p.proposed_value, p.unit)}</span>
                        </div>
                      </div>
                      <button
                        className="btn btn-primary shrink-0"
                        disabled={applyingId === p.proposal_id}
                        onClick={() => void onApplyProposal(p)}
                      >
                        {applyingId === p.proposal_id ? 'Toepassen…' : 'Toepassen'}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {/* QC Dimensional Drift & Cpk */}
            <section className="panel overflow-x-auto">
              <div className="panel-title">QC-maatafwijking & procescapabiliteit (Cpk) per featuregroep</div>
              <table className="w-full min-w-[640px] text-sm">
                <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="px-3 py-1.5">Materiaal</th>
                    <th>Categorie</th>
                    <th>Metingen</th>
                    <th>Gem. bias</th>
                    <th>Spreiding (σ)</th>
                    <th>Cpk</th>
                    <th>Slagings-%</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {cal.qc_drift.map((q) => (
                    <tr key={`${q.material_group}:${q.feature_category}`}>
                      <td className="px-3 py-1.5 font-mono text-slate-200">{q.material_group}</td>
                      <td className="text-slate-200">{q.label}</td>
                      <td className="font-mono text-slate-400">{q.sample_count}</td>
                      <td className={`font-mono ${Math.abs(q.mean_bias_um) >= 15 ? 'text-amber-300' : 'text-emerald-300'}`}>
                        {q.mean_bias_um >= 0 ? '+' : ''}{q.mean_bias_um.toFixed(1)} µm
                      </td>
                      <td className="font-mono text-slate-300">{q.std_um.toFixed(1)} µm</td>
                      <td className="font-mono">
                        {q.cpk == null ? <span className="text-slate-500">–</span> : (
                          <span className={`rounded px-1.5 py-0.5 text-xs font-semibold ${
                            q.cpk >= 1.33 ? 'bg-emerald-500/20 text-emerald-300'
                              : q.cpk >= 1.0 ? 'bg-amber-500/20 text-amber-200'
                                : 'bg-rose-500/20 text-rose-300'
                          }`}>{q.cpk.toFixed(2)}</span>
                        )}
                      </td>
                      <td><Bar v={q.pass_rate} /></td>
                    </tr>
                  ))}
                  {cal.qc_drift.length === 0 && (
                    <tr><td className="px-3 py-2 text-slate-500" colSpan={7}>Nog geen numerieke QC-metingen in deze periode.</td></tr>
                  )}
                </tbody>
              </table>
            </section>

            {/* Actual vs Estimated Cycle Times + Inline Logger */}
            <section className="panel space-y-3 p-3">
              <div className="panel-title -mx-3 -mt-3">Werkelijke vs. geschatte cyclustijden</div>
              <div className="grid grid-cols-2 gap-2 rounded-lg border border-slate-800 bg-slate-900/60 p-3 sm:grid-cols-6">
                <label className="col-span-2 block">
                  <span className="field-label">Job</span>
                  <select className="sel-input w-full" value={logJobId} onChange={(e) => setLogJobId(e.target.value)}>
                    {jobs.map((j) => <option key={j.job_id} value={j.job_id}>{j.filename} ({j.job_id})</option>)}
                  </select>
                </label>
                <label className="block">
                  <span className="field-label">Machineklasse</span>
                  <select className="sel-input w-full" value={logMachine} onChange={(e) => setLogMachine(e.target.value as typeof logMachine)}>
                    <option value="mill_3ax">3-assig frees</option>
                    <option value="mill_5ax">5-assig / 3+2</option>
                    <option value="lathe_2ax">2-assig draai</option>
                    <option value="turnmill_cy">Draai-frees CY</option>
                  </select>
                </label>
                <label className="block">
                  <span className="field-label">Materiaal</span>
                  <select className="sel-input w-full" value={logMat} onChange={(e) => setLogMat(e.target.value as typeof logMat)}>
                    <option value="aluminum">Aluminium</option>
                    <option value="steel">Staal</option>
                    <option value="stainless">RVS</option>
                    <option value="brass_copper">Messing / koper</option>
                    <option value="plastic">Kunststof</option>
                  </select>
                </label>
                <label className="block">
                  <span className="field-label">Geschat (min)</span>
                  <input className="txt-input w-full font-mono" value={logEstMin} onChange={(e) => setLogEstMin(e.target.value)} />
                </label>
                <label className="block">
                  <span className="field-label">Werkelijk (min)</span>
                  <input className="txt-input w-full font-mono" value={logActMin} onChange={(e) => setLogActMin(e.target.value)} />
                </label>
                <label className="block">
                  <span className="field-label">Omsteltijd (min, opt.)</span>
                  <input className="txt-input w-full font-mono" value={logSetupMin} onChange={(e) => setLogSetupMin(e.target.value)} placeholder="bv. 35" />
                </label>
                <label className="col-span-2 sm:col-span-4 block">
                  <span className="field-label">Notitie</span>
                  <input className="txt-input w-full" value={logNotes} onChange={(e) => setLogNotes(e.target.value)} placeholder="bv. voeding op 85% bij kamer nafrezen" />
                </label>
                <div className="flex items-end">
                  <button className="btn btn-primary w-full" disabled={logging || !logJobId} onClick={() => void onLogCycle()}>
                    {logging ? 'Opslaan…' : '+ Tijd loggen'}
                  </button>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-400">
                    <tr>
                      <th className="px-2 py-1.5">Machine</th>
                      <th>Materiaal</th>
                      <th>Metingen</th>
                      <th>Gem. geschat</th>
                      <th>Gem. werkelijk</th>
                      <th>Ratio (mediaan)</th>
                      <th>Afwijking</th>
                      <th>Gem. omstel</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {cal.cycle_stats.map((s) => (
                      <tr key={`${s.machine_class}:${s.material_group}`}>
                        <td className="px-2 py-1.5 font-mono text-slate-200">{s.machine_class}</td>
                        <td className="font-mono text-slate-300">{s.material_group}</td>
                        <td className="font-mono text-slate-400">{s.sample_count}</td>
                        <td className="font-mono text-slate-300">{s.avg_estimated_min.toFixed(1)} min</td>
                        <td className="font-mono text-slate-100">{s.avg_actual_min.toFixed(1)} min</td>
                        <td className="font-mono text-slate-200">{s.median_ratio.toFixed(2)}×</td>
                        <td className={`font-mono ${Math.abs(s.mean_error_pct) >= 10 ? 'text-amber-300' : 'text-emerald-300'}`}>
                          {s.mean_error_pct >= 0 ? '+' : ''}{s.mean_error_pct.toFixed(1)} %
                        </td>
                        <td className="font-mono text-slate-400">{s.avg_setup_min == null ? '–' : `${s.avg_setup_min.toFixed(0)} min`}</td>
                      </tr>
                    ))}
                    {cal.cycle_stats.length === 0 && (
                      <tr><td className="px-2 py-2 text-slate-500" colSpan={8}>Nog geen werkelijke cyclustijden gelogd.</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            </section>

            {/* Audit Trail */}
            {cal.audit_log.length > 0 && (
              <section className="panel overflow-x-auto">
                <div className="panel-title">Kalibratie-auditlog</div>
                <table className="w-full min-w-[640px] text-xs">
                  <thead className="text-left uppercase tracking-wide text-slate-400">
                    <tr><th className="px-3 py-1.5">Tijdstip</th><th>Doel</th><th>Parameter</th><th>Wijziging</th><th>Door</th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {cal.audit_log.map((a) => (
                      <tr key={a.id}>
                        <td className="px-3 py-1.5 font-mono text-slate-400">{a.applied_at.slice(0, 16).replace('T', ' ')}</td>
                        <td className="font-mono text-slate-200">{a.target_id}</td>
                        <td className="font-mono text-slate-300">{a.parameter_path}</td>
                        <td className="font-mono"><span className="text-slate-400">{fmtVal(a.old_value)}</span> → <span className="text-emerald-300">{fmtVal(a.new_value)}</span></td>
                        <td className="text-slate-400">{a.applied_by}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
          </>
        )}
      </div>
      {promoting && <PromoteModal row={promoting} onClose={() => setPromoting(null)} onDone={(id) => { setPromoting(null); setMsg({ ok: true, text: `Toegevoegd als ${id}` }); load() }} />}
    </div>
  )
}

function PromoteModal({ row, onClose, onDone }: { row: CorrectionRow; onClose: () => void; onDone: (caseId: string) => void }) {
  const [lesson, setLesson] = useState('')
  const [tags, setTags] = useState('')
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const save = async () => {
    setSaving(true)
    setErr(null)
    try {
      const r = await api.promote(row.id, lesson, tags.split(/[,\s]+/).filter(Boolean))
      onDone(r.case_id)
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setSaving(false)
    }
  }
  return (
    <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true" onClick={onClose}>
      <div className="w-full max-w-lg rounded-xl border border-slate-700 bg-slate-900 p-4" onClick={(e) => e.stopPropagation()}>
        <h2 className="text-sm font-semibold text-slate-100">Naar de gouden dataset: {row.filename}</h2>
        <ul className="my-2 max-h-40 overflow-y-auto font-mono text-xs text-slate-400">
          {row.field_diffs.map((f, i) => <li key={i}>{f.path}: {JSON.stringify(f.before)} → {JSON.stringify(f.after)}</li>)}
        </ul>
        <label className="block">
          <span className="field-label">Les voor de AI (optioneel; met les ook beschikbaar als few-shot tip)</span>
          <textarea className="txt-input h-20 w-full" value={lesson} onChange={(e) => setLesson(e.target.value)}
            placeholder="bv. DIN 974-verzinkdiepte staat onder de gatdiameter" />
        </label>
        <label className="mt-2 block">
          <span className="field-label">Extra labels (optioneel)</span>
          <input className="txt-input w-full" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="din974, schuine_pijl" />
        </label>
        {err && <p className="mt-2 text-sm text-rose-300">{err}</p>}
        <div className="mt-3 flex justify-end gap-2">
          <button className="btn" disabled={saving} onClick={onClose}>Annuleren</button>
          <button className="btn btn-primary" disabled={saving} onClick={() => void save()}>{saving ? 'Toevoegen…' : 'Toevoegen'}</button>
        </div>
      </div>
    </div>
  )
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div className="panel p-3">
      <div className="text-xs uppercase tracking-wide text-slate-400">{label}</div>
      <div className="mt-1 text-lg font-semibold text-slate-100">{value}</div>
    </div>
  )
}

function Bar({ v }: { v: number | null }) {
  if (v == null) return <span className="text-slate-500">–</span>
  const color = v >= 0.9 ? '#34d399' : v >= 0.75 ? '#fbbf24' : '#fb7185'
  return (
    <span className="flex items-center gap-2">
      <span className="h-2 w-24 overflow-hidden rounded bg-slate-800"><span className="block h-full" style={{ width: `${v * 100}%`, background: color }} /></span>
      <span className="font-mono text-xs text-slate-300">{pct(v)}</span>
    </span>
  )
}
