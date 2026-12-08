import { useMemo, useState } from 'react'
import type { PartSpecV3, ProfileValidationResult, ProfileVertex } from '../api/client'

interface Props {
  spec: PartSpecV3
  validation?: ProfileValidationResult | null
  chuckGripMm?: number
  faceAllowanceMm?: number
}

interface HoveredVertex {
  side: 'OD' | 'ID'
  index: number
  v: ProfileVertex
}

/** v4.5 Agent 32: Live synchronized 2D (R, Z) half-section SVG (spindle, chuck, raw stock) + 2D (X, Y) front view. */
export default function RevolveProfilePreview({
  spec,
  validation,
  chuckGripMm = 25,
  faceAllowanceMm = 1,
}: Props) {
  const [hovered, setHovered] = useState<HoveredVertex | null>(null)
  const profile = spec.revolve_profile

  const geom = useMemo(() => {
    if (!profile || profile.od_vertices.length < 2) return null
    const od = profile.od_vertices
    const id = profile.id_vertices ?? []
    const zMax = Math.max(...od.map((v) => v.z_mm))
    const zMin = Math.min(...od.map((v) => v.z_mm))
    const maxR = Math.max(...od.map((v) => v.r_mm), 5)
    const rawR = validation?.recommended_raw_od_mm ? validation.recommended_raw_od_mm / 2 : maxR + 2
    const rawIdR = validation?.recommended_raw_id_mm ? validation.recommended_raw_id_mm / 2 : 0
    const len = Math.max(zMax - zMin, 5)
    const chuckLeftZ = zMin - chuckGripMm
    const rawRightZ = zMax + faceAllowanceMm

    // Closed upper half-section polygon points [(r, z), ...]
    const upperPts: [number, number][] =
      validation?.closed_rz_loop && validation.closed_rz_loop.length >= 3
        ? validation.closed_rz_loop
        : [
            ...od.map((v): [number, number] => [v.r_mm, v.z_mm]),
            ...(id.length >= 2
              ? [...id].reverse().map((v): [number, number] => [v.r_mm, v.z_mm])
              : ([
                  [0, od[od.length - 1].z_mm],
                  [0, od[0].z_mm],
                ] as [number, number][])),
          ]

    return { od, id, zMax, zMin, maxR, rawR, rawIdR, len, chuckLeftZ, rawRightZ, upperPts }
  }, [profile, validation, chuckGripMm, faceAllowanceMm])

  if (!geom) {
    return (
      <section className="panel flex h-full items-center justify-center p-6 text-sm text-slate-500">
        Geen geldig RevolveProfile (R, Z) om weer te geven.
      </section>
    )
  }

  // Left SVG coordinate transform: Z horizontal (chuck left -> Z0 right), R vertical (+R up, -R mirrored down)
  const W = 540
  const H = 290
  const padX = 44
  const padY = 30
  const zSpan = Math.max(geom.rawRightZ - geom.chuckLeftZ, 10)
  const rSpan = Math.max(geom.rawR * 2.35, 10)
  const scale = Math.min((W - 2 * padX) / zSpan, (H - 2 * padY) / rSpan)
  const zMid = (geom.chuckLeftZ + geom.rawRightZ) / 2
  const sx = (z: number) => W / 2 + (z - zMid) * scale
  const sy = (r: number) => H / 2 - r * scale

  const upperPoly = geom.upperPts.map(([r, z]) => `${sx(z).toFixed(1)},${sy(r).toFixed(1)}`).join(' ')
  const lowerPoly = geom.upperPts.map(([r, z]) => `${sx(z).toFixed(1)},${sy(-r).toFixed(1)}`).join(' ')

  // Front view (X, Y) SVG transform
  const FW = 260
  const FH = 290
  const fScale = Math.min((FW - 48) / (geom.maxR * 2.2), (FH - 56) / (geom.maxR * 2.2))
  const fcx = FW / 2
  const fcy = FH / 2

  const minIdR = geom.id.length ? Math.min(...geom.id.map((v) => v.r_mm)) : 0
  const idHasFit = geom.id.some((v) => !!v.iso_fit)

  return (
    <section className="panel overflow-hidden">
      <div className="panel-title">
        <span>2D Rotatiedoorsnede (R, Z) &amp; Vooraanzicht (Steekcirkel)</span>
        <div className="flex flex-wrap items-center gap-2 font-mono text-xs font-normal normal-case text-slate-400">
          <span>CAD = Radius (R)</span>
          <span>·</span>
          <span className="text-sky-300">NC = Diameter (X = 2·R)</span>
          <span>·</span>
          <span className="text-emerald-300">Z0.0 = Kopvlak</span>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 p-3 lg:grid-cols-3">
        {/* Left: (R, Z) Half-Section + Mirrored Silhouette + Chuck + Raw Stock */}
        <div className="lg:col-span-2 rounded-md border border-slate-800 bg-slate-950 p-2">
          <svg viewBox={`0 0 ${W} ${H}`} className="h-[270px] w-full select-none">
            <defs>
              <pattern id="tm-hatch" width="7" height="7" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">
                <line x1="0" y1="0" x2="0" y2="7" stroke="var(--color-sky-400)" strokeWidth="1.1" strokeOpacity="0.35" />
              </pattern>
              <pattern id="tm-flat-hatch" width="6" height="6" patternTransform="rotate(-45 0 0)" patternUnits="userSpaceOnUse">
                <line x1="0" y1="0" x2="0" y2="6" stroke="var(--color-purple-400)" strokeWidth="1.2" strokeOpacity="0.55" />
              </pattern>
            </defs>

            {/* Chuck jaws (left side) */}
            <g opacity={0.85}>
              <rect
                x={sx(geom.chuckLeftZ) - 10}
                y={sy(geom.rawR + 8)}
                width={sx(geom.zMin) - sx(geom.chuckLeftZ) + 10}
                height={Math.max(10, sy(geom.rawR) - sy(geom.rawR + 8))}
                fill="var(--color-slate-700)"
                stroke="var(--color-slate-500)"
                strokeWidth={1}
              />
              <rect
                x={sx(geom.chuckLeftZ) - 10}
                y={sy(-geom.rawR)}
                width={sx(geom.zMin) - sx(geom.chuckLeftZ) + 10}
                height={Math.max(10, sy(-geom.rawR - 8) - sy(-geom.rawR))}
                fill="var(--color-slate-700)"
                stroke="var(--color-slate-500)"
                strokeWidth={1}
              />
              <text
                x={sx(geom.chuckLeftZ) + 4}
                y={sy(geom.rawR + 10)}
                fill="var(--color-slate-400)"
                fontSize={9}
                fontFamily="monospace"
              >
                KLAUWPLAAT ({chuckGripMm} mm)
              </text>
            </g>

            {/* Raw bar/tube stock envelope (dashed amber) */}
            <rect
              x={sx(geom.chuckLeftZ)}
              y={sy(geom.rawR)}
              width={Math.max(2, sx(geom.rawRightZ) - sx(geom.chuckLeftZ))}
              height={Math.max(2, sy(-geom.rawR) - sy(geom.rawR))}
              fill="none"
              stroke="var(--color-amber-500)"
              strokeWidth={1.1}
              strokeDasharray="5 4"
              opacity={0.75}
            />
            {geom.rawIdR > 0.1 && (
              <rect
                x={sx(geom.chuckLeftZ)}
                y={sy(geom.rawIdR)}
                width={Math.max(2, sx(geom.rawRightZ) - sx(geom.chuckLeftZ))}
                height={Math.max(2, sy(-geom.rawIdR) - sy(geom.rawIdR))}
                fill="none"
                stroke="var(--color-amber-500)"
                strokeWidth={0.9}
                strokeDasharray="3 4"
                opacity={0.55}
              />
            )}

            {/* Lower mirrored silhouette (context) */}
            <polygon points={lowerPoly} fill="var(--color-slate-900)" stroke="var(--color-slate-600)" strokeWidth={1.2} />

            {/* Upper half-section (CAD R >= 0) with engineering cross-hatch */}
            <polygon points={upperPoly} fill="url(#tm-hatch)" stroke="var(--color-sky-400)" strokeWidth={1.8} />

            {/* Wrench flats overlay */}
            {spec.wrench_flats.map((wf) => {
              const swR = wf.across_flats_mm / 2
              const x0 = sx(Math.min(wf.z_start_mm, wf.z_end_mm))
              const x1 = sx(Math.max(wf.z_start_mm, wf.z_end_mm))
              return (
                <g key={wf.id}>
                  <rect
                    x={x0}
                    y={sy(swR)}
                    width={Math.max(2, x1 - x0)}
                    height={Math.max(2, sy(-swR) - sy(swR))}
                    fill="url(#tm-flat-hatch)"
                    stroke="var(--color-purple-400)"
                    strokeWidth={1}
                    strokeDasharray="3 2"
                  />
                  <text x={(x0 + x1) / 2} y={sy(-swR) + 12} textAnchor="middle" fill="var(--color-purple-300)" fontSize={9} fontFamily="monospace">
                    SW{wf.across_flats_mm}
                  </text>
                </g>
              )
            })}

            {/* Turn threads (blue) */}
            {spec.turn_threads.map((thr) => {
              const trR = thr.nominal_diameter_mm / 2
              const x0 = sx(Math.min(thr.z_start_mm, thr.z_end_mm))
              const x1 = sx(Math.max(thr.z_start_mm, thr.z_end_mm))
              return (
                <g key={thr.id}>
                  <line x1={x0} y1={sy(trR)} x2={x1} y2={sy(trR)} stroke="var(--color-sky-500)" strokeWidth={3.5} />
                  <line
                    x1={x0}
                    y1={sy(trR - 0.6134 * thr.pitch_mm)}
                    x2={x1}
                    y2={sy(trR - 0.6134 * thr.pitch_mm)}
                    stroke="var(--color-sky-600)"
                    strokeWidth={1}
                    strokeDasharray="2 2"
                  />
                  <text x={(x0 + x1) / 2} y={sy(trR) - 6} textAnchor="middle" fill="var(--color-sky-300)" fontSize={9.5} fontFamily="monospace">
                    {thr.thread_spec}
                  </text>
                </g>
              )
            })}

            {/* Turn grooves (amber) */}
            {spec.turn_grooves.map((grv) => {
              if (grv.location !== 'od') return null
              const nearest = geom.od.reduce((a, b) => (Math.abs(b.z_mm - grv.z_start_mm) < Math.abs(a.z_mm - grv.z_start_mm) ? b : a))
              const rTop = nearest.r_mm
              const rBot = Math.max(0.5, rTop - grv.depth_mm)
              const x0 = sx(grv.z_start_mm - grv.width_mm)
              const x1 = sx(grv.z_start_mm)
              return (
                <rect
                  key={grv.id}
                  x={x0}
                  y={sy(rTop)}
                  width={Math.max(2, x1 - x0)}
                  height={Math.max(2, sy(rBot) - sy(rTop))}
                  fill="var(--color-slate-950)"
                  stroke="var(--color-amber-500)"
                  strokeWidth={1.6}
                />
              )
            })}

            {/* Highlighted ISO fit segments (red) */}
            {(['OD', 'ID'] as const).map((side) => {
              const chain = side === 'OD' ? geom.od : geom.id
              return chain.map((v, idx) => {
                if (!v.iso_fit) return null
                const prev = idx > 0 ? chain[idx - 1] : chain[idx + 1]
                if (!prev) return null
                const x0 = sx(prev.z_mm)
                const y0 = sy(prev.r_mm)
                const x1 = sx(v.z_mm)
                const y1 = sy(v.r_mm)
                return (
                  <g key={`${side}-fit-${idx}`}>
                    <line x1={x0} y1={y0} x2={x1} y2={y1} stroke="var(--color-rose-500)" strokeWidth={3.5} />
                    <text
                      x={(x0 + x1) / 2}
                      y={side === 'OD' ? Math.min(y0, y1) - 7 : Math.max(y0, y1) + 12}
                      textAnchor="middle"
                      fill="var(--color-rose-300)"
                      fontSize={10}
                      fontWeight="bold"
                      fontFamily="monospace"
                    >
                      Ø{(2 * v.r_mm).toFixed(1)} {v.iso_fit}
                    </text>
                  </g>
                )
              })
            })}

            {/* Z0.0 front finished face datum line */}
            <line x1={sx(geom.zMax)} y1={14} x2={sx(geom.zMax)} y2={H - 14} stroke="var(--color-emerald-500)" strokeWidth={1.1} strokeDasharray="3 3" />
            <text x={sx(geom.zMax) + 4} y={24} fill="var(--color-emerald-400)" fontSize={9.5} fontFamily="monospace">
              Z0.0
            </text>

            {/* Spindle Centerline (Axis Z) */}
            <line x1={12} y1={sy(0)} x2={W - 12} y2={sy(0)} stroke="var(--color-slate-400)" strokeWidth={1} strokeDasharray="10 4 2 4" />
            <text x={W - 36} y={sy(0) - 4} fill="var(--color-slate-400)" fontSize={9} fontFamily="monospace">
              Z-AS
            </text>

            {/* Interactive profile vertices */}
            {geom.od.map((v, i) => (
              <circle
                key={`od-${i}`}
                cx={sx(v.z_mm)}
                cy={sy(v.r_mm)}
                r={hovered?.side === 'OD' && hovered.index === i ? 5.5 : 3.5}
                fill={v.iso_fit ? 'var(--color-rose-500)' : 'var(--color-sky-400)'}
                stroke="var(--color-slate-950)"
                strokeWidth={1.2}
                className="cursor-pointer"
                onMouseEnter={() => setHovered({ side: 'OD', index: i, v })}
                onMouseLeave={() => setHovered(null)}
              />
            ))}
            {geom.id.map((v, i) => (
              <circle
                key={`id-${i}`}
                cx={sx(v.z_mm)}
                cy={sy(v.r_mm)}
                r={hovered?.side === 'ID' && hovered.index === i ? 5.5 : 3.5}
                fill={v.iso_fit ? 'var(--color-rose-500)' : 'var(--color-cyan-400)'}
                stroke="var(--color-slate-950)"
                strokeWidth={1.2}
                className="cursor-pointer"
                onMouseEnter={() => setHovered({ side: 'ID', index: i, v })}
                onMouseLeave={() => setHovered(null)}
              />
            ))}

            {/* Overall length caption */}
            <text x={W / 2} y={H - 6} textAnchor="middle" fill="var(--color-slate-300)" fontSize={10} fontFamily="monospace">
              L = {geom.len.toFixed(1)} mm · Ømax = {(2 * geom.maxR).toFixed(1)} mm · Ruw Ø{(2 * geom.rawR).toFixed(1)}
            </text>
          </svg>

          <div className="mt-1 flex flex-wrap items-center justify-between gap-2 px-1 text-xs font-mono">
            {hovered ? (
              <span className="text-sky-200">
                {hovered.side}[{hovered.index}]: CAD R={hovered.v.r_mm.toFixed(2)} mm · Draaibank{' '}
                <strong className="text-emerald-300">X={(hovered.v.r_mm * 2).toFixed(2)} mm</strong> · Z=
                {hovered.v.z_mm.toFixed(2)} mm
                {hovered.v.iso_fit ? ` · ${hovered.v.iso_fit}` : ''}
                {hovered.v.roughness_ra ? ` · Ra ${hovered.v.roughness_ra}` : ''}
              </span>
            ) : (
              <span className="text-slate-500">Beweeg over een profielpunt voor CAD-radius R vs. draaibank-diameter X=2·R</span>
            )}
          </div>
        </div>

        {/* Right: 2D Front View (X, Y) with Polar Pattern PCD & Wrench Flats */}
        <div className="rounded-md border border-slate-800 bg-slate-950 p-2">
          <svg viewBox={`0 0 ${FW} ${FH}`} className="h-[270px] w-full select-none">
            {/* Crosshair */}
            <line x1={12} y1={fcy} x2={FW - 12} y2={fcy} stroke="var(--color-slate-700)" strokeWidth={0.9} strokeDasharray="6 3 2 3" />
            <line x1={fcx} y1={14} x2={fcx} y2={FH - 18} stroke="var(--color-slate-700)" strokeWidth={0.9} strokeDasharray="6 3 2 3" />

            {/* Outer diameter circle */}
            <circle cx={fcx} cy={fcy} r={geom.maxR * fScale} fill="var(--color-slate-900)" stroke="var(--color-sky-400)" strokeWidth={1.8} />

            {/* Intermediate OD step circles */}
            {Array.from(new Set(geom.od.map((v) => v.r_mm)))
              .filter((r) => r > 0.1 && Math.abs(r - geom.maxR) > 0.2)
              .map((r) => (
                <circle key={r} cx={fcx} cy={fcy} r={r * fScale} fill="none" stroke="var(--color-slate-600)" strokeWidth={1.1} />
              ))}

            {/* Inner bore circle */}
            {minIdR > 0.1 && (
              <circle
                cx={fcx}
                cy={fcy}
                r={minIdR * fScale}
                fill="var(--color-slate-950)"
                stroke={idHasFit ? 'var(--color-rose-500)' : 'var(--color-cyan-400)'}
                strokeWidth={idHasFit ? 2.2 : 1.5}
              />
            )}

            {/* Wrench flats chords */}
            {spec.wrench_flats.map((wf) => {
              const swR = (wf.across_flats_mm / 2) * fScale
              const outerR = geom.maxR * fScale
              if (swR >= outerR) return null
              const halfChord = Math.sqrt(Math.max(0, outerR * outerR - swR * swR))
              const angles =
                wf.kind === 'hex'
                  ? [0, 60, 120, 180, 240, 300].map((a) => a + (wf.angle_offset_deg ?? 0))
                  : [0, 180].map((a) => a + (wf.angle_offset_deg ?? 0))
              return (
                <g key={wf.id}>
                  {angles.map((deg) => {
                    const rad = (deg * Math.PI) / 180
                    const nx = Math.cos(rad)
                    const ny = -Math.sin(rad)
                    const tx = -ny
                    const ty = nx
                    const x1 = fcx + nx * swR - tx * halfChord
                    const y1 = fcy + ny * swR - ty * halfChord
                    const x2 = fcx + nx * swR + tx * halfChord
                    const y2 = fcy + ny * swR + ty * halfChord
                    return <line key={deg} x1={x1} y1={y1} x2={x2} y2={y2} stroke="var(--color-purple-400)" strokeWidth={2.2} />
                  })}
                </g>
              )
            })}

            {/* Axial Polar Patterns (PCD bolt circles) */}
            {spec.polar_patterns.map((pat) => {
              if (pat.orientation !== 'axial' || !pat.pcd_mm) return null
              const pcdR = (pat.pcd_mm / 2) * fScale
              const holeR = Math.max(2.5, (pat.feature.diameter_mm / 2) * fScale)
              const start = pat.start_angle_deg ?? 0
              const span = pat.span_angle_deg ?? 360
              const angles = Array.from({ length: pat.count }, (_, i) =>
                span >= 359.99 ? start + (i * 360) / pat.count : start + (pat.count > 1 ? (i * span) / (pat.count - 1) : 0),
              )
              return (
                <g key={pat.id}>
                  <circle cx={fcx} cy={fcy} r={pcdR} fill="none" stroke="var(--color-amber-500)" strokeWidth={1.1} strokeDasharray="4 3" />
                  {angles.map((deg, idx) => {
                    const rad = (deg * Math.PI) / 180
                    const hx = fcx + pcdR * Math.cos(rad)
                    const hy = fcy - pcdR * Math.sin(rad)
                    return (
                      <g key={idx}>
                        <circle
                          cx={hx}
                          cy={hy}
                          r={holeR}
                          fill="var(--color-slate-950)"
                          stroke={pat.feature.thread_spec ? 'var(--color-sky-500)' : 'var(--color-sky-400)'}
                          strokeWidth={1.6}
                        />
                        {pat.feature.thread_spec && (
                          <circle
                            cx={hx}
                            cy={hy}
                            r={holeR * 1.25}
                            fill="none"
                            stroke="var(--color-sky-400)"
                            strokeWidth={0.9}
                            strokeDasharray="3 2"
                          />
                        )}
                      </g>
                    )
                  })}
                </g>
              )
            })}

            <text x={fcx} y={FH - 6} textAnchor="middle" fill="var(--color-slate-300)" fontSize={10} fontFamily="monospace">
              Vooraanzicht (X, Y)
              {spec.polar_patterns[0]?.pcd_mm
                ? ` · ${spec.polar_patterns[0].count}× PCD ${spec.polar_patterns[0].pcd_mm}`
                : spec.wrench_flats[0]
                  ? ` · SW${spec.wrench_flats[0].across_flats_mm}`
                  : ''}
            </text>
          </svg>
        </div>
      </div>
    </section>
  )
}
