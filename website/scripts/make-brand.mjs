// Chamfer brand kit generator: one source of truth for the mark, wordmark and lockups.
// Writes SVG + PNG files to ../brand, the website's public/ and the app's frontend/public/.
//   npm run brand
import { mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Resvg } from '@resvg/resvg-js'
import wawoff2 from 'wawoff2'

const here = dirname(fileURLToPath(import.meta.url))
const site = resolve(here, '..')
const repo = resolve(site, '..')
const BRAND = join(repo, 'brand')
const PUB = join(site, 'public')
const APP = join(repo, 'frontend', 'public')

export const C = {
  paper: '#f5f4f1',
  surface: '#ffffff',
  graphite: '#1d2024',
  petrol: '#13767c',
  petrolLight: '#3aaeb3',
  bronze: '#b0862c',
  night: '#151618',
}

// ---------------------------------------------------------------------------------------------------------------
// Mark: a bold "C" built like the wordmark (every corner a 45 degree chamfer, stroke 14 on a 52 grid). The top-left
// chamfer is the freshly machined facet: a petrol band, separated from the graphite body by a hairline gap.
function markShapes(body, facet) {
  return [
    `<path fill="${body}" d="M29.1 6H58V20H26.9L20 26.9V37.1L26.9 44H58V58H21.1L6 42.9V29.1Z"/>`,
    `<path fill="${facet}" d="M21.1 6H26.1L6 26.1V21.1Z"/>`,
  ].join('')
}

// ---------------------------------------------------------------------------------------------------------------
// Wordmark: monoline lowercase drawn on a grid (x-height 20, ascender 30, stroke 5), every curve replaced by a 45
// degree chamfer. Centre-line paths; stroked with butt caps and miter joins.
const SW = 5
const H = 2.5 // half stroke
const K = 5.5 // chamfer leg
const top = 20 + H // x-height centre line
const base = 40 - H
const asc = 10 + H
const LETTERS = {
  c: { w: 19, d: `M19 ${top}H${H + K}L${H} ${top + K}V${base - K}L${H + K} ${base}H19` },
  h: { w: 20, d: `M${H} ${asc - H}V40M${H} ${top + K}L${H + K} ${top}H${20 - H - K}L${20 - H} ${top + K}V40` },
  a: { w: 20, d: `M${20 - H} 40V${top}H${H + K}L${H} ${top + K}V${base - K}L${H + K} ${base}H${20 - H}` },
  m: { w: 32, d: `M${H} 40V${top}H${16 - K}L16 ${top + K}V40M16 ${top + K}L${16 + K} ${top}H${32 - H - K}L${32 - H} ${top + K}V40` },
  f: { w: 15, d: `M${H + 3} 40V${asc + K}L${H + 3 + K} ${asc}H15M0 ${top}H14` },
  e: { w: 20, d: `M${H} 30H${20 - H}V${top + K}L${20 - H - K} ${top}H${H + K}L${H} ${top + K}V${base - K}L${H + K} ${base}H19` },
  r: { w: 15, d: `M${H} 40V${top - H}M${H} ${top + K}L${H + K} ${top}H15` },
}
const GAP = 5

function wordPaths(word, color, x0 = 0, y0 = 0, scale = 1) {
  let x = 0
  const parts = []
  for (const ch of word) {
    const L = LETTERS[ch]
    parts.push(`<path transform="translate(${x} 0)" d="${L.d}"/>`)
    x += L.w + GAP
  }
  const width = x - GAP
  const g = `<g transform="translate(${x0} ${y0}) scale(${scale})" fill="none" stroke="${color}" stroke-width="${SW}" stroke-linecap="butt" stroke-linejoin="miter" stroke-miterlimit="4">${parts.join('')}</g>`
  return { g, width }
}

const svg = (w, h, inner, extra = '') =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}"${extra}>${inner}</svg>\n`

// mark only, 64x64
const mark = (body = C.graphite, facet = C.petrol) => svg(64, 64, markShapes(body, facet))

// wordmark only: glyph box y 10..40 -> crop 8..42
function wordmark(color) {
  const { g, width } = wordPaths('chamfer', color, 2, -8)
  return svg(Math.ceil(width + 4), 34, g)
}

// lockup: mark + wordmark, baseline aligned to the bottom of the mark
function lockup(body, facet, text) {
  const s = 1.45 // wordmark scale against the 64 mark
  const { width } = wordPaths('chamfer', text)
  const x0 = 64 + 14
  // glyph baseline (y=40) on the mark's bottom (58): 58 = y0 + 40*s
  const y0 = 58 - 40 * s
  const { g } = wordPaths('chamfer', text, x0, y0, s)
  return svg(Math.ceil(x0 + width * s + 6), 64, markShapes(body, facet) + g)
}

// app / PWA icon: paper tile, mark at ~62 %
function appIcon(size, pad, bg = C.paper, rounded = true) {
  const s = (size - 2 * pad) / 52 // mark artwork spans 6..58
  const r = rounded ? size * 0.22 : 0
  return svg(size, size,
    `<rect width="${size}" height="${size}" rx="${r}" fill="${bg}"/>` +
    `<g transform="translate(${pad - 6 * s} ${pad - 6 * s}) scale(${s})">${markShapes(C.graphite, C.petrol)}</g>`)
}

// ---------------------------------------------------------------------------------------------------------------
async function fonts() {
  const dir = join(tmpdir(), 'chamfer-brand-fonts')
  mkdirSync(dir, { recursive: true })
  const out = []
  // static instances: resvg does not apply variable-font weights
  for (const [pkg, file] of [
    ['@fontsource/inter', 'inter-latin-400-normal.woff2'],
    ['@fontsource/inter', 'inter-latin-700-normal.woff2'],
  ]) {
    const ttf = await wawoff2.decompress(readFileSync(join(site, 'node_modules', pkg, 'files', file)))
    const p = join(dir, file.replace('.woff2', '.ttf'))
    writeFileSync(p, ttf)
    out.push(p)
  }
  return out
}

