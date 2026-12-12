import { useEffect, useMemo, useRef, useState } from 'react'
import { api, validationLines } from '../api/client'
import type { JobDetail, MissingDimension, PartSpec } from '../types/partSpec'

// DRAWING_SPEC.md §5: a job paused in `awaiting_dimensions` asks the operator for the values a sketch / DXF did not
// state. Scalar answers are written into the PartSpec at `field_path` and rebuilt without AI (PATCH /spec).
// Composite / whole-feature questions (e.g. an un-dimensioned freeform contour) accept free-text specs for AI
// re-extraction or can be skipped to build immediately with the current estimate.

type Json = Record<string, unknown> | unknown[]

export type MissingFieldKind = 'number' | 'through_or_depth' | 'text' | 'composite'

interface ResolvedTarget {
  kind: MissingFieldKind
  parent: Record<string, unknown> | null
  leaf: string
  currentValue: unknown
}

const TEXT_LEAVES = new Set(['material', 'general_tolerance', 'thread', 'tolerance', 'part_name', 'part_number', 'revision'])
const NUMERIC_LEAVES = new Set([
  'thickness_z', 'length_x', 'width_y', 'depth', 'diameter', 'width', 'radius', 'corner_radius',
  'center_x', 'center_y', 'start_x', 'start_y', 'end_x', 'end_y', 'height', 'offset', 'size',
  'thread_depth', 'rotation_deg', 'base_width', 'neck_depth', 'dovetail_angle_deg', 'wall_angle_deg',
  'angle_deg', 'x_min', 'x_max', 'y_min', 'y_max',
])

function resolveTarget(spec: PartSpec, path: string): ResolvedTarget {
  const parts = path.split('.').map((p) => p.trim()).filter(Boolean)
  if (parts.length === 0) return { kind: 'composite', parent: null, leaf: '', currentValue: undefined }

  let node: unknown = spec as unknown as Record<string, unknown>
  for (let i = 0; i < parts.length - 1; i++) {
    const key = parts[i]
    if (Array.isArray(node)) {
      node = /^\d+$/.test(key)
        ? node[Number(key)]
        : node.find((f) => (f as { id?: string } | null)?.id === key)
    } else if (node && typeof node === 'object') {
      node = (node as Record<string, unknown>)[key]
    } else {
      return { kind: 'composite', parent: null, leaf: parts[parts.length - 1], currentValue: undefined }
    }
    if (node == null || typeof node !== 'object') {
      return { kind: 'composite', parent: null, leaf: parts[parts.length - 1], currentValue: undefined }
    }
  }

  const leaf = parts[parts.length - 1]
  // Target points directly at an item inside an array (e.g. `features.feat_slot_C_1`) -> whole feature object!
  if (Array.isArray(node)) {
    const item = /^\d+$/.test(leaf)
      ? node[Number(leaf)]
      : node.find((f) => (f as { id?: string } | null)?.id === leaf)
    return { kind: 'composite', parent: null, leaf, currentValue: item }
  }

  const parent = node as Record<string, unknown>
  const cur = parent[leaf]
  // Target is a nested object or array (e.g. `features.H1.segments` or `features.H1.pattern`)
  if (cur !== null && cur !== undefined && typeof cur === 'object') {
    return { kind: 'composite', parent, leaf, currentValue: cur }
  }
  if (leaf === 'through_all' || (typeof cur === 'boolean' && 'depth' in parent)) {
    return { kind: 'through_or_depth', parent, leaf, currentValue: cur }
  }
  if (TEXT_LEAVES.has(leaf) || (typeof cur === 'string' && !NUMERIC_LEAVES.has(leaf))) {
    return { kind: 'text', parent, leaf, currentValue: cur }
  }
  if (NUMERIC_LEAVES.has(leaf) || typeof cur === 'number' || cur === null || cur === undefined) {
    return { kind: 'number', parent, leaf, currentValue: cur }
  }
  return { kind: 'composite', parent, leaf, currentValue: cur }
}

/** Write `value` at a dotted path; `features.<id|index>` selects a feature by id or position. */
export function setAtPath(spec: PartSpec, path: string, value: number | string | boolean | null): PartSpec {
  const out = structuredClone(spec) as unknown as Record<string, unknown>
  const parts = path.split('.').map((p) => p.trim()).filter(Boolean)
  let node: Json = out
  for (let i = 0; i < parts.length - 1; i++) {
    const key = parts[i]
    let next: unknown
    if (Array.isArray(node)) {
      next = /^\d+$/.test(key) ? node[Number(key)] : node.find((f) => (f as { id?: string })?.id === key)
    } else {
      if (node[key] == null) node[key] = {}
      next = node[key]
    }
    if (next == null || typeof next !== 'object') throw new Error(`veld ${path} bestaat niet in de PartSpec`)
    node = next as Json
  }
  const last = parts[parts.length - 1]
  if (Array.isArray(node)) throw new Error(`veld ${path} wijst naar een heel onderdeel/lijst i.p.v. één maat`)
  node[last] = value
  if (last === 'depth' && typeof value === 'number' && 'through_all' in node) node.through_all = false
  return out as unknown as PartSpec
}

