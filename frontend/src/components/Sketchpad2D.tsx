import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type ReactElement } from 'react'
import { dot, faceExtent, featurePositions, frameFor, local, point } from '../lib/frames'
import type { SetOpts } from '../hooks/useSpecHistory'
import type { DFMReport, Face, Feature, PartSpec } from '../types/partSpec'
import { REVIEW_CONFIDENCE_THRESHOLD } from '../types/partSpec'
import BoltCircleModal from './BoltCircleModal'
import SketchpadToolbar, { type AddKind } from './SketchpadToolbar'
import { contourPoints } from './SpecPreview2D'

type Pt = [number, number]
type Drag =
  | { kind: 'pan'; start: Pt; view: View; moved: boolean }
  | { kind: 'move'; id: string; start: Pt; orig: Feature; moved: boolean; group: string }
  | { kind: 'corner'; id: string; fixed: Pt; group: string; moved: boolean }
  | { kind: 'slot_end'; id: string; end: 'start' | 'end'; group: string; moved: boolean }
  | { kind: 'radius'; id: string; center: Pt; group: string; moved: boolean }
  | { kind: 'stock'; group: string; moved: boolean }
interface View { cx: number; cy: number; w: number }

interface Props {
  spec: PartSpec
  setDraft: (u: PartSpec | ((d: PartSpec) => PartSpec), opts?: SetOpts) => void
  selectedId: string | null
  onSelect: (id: string | null) => void
  report: DFMReport | null
  onCommit: () => void
  undo: () => void
  redo: () => void
  canUndo: boolean
  canRedo: boolean
  autoRebuild: boolean
  setAutoRebuild: (v: boolean) => void
  height?: number
}

const ok = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
const r3 = (v: number) => Math.round(v * 1000) / 1000
const fmt = (v: number) => `${Number(v.toFixed(2))}`

