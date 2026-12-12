import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import MaterialPicker from './MaterialPicker'
import SpecPreview2D from './SpecPreview2D'
import Sketchpad2D from './Sketchpad2D'
import { useSpecHistory } from '../hooks/useSpecHistory'
import { useMediaQuery } from '../hooks/useMediaQuery'
import { api, validationLines } from '../api/client'
import type {
  DFMReport, EdgeTreatment, Feature, FeatureType, GroovePathType, GrooveSectionType, JobDetail, PartSpec,
  ProcessAttribute, ProcessKind, ProfileGroove, Slot, TiltedPlane, XY,
} from '../types/partSpec'
import { DATUMS, EDGE_TARGETS, FACES, REVIEW_CONFIDENCE_THRESHOLD, needsReview } from '../types/partSpec'

const PROCESS_LABELS: Record<ProcessKind, string> = {
  surface_grinding: 'Vlakslijpen',
  cylindrical_grinding: 'Rondslijpen',
  honing: 'Honen',
  heat_treatment: 'Harden (2-staps)',
  wire_edm: 'Draadvonken (EDM)',
  anodizing: 'Anodiseren',
  engraving: 'Graveren',
}

const PROCESS_DEFAULT_ALLOWANCE: Record<ProcessKind, number> = {
  surface_grinding: 0.25,
  cylindrical_grinding: 0.25,
  honing: 0.05,
  heat_treatment: 0.25,
  wire_edm: 0,
  anodizing: 0,
  engraving: 0,
}

// ---- field model ------------------------------------------------------------------

type Kind = 'num' | 'numOpt' | 'enum' | 'pair' | 'points' | 'text' | 'bool' | 'holeKind'
interface FieldDef {
  key: string
  key2?: string // second key for 'pair'
  label: string
  kind: Kind
  options?: readonly string[]
  placeholder?: string
  wide?: boolean // spans two grid columns
  show?: (f: Rec) => boolean
  disabled?: (f: Rec) => boolean
}
type Rec = Record<string, unknown>

const FACE: FieldDef = { key: 'face', label: 'vlak', kind: 'enum', options: FACES }
const CENTER: FieldDef = { key: 'center_x', key2: 'center_y', label: 'midden x, y', kind: 'pair' }
const DEPTH: FieldDef = { key: 'depth', label: 'diepte', kind: 'numOpt', placeholder: 'door', disabled: (f) => !!f.through_all }
const THRU: FieldDef = { key: 'through_all', label: 'door', kind: 'bool' }
const CROSS: FieldDef = { key: 'intentional_intersection', label: 'bewust doorbreken', kind: 'bool' }
const hasPattern = (t: string) => (f: Rec) => (f.pattern as Rec | null | undefined)?.type === t

const PATTERN: FieldDef[] = [
  { key: 'pattern.count_x', label: 'aantal x', kind: 'num', show: hasPattern('linear') },
  { key: 'pattern.count_y', label: 'aantal y', kind: 'num', show: hasPattern('linear') },
  { key: 'pattern.pitch_x', label: 'steek x', kind: 'num', show: hasPattern('linear') },
  { key: 'pattern.pitch_y', label: 'steek y', kind: 'num', show: hasPattern('linear') },
  { key: 'pattern.count', label: 'aantal rond', kind: 'num', show: hasPattern('circular') },
  { key: 'pattern.radius', label: 'R steekcirkel', kind: 'num', show: hasPattern('circular') },
  { key: 'pattern.start_angle_deg', label: 'start °', kind: 'num', show: hasPattern('circular') },
]

const FIELDS: Record<FeatureType, FieldDef[]> = {
  hole: [
    FACE, CENTER, { key: 'diameter', label: 'Ø', kind: 'num' }, DEPTH, THRU,
    { key: 'hole_kind', label: 'soort', kind: 'holeKind' },
    { key: 'counterbore.diameter', label: 'verzink Ø', kind: 'num', show: (f) => !!f.counterbore },
    { key: 'counterbore.depth', label: 'verzinkdiepte', kind: 'num', show: (f) => !!f.counterbore },
    { key: 'countersink.diameter', label: 'csk Ø', kind: 'num', show: (f) => !!f.countersink },
    { key: 'countersink.angle_deg', label: 'csk °', kind: 'num', show: (f) => !!f.countersink },
    { key: 'thread', label: 'draad', kind: 'text', placeholder: 'geen (bv. M8)' },
    { key: 'thread_depth', label: 'draaddiepte', kind: 'numOpt', show: (f) => !!f.thread },
    { key: 'tolerance', label: 'tolerantie', kind: 'text', placeholder: 'geen (bv. H7)' },
    CROSS, ...PATTERN,
  ],
  pocket_rect: [
    FACE, CENTER, { key: 'length_x', label: 'lengte x', kind: 'num' }, { key: 'width_y', label: 'breedte y', kind: 'num' },
    { key: 'corner_radius', label: 'hoek R', kind: 'num' }, { key: 'rotation_deg', label: 'rotatie °', kind: 'num' },
    DEPTH, THRU, CROSS, ...PATTERN,
  ],
  pocket_circle: [FACE, CENTER, { key: 'diameter', label: 'Ø', kind: 'num' }, DEPTH, THRU, CROSS, ...PATTERN],
  pocket_polygon: [
    FACE, { key: 'points_2d', label: 'punten x, y; …', kind: 'points', wide: true },
    { key: 'corner_radius', label: 'hoek R', kind: 'num' }, DEPTH, THRU,
  ],
  contour: [
    FACE, { key: 'mode', label: 'soort', kind: 'enum', options: ['pocket', 'island'] }, DEPTH, THRU,
    { key: 'start_x', key2: 'start_y', label: 'start x, y', kind: 'pair' },
  ],
  slot: [
    FACE, { key: 'start_x', key2: 'start_y', label: 'start x, y', kind: 'pair' },
    { key: 'end_x', key2: 'end_y', label: 'eind x, y', kind: 'pair' },
    { key: 'width', label: 'breedte', kind: 'num' }, DEPTH, THRU, CROSS,
  ],
  profile_groove: [
    FACE,
    { key: 'section_type', label: 'doorsnede', kind: 'enum', options: ['rectangular', 't_slot', 'dovetail', 'trapezoid', 'semicircle', 'v_groove'] },
    { key: 'path_type', label: 'pad', kind: 'enum', options: ['line', 'circle', 'polyline'] },
    { key: 'width', label: 'breedte (top)', kind: 'num' },
    { key: 'depth', label: 'diepte', kind: 'num' },
    { key: 'base_width', label: 'T-bodem breedte', kind: 'num', show: (f) => f.section_type === 't_slot' },
    { key: 'neck_depth', label: 'T-hals diepte', kind: 'num', show: (f) => f.section_type === 't_slot' },
    { key: 'dovetail_angle_deg', label: 'hoek ° (45/60)', kind: 'num', show: (f) => f.section_type === 'dovetail' },
    { key: 'wall_angle_deg', label: 'flankhoek ° (bv. 24)', kind: 'num', show: (f) => f.section_type === 'trapezoid' },
    { key: 'start_x', key2: 'start_y', label: 'start x, y', kind: 'pair', show: (f) => f.path_type === 'line' },
    { key: 'end_x', key2: 'end_y', label: 'eind x, y', kind: 'pair', show: (f) => f.path_type === 'line' },
    { key: 'center_x', key2: 'center_y', label: 'centrum x, y', kind: 'pair', show: (f) => f.path_type === 'circle' },
    { key: 'radius', label: 'pad-radius R', kind: 'num', show: (f) => f.path_type === 'circle' },
    { key: 'points_2d', label: 'pad-punten (x,y; ...)', kind: 'points', wide: true, show: (f) => f.path_type === 'polyline' },
    { key: 'standard_preset', label: 'norm-preset', kind: 'text' },
  ],
  boss_rect: [
    FACE, CENTER, { key: 'length_x', label: 'lengte x', kind: 'num' }, { key: 'width_y', label: 'breedte y', kind: 'num' },
    { key: 'height', label: 'hoogte', kind: 'num' }, { key: 'corner_radius', label: 'hoek R', kind: 'num' },
    { key: 'rotation_deg', label: 'rotatie °', kind: 'num' }, ...PATTERN,
  ],
  boss_circle: [FACE, CENTER, { key: 'diameter', label: 'Ø', kind: 'num' }, { key: 'height', label: 'hoogte', kind: 'num' }, ...PATTERN],
  step_cut: [
    FACE, { key: 'x_min', key2: 'x_max', label: 'x van, tot', kind: 'pair' },
    { key: 'y_min', key2: 'y_max', label: 'y van, tot', kind: 'pair' },
    { key: 'depth', label: 'diepte', kind: 'num' }, { key: 'corner_radius', label: 'hoek R', kind: 'num' },
  ],
  angled_face_cut: [FACE, { key: 'offset', label: 'offset (mm)', kind: 'num' }],
  complex_3d: [
    { key: 'operation', label: 'bewerking', kind: 'enum', options: ['cut', 'union'] },
    { key: 'description', label: 'omschrijving', kind: 'text', wide: true },
  ],
}

