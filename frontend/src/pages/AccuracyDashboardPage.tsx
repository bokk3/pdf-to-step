import { useCallback, useEffect, useState } from 'react'
import { api, type AccuracyDashboard, type CorrectionRow, type PromptVersion } from '../api/client'
import { PageHeader } from '../components/BatchDashboard'

const pct = (v: number | null | undefined) => (v == null ? '–' : `${Math.round(v * 100)} %`)

/** v2.5 §2.1: per-feature AI accuracy, recurring failure modes, prompt versions and 1-click golden promotion. */
export default function AccuracyDashboardPage() {
  const [days, setDays] = useState(90)
  const [pver, setPver] = useState('')
  const [d, setD] = useState<AccuracyDashboard | null>(null)
  const [rows, setRows] = useState<CorrectionRow[]>([])
  const [prompts, setPrompts] = useState<PromptVersion[]>([])
  const [promoting, setPromoting] = useState<CorrectionRow | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [bench, setBench] = useState<{ run_id: string; status: string } | null>(null)

  const load = useCallback(() => {
    api.dashboard(days, pver || undefined).then(setD).catch((e: Error) => setMsg({ ok: false, text: e.message }))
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

  return (
    <div className="flex h-full flex-col">
      <PageHeader title="Nauwkeurigheid" subtitle="Correcties van operators → betere extractie" />
      <div className="scroll-thin min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        <div className="flex flex-wrap items-center gap-2">
          <select className="sel-input" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Periode">
            {[30, 90, 365, 3650].map((n) => <option key={n} value={n}>{n === 3650 ? 'alles' : `${n} dagen`}</option>)}
          </select>
          <select className="sel-input" value={pver} onChange={(e) => setPver(e.target.value)} aria-label="Promptversie">
            <option value="">alle promptversies</option>
            {prompts.map((p) => <option key={p.version} value={p.version}>{p.version}</option>)}
          </select>
          {msg && <span className={`text-sm ${msg.ok ? 'text-emerald-300' : 'text-rose-300'}`}>{msg.text}</span>}
        </div>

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
              <thead className="text-left text-[11px] uppercase tracking-wide text-slate-400">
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
                  <span className="font-mono text-[11px] text-slate-500">{f.tag} · {f.occurrences}× in {f.jobs} job(s)</span>
                  {f.promoted_to_golden > 0 && <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[11px] text-amber-200">{f.promoted_to_golden} in gouden dataset</span>}
                </li>
              ))}
            </ul>
          </section>
        )}

        <section className="panel overflow-x-auto">
          <div className="panel-title">Correcties van operators</div>
          <table className="w-full min-w-[720px] text-sm">
            <thead className="text-left text-[11px] uppercase tracking-wide text-slate-400">
              <tr><th className="px-3 py-1.5">Job</th><th>Actie</th><th>Wijzigingen</th><th>Prompt</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="px-3 py-1.5"><a className="text-sky-300 hover:underline" href={`/#job=${r.job_id}`}>{r.filename ?? r.job_id}</a> <span className="text-xs text-slate-500">v{r.version}</span></td>
                  <td className="text-xs text-slate-400">{r.action === 'verified' ? 'gecontroleerd' : 'bewerkt'} · {new Date(r.created_at * 1000).toLocaleDateString('nl-NL')}</td>
                  <td className="max-w-[340px] truncate font-mono text-[11px] text-slate-300" title={r.field_diffs.map((f) => `${f.path}: ${JSON.stringify(f.before)} → ${JSON.stringify(f.after)}`).join('\n')}>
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
                {p.is_active ? <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[11px] text-emerald-300">actief</span>
                  : <button className="btn" onClick={() => void activate(p.version)}>Activeren</button>}
                <span className="text-xs text-slate-400">{p.notes}</span>
                {p.last_benchmark_score && <span className="w-full font-mono text-[11px] text-slate-500">laatste score: {JSON.stringify(p.last_benchmark_score.variants ?? p.last_benchmark_score)}</span>}
              </li>
            ))}
          </ul>
          {bench && <p className="px-3 pb-2 text-xs text-slate-400">Run {bench.run_id}: {bench.status}</p>}
        </section>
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
        <ul className="my-2 max-h-40 overflow-y-auto font-mono text-[11px] text-slate-400">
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
      <div className="text-[11px] uppercase tracking-wide text-slate-400">{label}</div>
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
