/**
 * Cloudflare Worker auth + reverse-proxy gateway for Chamfer (`cad.example.com`).
 *
 * Security properties:
 * 1. Enforces PBKDF2-SHA256 password (+ optional RFC 6238 TOTP) login at the Cloudflare edge.
 * 2. Strongly-consistent per-IP rate limiting via Durable Object (5 failures / 15 min).
 * 3. Signed `__Host-p2s_session` cookie (HttpOnly; Secure; SameSite=Lax; Path=/).
 * 4. Strips client-supplied Tailscale/bridge headers and signs every proxied origin request
 *    with HMAC-SHA256 (`X-Bridge-User`, `X-Bridge-Role`, `X-Bridge-Ts`, `X-Bridge-Sig`),
 *    verified fail-closed by FastAPI on the home laptop.
 * 5. Preserves streaming for multipart uploads, STEP/GLB downloads, and SSE (`text/event-stream`).
 */

import {
  signBridgeRequest,
  signSession,
  verifyPassword,
  verifySession,
  verifyTotp,
  type SessionPayload,
} from './crypto'
import { renderLoginPage, renderOfflinePage } from './loginPage'
import { LoginRateLimiter, type RateLimitResult } from './rateLimiter'
import { routeFor } from './routing'

export { LoginRateLimiter }

export interface Env {
  LOGIN_RATE_LIMITER: DurableObjectNamespace
  /** static public site (website/dist), bound through wrangler.toml [assets] */
  ASSETS: Fetcher
  AUTH_PASSWORD_HASH: string
  AUTH_TOTP_SECRET?: string
  SESSION_SECRET: string
  BRIDGE_SHARED_SECRET: string
  SESSION_TTL_SECONDS?: string
  AUTH_USER_EMAIL?: string
  AUTH_USER_ROLE?: string
}

export const SESSION_COOKIE = '__Host-p2s_session'
const DEFAULT_TTL_S = 12 * 60 * 60 // 12 hours

const STRIP_REQUEST_HEADERS = [
  'tailscale-user-login',
  'tailscale-user-name',
  'tailscale-user-profile-pic',
  'x-bridge-user',
  'x-bridge-role',
  'x-bridge-ts',
  'x-bridge-sig',
  'cf-access-jwt-assertion',
  'cf-access-authenticated-user-email',
]

export function sanitizeNext(raw: string | null | undefined): string {
  if (!raw) return '/'
  const trimmed = raw.trim()
  if (!trimmed.startsWith('/') || trimmed.startsWith('//') || trimmed.startsWith('/\\')) {
    return '/'
  }
  if (trimmed.startsWith('/auth/')) return '/'
  return trimmed
}

export function getCookie(cookieHeader: string | null, name: string): string | null {
  if (!cookieHeader) return null
  for (const part of cookieHeader.split(';')) {
    const eq = part.indexOf('=')
    if (eq <= 0) continue
    if (part.slice(0, eq).trim() === name) {
      return part.slice(eq + 1).trim()
    }
  }
  return null
}

export function stripCookie(cookieHeader: string | null, name: string): string | null {
  if (!cookieHeader) return null
  const kept = cookieHeader
    .split(';')
    .map((p) => p.trim())
    .filter((p) => {
      const eq = p.indexOf('=')
      return eq > 0 && p.slice(0, eq).trim() !== name
    })
  return kept.length > 0 ? kept.join('; ') : null
}

export function isSameOriginPost(request: Request, url: URL): boolean {
  const secFetchSite = request.headers.get('sec-fetch-site')
  if (secFetchSite && secFetchSite !== 'same-origin' && secFetchSite !== 'none') {
    return false
  }
  const origin = request.headers.get('origin')
  if (origin) {
    if (origin === url.origin) return true
    // Privacy-hardened browsers / extensions may strip Origin to "null" on form POSTs;
    // only accept that when the browser explicitly attests `Sec-Fetch-Site: same-origin`.
    if (origin === 'null' && secFetchSite === 'same-origin') return true
    return false
  }
  const referer = request.headers.get('referer')
  if (referer) {
    try {
      return new URL(referer).origin === url.origin
    } catch {
      return false
    }
  }
  return true
}

