import { useEffect, useRef, useState, type ReactNode } from 'react'

/**
 * Small dropdown menu. The panel stays mounted (hidden when closed) so dialogs opened from a menu item keep
 * living while the menu is open; a click outside or Escape closes it.
 */
export default function Menu({ label, children, align = 'right', title, primary = false }: {
  label: ReactNode
  children: ReactNode
  align?: 'left' | 'right'
  title?: string
  primary?: boolean
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false)
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])
  return (
    <div ref={ref} className="relative">
      <button className={`btn ${primary ? 'btn-primary' : ''}`} aria-haspopup="menu" aria-expanded={open} title={title}
        onClick={() => setOpen((o) => !o)}>
        {label} <span aria-hidden className="text-[10px] opacity-70">▾</span>
      </button>
      <div role="menu" className={`${open ? 'flex' : 'hidden'} absolute z-40 mt-1 min-w-[230px] flex-col gap-1 rounded-lg border border-slate-700 bg-slate-900 p-1.5 shadow-2xl ${align === 'right' ? 'right-0' : 'left-0'} [&>.btn]:w-full [&>.btn]:justify-start [&>form>.btn]:w-full [&>form>.btn]:justify-start`}>
        {children}
      </div>
    </div>
  )
}

/** Thin labelled separator inside a Menu. */
export function MenuLabel({ children }: { children: ReactNode }) {
  return <div className="px-2 pb-0.5 pt-1.5 text-[10px] font-semibold uppercase tracking-wide text-slate-500">{children}</div>
}