function setThroughOrDepth(spec: PartSpec, path: string, mode: 'through' | 'blind', depthMm: number | null): PartSpec {
  const out = structuredClone(spec) as unknown as Record<string, unknown>
  const parts = path.split('.').map((p) => p.trim()).filter(Boolean)
  let node: Json = out
  for (let i = 0; i < parts.length - 1; i++) {
    const key = parts[i]
    const next = Array.isArray(node)
      ? (/^\d+$/.test(key) ? node[Number(key)] : node.find((f) => (f as { id?: string })?.id === key))
      : node[key]
    if (next == null || typeof next !== 'object') throw new Error(`veld ${path} bestaat niet in de PartSpec`)
    node = next as Json
  }
  if (Array.isArray(node)) throw new Error(`veld ${path} wijst naar een lijst`)
  if (mode === 'through') {
    node.through_all = true
    if ('depth' in node) node.depth = null
  } else {
    node.through_all = false
    node.depth = depthMm
  }
  return out as unknown as PartSpec
}

function parseNum(s: string): number | null {
  const v = Number(s.trim().replace(',', '.'))
  return Number.isFinite(v) && v > 0 ? v : null
}

interface Props {
  job: JobDetail
  onRebuilt: (d: JobDetail) => void
  onReextract?: () => void
  /** large touch targets (mobile shell) */
  touch?: boolean
}