function buildCookieHeader(value: string, maxAgeSec: number): string {
  return `${SESSION_COOKIE}=${value}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${maxAgeSec}`
}

function withSecurityHeaders(headers: Headers): Headers {
  headers.set('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
  headers.set('X-Content-Type-Options', 'nosniff')
  // `same-origin` keeps cross-origin referrers hidden while ensuring browsers send the
  // real `Origin` header (instead of `Origin: null`) on same-origin login/logout POSTs.
  headers.set('Referrer-Policy', 'same-origin')
  headers.set('X-Frame-Options', 'SAMEORIGIN')
  return headers
}

function htmlResponse(html: string, status = 200, extraHeaders?: Record<string, string>): Response {
  const headers = withSecurityHeaders(
    new Headers({
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      ...extraHeaders,
    }),
  )
  return new Response(html, { status, headers })
}

function parseRole(raw: string | undefined): SessionPayload['role'] {
  const v = (raw ?? '').trim().toLowerCase()
  if (v === 'operator' || v === 'engineer' || v === 'admin') return v
  return 'engineer'
}

function parseTtl(raw: string | undefined): number {
  const n = Number(raw)
  if (Number.isFinite(n) && n >= 300 && n <= 7 * 24 * 3600) return Math.floor(n)
  return DEFAULT_TTL_S
}

async function callRateLimiter(env: Env, ip: string, action: 'check' | 'fail' | 'reset'): Promise<RateLimitResult> {
  const id = env.LOGIN_RATE_LIMITER.idFromName(`ip:${ip}`)
  const stub = env.LOGIN_RATE_LIMITER.get(id)
  const resp = await stub.fetch(`https://rate-limiter/${action}`, { method: 'POST' })
  return (await resp.json()) as RateLimitResult
}

function isConfigReady(env: Env): boolean {
  return Boolean(env.AUTH_PASSWORD_HASH?.trim() && env.SESSION_SECRET?.trim() && env.BRIDGE_SHARED_SECRET?.trim())
}

async function handleLoginGet(request: Request, url: URL, env: Env): Promise<Response> {
  const next = sanitizeNext(url.searchParams.get('next'))
  const token = getCookie(request.headers.get('cookie'), SESSION_COOKIE)
  if (token && env.SESSION_SECRET) {
    const session = await verifySession(token, env.SESSION_SECRET)
    if (session) {
      return new Response(null, { status: 302, headers: withSecurityHeaders(new Headers({ Location: next })) })
    }
  }
  return htmlResponse(renderLoginPage({ next, totpRequired: Boolean(env.AUTH_TOTP_SECRET?.trim()) }))
}

async function handleLoginPost(request: Request, url: URL, env: Env): Promise<Response> {
  if (!isSameOriginPost(request, url)) {
    return htmlResponse(
      renderLoginPage({
        next: '/',
        totpRequired: Boolean(env.AUTH_TOTP_SECRET?.trim()),
        error: 'Ongeldige herkomst van het inlogverzoek (CSRF-beveiliging).',
      }),
      403,
    )
  }

  const clientIp = request.headers.get('cf-connecting-ip') || 'unknown'
  const totpSecret = env.AUTH_TOTP_SECRET?.trim() || ''
  const totpRequired = Boolean(totpSecret)

  const form = await request.formData()
  const password = String(form.get('password') ?? '')
  const totp = String(form.get('totp') ?? '')
  const next = sanitizeNext(String(form.get('next') ?? '/'))

  const preCheck = await callRateLimiter(env, clientIp, 'check')
  if (!preCheck.allowed) {
    const mins = Math.ceil(preCheck.retryAfterSec / 60)
    return htmlResponse(
      renderLoginPage({
        next,
        totpRequired,
        error: `Te veel mislukte inlogpogingen. Probeer het over ${mins} minuut/minuten opnieuw.`,
      }),
      429,
      { 'Retry-After': String(preCheck.retryAfterSec) },
    )
  }

  const passwordOk = await verifyPassword(password, env.AUTH_PASSWORD_HASH)
  const totpOk = totpRequired ? await verifyTotp(totpSecret, totp) : true

  if (!passwordOk || !totpOk) {
    const afterFail = await callRateLimiter(env, clientIp, 'fail')
    const status = afterFail.allowed ? 401 : 429
    const msg = afterFail.allowed
      ? `Onjuiste inloggegevens (nog ${afterFail.remaining} poging(en) over).`
      : `Te veel mislukte inlogpogingen. Geblokkeerd voor ${Math.ceil(afterFail.retryAfterSec / 60)} min.`
    return htmlResponse(
      renderLoginPage({ next, totpRequired, error: msg }),
      status,
      afterFail.allowed ? undefined : { 'Retry-After': String(afterFail.retryAfterSec) },
    )
  }

  await callRateLimiter(env, clientIp, 'reset')

  const ttl = parseTtl(env.SESSION_TTL_SECONDS)
  const nowSec = Math.floor(Date.now() / 1000)
  const sessionToken = await signSession(
    {
      sub: (env.AUTH_USER_EMAIL || 'operator@example.com').trim(),
      role: parseRole(env.AUTH_USER_ROLE),
      iat: nowSec,
      exp: nowSec + ttl,
      v: 1,
    },
    env.SESSION_SECRET,
  )

  const headers = withSecurityHeaders(
    new Headers({
      Location: next,
      'Set-Cookie': buildCookieHeader(sessionToken, ttl),
      'Cache-Control': 'no-store',
    }),
  )
  return new Response(null, { status: 302, headers })
}

function handleLogoutPost(request: Request, url: URL): Response {
  if (!isSameOriginPost(request, url)) {
    return new Response('Forbidden', { status: 403 })
  }
  const headers = withSecurityHeaders(
    new Headers({
      Location: '/auth/login',
      'Set-Cookie': buildCookieHeader('', 0),
      'Cache-Control': 'no-store',
    }),
  )
  return new Response(null, { status: 302, headers })
}

async function proxyToOrigin(request: Request, url: URL, env: Env, session: SessionPayload): Promise<Response> {
  const headers = new Headers(request.headers)
  for (const name of STRIP_REQUEST_HEADERS) {
    headers.delete(name)
  }
  const filteredCookie = stripCookie(headers.get('cookie'), SESSION_COOKIE)
  if (filteredCookie) {
    headers.set('cookie', filteredCookie)
  } else {
    headers.delete('cookie')
  }

  const ts = String(Math.floor(Date.now() / 1000))
  const pathAndQuery = `${url.pathname}${url.search}`
  const sig = await signBridgeRequest(env.BRIDGE_SHARED_SECRET, ts, request.method, pathAndQuery, session.sub)

  headers.set('X-Bridge-User', session.sub)
  headers.set('X-Bridge-Role', session.role)
  headers.set('X-Bridge-Ts', ts)
  headers.set('X-Bridge-Sig', sig)

  const hasBody = request.method !== 'GET' && request.method !== 'HEAD'
  let upstream: Response
  try {
    upstream = await fetch(request.url, {
      method: request.method,
      headers,
      body: hasBody ? request.body : undefined,
      redirect: 'manual',
    })
  } catch {
    if (url.pathname.startsWith('/api/')) {
      return Response.json(
        { detail: 'Thuis-server (Chamfer) is tijdelijk niet bereikbaar via de tunnel.' },
        { status: 503, headers: withSecurityHeaders(new Headers()) },
      )
    }
    return htmlResponse(renderOfflinePage(pathAndQuery), 503)
  }

  // Cloudflare returns 530 (error 1033) or 502/504 when the cloudflared tunnel is disconnected
  if (upstream.status === 530 || upstream.status === 502 || upstream.status === 504) {
    if (url.pathname.startsWith('/api/')) {
      return Response.json(
        { detail: 'Thuis-server (Chamfer) is tijdelijk offline of herstart.' },
        { status: 503, headers: withSecurityHeaders(new Headers()) },
      )
    }
    return htmlResponse(renderOfflinePage(pathAndQuery), 503)
  }

  const outHeaders = withSecurityHeaders(new Headers(upstream.headers))
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: outHeaders,
  })
}

