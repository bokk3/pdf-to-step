import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type QuotingRates } from '../api/client'
import { FAMILIES, GRADES, familyMeta, gradeOf, matchFamily, type MaterialGrade } from '../lib/materials'

// One material picker for the whole app (offer, PartSpec, dual input): search, families, workshop grades with
// Werkstoffnummer, density, price and machinability - and always visible which rate family the offer will use.

let ratesPromise: Promise<QuotingRates | null> | null = null
export function loadRates(): Promise<QuotingRates | null> {
  ratesPromise ??= api.getQuotingRates().catch(() => null)
  return ratesPromise
}
export function useRates(): QuotingRates | null {
  const [r, setR] = useState<QuotingRates | null>(null)
  useEffect(() => {
    void loadRates().then(setR)
  }, [])
  return r
}

const nl = (v: number, d = 2) => v.toLocaleString('nl-BE', { minimumFractionDigits: d, maximumFractionDigits: d })

interface Props {
  value: string | null | undefined
  onChange: (label: string) => void
  /** smaller trigger for dense forms */
  compact?: boolean
  placeholder?: string
  disabled?: boolean
  id?: string
}

export default function MaterialPicker({ value, onChange, compact, placeholder = 'Kies materiaal…', disabled, id }: Props) {
  const rates = useRates()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [fam, setFam] = useState<string>('all')
  const [cursor, setCursor] = useState(0)
  const [pos, setPos] = useState<{ left: number; top?: number; bottom?: number; width: number } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const pop = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)

  const current = value ? gradeOf(value) : undefined
  const match = value ? matchFamily(value, rates) : null
  const meta = familyMeta(current?.family ?? match?.key)
  const rate = rates?.materials[current?.family ?? match?.key ?? '']

  useEffect(() => {
    if (!open) return
    setQuery('')
    setCursor(0)
    window.setTimeout(() => search.current?.focus(), 0)
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node
      if (!box.current?.contains(t) && !pop.current?.contains(t)) setOpen(false)
    }
    window.addEventListener('mousedown', onDown)
    return () => window.removeEventListener('mousedown', onDown)
  }, [open])

  // the list floats above everything (portal, fixed position): never clipped by a scrolling panel;
  // below the field when there is room, else above it
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const r = box.current?.getBoundingClientRect()
      if (!r) return
      const width = Math.min(620, window.innerWidth * 0.92)
      const left = Math.max(8, Math.min(r.left, window.innerWidth - width - 8))
      const below = window.innerHeight - r.bottom
      setPos(below >= 420 || below >= r.top ? { left, top: r.bottom + 8, width } : { left, bottom: window.innerHeight - r.top + 8, width })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true)
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open])

  const list = useMemo(() => {
    const q = query.trim().toLowerCase()
    return GRADES.filter((g) => (fam === 'all' || g.family === fam)
      && (!q || `${g.label} ${g.wnr ?? ''} ${g.note ?? ''} ${familyMeta(g.family).label}`.toLowerCase().includes(q)))
  }, [query, fam])

  const pick = (label: string) => {
    onChange(label)
    setOpen(false)
  }
  const free = query.trim()
  const freeMatch = free ? matchFamily(free, rates) : null

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); setOpen(false) }
    else if (e.key === 'ArrowDown') { e.preventDefault(); setCursor((c) => Math.min(c + 1, list.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setCursor((c) => Math.max(c - 1, 0)) }
    else if (e.key === 'Enter') {
      e.preventDefault()
      if (list[cursor]) pick(list[cursor].label)
      else if (free) pick(free)
    }
  }

  return (
    <div ref={box} className="relative">
      <button type="button" id={id} disabled={disabled} onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        className={`flex w-full items-center gap-3 rounded-lg border border-slate-700 bg-[var(--surface)] text-left transition hover:border-slate-600
          focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40 disabled:opacity-50 ${compact ? 'px-2.5 py-1.5' : 'px-3 py-2'}`}>
        <span className={`shrink-0 rounded-full ring-1 ring-black/10 ${compact ? 'h-5 w-5' : 'h-7 w-7'}`} style={{ background: value ? meta.swatch : 'transparent' }} />
        <span className="min-w-0 flex-1">
          <span className={`block truncate font-semibold ${value ? 'text-slate-100' : 'text-slate-500'} ${compact ? 'text-sm' : 'text-[15px]'}`}>
            {current?.name ?? value ?? placeholder}
            {current?.wnr && !compact && <span className="ml-2 font-normal text-slate-400">{current.wnr}</span>}
          </span>
          {value && (
            <span className="block truncate text-xs text-slate-400">
              {meta.label}
              {rate && <> · {nl(rate.density_kg_dm3)} kg/dm³ · € {nl(rate.raw_cost_eur_kg)}/kg</>}
              {match && !match.matched && <span className="text-amber-400"> · niet herkend: rekent als staal</span>}
            </span>
          )}
        </span>
        <span className={`text-slate-400 transition ${open ? 'rotate-180' : ''}`} aria-hidden>▾</span>
      </button>

      {open && pos && createPortal(
        <div ref={pop} className="fixed z-[60] overflow-hidden rounded-xl border border-[var(--hairline)] bg-[var(--surface)] shadow-2xl"
          style={{ left: pos.left, top: pos.top, bottom: pos.bottom, width: pos.width }}
          role="dialog" aria-label="Materiaal kiezen" onKeyDown={onKey}>
          <div className="space-y-2 border-b border-[var(--hairline)] p-3">
            <input ref={search} className="txt-input w-full py-2 font-sans text-[15px]" placeholder="Zoek op naam, werkstofnummer, AISI… (bv. 6082, 1.4301, messing)"
              value={query} onChange={(e) => { setQuery(e.target.value); setCursor(0) }} aria-label="Zoek materiaal" />
            <div className="flex flex-wrap gap-1.5">
              <Chip on={fam === 'all'} onClick={() => setFam('all')}>Alle</Chip>
              {FAMILIES.map((f) => (
                <Chip key={f.key} on={fam === f.key} onClick={() => { setFam(f.key); setCursor(0) }}>
                  <span className="h-3 w-3 rounded-full ring-1 ring-black/10" style={{ background: f.swatch }} />{f.label}
                </Chip>
              ))}
            </div>
          </div>
          <ul className="scroll-thin max-h-[min(360px,45vh)] overflow-y-auto py-1" role="listbox">
            {FAMILIES.filter((f) => list.some((g) => g.family === f.key)).map((f) => (
              <li key={f.key}>
                <div className="sticky top-0 z-10 flex items-center justify-between bg-[var(--surface-sunken)] px-4 py-1.5 text-xs font-semibold text-slate-400">
                  <span>{f.label}</span>
                  {rates?.materials[f.key] && (
                    <span className="font-normal">{nl(rates.materials[f.key].density_kg_dm3)} kg/dm³ · € {nl(rates.materials[f.key].raw_cost_eur_kg)}/kg</span>
                  )}
                </div>
                <ul>
                  {list.filter((g) => g.family === f.key).map((g) => {
                    const i = list.indexOf(g)
                    return <Row key={g.label} g={g} rates={rates} active={i === cursor} selected={current?.label === g.label}
                      onHover={() => setCursor(i)} onPick={() => pick(g.label)} />
                  })}
                </ul>
              </li>
            ))}
            {list.length === 0 && <li className="px-4 py-3 text-sm text-slate-400">Geen materiaal uit de catalogus gevonden.</li>}
          </ul>
          {free && !list.some((g) => g.label.toLowerCase() === free.toLowerCase()) && (
            <button type="button" onClick={() => pick(free)}
              className="flex w-full items-center justify-between gap-3 border-t border-[var(--hairline)] px-4 py-2.5 text-left text-sm hover:bg-slate-800">
              <span>Gebruik <b className="text-slate-100">“{free}”</b></span>
              <span className={freeMatch?.matched ? 'text-slate-400' : 'text-amber-400'}>
                {freeMatch?.matched ? `rekent als ${familyMeta(freeMatch.key).label}` : 'niet herkend: rekent als staal'}
              </span>
            </button>
          )}
        </div>,
        document.body,
      )}
    </div>
  )
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick}
      className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition ${on
        ? 'border-sky-600 bg-sky-500/10 text-sky-300' : 'border-slate-700 text-slate-300 hover:bg-slate-800'}`}>
      {children}
    </button>
  )
}

function Row({ g, rates, active, selected, onHover, onPick }: {
  g: MaterialGrade
  rates: QuotingRates | null
  active: boolean
  selected: boolean
  onHover: () => void
  onPick: () => void
}) {
  const r = rates?.materials[g.family]
  // machinability: time factor 0.75 (plastic) .. 3.8 (titanium) -> easy (full) .. hard (short)
  const ease = r ? Math.max(0.08, Math.min(1, 1.05 - (r.machinability_time_factor - 0.75) / 3.4)) : 0
  return (
    <li role="option" aria-selected={selected}>
      <button type="button" onMouseEnter={onHover} onClick={onPick}
        className={`flex w-full items-center gap-3 px-4 py-2 text-left transition ${active ? 'bg-slate-800' : ''}`}>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-semibold text-slate-100">
            {g.name}{selected && <span className="ml-2 text-sky-400">✓</span>}
          </span>
          <span className="block truncate text-xs text-slate-400">{[g.wnr, g.note].filter(Boolean).join(' · ')}</span>
        </span>
        {r && (
          <span className="hidden w-32 shrink-0 sm:block" title={`bewerkingstijd ×${r.machinability_time_factor} t.o.v. aluminium`}>
            <span className="block text-right text-xs text-slate-400">verspaanbaarheid</span>
            <span className="mt-0.5 block h-1.5 overflow-hidden rounded-full bg-slate-800">
              <span className="block h-full rounded-full" style={{ width: `${ease * 100}%`,
                background: ease > 0.66 ? 'var(--color-emerald-500)' : ease > 0.33 ? 'var(--color-amber-500)' : 'var(--color-rose-500)' }} />
            </span>
          </span>
        )}
      </button>
    </li>
  )
}
