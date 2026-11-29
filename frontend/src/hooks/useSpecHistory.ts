import { useCallback, useRef, useState } from 'react'
import type { PartSpec } from '../types/partSpec'

const LIMIT = 50
const COALESCE_MS = 900

type Updater = PartSpec | ((d: PartSpec) => PartSpec)
export interface SetOpts {
  /** Edits with the same group within ~1 s (typing, one drag) become one undo step. */
  group?: string
}

/**
 * v2.5 §1.5: the ONE PartSpec draft shared by the form, the JSON editor and the 2D sketchpad, with an undo / redo
 * stack of up to 50 snapshots. ``setDraft`` keeps React's setState signature, so existing callers need no change.
 */
export function useSpecHistory(initial: PartSpec) {
  const [state, setState] = useState<{ past: PartSpec[]; present: PartSpec; future: PartSpec[] }>({
    past: [], present: initial, future: [],
  })
  const last = useRef<{ group?: string; t: number }>({ t: 0 })

  const setDraft = useCallback((u: Updater, opts: SetOpts = {}) => {
    setState((s) => {
      const next = typeof u === 'function' ? u(s.present) : u
      if (next === s.present) return s
      const now = Date.now()
      const merge = !!opts.group && opts.group === last.current.group && now - last.current.t < COALESCE_MS
      last.current = { group: opts.group, t: now }
      if (merge) return { ...s, present: next, future: [] }
      return { past: [...s.past, s.present].slice(-LIMIT), present: next, future: [] }
    })
  }, [])

  const undo = useCallback(() => {
    last.current = { t: 0 }
    setState((s) => (s.past.length ? { past: s.past.slice(0, -1), present: s.past[s.past.length - 1], future: [s.present, ...s.future] } : s))
  }, [])

  const redo = useCallback(() => {
    last.current = { t: 0 }
    setState((s) => (s.future.length ? { past: [...s.past, s.present], present: s.future[0], future: s.future.slice(1) } : s))
  }, [])

  /** New server revision: start a fresh history. */
  const reset = useCallback((spec: PartSpec) => {
    last.current = { t: 0 }
    setState({ past: [], present: spec, future: [] })
  }, [])

  return { draft: state.present, setDraft, undo, redo, reset, canUndo: state.past.length > 0, canRedo: state.future.length > 0 }
}
