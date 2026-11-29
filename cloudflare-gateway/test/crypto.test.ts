import { describe, expect, it } from 'vitest'
import {
  generateTotp,
  hashPassword,
  signBridgeRequest,
  signSession,
  verifyPassword,
  verifySession,
  verifyTotp,
} from '../src/crypto'
import { getCookie, isSameOriginPost, sanitizeNext, stripCookie } from '../src/index'

describe('password hashing (PBKDF2-SHA256)', () => {
  it('verifies matching password and rejects wrong password', async () => {
    const stored = await hashPassword('SuperSterkWachtwoord!2026', 100_000)
    expect(stored.startsWith('pbkdf2_sha256$100000$')).toBe(true)
    expect(await verifyPassword('SuperSterkWachtwoord!2026', stored)).toBe(true)
    expect(await verifyPassword('FoutWachtwoord', stored)).toBe(false)
    expect(await verifyPassword('', stored)).toBe(false)
  })

  it('rejects malformed or out-of-range hashes', async () => {
    expect(await verifyPassword('abc', 'plain$100000$aa$bb')).toBe(false)
    expect(await verifyPassword('abc', 'pbkdf2_sha256$999999$aa$bb')).toBe(false)
  })
})

describe('TOTP (RFC 6238)', () => {
  // RFC 6238 SHA-1 test secret ASCII "12345678901234567890" -> Base32 GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
  const RFC_SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'

  it('matches RFC 6238 vector at t=59s (step 1)', async () => {
    const code = await generateTotp(RFC_SECRET, 1)
    expect(code).toBe('287082')
    expect(await verifyTotp(RFC_SECRET, '287082', 59_000, 0)).toBe(true)
    expect(await verifyTotp(RFC_SECRET, '000000', 59_000, 0)).toBe(false)
  })

  it('accepts +/-1 step clock drift', async () => {
    const codeStep10 = await generateTotp(RFC_SECRET, 10)
    expect(await verifyTotp(RFC_SECRET, codeStep10, 11 * 30_000, 1)).toBe(true)
    expect(await verifyTotp(RFC_SECRET, codeStep10, 12 * 30_000, 1)).toBe(false)
  })
})

describe('session tokens', () => {
  const SECRET = 'a'.repeat(64)

  it('signs, verifies, rejects tampering and expiry', async () => {
    const token = await signSession(
      { sub: 'operator@example.com', role: 'engineer', iat: 1_700_000_000, exp: 1_700_010_000, v: 1 },
      SECRET,
    )
    const ok = await verifySession(token, SECRET, 1_700_000_500)
    expect(ok?.sub).toBe('operator@example.com')
    expect(ok?.role).toBe('engineer')

    // Expired
    expect(await verifySession(token, SECRET, 1_700_010_001)).toBeNull()
    // Wrong secret (kill switch)
    expect(await verifySession(token, 'b'.repeat(64), 1_700_000_500)).toBeNull()
    // Tampered signature
    expect(await verifySession(token.slice(0, -1) + (token.endsWith('A') ? 'B' : 'A'), SECRET, 1_700_000_500)).toBeNull()
  })
})

describe('bridge HMAC signing', () => {
  it('produces deterministic lowercase 64-char hex HMAC-SHA256', async () => {
    const sig = await signBridgeRequest('my-shared-secret', '1732800000', 'get', '/api/jobs?limit=10', 'operator@example.com')
    expect(sig).toMatch(/^[0-9a-f]{64}$/)
    const sigUpper = await signBridgeRequest('my-shared-secret', '1732800000', 'GET', '/api/jobs?limit=10', 'operator@example.com')
    expect(sig).toBe(sigUpper)
  })
})

describe('routing and cookie helpers', () => {
  it('blocks open redirects in sanitizeNext', () => {
    expect(sanitizeNext('/batches/b123')).toBe('/batches/b123')
    expect(sanitizeNext('https://evil.com')).toBe('/')
    expect(sanitizeNext('//evil.com')).toBe('/')
    expect(sanitizeNext('/\\evil.com')).toBe('/')
    expect(sanitizeNext('/auth/logout')).toBe('/')
  })

  it('extracts and strips session cookie cleanly', () => {
    const raw = 'foo=bar; __Host-p2s_session=tok.sig; theme=dark'
    expect(getCookie(raw, '__Host-p2s_session')).toBe('tok.sig')
    expect(stripCookie(raw, '__Host-p2s_session')).toBe('foo=bar; theme=dark')
    expect(stripCookie('__Host-p2s_session=tok.sig', '__Host-p2s_session')).toBeNull()
  })

  it('checks same-origin POST headers', () => {
    const url = new URL('https://cad.example.com/auth/login')
    expect(isSameOriginPost(new Request(url, { method: 'POST', headers: { Origin: 'https://cad.example.com' } }), url)).toBe(true)
    expect(isSameOriginPost(new Request(url, { method: 'POST', headers: { Origin: 'https://evil.example' } }), url)).toBe(false)
    expect(isSameOriginPost(new Request(url, { method: 'POST', headers: { 'Sec-Fetch-Site': 'cross-site' } }), url)).toBe(false)
    // Privacy-stripped Origin: null is accepted only with browser-attested Sec-Fetch-Site: same-origin
    expect(
      isSameOriginPost(new Request(url, { method: 'POST', headers: { Origin: 'null', 'Sec-Fetch-Site': 'same-origin' } }), url),
    ).toBe(true)
    expect(
      isSameOriginPost(new Request(url, { method: 'POST', headers: { Origin: 'null', 'Sec-Fetch-Site': 'cross-site' } }), url),
    ).toBe(false)
    expect(isSameOriginPost(new Request(url, { method: 'POST', headers: { Origin: 'null' } }), url)).toBe(false)
  })
})
