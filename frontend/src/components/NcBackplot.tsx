import { Grid, OrbitControls, useGLTF } from '@react-three/drei'
import { Canvas, useFrame } from '@react-three/fiber'
import { Component, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import * as THREE from 'three'
import { api, type Backplot, type BackplotVerifySummary } from '../api/client'
import { TOOL_KIND_NL, fmtDuration, opPhase, tncLineClass, toolColor } from '../lib/heidenhain'
import { VoxelCarver } from '../lib/voxelCarver'

// TNC-style 3-axis / 3+2 / 5-axis program run graphics: the posted Klartext program played over the part
// (and optional 3D vise/softjaws fixture + voxel verification markers) with switchable Spindle-tilt vs
// Trunnion-table kinematics so a machinist can inspect every tilted orientation directly in the browser.

THREE.Object3D.DEFAULT_UP.set(0, 0, 1)

const RAPID_MM_MIN = 10000
const SPEEDS = [1, 5, 25, 100, 400]
const Z_UP = new THREE.Vector3(0, 0, 1)

type KinematicsMode = 'tool' | 'trunnion'

interface PathData {
  positions: Float32Array // segment pairs (6 floats / seg)
  colors: Float32Array
  axes0: Float32Array // start unit tool-axis per segment (3 floats / seg)
  axes1: Float32Array // end unit tool-axis per segment (3 floats / seg)
  t0: Float64Array // start time (s) of each segment
  dur: Float64Array
  move: Int32Array // move index of each segment
  total: number // s
  moveFirstSeg: Int32Array
  bbox: THREE.Box3
}

function buildPath(bp: Backplot): PathData {
  let n = 0
  for (const m of bp.moves) n += Math.max(0, m.p.length - 1)
  const positions = new Float32Array(n * 6)
  const colors = new Float32Array(n * 6)
  const axes0 = new Float32Array(n * 3)
  const axes1 = new Float32Array(n * 3)
  const t0 = new Float64Array(n)
  const dur = new Float64Array(n)
  const move = new Int32Array(n)
  const moveFirstSeg = new Int32Array(bp.moves.length).fill(-1)
  const bbox = new THREE.Box3()
  const c = new THREE.Color()
  const v0 = new THREE.Vector3()
  const v1 = new THREE.Vector3()
  const va = new THREE.Vector3()
  const vb = new THREE.Vector3()
  let k = 0
  let t = 0
  bp.moves.forEach((m, mi) => {
    const feed = m.r ? RAPID_MM_MIN : Number(m.f) > 0 ? Number(m.f) : 800
    const v = feed / 60 // mm/s
    c.set(m.r ? '#f43f5e' : toolColor(m.t))
    const segCount = Math.max(0, m.p.length - 1)
    if (m.ax) v0.set(m.ax[0], m.ax[1], m.ax[2]).normalize()
    else v0.set(0, 0, 1)
    if (m.ax1) v1.set(m.ax1[0], m.ax1[1], m.ax1[2]).normalize()
    else v1.copy(v0)

    for (let i = 0; i < segCount; i++) {
      const a = m.p[i]
      const b = m.p[i + 1]
      positions.set([a[0], a[1], a[2], b[0], b[1], b[2]], k * 6)
      colors.set([c.r, c.g, c.b, c.r, c.g, c.b], k * 6)
      const u0 = segCount > 0 ? i / segCount : 0
      const u1 = segCount > 0 ? (i + 1) / segCount : 1
      va.copy(v0).lerp(v1, u0).normalize()
      vb.copy(v0).lerp(v1, u1).normalize()
      axes0.set([va.x, va.y, va.z], k * 3)
      axes1.set([vb.x, vb.y, vb.z], k * 3)

      const len = Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2])
      // Give pure rotary re-orientations a small visible duration so the tilt animates smoothly
      const rotDelta = va.angleTo(vb)
      const segDur = Math.max(len / v, rotDelta * 0.25, 1e-4)
      t0[k] = t
      dur[k] = segDur
      t += segDur
      move[k] = mi
      if (moveFirstSeg[mi] < 0) moveFirstSeg[mi] = k
      if (!m.r) {
        bbox.expandByPoint(new THREE.Vector3(a[0], a[1], a[2]))
      }
      k++
    }
  })
  return { positions, colors, axes0, axes1, t0, dur, move, total: t, moveFirstSeg, bbox }
}

