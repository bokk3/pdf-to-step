import { GizmoHelper, GizmoViewport, Grid, OrbitControls, useGLTF } from '@react-three/drei'
import { Canvas, useThree, type ThreeEvent } from '@react-three/fiber'
import { Component, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useState, type ReactNode } from 'react'
import * as THREE from 'three'
import {
  api,
  type DualInputBindingResult,
  type FaceBindingStatus,
  type StepFaceSummary,
  type StepGeometryInventory,
} from '../api/client'
import type { JobDetail } from '../types/partSpec'
import { DFM3D_CATEGORY_META, type DfmHighlightMap } from './Dfm3DOverlayPanel'
import PdfViewer from './PdfViewer'

THREE.Object3D.DEFAULT_UP.set(0, 0, 1)

interface Props {
  job: JobDetail
  dfmHighlights?: DfmHighlightMap
  /** v4.8: per-face hex colors for 3+2 indexed orientations & 5-axis simultaneous magenta zones */
  extraFaceColors?: Record<number, string>
  onBindingsUpdated?: () => void
  onXcafExported?: () => void
}

const STATUS_BADGE: Record<FaceBindingStatus, { label: string; cls: string }> = {
  AUTO_MATCHED: { label: 'AUTO_MATCHED', cls: 'border-emerald-700 bg-emerald-500/15 text-emerald-300' },
  USER_CONFIRMED: { label: 'BEVESTIGD', cls: 'border-emerald-500 bg-emerald-500/25 text-emerald-200' },
  AMBIGUOUS: { label: 'AMBIGUOUS', cls: 'border-amber-600 bg-amber-500/20 text-amber-200' },
  UNMATCHED: { label: 'UNMATCHED', cls: 'border-rose-700 bg-rose-500/15 text-rose-300' },
  REJECTED: { label: 'VERWORPEN', cls: 'border-slate-700 bg-slate-800 text-slate-400' },
}

const COLOR_SELECTED = '#10b981'
const COLOR_CANDIDATE = '#f59e0b'
const COLOR_OTHER_BOUND = '#0d9488'
const COLOR_DEFAULT = '#94a3b8'

