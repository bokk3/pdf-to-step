// Chamfer logo: a bold "C" with 45-degree chamfered corners (the petrol facet is the freshly machined chamfer) and
// the monoline wordmark. Same geometry as brand/ and the website; body and wordmark follow currentColor.

const H = 2.5
const K = 5.5
const TOP = 22.5
const BASE = 37.5
const ASC = 12.5
const GLYPHS: [number, string][] = [
  [19, `M19 ${TOP}H${H + K}L${H} ${TOP + K}V${BASE - K}L${H + K} ${BASE}H19`],
  [20, `M${H} 10V40M${H} ${TOP + K}L${H + K} ${TOP}H${20 - H - K}L${20 - H} ${TOP + K}V40`],
  [20, `M${20 - H} 40V${TOP}H${H + K}L${H} ${TOP + K}V${BASE - K}L${H + K} ${BASE}H${20 - H}`],
  [32, `M${H} 40V${TOP}H${16 - K}L16 ${TOP + K}V40M16 ${TOP + K}L${16 + K} ${TOP}H${32 - H - K}L${32 - H} ${TOP + K}V40`],
  [15, `M${H + 3} 40V${ASC + K}L${H + 3 + K} ${ASC}H15M0 ${TOP}H14`],
  [20, `M${H} 30H${20 - H}V${TOP + K}L${20 - H - K} ${TOP}H${H + K}L${H} ${TOP + K}V${BASE - K}L${H + K} ${BASE}H19`],
  [15, `M${H} 40V${TOP - H}M${H} ${TOP + K}L${H + K} ${TOP}H15`],
]
const BODY = 'M29.1 6H58V20H26.9L20 26.9V37.1L26.9 44H58V58H21.1L6 42.9V29.1Z'
const FACET = 'M21.1 6H26.1L6 26.1V21.1Z'
const S = 1.45
const X0 = 78
const Y0 = 58 - 40 * S
const offsets = GLYPHS.reduce<number[]>((acc, _g, i) => [...acc, i === 0 ? 0 : acc[i - 1] + GLYPHS[i - 1][0] + 5], [])
const WIDTH = Math.ceil(X0 + (offsets[offsets.length - 1] + GLYPHS[GLYPHS.length - 1][0]) * S + 6)

export default function BrandLogo({ className = 'h-7 w-auto', mark = false }: { className?: string; mark?: boolean }) {
  if (mark) {
    return (
      <svg className={className} viewBox="0 0 64 64" role="img" aria-label="Chamfer">
        <path fill="currentColor" d={BODY} />
        <path className="fill-sky-400" d={FACET} />
      </svg>
    )
  }
  return (
    <svg className={className} viewBox={`0 0 ${WIDTH} 64`} role="img" aria-label="Chamfer">
      <path fill="currentColor" d={BODY} />
      <path className="fill-sky-400" d={FACET} />
      <g transform={`translate(${X0} ${Y0}) scale(${S})`} fill="none" stroke="currentColor" strokeWidth={5} strokeLinejoin="miter">
        {GLYPHS.map(([, d], i) => <path key={i} transform={`translate(${offsets[i]} 0)`} d={d} />)}
      </g>
    </svg>
  )
}