function segAt(p: PathData, t: number): number {
  if (p.t0.length === 0) return 0
  let lo = 0
  let hi = p.t0.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (p.t0[mid] <= t) lo = mid
    else hi = mid - 1
  }
  return lo
}

interface Readout {
  seg: number
  x: number
  y: number
  z: number
  spa: number
  spb: number
  spc: number
  m5: boolean
  removedPct: number
}

export default function NcBackplot({ jobId, taskId, glbUrl, onClose }: {
  jobId: string
  taskId: string
  glbUrl?: string
  onClose: () => void
}) {
  const [bp, setBp] = useState<Backplot | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(25)
  const [showPart, setShowPart] = useState(true)
  const [showLiveStock, setShowLiveStock] = useState(true)
  const [showFixture, setShowFixture] = useState(true)
  const [showAll, setShowAll] = useState(true)
  const [showFindings, setShowFindings] = useState(true)
  const [kinematics, setKinematics] = useState<KinematicsMode>('tool')
  const [readout, setReadout] = useState<Readout>({ seg: 0, x: 0, y: 0, z: 0, spa: 0, spb: 0, spc: 0, m5: false, removedPct: 0 })
  const timeRef = useRef(0)
  const seekRef = useRef<number | null>(null)

  useEffect(() => {
    api.getCamBackplot(jobId, taskId).then((data) => {
      setBp(data)
      if (data.is_multiaxis) setKinematics('trunnion')
    }).catch((e: Error) => setErr(e.message))
  }, [jobId, taskId])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
      if (e.key === ' ') { e.preventDefault(); setPlaying((p) => !p) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const path = useMemo(() => (bp ? buildPath(bp) : null), [bp])
  const blockIndex = useMemo(() => {
    const m = new Map<number, number>()
    bp?.blocks.forEach((ln, i) => {
      const r = /^\s*(?:N(\d+)|(\d+))\b/i.exec(ln)
      const num = r ? Number(r[1] ?? r[2]) : i + 1
      if (!m.has(num)) m.set(num, i)
    })
    return m
  }, [bp])

  const seek = (t: number) => {
    if (!path) return
    seekRef.current = Math.min(Math.max(0, t), path.total)
  }
  const mv = bp && path ? bp.moves[path.move[readout.seg] ?? 0] : null
  const stepMove = (dir: 1 | -1) => {
    if (!bp || !path) return
    const cur = path.move[readout.seg] ?? 0
    let target = cur + dir
    while (target >= 0 && target < bp.moves.length && path.moveFirstSeg[target] < 0) target += dir
    if (target < 0 || target >= bp.moves.length) return
    setPlaying(false)
    seek(path.t0[path.moveFirstSeg[target]] + 1e-6)
  }
  const jumpOp = (oi: number) => {
    if (!bp || !path) return
    const mi = bp.moves.findIndex((m) => m.o === oi)
    if (mi >= 0 && path.moveFirstSeg[mi] >= 0) seek(path.t0[path.moveFirstSeg[mi]] + 1e-6)
  }

  const tool = mv ? bp!.tools[String(mv.t)] : undefined
  const ph = mv ? opPhase(bp!.ops[mv.o] ?? '') : null
  const curLine = mv ? blockIndex.get(mv.l) ?? -1 : -1
  const isMultiaxis = Boolean(bp?.is_multiaxis)
  const hasSim5 = Boolean(bp?.has_simultaneous_5ax)
  const findingCount = (bp?.verify?.gouges.length ?? 0) + (bp?.verify?.fixture_collisions.length ?? 0)

  return (
    <div data-theme="dark" className="fixed inset-0 z-50 flex flex-col bg-slate-950/95 text-slate-100 backdrop-blur-sm"
      role="dialog" aria-label="TNC-grafiek">
      {/* header */}
      <div className="flex flex-wrap items-center gap-3 border-b border-slate-800 px-4 py-2">
        <span className="rounded bg-sky-600 px-2 py-0.5 text-xs font-bold text-white">PROGRAMMA-AFLOOP</span>
        {isMultiaxis && (
          <span className={`rounded px-2 py-0.5 text-xs font-bold ${hasSim5 ? 'bg-violet-600 text-white' : 'bg-amber-600 text-white'}`}>
            {hasSim5 ? '5-ASSIG TCPM' : `3+2 GEÏNDEXEERD (${(bp?.planes?.length ?? 0) + 1} vlakken)`}
          </span>
        )}
        <span className="font-mono text-sm text-sky-200">{bp?.filename ?? '…'}</span>
        {path && <span className="text-xs text-slate-400">programmatijd ≈ <b className="dro text-slate-200">{fmtDuration(path.total)}</b>
          <span className="text-slate-500"> (zonder versnellingen)</span></span>}
        <button className="btn ml-auto px-3 py-1.5 text-sm" onClick={onClose} aria-label="Sluiten">✕ Sluiten <span className="text-slate-500">Esc</span></button>
      </div>

      {err && <div className="m-4 rounded border border-rose-700 bg-rose-950/50 p-3 text-sm text-rose-200">{err}</div>}
      {!bp && !err && <div className="m-auto text-slate-400">Programma inlezen…</div>}

      {bp && bp.unsupported.length > 0 && (
        <div className="mx-4 mt-2 rounded border border-amber-700/70 bg-amber-950/40 px-3 py-1.5 text-xs text-amber-200">
          Visuele simulatie actief · bevat controller-specifieke blokken ({bp.unsupported[0]}) — controleer machine-kinematica en aslimieten altijd op de besturing.
        </div>
      )}

      {bp && path && (
        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          {/* graphics */}
          <div className="relative min-h-[45vh] flex-1">
            <ErrorBoundary fallback={<div className="p-4 text-slate-400">3D-weergave niet beschikbaar</div>}>
              <Scene
                bp={bp}
                path={path}
                glbUrl={showPart ? glbUrl : undefined}
                showLiveStock={showLiveStock}
                fixtureGlbUrl={showFixture ? bp.fixture_glb_url ?? undefined : undefined}
                verify={showFindings ? bp.verify ?? undefined : undefined}
                showAll={showAll}
                kinematics={kinematics}
                playing={playing}
                speed={speed}
                timeRef={timeRef}
                seekRef={seekRef}
                onTick={setReadout}
                onEnd={() => setPlaying(false)}
              />
            </ErrorBoundary>
            <div className="pointer-events-auto absolute top-2 left-2 flex flex-wrap gap-1">
              <button className={`btn ${showLiveStock ? 'btn-primary' : ''}`} onClick={() => setShowLiveStock((v) => !v)}
                title="Live 3D materiaalafname op het ruwdeel tijdens afspelen">Ruwdeel (live)</button>
              <button className={`btn ${showPart ? 'btn-primary' : ''}`} onClick={() => setShowPart((v) => !v)}>Werkstuk</button>
              {bp.fixture_glb_url && (
                <button className={`btn ${showFixture ? 'btn-primary' : ''}`} onClick={() => setShowFixture((v) => !v)}>Klem</button>
              )}
              <button className={`btn ${showAll ? 'btn-primary' : ''}`} onClick={() => setShowAll((v) => !v)}>Hele baan</button>
              {findingCount > 0 && (
                <button className={`btn ${showFindings ? 'border-rose-500 bg-rose-600/80 text-white' : ''}`}
                  onClick={() => setShowFindings((v) => !v)}>
                  Fouten ({findingCount})
                </button>
              )}
              {isMultiaxis && (
                <div className="ml-1 flex overflow-hidden rounded border border-slate-700 bg-slate-900/90 text-xs">
                  <button
                    className={`px-2.5 py-1 transition ${kinematics === 'trunnion' ? 'bg-sky-600 font-semibold text-white' : 'text-slate-300 hover:bg-slate-800'}`}
                    onClick={() => setKinematics('trunnion')}
                    title="Werkstuk + klem kantelen op een virtuele wiegtafel; spil blijft verticaal"
                  >
                    Wiegtafel kantelt
                  </button>
                  <button
                    className={`px-2.5 py-1 transition ${kinematics === 'tool' ? 'bg-sky-600 font-semibold text-white' : 'text-slate-300 hover:bg-slate-800'}`}
                    onClick={() => setKinematics('tool')}
                    title="Werkstuk blijft vast; frees en houder kantelen mee langs de bewerkingsas"
                  >
                    Spil kantelt
                  </button>
                </div>
              )}
            </div>
            <div className="pointer-events-none absolute bottom-2 left-2 flex flex-wrap gap-3 rounded bg-slate-950/70 px-2 py-1 text-xs text-slate-300">
              <span><span className="mr-1 inline-block h-0.5 w-4 bg-rose-500 align-middle" />FMAX</span>
              {Object.keys(bp.tools).map((t) => (
                <span key={t}><span className="mr-1 inline-block h-0.5 w-4 align-middle" style={{ background: toolColor(Number(t)) }} />T{t}</span>
              ))}
              {findingCount > 0 && showFindings && (
                <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-rose-500 align-middle" />Insnijding / klembotsing</span>
              )}
              {showLiveStock && (
                <span className="font-mono text-sky-300">Verspaand: {readout.removedPct.toFixed(1)}%</span>
              )}
            </div>
          </div>

          {/* TNC panel */}
          <aside className="flex w-full shrink-0 flex-col border-t border-slate-800 bg-[#0a1424] lg:w-[440px] lg:border-t-0 lg:border-l">
            <div className="grid grid-cols-3 gap-px border-b border-slate-800 bg-slate-800 text-center">
              {(['X', 'Y', 'Z'] as const).map((a) => (
                <div key={a} className="bg-[#0a1424] px-2 py-2">
                  <div className="text-xs font-semibold text-slate-500">{a} · IST</div>
                  <div className="dro text-xl text-emerald-300">
                    {(a === 'X' ? readout.x : a === 'Y' ? readout.y : readout.z) >= 0 ? '+' : '−'}
                    {Math.abs(a === 'X' ? readout.x : a === 'Y' ? readout.y : readout.z).toFixed(3)}
                  </div>
                </div>
              ))}
            </div>
            {isMultiaxis && (
              <div className="grid grid-cols-3 gap-px border-b border-slate-800 bg-slate-800 text-center">
                {([
                  [readout.m5 ? 'A' : 'SPA', readout.spa],
                  [readout.m5 ? 'B' : 'SPB', readout.spb],
                  [readout.m5 ? 'C' : 'SPC', readout.spc],
                ] as const).map(([label, val]) => (
                  <div key={label} className="bg-[#0a1424] px-2 py-1.5">
                    <div className="text-[11px] font-semibold text-slate-500">{label}</div>
                    <div className={`dro text-base ${Math.abs(val) > 0.01 ? 'text-amber-300' : 'text-slate-400'}`}>
                      {val >= 0 ? '+' : '−'}{Math.abs(val).toFixed(1)}°
                    </div>
                  </div>
                ))}
              </div>
            )}
            <div className="grid grid-cols-3 gap-px border-b border-slate-800 bg-slate-800 text-center text-sm">
              <div className="bg-[#0a1424] px-2 py-1.5">
                <div className="text-xs font-semibold text-slate-500">T</div>
                <div className="dro flex items-center justify-center gap-1.5 text-amber-300">
                  <span className="h-2.5 w-2.5 rounded-full" style={{ background: toolColor(mv?.t) }} />
                  {mv ? `T${mv.t}` : '–'} {tool && <span className="text-slate-400">Ø{tool.d}</span>}
                </div>
              </div>
              <div className="bg-[#0a1424] px-2 py-1.5">
                <div className="text-xs font-semibold text-slate-500">S</div>
                <div className="dro text-slate-100">{mv?.s ? mv.s : '–'}</div>
              </div>
              <div className="bg-[#0a1424] px-2 py-1.5">
                <div className="text-xs font-semibold text-slate-500">F</div>
                <div className={`dro ${mv?.r ? 'text-rose-300' : 'text-slate-100'}`}>{mv?.r ? 'FMAX' : mv?.f || '–'}</div>
              </div>
            </div>
            <div className="border-b border-slate-800 px-3 py-2">
              <div className="text-base text-slate-100"><span className="mr-1">{ph?.icon}</span><b>{ph?.phase}</b>
                {ph?.detail && <span className="text-slate-400"> · {ph.detail}</span>}</div>
              <div className="text-xs text-slate-400">
                {tool ? `${TOOL_KIND_NL[tool.kind] ?? tool.kind} Ø${tool.d}` : ''}{ph?.cycle ? ` · ${ph.cycle}` : ''}
              </div>
            </div>
            <BlockList blocks={bp.blocks} current={curLine} />
          </aside>
        </div>
      )}

      {/* transport */}
      {bp && path && (
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 px-4 py-2">
          <button className="btn px-3 py-2 text-base" onClick={() => { seek(0); setPlaying(false) }} title="Naar begin">⏮</button>
          <button className="btn px-3 py-2 text-base" onClick={() => stepMove(-1)} title="Vorig blok">◀</button>
          <button className="btn btn-primary min-w-24 px-4 py-2 text-base" onClick={() => setPlaying((p) => !p)}
            title="Spatiebalk">{playing ? '❚❚ Pauze' : '▶ Start'}</button>
          <button className="btn px-3 py-2 text-base" onClick={() => stepMove(1)} title="Volgend blok (enkelblok)">▶|</button>
          <div className="flex items-center gap-1" role="group" aria-label="Snelheid">
            {SPEEDS.map((s) => (
              <button key={s} className={`btn px-2 py-1.5 ${speed === s ? 'btn-primary' : ''}`} onClick={() => setSpeed(s)}>{s}×</button>
            ))}
          </div>
          <select className="sel-input py-1.5 text-sm" value={mv?.o ?? 0} onChange={(e) => jumpOp(Number(e.target.value))}
            aria-label="Spring naar bewerking">
            {bp.ops.map((o, i) => {
              const p = opPhase(o)
              return <option key={o} value={i}>{p.phase}{p.detail ? ` · ${p.detail}` : ''}</option>
            })}
          </select>
          <input type="range" className="min-w-40 flex-1 accent-sky-500" min={0} max={Math.max(path.total, 1e-3)} step={Math.max(path.total, 1e-3) / 2000}
            value={path.t0[readout.seg] ?? 0} onChange={(e) => seek(Number(e.target.value))} aria-label="Positie in het programma" />
          <span className="dro text-xs text-slate-400">{fmtDuration(path.t0[readout.seg] ?? 0)} / {fmtDuration(path.total)}</span>
        </div>
      )}
    </div>
  )
}

function BlockList({ blocks, current }: { blocks: string[]; current: number }) {
  // TNC-like: a window of blocks around the current one, the current block highlighted
  const from = Math.max(0, current - 12)
  const lines = blocks.slice(from, from + 60)
  return (
    <div className="min-h-0 flex-1 overflow-hidden px-1 py-1 font-mono text-xs leading-[1.45]">
      {lines.map((ln, i) => {
        const idx = from + i
        const cur = idx === current
        return (
          <div key={idx} className={`truncate rounded px-2 ${cur ? 'bg-sky-600/40 ring-1 ring-sky-400' : ''} ${tncLineClass(ln)}`}>
            {ln}
          </div>
        )
      })}
    </div>
  )
}

function Scene({ bp, path, glbUrl, showLiveStock, fixtureGlbUrl, verify, showAll, kinematics, playing, speed, timeRef, seekRef, onTick, onEnd }: {
  bp: Backplot
  path: PathData
  glbUrl?: string
  showLiveStock: boolean
  fixtureGlbUrl?: string
  verify?: BackplotVerifySummary
  showAll: boolean
  kinematics: KinematicsMode
  playing: boolean
  speed: number
  timeRef: React.MutableRefObject<number>
  seekRef: React.MutableRefObject<number | null>
  onTick: (r: Readout) => void
  onEnd: () => void
}) {
  const box = useMemo(() => {
    const b = new THREE.Box3()
    if (bp.stock.min && bp.stock.max) {
      b.expandByPoint(new THREE.Vector3(...bp.stock.min))
      b.expandByPoint(new THREE.Vector3(...bp.stock.max))
    } else if (!path.bbox.isEmpty()) {
      b.copy(path.bbox)
    } else {
      b.set(new THREE.Vector3(-25, -25, -25), new THREE.Vector3(25, 25, 0))
    }
    return b
  }, [bp, path])
  const size = box.getSize(new THREE.Vector3())
  const center = box.getCenter(new THREE.Vector3())
  const span = Math.max(size.x, size.y, size.z, 20)

  return (
    <Canvas dpr={[1, 2]} camera={{ position: [center.x + span * 1.25, center.y - span * 1.65, center.z + span * 1.3], fov: 35,
      near: 0.1, far: span * 200 }} className="!absolute inset-0">
      <color attach="background" args={['#05101e']} />
      <ambientLight intensity={0.55} />
      <directionalLight position={[span, -span * 2, span * 3]} intensity={1.4} />
      <directionalLight position={[-span * 1.5, span, span]} intensity={0.45} />
      <OrbitControls makeDefault target={[center.x, center.y, center.z]} enableDamping dampingFactor={0.12} />
      <Grid position={[center.x, center.y, box.min.z - (kinematics === 'trunnion' ? span * 0.65 : 0.01)]} rotation={[Math.PI / 2, 0, 0]} args={[span * 4, span * 4]}
        cellSize={5} sectionSize={25} cellColor="#13233a" sectionColor="#1d3557" fadeDistance={span * 6} infiniteGrid />
      <SimulationRig
        bp={bp}
        path={path}
        box={box}
        center={center}
        span={span}
        glbUrl={glbUrl}
        showLiveStock={showLiveStock}
        fixtureGlbUrl={fixtureGlbUrl}
        verify={verify}
        showAll={showAll}
        kinematics={kinematics}
        playing={playing}
        speed={speed}
        timeRef={timeRef}
        seekRef={seekRef}
        onTick={onTick}
        onEnd={onEnd}
      />
    </Canvas>
  )
}

function StockBox({ box }: { box: THREE.Box3 }) {
  const geo = useMemo(() => {
    const s = box.getSize(new THREE.Vector3())
    return new THREE.EdgesGeometry(new THREE.BoxGeometry(s.x, s.y, s.z))
  }, [box])
  const c = box.getCenter(new THREE.Vector3())
  return (
    <lineSegments geometry={geo} position={[c.x, c.y, c.z]}>
      <lineBasicMaterial color="#3b5b86" transparent opacity={0.7} />
    </lineSegments>
  )
}

function Part({ url, subtle }: { url: string; subtle?: boolean }) {
  const { scene } = useGLTF(url)
  const root = useMemo(() => {
    const clone = scene.clone(true)
    clone.traverse((o) => {
      const mesh = o as THREE.Mesh
      if (!mesh.isMesh) return
      mesh.material = new THREE.MeshStandardMaterial({ color: '#9fb3c8', transparent: true, opacity: subtle ? 0.24 : 0.36, depthWrite: false,
        metalness: 0.2, roughness: 0.6, side: THREE.DoubleSide })
      mesh.renderOrder = 2
    })
    clone.rotation.set(Math.PI / 2, 0, 0) // glTF Y-up -> CAD / NC Z-up frame
    return clone
  }, [scene, subtle])
  return <primitive object={root} />
}

function FixtureModel({ url }: { url: string }) {
  const { scene } = useGLTF(url)
  const root = useMemo(() => {
    const clone = scene.clone(true)
    clone.traverse((o) => {
      const mesh = o as THREE.Mesh
      if (!mesh.isMesh) return
      mesh.material = new THREE.MeshStandardMaterial({ color: '#78716c', transparent: true, opacity: 0.55,
        metalness: 0.55, roughness: 0.45, side: THREE.DoubleSide })
    })
    clone.rotation.set(Math.PI / 2, 0, 0) // glTF Y-up -> CAD / NC Z-up frame
    return clone
  }, [scene])
  return <primitive object={root} />
}

function VerifyMarkers({ verify, fallbackZ }: { verify: BackplotVerifySummary; fallbackZ: number }) {
  return (
    <group>
      {verify.gouges.map((g, idx) => (
        <mesh key={`g-${idx}`} position={[g.x, g.y, g.z ?? fallbackZ]}>
          <sphereGeometry args={[Math.max(1.2, Math.min(3.5, g.max_mm * 1.4)), 16, 16]} />
          <meshStandardMaterial color="#ef4444" emissive="#dc2626" emissiveIntensity={0.7} transparent opacity={0.85} />
        </mesh>
      ))}
      {verify.fixture_collisions.map((c, idx) => (
        <mesh key={`f-${idx}`} position={[c.x, c.y, c.z ?? fallbackZ]}>
          <octahedronGeometry args={[Math.max(1.8, Math.min(4.0, c.max_mm * 1.5)), 0]} />
          <meshStandardMaterial color="#f59e0b" emissive="#d97706" emissiveIntensity={0.8} transparent opacity={0.9} />
        </mesh>
      ))}
    </group>
  )
}

function SimulationRig({
  bp, path, box, center, span, glbUrl, showLiveStock, fixtureGlbUrl, verify, showAll, kinematics, playing, speed, timeRef, seekRef, onTick, onEnd,
}: {
  bp: Backplot
  path: PathData
  box: THREE.Box3
  center: THREE.Vector3
  span: number
  glbUrl?: string
  showLiveStock: boolean
  fixtureGlbUrl?: string
  verify?: BackplotVerifySummary
  showAll: boolean
  kinematics: KinematicsMode
  playing: boolean
  speed: number
  timeRef: React.MutableRefObject<number>
  seekRef: React.MutableRefObject<number | null>
  onTick: (r: Readout) => void
  onEnd: () => void
}) {
  const [allGeo, doneGeo] = useMemo(() => {
    const pos = new THREE.BufferAttribute(path.positions, 3)
    const col = new THREE.BufferAttribute(path.colors, 3)
    const a = new THREE.BufferGeometry()
    a.setAttribute('position', pos)
    a.setAttribute('color', col)
    const d = new THREE.BufferGeometry()
    d.setAttribute('position', pos)
    d.setAttribute('color', col)
    d.setDrawRange(0, 0)
    return [a, d]
  }, [path])

  const carver = useMemo(() => new VoxelCarver(box), [box])
  const stockMeshRef = useRef<THREE.Mesh>(null)
  const lastMeshRebuild = useRef(0)

  // Initialize initial raw billet mesh and dispose GPU geometry on unmount/box change
  useEffect(() => {
    const mesh = stockMeshRef.current
    if (!mesh) return
    const prev = mesh.geometry
    mesh.geometry = carver.buildGeometry()
    prev?.dispose()
    return () => {
      mesh.geometry?.dispose()
    }
  }, [carver])

  const tableRef = useRef<THREE.Group>(null)
  const toolRef = useRef<THREE.Group>(null)
  const lastTick = useRef(0)
  const lastTool = useRef(-1)
  const smoothQ = useRef(new THREE.Quaternion())
  const tmpAxis = useMemo(() => new THREE.Vector3(0, 0, 1), [])
  const tmpQ = useMemo(() => new THREE.Quaternion(), [])
  const tmpInvQ = useMemo(() => new THREE.Quaternion(), [])
  const tmpPt = useMemo(() => new THREE.Vector3(), [])
  const [toolNo, setToolNo] = useState(bp.moves[0]?.t ?? 0)

  useFrame((_, delta) => {
    if (path.t0.length === 0) return
    let didSeek = false
    if (seekRef.current !== null) {
      timeRef.current = seekRef.current
      seekRef.current = null
      didSeek = true
    } else if (playing) {
      timeRef.current = Math.min(path.total, timeRef.current + delta * speed)
      if (timeRef.current >= path.total) onEnd()
    }
    const t = timeRef.current
    const k = segAt(path, t)
    const f = Math.min(1, Math.max(0, (t - path.t0[k]) / path.dur[k]))
    const o = k * 6
    const x = path.positions[o] + (path.positions[o + 3] - path.positions[o]) * f
    const y = path.positions[o + 1] + (path.positions[o + 4] - path.positions[o + 1]) * f
    const z = path.positions[o + 2] + (path.positions[o + 5] - path.positions[o + 2]) * f

    const ao = k * 3
    tmpAxis.set(
      path.axes0[ao] + (path.axes1[ao] - path.axes0[ao]) * f,
      path.axes0[ao + 1] + (path.axes1[ao + 1] - path.axes0[ao + 1]) * f,
      path.axes0[ao + 2] + (path.axes1[ao + 2] - path.axes0[ao + 2]) * f,
    )
    if (tmpAxis.lengthSq() < 1e-8) tmpAxis.set(0, 0, 1)
    else tmpAxis.normalize()

    // Handle antipodal -Z tool axis cleanly (180° flip around X)
    if (tmpAxis.z < -0.9999) {
      tmpQ.setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI)
    } else {
      tmpQ.setFromUnitVectors(Z_UP, tmpAxis)
    }

    // Damped slerp keeps 3+2 PLANE SPATIAL index transitions visually smooth without lagging during playback
    const alpha = Math.min(1, delta * 14)
    smoothQ.current.slerp(tmpQ, alpha)

    if (kinematics === 'trunnion') {
      // Trunnion table tilts the workpiece + fixture by inverse tool rotation; spindle remains vertical (+Z)
      tmpInvQ.copy(smoothQ.current).invert()
      if (tableRef.current) {
        tableRef.current.quaternion.copy(tmpInvQ)
      }
      if (toolRef.current) {
        tmpPt.set(x - center.x, y - center.y, z - center.z).applyQuaternion(tmpInvQ).add(center)
        toolRef.current.position.copy(tmpPt)
        toolRef.current.quaternion.identity()
      }
    } else {
      // Tool-tilt mode: workpiece fixed, cutter + holder tilts along the exact tool vector
      if (tableRef.current) {
        tableRef.current.quaternion.identity()
      }
      if (toolRef.current) {
        toolRef.current.position.set(x, y, z)
        toolRef.current.quaternion.copy(smoothQ.current)
      }
    }

    doneGeo.setDrawRange(0, (k + (t > 0 ? 1 : 0)) * 2)

    const now = performance.now()
    if (showLiveStock && stockMeshRef.current) {
      const dirty = carver.syncTo(k, f, path, bp)
      if (dirty && (didSeek || !playing || now - lastMeshRebuild.current > 75)) {
        const prevGeo = stockMeshRef.current.geometry
        stockMeshRef.current.geometry = carver.buildGeometry()
        prevGeo?.dispose()
        lastMeshRebuild.current = now
      }
    }

    const curMv = bp.moves[path.move[k]]
    const mvT = curMv?.t ?? 0
    if (mvT !== lastTool.current) {
      lastTool.current = mvT
      setToolNo(mvT)
    }
    if (now - lastTick.current > 80 || didSeek) {
      lastTick.current = now
      const pl = curMv?.pl ?? [0, 0, 0]
      onTick({
        seg: k,
        x,
        y,
        z,
        spa: pl[0],
        spb: pl[1],
        spc: pl[2],
        m5: Boolean(curMv?.m5),
        removedPct: carver.removedPct,
      })
    }
  })

  const tool = bp.tools[String(toolNo)]
  return (
    <>
      {/* Rotary/tilt table pivoted around workpiece center */}
      <group position={[center.x, center.y, center.z]}>
        <group ref={tableRef}>
          <group position={[-center.x, -center.y, -center.z]}>
            <StockBox box={box} />
            <mesh ref={stockMeshRef} visible={showLiveStock}>
              <meshStandardMaterial vertexColors metalness={0.35} roughness={0.5} />
            </mesh>
            {glbUrl && <Suspense fallback={null}><Part url={glbUrl} subtle={showLiveStock} /></Suspense>}
            {fixtureGlbUrl && <Suspense fallback={null}><FixtureModel url={fixtureGlbUrl} /></Suspense>}
            {verify && <VerifyMarkers verify={verify} fallbackZ={box.max.z} />}
            {showAll && (
              <lineSegments geometry={allGeo}>
                <lineBasicMaterial vertexColors transparent opacity={0.18} />
              </lineSegments>
            )}
            <lineSegments geometry={doneGeo}>
              <lineBasicMaterial vertexColors />
            </lineSegments>
            {kinematics === 'trunnion' && (
              <mesh position={[center.x, center.y, box.min.z - 8]} rotation={[Math.PI / 2, 0, 0]}>
                <cylinderGeometry args={[span * 0.62, span * 0.65, 6, 48]} />
                <meshStandardMaterial color="#1e293b" metalness={0.7} roughness={0.4} transparent opacity={0.55} />
              </mesh>
            )}
          </group>
        </group>
      </group>

      {/* Cutter + holder */}
      <group ref={toolRef}>
        <ToolMesh d={tool?.d ?? 6} kind={tool?.kind ?? 'flat end mill'} taper={tool?.taper_deg ?? 0} color={toolColor(toolNo)} />
      </group>
    </>
  )
}