export default function MissingDimensionsModal({ job, onRebuilt, onReextract, touch }: Props) {
  const spec = job.part_spec
  const missing: MissingDimension[] = useMemo(
    () => (spec?.missing_dimensions ?? []).filter((m) => m.blocking),
    [spec],
  )
  const classified = useMemo(
    () => (spec ? missing.map((m) => ({ item: m, target: resolveTarget(spec, m.field_path) })) : []),
    [spec, missing],
  )
  const hasComposite = classified.some((c) => c.target.kind === 'composite')
  const waiting = job.status === 'awaiting_dimensions' && !!spec && missing.length > 0
  const [open, setOpen] = useState(true)
  const [values, setValues] = useState<Record<string, string>>({})
  const [cutModes, setCutModes] = useState<Record<string, 'through' | 'blind'>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string[] | null>(null)
  const first = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const nextVals: Record<string, string> = {}
    const nextModes: Record<string, 'through' | 'blind'> = {}
    for (const { item: m, target } of classified) {
      if (target.kind === 'through_or_depth') {
        const curDepth = target.parent?.depth
        const isBlind = target.currentValue === false && typeof curDepth === 'number' && curDepth > 0
        nextModes[m.field_path] = isBlind ? 'blind' : 'through'
        nextVals[m.field_path] = isBlind ? String(curDepth) : (m.suggested_default != null ? String(m.suggested_default) : '')
      } else if (target.kind === 'composite') {
        nextVals[m.field_path] = ''
      } else {
        nextVals[m.field_path] = m.suggested_default != null ? String(m.suggested_default) : ''
      }
    }
    setValues(nextVals)
    setCutModes(nextModes)
    setOpen(true)
    setError(null)
  }, [job.job_id, job.version, classified])

  useEffect(() => {
    if (waiting && open) first.current?.focus()
  }, [waiting, open])

  if (!waiting || !spec) return null

  const compositeNotes = classified
    .filter((c) => c.target.kind === 'composite')
    .map((c) => ({ path: c.item.field_path, prompt: c.item.prompt_nl, text: (values[c.item.field_path] ?? '').trim() }))
    .filter((x) => x.text.length > 0)

  const scalarReady = classified.every(({ item: m, target }) => {
    if (target.kind === 'composite') return true // optional free-text: empty = keep current estimate, filled = AI re-extract
    if (target.kind === 'through_or_depth') {
      const mode = cutModes[m.field_path] ?? 'through'
      return mode === 'through' || parseNum(values[m.field_path] ?? '') != null
    }
    if (target.kind === 'text') return (values[m.field_path] ?? '').trim().length > 0
    return parseNum(values[m.field_path] ?? '') != null
  })

  async function submitDeterministic() {
    if (!spec) return
    setBusy(true)
    setError(null)
    try {
      let next = spec
      for (const { item: m, target } of classified) {
        if (target.kind === 'composite') continue // keep existing estimated geometry; operator can edit in Spec/Schets
        if (target.kind === 'through_or_depth') {
          const mode = cutModes[m.field_path] ?? 'through'
          next = setThroughOrDepth(next, m.field_path, mode, mode === 'blind' ? parseNum(values[m.field_path] ?? '') : null)
        } else if (target.kind === 'text') {
          next = setAtPath(next, m.field_path, (values[m.field_path] ?? '').trim())
        } else {
          next = setAtPath(next, m.field_path, parseNum(values[m.field_path] ?? '')!)
        }
      }
      const answered = new Set(missing.map((m) => m.field_path))
      next = { ...next, missing_dimensions: (next.missing_dimensions ?? []).filter((m) => !answered.has(m.field_path)) }
      onRebuilt(await api.patchSpec(job.job_id, next))
      setOpen(false)
    } catch (e) {
      setError(validationLines(e))
    } finally {
      setBusy(false)
    }
  }

  async function submitWithAiHint() {
    if (!spec) return
    setBusy(true)
    setError(null)
    try {
      const parts: string[] = []
      for (const { item: m, target } of classified) {
        if (target.kind === 'composite') {
          const txt = (values[m.field_path] ?? '').trim()
          if (txt) parts.push(`${m.field_path}: ${txt}`)
        } else if (target.kind === 'through_or_depth') {
          const mode = cutModes[m.field_path] ?? 'through'
          if (mode === 'through') parts.push(`${m.field_path}: doorlopend (through_all=true)`)
          else {
            const d = parseNum(values[m.field_path] ?? '')
            if (d != null) parts.push(`${m.field_path}: blind, diepte ${d} mm`)
          }
        } else {
          const v = (values[m.field_path] ?? '').trim()
          if (v) parts.push(`${m.field_path} = ${v}${target.kind === 'number' ? ' mm' : ''}`)
        }
      }
      const hint = `Operator heeft ontbrekende maten opgegeven (niet meer blokkeren): ${parts.join('; ')}.`
      await api.reextract(job.job_id, hint)
      setOpen(false)
      onReextract?.()
    } catch (e) {
      setError(validationLines(e))
    } finally {
      setBusy(false)
    }
  }

  async function handleSubmit() {
    if (compositeNotes.length > 0) {
      await submitWithAiHint()
    } else {
      await submitDeterministic()
    }
  }

  const banner = (
    <div className="flex flex-wrap items-center gap-2 rounded-md border border-amber-600/60 bg-amber-500/10 px-3 py-2 text-sm text-amber-100">
      <span className="font-medium">Wacht op {missing.length} maat/maten</span>
      <span className="text-amber-200/80">— de tekening of schets vermeldt ze niet; er wordt niets gegokt.</span>
      <button type="button" className={`btn btn-primary ml-auto ${touch ? 'min-h-11' : ''}`} onClick={() => setOpen(true)}>
        Maten invullen
      </button>
    </div>
  )

  if (!open) return banner

  return (
    <>
      {banner}
      <div className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 p-0 sm:items-center sm:p-4"
        onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}>
        <form role="dialog" aria-modal="true" aria-labelledby="missing-title"
          className="flex max-h-[90dvh] w-full max-w-md flex-col overflow-hidden rounded-t-2xl border border-slate-700 bg-slate-900 shadow-2xl sm:rounded-2xl"
          onSubmit={(e) => {
            e.preventDefault()
            if (scalarReady && !busy) void handleSubmit()
          }}>
          <div className="shrink-0 border-b border-slate-800 px-4 pb-3 pt-4">
            <h2 id="missing-title" className="text-base font-semibold text-slate-100">Ontbrekende maten</h2>
            <p className="mt-1 text-xs text-slate-400">
              {job.filename}: deze waarden staan niet op de {spec.input_source === 'paper_sketch' ? 'schets' : 'tekening'}.
              {hasComposite
                ? ' Vul de maten in, of laat de vrije omschrijving leeg om direct met de huidige schatting te bouwen.'
                : ' Vul ze in (mm); daarna wordt het STEP-model meteen gebouwd, zonder AI.'}
            </p>
          </div>

          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
            {classified.map(({ item: m, target }, i) => {
              if (target.kind === 'through_or_depth') {
                const mode = cutModes[m.field_path] ?? 'through'
                return (
                  <div key={m.field_path} className="space-y-1.5">
                    <span className="block text-sm text-slate-200">{m.prompt_nl}</span>
                    <span className="block font-mono text-xs text-slate-500">{m.field_path}</span>
                    <div className="grid grid-cols-2 gap-2 pt-0.5">
                      <button
                        type="button"
                        className={`btn justify-center ${mode === 'through' ? 'btn-primary' : ''} ${touch ? 'min-h-11' : ''}`}
                        onClick={() => setCutModes({ ...cutModes, [m.field_path]: 'through' })}
                      >
                        Doorlopend
                      </button>
                      <button
                        type="button"
                        className={`btn justify-center ${mode === 'blind' ? 'btn-primary' : ''} ${touch ? 'min-h-11' : ''}`}
                        onClick={() => setCutModes({ ...cutModes, [m.field_path]: 'blind' })}
                      >
                        Blind (diepte)
                      </button>
                    </div>
                    {mode === 'blind' && (
                      <input
                        className={`sel-input mt-1 w-full ${touch ? 'min-h-11 !text-base' : ''}`}
                        inputMode="decimal"
                        autoComplete="off"
                        placeholder="Diepte in mm (bv. 2)"
                        value={values[m.field_path] ?? ''}
                        aria-invalid={values[m.field_path] !== '' && parseNum(values[m.field_path] ?? '') == null}
                        onChange={(e) => setValues({ ...values, [m.field_path]: e.target.value })}
                      />
                    )}
                  </div>
                )
              }

              if (target.kind === 'composite') {
                return (
                  <label key={m.field_path} className="block">
                    <span className="block text-sm text-slate-200">{m.prompt_nl}</span>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-xs text-slate-500">{m.field_path}</span>
                      <span className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] font-medium text-violet-200">
                        vrije opgave (optioneel)
                      </span>
                    </div>
                    <textarea
                      rows={2}
                      className={`sel-input mt-1 w-full resize-none ${touch ? '!text-base' : ''}`}
                      placeholder="bv. midden (60,25), R14, breedte 8 mm — of laat leeg voor schatting"
                      value={values[m.field_path] ?? ''}
                      onChange={(e) => setValues({ ...values, [m.field_path]: e.target.value })}
                    />
                  </label>
                )
              }

              if (target.kind === 'text') {
                return (
                  <label key={m.field_path} className="block">
                    <span className="block text-sm text-slate-200">{m.prompt_nl}</span>
                    <span className="block font-mono text-xs text-slate-500">{m.field_path}</span>
                    <input
                      ref={i === 0 ? first : undefined}
                      className={`sel-input mt-1 w-full ${touch ? 'min-h-11 !text-base' : ''}`}
                      autoComplete="off"
                      placeholder="waarde"
                      value={values[m.field_path] ?? ''}
                      onChange={(e) => setValues({ ...values, [m.field_path]: e.target.value })}
                    />
                  </label>
                )
              }

              return (
                <label key={m.field_path} className="block">
                  <span className="block text-sm text-slate-200">{m.prompt_nl}</span>
                  <span className="block font-mono text-xs text-slate-500">{m.field_path}</span>
                  <input ref={i === 0 ? first : undefined} className={`sel-input mt-1 w-full ${touch ? 'min-h-11 !text-base' : ''}`}
                    inputMode="decimal" autoComplete="off" placeholder="mm" value={values[m.field_path] ?? ''}
                    aria-invalid={values[m.field_path] !== '' && parseNum(values[m.field_path] ?? '') == null}
                    onChange={(e) => setValues({ ...values, [m.field_path]: e.target.value })} />
                </label>
              )
            })}

            {error && (
              <ul className="space-y-0.5 rounded-md border border-rose-800 bg-rose-500/10 p-2 text-xs text-rose-200">
                {error.map((l) => <li key={l}>{l}</li>)}
              </ul>
            )}
          </div>

          <div className="shrink-0 space-y-2 border-t border-slate-800 px-4 py-3">
            <div className="flex gap-2">
              <button type="button" className={`btn flex-1 justify-center ${touch ? 'min-h-11' : ''}`} onClick={() => setOpen(false)}>
                Later
              </button>
              <button type="submit" className={`btn btn-primary flex-1 justify-center ${touch ? 'min-h-11' : ''}`}
                disabled={!scalarReady || busy}>
                {busy
                  ? 'Bezig…'
                  : compositeNotes.length > 0
                    ? 'Herberekenen (AI)'
                    : 'Bevestigen en bouwen'}
              </button>
            </div>
            {compositeNotes.length > 0 && (
              <button
                type="button"
                className={`btn w-full justify-center text-xs text-slate-300 ${touch ? 'min-h-10' : ''}`}
                disabled={!scalarReady || busy}
                onClick={() => void submitDeterministic()}
              >
                Of bouw direct zonder AI (huidige schatting)
              </button>
            )}
          </div>
        </form>
      </div>
    </>
  )
}
