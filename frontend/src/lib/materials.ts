// Workshop material catalogue for the material picker. Every grade's label contains a keyword of its rate family
// in quoting_rates_v2.json, so the offer prices exactly the family shown here.

import type { QuotingRates } from '../api/client'

export interface MaterialGrade {
  label: string // stored on the part / sent to the offer, e.g. 'EN AW-6082 T6 (AlSi1MgMn)'
  name: string // short display name
  wnr?: string // Werkstoffnummer / alternative designation
  note?: string
  family: string // rate family key
  sop: 'alu' | 'staal' // 7-step SOP recipe (cutting data)
}

export interface FamilyMeta {
  key: string
  label: string
  swatch: string // CSS colour
}

export const FAMILIES: FamilyMeta[] = [
  { key: 'aluminum', label: 'Aluminium', swatch: 'linear-gradient(135deg,#dfe5ea,#aab6c2)' },
  { key: 'steel', label: 'Staal', swatch: 'linear-gradient(135deg,#9aa3ad,#5f6873)' },
  { key: 'alloy_steel', label: 'Gelegeerd & gereedschapsstaal', swatch: 'linear-gradient(135deg,#7b8592,#3f4650)' },
  { key: 'stainless', label: 'RVS', swatch: 'linear-gradient(135deg,#e7ebee,#b9c3cc)' },
  { key: 'titanium', label: 'Titaan', swatch: 'linear-gradient(135deg,#b9b1c9,#7d7591)' },
  { key: 'brass', label: 'Messing & brons', swatch: 'linear-gradient(135deg,#e8c873,#b0862c)' },
  { key: 'plastic', label: 'Kunststof', swatch: 'linear-gradient(135deg,#f3efe6,#d4cdbd)' },
]