/** Cutter (tip at the group origin, axis +Z) + holder, roughly to scale. */
function ToolMesh({ d, kind, taper, color }: { d: number; kind: string; taper: number; color: string }) {
  const r = d / 2
  const isBall = kind.includes('ball')
  const pointed = !isBall && /drill|spot|chamfer|center/.test(kind)
  const half = ((kind.includes('chamfer') ? taper || 45 : (taper || 118) / 2) * Math.PI) / 180
  const tip = isBall ? r : pointed ? Math.min(r / Math.tan(half), d * 1.5) : 0
  const flute = Math.max(d * 2.5, 12)
  const holderR = Math.max(r * 1.7, 9)
  return (
    <group>
      {isBall && (
        <mesh position={[0, 0, r]}>
          <sphereGeometry args={[r, 24, 16]} />
          <meshStandardMaterial color={color} metalness={0.6} roughness={0.28} emissive={color} emissiveIntensity={0.15} />
        </mesh>
      )}
      {pointed && (
        <mesh position={[0, 0, tip / 2]} rotation={[-Math.PI / 2, 0, 0]}>
          <coneGeometry args={[r, tip, 24]} />
          <meshStandardMaterial color={color} metalness={0.6} roughness={0.3} />
        </mesh>
      )}
      <mesh position={[0, 0, tip + flute / 2]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[r, r, flute, 24]} />
        <meshStandardMaterial color={color} metalness={0.6} roughness={0.3} emissive={color} emissiveIntensity={0.15} />
      </mesh>
      <mesh position={[0, 0, tip + flute + 14]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[holderR, holderR * 1.15, 28, 32]} />
        <meshStandardMaterial color="#64748b" metalness={0.7} roughness={0.35} transparent opacity={0.85} />
      </mesh>
    </group>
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