function ogImage(lang) {
  const t = {
    en: ['From drawing to first chip.', 'Measured, machined, proven.', 'Drawing  ›  STEP  ›  Fusion CAM  ›  Heidenhain NC, checked against the model.'],
    nl: ['Van tekening tot eerste spaan.', 'Gemeten, gefreesd, gecontroleerd.', 'Tekening  ›  STEP  ›  Fusion CAM  ›  Heidenhain-NC, gecontroleerd tegen het model.'],
  }[lang]
  const s = 2.1
  const { g } = wordPaths('chamfer', C.graphite, 80 + 64 * 1.6 + 26, 92 + 58 * 1.6 - 40 * s, s)
  return svg(1200, 630,
    `<rect width="1200" height="630" fill="${C.paper}"/>` +
    // drawing grid
    `<g stroke="#e4e3df" stroke-width="1">${Array.from({ length: 21 }, (_, i) => `<path d="M${i * 60} 0V630"/>`).join('')}${Array.from({ length: 11 }, (_, i) => `<path d="M0 ${i * 60 + 15}H1200"/>`).join('')}</g>` +
    `<g transform="translate(80 92) scale(1.6) translate(-6 -6)">${markShapes(C.graphite, C.petrol)}</g>` + g +
    `<text x="80" y="330" font-family="Inter" font-size="62" font-weight="700" fill="${C.graphite}" letter-spacing="-1.5">${t[0]}</text>` +
    `<text x="80" y="404" font-family="Inter" font-size="62" font-weight="700" fill="${C.petrol}" letter-spacing="-1.5">${t[1]}</text>` +
    `<text x="80" y="470" font-family="Inter" font-size="26" fill="#3e434a">${t[2]}</text>` +
    `<rect x="0" y="600" width="1200" height="30" fill="${C.graphite}"/>` +
    `<rect x="0" y="600" width="420" height="30" fill="${C.petrol}"/>`)
}

function png(svgText, width, fontFiles, file) {
  const r = new Resvg(svgText, {
    fitTo: { mode: 'width', value: width },
    font: { fontFiles, loadSystemFonts: false, defaultFontFamily: 'Inter' },
    background: 'rgba(0,0,0,0)',
  })
  writeFileSync(file, r.render().asPng())
}

async function main() {
  for (const d of [BRAND, PUB, APP]) mkdirSync(d, { recursive: true })
  const files = {
    'chamfer-mark.svg': mark(),
    'chamfer-mark-inverse.svg': mark(C.paper, C.petrolLight),
    'chamfer-wordmark.svg': wordmark(C.graphite),
    'chamfer-wordmark-inverse.svg': wordmark(C.paper),
    'chamfer-lockup.svg': lockup(C.graphite, C.petrol, C.graphite),
    'chamfer-lockup-inverse.svg': lockup(C.paper, C.petrolLight, C.paper),
    'favicon.svg': mark(),
    'icon.svg': appIcon(512, 92),
    'icon-maskable.svg': appIcon(512, 128, C.paper, false),
    'og-image-en.svg': ogImage('en'),
    'og-image-nl.svg': ogImage('nl'),
  }
  for (const [name, text] of Object.entries(files)) writeFileSync(join(BRAND, name), text)

  const ff = await fonts()
  png(files['icon.svg'], 512, ff, join(BRAND, 'icon-512.png'))
  png(files['icon.svg'], 192, ff, join(BRAND, 'icon-192.png'))
  png(files['icon-maskable.svg'], 512, ff, join(BRAND, 'icon-maskable-512.png'))
  png(appIcon(180, 30, C.paper, false), 180, ff, join(BRAND, 'apple-touch-icon.png'))
  png(files['chamfer-lockup.svg'], 1200, ff, join(BRAND, 'chamfer-lockup.png'))
  png(files['chamfer-lockup-inverse.svg'], 1200, ff, join(BRAND, 'chamfer-lockup-inverse.png'))
  png(files['og-image-en.svg'], 1200, ff, join(BRAND, 'og-image-en.png'))
  png(files['og-image-nl.svg'], 1200, ff, join(BRAND, 'og-image-nl.png'))

  // copies for the website and the app
  const toSite = ['favicon.svg', 'chamfer-mark.svg', 'chamfer-mark-inverse.svg', 'chamfer-wordmark.svg',
    'chamfer-wordmark-inverse.svg', 'chamfer-lockup.svg', 'chamfer-lockup-inverse.svg', 'chamfer-lockup.png',
    'chamfer-lockup-inverse.png', 'icon-512.png', 'icon-192.png', 'apple-touch-icon.png', 'og-image-en.png', 'og-image-nl.png']
  mkdirSync(join(PUB, 'brand'), { recursive: true })
  for (const f of toSite) copyFileSync(join(BRAND, f), join(PUB, 'brand', f))
  copyFileSync(join(BRAND, 'favicon.svg'), join(PUB, 'favicon.svg'))
  copyFileSync(join(BRAND, 'apple-touch-icon.png'), join(PUB, 'apple-touch-icon.png'))
  for (const f of ['icon.svg', 'icon-192.png', 'icon-512.png', 'icon-maskable-512.png', 'apple-touch-icon.png', 'favicon.svg'])
    copyFileSync(join(BRAND, f), join(APP, f))
  console.log('brand kit written:', Object.keys(files).length, 'svg + png renders')
}

await main()
