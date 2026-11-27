import { useMemo, useState } from 'react'
import { api, validationLines } from '../api/client'
import type { JobDetail } from '../types/partSpec'

const NUMERIC = ['center_x', 'center_y', 'diameter', 'depth', 'length_x', 'width_y', 'corner_radius', 'height', 'width',
  'thread_depth', 'x_min', 'x_max', 'y_min', 'y_max']

/** v2.5 §2.3 "Save current job as template": pick which dimensions become parameters. */
export default function SaveTemplateModal({ job, onClose }: { job: JobDetail; onClose: () => void }) {
  const spec = job.part_spec!
  const options = useMemo(() => {
    const out: { path: string; key: string; label: string; value: number }[] = [
      { path: 'stock.length_x', key: 'length_x', label: 'stock lengte x', value: spec.stock.length_x },
      { path: 'stock.width_y', key: 'width_y', label: 'stock breedte y', value: spec.stock.width_y },
      { path: 'stock.thickness_z', key: 'thickness_z', label: 'stock dikte z', value: spec.stock.thickness_z },
    ]
    for (const f of spec.features) {
      const r = f as unknown as Record<string, unknown>
      for (const k of NUMERIC) {
        if (typeof r[k] === 'number') {
          out.push({ path: `features.${f.id}.${k}`, key: `${f.id}_${k}`.replace(/[^A-Za-z0-9_]/g, '_').replace(/^[^A-Za-z]/, 'p'), label: `${f.id} ${k}`, value: r[k] as number })
        }
      }
    }
    return out
  }, [spec])
  const slug = (spec.part_name ?? job.filename).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 50) || 'sjabloon'
  const [id, setId] = useState(slug.length >= 2 ? slug : `sjabloon_${slug}`)
  const [name, setName] = useState(spec.part_name ?? job.filename)
  const [picked, setPicked] = useState<Set<string>>(new Set(['stock.length_x', 'stock.width_y', 'stock.thickness_z']))
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const save = async () => {
    try {
      const r = await api.templateFromJob(job.job_id, {
        template_id: id, name, parameters: options.filter((o) => picked.has(o.path)).map((o) => ({ path: o.path, key: o.key, label: o.label })),
      })
      setMsg({ ok: true, text: `Opgeslagen als sjabloon '${r.template_id}'.` })
    } catch (e) {
      setMsg({ ok: false, text: validationLines(e).join(' · ') })
    }
  }
  return (
    <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true" aria-label="Opslaan als sjabloon" onClick={onClose}>
      <div className="flex max-h-full w-full max-w-lg flex-col rounded-xl border border-slate-700 bg-slate-900 p-4" onClick={(e) => e.stopPropagation()}>
        <h2 className="text-sm font-semibold text-slate-100">Opslaan als sjabloon</h2>
        <div className="mt-2 grid grid-cols-2 gap-2">
          <label className="block"><span className="field-label">Sjabloon-id</span>
            <input className="txt-input w-full" value={id} onChange={(e) => setId(e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, '_'))} /></label>
          <label className="block"><span className="field-label">Naam</span>
            <input className="txt-input w-full" value={name} onChange={(e) => setName(e.target.value)} /></label>
        </div>
        <p className="mt-2 field-label">Aanpasbare maten</p>
        <ul className="scroll-thin max-h-64 space-y-1 overflow-y-auto">
          {options.map((o) => (
            <li key={o.path}>
              <label className="flex items-center gap-2 text-sm text-slate-200">
                <input type="checkbox" checked={picked.has(o.path)} onChange={(e) => setPicked((s) => {
                  const n = new Set(s)
                  if (e.target.checked) n.add(o.path)
                  else n.delete(o.path)
                  return n
                })} />
                <span className="font-mono text-xs">{o.label}</span>
                <span className="ml-auto font-mono text-xs text-slate-400">{o.value}</span>
              </label>
            </li>
          ))}
        </ul>
        {msg && <p className={`mt-2 text-sm ${msg.ok ? 'text-emerald-300' : 'text-rose-300'}`}>{msg.text}</p>}
        <div className="mt-3 flex justify-end gap-2">
          <button className="btn" onClick={onClose}>{msg?.ok ? 'Sluiten' : 'Annuleren'}</button>
          {!msg?.ok && <button className="btn btn-primary" disabled={!picked.size || id.length < 2} onClick={() => void save()}>Opslaan</button>}
        </div>
      </div>
    </div>
  )
}
