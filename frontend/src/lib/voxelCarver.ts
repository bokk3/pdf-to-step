import * as THREE from 'three'
import type { Backplot } from '../api/client'

/**
 * Lightweight 3D voxel material-removal engine for browser NC simulation (3-axis, 3+2 PLANE SPATIAL,
 * and simultaneous 5-axis TCPM).
 *
 * Voxel cell states:
 *   0 = removed (air)
 *   1 = untouched raw stock (outer billet face -> cool steel-blue)
 *   2 = stock adjacent to a cut (exposed machined face -> bright machined silver)
 */

const MAX_VOXELS = 155_000
const MIN_RES_MM = 0.45

// Raw billet exterior color vs freshly machined interior face color
const COL_RAW: [number, number, number] = [0.36, 0.46, 0.59]
const COL_CUT: [number, number, number] = [0.80, 0.85, 0.91]

export interface ToolShapeSpec {
  radius: number
  kind: string
  taperDeg: number
  cornerRadius: number
}

export interface CarverPathArrays {
  positions: Float32Array
  axes0: Float32Array
  axes1: Float32Array
  move: Int32Array
}

function toolProfileHeight(spec: ToolShapeSpec, rad: number): number {
  const k = spec.kind
  if (k.includes('drill') || k.includes('spot') || k.includes('center') || k.includes('countersink')) {
    const half = (((spec.taperDeg || 118) / 2) * Math.PI) / 180
    return rad / Math.tan(half)
  }
  if (k.includes('chamfer')) {
    const half = ((spec.taperDeg || 45) * Math.PI) / 180
    return rad / Math.tan(half)
  }
  let cr = Math.min(spec.cornerRadius || 0, spec.radius)
  if (k.includes('ball') && cr <= 1e-6) {
    cr = spec.radius
  }
  if (cr > 1e-6) {
    const r0 = spec.radius - cr
    if (rad > r0) {
      const dr = rad - r0
      return cr - Math.sqrt(Math.max(0, cr * cr - dr * dr))
    }
  }
  return 0
}

export class VoxelCarver {
  readonly x0: number
  readonly y0: number
  readonly z0: number
  readonly res: number
  readonly nx: number
  readonly ny: number
  readonly nz: number
  readonly totalInitialVoxels: number

  private readonly vox: Uint8Array
  private readonly strideZ: number
  private readonly strideY: number
  private removedCount = 0
  private lastSeg = -1
  private lastFrac = 0
  private dirty = true

  constructor(box: THREE.Box3) {
    const sx = Math.max(box.max.x - box.min.x, 4)
    const sy = Math.max(box.max.y - box.min.y, 4)
    const sz = Math.max(box.max.z - box.min.z, 2)
    const vol = sx * sy * sz
    const res = Math.max(MIN_RES_MM, Math.cbrt(vol / MAX_VOXELS))
    this.res = res
    this.x0 = box.min.x
    this.y0 = box.min.y
    this.z0 = box.min.z
    this.nx = Math.max(4, Math.min(110, Math.ceil(sx / res)))
    this.ny = Math.max(4, Math.min(110, Math.ceil(sy / res)))
    this.nz = Math.max(3, Math.min(90, Math.ceil(sz / res)))
    this.strideY = this.nx
    this.strideZ = this.nx * this.ny
    this.totalInitialVoxels = this.nx * this.ny * this.nz
    this.vox = new Uint8Array(this.totalInitialVoxels)
    this.reset()
  }

  reset(): void {
    this.vox.fill(1)
    this.removedCount = 0
    this.lastSeg = -1
    this.lastFrac = 0
    this.dirty = true
  }

  get removedPct(): number {
    if (this.totalInitialVoxels <= 0) return 0
    return Math.min(100, Math.max(0, (this.removedCount / this.totalInitialVoxels) * 100))
  }

  get isDirty(): boolean {
    return this.dirty
  }

