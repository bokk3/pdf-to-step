/**
 * Path routing for one hostname that serves both the public site and the private tool.
 *
 * - `root`   `/`: anonymous visitors get the public home, a signed-in session gets the tool.
 * - `public` marketing pages, docs and static assets: served without auth from the Worker's assets.
 * - `login`  `/login` (alias of `/auth/login`).
 * - `auth`   `/auth/*`: login / logout / health (handled in index.ts).
 * - `tool`   everything else: the private tool, only with a valid session.
 */

export type Route = 'root' | 'public' | 'login' | 'auth' | 'tool'

/** First path segments that belong to the public site (see website/src/pages and the Astro build output). */
const PUBLIC_SEGMENTS = new Set([
  'en',
  'features',
  'brand',
  'docs',
  '_astro',
  'shots',
  'pagefind',
])

/** Root-level files of the public site. The tool has its own icons; these names are shared favicons only. */
const PUBLIC_FILES = new Set(['robots.txt', 'favicon.svg', 'apple-touch-icon.png'])

export function routeFor(pathname: string): Route {
  if (pathname === '/') return 'root'
  if (pathname === '/login' || pathname === '/login/') return 'login'
  if (pathname === '/auth' || pathname.startsWith('/auth/')) return 'auth'
  const [, first = '', second = ''] = pathname.split('/')
  if (PUBLIC_SEGMENTS.has(first)) return 'public'
  if (first.startsWith('sitemap') && first.endsWith('.xml') && !second) return 'public'
  if (!second && PUBLIC_FILES.has(first)) return 'public'
  return 'tool'
}