/** Public site: no auth. Anonymous `/` is the marketing home; responses are never shared between cookies. */
async function serveSite(request: Request, url: URL, env: Env, pathname = url.pathname): Promise<Response> {
  const target = pathname === url.pathname ? request : new Request(new URL(pathname, url), request)
  const upstream = await env.ASSETS.fetch(target)
  const headers = withSecurityHeaders(new Headers(upstream.headers))
  if (pathname === '/') {
    headers.set('Cache-Control', 'private, no-cache')
    headers.append('Vary', 'Cookie')
  }
  return new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers })
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url)
    const route = routeFor(url.pathname)

    if (url.pathname === '/auth/health') {
      return Response.json(
        {
          ok: true,
          service: 'pdf-to-step-gateway',
          configured: isConfigReady(env),
          totp_enabled: Boolean(env.AUTH_TOTP_SECRET?.trim()),
        },
        { headers: withSecurityHeaders(new Headers({ 'Cache-Control': 'no-store' })) },
      )
    }

    if (route === 'public') {
      return serveSite(request, url, env)
    }

    if (route === 'login') {
      if (request.method === 'GET') return handleLoginGet(request, url, env)
      if (request.method === 'POST') return handleLoginPost(request, url, env)
      return new Response('Method Not Allowed', { status: 405 })
    }

    if (!isConfigReady(env)) {
      if (route === 'root') return serveSite(request, url, env, '/')
      return htmlResponse(
        renderLoginPage({
          next: '/',
          totpRequired: false,
          error: 'Gateway is nog niet volledig geconfigureerd (Wrangler secrets ontbreken).',
        }),
        503,
      )
    }

    if (url.pathname === '/auth/login') {
      if (request.method === 'GET') return handleLoginGet(request, url, env)
      if (request.method === 'POST') return handleLoginPost(request, url, env)
      return new Response('Method Not Allowed', { status: 405 })
    }

    if (url.pathname === '/auth/logout') {
      if (request.method === 'POST') return handleLogoutPost(request, url)
      return new Response('Method Not Allowed', { status: 405 })
    }

    const token = getCookie(request.headers.get('cookie'), SESSION_COOKIE)
    const session = token ? await verifySession(token, env.SESSION_SECRET) : null
    if (route === 'root' && !session) {
      return serveSite(request, url, env, '/')
    }
    if (!session) {
      if (url.pathname.startsWith('/api/')) {
        return Response.json(
          { detail: 'Niet ingelogd. Log opnieuw in via /auth/login.' },
          { status: 401, headers: withSecurityHeaders(new Headers({ 'Cache-Control': 'no-store' })) },
        )
      }
      const next = sanitizeNext(`${url.pathname}${url.search}`)
      return new Response(null, {
        status: 302,
        headers: withSecurityHeaders(
          new Headers({
            Location: `/login?next=${encodeURIComponent(next)}`,
            'Cache-Control': 'no-store',
          }),
        ),
      })
    }

    const proxied = await proxyToOrigin(request, url, env, session)
    if (route !== 'root') return proxied
    const headers = new Headers(proxied.headers)
    headers.set('Cache-Control', 'private, no-cache')
    headers.append('Vary', 'Cookie')
    return new Response(proxied.body, { status: proxied.status, statusText: proxied.statusText, headers })
  },
}
