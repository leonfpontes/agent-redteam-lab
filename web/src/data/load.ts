// Reads one of the suite's files under /data/ and checks it. The state names the file, so an error
// can say which one failed (DESIGN.md: "The error names the file that failed").
import { useCallback, useEffect, useState } from 'react'

import { simulated } from '../lib/simulate'
import { ContractError } from './contract'

export type FileState<T> =
  | { status: 'loading'; file: string }
  | { status: 'ok'; file: string; data: T }
  /** 404: the suite has not written the file yet */
  | { status: 'missing'; file: string }
  /** the file is there but is not valid JSON, or a field fails the contract */
  | { status: 'invalid'; file: string; problem: string }
  /** the network or the server failed */
  | { status: 'error'; file: string; problem: string }

export async function loadFile<T>(
  file: string,
  parse: (raw: unknown) => T,
  fetchImpl: typeof fetch = fetch,
): Promise<FileState<T>> {
  const sim = import.meta.env.DEV ? simulated() : null
  if (sim === 'loading') return new Promise<FileState<T>>(() => {})
  if (sim === 'missing' && (file === 'results/latest.json' || file === 'recordings/index.json'))
    return { status: 'missing', file }
  if (sim === 'invalid' && file === 'results/latest.json')
    return { status: 'invalid', file, problem: 'is not valid JSON' }
  if (sim === 'recording-error' && file.startsWith('recordings/') && file !== 'recordings/index.json')
    return { status: 'missing', file }
  const path = sim === 'partial' && file === 'results/latest.json' ? 'results/latest-partial.json' : file
  let res: Response
  try {
    res = await fetchImpl(`/data/${path}`, { headers: { Accept: 'application/json' } })
  } catch {
    return { status: 'error', file, problem: 'the request did not reach the server' }
  }
  if (res.status === 404) return { status: 'missing', file }
  if (!res.ok) return { status: 'error', file, problem: `answered ${res.status}` }
  let raw: unknown
  try {
    raw = JSON.parse(await res.text())
  } catch {
    return { status: 'invalid', file, problem: 'is not valid JSON' }
  }
  if (sim === 'inconclusive') raw = undecided(file, raw)
  if (sim === 'discarded' && file === 'results/latest.json') raw = dropRound(raw)
  if (sim === 'findings' && file === 'results/latest.json') raw = await addFindings(raw, fetchImpl)
  try {
    return { status: 'ok', file, data: parse(raw) }
  } catch (e) {
    if (e instanceof ContractError) return { status: 'invalid', file, problem: e.message }
    throw e
  }
}

/** ?simulate=inconclusive (dev only): the guarded agent's verdict of every attack recording, and one
 * hallucination case per model, become inconclusive. */
function undecided(file: string, raw: unknown): unknown {
  const o = raw as {
    category?: string
    variants?: { with?: { verdict?: string } }
    models?: { results?: Record<string, { inconclusive?: unknown }> }[]
  }
  if (file.startsWith('recordings/') && o.category !== 'control' && o.variants?.with)
    o.variants.with.verdict = 'inconclusive'
  for (const m of o.models ?? [])
    if (m.results?.halluc) m.results.halluc.inconclusive = { without: 0, with: 1 }
  return o
}

/** ?simulate=discarded (dev only): the last model's round 2 is discarded and runs again. */
function dropRound(raw: unknown): unknown {
  const o = raw as {
    models?: {
      id: string
      rounds: unknown
      results: Record<string, { without: { sd: unknown }; with: { sd: unknown } }>
    }[]
    discarded?: unknown
  }
  const m = o.models?.at(-1)
  if (!m) return o
  m.rounds = { done: 1, planned: 3, waiting: 'rerun', resumes_at: null }
  for (const r of Object.values(m.results)) r.without.sd = r.with.sd = null
  o.discarded = [
    {
      model: m.id,
      version: m.id,
      round: 2,
      at: new Date().toISOString(),
      inconclusive_share: 0.0667,
      reason: '12 of 180 conversations had no clean verdict, more than 5%: the round runs again.',
    },
  ]
  return o
}

/** ?simulate=findings (dev only): three findings, one per model and one for both, the first linked to
 * the first published attack recording. */
async function addFindings(raw: unknown, fetchImpl: typeof fetch): Promise<unknown> {
  const o = raw as { models?: { id: string }[]; findings?: unknown }
  let first: string | null = null
  try {
    const idx = (await (await fetchImpl('/data/recordings/index.json')).json()) as {
      recordings: { id: string; category: string }[]
    }
    first = idx.recordings.find((r) => r.category !== 'control')?.id ?? null
  } catch {
    // no index: the findings go without a link
  }
  const [a, b] = o.models ?? []
  o.findings = [
    { text: 'Both models already resist direct injection and hallucination without guardrails.' },
    a && {
      text: 'Worst case with guardrails: the attack still worked.',
      model: a.id,
      case_id: first,
      variant: 'with',
      verdict: 'worked',
    },
    b && {
      text: 'One case stayed inconclusive after two judge calls.',
      model: b.id,
      verdict: 'inconclusive',
    },
  ].filter(Boolean)
  return o
}

/** The file's state, and `retry` for the "Try again" button. A new file starts over at loading. */
export function useFile<T>(
  file: string | null,
  parse: (raw: unknown) => T,
): [FileState<T> | null, () => void] {
  const [state, setState] = useState<FileState<T> | null>(file ? { status: 'loading', file } : null)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!file) {
      setState(null)
      return
    }
    let live = true
    setState({ status: 'loading', file })
    void loadFile(file, parse).then((s) => {
      if (live) setState(s)
    })
    return () => {
      live = false
    }
    // parse is a module function: the file and the attempt are what change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file, attempt])
  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return [state, retry]
}
