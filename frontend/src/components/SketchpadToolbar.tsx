export type AddKind = 'hole' | 'bolt_circle' | 'pocket_rect' | 'pocket_circle' | 'slot' | 'boss_circle'

const FACE_NL: Record<string, string> = {
  top: 'boven', bottom: 'onder', front: 'voor', back: 'achter', left: 'links', right: 'rechts',
}
const ADD: [AddKind, string][] = [
  ['hole', '+ Gat'], ['bolt_circle', '+ Steekcirkel'], ['pocket_rect', '+ Kamer ▭'], ['pocket_circle', '+ Kamer ○'],
  ['slot', '+ Sleuf'], ['boss_circle', '+ Nok'],
]

interface Props {
  faces: string[]
  face: string
  setFace: (f: string) => void
  grid: number
  setGrid: (g: number) => void
  snapCenter: boolean
  setSnapCenter: (v: boolean) => void
  snapAlign: boolean
  setSnapAlign: (v: boolean) => void
  onAdd: (k: AddKind) => void
  onFit: () => void
  undo: () => void
  redo: () => void
  canUndo: boolean
  canRedo: boolean
  autoRebuild: boolean
  setAutoRebuild: (v: boolean) => void
}

/** Face switcher, snap settings, quick-add palette and undo / redo for the 2D sketchpad. */
export default function SketchpadToolbar(p: Props) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <select className="sel-input" aria-label="Actief vlak" value={p.face} onChange={(e) => p.setFace(e.target.value)}>
        {p.faces.map((f) => <option key={f} value={f}>{FACE_NL[f] ?? f.replace('plane:', 'schuin ')}</option>)}
      </select>
      <select className="sel-input" aria-label="Rastersnap" value={p.grid} onChange={(e) => p.setGrid(Number(e.target.value))}>
        <option value={0}>snap uit</option>
        <option value={0.5}>snap 0,5</option>
        <option value={1}>snap 1</option>
        <option value={5}>snap 5</option>
      </select>
      <button className={`btn ${p.snapCenter ? 'border-violet-600 text-violet-200' : 'text-slate-400'}`} aria-pressed={p.snapCenter}
        onClick={() => p.setSnapCenter(!p.snapCenter)} title="Snap op de hartlijnen van het vlak">hartlijn</button>
      <button className={`btn ${p.snapAlign ? 'border-violet-600 text-violet-200' : 'text-slate-400'}`} aria-pressed={p.snapAlign}
        onClick={() => p.setSnapAlign(!p.snapAlign)} title="Uitlijnen op andere gat- en kamermiddens">uitlijnen</button>
      <span className="mx-0.5 h-6 w-px bg-slate-800" />
      {ADD.map(([k, label]) => <button key={k} className="btn" onClick={() => p.onAdd(k)}>{label}</button>)}
      <span className="mx-0.5 h-6 w-px bg-slate-800" />
      <button className="btn" disabled={!p.canUndo} onClick={p.undo} title="Ongedaan maken (Ctrl+Z)" aria-label="Ongedaan maken">↶</button>
      <button className="btn" disabled={!p.canRedo} onClick={p.redo} title="Opnieuw (Ctrl+Shift+Z)" aria-label="Opnieuw">↷</button>
      <button className="btn" onClick={p.onFit} title="Passend maken">⤢</button>
      <label className="ml-auto flex items-center gap-1.5 text-xs text-slate-300" title="600 ms na loslaten: deterministische STEP-rebuild">
        <input type="checkbox" checked={p.autoRebuild} onChange={(e) => p.setAutoRebuild(e.target.checked)} /> 3D automatisch bijwerken
      </label>
    </div>
  )
}
