import { useState } from 'react'
import type { Feature } from '../types/partSpec'

interface Props {
  face: string
  center: [number, number]
  nextId: string
  onAdd: (f: Feature) => void
  onClose: () => void
}

/** Quick polar pattern: N holes on a bolt circle (one PartSpec hole with a circular pattern). */
export default function BoltCircleModal({ face, center, nextId, onAdd, onClose }: Props) {
  const [v, setV] = useState({ cx: center[0], cy: center[1], pcd: 60, count: 6, start: 0, dia: 6.6, thread: '', depth: 0 })
  const set = (k: keyof typeof v, x: string) => setV((s) => ({ ...s, [k]: k === 'thread' ? x : Number(x) }))
  const valid = v.pcd > 0 && v.count >= 2 && v.count <= 72 && v.dia > 0 && v.dia < v.pcd
  const add = () => {
    const thread = v.thread.trim().toUpperCase()
    onAdd({
      id: nextId, type: 'hole', face, center_x: v.cx, center_y: v.cy, diameter: v.dia, confidence: 1,
      through_all: !(v.depth > 0), depth: v.depth > 0 ? v.depth : null, thread: thread || null,
      pattern: { type: 'circular', radius: v.pcd / 2, count: v.count, start_angle_deg: v.start, sweep_deg: 360 },
    } as Feature)
  }
  const field = (k: keyof typeof v, label: string, step = 0.1) => (
    <label className="block">
      <span className="field-label">{label}</span>
      <input className={k === 'thread' ? 'txt-input w-full' : 'num-input'} type={k === 'thread' ? 'text' : 'number'} step={step}
        value={v[k]} placeholder={k === 'thread' ? 'geen (bv. M8)' : undefined} onChange={(e) => set(k, e.target.value)} />
    </label>
  )
  return (
    <div className="fixed inset-0 z-30 flex items-center justify-center bg-black/60 p-4" role="dialog" aria-modal="true" aria-label="Steekcirkel" onClick={onClose}>
      <div className="w-full max-w-md rounded-xl border border-slate-700 bg-slate-900 p-4" onClick={(e) => e.stopPropagation()}>
        <h2 className="mb-3 text-sm font-semibold text-slate-100">Steekcirkel op vlak {face}</h2>
        <div className="grid grid-cols-2 gap-2">
          {field('cx', 'middelpunt x (mm)')}
          {field('cy', 'middelpunt y (mm)')}
          {field('pcd', 'steekcirkel Ø (mm)')}
          {field('count', 'aantal gaten', 1)}
          {field('start', 'starthoek (°)', 1)}
          {field('dia', 'gat Ø (mm)')}
          {field('thread', 'draad')}
          {field('depth', 'diepte (0 = door)')}
        </div>
        {!valid && <p className="mt-2 text-xs text-rose-300">Controleer de waarden (aantal 2–72, gat kleiner dan de steekcirkel).</p>}
        <div className="mt-3 flex justify-end gap-2">
          <button className="btn" onClick={onClose}>Annuleren</button>
          <button className="btn btn-primary" disabled={!valid} onClick={add}>Toevoegen</button>
        </div>
      </div>
    </div>
  )
}