export const GRADES: MaterialGrade[] = [
  { label: 'EN AW-6082 T6 (AlSi1MgMn)', name: 'EN AW-6082 T6', wnr: 'AlSi1MgMn · 3.2315', note: 'standaard freesalu', family: 'aluminum', sop: 'alu' },
  { label: 'EN AW-6061 T6 (AlMg1SiCu)', name: 'EN AW-6061 T6', wnr: 'AlMg1SiCu · 3.3211', family: 'aluminum', sop: 'alu' },
  { label: 'EN AW-7075 T6 (AlZn5,5MgCu)', name: 'EN AW-7075 T6', wnr: 'AlZn5,5MgCu · 3.4365', note: 'hoge sterkte', family: 'aluminum', sop: 'alu' },
  { label: 'EN AW-5083 (AlMg4,5Mn)', name: 'EN AW-5083', wnr: 'AlMg4,5Mn · 3.3547', note: 'plaat, zeewaterbestendig', family: 'aluminum', sop: 'alu' },
  { label: 'EN AW-2017A (AlCu4MgSi)', name: 'EN AW-2017A', wnr: 'AlCu4MgSi · 3.1325', note: 'automatenalu', family: 'aluminum', sop: 'alu' },
  { label: 'S235JR (1.0038)', name: 'S235JR', wnr: '1.0038', note: 'constructiestaal', family: 'steel', sop: 'staal' },
  { label: 'S355J2 (1.0570)', name: 'S355J2', wnr: '1.0570', family: 'steel', sop: 'staal' },
  { label: 'C45 (1.0503)', name: 'C45', wnr: '1.0503', note: 'veredelingsstaal', family: 'steel', sop: 'staal' },
  { label: '11SMnPb30 automatenstaal (1.0718)', name: '11SMnPb30', wnr: '1.0718', note: 'automatenstaal', family: 'steel', sop: 'staal' },
  { label: '42CrMo4 (1.7225)', name: '42CrMo4', wnr: '1.7225', note: 'veredeld', family: 'alloy_steel', sop: 'staal' },
  { label: '16MnCr5 (1.7131)', name: '16MnCr5', wnr: '1.7131', note: 'inzetstaal', family: 'alloy_steel', sop: 'staal' },
  { label: '40CrMnMoS8-6 gereedschapsstaal (1.2312)', name: '1.2312', wnr: '40CrMnMoS8-6', note: 'matrijzenstaal', family: 'alloy_steel', sop: 'staal' },
  { label: 'RVS 1.4301 (304)', name: '1.4301', wnr: 'X5CrNi18-10 · AISI 304', family: 'stainless', sop: 'staal' },
  { label: 'RVS 1.4404 (316L)', name: '1.4404', wnr: 'X2CrNiMo17-12-2 · 316L', family: 'stainless', sop: 'staal' },
  { label: 'RVS 1.4305 (303)', name: '1.4305', wnr: 'X8CrNiS18-9 · 303', note: 'goed verspaanbaar', family: 'stainless', sop: 'staal' },
  { label: 'Titaan grade 5 (Ti-6Al-4V, 3.7165)', name: 'Ti grade 5', wnr: 'Ti-6Al-4V · 3.7165', family: 'titanium', sop: 'staal' },
  { label: 'Titaan grade 2 (3.7035)', name: 'Ti grade 2', wnr: '3.7035', note: 'zuiver titaan', family: 'titanium', sop: 'staal' },
  { label: 'Messing CuZn39Pb3 (2.0401, Ms58)', name: 'CuZn39Pb3', wnr: '2.0401 · Ms58', note: 'automatenmessing', family: 'brass', sop: 'alu' },
  { label: 'Brons CuSn8 (2.1030)', name: 'CuSn8', wnr: '2.1030', family: 'brass', sop: 'alu' },
  { label: 'POM-C (Delrin)', name: 'POM-C', wnr: 'acetaal', family: 'plastic', sop: 'alu' },
  { label: 'PA6 (nylon)', name: 'PA6', wnr: 'polyamide', family: 'plastic', sop: 'alu' },
  { label: 'PEEK', name: 'PEEK', note: 'hoogwaardig', family: 'plastic', sop: 'alu' },
  { label: 'PTFE (Teflon)', name: 'PTFE', family: 'plastic', sop: 'alu' },
  { label: 'HDPE (PE 500)', name: 'HDPE', family: 'plastic', sop: 'alu' },
  { label: 'Prusament PLA', name: 'PLA (3D-print)', wnr: 'FDM filament', note: 'stijf, prototypes', family: 'plastic', sop: 'alu' },
  { label: 'Prusament PETG', name: 'PETG (3D-print)', wnr: 'FDM filament', note: 'werkplaatsstandaard', family: 'plastic', sop: 'alu' },
  { label: 'Prusament ASA', name: 'ASA (3D-print)', wnr: 'FDM filament', note: 'UV/hittebestendig', family: 'plastic', sop: 'alu' },
  { label: 'ABS (3D-print)', name: 'ABS (3D-print)', wnr: 'FDM filament', note: 'slagvast, behuizing', family: 'plastic', sop: 'alu' },
  { label: 'Prusament PC Blend', name: 'PC Blend (3D-print)', wnr: 'FDM filament', note: 'hoge sterkte', family: 'plastic', sop: 'alu' },
  { label: 'TPU 95A (Flex)', name: 'TPU 95A (3D-print)', wnr: 'FDM elastomeer', note: 'flexibel', family: 'plastic', sop: 'alu' },
  { label: 'Prusament PA11 Carbon Fiber', name: 'PA11-CF (3D-print)', wnr: 'FDM nylon-CF', note: 'zeer stijf', family: 'plastic', sop: 'alu' },
]

export function familyMeta(key: string | undefined): FamilyMeta {
  return FAMILIES.find((f) => f.key === key) ?? { key: key ?? '?', label: key ?? 'onbekend', swatch: '#cbd5e1' }
}

/** Same rule as the backend (quoting_v2.match_material_key): the longest matching keyword wins; unknown -> steel. */
export function matchFamily(name: string, rates: QuotingRates | null): { key: string; matched: boolean } {
  const low = (name || '').toLowerCase()
  let best: string | null = null
  let bestLen = 0
  for (const [key, cfg] of Object.entries(rates?.materials ?? {})) {
    for (const kw of [key, ...(cfg.keywords ?? [])]) {
      if (kw && low.includes(kw.toLowerCase()) && kw.length > bestLen) {
        best = key
        bestLen = kw.length
      }
    }
  }
  if (best) return { key: best, matched: true }
  const fromCatalogue = GRADES.find((g) => g.label.toLowerCase() === low)
  if (fromCatalogue) return { key: fromCatalogue.family, matched: true }
  return { key: 'steel', matched: false }
}

export function gradeOf(label: string | null | undefined): MaterialGrade | undefined {
  if (!label) return undefined
  const low = label.toLowerCase()
  return GRADES.find((g) => g.label.toLowerCase() === low)
}

/** 7-step SOP recipe for a stored material name (Fusion live start). */
export function sopFor(label: string | null | undefined, rates: QuotingRates | null): 'alu' | 'staal' {
  const g = gradeOf(label)
  if (g) return g.sop
  if (!label) return 'alu'
  const fam = matchFamily(label, rates).key
  return fam === 'aluminum' || fam === 'plastic' || fam === 'brass' ? 'alu' : 'staal'
}
