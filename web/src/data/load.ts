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