  /**
   * Advance (or rewind + replay) the carved voxel state up to segment `targetSeg` and fraction `targetFrac` in [0, 1].
   * Returns true if any voxel changed since the last geometry build.
   */
  syncTo(
    targetSeg: number,
    targetFrac: number,
    path: CarverPathArrays,
    bp: Backplot,
  ): boolean {
    const clampedSeg = Math.max(0, Math.min(targetSeg, path.move.length - 1))
    const clampedFrac = Math.max(0, Math.min(1, targetFrac))

    if (clampedSeg === 0 && clampedFrac <= 1e-5) {
      if (this.lastSeg >= 0 || this.removedCount > 0) {
        this.reset()
      }
      return this.dirty
    }

    if (clampedSeg < this.lastSeg || (clampedSeg === this.lastSeg && clampedFrac < this.lastFrac - 1e-4)) {
      this.reset()
    }

    const startSeg = this.lastSeg < 0 ? 0 : this.lastSeg
    for (let s = startSeg; s <= clampedSeg; s++) {
      const mv = bp.moves[path.move[s]]
      if (!mv) continue
      const tSpec = bp.tools[String(mv.t)]
      if (!tSpec || tSpec.d <= 0) continue

      const f0 = s === this.lastSeg ? this.lastFrac : 0
      const f1 = s === clampedSeg ? clampedFrac : 1
      if (f1 <= f0 + 1e-5 && s > 0) continue

      this.carveSegmentPortion(
        path,
        s,
        f0,
        f1,
        {
          radius: tSpec.d / 2,
          kind: (tSpec.kind || 'flat end mill').toLowerCase(),
          taperDeg: tSpec.taper_deg || 0,
          cornerRadius: tSpec.cr || 0,
        },
      )
    }

    this.lastSeg = clampedSeg
    this.lastFrac = clampedFrac
    return this.dirty
  }

