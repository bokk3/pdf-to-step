// Workshop vocabulary for the live CAM views: operation names -> phases a Heidenhain machinist recognises,
// tool colours for the graphics, and TNC-style colouring of Klartext blocks.

export interface OpPhase {
  phase: string // e.g. 'Omtrek nafrezen'
  detail: string // e.g. 'P L3', 'Ø6', 'M8×1,25', 'van boven'
  cycle: string // Klartext the operator will see, e.g. 'CYCL DEF 200 BOREN'
  icon: string
  group: number // 1..7 SOP step (0 = other)
}

const DIR: Record<string, string> = {
  TOP: 'van boven', BOTTOM: 'van onder', FRONT: 'voorzijde', BACK: 'achterzijde', LEFT: 'linkerzijde', RIGHT: 'rechterzijde',
}

function dirLabel(tag: string): string {
  if (DIR[tag]) return DIR[tag]
  const m = /^TILT_A(m?[\dp]+)_C(m?[\dp]+)/.exec(tag)
  if (m) {
    const n = (v: string) => v.replace('m', '-').replace('p', ',')
    return `gekanteld A${n(m[1])}° C${n(m[2])}°`
  }
  return tag.toLowerCase()
}

const mm = (v: string) => v.replace(/^D/, '').replace('p', ',')

/** Operation name from the SOP / 3+2 payload (Fusion may append a '1') -> phase, detail, cycle, icon. */
export function opPhase(raw: string): OpPhase {
  const name = raw.replace(/(\D)1$/, '$1')
  let m: RegExpExecArray | null
  if (/^0?0_Vlakken_klem/.test(name)) return { phase: 'Klemmateriaal wegvlakken', detail: 'Op 2', cycle: 'vlakfrezen', icon: '▭', group: 1 }
  if (/^01_Vlakken/.test(name)) return { phase: 'Vlakfrezen', detail: 'Z+1 → Z0', cycle: 'vlakfrezen, meelopend', icon: '▭', group: 1 }
  if (/^02_Omtrek_Ruw/.test(name)) return { phase: 'Omtrek ruwen', detail: '+0,2 mm', cycle: 'contour, R0', icon: '◻', group: 2 }
  if (/^03_Omtrek_Na/.test(name)) return { phase: 'Omtrek nafrezen', detail: 'op maat', cycle: 'contour RL/RR', icon: '◻', group: 3 }
  if ((m = /^04A_Contour_Ruw_(.+)/.exec(name))) return { phase: 'Contour ruwen', detail: m[1].replace(/_/g, ' '), cycle: '3D-adaptief', icon: '◇', group: 4 }
  if ((m = /^04B_Contour_Na_(.+)/.exec(name))) return { phase: 'Contour nafrezen', detail: m[1].replace(/_/g, ' '), cycle: 'pocket + wandgang', icon: '◇', group: 4 }
  if ((m = /^05A_Kamer_Ruw_(.+)/.exec(name))) return { phase: 'Kamer ruwen', detail: m[1].replace(/_/g, ' '), cycle: 'helix + adaptief', icon: '▣', group: 5 }
  if ((m = /^05B_Kamer_Na_(.+)/.exec(name))) return { phase: 'Kamer nafrezen', detail: m[1].replace(/_/g, ' '), cycle: 'pocket + wandgang', icon: '▣', group: 5 }
  if (/^06A_Centreren/.test(name)) return { phase: 'Centreren', detail: 'alle gaten', cycle: 'CYCL DEF 200', icon: '⊙', group: 6 }
  if ((m = /^06B_Boren_(D[\dp]+)/.exec(name))) return { phase: 'Boren', detail: `Ø${mm(m[1])}`, cycle: 'CYCL DEF 200/203', icon: '⊚', group: 6 }
  if ((m = /^06C_Ruimen_(D[\dp]+)/.exec(name))) return { phase: 'Ruimen', detail: `Ø${mm(m[1])}`, cycle: 'CYCL DEF 201', icon: '⊚', group: 6 }
  if ((m = /^06D_Tappen_(M[\dx]+)(x[\dp]+)?/.exec(name)))
    return { phase: 'Tappen', detail: m[1] + (m[2] ? '×' + mm(m[2].slice(1)) : ''), cycle: 'CYCL DEF 207 synchroon', icon: '⊛', group: 6 }
  if ((m = /^06E_Verzinken_(D[\dp]+)/.exec(name))) return { phase: 'Verzinken', detail: `Ø${mm(m[1])}`, cycle: 'CYCL DEF 200', icon: '⌵', group: 6 }
  if ((m = /^07_Chamfer_All_([\dp]+)x45(?:_(gaten|rand\d+))?/.exec(name)))
    return { phase: 'Afschuinen', detail: `${mm(m[1])}×45°${m[2] ? ' · ' + m[2] : ''}`, cycle: '2D-afschuinen', icon: '◸', group: 7 }
  // 3+2 free-form
  if ((m = /^R1_(.+)/.exec(name))) return { phase: '3D-ruwen', detail: dirLabel(m[1]), cycle: 'adaptief · PLANE SPATIAL', icon: '▲', group: 2 }
  if ((m = /^R2_(.+)/.exec(name))) return { phase: 'Restmateriaal', detail: dirLabel(m[1]), cycle: 'adaptief rest · PLANE SPATIAL', icon: '△', group: 2 }
  if ((m = /^F_(.+)/.exec(name))) return { phase: 'Nafrezen 3D', detail: dirLabel(m[1]), cycle: 'steep & shallow', icon: '◆', group: 3 }
  if ((m = /^S\d+_Centreren/.exec(name))) return { phase: 'Centreren', detail: 'langs gat-as', cycle: 'CYCL DEF 200 · PLANE SPATIAL', icon: '⊙', group: 6 }
  if ((m = /^D\d+_Boren_(D[\dp]+)(_door)?/.exec(name)))
    return { phase: 'Boren', detail: `Ø${mm(m[1])}${m[2] ? ' door' : ''}`, cycle: 'CYCL DEF 200 · PLANE SPATIAL', icon: '⊚', group: 6 }
  return { phase: name.replace(/_/g, ' '), detail: '', cycle: '', icon: '•', group: 0 }
}