export default function StepFaceBinder({
  job,
  dfmHighlights = {},
  extraFaceColors = {},
  onBindingsUpdated,
  onXcafExported,
}: Props) {
  const [bindingResult, setBindingResult] = useState<DualInputBindingResult | null>(null)
  const [inventory, setInventory] = useState<StepGeometryInventory | null>(null)
  const [selectedCalloutId, setSelectedCalloutId] = useState<string | null>(null)
  const [hoveredFace, setHoveredFace] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [patching, setPatching] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [exportInfo, setExportInfo] = useState<{
    annotated_step_url: string
    colored_faces: Record<string, number>
    qc_items_count: number
  } | null>(null)
  const [showPdf, setShowPdf] = useState(false)

  // 3D viewport controls
  const [wireframe, setWireframe] = useState(false)
  const [edges, setEdges] = useState(true)
  const [grid, setGrid] = useState(true)
  const [fitTick, setFitTick] = useState(0)

  const glbUrl = job.artifacts['preview_faces.glb'] || `/api/jobs/${job.job_id}/artifacts/dual_input/preview_faces.glb`
  const pdfUrl = job.artifacts['original.pdf']
  const existingXcafUrl = job.artifacts['annotated_model.step']
    ? `${job.artifacts['annotated_model.step']}?download=true`
    : null

  const loadData = useCallback(() => {
    setLoading(true)
    setErr(null)
    Promise.all([api.getDualBindings(job.job_id), api.getDualInventory(job.job_id)])
      .then(([bRes, invRes]) => {
        setBindingResult(bRes)
        setInventory(invRes.inventory)
        setSelectedCalloutId((cur) => {
          if (cur && bRes.bindings.some((b) => b.callout.callout_id === cur)) return cur
          const firstAmb = bRes.bindings.find((b) => b.status === 'AMBIGUOUS')
          return (firstAmb ?? bRes.bindings[0])?.callout.callout_id ?? null
        })
      })
      .catch((e: unknown) => setErr(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false))
  }, [job.job_id])

  useEffect(() => {
    setExportInfo(null)
    loadData()
  }, [loadData])

  const bindings = bindingResult?.bindings ?? []
  const selectedBinding = useMemo(
    () => bindings.find((b) => b.callout.callout_id === selectedCalloutId) ?? null,
    [bindings, selectedCalloutId],
  )

  const selectedFaces = useMemo(() => new Set(selectedBinding?.bound_face_indices ?? []), [selectedBinding])
  const candidateFaces = useMemo(() => new Set(selectedBinding?.candidate_face_indices ?? []), [selectedBinding])
  const otherBoundFaces = useMemo(() => {
    const s = new Set<number>()
    for (const b of bindings) {
      if (b.callout.callout_id === selectedCalloutId) continue
      if (b.status === 'REJECTED') continue
      for (const fi of b.bound_face_indices) s.add(fi)
    }
    return s
  }, [bindings, selectedCalloutId])

  const faceLookup = useMemo(() => {
    const m = new Map<number, StepFaceSummary>()
    for (const f of inventory?.faces ?? []) m.set(f.face_index, f)
    return m
  }, [inventory])

  const bboxSize = useMemo<[number, number, number]>(() => {
    if (!inventory) return [120, 120, 80]
    return [
      Math.max(inventory.bbox_max[0] - inventory.bbox_min[0], 10),
      Math.max(inventory.bbox_max[1] - inventory.bbox_min[1], 10),
      Math.max(inventory.bbox_max[2] - inventory.bbox_min[2], 10),
    ]
  }, [inventory])
  const maxDim = Math.max(...bboxSize, 10)
  const floorZ = inventory?.bbox_min[2] ?? 0

  const applyBindingPatch = useCallback(
    async (
      calloutId: string,
      status: 'USER_CONFIRMED' | 'REJECTED',
      boundFaces: number[],
      reason?: string,
    ) => {
      setPatching(true)
      setErr(null)
      try {
        const updated = await api.patchDualBinding(job.job_id, calloutId, {
          status,
          bound_face_indices: boundFaces,
          match_reason: reason,
        })
        setBindingResult(updated)
        onBindingsUpdated?.()
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e))
      } finally {
        setPatching(false)
      }
    },
    [job.job_id, onBindingsUpdated],
  )

  const handleFaceClick = useCallback(
    (faceIdx: number) => {
      if (patching) return
      if (!selectedBinding) {
        const owner = bindings.find(
          (b) => b.bound_face_indices.includes(faceIdx) || b.candidate_face_indices.includes(faceIdx),
        )
        if (owner) setSelectedCalloutId(owner.callout.callout_id)
        return
      }
      const prev = selectedBinding.bound_face_indices
      const next = prev.includes(faceIdx)
        ? prev.filter((x) => x !== faceIdx)
        : [...prev, faceIdx].sort((a, b) => a - b)
      void applyBindingPatch(selectedBinding.callout.callout_id, 'USER_CONFIRMED', next)
    },
    [patching, selectedBinding, bindings, applyBindingPatch],
  )

  const handleExportXcaf = async () => {
    setExporting(true)
    setErr(null)
    try {
      const res = await api.exportDualXcaf(job.job_id)
      setExportInfo(res)
      onXcafExported?.()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setExporting(false)
    }
  }

  const confirmedCount = bindings.filter(
    (b) => b.status === 'AUTO_MATCHED' || b.status === 'USER_CONFIRMED',
  ).length
  const hoveredMeta = hoveredFace !== null ? faceLookup.get(hoveredFace) ?? null : null
  const xcafDownloadUrl = exportInfo?.annotated_step_url ?? existingXcafUrl

  return (
    <section className="panel overflow-hidden">
      <div className="panel-title">
        <div className="flex flex-wrap items-center gap-2">
          <span>Dual-Input · 3D Face Binder &amp; XCAF STEP</span>
          {inventory && (
            <span className="font-mono text-[11px] font-normal normal-case text-slate-400">
              {inventory.faces.length} B-Rep vlakken · {inventory.cylinder_groups.length} cilindergroepen
              {inventory.rotational_hint ? ' · rotatiedeel' : ''}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 normal-case tracking-normal">
          <span className="rounded border border-emerald-700/70 bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300">
            {confirmedCount} gekoppeld
          </span>
          {(bindingResult?.ambiguous_count ?? 0) > 0 && (
            <span className="rounded border border-amber-600/70 bg-amber-500/15 px-2 py-0.5 text-[11px] text-amber-200">
              {bindingResult?.ambiguous_count} AMBIGUOUS
            </span>
          )}
          {(bindingResult?.unmatched_count ?? 0) > 0 && (
            <span className="rounded border border-rose-700/70 bg-rose-500/15 px-2 py-0.5 text-[11px] text-rose-300">
              {bindingResult?.unmatched_count} unmatched
            </span>
          )}
          <button
            type="button"
            className="btn btn-primary"
            disabled={exporting || bindings.length === 0}
            onClick={() => void handleExportXcaf()}
          >
            {exporting ? 'XCAF exporteren…' : 'Exporteer XCAF STEP & Sync QC'}
          </button>
          {xcafDownloadUrl && (
            <a className="btn border-emerald-700 text-emerald-200" href={xcafDownloadUrl}>
              Download annotated_model.step
            </a>
          )}
        </div>
      </div>

      {err && (
        <div className="mx-3 mt-2 rounded border border-rose-800 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-200">
          {err}
        </div>
      )}
      {exportInfo && (
        <div className="mx-3 mt-2 flex flex-wrap items-center justify-between gap-2 rounded border border-emerald-700/70 bg-emerald-950/30 px-3 py-1.5 text-xs text-emerald-200">
          <span>
            XCAF AP214/AP242 STEP opgeslagen · {exportInfo.qc_items_count} QC-ballonnen gesynchroniseerd ·
            kleuren: {Object.entries(exportInfo.colored_faces).map(([k, v]) => `${k}=${v}`).join(', ') || 'geen'}
          </span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 p-3 xl:grid-cols-2">
        {/* Left pane: Callout list + collapsible PDF */}
        <div className="flex flex-col gap-2 min-h-[460px]">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-slate-400">
              Klik een callout links en klik daarna op de bijbehorende vlakken in het 3D-model rechts.
            </span>
            {pdfUrl && (
              <button type="button" className="btn" onClick={() => setShowPdf((v) => !v)}>
                {showPdf ? 'Verberg PDF-tekening' : 'Toon PDF-tekening'}
              </button>
            )}
          </div>

          {showPdf && pdfUrl && (
            <div className="h-64 min-h-[220px] rounded border border-slate-800 overflow-hidden">
              <PdfViewer url={pdfUrl} />
            </div>
          )}

          {loading ? (
            <div className="p-4 text-xs text-slate-400">Bindings laden…</div>
          ) : bindings.length === 0 ? (
            <div className="rounded border border-slate-800 bg-slate-950/60 p-4 text-xs text-slate-400">
              Geen PDF-callouts gedetecteerd in deze tekening.
            </div>
          ) : (
            <ul className="scroll-thin max-h-[520px] flex-1 space-y-2 overflow-y-auto pr-1">
              {bindings.map((b) => {
                const c = b.callout
                const isSelected = c.callout_id === selectedCalloutId
                const badge = STATUS_BADGE[b.status] ?? STATUS_BADGE.UNMATCHED
                return (
                  <li
                    key={c.callout_id}
                    onClick={() => setSelectedCalloutId(c.callout_id)}
                    className={`cursor-pointer rounded-md border p-2.5 transition ${
                      isSelected
                        ? 'border-sky-500 bg-sky-500/10'
                        : 'border-slate-800 bg-slate-950/60 hover:border-slate-700'
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-xs font-semibold text-slate-100">{c.raw_text}</span>
                      <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${badge.cls}`}>
                        {badge.label}
                      </span>
                      <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-[10px] text-slate-400">
                        {c.kind}
                      </span>
                      {c.count > 1 && (
                        <span className="font-mono text-[10px] text-slate-300">{c.count}×</span>
                      )}
                      {c.pcd_mm !== null && (
                        <span className="font-mono text-[10px] text-indigo-300">PCD {c.pcd_mm} mm</span>
                      )}
                      {c.iso_fit && (
                        <span className="font-mono text-[10px] text-cyan-300">{c.iso_fit}</span>
                      )}
                      {c.thread_spec && (
                        <span className="font-mono text-[10px] text-amber-200">{c.thread_spec}</span>
                      )}
                      {c.roughness_ra !== null && (
                        <span className="font-mono text-[10px] text-violet-300">Ra {c.roughness_ra}</span>
                      )}
                      <span className="ml-auto font-mono text-[10px] text-slate-500">
                        {Math.round(b.confidence * 100)}%
                      </span>
                    </div>

                    {b.iso286 && (
                      <div className="mt-1 font-mono text-[11px] text-emerald-300">
                        EN ISO 286: {b.iso286.min_mm.toFixed(4)} .. {b.iso286.max_mm.toFixed(4)} mm (
                        {b.iso286.upper_dev_um >= 0 ? '+' : ''}
                        {b.iso286.upper_dev_um} / {b.iso286.lower_dev_um >= 0 ? '+' : ''}
                        {b.iso286.lower_dev_um} µm)
                      </div>
                    )}

                    <div className="mt-1 text-[11px] text-slate-400">{b.match_reason}</div>

                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px]">
                      {b.bound_face_indices.length > 0 ? (
                        <span className="font-mono text-emerald-300">
                          Vlakken: {b.bound_face_indices.map((i) => `#${i}`).join(', ')}
                        </span>
                      ) : b.candidate_face_indices.length > 0 ? (
                        <span className="font-mono text-amber-300">
                          Kandidaten (klik in 3D): {b.candidate_face_indices.map((i) => `#${i}`).join(', ')}
                        </span>
                      ) : (
                        <span className="text-slate-500">Geen vlakken gekoppeld (klik in 3D om te binden)</span>
                      )}

                      {isSelected && (
                        <div className="ml-auto flex flex-wrap gap-1" onClick={(e) => e.stopPropagation()}>
                          {b.bound_face_indices.length > 0 && b.status !== 'USER_CONFIRMED' && (
                            <button
                              type="button"
                              className="btn border-emerald-700 text-emerald-200 py-0.5 text-[11px]"
                              disabled={patching}
                              onClick={() =>
                                void applyBindingPatch(c.callout_id, 'USER_CONFIRMED', b.bound_face_indices)
                              }
                            >
                              Bevestig
                            </button>
                          )}
                          {b.bound_face_indices.length > 0 && (
                            <button
                              type="button"
                              className="btn py-0.5 text-[11px]"
                              disabled={patching}
                              onClick={() => void applyBindingPatch(c.callout_id, 'USER_CONFIRMED', [])}
                            >
                              Wis vlakken
                            </button>
                          )}
                          {b.status !== 'REJECTED' && (
                            <button
                              type="button"
                              className="btn btn-danger py-0.5 text-[11px]"
                              disabled={patching}
                              onClick={() => void applyBindingPatch(c.callout_id, 'REJECTED', [])}
                            >
                              Verwerp
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        {/* Right pane: Interactive Face-Selectable 3D Viewport */}
        <div className="flex flex-col rounded-md border border-slate-800 bg-slate-950 overflow-hidden min-h-[460px]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-[11px]">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1 text-emerald-300">
                <span className="h-2 w-2 rounded-full bg-[#10b981]" /> Gekoppeld
              </span>
              <span className="inline-flex items-center gap-1 text-amber-300">
                <span className="h-2 w-2 rounded-full bg-[#f59e0b]" /> Kandidaat
              </span>
              <span className="inline-flex items-center gap-1 text-teal-300">
                <span className="h-2 w-2 rounded-full bg-[#0d9488]" /> Overig
              </span>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                className={`btn py-0.5 text-[11px] ${wireframe ? 'border-sky-600 text-sky-200' : ''}`}
                onClick={() => setWireframe((v) => !v)}
              >
                Draad
              </button>
              <button
                type="button"
                className={`btn py-0.5 text-[11px] ${edges ? 'border-sky-600 text-sky-200' : ''}`}
                onClick={() => setEdges((v) => !v)}
              >
                Randen
              </button>
              <button
                type="button"
                className={`btn py-0.5 text-[11px] ${grid ? 'border-sky-600 text-sky-200' : ''}`}
                onClick={() => setGrid((v) => !v)}
              >
                Raster
              </button>
              <button
                type="button"
                className="btn py-0.5 text-[11px]"
                onClick={() => setFitTick((t) => t + 1)}
                title="Passend maken"
              >
                ⤢
              </button>
            </div>
          </div>

          <div className="relative flex-1 min-h-[380px]">
            <ErrorBoundary
              key={glbUrl}
              fallback={
                <div className="flex h-full items-center justify-center p-6 text-xs text-slate-500">
                  Kan 3D face-mesh ({glbUrl}) niet laden.
                </div>
              }
            >
              <Canvas
                dpr={[1, 2]}
                camera={{ position: [maxDim * 1.6, -maxDim * 2, maxDim * 1.4], fov: 35, near: 0.1, far: maxDim * 200 }}
                gl={{ antialias: true }}
                className="!absolute inset-0"
              >
                <color attach="background" args={['#0b1220']} />
                <ambientLight intensity={0.5} />
                <hemisphereLight args={['#f1f5f9', '#334155', 0.95]} />
                <directionalLight position={[maxDim * 2, -maxDim * 3, maxDim * 4]} intensity={1.5} />
                <directionalLight position={[-maxDim * 3, maxDim * 2, maxDim]} intensity={0.65} />
                <OrbitControls makeDefault enableDamping dampingFactor={0.12} />
                <Suspense fallback={null}>
                  <FaceSelectableModel
                    url={glbUrl}
                    wireframe={wireframe}
                    edges={edges}
                    fitTick={fitTick}
                    selectedFaces={selectedFaces}
                    candidateFaces={candidateFaces}
                    otherBoundFaces={otherBoundFaces}
                    dfmHighlights={dfmHighlights}
                    extraFaceColors={extraFaceColors}
                    hoveredFace={hoveredFace}
                    onFaceClick={handleFaceClick}
                    onFaceHover={setHoveredFace}
                  />
                </Suspense>
                {grid && (
                  <Grid
                    position={[0, 0, floorZ - Math.max(maxDim * 0.002, 0.05)]}
                    rotation={[Math.PI / 2, 0, 0]}
                    cellSize={maxDim > 200 ? 10 : 5}
                    sectionSize={maxDim > 200 ? 100 : 50}
                    cellColor="#1e293b"
                    sectionColor="#334155"
                    fadeDistance={maxDim * 12}
                    infiniteGrid
                  />
                )}
                <GizmoHelper alignment="bottom-right" margin={[56, 56]}>
                  <GizmoViewport axisColors={['#f43f5e', '#22c55e', '#3b82f6']} labelColor="white" />
                </GizmoHelper>
              </Canvas>
            </ErrorBoundary>

            <div className="pointer-events-none absolute left-2.5 top-2.5 flex flex-wrap gap-1.5">
              {selectedBinding && (
                <div className="rounded border border-slate-700/80 bg-slate-950/85 px-2 py-1 text-[11px] text-slate-200 backdrop-blur-xs">
                  Actief: <span className="font-mono font-semibold text-sky-300">{selectedBinding.callout.raw_text}</span>
                </div>
              )}
              {hoveredFace !== null && (
                <div className="rounded border border-sky-700/80 bg-slate-950/85 px-2 py-1 font-mono text-[11px] text-sky-200 backdrop-blur-xs">
                  Vlak #{hoveredFace}
                  {hoveredMeta ? ` · ${hoveredMeta.surface_type}` : ''}
                  {hoveredMeta?.diameter_mm ? ` · Ø${hoveredMeta.diameter_mm} mm` : ''}
                  {hoveredMeta?.is_internal === true ? ' (intern)' : hoveredMeta?.is_internal === false ? ' (extern)' : ''}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </section>
  )
}

function extractFaceIndex(obj: THREE.Object3D | null): number | null {
  let cur: THREE.Object3D | null = obj
  while (cur) {
    const m = /^face_(\d+)$/.exec(cur.name)
    if (m) return Number(m[1])
    cur = cur.parent
  }
  return null
}

interface ModelProps {
  url: string
  wireframe: boolean
  edges: boolean
  fitTick: number
  selectedFaces: Set<number>
  candidateFaces: Set<number>
  otherBoundFaces: Set<number>
  dfmHighlights: DfmHighlightMap
  extraFaceColors: Record<number, string>
  hoveredFace: number | null
  onFaceClick: (faceIdx: number) => void
  onFaceHover: (faceIdx: number | null) => void
}

function FaceSelectableModel({
  url,
  wireframe,
  edges,
  fitTick,
  selectedFaces,
  candidateFaces,
  otherBoundFaces,
  dfmHighlights,
  extraFaceColors,
  hoveredFace,
  onFaceClick,
  onFaceHover,
}: ModelProps) {
  const { scene } = useGLTF(url)
  const { camera, controls, size, invalidate } = useThree()

  const { root, faceMeshes } = useMemo(() => {
    const clone = scene.clone(true)
    const meshes: { faceIdx: number; mesh: THREE.Mesh; mat: THREE.MeshStandardMaterial }[] = []
    clone.traverse((o) => {
      const mesh = o as THREE.Mesh
      if (!mesh.isMesh) return
      if (!mesh.geometry.getAttribute('normal')) mesh.geometry.computeVertexNormals()
      const mat = new THREE.MeshStandardMaterial({
        color: COLOR_DEFAULT,
        metalness: 0.15,
        roughness: 0.5,
        side: THREE.DoubleSide,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      })
      mesh.material = mat
      const idx = extractFaceIndex(mesh)
      if (idx !== null) meshes.push({ faceIdx: idx, mesh, mat })

      const lines = new THREE.LineSegments(
        new THREE.EdgesGeometry(mesh.geometry, 28),
        new THREE.LineBasicMaterial({ color: '#1e293b' }),
      )
      lines.name = '__edges'
      lines.raycast = () => undefined
      mesh.add(lines)
    })
    return { root: clone, faceMeshes: meshes }
  }, [scene])

  useLayoutEffect(() => {
    root.rotation.set(Math.PI / 2, 0, 0)
    root.updateWorldMatrix(true, true)
  }, [root])

  useEffect(() => {
    for (const { faceIdx, mat } of faceMeshes) {
      let hex = COLOR_DEFAULT
      let emissive = '#000000'
      let emissiveIntensity = 0
      if (selectedFaces.has(faceIdx)) {
        hex = COLOR_SELECTED
        emissive = '#065f46'
        emissiveIntensity = 0.35
      } else if (candidateFaces.has(faceIdx)) {
        hex = COLOR_CANDIDATE
        emissive = '#78350f'
        emissiveIntensity = 0.25
      } else if (extraFaceColors[faceIdx]) {
        hex = extraFaceColors[faceIdx]
        emissive = hex
        emissiveIntensity = 0.25
      } else if (dfmHighlights[faceIdx]) {
        const cat = dfmHighlights[faceIdx]
        hex = DFM3D_CATEGORY_META[cat]?.colorHex ?? '#ef4444'
        emissive = hex
        emissiveIntensity = 0.22
      } else if (otherBoundFaces.has(faceIdx)) {
        hex = COLOR_OTHER_BOUND
      }
      if (hoveredFace === faceIdx) {
        emissive = hex
        emissiveIntensity = Math.max(emissiveIntensity, 0.35)
      }
      mat.color.set(hex)
      mat.emissive.set(emissive)
      mat.emissiveIntensity = emissiveIntensity
      mat.wireframe = wireframe
      mat.needsUpdate = true
    }
    root.traverse((o) => {
      if (o.name === '__edges') o.visible = edges && !wireframe
    })
    invalidate()
  }, [
    root,
    faceMeshes,
    selectedFaces,
    candidateFaces,
    otherBoundFaces,
    dfmHighlights,
    extraFaceColors,
    hoveredFace,
    wireframe,
    edges,
    invalidate,
  ])

  useEffect(() => {
    const cam = camera as THREE.PerspectiveCamera
    if (size.width < 2 || size.height < 2) return
    root.updateWorldMatrix(true, true)
    const box = new THREE.Box3().setFromObject(root)
    if (box.isEmpty()) return
    const center = box.getCenter(new THREE.Vector3())
    const radius = box.getSize(new THREE.Vector3()).length() / 2
    const vfov = THREE.MathUtils.degToRad(cam.fov)
    const hfov = 2 * Math.atan(Math.tan(vfov / 2) * (size.width / Math.max(size.height, 1)))
    const dist = (radius / Math.sin(Math.min(vfov, hfov) / 2)) * 1.1
    cam.position.copy(center).addScaledVector(new THREE.Vector3(0.95, -1.25, 0.85).normalize(), dist)
    cam.near = Math.max(dist / 200, 0.01)
    cam.far = dist * 200
    cam.lookAt(center)
    cam.updateProjectionMatrix()
    const orbit = controls as unknown as { target: THREE.Vector3; update: () => void } | null
    if (orbit) {
      orbit.target.copy(center)
      orbit.update()
    }
    invalidate()
  }, [root, camera, controls, size.width, size.height, fitTick, invalidate])

  return (
    <primitive
      object={root}
      onClick={(e: ThreeEvent<MouseEvent>) => {
        if (e.delta > 8) return
        e.stopPropagation()
        const hit = e.intersections.find((h) => (h.object as THREE.Mesh).isMesh)
        if (!hit) return
        const idx = extractFaceIndex(hit.object)
        if (idx !== null) onFaceClick(idx)
      }}
      onPointerMove={(e: ThreeEvent<PointerEvent>) => {
        e.stopPropagation()
        const hit = e.intersections.find((h) => (h.object as THREE.Mesh).isMesh)
        const idx = hit ? extractFaceIndex(hit.object) : null
        onFaceHover(idx)
      }}
      onPointerOut={() => onFaceHover(null)}
    />
  )
}

class ErrorBoundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}