const TEMPLATES: { [K in FeatureType]: Omit<Extract<Feature, { type: K }>, 'id'> } = {
  hole: { type: 'hole', face: 'top', center_x: 10, center_y: 10, diameter: 6.6, depth: null, through_all: true, confidence: 1 },
  pocket_rect: {
    type: 'pocket_rect', face: 'top', center_x: 30, center_y: 20, length_x: 20, width_y: 10, corner_radius: 3,
    rotation_deg: 0, depth: 5, through_all: false, confidence: 1,
  },
  pocket_circle: { type: 'pocket_circle', face: 'top', center_x: 30, center_y: 20, diameter: 20, depth: 5, through_all: false, confidence: 1 },
  pocket_polygon: {
    type: 'pocket_polygon', face: 'top', points_2d: [[10, 10], [30, 10], [20, 25]], corner_radius: 2, depth: 3,
    through_all: false, confidence: 1,
  },
  contour: {
    type: 'contour', face: 'top', mode: 'pocket', start_x: 10, start_y: 10, depth: 3, through_all: false, confidence: 1,
    segments: [{ type: 'line', x: 30, y: 10 }, { type: 'arc', x: 30, y: 30, cx: 30, cy: 20, dir: 'ccw' },
      { type: 'line', x: 10, y: 30 }, { type: 'line', x: 10, y: 10 }],
  },
  slot: { type: 'slot', face: 'top', start_x: 10, start_y: 10, end_x: 30, end_y: 10, width: 6, depth: 3, through_all: false, confidence: 1 },
  profile_groove: {
    type: 'profile_groove', face: 'top', section_type: 't_slot', path_type: 'line', standard_preset: 'DIN650_M10',
    width: 10.5, depth: 18, base_width: 18, neck_depth: 8, dovetail_angle_deg: 60,
    start_x: 0, start_y: 25, end_x: 80, end_y: 25, confidence: 1,
  },
  boss_rect: {
    type: 'boss_rect', face: 'top', center_x: 30, center_y: 20, length_x: 20, width_y: 10, height: 5, corner_radius: 0,
    rotation_deg: 0, confidence: 1,
  },
  boss_circle: { type: 'boss_circle', face: 'top', center_x: 30, center_y: 20, diameter: 10, height: 5, confidence: 1 },
  step_cut: { type: 'step_cut', face: 'top', x_min: 0, x_max: 10, y_min: 0, y_max: 50, depth: 5, corner_radius: 0, confidence: 1 },
  angled_face_cut: { type: 'angled_face_cut', face: 'plane:P1', offset: 0, confidence: 1 },
  complex_3d: { type: 'complex_3d', face: 'top', description: 'beschrijf de niet-prismatische vorm', operation: 'cut', confidence: 1 },
}

const PREFIX: Record<FeatureType, string> = {
  hole: 'H', pocket_rect: 'P', pocket_circle: 'P', pocket_polygon: 'P', contour: 'C', slot: 'S', profile_groove: 'G',
  boss_rect: 'B', boss_circle: 'B', step_cut: 'SC', angled_face_cut: 'AF', complex_3d: 'X',
}

const TYPE_LABEL: Record<FeatureType, string> = {
  hole: 'gat', pocket_rect: 'kamer ▭', pocket_circle: 'kamer ○', pocket_polygon: 'kamer ⬠', contour: 'contour ⌇',
  slot: 'sleuf', profile_groove: 'profielgroef (DIN)', boss_rect: 'nok ▭', boss_circle: 'nok ○', step_cut: 'stap',
  angled_face_cut: 'schuin vlak', complex_3d: '3D (AI)',
}

const GROOVE_DIN_PRESETS: Record<string, { label: string; patch: Partial<ProfileGroove> }> = {
  DIN650_M8: {
    label: 'DIN 650 T-gleuf M8 (8.5/15 × 15)',
    patch: { standard_preset: 'DIN650_M8', section_type: 't_slot' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 8.5, base_width: 15, neck_depth: 7, depth: 15 },
  },
  DIN650_M10: {
    label: 'DIN 650 T-gleuf M10 (10.5/18 × 18)',
    patch: { standard_preset: 'DIN650_M10', section_type: 't_slot' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 10.5, base_width: 18, neck_depth: 8, depth: 18 },
  },
  DIN650_M12: {
    label: 'DIN 650 T-gleuf M12 (12.5/22 × 22)',
    patch: { standard_preset: 'DIN650_M12', section_type: 't_slot' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 12.5, base_width: 22, neck_depth: 10, depth: 22 },
  },
  DIN6885_D25: {
    label: 'DIN 6885 Spiebaan as Ø22–30 (8 × 4)',
    patch: { standard_preset: 'DIN6885_D25', section_type: 'rectangular' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 8, depth: 4, base_width: null, neck_depth: null },
  },
  DIN6885_D35: {
    label: 'DIN 6885 Spiebaan as Ø30–38 (10 × 5)',
    patch: { standard_preset: 'DIN6885_D35', section_type: 'rectangular' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 10, depth: 5, base_width: null, neck_depth: null },
  },
  DOVETAIL_60: {
    label: 'Zwaluwstaart 60° (W12 × 8)',
    patch: { standard_preset: 'DOVETAIL_60', section_type: 'dovetail' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 12, depth: 8, dovetail_angle_deg: 60 },
  },
  ORING_D40: {
    label: 'O-ring vlakgroef Ø40 (2.6 × 2.0)',
    patch: { standard_preset: 'ORING_D40', section_type: 'rectangular' as GrooveSectionType, path_type: 'circle' as GroovePathType, center_x: 40, center_y: 40, radius: 20, width: 2.6, depth: 2.0 },
  },
  SEAL_TRAP_24: {
    label: 'Afdichtgroef 24° trapezium O-ring (W4.25 × 2.8)',
    patch: { standard_preset: 'SEAL_TRAP_24', section_type: 'trapezoid' as GrooveSectionType, path_type: 'circle' as GroovePathType, center_x: 40, center_y: 40, radius: 27.875, width: 4.25, depth: 2.8, wall_angle_deg: 24 },
  },
  OIL_SEMI_R2: {
    label: 'Smeergroef halfrond (W4 × 2)',
    patch: { standard_preset: 'OIL_SEMI_R2', section_type: 'semicircle' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 4, depth: 2 },
  },
  DIN509_UNDERCUT: {
    label: 'Vrijsteek DIN 509 (W2.5 × 0.4)',
    patch: { standard_preset: 'DIN509', section_type: 'v_groove' as GrooveSectionType, path_type: 'line' as GroovePathType, width: 2.5, depth: 0.4 },
  },
}

const GRID = 'grid grid-cols-2 gap-x-3 gap-y-2.5 sm:grid-cols-3 md:grid-cols-4 2xl:grid-cols-6'

// ---- helpers ------------------------------------------------------------------------

function newPlane(id: string, spec: PartSpec): TiltedPlane {
  const { length_x: L, width_y: W } = spec.stock
  return { id, name: null, origin_x: L, origin_y: W / 2, origin_z: 0, rot_a_deg: 0, rot_b_deg: 30, rot_c_deg: 0,
    rotation_convention: 'SPATIAL_XYZ', confidence: 1 }
}

/** Faces a feature can sit on: the six stock faces + every tilted plane (angled_face_cut: planes only). */
function faceOptions(spec: PartSpec, type: FeatureType): string[] {
  const planes = (spec.tilted_planes ?? []).map((p) => `plane:${p.id}`)
  return type === 'angled_face_cut' ? planes : [...FACES, ...planes]
}

function getPath(obj: Rec, path: string): unknown {
  return path.split('.').reduce<unknown>((o, k) => (o && typeof o === 'object' ? (o as Rec)[k] : undefined), obj)
}

function setPath<T extends object>(obj: T, path: string, value: unknown): T {
  const keys = path.split('.')
  const clone = structuredClone(obj) as Rec
  let cur = clone
  keys.slice(0, -1).forEach((k) => {
    if (!cur[k] || typeof cur[k] !== 'object') cur[k] = {}
    cur = cur[k] as Rec
  })
  cur[keys[keys.length - 1]] = value
  return clone as T
}

const fmtPair = (a: unknown, b: unknown) => (a == null || b == null ? '' : `${a}, ${b}`)
function parsePair(s: string): [number, number] | null {
  const m = s.split(/[;,\s]+/).filter(Boolean).map((x) => Number(x.replace(',', '.')))
  return m.length === 2 && m.every(Number.isFinite) ? [m[0], m[1]] : null
}
const fmtPoints = (ps?: XY[] | null) => (ps ?? []).map((p) => `${p[0]}, ${p[1]}`).join('; ')
function parsePoints(s: string): XY[] | null {
  const pts = s.split(';').map((x) => x.trim()).filter(Boolean).map(parsePair)
  return pts.length >= 3 && pts.every(Boolean) ? (pts as XY[]) : null
}

