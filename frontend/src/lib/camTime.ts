// Timestamps for generated CAM artifacts (.f3d / NC): every Fusion run posts the same file name
// (cam_op1_fusion.f3d), so the list shows when it was made and the download gets the time in its name.

/** "29-11-2026 20:31" in local time; '' when the value is missing or unparseable. */
export function fmtCamTime(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString('nl-NL', { dateStyle: 'short', timeStyle: 'short' })
}

/** cam_op1_fusion.f3d + 2026-11-29T19:31Z -> cam_op1_fusion_2026-11-29_2031.f3d (local time). */
export function stampedFilename(name: string, iso?: string | null): string {
  if (!iso) return name
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return name
  const p = (n: number) => String(n).padStart(2, '0')
  const stamp = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}`
  const dot = name.lastIndexOf('.')
  return dot > 0 ? `${name.slice(0, dot)}_${stamp}${name.slice(dot)}` : `${name}_${stamp}`
}
