import { useEffect, useMemo, useRef, useState } from 'react'
import { api, type TemplateDefinition, type TemplatePreview, type TemplateSummary } from '../api/client'
import { PageHeader } from '../components/BatchDashboard'
import SpecPreview2D from '../components/SpecPreview2D'
import { navigate } from '../router'

/** v2.5 §2.3: parametric template gallery: fill 4-8 values, live constraint check + 2D preview, job in one click. */
export default function TemplatesPage({ templateId }: { templateId: string | null }) {
  const [list, setList] = useState<TemplateSummary[]>([])
  const [tpl, setTpl] = useState<TemplateDefinition | null>(null)
  const [params, setParams] = useState<Record<string, unknown>>({})
  const [pv, setPv] = useState<TemplatePreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const seq = useRef(0)

  useEffect(() => { api.listTemplates().then(setList).catch((e: Error) => setError(e.message)) }, [])
  useEffect(() => {
    setTpl(null)
    setPv(null)
    if (!templateId) return
    api.getTemplate(templateId).then((t) => {
      setTpl(t)
      setParams(Object.fromEntries(t.parameters.map((p) => [p.key, p.default])))
    }).catch((e: Error) => setError(e.message))
  }, [templateId])
  useEffect(() => {
    if (!tpl) return
    const my = ++seq.current
    const t = window.setTimeout(() => {
      api.previewTemplate(tpl.template_id, params).then((r) => my === seq.current && setPv(r)).catch(() => undefined)
    }, 250)
    return () => window.clearTimeout(t)
  }, [tpl, params])

  const groups = useMemo(() => {
    const m = new Map<string, TemplateSummary[]>()
    for (const t of list) m.set(t.category, [...(m.get(t.category) ?? []), t])
    return [...m.entries()]
  }, [list])
  const errFor = (key: string) => pv?.errors.filter((e) => e.key === key) ?? []

  const create = async () => {
    if (!tpl) return
    setBusy(true)
    setError(null)
    try {
      const r = await api.instantiateTemplate(tpl.template_id, params)
      window.location.assign(`/#job=${r.job_id}`)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }
  const blank = async () => {
    setBusy(true)
    try {
      const r = await api.blankJob()
      try { localStorage.setItem('pts.sketchpad', '1') } catch { /* private mode */ }
      window.location.assign(`/#job=${r.job_id}`)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex h-full flex-col">
      <PageHeader title="Sjablonen" subtitle="Terugkerende onderdelen in 15 seconden, zonder AI" />
      <div className="grid min-h-0 flex-1 gap-3 overflow-y-auto p-3 lg:grid-cols-[300px_1fr] lg:overflow-hidden">
        <aside className="scroll-thin space-y-3 lg:overflow-y-auto">
          <button className="btn btn-primary w-full" disabled={busy} onClick={() => void blank()}
            title="Leeg onderdeel openen in het 2D-schetsbord">+ Nieuw leeg onderdeel (2D Schetsbord)</button>
          {groups.map(([cat, ts]) => (
            <section key={cat}>
              <h3 className="field-label">{cat}</h3>
              <ul className="space-y-1.5">
                {ts.map((t) => (
                  <li key={t.template_id}>
                    <button onClick={() => navigate(`/templates/${t.template_id}`)}
                      className={`w-full rounded-lg border px-3 py-2 text-left ${t.template_id === templateId ? 'border-sky-600 bg-sky-500/10' : 'border-slate-800 bg-slate-900/60 hover:bg-slate-800/60'}`}>
                      <div className="text-sm font-medium text-slate-100">{t.name_nl ?? t.name}</div>
                      <div className="text-[11px] text-slate-400">{t.description}</div>
                      <div className="mt-1 text-[10px] uppercase tracking-wide text-slate-500">{t.origin === 'custom' ? 'eigen sjabloon' : 'standaard'} · {t.parameter_count} parameters</div>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </aside>
        <section className="panel flex min-h-0 flex-col">
          {!tpl ? (
            <p className="p-4 text-sm text-slate-400">Kies een sjabloon links, of begin met een leeg onderdeel.</p>
          ) : (
            <div className="scroll-thin grid min-h-0 flex-1 gap-4 overflow-y-auto p-3 xl:grid-cols-[minmax(280px,380px)_1fr]">
              <div className="space-y-2.5">
                <h2 className="text-base font-semibold text-slate-100">{tpl.name_nl ?? tpl.name}</h2>
                {tpl.parameters.map((p) => {
                  const v = params[p.key]
                  const errs = errFor(p.key)
                  const set = (x: unknown) => setParams((s) => ({ ...s, [p.key]: x }))
                  return (
                    <label key={p.key} className="block">
                      <span className="field-label">{p.label_nl ?? p.label}</span>
                      {p.type === 'enum' ? (
                        <select className="sel-input w-full" value={String(v)} onChange={(e) => set(e.target.value)}>
                          {(p.options ?? []).map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}
                        </select>
                      ) : p.type === 'boolean' ? (
                        <input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} />
                      ) : (
                        <input className={`num-input ${errs.length ? 'border-rose-600' : ''}`} type="number" value={v as number}
                          step={p.step ?? (p.type === 'integer' ? 1 : 0.1)} min={p.min ?? undefined} max={p.max ?? undefined}
                          onChange={(e) => set(e.target.value === '' ? '' : Number(e.target.value))} />
                      )}
                      {errs.map((e) => <span key={e.message_nl} className="mt-0.5 block text-xs text-rose-300">{e.message_nl}</span>)}
                    </label>
                  )
                })}
              </div>
              <div className="space-y-3">
                {pv && !pv.ok && (
                  <ul className="space-y-1 rounded-md border border-rose-800 bg-rose-500/10 p-2 text-sm text-rose-200">
                    {pv.errors.filter((e) => !e.key).map((e) => <li key={e.message_nl}>• {e.message_nl}</li>)}
                    {pv.errors.every((e) => e.key) && <li>Controleer de gemarkeerde waarden.</li>}
                  </ul>
                )}
                {pv?.part_spec && (
                  <>
                    <div className="rounded-md border border-slate-800 bg-slate-950/60 p-2">
                      <SpecPreview2D spec={pv.part_spec} selectedId={null} onSelect={() => undefined} height={360} />
                    </div>
                    <p className="text-xs text-slate-400">
                      {pv.part_spec.part_name} · {pv.part_spec.stock.length_x} × {pv.part_spec.stock.width_y} × {pv.part_spec.stock.thickness_z} mm ·
                      {' '}{pv.part_spec.features.length} features · {pv.part_spec.material}
                    </p>
                  </>
                )}
                <button className="btn btn-primary" disabled={busy || !pv?.ok} onClick={() => void create()}
                  title="Maakt deterministisch STEP, GLB, ISO-tekening en instelblad zonder AI">
                  {busy ? 'Aanmaken…' : 'Genereer STEP & Tekening'}
                </button>
                {error && <p className="text-sm text-rose-300">{error}</p>}
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