  private carveSegmentPortion(
    path: CarverPathArrays,
    segIdx: number,
    f0: number,
    f1: number,
    tool: ToolShapeSpec,
  ): void {
    const o = segIdx * 6
    const xA = path.positions[o]
    const yA = path.positions[o + 1]
    const zA = path.positions[o + 2]
    const dxFull = path.positions[o + 3] - xA
    const dyFull = path.positions[o + 4] - yA
    const dzFull = path.positions[o + 5] - zA

    const p0x = xA + dxFull * f0
    const p0y = yA + dyFull * f0
    const p0z = zA + dzFull * f0
    const p1x = xA + dxFull * f1
    const p1y = yA + dyFull * f1
    const p1z = zA + dzFull * f1

    // Tool axis vector at segment midpoint (for simultaneous 5-axis, sub-step when axis turns > 3°)
    const ao = segIdx * 3
    const ax0 = path.axes0[ao]
    const ay0 = path.axes0[ao + 1]
    const az0 = path.axes0[ao + 2]
    const ax1 = path.axes1[ao]
    const ay1 = path.axes1[ao + 1]
    const az1 = path.axes1[ao + 2]

    const fm = 0.5 * (f0 + f1)
    let ax = ax0 + (ax1 - ax0) * fm
    let ay = ay0 + (ay1 - ay0) * fm
    let az = az0 + (az1 - az0) * fm
    const aLen = Math.hypot(ax, ay, az) || 1
    ax /= aLen
    ay /= aLen
    az /= aLen

    // Build orthonormal basis (U, V, A) where A is the tool axis
    let ux: number, uy: number, uz: number
    if (Math.abs(az) < 0.9) {
      ux = -ay
      uy = ax
      uz = 0
    } else {
      ux = 1
      uy = 0
      uz = 0
    }
    const uDotA = ux * ax + uy * ay + uz * az
    ux -= uDotA * ax
    uy -= uDotA * ay
    uz -= uDotA * az
    const uLen = Math.hypot(ux, uy, uz) || 1
    ux /= uLen
    uy /= uLen
    uz /= uLen
    const vx = ay * uz - az * uy
    const vy = az * ux - ax * uz
    const vz = ax * uy - ay * ux

    const r = tool.radius
    const hCut = Math.max(r * 6, 30)
    const pad = r + this.res

    // Tight world bounding box of the swept cutter cylinder from p0..p1 along +A up to hCut
    const top0x = p0x + hCut * ax
    const top0y = p0y + hCut * ay
    const top0z = p0z + hCut * az
    const top1x = p1x + hCut * ax
    const top1y = p1y + hCut * ay
    const top1z = p1z + hCut * az

    const minX = Math.min(p0x, p1x, top0x, top1x) - pad
    const maxX = Math.max(p0x, p1x, top0x, top1x) + pad
    const minY = Math.min(p0y, p1y, top0y, top1y) - pad
    const maxY = Math.max(p0y, p1y, top0y, top1y) + pad
    const minZ = Math.min(p0z, p1z, top0z, top1z) - pad
    const maxZ = Math.max(p0z, p1z, top0z, top1z) + pad

    const invRes = 1 / this.res
    const i0 = Math.max(0, Math.floor((minX - this.x0) * invRes))
    const i1 = Math.min(this.nx - 1, Math.ceil((maxX - this.x0) * invRes))
    const j0 = Math.max(0, Math.floor((minY - this.y0) * invRes))
    const j1 = Math.min(this.ny - 1, Math.ceil((maxY - this.y0) * invRes))
    const k0 = Math.max(0, Math.floor((minZ - this.z0) * invRes))
    const k1 = Math.min(this.nz - 1, Math.ceil((maxZ - this.z0) * invRes))
    if (i0 > i1 || j0 > j1 || k0 > k1) return

    // Segment vector projected into local tool frame (U, V, A)
    const dpx = p1x - p0x
    const dpy = p1y - p0y
    const dpz = p1z - p0z
    const ldx = dpx * ux + dpy * uy + dpz * uz
    const ldy = dpx * vx + dpy * vy + dpz * vz
    const ldz = dpx * ax + dpy * ay + dpz * az
    const l2 = ldx * ldx + ldy * ldy
    const rLim = r + this.res * 0.25
    const rLim2 = rLim * rLim

    const vox = this.vox
    const sZ = this.strideZ
    const sY = this.strideY
    const nx = this.nx
    const ny = this.ny
    const nz = this.nz
    const res = this.res
    const x0 = this.x0
    const y0 = this.y0
    const z0 = this.z0

    let anyRemoved = false
    for (let k = k0; k <= k1; k++) {
      const wz = z0 + (k + 0.5) * res - p0z
      const kOff = k * sZ
      for (let j = j0; j <= j1; j++) {
        const wy = y0 + (j + 0.5) * res - p0y
        const jkOff = kOff + j * sY
        for (let i = i0; i <= i1; i++) {
          const idx = jkOff + i
          if (vox[idx] === 0) continue

          const wx = x0 + (i + 0.5) * res - p0x
          const qx = wx * ux + wy * uy + wz * uz
          const qy = wx * vx + wy * vy + wz * vz
          const qz = wx * ax + wy * ay + wz * az

          let rad2: number
          let sz: number
          let zTop: number
          if (l2 > 1e-10) {
            let u = (qx * ldx + qy * ldy) / l2
            if (u < 0) u = 0
            else if (u > 1) u = 1
            const rx = qx - u * ldx
            const ry = qy - u * ldy
            rad2 = rx * rx + ry * ry
            sz = u * ldz
            zTop = sz + hCut
          } else {
            rad2 = qx * qx + qy * qy
            sz = ldz < 0 ? ldz : 0
            zTop = (ldz > 0 ? ldz : 0) + hCut
          }

          if (rad2 > rLim2) continue
          const rad = Math.sqrt(rad2)
          const zTip = sz + toolProfileHeight(tool, Math.min(rad, r))
          if (qz < zTip - 1e-4 || qz > zTop) continue

          vox[idx] = 0
          this.removedCount++
          anyRemoved = true

          // Mark immediate 6-neighbors as machined (state 2) so exposed cut walls render bright silver
          if (i > 0 && vox[idx - 1] === 1) vox[idx - 1] = 2
          if (i + 1 < nx && vox[idx + 1] === 1) vox[idx + 1] = 2
          if (j > 0 && vox[idx - sY] === 1) vox[idx - sY] = 2
          if (j + 1 < ny && vox[idx + sY] === 1) vox[idx + sY] = 2
          if (k > 0 && vox[idx - sZ] === 1) vox[idx - sZ] = 2
          if (k + 1 < nz && vox[idx + sZ] === 1) vox[idx + sZ] = 2
        }
      }
    }

    if (anyRemoved) {
      this.dirty = true
    }
  }