// ---- component --------------------------------------------------------------------------

interface Props {
  jobId: string
  spec: PartSpec
  version: number
  report: DFMReport | null
  selectedId: string | null
  onSelect: (id: string | null) => void
  busy: boolean
  onRebuilt: (detail: JobDetail) => void
  onReextract: () => void
}

export default function FeatureEditor({ jobId, spec, version, report, selectedId, onSelect, busy, onRebuilt, onReextract }: Props) {
  const { draft, setDraft, undo, redo, reset, canUndo, canRedo } = useSpecHistory(spec)
  const draftRef = useRef(draft)
  draftRef.current = draft
  const [mode, setMode] = useState<'table' | 'json'>('table')
  const [jsonText, setJsonText] = useState('')
  const [jsonError, setJsonError] = useState<string | null>(null)
  const [errors, setErrors] = useState<string[]>([])
  const [submitting, setSubmitting] = useState<'patch' | 'reextract' | null>(null)
  const [lastBuild, setLastBuild] = useState<string | null>(null)
  const [hint, setHint] = useState('')
  const [showAi, setShowAi] = useState(false)
  const narrow = useMediaQuery('(max-width: 639px)')
  const [preview, setPreview] = useState<boolean>(() => {
    try {
      const v = localStorage.getItem('chamfer.preview2d') ?? localStorage.getItem('pts.preview2d')
      return v !== '0'
    } catch {
      return true
    }
  })
  const [sketch, setSketch] = useState<boolean>(() => {
    if (spec.input_source === 'manual' && spec.features.length === 0) return true
    try {
      return (localStorage.getItem('chamfer.sketchpad') ?? localStorage.getItem('pts.sketchpad')) === '1'
    } catch {
      return false
    }
  })
  const [autoRebuild, setAutoRebuildState] = useState<boolean>(() => {
    try {
      return (localStorage.getItem('chamfer.autoRebuild') ?? localStorage.getItem('pts.autoRebuild')) === '1'
    } catch {
      return false
    }
  })
  const remember = (k: string, v: boolean) => {
    try {
      localStorage.setItem(k, v ? '1' : '0')
    } catch {
      /* private mode */
    }
  }
  const toggleSketch = () => setSketch((s) => { remember('chamfer.sketchpad', !s); return !s })
  const setAutoRebuild = (v: boolean) => { remember('chamfer.autoRebuild', v); setAutoRebuildState(v) }
  const togglePreview = () => {
    setPreview((p) => {
      try {
        localStorage.setItem('chamfer.preview2d', p ? '0' : '1')
      } catch {
        /* private mode */
      }
      return !p
    })
  }
  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({})

  useEffect(() => {
    reset(spec)
    setErrors([])
    if (spec.input_source === 'manual' && spec.features.length === 0) setSketch(true)
  }, [jobId, spec, version, reset])

  // Ctrl+Z / Ctrl+Shift+Z (Ctrl+Y) on the shared PartSpec history; text fields keep their own undo
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return
      const k = e.key.toLowerCase()
      if (k === 'z' && !e.shiftKey) { e.preventDefault(); undo() }
      else if ((k === 'z' && e.shiftKey) || k === 'y') { e.preventDefault(); redo() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [undo, redo])

  // v2.5 §2.4: auto-rebuild 600 ms after the last sketchpad edit (pointer-up)
  const rebuildTimer = useRef<number | undefined>(undefined)
  const onSketchCommit = () => {
    if (!autoRebuild) return
    window.clearTimeout(rebuildTimer.current)
    rebuildTimer.current = window.setTimeout(() => void rebuild(), 600)
  }
  useEffect(() => () => window.clearTimeout(rebuildTimer.current), [])

  useEffect(() => {
    if (selectedId) rowRefs.current[selectedId]?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [selectedId])

  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(spec), [draft, spec])
  const failed = useMemo(() => new Map(report?.feature_status.filter((s) => !s.ok).map((s) => [s.feature_id, s.error]) ?? []), [report])
  const flagged = useMemo(() => new Set(report?.issues.filter((i) => i.severity !== 'info' && i.feature_id).map((i) => i.feature_id!) ?? []), [report])
  const reviewCount =
    draft.features.filter((f) => needsReview(f.confidence)).length +
    draft.edge_treatments.filter((e) => needsReview(e.confidence)).length +
    (needsReview(draft.stock.confidence) ? 1 : 0) +
    (needsReview(draft.outer_profile.confidence) ? 1 : 0)

  const updFeature = (idx: number, path: string, value: unknown) =>
    setDraft((d) => ({ ...d, features: d.features.map((f, i) => (i === idx ? setPath(f, path, value) : f)) }), { group: `f${idx}:${path}` })
  const patchFeature = (idx: number, patch: Partial<Feature>, groupKey = 'patch') =>
    setDraft((d) => ({ ...d, features: d.features.map((f, i) => (i === idx ? ({ ...f, ...patch } as Feature) : f)) }), { group: `f${idx}:${groupKey}` })
  const updEdge = (idx: number, path: string, value: unknown) =>
    setDraft((d) => ({ ...d, edge_treatments: d.edge_treatments.map((e, i) => (i === idx ? setPath(e, path, value) : e)) }), { group: `e${idx}:${path}` })

  function nextId(prefix: string) {
    const used = new Set([
      ...draft.features.map((f) => f.id),
      ...draft.edge_treatments.map((e) => e.id),
      ...(draft.process_attributes ?? []).map((p) => p.id),
    ])
    let n = 1
    while (used.has(`${prefix}${n}`)) n++
    return `${prefix}${n}`
  }

  function addProcessAttr(process: ProcessKind = 'surface_grinding') {
    const pa: ProcessAttribute = {
      id: nextId('PM'),
      process,
      target: process === 'heat_treatment' || process === 'anodizing' ? 'whole_part' : 'top_face',
      stock_allowance_mm: PROCESS_DEFAULT_ALLOWANCE[process],
      ra_um: process === 'surface_grinding' ? 0.2 : process === 'honing' ? 0.1 : null,
      parallelism_mm: process === 'surface_grinding' ? 0.005 : null,
      hardness_hrc: process === 'heat_treatment' ? '58-62 HRC' : null,
      note: '',
    }
    setDraft((d) => ({ ...d, process_attributes: [...(d.process_attributes ?? []), pa] }))
  }

  function updProcessAttr(idx: number, patch: Partial<ProcessAttribute>) {
    setDraft((d) => ({
      ...d,
      process_attributes: (d.process_attributes ?? []).map((p, i) => (i === idx ? { ...p, ...patch } : p)),
    }))
  }

  function processTargetOptions(): { value: string; label: string }[] {
    const opts = [
      { value: 'top_face', label: 'Bovenvlak (top_face)' },
      { value: 'bottom_face', label: 'Ondervlak (bottom_face)' },
      { value: 'front_face', label: 'Voorvlak (front_face)' },
      { value: 'back_face', label: 'Achtervlak (back_face)' },
      { value: 'left_face', label: 'Linkervlak (left_face)' },
      { value: 'right_face', label: 'Rechtervlak (right_face)' },
      { value: 'whole_part', label: 'Gehele onderdeel (whole_part)' },
    ]
    for (const f of draft.features) {
      opts.push({ value: `feature:${f.id}:floor`, label: `${f.id} · bodem (floor)` })
      opts.push({ value: `feature:${f.id}:wall`, label: `${f.id} · wanden (wall)` })
      opts.push({ value: `feature:${f.id}:all`, label: `${f.id} · alle vlakken` })
    }
    return opts
  }

  function addFeature(type: FeatureType) {
    const f = { ...structuredClone(TEMPLATES[type]), id: nextId(PREFIX[type]) } as Feature
    let planes = draft.tilted_planes ?? []
    if (type === 'angled_face_cut') {
      if (!planes.length) planes = [newPlane('P1', draft)]
      f.face = `plane:${planes[0].id}`
    }
    setDraft((d) => ({
      ...d, schema_version: type === 'angled_face_cut' ? '2.0' : d.schema_version, tilted_planes: planes,
      features: [...d.features, f], requires_complex_3d_fallback: d.requires_complex_3d_fallback || type === 'complex_3d',
    }))
    onSelect(f.id)
  }

  function addPlane() {
    const used = new Set((draft.tilted_planes ?? []).map((p) => p.id))
    let n = 1
    while (used.has(`P${n}`)) n++
    setDraft((d) => ({ ...d, schema_version: '2.0', tilted_planes: [...(d.tilted_planes ?? []), newPlane(`P${n}`, d)] }))
  }

  function updPlane(idx: number, key: keyof TiltedPlane, v: unknown) {
    setDraft((d) => ({ ...d, tilted_planes: (d.tilted_planes ?? []).map((p, i) => (i === idx ? { ...p, [key]: v } : p)) }))
  }

  function addEdge() {
    const e: EdgeTreatment = { id: nextId('E'), type: 'chamfer', size: 0.5, target: 'top_outer_edges', confidence: 1 }
    setDraft((d) => ({ ...d, edge_treatments: [...d.edge_treatments, e] }))
  }

  function switchMode(m: 'table' | 'json') {
    if (m === 'json') {
      setJsonText(JSON.stringify(draft, null, 2))
      setJsonError(null)
    }
    setMode(m)
  }

  async function rebuild() {
    setSubmitting('patch')
    setErrors([])
    try {
      const t0 = performance.now()
      const detail = await api.patchSpec(jobId, draftRef.current)
      setLastBuild(`v${detail.version} · ${((performance.now() - t0) / 1000).toFixed(1)} s`)
      onRebuilt(detail)
    } catch (e) {
      setErrors(validationLines(e))
    } finally {
      setSubmitting(null)
    }
  }

  async function reextract() {
    setSubmitting('reextract')
    setErrors([])
    try {
      await api.reextract(jobId, hint.trim())
      setHint('')
      setShowAi(false)
      onReextract()
    } catch (e) {
      setErrors(validationLines(e))
    } finally {
      setSubmitting(null)
    }
  }

  const cardCls = (id: string, conf: number) =>
    `scroll-mt-4 rounded-lg border p-3 transition-colors ${
      selectedId === id
        ? 'border-sky-500 bg-sky-500/5 ring-1 ring-sky-500/40'
        : failed.has(id)
          ? 'border-rose-700 bg-rose-500/5'
          : needsReview(conf)
            ? 'border-amber-500/80 bg-amber-500/10'
            : flagged.has(id)
              ? 'border-amber-900/80 bg-slate-950/40'
              : 'border-slate-800 bg-slate-950/40'
    }`

  return (
    <section className="panel flex h-full min-h-0 flex-col">
      <div className="panel-title">
        <span className="flex flex-wrap items-center gap-2">
          PartSpec · v{version}
          {dirty && <span className="rounded bg-sky-500/20 px-1.5 py-0.5 text-xs text-sky-200">gewijzigd</span>}
          {reviewCount > 0 && (
            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-xs text-amber-300" title={`zekerheid < ${REVIEW_CONFIDENCE_THRESHOLD}`}>
              {reviewCount} te controleren
            </span>
          )}
        </span>
        <div className="flex gap-1 normal-case tracking-normal">
          <button className="btn" disabled={!canUndo} onClick={undo} title="Ongedaan maken (Ctrl+Z)" aria-label="Ongedaan maken">↶</button>
          <button className="btn" disabled={!canRedo} onClick={redo} title="Opnieuw (Ctrl+Shift+Z)" aria-label="Opnieuw">↷</button>
          <button className={`btn ${sketch ? 'btn-primary' : ''}`} onClick={toggleSketch} aria-pressed={sketch}
            title="Interactief 2D-schetsblok: tekenen, slepen, snappen per vlak">Schets</button>
          <button className={`btn ${preview ? 'btn-primary' : ''}`} onClick={togglePreview} aria-pressed={preview}
            title="Live 2D-voorbeeld (voor- en bovenaanzicht)">2D</button>
          <button className={`btn ${mode === 'table' ? 'btn-primary' : ''}`} onClick={() => switchMode('table')}>Formulier</button>
          <button className={`btn ${mode === 'json' ? 'btn-primary' : ''}`} onClick={() => switchMode('json')}>JSON</button>
        </div>
      </div>

      {sketch && mode === 'table' && (
        <div className="shrink-0 border-b border-slate-800 bg-slate-950/60 px-3 py-2">
          <Sketchpad2D spec={draft} setDraft={setDraft} selectedId={selectedId} onSelect={onSelect} report={report}
            onCommit={onSketchCommit} undo={undo} redo={redo} canUndo={canUndo} canRedo={canRedo}
            autoRebuild={autoRebuild} setAutoRebuild={setAutoRebuild} height={narrow ? 320 : 420} />
        </div>
      )}
      {preview && !sketch && mode === 'table' && (
        <div className="shrink-0 border-b border-slate-800 bg-slate-950/60 px-3 py-2">
          <SpecPreview2D spec={draft} selectedId={selectedId} onSelect={onSelect} height={narrow ? 170 : 260} />
        </div>
      )}
      {mode === 'table' ? (
        <div className="scroll-thin min-h-0 flex-1 space-y-3 overflow-y-auto overscroll-contain p-3">
          {/* part header */}
          <div className={GRID}>
            <TextField label="onderdeel" value={draft.part_name} wide onChange={(v) => setDraft((d) => ({ ...d, part_name: v || null }))} />
            <Field label="materiaal" wide>
              <MaterialPicker compact value={draft.material} onChange={(v) => setDraft((d) => ({ ...d, material: v || null }))} />
            </Field>
            <TextField label="alg. tolerantie" value={draft.general_tolerance} onChange={(v) => setDraft((d) => ({ ...d, general_tolerance: v || null }))} />
            <TextField label="tekeningnr." value={draft.part_number} onChange={(v) => setDraft((d) => ({ ...d, part_number: v || null }))} />
            <TextField label="revisie" value={draft.revision} onChange={(v) => setDraft((d) => ({ ...d, revision: v || null }))} />
            <Field label="nulpunt (mm)" wide>
              <select className="sel-input w-full" value={draft.datum_origin} onChange={(e) => setDraft((d) => ({ ...d, datum_origin: e.target.value as PartSpec['datum_origin'] }))}>
                {DATUMS.map((o) => <option key={o} value={o}>{o}</option>)}
              </select>
            </Field>
          </div>

          {/* stock */}
          <div className={cardCls('stock', draft.stock.confidence)}>
            <CardHeader title="Stock" conf={draft.stock.confidence} onVerify={() => setDraft((d) => ({ ...d, stock: { ...d.stock, confidence: 1 } }))} />
            <div className={GRID}>
              {(['length_x', 'width_y', 'thickness_z'] as const).map((k) => (
                <Field key={k} label={{ length_x: 'lengte x', width_y: 'breedte y', thickness_z: 'dikte z' }[k]}>
                  <NumberField value={draft.stock[k]} optional={false} onChange={(v) => setDraft((d) => ({ ...d, stock: { ...d.stock, [k]: v } }))} />
                </Field>
              ))}
            </div>
            <label
              className="mt-2.5 flex cursor-pointer items-center gap-2 rounded border border-slate-800 bg-slate-950/60 px-2.5 py-1.5 text-xs text-slate-300"
              title="Schakel in voor bestaande halffabricaten (bv. DIN-flens of voorgebrande plaat). 3D CAD behoudt het hele onderdeel, maar CAM SOP, DFM en QC slaan vlakfrezen, buitencontour en REF-features over."
            >
              <input
                type="checkbox"
                className="h-4 w-4 accent-amber-500"
                checked={!!draft.rework_blank_mode}
                onChange={(e) => setDraft((d) => ({ ...d, rework_blank_mode: e.target.checked }))}
              />
              <span className="font-medium text-slate-200">Bestaand halffabricaat — alleen bijbewerken</span>
              {draft.rework_blank_mode && (
                <span className="ml-auto rounded bg-amber-500/20 px-1.5 py-0.5 text-[11px] font-medium text-amber-300">
                  REWORK
                </span>
              )}
            </label>
          </div>

          {/* outer profile */}
          <div className={cardCls('outer_profile', draft.outer_profile.confidence)}>
            <CardHeader title="Buitencontour" conf={draft.outer_profile.confidence}
              onVerify={() => setDraft((d) => ({ ...d, outer_profile: { ...d.outer_profile, confidence: 1 } }))} />
            <div className={GRID}>
              <Field label="vorm">
                <select className="sel-input w-full" value={draft.outer_profile.type}
                  onChange={(e) => setDraft((d) => ({ ...d, outer_profile: { ...d.outer_profile, type: e.target.value as PartSpec['outer_profile']['type'] } }))}>
                  <option value="rectangle">rechthoek</option>
                  <option value="rounded_rectangle">afgeronde rechthoek</option>
                  <option value="polygon">polygoon</option>
                </select>
              </Field>
              {draft.outer_profile.type !== 'rectangle' && (
                <Field label="hoek R">
                  <NumberField value={draft.outer_profile.corner_radius} optional={false}
                    onChange={(v) => setDraft((d) => ({ ...d, outer_profile: { ...d.outer_profile, corner_radius: v as number } }))} />
                </Field>
              )}
              {draft.outer_profile.type === 'polygon' && (
                <Field label="punten x, y; …" wide>
                  <LazyText className="txt-input w-full" value={fmtPoints(draft.outer_profile.points_2d)} parse={parsePoints}
                    onCommit={(v) => setDraft((d) => ({ ...d, outer_profile: { ...d.outer_profile, points_2d: v } }))} />
                </Field>
              )}
            </div>
          </div>

          {/* v2.0 tilted 3+2 working planes */}
          {(draft.tilted_planes ?? []).map((p, idx) => (
            <div key={`tp${idx}`} className={cardCls(`plane:${p.id}`, p.confidence)}>
              <div className="mb-2.5 flex items-center gap-2">
                <input className="txt-input w-36 font-semibold sm:w-44" aria-label="vlak-id" value={p.id}
                  onChange={(e) => updPlane(idx, 'id', e.target.value)} />
                <span className="shrink-0 rounded bg-violet-900/50 px-1.5 py-0.5 text-xs text-violet-200" title="SPATIAL_XYZ: eerst om X, dan Y, dan Z">schuin werkvlak 3+2</span>
                <span className="ml-auto flex items-center gap-1.5">
                  <Conf value={p.confidence} onVerify={() => updPlane(idx, 'confidence', 1)} />
                  <button className="btn btn-danger !px-2" aria-label={`${p.id} verwijderen`}
                    onClick={() => setDraft((d) => ({ ...d, tilted_planes: (d.tilted_planes ?? []).filter((_, i) => i !== idx) }))}>
                    <TrashIcon />
                  </button>
                </span>
              </div>
              <div className={GRID}>
                {(['origin_x', 'origin_y', 'origin_z', 'rot_a_deg', 'rot_b_deg', 'rot_c_deg'] as const).map((k) => (
                  <Field key={k} label={{ origin_x: 'oorsprong x', origin_y: 'oorsprong y', origin_z: 'oorsprong z',
                    rot_a_deg: 'A ° (om X)', rot_b_deg: 'B ° (om Y)', rot_c_deg: 'C ° (om Z)' }[k]}>
                    <NumberField value={p[k]} optional={false} onChange={(v) => updPlane(idx, k, v)} />
                  </Field>
                ))}
              </div>
            </div>
          ))}

          {/* features */}
          {draft.features.map((f, idx) => (
            <div key={idx} ref={(el) => { rowRefs.current[f.id] = el }} onClick={() => onSelect(f.id)} className={cardCls(f.id, f.confidence)}>
              <div className="mb-2.5 flex items-center gap-2">
                <input className="txt-input w-36 font-semibold sm:w-44" aria-label="feature-id" value={f.id}
                  onChange={(e) => updFeature(idx, 'id', e.target.value)} />
                <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-300" title={f.type}>{TYPE_LABEL[f.type]}</span>
                {f.existing_in_blank && (
                  <span
                    className="shrink-0 rounded bg-amber-500/20 px-1.5 py-0.5 text-[11px] font-medium text-amber-300"
                    title="Reeds aanwezig in halffabricaat: wel in 3D CAD, overgeslagen in CAM/DFM/QC"
                  >
                    REF
                  </span>
                )}
                <span className="ml-auto flex items-center gap-1.5">
                  <Conf value={f.confidence} onVerify={() => updFeature(idx, 'confidence', 1)} />
                  <button className="btn btn-danger !px-2" aria-label={`${f.id} verwijderen`}
                    onClick={(e) => { e.stopPropagation(); setDraft((d) => ({ ...d, features: d.features.filter((_, i) => i !== idx) })) }}>
                    <TrashIcon />
                  </button>
                </span>
              </div>
              {f.type === 'profile_groove' && (
                <div className="mb-2 flex flex-wrap items-center gap-2 rounded border border-slate-800 bg-slate-950/60 px-2 py-1.5 text-xs">
                  <span className="text-slate-400">DIN-preset:</span>
                  <select
                    className="sel-input !py-0.5 text-xs"
                    aria-label="Kies DIN groef-preset"
                    value=""
                    onChange={(ev) => {
                      const pr = GROOVE_DIN_PRESETS[ev.target.value]
                      if (pr) patchFeature(idx, pr.patch, 'groove_preset')
                    }}
                  >
                    <option value="">Kies normgroef (DIN 650 / 6885 / O-ring / Zwaluwstaart)…</option>
                    {Object.entries(GROOVE_DIN_PRESETS).map(([k, v]) => (
                      <option key={k} value={k}>{v.label}</option>
                    ))}
                  </select>
                </div>
              )}
              {f.type === 'slot' ? (
                <SlotEditorFields
                  slot={f}
                  faces={faceOptions(draft, f.type)}
                  onPatch={(patch, groupKey) => patchFeature(idx, patch, groupKey)}
                />
              ) : (
                <div className={GRID}>
                  {FIELDS[f.type]
                    .filter((fd) => !fd.show || fd.show(f as unknown as Rec))
                    .map((fd) => <FieldInput key={fd.key} def={fd.key === 'face' ? { ...fd, options: faceOptions(draft, f.type) } : fd}
                      rec={f as unknown as Rec} onChange={(path, v) => updFeature(idx, path, v)} />)}
                </div>
              )}
              {/* v6.0a: per-feature isolated best-effort top-rim edge break */}
              {f.type !== 'angled_face_cut' && f.type !== 'complex_3d' && (
                <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-800/60 pt-2 text-xs text-slate-400">
                  <span className="uppercase tracking-wider text-[11px]">Bovenrand (best-effort):</span>
                  <select
                    className="sel-input !py-0.5 text-xs"
                    aria-label={`${f.id} bovenrand soort`}
                    value={f.top_edge?.type ?? ''}
                    onChange={(ev) => {
                      const v = ev.target.value
                      patchFeature(
                        idx,
                        { top_edge: v ? { type: v as 'chamfer' | 'fillet', size: f.top_edge?.size ?? 0.5 } : null },
                        'top_edge',
                      )
                    }}
                  >
                    <option value="">Scherp (geen)</option>
                    <option value="chamfer">Afschuining (×45°)</option>
                    <option value="fillet">Afronding (R)</option>
                  </select>
                  {f.top_edge && (
                    <div className="w-24">
                      <NumberField
                        value={f.top_edge.size}
                        optional={false}
                        onChange={(v) =>
                          v !== null &&
                          v > 0 &&
                          patchFeature(idx, { top_edge: { ...f.top_edge!, size: v } }, 'top_edge_size')
                        }
                      />
                    </div>
                  )}
                  <label
                    className="ml-auto flex cursor-pointer items-center gap-1.5 text-xs text-slate-300"
                    title="Feature zit al in het aangeleverde halffabricaat (bv. bestaande boutcirkel of boring): blijft in 3D STEP maar wordt overgeslagen door CAM, DFM en QC."
                  >
                    <input
                      type="checkbox"
                      className="h-3.5 w-3.5 accent-amber-500"
                      checked={!!f.existing_in_blank}
                      onChange={(ev) => patchFeature(idx, { existing_in_blank: ev.target.checked }, 'existing_in_blank')}
                    />
                    <span>Al in halffabricaat (REF)</span>
                  </label>
                </div>
              )}
              {('extra_positions' in f && (f.extra_positions?.length ?? 0) > 0) || f.type === 'complex_3d' || f.source_note || failed.has(f.id) ? (
                <div className="mt-2 space-y-0.5 text-xs">
                  {'extra_positions' in f && (f.extra_positions?.length ?? 0) > 0 && (
                    <div className="text-violet-300">+{f.extra_positions!.length} extra posities (bewerk in JSON)</div>
                  )}
                  {f.type === 'complex_3d' && (
                    <div className={f.code ? 'text-emerald-300' : 'text-amber-300'}>{f.code ? 'fallbackcode aanwezig' : 'nog geen fallbackcode (gebruik AI-herextractie)'}</div>
                  )}
                  {f.source_note && <div className="text-slate-400">“{f.source_note}”</div>}
                  {failed.has(f.id) && <div className="text-rose-300">bouwfout: {failed.get(f.id)}</div>}
                </div>
              ) : null}
            </div>
          ))}
          {draft.features.length === 0 && <p className="text-sm text-slate-500">Geen features.</p>}

          {/* edge treatments */}
          {draft.edge_treatments.map((e, idx) => (
            <div key={`e${idx}`} className={cardCls(e.id, e.confidence)} onClick={() => onSelect(e.id)}>
              <div className="mb-2.5 flex items-center gap-2">
                <input className="txt-input w-36 font-semibold sm:w-44" aria-label="id" value={e.id} onChange={(ev) => updEdge(idx, 'id', ev.target.value)} />
                <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-300">randbewerking</span>
                <span className="ml-auto flex items-center gap-1.5">
                  <Conf value={e.confidence} onVerify={() => updEdge(idx, 'confidence', 1)} />
                  <button className="btn btn-danger !px-2" aria-label={`${e.id} verwijderen`}
                    onClick={(ev) => { ev.stopPropagation(); setDraft((d) => ({ ...d, edge_treatments: d.edge_treatments.filter((_, i) => i !== idx) })) }}>
                    <TrashIcon />
                  </button>
                </span>
              </div>
              <div className={GRID}>
                <Field label="soort">
                  <select className="sel-input w-full" value={e.type} onChange={(ev) => updEdge(idx, 'type', ev.target.value)}>
                    <option value="chamfer">afschuining</option>
                    <option value="fillet">afronding</option>
                  </select>
                </Field>
                <Field label="maat"><NumberField value={e.size} optional={false} onChange={(v) => updEdge(idx, 'size', v)} /></Field>
                <Field label="randen" wide>
                  <select className="sel-input w-full" value={e.target} onChange={(ev) => updEdge(idx, 'target', ev.target.value)}>
                    {EDGE_TARGETS.map((t) => <option key={t} value={t}>{t}</option>)}
                  </select>
                </Field>
              </div>
            </div>
          ))}

          {/* v6.0a Layer-0 PMI / Process Attributes (grinding, heat treatment, EDM, anodizing, engraving) */}
          {(draft.process_attributes ?? []).map((pa, idx) => (
            <div key={`pa${idx}`} className="rounded-lg border border-cyan-800/70 bg-cyan-500/5 p-3">
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <input
                  className="txt-input w-28 font-mono text-xs font-semibold"
                  aria-label="proces id"
                  value={pa.id}
                  onChange={(ev) => updProcessAttr(idx, { id: ev.target.value })}
                />
                <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-xs font-medium text-cyan-200">
                  Laag-0 · {PROCESS_LABELS[pa.process]}
                </span>
                <button
                  type="button"
                  className="btn btn-danger ml-auto !px-2"
                  aria-label={`${pa.id} verwijderen`}
                  onClick={() =>
                    setDraft((d) => ({
                      ...d,
                      process_attributes: (d.process_attributes ?? []).filter((_, i) => i !== idx),
                    }))
                  }
                >
                  <TrashIcon />
                </button>
              </div>
              <div className={GRID}>
                <Field label="bewerking">
                  <select
                    className="sel-input w-full"
                    value={pa.process}
                    onChange={(ev) => {
                      const nextProc = ev.target.value as ProcessKind
                      updProcessAttr(idx, {
                        process: nextProc,
                        stock_allowance_mm: PROCESS_DEFAULT_ALLOWANCE[nextProc],
                      })
                    }}
                  >
                    {(Object.keys(PROCESS_LABELS) as ProcessKind[]).map((k) => (
                      <option key={k} value={k}>{PROCESS_LABELS[k]}</option>
                    ))}
                  </select>
                </Field>
                <Field label="doelvlak (face-binding)" wide>
                  <select
                    className="sel-input w-full"
                    value={pa.target}
                    onChange={(ev) => updProcessAttr(idx, { target: ev.target.value })}
                  >
                    {processTargetOptions().map((o) => (
                      <option key={o.value} value={o.value}>{o.label}</option>
                    ))}
                  </select>
                </Field>
                <Field label="overmaat (mm)">
                  <NumberField
                    value={pa.stock_allowance_mm ?? 0}
                    optional
                    onChange={(v) => updProcessAttr(idx, { stock_allowance_mm: v ?? 0 })}
                  />
                </Field>
                {(pa.process === 'surface_grinding' || pa.process === 'cylindrical_grinding' || pa.process === 'honing') && (
                  <>
                    <Field label="Ra (µm)">
                      <NumberField value={pa.ra_um ?? null} optional onChange={(v) => updProcessAttr(idx, { ra_um: v })} />
                    </Field>
                    <Field label="parallel // (mm)">
                      <NumberField
                        value={pa.parallelism_mm ?? null}
                        optional
                        onChange={(v) => updProcessAttr(idx, { parallelism_mm: v })}
                      />
                    </Field>
                  </>
                )}
                {pa.process === 'heat_treatment' && (
                  <Field label="hardheid (bv. 58-62 HRC)">
                    <input
                      className="txt-input w-full"
                      value={pa.hardness_hrc ?? ''}
                      onChange={(ev) => updProcessAttr(idx, { hardness_hrc: ev.target.value || null })}
                    />
                  </Field>
                )}
                {pa.process === 'anodizing' && (
                  <Field label="laagdikte (µm)">
                    <NumberField
                      value={pa.coating_thickness_um ?? null}
                      optional
                      onChange={(v) => updProcessAttr(idx, { coating_thickness_um: v })}
                    />
                  </Field>
                )}
                {pa.process === 'engraving' && (
                  <Field label="gravuretekst" wide>
                    <input
                      className="txt-input w-full"
                      value={pa.engraving_text ?? ''}
                      onChange={(ev) => updProcessAttr(idx, { engraving_text: ev.target.value || null })}
                    />
                  </Field>
                )}
                <Field label="notitie" wide>
                  <input
                    className="txt-input w-full"
                    value={pa.note ?? ''}
                    onChange={(ev) => updProcessAttr(idx, { note: ev.target.value })}
                  />
                </Field>
              </div>
            </div>
          ))}

          <div>
            <div className="field-label">toevoegen</div>
            <div className="flex flex-wrap gap-1.5">
              {(Object.keys(TEMPLATES) as FeatureType[]).map((t) => (
                <button key={t} className="btn" onClick={() => addFeature(t)}>+ {TYPE_LABEL[t]}</button>
              ))}
              <button className="btn" onClick={addEdge}>+ randbewerking</button>
              <button className="btn" onClick={addPlane} title="3+2: schuin werkvlak (PLANE SPATIAL)">+ schuin werkvlak</button>
              <button
                type="button"
                className="btn border-cyan-700/70 text-cyan-200"
                onClick={() => addProcessAttr('surface_grinding')}
                title="Laag-0 PMI: vlakslijpen, harden (2-staps), EDM, anodiseren of graveren"
              >
                + nabewerking (slijpen / harden / EDM)
              </button>
            </div>
          </div>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col p-3">
          <textarea
            className="scroll-thin min-h-[320px] flex-1 resize-none rounded-md border border-slate-700 bg-slate-950 p-2 font-mono text-xs text-slate-200 outline-none focus:border-sky-500 [@media(pointer:coarse)]:text-[13px]"
            spellCheck={false}
            value={jsonText}
            onChange={(e) => {
              setJsonText(e.target.value)
              try {
                setDraft(JSON.parse(e.target.value) as PartSpec)
                setJsonError(null)
              } catch (err) {
                setJsonError(String(err))
              }
            }}
          />
          {jsonError && <p className="mt-1 text-xs text-rose-400">{jsonError}</p>}
        </div>
      )}

      {/* action bar: always visible at the bottom of the editor */}
      <div className="space-y-2 border-t border-slate-800 bg-slate-900/95 px-3 py-2.5 backdrop-blur">
        {errors.length > 0 && (
          <ul className="max-h-28 list-disc space-y-0.5 overflow-y-auto pl-5 text-xs text-rose-300">
            {errors.slice(0, 12).map((e, i) => <li key={i}>{e}</li>)}
          </ul>
        )}
        <div className="flex items-center gap-2">
          <button className="btn btn-primary min-h-11 flex-1 !text-sm font-semibold sm:flex-none sm:px-5" disabled={busy || !!submitting || !!jsonError}
            onClick={() => void rebuild()} title="Deterministische rebuild zonder AI-aanroep (PATCH /spec)">
            {submitting === 'patch' ? 'Herberekenen…' : busy ? 'Pipeline loopt…' : 'Herbereken STEP'}
          </button>
          {dirty && (
            <button className="btn min-h-11" disabled={!!submitting} onClick={() => setDraft(spec)} title="Wijzigingen terugdraaien">
              <UndoIcon /> <span className="hidden sm:inline">Terugdraaien</span>
            </button>
          )}
          <button className={`btn min-h-11 ${showAi ? 'border-violet-600 text-violet-200' : ''}`} onClick={() => setShowAi((v) => !v)}
            aria-expanded={showAi} aria-label="AI opnieuw laten extraheren" title="AI opnieuw laten extraheren">
            <SparkIcon /> <span className="hidden sm:inline">AI</span>
          </button>
        </div>
        {lastBuild && !dirty && !submitting && <p className="text-xs text-emerald-300">✓ STEP herberekend: {lastBuild}</p>}
        {showAi && (
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              className="txt-input min-h-11 flex-1 !font-sans"
              placeholder="Hint, bv. 'Diepte van de pocket is 12mm' (optioneel)"
              value={hint}
              onChange={(e) => setHint(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && !busy && void reextract()}
            />
            <button className="btn min-h-11 border-violet-700 bg-violet-900/40 text-violet-100" disabled={busy || !!submitting} onClick={() => void reextract()}>
              {submitting === 'reextract' ? 'Starten…' : 'Opnieuw extraheren (AI)'}
            </button>
          </div>
        )}
      </div>
    </section>
  )
}

// ---- building blocks ---------------------------------------------------------------------------

function Field({ label, wide, children }: { label: string; wide?: boolean; children: ReactNode }) {
  return (
    <label className={`block min-w-0 ${wide ? 'col-span-2' : ''}`}>
      <span className="field-label">{label}</span>
      {children}
    </label>
  )
}

function CardHeader({ title, conf, onVerify }: { title: string; conf: number; onVerify: () => void }) {
  return (
    <div className="mb-2.5 flex items-center gap-2">
      <span className="text-sm font-semibold text-slate-100">{title}</span>
      <span className="ml-auto"><Conf value={conf} onVerify={onVerify} /></span>
    </div>
  )
}

function Conf({ value, onVerify }: { value: number; onVerify: () => void }) {
  const low = needsReview(value)
  return (
    <span className="flex items-center gap-1.5">
      <span title="Zekerheid van de AI-extractie"
        className={`rounded px-1.5 py-0.5 font-mono text-xs ${low ? 'bg-amber-500/25 text-amber-200' : 'bg-emerald-500/10 text-emerald-300'}`}>
        {Math.round(value * 100)}%
      </span>
      {low && (
        <button className="btn border-emerald-800 !px-2 text-emerald-300" title="Gecontroleerd tegen de tekening (zekerheid = 100%)"
          aria-label="Markeer als gecontroleerd" onClick={(e) => { e.stopPropagation(); onVerify() }}>
          ✓ <span className="hidden sm:inline">ok</span>
        </button>
      )}
    </span>
  )
}

function TextField({ label, value, wide, onChange }: { label: string; value?: string | null; wide?: boolean; onChange: (v: string) => void }) {
  return (
    <Field label={label} wide={wide}>
      <input className="txt-input w-full" value={value ?? ''} onChange={(e) => onChange(e.target.value)} />
    </Field>
  )
}

function FieldInput({ def, rec, onChange }: { def: FieldDef; rec: Rec; onChange: (path: string, v: unknown) => void }) {
  const value = getPath(rec, def.key)
  switch (def.kind) {
    case 'enum':
      return (
        <Field label={def.label} wide={def.wide}>
          <select className="sel-input w-full" value={String(value ?? '')} onChange={(e) => onChange(def.key, e.target.value)}>
            {def.options!.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </Field>
      )
    case 'num':
    case 'numOpt':
      return (
        <Field label={def.label} wide={def.wide}>
          <NumberField value={value as number | null | undefined} optional={def.kind === 'numOpt'} placeholder={def.placeholder}
            disabled={def.disabled?.(rec)} onChange={(v) => onChange(def.key, v)} />
        </Field>
      )
    case 'bool':
      return (
        <label className="flex min-w-0 cursor-pointer items-end gap-2 pb-2">
          <input type="checkbox" className="accent-sky-500" checked={!!value} onChange={(e) => onChange(def.key, e.target.checked)} />
          <span className="text-xs font-medium uppercase tracking-wide text-slate-300">{def.label}</span>
        </label>
      )
    case 'pair':
      return (
        <Field label={def.label} wide={def.wide}>
          <LazyText className="txt-input w-full text-right" value={fmtPair(value, getPath(rec, def.key2!))} parse={parsePair}
            onCommit={([a, b]) => { onChange(def.key, a); onChange(def.key2!, b) }} />
        </Field>
      )
    case 'points':
      return (
        <Field label={def.label} wide>
          <LazyText className="txt-input w-full" value={fmtPoints(value as XY[])} parse={parsePoints} onCommit={(v) => onChange(def.key, v)} />
        </Field>
      )
    case 'text':
      return (
        <Field label={def.label} wide={def.wide}>
          <input className="txt-input w-full" value={String(value ?? '')} placeholder={def.placeholder}
            onChange={(e) => onChange(def.key, e.target.value || null)} />
        </Field>
      )
    case 'holeKind': {
      const kind = rec.counterbore ? 'counterbore' : rec.countersink ? 'countersink' : 'plain'
      const d = Number(rec.diameter) || 6
      return (
        <Field label={def.label} wide>
          <select className="sel-input w-full" value={kind} onChange={(e) => {
            const k = e.target.value
            onChange('counterbore', k === 'counterbore' ? { diameter: +(d * 1.7).toFixed(1), depth: +(d * 0.9).toFixed(1) } : null)
            onChange('countersink', k === 'countersink' ? { diameter: +(d * 2).toFixed(1), angle_deg: 90 } : null)
          }}>
            <option value="plain">recht</option>
            <option value="counterbore">verzonken (cilindrisch)</option>
            <option value="countersink">verzonken (conisch)</option>
          </select>
        </Field>
      )
    }
  }
}

function NumberField({ value, optional, placeholder, disabled, onChange }: {
  value: number | null | undefined; optional: boolean; placeholder?: string; disabled?: boolean; onChange: (v: number | null) => void
}) {
  const [text, setText] = useState(value == null ? '' : String(value))
  useEffect(() => setText(value == null ? '' : String(value)), [value])
  const invalid = text !== '' && !Number.isFinite(Number(text.replace(',', '.')))
  return (
    <input
      className={`num-input ${invalid ? '!border-rose-500' : ''} ${disabled ? 'opacity-40' : ''}`}
      inputMode="decimal"
      enterKeyHint="next"
      disabled={disabled}
      value={text}
      placeholder={placeholder ?? (optional ? '—' : '0')}
      onChange={(e) => {
        setText(e.target.value)
        const t = e.target.value.trim().replace(',', '.')
        if (t === '' && optional) onChange(null)
        else if (t !== '' && Number.isFinite(Number(t))) onChange(Number(t))
      }}
    />
  )
}

function LazyText<T>({ value, parse, onCommit, className }: { value: string; parse: (s: string) => T | null; onCommit: (v: T) => void; className: string }) {
  const [text, setText] = useState(value)
  useEffect(() => setText(value), [value])
  return (
    <input
      className={`${className} ${parse(text) === null ? '!border-rose-500' : ''}`}
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        const p = parse(text)
        if (p !== null) onCommit(p)
        else setText(value)
      }}
      onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
    />
  )
}

