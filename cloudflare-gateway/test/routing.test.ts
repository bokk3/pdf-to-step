import { describe, expect, it } from 'vitest'
import { routeFor } from '../src/routing'

describe('routeFor (one hostname, public site + private tool)', () => {
  it('serves the public site without auth', () => {
    for (const p of ['/en/', '/en/docs/nc-controle/', '/features/', '/brand/', '/docs/installatie/', '/docs/',
      '/_astro/index.abc123.css', '/shots/flow.webp', '/pagefind/pagefind.js', '/robots.txt', '/favicon.svg',
      '/apple-touch-icon.png', '/sitemap-index.xml']) {
      expect(routeFor(p), p).toBe('public')
    }
  })

  it('splits the root: anonymous = public home, signed in = tool (decided by the caller)', () => {
    expect(routeFor('/')).toBe('root')
  })

  it('has a login route and keeps /auth/* for the API', () => {
    expect(routeFor('/login')).toBe('login')
    expect(routeFor('/login/')).toBe('login')
    expect(routeFor('/auth/login')).toBe('auth')
    expect(routeFor('/auth/logout')).toBe('auth')
    expect(routeFor('/auth/health')).toBe('auth')
  })

  it('sends everything else to the private tool (auth required)', () => {
    for (const p of ['/api/jobs', '/api/cam/health', '/jobs/abc123/spec', '/shopfloor/abc', '/kiosk', '/families',
      '/templates', '/tools', '/batches', '/settings/machines', '/accuracy', '/assets/index-XYZ.js', '/icon.svg',
      '/manifest.webmanifest', '/icon-192.png', '/unknown-thing']) {
      expect(routeFor(p), p).toBe('tool')
    }
  })

  it('does not treat tool paths that merely start like public ones as public', () => {
    expect(routeFor('/enterprise')).toBe('tool')
    expect(routeFor('/docsx')).toBe('tool')
    expect(routeFor('/brandbook')).toBe('tool')
  })
})