  /**
   * Build a face-culled BufferGeometry of all exposed voxel faces (with crisp per-face normals &
   * raw-vs-machined vertex colors).
   */
  buildGeometry(): THREE.BufferGeometry {
    this.dirty = false
    const vox = this.vox
    const nx = this.nx
    const ny = this.ny
    const nz = this.nz
    const sY = this.strideY
    const sZ = this.strideZ
    const res = this.res
    const x0 = this.x0
    const y0 = this.y0
    const z0 = this.z0

    // Pass 1: count exposed faces for exact typed-array allocation (zero GC churn)
    let faceCount = 0
    for (let k = 0; k < nz; k++) {
      const kOff = k * sZ
      for (let j = 0; j < ny; j++) {
        const jkOff = kOff + j * sY
        for (let i = 0; i < nx; i++) {
          const idx = jkOff + i
          if (vox[idx] === 0) continue
          if (i === 0 || vox[idx - 1] === 0) faceCount++
          if (i === nx - 1 || vox[idx + 1] === 0) faceCount++
          if (j === 0 || vox[idx - sY] === 0) faceCount++
          if (j === ny - 1 || vox[idx + sY] === 0) faceCount++
          if (k === 0 || vox[idx - sZ] === 0) faceCount++
          if (k === nz - 1 || vox[idx + sZ] === 0) faceCount++
        }
      }
    }

    const pos = new Float32Array(faceCount * 18)
    const norm = new Float32Array(faceCount * 18)
    const col = new Float32Array(faceCount * 18)
    let p = 0

    const pushQuad = (
      ax: number, ay: number, az: number,
      bx: number, by: number, bz: number,
      cx: number, cy: number, cz: number,
      dx: number, dy: number, dz: number,
      nxv: number, nyv: number, nzv: number,
      rgb: [number, number, number],
    ) => {
      // Tri 1: a, b, c; Tri 2: a, c, d
      pos[p] = ax; pos[p + 1] = ay; pos[p + 2] = az
      pos[p + 3] = bx; pos[p + 4] = by; pos[p + 5] = bz
      pos[p + 6] = cx; pos[p + 7] = cy; pos[p + 8] = cz
      pos[p + 9] = ax; pos[p + 10] = ay; pos[p + 11] = az
      pos[p + 12] = cx; pos[p + 13] = cy; pos[p + 14] = cz
      pos[p + 15] = dx; pos[p + 16] = dy; pos[p + 17] = dz

      for (let v = 0; v < 18; v += 3) {
        norm[p + v] = nxv
        norm[p + v + 1] = nyv
        norm[p + v + 2] = nzv
        col[p + v] = rgb[0]
        col[p + v + 1] = rgb[1]
        col[p + v + 2] = rgb[2]
      }
      p += 18
    }

    // Pass 2: emit exposed quads
    for (let k = 0; k < nz; k++) {
      const kOff = k * sZ
      const za = z0 + k * res
      const zb = za + res
      for (let j = 0; j < ny; j++) {
        const jkOff = kOff + j * sY
        const ya = y0 + j * res
        const yb = ya + res
        for (let i = 0; i < nx; i++) {
          const idx = jkOff + i
          const state = vox[idx]
          if (state === 0) continue
          const xa = x0 + i * res
          const xb = xa + res

          // Interior cut boundary uses bright machined color; outer billet boundary uses raw stock color
          if (i === 0 || vox[idx - 1] === 0) {
            const rgb = i === 0 && state === 1 ? COL_RAW : COL_CUT
            pushQuad(xa, ya, za, xa, ya, zb, xa, yb, zb, xa, yb, za, -1, 0, 0, rgb)
          }
          if (i === nx - 1 || vox[idx + 1] === 0) {
            const rgb = i === nx - 1 && state === 1 ? COL_RAW : COL_CUT
            pushQuad(xb, ya, za, xb, yb, za, xb, yb, zb, xb, ya, zb, 1, 0, 0, rgb)
          }
          if (j === 0 || vox[idx - sY] === 0) {
            const rgb = j === 0 && state === 1 ? COL_RAW : COL_CUT
            pushQuad(xa, ya, za, xb, ya, za, xb, ya, zb, xa, ya, zb, 0, -1, 0, rgb)
          }
          if (j === ny - 1 || vox[idx + sY] === 0) {
            const rgb = j === ny - 1 && state === 1 ? COL_RAW : COL_CUT
            pushQuad(xa, yb, za, xa, yb, zb, xb, yb, zb, xb, yb, za, 0, 1, 0, rgb)
          }
          if (k === 0 || vox[idx - sZ] === 0) {
            const rgb = k === 0 && state === 1 ? COL_RAW : COL_CUT
            pushQuad(xa, ya, za, xa, yb, za, xb, yb, za, xb, ya, za, 0, 0, -1, rgb)
          }
          if (k === nz - 1 || vox[idx + sZ] === 0) {
            const rgb = k === nz - 1 && state === 1 ? COL_RAW : COL_CUT
            pushQuad(xa, ya, zb, xb, ya, zb, xb, yb, zb, xa, yb, zb, 0, 0, 1, rgb)
          }
        }
      }
    }

    const geo = new THREE.BufferGeometry()
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3))
    geo.setAttribute('normal', new THREE.BufferAttribute(norm, 3))
    geo.setAttribute('color', new THREE.BufferAttribute(col, 3))
    geo.computeBoundingSphere()
    return geo
  }
}
