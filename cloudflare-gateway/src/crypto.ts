/**
 * Pure Web Crypto utilities for Cloudflare Workers (and Node 20+ tests):
 * - PBKDF2-SHA256 password verification (max 100,000 iterations in CF Workers)
 * - RFC 6238 TOTP (HMAC-SHA1, 30s period, 6 digits, +/-1 window)
 * - HMAC-SHA256 signed session tokens
 * - HMAC-SHA256 signed origin bridge headers (verified by FastAPI)
 */

const encoder = new TextEncoder()
const decoder = new TextDecoder()

export interface SessionPayload {
  sub: string
  role: 'operator' | 'engineer' | 'admin'
  iat: number
  exp: number
  v: 1
}

export function timingSafeEqual(a: Uint8Array, b: Uint8Array): boolean {
  if (a.byteLength !== b.byteLength) return false
  const subtle = crypto.subtle as SubtleCrypto & {
    timingSafeEqual?: (left: BufferSource, right: BufferSource) => boolean
  }
  if (typeof subtle.timingSafeEqual === 'function') {
    return subtle.timingSafeEqual(a, b)
  }
  let diff = 0
  for (let i = 0; i < a.byteLength; i++) {
    diff |= a[i] ^ b[i]
  }
  return diff === 0
}

export function toHex(bytes: Uint8Array): string {
  let out = ''
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i].toString(16).padStart(2, '0')
  }
  return out
}

export function base64Encode(bytes: Uint8Array): string {
  let binary = ''
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i])
  }
  return btoa(binary)
}

export function base64Decode(b64: string): Uint8Array {
  const binary = atob(b64)
  const out = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i)
  }
  return out
}

export function base64UrlEncode(bytes: Uint8Array): string {
  return base64Encode(bytes).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export function base64UrlDecode(b64url: string): Uint8Array {
  const padded = b64url.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (b64url.length % 4)) % 4)
  return base64Decode(padded)
}

export async function hashPassword(password: string, iterations = 100_000, salt?: Uint8Array): Promise<string> {
  if (iterations < 10_000 || iterations > 100_000) {
    throw new Error('PBKDF2 iterations must be between 10,000 and 100,000 for Cloudflare Workers')
  }
  const actualSalt = salt ? new Uint8Array(salt) : crypto.getRandomValues(new Uint8Array(16))
  const keyMaterial = await crypto.subtle.importKey('raw', encoder.encode(password), 'PBKDF2', false, ['deriveBits'])
  const derived = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', hash: 'SHA-256', salt: actualSalt, iterations },
    keyMaterial,
    256,
  )
  return `pbkdf2_sha256$${iterations}$${base64Encode(actualSalt)}$${base64Encode(new Uint8Array(derived))}`
}

export async function verifyPassword(password: string, storedHash: string): Promise<boolean> {
  if (!password || !storedHash) return false
  const parts = storedHash.trim().split('$')
  if (parts.length !== 4 || parts[0] !== 'pbkdf2_sha256') return false
  const iterations = Number(parts[1])
  if (!Number.isInteger(iterations) || iterations < 10_000 || iterations > 100_000) return false
  let salt: Uint8Array
  let expected: Uint8Array
  try {
    salt = base64Decode(parts[2])
    expected = base64Decode(parts[3])
  } catch {
    return false
  }
  if (salt.byteLength < 8 || expected.byteLength !== 32) return false
  const keyMaterial = await crypto.subtle.importKey('raw', encoder.encode(password), 'PBKDF2', false, ['deriveBits'])
  const derived = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', hash: 'SHA-256', salt: new Uint8Array(salt), iterations },
    keyMaterial,
    256,
  )
  return timingSafeEqual(new Uint8Array(derived), expected)
}

export function base32Decode(input: string): Uint8Array {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  const clean = input.toUpperCase().replace(/[\s=-]+/g, '')
  let bits = 0
  let value = 0
  const out: number[] = []
  for (let i = 0; i < clean.length; i++) {
    const idx = alphabet.indexOf(clean[i])
    if (idx === -1) throw new Error(`Invalid Base32 character: ${clean[i]}`)
    value = (value << 5) | idx
    bits += 5
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 0xff)
      bits -= 8
    }
  }
  return new Uint8Array(out)
}