type SlotEditMode = 'center' | 'start_angle' | 'endpoints'

function round3(v: number): number {
  const r = Math.round(v * 1000) / 1000
  return r === 0 ? 0 : r
}

function normAngleDeg(deg: number): number {
  let a = ((((deg + 180) % 360) + 360) % 360) - 180
  if (a <= -180) a += 360
  return round3(a)
}

function SlotEditorFields({
  slot,
  faces,
  onPatch,
}: {
  slot: Slot
  faces: readonly string[]
  onPatch: (patch: Partial<Slot>, groupKey?: string) => void
}) {
  const initialMode = (
    slot.ui_dimension_mode === 'start_angle' || slot.ui_dimension_mode === 'endpoints'
      ? slot.ui_dimension_mode
      : 'center'
  ) as SlotEditMode
  const [editMode, setEditMode] = useState<SlotEditMode>(initialMode)
  useEffect(() => {
    if (
      slot.ui_dimension_mode === 'center' ||
      slot.ui_dimension_mode === 'start_angle' ||
      slot.ui_dimension_mode === 'endpoints'
    ) {
      setEditMode(slot.ui_dimension_mode)
    }
  }, [slot.id, slot.ui_dimension_mode])

  const cx = round3((slot.start_x + slot.end_x) / 2)
  const cy = round3((slot.start_y + slot.end_y) / 2)
  const dx = slot.end_x - slot.start_x
  const dy = slot.end_y - slot.start_y
  const ctc = round3(Math.hypot(dx, dy))
  const width = slot.width
  const overall = round3(ctc + width)
  const radius = round3(width / 2)

  const lastAngleRef = useRef<number>(0)
  const angleDeg = ctc > 1e-6 ? normAngleDeg((Math.atan2(dy, dx) * 180) / Math.PI) : lastAngleRef.current
  if (ctc > 1e-6) lastAngleRef.current = angleDeg
  const anglePos360 = round3(((angleDeg % 360) + 360) % 360)

  const applyFromCenter = (ncx: number, ncy: number, nAngleDeg: number, nCtc: number, extra: Partial<Slot> = {}, groupKey = 'slot_geom') => {
    const a = normAngleDeg(nAngleDeg)
    lastAngleRef.current = a
    const rad = (a * Math.PI) / 180
    const half = Math.max(0, nCtc) / 2
    onPatch(
      {
        start_x: round3(ncx - half * Math.cos(rad)),
        start_y: round3(ncy - half * Math.sin(rad)),
        end_x: round3(ncx + half * Math.cos(rad)),
        end_y: round3(ncy + half * Math.sin(rad)),
        ...extra,
      },
      groupKey,
    )
  }

  const applyFromStart = (nsx: number, nsy: number, nAngleDeg: number, nCtc: number, extra: Partial<Slot> = {}, groupKey = 'slot_geom') => {
    const a = normAngleDeg(nAngleDeg)
    lastAngleRef.current = a
    const rad = (a * Math.PI) / 180
    const len = Math.max(0, nCtc)
    onPatch(
      {
        start_x: round3(nsx),
        start_y: round3(nsy),
        end_x: round3(nsx + len * Math.cos(rad)),
        end_y: round3(nsy + len * Math.sin(rad)),
        ...extra,
      },
      groupKey,
    )
  }

  const setAngle = (nextAngle: number) => {
    if (editMode === 'start_angle') applyFromStart(slot.start_x, slot.start_y, nextAngle, ctc, {}, 'slot_angle')
    else applyFromCenter(cx, cy, nextAngle, ctc, {}, 'slot_angle')
  }

  const setCtcLength = (nextCtc: number) => {
    const len = Math.max(0, nextCtc)
    if (editMode === 'start_angle') applyFromStart(slot.start_x, slot.start_y, angleDeg, len, {}, 'slot_len')
    else applyFromCenter(cx, cy, angleDeg, len, {}, 'slot_len')
  }

  const setOverallLength = (nextOverall: number) => {
    setCtcLength(Math.max(0, nextOverall - width))
  }

  const MODES: { id: SlotEditMode; label: string; title: string }[] = [
    { id: 'center', label: 'Middelpunt + Hoek', title: 'Definieer via middelpunt (Cx, Cy), hoek en lengte (H.o.H. of totaal)' },
    { id: 'start_angle', label: 'Start + Hoek', title: 'Definieer via startboog-middelpunt, hoek en lengte' },
    { id: 'endpoints', label: 'Start + Eind', title: 'Definieer direct via beide boogmiddelpunten (Start X,Y en Eind X,Y)' },
  ]

  return (
    <div className="space-y-2.5">
      {/* Mode bar + live orientation mini-preview */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-800/80 bg-slate-950/60 px-2 py-1.5">
        <div className="inline-flex flex-wrap gap-0.5 rounded bg-slate-900 p-0.5" role="group" aria-label="Sleuf invoermodus">
          {MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              title={m.title}
              onClick={(e) => {
                e.stopPropagation()
                setEditMode(m.id)
                onPatch({ ui_dimension_mode: m.id }, 'ui_dim_mode')
              }}
              className={`rounded px-2 py-0.5 text-xs font-medium transition ${
                editMode === m.id ? 'bg-sky-600 text-white' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {m.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2 text-xs text-slate-400" title="Visuele stand van de sleuf in bovenaanzicht (+X rechts, +Y omhoog)">
          <svg width="28" height="28" viewBox="0 0 28 28" className="shrink-0 rounded bg-slate-900/90 border border-slate-800" aria-hidden>
            <line x1="2" y1="14" x2="26" y2="14" stroke="#334155" strokeWidth="1" strokeDasharray="2 2" />
            <line x1="14" y1="2" x2="14" y2="26" stroke="#334155" strokeWidth="1" strokeDasharray="2 2" />
            <g transform={`rotate(${-angleDeg} 14 14)`}>
              <rect x="5" y="10.5" width="18" height="7" rx="3.5" fill="rgba(56,189,248,0.22)" stroke="#38bdf8" strokeWidth="1.4" />
              <circle cx="8.5" cy="14" r="1" fill="#38bdf8" />
              <circle cx="19.5" cy="14" r="1" fill="#38bdf8" />
            </g>
          </svg>
          <span className="font-mono text-slate-300">{angleDeg}°</span>
        </div>
      </div>

      {/* Main fields grid */}
      <div className={GRID}>
        <Field label="vlak">
          <select className="sel-input w-full" value={slot.face} onChange={(e) => onPatch({ face: e.target.value as Slot['face'] }, 'face')}>
            {faces.map((o) => (
              <option key={o} value={o}>{o}</option>
            ))}
          </select>
        </Field>

        {editMode === 'center' && (
          <Field label="middelpunt x, y">
            <LazyText
              className="txt-input w-full text-right"
              value={fmtPair(cx, cy)}
              parse={parsePair}
              onCommit={([nx, ny]) => applyFromCenter(nx, ny, angleDeg, ctc, {}, 'slot_center')}
            />
          </Field>
        )}

        {editMode === 'start_angle' && (
          <Field label="startboog x, y">
            <LazyText
              className="txt-input w-full text-right"
              value={fmtPair(slot.start_x, slot.start_y)}
              parse={parsePair}
              onCommit={([nx, ny]) => applyFromStart(nx, ny, angleDeg, ctc, {}, 'slot_start')}
            />
          </Field>
        )}

        {editMode === 'endpoints' && (
          <>
            <Field label="start x, y">
              <LazyText
                className="txt-input w-full text-right"
                value={fmtPair(slot.start_x, slot.start_y)}
                parse={parsePair}
                onCommit={([nx, ny]) => onPatch({ start_x: round3(nx), start_y: round3(ny) }, 'slot_start')}
              />
            </Field>
            <Field label="eind x, y">
              <LazyText
                className="txt-input w-full text-right"
                value={fmtPair(slot.end_x, slot.end_y)}
                parse={parsePair}
                onCommit={([nx, ny]) => onPatch({ end_x: round3(nx), end_y: round3(ny) }, 'slot_end')}
              />
            </Field>
          </>
        )}

        {editMode !== 'endpoints' && (
          <>
            <Field label="hoek ° (+X → CCW)">
              <NumberField value={angleDeg} optional={false} onChange={(v) => v !== null && setAngle(v)} />
            </Field>
            <Field label="H.o.H. lengte">
              <NumberField value={ctc} optional={false} onChange={(v) => v !== null && setCtcLength(v)} />
            </Field>
            <Field label="totaallengte">
              <NumberField value={overall} optional={false} onChange={(v) => v !== null && setOverallLength(v)} />
            </Field>
          </>
        )}

        <Field label={`breedte (R${radius})`}>
          <NumberField
            value={width}
            optional={false}
            onChange={(v) => v !== null && v > 0 && onPatch({ width: round3(v) }, 'width')}
          />
        </Field>

        <Field label="diepte">
          <NumberField
            value={slot.depth ?? null}
            optional
            placeholder="door"
            disabled={slot.through_all}
            onChange={(v) => onPatch({ depth: v }, 'depth')}
          />
        </Field>

        <label className="flex min-h-10 cursor-pointer items-center gap-2 self-end pb-1 text-xs text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 accent-sky-500"
            checked={Boolean(slot.through_all)}
            onChange={(e) => onPatch({ through_all: e.target.checked, ...(e.target.checked ? { depth: null } : {}) }, 'through_all')}
          />
          <span className="uppercase tracking-wider">door</span>
        </label>

        <label className="col-span-2 flex min-h-10 cursor-pointer items-center gap-2 self-end pb-1 text-xs text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 accent-sky-500"
            checked={Boolean(slot.intentional_intersection)}
            onChange={(e) => onPatch({ intentional_intersection: e.target.checked }, 'intentional_intersection')}
          />
          <span className="uppercase tracking-wider">bewust doorbreken</span>
        </label>
      </div>

      {/* Quick angle presets & mirror button */}
      {editMode !== 'endpoints' && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-slate-500">Snel draaien:</span>
          <button type="button" className="btn !px-2 !py-0.5 text-xs" onClick={() => setAngle(0)}>0° (H)</button>
          <button type="button" className="btn !px-2 !py-0.5 text-xs" onClick={() => setAngle(90)}>90° (V)</button>
          <button type="button" className="btn !px-2 !py-0.5 text-xs" onClick={() => setAngle(angleDeg + 90)} title="Draai 90° verder">±90°</button>
          <button type="button" className="btn !px-2 !py-0.5 text-xs" onClick={() => setAngle(-angleDeg)} title="Spiegel helling (/ ↔ \)">Spiegel (−α)</button>
          <button type="button" className="btn !px-2 !py-0.5 text-xs" onClick={() => setAngle(180 - angleDeg)} title="Spiegel om Y-as">180°−α</button>
        </div>
      )}

      {/* Always-visible live derived geometry summary */}
      <div className="rounded bg-slate-950/60 px-2 py-1 font-mono text-xs text-slate-400">
        Middelpunt ({cx}, {cy}) · H.o.H. <span className="text-slate-200">{ctc}</span> mm · Totaal{' '}
        <span className="text-sky-300">{overall}</span> mm · R{radius} · Hoek{' '}
        <span className="text-slate-200">{angleDeg}°</span>
        {anglePos360 !== angleDeg ? ` (${anglePos360}°)` : ''} · Start ({slot.start_x}, {slot.start_y}) → Eind ({slot.end_x}, {slot.end_y})
      </div>
    </div>
  )
}

// ---- icons ------------------------------------------------------------------------------------

const ico = { width: 16, height: 16, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const }
function TrashIcon() {
  return <svg {...ico} aria-hidden><path d="M3 6h18M8 6V4h8v2m-9 0 1 14h8l1-14" /></svg>
}
function UndoIcon() {
  return <svg {...ico} aria-hidden><path d="M9 14 4 9l5-5" /><path d="M4 9h10a6 6 0 0 1 0 12h-3" /></svg>
}
function SparkIcon() {
  return <svg {...ico} aria-hidden><path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6" /></svg>
}
