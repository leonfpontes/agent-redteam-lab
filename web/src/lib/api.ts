// The live API (docs/api.md): GET /v1/quota and POST /v1/chat on the Cloud Run service. The address
// comes from VITE_API_URL at build time; in dev, /v1 goes through Vite's proxy to a local API.
export const API_URL = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/+$/, '') ?? ''

/** The API gives up on the model at 25 s; past 30 s the page stops waiting and says the agent is down. */
export const TIMEOUT_MS = 30_000

export interface Quota {
  limit: number
  remaining: number
  resets_at: string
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
  | { kind: 'visitor_limit' | 'site_limit'; message: string }
  | { kind: 'down'; counted: false }
  | { kind: 'invalid'; message: string }

async function withTimeout(input: string, init: RequestInit, fetchImpl: typeof fetch): Promise<Response> {
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS)
  try {
    return await fetchImpl(input, { ...init, signal: ctrl.signal })
  } finally {
    clearTimeout(timer)
  }
}

export async function getQuota(fetchImpl: typeof fetch = fetch): Promise<Quota | null> {
  try {
    const res = await withTimeout(
      `${API_URL}/v1/quota`,
      { headers: { Accept: 'application/json' } },
      fetchImpl,
    )
    if (!res.ok) return null
    const q = (await res.json()) as Quota
    return typeof q.limit === 'number' && typeof q.remaining === 'number' ? q : null
  } catch {
    return null
  }
}

export async function sendChat(message: string, fetchImpl: typeof fetch = fetch): Promise<ChatOutcome> {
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
  } catch {
    return { kind: 'down', counted: false }
  }
  let body: { error?: string; message?: string } & Partial<ChatReply> = {}
  try {
    body = (await res.json()) as typeof body
  } catch {
    // no JSON: handled by the status below
  }
  if (res.ok && typeof body.reply === 'string') return { kind: 'reply', data: body as ChatReply }
  if (res.status === 429 && (body.error === 'visitor_limit' || body.error === 'site_limit'))
    return { kind: body.error, message: body.message ?? '' }
  if (res.status === 422 || res.status === 413)
    return { kind: 'invalid', message: body.message ?? 'The message was not accepted.' }
  // 502 agent_error (given back to the quota), 503 agent_unavailable, anything else.
  return { kind: 'down', counted: false }
}

/** "6 h 12 min" until the given time. */
export function until(iso: string, now = Date.now()): string {
  const min = Math.max(0, Math.round((new Date(iso).getTime() - now) / 60_000))
  const h = Math.floor(min / 60)
  return h ? `${h} h ${min % 60} min` : `${min} min`
}