export async function generateTotp(secretBase32: string, counter: number): Promise<string> {
  const keyBytes = base32Decode(secretBase32)
  const key = await crypto.subtle.importKey(
    'raw',
    new Uint8Array(keyBytes),
    { name: 'HMAC', hash: 'SHA-1' },
    false,
    ['sign'],
  )
  const msg = new Uint8Array(8)
  let c = counter
  for (let i = 7; i >= 0; i--) {
    msg[i] = c & 0xff
    c = Math.floor(c / 256)
  }
  const hmac = new Uint8Array(await crypto.subtle.sign('HMAC', key, msg))
  const offset = hmac[hmac.length - 1] & 0x0f
  const binCode =
    ((hmac[offset] & 0x7f) << 24) |
    ((hmac[offset + 1] & 0xff) << 16) |
    ((hmac[offset + 2] & 0xff) << 8) |
    (hmac[offset + 3] & 0xff)
  return (binCode % 1_000_000).toString().padStart(6, '0')
}

export async function verifyTotp(
  secretBase32: string,
  code: string,
  nowMs = Date.now(),
  window = 1,
): Promise<boolean> {
  const clean = code.replace(/\s+/g, '')
  if (!/^\d{6}$/.test(clean) || !secretBase32.trim()) return false
  const step = Math.floor(nowMs / 1000 / 30)
  const submitted = encoder.encode(clean)
  let matched = false
  for (let delta = -window; delta <= window; delta++) {
    const expected = await generateTotp(secretBase32, step + delta)
    if (timingSafeEqual(submitted, encoder.encode(expected))) {
      matched = true
    }
  }
  return matched
}

async function hmacSha256(secret: string, message: string): Promise<Uint8Array> {
  const key = await crypto.subtle.importKey(
    'raw',
    encoder.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  )
  const sig = await crypto.subtle.sign('HMAC', key, encoder.encode(message))
  return new Uint8Array(sig)
}

export async function signSession(payload: SessionPayload, secret: string): Promise<string> {
  const body = base64UrlEncode(encoder.encode(JSON.stringify(payload)))
  const sig = base64UrlEncode(await hmacSha256(secret, body))
  return `${body}.${sig}`
}

export async function verifySession(
  token: string,
  secret: string,
  nowSec = Math.floor(Date.now() / 1000),
): Promise<SessionPayload | null> {
  if (!token || !secret) return null
  const dot = token.indexOf('.')
  if (dot <= 0 || dot !== token.lastIndexOf('.')) return null
  const body = token.slice(0, dot)
  const sigPart = token.slice(dot + 1)
  if (!body || !sigPart) return null

  let actualSig: Uint8Array
  try {
    actualSig = base64UrlDecode(sigPart)
  } catch {
    return null
  }
  const expectedSig = await hmacSha256(secret, body)
  if (!timingSafeEqual(actualSig, expectedSig)) return null

  try {
    const parsed = JSON.parse(decoder.decode(base64UrlDecode(body))) as Partial<SessionPayload>
    if (
      parsed.v !== 1 ||
      typeof parsed.sub !== 'string' ||
      !parsed.sub ||
      (parsed.role !== 'operator' && parsed.role !== 'engineer' && parsed.role !== 'admin') ||
      typeof parsed.iat !== 'number' ||
      typeof parsed.exp !== 'number'
    ) {
      return null
    }
    if (nowSec >= parsed.exp || nowSec < parsed.iat - 60) {
      return null
    }
    return parsed as SessionPayload
  } catch {
    return null
  }
}

/**
 * Canonical bridge signature shared with FastAPI (`backend/app/auth_bridge.py`).
 * Format: HMAC-SHA256(secret, `${ts}.${METHOD}.${pathAndQuery}.${user}`) as lowercase hex.
 */
export async function signBridgeRequest(
  secret: string,
  ts: string,
  method: string,
  pathAndQuery: string,
  user: string,
): Promise<string> {
  const canonical = `${ts}.${method.toUpperCase()}.${pathAndQuery}.${user}`
  return toHex(await hmacSha256(secret, canonical))
}
