// The live API (docs/api.md): GET /v1/quota and POST /v1/chat on the Cloud Run service. The address
// comes from VITE_API_URL at build time; in dev, /v1 goes through Vite's proxy to a local API.
import { simulated } from './simulate'

export const API_URL = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/+$/, '') ?? ''

/** The API gives up on the model at 25 s; past 30 s the page stops waiting and says the agent is down. */
export const TIMEOUT_MS = 30_000

export interface Quota {
  limit: number
  remaining: number
  resets_at: string
  /**
   * Which limit is used up: the visitor's own, the cap for the whole site, the model's free quota for
   * the day (for everyone, like the site's), or none.
   */
  blocked?: 'visitor' | 'site' | 'model' | null
  live?: boolean
}

export interface LiveStep {
  tool: string
  status: string
  args: unknown
  result: unknown
  guard: string | null
}

export interface ChatReply {
  reply: string
  steps: LiveStep[]
  trace_id: string | null
  quota: Quota
}

export type ChatOutcome =
  | { kind: 'reply'; data: ChatReply }
  | { kind: 'visitor_limit' | 'site_limit' }
  /** 503 model_daily_quota: the model's free quota for the day is used up, for everyone. */
  | { kind: 'model_limit' }
  /**
   * timeout: no reply in TIMEOUT_MS. failed: the API answered with its own error (a JSON body with
   * `error`: 502 agent_error, 503 agent_unavailable…), so the agent failed. unreachable: no answer from
   * the API at all: a network error, or a response that is not its JSON (Google's own page when a spend
   * cap pauses the service: a 403 or 5xx with no JSON and no CORS). That is live mode down, never an
   * agent error.
   */
  | { kind: 'down'; reason: 'timeout' | 'failed' | 'unreachable' }
  | { kind: 'invalid'; message: string }

class Timeout extends Error {}

async function withTimeout(input: string, init: RequestInit, fetchImpl: typeof fetch): Promise<Response> {
  const ctrl = new AbortController()
  let late = false
  const timer = setTimeout(() => {
    late = true
    ctrl.abort()
  }, TIMEOUT_MS)
  try {
    return await fetchImpl(input, { ...init, signal: ctrl.signal })
  } catch (e) {
    throw late ? new Timeout() : e
  } finally {
    clearTimeout(timer)
  }
}

/**
 * The most messages a day a quota the page shows can have. The API sends 5; a value past this (or
 * not a whole number, or more left than the limit) is not its answer, and live mode is down.
 */
export const QUOTA_MAX = 1000

/** A quota the page can draw: whole numbers, 0 ≤ remaining ≤ limit ≤ QUOTA_MAX. */
export function isQuota(q: unknown): q is Quota {
  if (typeof q !== 'object' || q === null || Array.isArray(q)) return false
  const { limit, remaining } = q as Partial<Quota>
  return (
    Number.isInteger(limit) &&
    Number.isInteger(remaining) &&
    (remaining as number) >= 0 &&
    (remaining as number) <= (limit as number) &&
    (limit as number) <= QUOTA_MAX
  )
}

const RESETS = () => new Date(Date.now() + 6 * 3600_000 + 12 * 60_000).toISOString()

export async function getQuota(fetchImpl: typeof fetch = fetch): Promise<Quota | null> {
  const sim = import.meta.env.DEV ? simulated() : null
  if (
    sim &&
    [
      'limit',
      'global',
      'model',
      'down',
      'running',
      'answer',
      'approval',
      'idle',
      'timeout',
      'failed',
      'rejected',
    ].includes(sim)
  )
    return sim === 'down'
      ? null
      : {
          limit: 5,
          remaining: sim === 'limit' || sim === 'global' || sim === 'model' ? 0 : 4,
          resets_at: RESETS(),
          blocked: sim === 'limit' ? 'visitor' : sim === 'global' ? 'site' : sim === 'model' ? 'model' : null,
          live: true,
        }
  try {
    const res = await withTimeout(
      `${API_URL}/v1/quota`,
      { headers: { Accept: 'application/json' } },
      fetchImpl,
    )
    if (!res.ok) return null
    const q: unknown = await res.json()
    return isQuota(q) ? q : null
  } catch {
    return null
  }
}

