import { useEffect, useState } from 'react'

// "Werkplaats" light (default) / "Grafiet" dark. The choice lives on <html data-theme>; every colour is a CSS
// variable (index.css), so switching is instant. 3D viewports read their colours from the same variables.

export type ThemeName = 'light' | 'dark'
const KEY = 'pts.theme'
const EVENT = 'pts-theme'

function read(): ThemeName {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'dark' ? 'dark' : 'light'
  } catch {
    return 'light'
  }
}

export function applyTheme(t: ThemeName) {
  document.documentElement.dataset.theme = t
  try {
    localStorage.setItem(KEY, t)
  } catch {
    /* private mode */
  }
  window.dispatchEvent(new Event(EVENT))
}

export function initTheme() {
  document.documentElement.dataset.theme = read()
}

export function useTheme(): [ThemeName, (t: ThemeName) => void] {
  const [t, setT] = useState<ThemeName>(read)
  useEffect(() => {
    const on = () => setT(read())
    window.addEventListener(EVENT, on)
    return () => window.removeEventListener(EVENT, on)
  }, [])
  return [t, applyTheme]
}

/** A CSS custom property as resolved right now (e.g. '--viewport-bg'). */
export function cssVar(name: string, fallback = '#888888'): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}