const TOOL_COLORS = ['#38bdf8', '#a78bfa', '#34d399', '#fbbf24', '#f472b6', '#22d3ee', '#fb923c', '#a3e635', '#e879f9', '#60a5fa']

/** A stable colour per tool number (graphics + chips). */
export function toolColor(t: number | undefined): string {
  if (t === undefined || t === null) return '#94a3b8'
  return TOOL_COLORS[Math.abs(t * 7) % TOOL_COLORS.length]
}

export const TOOL_KIND_NL: Record<string, string> = {
  'flat end mill': 'vingerfrees', 'face mill': 'vlakfrees', 'chamfer mill': 'kantenfrees', 'spot drill': 'centerboor',
  drill: 'boor', 'tap right hand': 'tap', reamer: 'ruimer', 'ball end mill': 'balfrees', 'bull nose end mill': 'torusfrees',
}

/** TNC-style colouring of one Klartext block. */
export function tncLineClass(line: string): string {
  const t = line.replace(/^\s*\d+\s+/, '').trim()
  if (t.startsWith(';') || t.startsWith('*')) return t.startsWith('*') ? 'text-amber-200 font-semibold' : 'text-slate-500'
  if (/^(BEGIN PGM|END PGM|BLK FORM)/.test(t)) return 'text-sky-300 font-semibold'
  if (/^TOOL (CALL|DEF)/.test(t)) return 'text-amber-300 font-semibold'
  if (/^(CYCL|PLANE)/.test(t)) return 'text-emerald-300 font-semibold'
  if (/^Q\d+=/.test(t)) return 'text-cyan-200'
  if (/\bFMAX\b/.test(t)) return 'text-rose-300'
  if (/^(CC|C |CP|CR|CT)/.test(t)) return 'text-violet-200'
  if (/^M\d/.test(t) || /\bM\d+\b/.test(t)) return 'text-orange-200'
  return 'text-slate-100'
}

export function fmtDuration(s: number | undefined | null): string {
  if (s === undefined || s === null || !Number.isFinite(s)) return '–'
  const v = Math.max(0, Math.round(s))
  const h = Math.floor(v / 3600)
  const m = Math.floor((v % 3600) / 60)
  const sec = v % 60
  return h ? `${h}u ${String(m).padStart(2, '0')}m` : m ? `${m}m ${String(sec).padStart(2, '0')}s` : `${sec}s`
}

/** "NC-controle ..." line from the task warnings (written by the server after posting). */
export function ncCheckLine(warnings: string[] | undefined): { text: string; ok: boolean; info: boolean } | null {
  const w = (warnings ?? []).find((x) => x.startsWith('NC-controle'))
  if (!w) return null
  // findings are counted ("2 insnijding(en)"); the all-clear sentence names the same words without a count
  const bad = /\d+ (insnijding|ijlgang|tap|plaats\(en\) restmateriaal)|niet uitgevoerd|niet volledig|ONVOLLEDIG/.test(w)
  return { text: w, ok: !bad, info: /ter info/.test(w) }
}