/** v2.5 §2.4: snap-assisted 2.5D drafting on one face, bound to the editor's PartSpec draft (no own CAD state). */
export default function Sketchpad2D(p: Props) {
  const { spec, setDraft, selectedId, onSelect, report } = p
  const faces = useMemo(() => ['top', 'bottom', 'front', 'back', 'left', 'right', ...(spec.tilted_planes ?? []).map((t) => `plane:${t.id}`)], [spec.tilted_planes])
  const [face, setFace] = useState('top')
  const [grid, setGrid] = useState(1)
  const [snapCenter, setSnapCenter] = useState(true)
  const [snapAlign, setSnapAlign] = useState(true)
  const [boltOpen, setBoltOpen] = useState(false)
  const [guides, setGuides] = useState<{ u?: number; v?: number }>({})
  const svg = useRef<SVGSVGElement>(null)
  const drag = useRef<Drag | null>(null)
  const [, force] = useState(0)

  useEffect(() => { if (!faces.includes(face)) setFace('top') }, [faces, face])
  useEffect(() => {
    if (!selectedId) return
    const hit = spec.features.find((f) => f.id === selectedId)
    if (hit && faces.includes(hit.face) && hit.face !== face) setFace(hit.face)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId])
  const ext = faceExtent(spec, face)
  const frame = frameFor(spec, face)
  const [u0, u1] = ext.u
  const [v0, v1] = ext.v
  const span = Math.max(u1 - u0, v1 - v0, 10)
  const fitView = useCallback((): View => ({ cx: (u0 + u1) / 2, cy: (v0 + v1) / 2, w: span * 1.25 }), [u0, u1, v0, v1, span])
  const [view, setView] = useState<View>(fitView)
  useEffect(() => setView(fitView()), [face, spec.stock.length_x, spec.stock.width_y, spec.stock.thickness_z]) // eslint-disable-line react-hooks/exhaustive-deps

  const height = p.height ?? 420
  const [box, setBox] = useState({ w: 800, h: height })
  useEffect(() => {
    const el = svg.current
    if (!el) return
    const ro = new ResizeObserver(() => setBox({ w: el.clientWidth || 800, h: el.clientHeight || height }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [height])
  const vh = view.w * (box.h / Math.max(box.w, 1))
  const pxPerMm = box.w / view.w
  const sw = 1 / pxPerMm // 1 px in mm

  const toLocal = (e: { clientX: number; clientY: number }): Pt => {
    const el = svg.current!
    const pt = el.createSVGPoint()
    pt.x = e.clientX
    pt.y = e.clientY
    const q = pt.matrixTransform(el.getScreenCTM()!.inverse())
    return [q.x, -q.y]
  }

  const onFace = spec.features.filter((f) => f.face === face)
  const anchors = useMemo(() => {
    const out: { id: string; p: Pt }[] = []
    for (const f of onFace) for (const q of featurePositions(f)) out.push({ id: f.id, p: q })
    return out
  }, [onFace])

  /** grid / centre-line / alignment snap of a local point (alignment wins over the grid). */
  const snap = (q: Pt, exclude?: string): Pt => {
    const [pt, g] = snapPure(q, exclude)
    setGuides(g)
    return pt
  }
  const snapPure = (q: Pt, exclude?: string): [Pt, { u?: number; v?: number }] => {
    const tol = 7 * sw
    let [u, v] = q
    const g: { u?: number; v?: number } = {}
    if (grid > 0) {
      u = Math.round(u / grid) * grid
      v = Math.round(v / grid) * grid
    }
    if (snapCenter) {
      if (Math.abs(q[0] - (u0 + u1) / 2) < tol) { u = (u0 + u1) / 2; g.u = u }
      if (Math.abs(q[1] - (v0 + v1) / 2) < tol) { v = (v0 + v1) / 2; g.v = v }
    }
    if (snapAlign) {
      for (const a of anchors) {
        if (a.id === exclude) continue
        if (g.u === undefined && Math.abs(q[0] - a.p[0]) < tol) { u = a.p[0]; g.u = u }
        if (g.v === undefined && Math.abs(q[1] - a.p[1]) < tol) { v = a.p[1]; g.v = v }
      }
    }
    return [[r3(u), r3(v)], g]
  }

  const updFeature = (id: string, fn: (f: Feature) => Feature, opts?: SetOpts) =>
    setDraft((d) => ({ ...d, features: d.features.map((f) => (f.id === id ? fn(structuredClone(f)) : f)) }), opts)

  // ---- pointer handling --------------------------------------------------------------------------------------
  const down = (e: RPointerEvent, d: Drag) => {
    e.stopPropagation()
    ;(e.target as Element).setPointerCapture?.(e.pointerId)
    drag.current = d
  }
  const move = (e: RPointerEvent) => {
    const d = drag.current
    if (!d) return
    const q = toLocal(e)
    if (d.kind === 'pan') {
      const dx = q[0] - d.start[0]
      const dy = q[1] - d.start[1]
      if (Math.abs(dx) + Math.abs(dy) > 2 * sw) d.moved = true
      setView((vw) => ({ ...vw, cx: vw.cx - dx, cy: vw.cy - dy }))
      return
    }
    d.moved = true
    if (d.kind === 'move') {
      const o = d.orig as unknown as Record<string, number>
      const anchor: Pt = 'center_x' in d.orig && o.center_x != null ? [o.center_x, o.center_y] : 'start_x' in d.orig && o.start_x != null ? [o.start_x, o.start_y]
        : 'x_min' in d.orig ? [o.x_min, o.y_min] : 'points_2d' in d.orig && d.orig.points_2d?.length ? (d.orig.points_2d[0] as Pt) : [0, 0]
      const target = snap([anchor[0] + q[0] - d.start[0], anchor[1] + q[1] - d.start[1]], d.id)
      const du = target[0] - anchor[0]
      const dv = target[1] - anchor[1]
      updFeature(d.id, (f) => {
        const g = f as unknown as Record<string, unknown>
        const og = d.orig as unknown as Record<string, unknown>
        if ('center_x' in g) { g.center_x = r3((og.center_x as number) + du); g.center_y = r3((og.center_y as number) + dv) }
        if ('start_x' in g) {
          g.start_x = r3((og.start_x as number) + du); g.start_y = r3((og.start_y as number) + dv)
          g.end_x = r3((og.end_x as number) + du); g.end_y = r3((og.end_y as number) + dv)
        }
        if ('x_min' in g) {
          g.x_min = r3((og.x_min as number) + du); g.x_max = r3((og.x_max as number) + du)
          g.y_min = r3((og.y_min as number) + dv); g.y_max = r3((og.y_max as number) + dv)
        }
        if ('points_2d' in g) g.points_2d = (og.points_2d as Pt[]).map(([x, y]) => [r3(x + du), r3(y + dv)])
        return g as unknown as Feature
      }, { group: d.group })
    } else if (d.kind === 'corner') {
      const c = snap(q, d.id)
      updFeature(d.id, (f) => {
        const g = f as unknown as Record<string, number>
        g.center_x = r3((c[0] + d.fixed[0]) / 2)
        g.center_y = r3((c[1] + d.fixed[1]) / 2)
        g.length_x = r3(Math.max(Math.abs(c[0] - d.fixed[0]), 0.5))
        g.width_y = r3(Math.max(Math.abs(c[1] - d.fixed[1]), 0.5))
        return g as unknown as Feature
      }, { group: d.group })
    } else if (d.kind === 'slot_end') {
      const c = snap(q, d.id)
      updFeature(d.id, (f) => ({ ...f, [`${d.end}_x`]: c[0], [`${d.end}_y`]: c[1] }) as Feature, { group: d.group })
    } else if (d.kind === 'radius') {
      const c = snap(q, d.id)
      const rad = Math.max(Math.hypot(c[0] - d.center[0], c[1] - d.center[1]), 0.25)
      updFeature(d.id, (f) => ({ ...f, diameter: r3(rad * 2) }) as Feature, { group: d.group })
    } else if (d.kind === 'stock') {
      const c = snap(q)
      setDraft((s) => ({ ...s, stock: { ...s.stock, length_x: r3(Math.max(c[0] - u0, 1)), width_y: r3(Math.max(c[1] - v0, 1)) } }),
        { group: d.group })
    }
  }
  const up = () => {
    const d = drag.current
    drag.current = null
    setGuides({})
    if (d && d.kind === 'pan' && !d.moved) onSelect(null)
    if (d && d.kind !== 'pan' && d.moved) p.onCommit()
    force((n) => n + 1)
  }
  const wheel = (e: React.WheelEvent) => {
    const q = toLocal(e)
    const k = e.deltaY > 0 ? 1.15 : 1 / 1.15
    setView((vw) => {
      const w = Math.min(Math.max(vw.w * k, 2), span * 20)
      const f = w / vw.w
      return { w, cx: q[0] + (vw.cx - q[0]) * f, cy: q[1] + (vw.cy - q[1]) * f }
    })
  }
  useEffect(() => {
    const el = svg.current
    if (!el) return
    const block = (ev: WheelEvent) => ev.preventDefault()
    el.addEventListener('wheel', block, { passive: false })
    return () => el.removeEventListener('wheel', block)
  }, [])

  // ---- quick add -------------------------------------------------------------------------------------------
  const nextId = (prefix: string) => {
    const used = new Set([...spec.features.map((f) => f.id), ...spec.edge_treatments.map((x) => x.id)])
    let n = 1
    while (used.has(`${prefix}${n}`)) n++
    return `${prefix}${n}`
  }
  const center = snapPure([(view.cx > u0 && view.cx < u1 ? view.cx : (u0 + u1) / 2), (view.cy > v0 && view.cy < v1 ? view.cy : (v0 + v1) / 2)])[0]
  const add = (kind: AddKind) => {
    if (kind === 'bolt_circle') return setBoltOpen(true)
    const [x, y] = center
    const base = { face: face as Face, confidence: 1 }
    const make: Record<Exclude<AddKind, 'bolt_circle'>, Feature> = {
      hole: { ...base, id: nextId('H'), type: 'hole', center_x: x, center_y: y, diameter: 6.6, depth: null, through_all: true },
      pocket_rect: { ...base, id: nextId('P'), type: 'pocket_rect', center_x: x, center_y: y, length_x: 30, width_y: 20, corner_radius: 3, rotation_deg: 0, depth: 5, through_all: false },
      pocket_circle: { ...base, id: nextId('P'), type: 'pocket_circle', center_x: x, center_y: y, diameter: 20, depth: 5, through_all: false },
      slot: { ...base, id: nextId('S'), type: 'slot', start_x: x - 10, start_y: y, end_x: x + 10, end_y: y, width: 6, depth: 3, through_all: false },
      boss_circle: { ...base, id: nextId('B'), type: 'boss_circle', center_x: x, center_y: y, diameter: 12, height: 5 },
    }
    const f = make[kind]
    setDraft((d) => ({ ...d, features: [...d.features, f] }))
    onSelect(f.id)
    p.onCommit()
  }
  const addBoltCircle = (f: Feature) => {
    setDraft((d) => ({ ...d, features: [...d.features, f] }))
    onSelect(f.id)
    setBoltOpen(false)
    p.onCommit()
  }

  // ---- exact values (double-click a dimension) -------------------------------------------------------------
  const ask = (label: string, cur: number, apply: (v: number) => void) => {
    const s = window.prompt(`${label} (mm)`, String(cur))
    if (s == null) return
    const v = Number(s.replace(',', '.'))
    if (Number.isFinite(v)) { apply(v); p.onCommit() }
  }

  // ---- diagnostics -----------------------------------------------------------------------------------------
  const dfm = useMemo(() => {
    const m = new Map<string, string[]>()
    for (const i of report?.issues ?? []) {
      if (i.feature_id && i.severity !== 'info') m.set(i.feature_id, [...(m.get(i.feature_id) ?? []), i.message])
    }
    for (const t of report?.tool_checks ?? []) {
      if (t.status === 'warning') m.set(t.feature_id, [...(m.get(t.feature_id) ?? []), t.message])
    }
    return m
  }, [report])

  // ---- drawing ----------------------------------------------------------------------------------------------
  const Y = (v: number) => -v
  const shapes = (f: Feature, opts: { hidden?: boolean; map?: (q: Pt) => Pt }): ReactElement[] => {
    const m = opts.map ?? ((q: Pt) => q)
    const sel = f.id === selectedId
    const review = f.confidence < REVIEW_CONFIDENCE_THRESHOLD
    const stroke = opts.hidden ? 'var(--color-slate-500)' : sel ? 'var(--color-sky-400)' : 'var(--color-sky-300)'
    const common = {
      stroke, strokeWidth: (sel ? 2.2 : 1.3) * sw, fill: opts.hidden ? 'none' : sel ? 'rgba(56,189,248,0.16)' : 'rgba(125,211,252,0.07)',
      strokeDasharray: opts.hidden ? `${4 * sw} ${3 * sw}` : undefined, className: review && !opts.hidden ? 'sk-halo' : undefined,
    }
    const out: ReactElement[] = []
    const circle = (key: string, q: Pt, r: number, extra = {}) => {
      const [u, v] = m(q)
      out.push(<circle key={key} cx={u} cy={Y(v)} r={r} {...common} {...extra} />)
    }
    switch (f.type) {
      case 'hole':
        featurePositions(f).forEach((q, i) => {
          const seat = f.counterbore?.diameter ?? f.countersink?.diameter
          if (seat) circle(`s${i}`, q, seat / 2, { fill: 'none' })
          circle(`h${i}`, q, f.diameter / 2, f.thread ? { strokeDasharray: `${3 * sw} ${1.5 * sw}` } : {})
        })
        break
      case 'pocket_circle':
      case 'boss_circle':
        featurePositions(f).forEach((q, i) => circle(`c${i}`, q, f.diameter / 2))
        break
      case 'pocket_rect':
      case 'boss_rect':
        featurePositions(f).forEach((q, i) => {
          const hx = f.length_x / 2
          const hy = f.width_y / 2
          const a = ((f.rotation_deg ?? 0) * Math.PI) / 180
          const pts = [[-hx, -hy], [hx, -hy], [hx, hy], [-hx, hy]].map(([x, y]) =>
            m([q[0] + x * Math.cos(a) - y * Math.sin(a), q[1] + x * Math.sin(a) + y * Math.cos(a)]))
          out.push(<polygon key={`r${i}`} points={pts.map(([u, v]) => `${u},${Y(v)}`).join(' ')} {...common} strokeLinejoin="round" />)
        })
        break
      case 'slot': {
        const a = m([f.start_x, f.start_y])
        const b = m([f.end_x, f.end_y])
        out.push(<line key="sl" x1={a[0]} y1={Y(a[1])} x2={b[0]} y2={Y(b[1])} stroke={stroke} strokeWidth={f.width}
          strokeLinecap="round" strokeOpacity={opts.hidden ? 0.25 : sel ? 0.35 : 0.2} />)
        out.push(<line key="sc" x1={a[0]} y1={Y(a[1])} x2={b[0]} y2={Y(b[1])} {...common} />)
        break
      }
      case 'pocket_polygon':
        out.push(<polygon key="pg" points={f.points_2d.map((q) => m(q as Pt)).map(([u, v]) => `${u},${Y(v)}`).join(' ')} {...common} />)
        break
      case 'contour':
        out.push(<polygon key="ct" points={contourPoints(f).map((q) => m(q as Pt)).map(([u, v]) => `${u},${Y(v)}`).join(' ')}
          {...common} />)
        break
      case 'step_cut': {
        const pts = [[f.x_min, f.y_min], [f.x_max, f.y_min], [f.x_max, f.y_max], [f.x_min, f.y_max]].map((q) => m(q as Pt))
        out.push(<polygon key="st" points={pts.map(([u, v]) => `${u},${Y(v)}`).join(' ')} {...common} />)
        break
      }
      default:
        break
    }
    return out
  }

  // features on the opposite face: map through the global frame, dashed
  const hidden: ReactElement[] = []
  if (frame) {
    for (const f of spec.features) {
      if (f.face === face) continue
      const fr = frameFor(spec, f.face)
      if (!fr || dot(fr.n, frame.n) > -0.99) continue
      hidden.push(<g key={`hid-${f.id}`} opacity={0.6}>{shapes(f, { hidden: true, map: (q) => local(frame, point(fr, q[0], q[1])) })}</g>)
    }
  }

  const selF = onFace.find((f) => f.id === selectedId)
  const handle = (key: string, q: Pt, onDown: (e: RPointerEvent) => void, title: string) => (
    <rect key={key} x={q[0] - 5 * sw} y={Y(q[1]) - 5 * sw} width={10 * sw} height={10 * sw} fill="var(--color-sky-500)" stroke="var(--color-sky-100)"
      strokeWidth={sw} style={{ cursor: 'crosshair' }} onPointerDown={onDown}><title>{title}</title></rect>
  )
  const handles: ReactElement[] = []
  const dims: ReactElement[] = []
  if (selF) {
    const grp = () => `drag:${selF.id}:${Date.now()}`
    if ((selF.type === 'pocket_rect' || selF.type === 'boss_rect') && !selF.rotation_deg) {
      const hx = selF.length_x / 2
      const hy = selF.width_y / 2
      for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
        const c: Pt = [selF.center_x + sx * hx, selF.center_y + sy * hy]
        const fixed: Pt = [selF.center_x - sx * hx, selF.center_y - sy * hy]
        handles.push(handle(`c${sx}${sy}`, c, (e) => down(e, { kind: 'corner', id: selF.id, fixed, group: grp(), moved: false }), 'Maat slepen'))
      }
    }
    if (selF.type === 'slot') {
      for (const end of ['start', 'end'] as const)
        handles.push(handle(end, [selF[`${end}_x`], selF[`${end}_y`]], (e) => down(e, { kind: 'slot_end', id: selF.id, end, group: grp(), moved: false }), 'Sleufeinde slepen'))
    }
    if ((selF.type === 'hole' || selF.type === 'pocket_circle' || selF.type === 'boss_circle') && !selF.pattern) {
      handles.push(handle('rad', [selF.center_x + selF.diameter / 2, selF.center_y], (e) => down(e, { kind: 'radius', id: selF.id, center: [selF.center_x, selF.center_y], group: grp(), moved: false }), 'Diameter slepen'))
    }
    // live dimension callouts from the face origin (datum on the top face)
    const anchor: Pt | null =
      selF.type === 'profile_groove'
        ? (selF.path_type === 'circle' && selF.center_x != null && selF.center_y != null
            ? [selF.center_x, selF.center_y]
            : selF.start_x != null && selF.start_y != null
              ? [selF.start_x, selF.start_y]
              : selF.points_2d?.[0] ?? null)
        : 'center_x' in selF
          ? [selF.center_x, selF.center_y]
          : 'start_x' in selF
            ? [selF.start_x, selF.start_y]
            : 'x_min' in selF
              ? [selF.x_min, selF.y_min]
              : null
    if (anchor) {
      const [au, av] = anchor
      const fs = 11 * sw
      const setAnchor = (axis: 0 | 1, val: number) => updFeature(selF.id, (f) => {
        const g = f as unknown as Record<string, number>
        const k = 'center_x' in g ? ['center_x', 'center_y'] : 'start_x' in g ? ['start_x', 'start_y'] : ['x_min', 'y_min']
        const delta = val - g[k[axis]]
        if ('start_x' in g) { if (axis === 0) { g.start_x += delta; g.end_x += delta } else { g.start_y += delta; g.end_y += delta } }
        else if ('x_min' in g) { if (axis === 0) { g.x_min += delta; g.x_max += delta } else { g.y_min += delta; g.y_max += delta } }
        else g[k[axis]] = val
        return g as unknown as Feature
      })
      dims.push(
        <g key="dims" className="pointer-events-auto" onPointerDown={(e) => e.stopPropagation()}>
          <line x1={0} y1={Y(av)} x2={au} y2={Y(av)} stroke="var(--color-amber-400)" strokeWidth={sw} strokeDasharray={`${3 * sw} ${2 * sw}`} />
          <line x1={au} y1={Y(0)} x2={au} y2={Y(av)} stroke="var(--color-amber-400)" strokeWidth={sw} strokeDasharray={`${3 * sw} ${2 * sw}`} />
          <text x={au / 2} y={Y(av) - 4 * sw} fontSize={fs} fill="var(--color-amber-200)" textAnchor="middle" style={{ cursor: 'text', userSelect: 'none' }}
            onDoubleClick={(e) => { e.stopPropagation(); ask('x', au, (v) => setAnchor(0, v)) }}>x {fmt(au)}<title>Dubbelklik: exacte waarde</title></text>
          <text x={au + 4 * sw} y={Y(av / 2)} fontSize={fs} fill="var(--color-amber-200)" style={{ cursor: 'text', userSelect: 'none' }}
            onDoubleClick={(e) => { e.stopPropagation(); ask('y', av, (v) => setAnchor(1, v)) }}>y {fmt(av)}<title>Dubbelklik: exacte waarde</title></text>
          {'diameter' in selF && (
            <text x={au + (selF.diameter / 2) + 6 * sw} y={Y(av) + 14 * sw} fontSize={fs} fill="var(--color-sky-200)" style={{ cursor: 'text', userSelect: 'none' }}
              onDoubleClick={(e) => { e.stopPropagation(); ask('Ø', selF.diameter, (v) => updFeature(selF.id, (f) => ({ ...f, diameter: Math.max(v, 0.1) }) as Feature)) }}>
              Ø{fmt(selF.diameter)}<title>Dubbelklik: exacte diameter</title></text>
          )}
          {(selF.type === 'pocket_rect' || selF.type === 'boss_rect') && (
            <text x={au} y={Y(av - selF.width_y / 2) + 14 * sw} fontSize={fs} fill="var(--color-sky-200)" textAnchor="middle" style={{ cursor: 'text', userSelect: 'none' }}>
              <tspan onDoubleClick={(e) => { e.stopPropagation(); ask('lengte x', selF.length_x, (v) => updFeature(selF.id, (f) => ({ ...f, length_x: Math.max(v, 0.5) }) as Feature)) }}>
                {fmt(selF.length_x)}<title>Dubbelklik: exacte lengte x</title>
              </tspan>
              {' × '}
              <tspan onDoubleClick={(e) => { e.stopPropagation(); ask('breedte y', selF.width_y, (v) => updFeature(selF.id, (f) => ({ ...f, width_y: Math.max(v, 0.5) }) as Feature)) }}>
                {fmt(selF.width_y)}<title>Dubbelklik: exacte breedte y</title>
              </tspan>
            </text>
          )}
          {selF.type === 'slot' && (
            <text x={(selF.start_x + selF.end_x) / 2} y={Y(Math.min(selF.start_y, selF.end_y) - selF.width / 2) + 14 * sw} fontSize={fs} fill="var(--color-sky-200)" textAnchor="middle"
              style={{ cursor: 'text', userSelect: 'none' }}
              onDoubleClick={(e) => { e.stopPropagation(); ask('sleufbreedte', selF.width, (v) => updFeature(selF.id, (f) => ({ ...f, width: Math.max(v, 0.5) }) as Feature)) }}>
              B {fmt(selF.width)}<title>Dubbelklik: exacte sleufbreedte</title>
            </text>
          )}
        </g>,
      )
    }
  }
  if (face === 'top') {
    const sfs = 10 * sw
    dims.push(
      <text key="stock-dims" x={u1} y={Y(v1) - 7 * sw} fontSize={sfs} fill="var(--color-slate-400)" textAnchor="end"
        style={{ cursor: 'text', userSelect: 'none' }} onPointerDown={(e) => e.stopPropagation()}>
        <tspan onDoubleClick={(e) => { e.stopPropagation(); ask('stock lengte x', spec.stock.length_x, (v) => setDraft((s) => ({ ...s, stock: { ...s.stock, length_x: Math.max(v, 1) } }))) }}>
          {fmt(spec.stock.length_x)}<title>Dubbelklik: stock lengte X</title>
        </tspan>
        {' × '}
        <tspan onDoubleClick={(e) => { e.stopPropagation(); ask('stock breedte y', spec.stock.width_y, (v) => setDraft((s) => ({ ...s, stock: { ...s.stock, width_y: Math.max(v, 1) } }))) }}>
          {fmt(spec.stock.width_y)}<title>Dubbelklik: stock breedte Y</title>
        </tspan>
        {' × '}
        <tspan onDoubleClick={(e) => { e.stopPropagation(); ask('stock dikte z', spec.stock.thickness_z, (v) => setDraft((s) => ({ ...s, stock: { ...s.stock, thickness_z: Math.max(v, 0.5) } }))) }}>
          {fmt(spec.stock.thickness_z)} mm<title>Dubbelklik: stock dikte Z</title>
        </tspan>
      </text>,
    )
    handles.push(handle('stock', [u1, v1], (e) => down(e, { kind: 'stock', group: `stock:${Date.now()}`, moved: false }), 'Stockmaat slepen'))
  }

  // grid lines (minor = snap step when dense enough, major every 10 mm)
  const gridLines: ReactElement[] = []
  const minor = grid > 0 && grid * pxPerMm >= 6 ? grid : 0
  const major = 10 * pxPerMm >= 12 ? 10 : 50
  const gx0 = view.cx - view.w / 2
  const gy0 = view.cy - vh / 2
  for (const [step, color] of [[minor, 'var(--color-slate-950)'], [major, 'var(--color-slate-800)']] as const) {
    if (!step) continue
    for (let u = Math.ceil(gx0 / step) * step; u <= gx0 + view.w; u += step)
      gridLines.push(<line key={`gu${step}${u}`} x1={u} y1={-(gy0 + vh)} x2={u} y2={-gy0} stroke={color} strokeWidth={sw} />)
    for (let v = Math.ceil(gy0 / step) * step; v <= gy0 + vh; v += step)
      gridLines.push(<line key={`gv${step}${v}`} x1={gx0} y1={Y(v)} x2={gx0 + view.w} y2={Y(v)} stroke={color} strokeWidth={sw} />)
  }
  const ticks: ReactElement[] = []
  const tickStep = 10 * pxPerMm >= 30 ? 10 : 50 * pxPerMm >= 30 ? 50 : 100
  for (let u = Math.ceil(u0 / tickStep) * tickStep; u <= u1 + 1e-9; u += tickStep)
    ticks.push(<g key={`tu${u}`}><line x1={u} y1={Y(v0)} x2={u} y2={Y(v0) + 5 * sw} stroke="var(--color-slate-400)" strokeWidth={sw} />
      <text x={u} y={Y(v0) + 15 * sw} fontSize={9 * sw} fill="var(--color-slate-400)" textAnchor="middle">{fmt(u)}</text></g>)
  for (let v = Math.ceil(v0 / tickStep) * tickStep; v <= v1 + 1e-9; v += tickStep)
    ticks.push(<g key={`tv${v}`}><line x1={u0} y1={Y(v)} x2={u0 - 5 * sw} y2={Y(v)} stroke="var(--color-slate-400)" strokeWidth={sw} />
      <text x={u0 - 7 * sw} y={Y(v) + 3 * sw} fontSize={9 * sw} fill="var(--color-slate-400)" textAnchor="end">{fmt(v)}</text></g>)

  const prof = spec.outer_profile
  const outline = face === 'top' && prof.type === 'polygon' && (prof.points_2d?.length ?? 0) >= 3
    ? <polygon points={prof.points_2d!.map(([x, y]) => `${x},${Y(y)}`).join(' ')} fill="rgba(148,163,184,0.06)" stroke="var(--color-slate-200)" strokeWidth={1.6 * sw} />
    : <rect x={u0} y={Y(v1)} width={u1 - u0} height={v1 - v0} rx={face === 'top' && prof.type === 'rounded_rectangle' ? prof.corner_radius : 0}
      fill="rgba(148,163,184,0.06)" stroke="var(--color-slate-200)" strokeWidth={1.6 * sw} />

  return (
    <div className="flex flex-col gap-1.5">
      <SketchpadToolbar
        faces={faces} face={face} setFace={setFace} grid={grid} setGrid={setGrid} snapCenter={snapCenter} setSnapCenter={setSnapCenter}
        snapAlign={snapAlign} setSnapAlign={setSnapAlign} onAdd={add} onFit={() => setView(fitView())}
        undo={p.undo} redo={p.redo} canUndo={p.canUndo} canRedo={p.canRedo} autoRebuild={p.autoRebuild} setAutoRebuild={p.setAutoRebuild}
      />
      <svg ref={svg} role="application" aria-label={`2D-schetsblok, vlak ${face}`} className="w-full touch-none select-none rounded-md border border-slate-800 bg-[#0b1220]"
        style={{ height }} viewBox={`${view.cx - view.w / 2} ${-(view.cy + vh / 2)} ${view.w} ${vh}`}
        onPointerDown={(e) => down(e, { kind: 'pan', start: toLocal(e), view, moved: false })} onPointerMove={move} onPointerUp={up}
        onPointerCancel={up} onWheel={wheel}>
        {gridLines}
        {outline}
        {ticks}
        {/* face origin (datum (0,0) on the top face) */}
        <g stroke="var(--color-rose-500)" strokeWidth={1.5 * sw}>
          <line x1={-12 * sw} y1={0} x2={12 * sw} y2={0} />
          <line x1={0} y1={-12 * sw} x2={0} y2={12 * sw} />
        </g>
        {guides.u !== undefined && <line x1={guides.u} y1={-(gy0 + vh)} x2={guides.u} y2={-gy0} stroke="var(--color-violet-400)" strokeWidth={sw} strokeDasharray={`${4 * sw} ${3 * sw}`} />}
        {guides.v !== undefined && <line x1={gx0} y1={Y(guides.v)} x2={gx0 + view.w} y2={Y(guides.v)} stroke="var(--color-violet-400)" strokeWidth={sw} strokeDasharray={`${4 * sw} ${3 * sw}`} />}
        {hidden}
        {onFace.map((f) => (
          <g key={f.id} data-fid={f.id} style={{ cursor: 'move' }} role="button" aria-label={`feature ${f.id}`}
            onPointerDown={(e) => {
              onSelect(f.id)
              down(e, { kind: 'move', id: f.id, start: toLocal(e), orig: structuredClone(f), moved: false, group: `drag:${f.id}:${Date.now()}` })
            }}>
            {shapes(f, {})}
            {dfm.has(f.id) && (() => {
              const pts = featurePositions(f)
              const q: Pt = pts[0] ?? (f.type === 'contour' ? [f.start_x, f.start_y] : f.type === 'slot' ? [(f.start_x + f.end_x) / 2, (f.start_y + f.end_y) / 2] : f.type === 'profile_groove' && f.start_x != null && f.end_x != null ? [(f.start_x + f.end_x) / 2, ((f.start_y ?? 0) + (f.end_y ?? 0)) / 2] : 'x_min' in f ? [(f.x_min + f.x_max) / 2, (f.y_min + f.y_max) / 2] : [0, 0])
              const r = ('diameter' in f ? f.diameter / 2 : 'length_x' in f ? Math.hypot(f.length_x, f.width_y) / 2 : 'width' in f ? f.width : 5) + 1.5
              return (
                <g pointerEvents="none">
                  <circle cx={q[0]} cy={Y(q[1])} r={r} fill="none" stroke="var(--color-rose-500)" strokeWidth={1.2 * sw} strokeDasharray={`${3 * sw} ${2 * sw}`} />
                  <circle cx={q[0] + r * 0.7} cy={Y(q[1]) - r * 0.7} r={6 * sw} fill="var(--color-rose-600)" />
                  <text x={q[0] + r * 0.7} y={Y(q[1]) - r * 0.7 + 3.5 * sw} fontSize={9 * sw} fill="white" textAnchor="middle">!</text>
                  <title>{dfm.get(f.id)!.join('\n')}</title>
                </g>
              )
            })()}
          </g>
        ))}
        {dims}
        {handles}
      </svg>
      <p className="text-xs text-slate-500">
        Slepen = verplaatsen (snap {grid > 0 ? `${grid} mm` : 'uit'}), blokjes = maat, dubbelklik op een maat = exacte waarde, wiel = zoomen,
        achtergrond slepen = schuiven. Gestippeld = features op de tegenoverliggende zijde.
        {!frame && ' Onbekend vlak.'}
        {spec.schema_version !== '2.0' && face !== 'top' && ' Let op: v1-PartSpec, zij- en ondervlakken in v1-coördinaten.'}
        {!ok(span) && ''}
      </p>
      {boltOpen && <BoltCircleModal face={face} center={center} nextId={nextId('BC')} onAdd={addBoltCircle} onClose={() => setBoltOpen(false)} />}
    </div>
  )
}
