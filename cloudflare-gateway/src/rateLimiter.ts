/**
 * Per-IP brute-force protection backed by a strongly consistent Durable Object.
 * Allows at most MAX_FAILURES failed login attempts within a rolling WINDOW_MS window.
 */

const WINDOW_MS = 15 * 60 * 1000 // 15 minutes
const MAX_FAILURES = 5
const STORAGE_KEY = 'failures'

export interface RateLimitResult {
  allowed: boolean
  remaining: number
  retryAfterSec: number
}

export class LoginRateLimiter {
  private readonly state: DurableObjectState

  constructor(state: DurableObjectState) {
    this.state = state
  }

  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url)
    const now = Date.now()
    const cutoff = now - WINDOW_MS

    if (url.pathname === '/reset') {
      await this.state.storage.delete(STORAGE_KEY)
      const res: RateLimitResult = { allowed: true, remaining: MAX_FAILURES, retryAfterSec: 0 }
      return Response.json(res)
    }

    const stored = (await this.state.storage.get<number[]>(STORAGE_KEY)) ?? []
    const recent = stored.filter((ts) => ts > cutoff)

    if (url.pathname === '/fail') {
      recent.push(now)
      await this.state.storage.put(STORAGE_KEY, recent)
    } else if (recent.length !== stored.length) {
      await this.state.storage.put(STORAGE_KEY, recent)
    }

    const blocked = recent.length >= MAX_FAILURES
    const oldest = recent.length > 0 ? recent[0] : now
    const retryAfterSec = blocked ? Math.max(1, Math.ceil((oldest + WINDOW_MS - now) / 1000)) : 0
    const res: RateLimitResult = {
      allowed: !blocked,
      remaining: Math.max(0, MAX_FAILURES - recent.length),
      retryAfterSec,
    }
    return Response.json(res)
  }
}