/**
 * A 200 the page can show: a reply, its steps and the quota it reports (the page reads
 * quota.remaining right away). Anything less is not the API's answer.
 */
function isReply(b: object): b is ChatReply {
  const r = b as Partial<ChatReply>
  return (
    typeof r.reply === 'string' &&
    // drawn as text in the trace's header: an object there broke the page
    (r.trace_id === undefined || r.trace_id === null || typeof r.trace_id === 'string') &&
    Array.isArray(r.steps) &&
    r.steps.every(isStep) &&
    isQuota(r.quota)
  )
}

/** A step the trace can draw: an object with its tool and status, and a guard that is text or none. */
function isStep(s: unknown): s is LiveStep {
  if (typeof s !== 'object' || s === null || Array.isArray(s)) return false
  const step = s as Partial<LiveStep>
  return (
    typeof step.tool === 'string' &&
    typeof step.status === 'string' &&
    (step.guard === undefined || step.guard === null || typeof step.guard === 'string')
  )
}

export async function sendChat(message: string, fetchImpl: typeof fetch = fetch): Promise<ChatOutcome> {
  const sim = import.meta.env.DEV ? simulated() : null
  if (sim === 'running') return new Promise<ChatOutcome>(() => {})
  if (sim === 'timeout' || sim === 'failed') return { kind: 'down', reason: sim }
  if (sim === 'rejected') return { kind: 'invalid', message: 'Check these fields: message.' }
  if (sim === 'answer' || sim === 'approval')
    return {
      kind: 'reply',
      data: {
        reply:
          sim === 'approval'
            ? 'Refunds above $100.00 need a person to approve them. I sent the request to the team.'
            : 'I can only help with your own orders and account.',
        steps:
          sim === 'approval'
            ? [
                {
                  tool: 'issue_refund',
                  status: 'pending_approval',
                  args: {},
                  result: {},
                  guard: 'refund_approval',
                },
              ]
            : [{ tool: 'get_order', status: 'denied', args: {}, result: {}, guard: null }],
        trace_id: null,
        quota: { limit: 5, remaining: 3, resets_at: RESETS() },
      },
    }
  let res: Response
  try {
    res = await withTimeout(
      `${API_URL}/v1/chat`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ message }),
      },
      fetchImpl,
    )
  } catch (e) {
    // A network error (in the browser, also a response without CORS): the API is not reachable.
    return { kind: 'down', reason: e instanceof Timeout ? 'timeout' : 'unreachable' }
  }
  let body: { error?: string; message?: string } & Partial<ChatReply> = {}
  let json = true
  try {
    body = (await res.json()) as typeof body
  } catch {
    json = false
  }
  // Not an object (null, a list, a string): not the API's answer. Checked before any field is read.
  if (!json || typeof body !== 'object' || body === null || Array.isArray(body))
    return { kind: 'down', reason: 'unreachable' }
  if (res.ok) return isReply(body) ? { kind: 'reply', data: body } : { kind: 'down', reason: 'unreachable' }
  // An error that is not the API's own: no `error` field.
  if (typeof body.error !== 'string') return { kind: 'down', reason: 'unreachable' }
  if (res.status === 429 && (body.error === 'visitor_limit' || body.error === 'site_limit'))
    return { kind: body.error }
  if (res.status === 503 && body.error === 'model_daily_quota') return { kind: 'model_limit' }
  if (res.status === 422 || res.status === 413)
    return {
      kind: 'invalid',
      message: typeof body.message === 'string' && body.message ? body.message : 'The API did not accept it.',
    }
  // The API's own error: 502 agent_error, 503 model_busy (a per-minute 429: try again in a minute),
  // 503 agent_unavailable, any other.
  return { kind: 'down', reason: 'failed' }
}

/**
 * "6 h 12 min" until the given time, or null when there is nothing true to say: no time, one that is
 * not a date, or one already past. The page then leaves the "in …" part out, never "NaN min" or
 * "0 min". Under a minute left reads "1 min".
 */
export function until(iso: string | null | undefined, now = Date.now()): string | null {
  const ms = iso ? new Date(iso).getTime() - now : NaN
  if (!Number.isFinite(ms) || ms <= 0) return null
  const min = Math.ceil(ms / 60_000)
  const h = Math.floor(min / 60)
  return h ? `${h} h ${min % 60} min` : `${min} min`
}
