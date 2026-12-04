// Renders the whole app at an address, with fetch answering from a table of files (the suite's
// files under /data/ and the live API under /v1/). Anything not in the table answers 404.
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'

import { App } from '../App'
import { index, recordings, results, store } from './fixtures'

export type Answer =
  { status?: number; body?: unknown; raw?: string } | ((init?: RequestInit) => Promise<Response>)

export function exampleFiles(): Record<string, Answer> {
  const files: Record<string, Answer> = {
    '/data/results/latest.json': { body: results },
    '/data/recordings/index.json': { body: index },
    '/data/store.json': { body: store },
  }
  for (const [id, rec] of Object.entries(recordings)) files[`/data/recordings/${id}.json`] = { body: rec }
  return files
}

export function stubFetch(table: Record<string, Answer>) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const key = `${init?.method && init.method !== 'GET' ? `${init.method} ` : ''}${url.pathname}`
    const a = table[key] ?? table[url.pathname]
    if (!a) return new Response('Not found', { status: 404 })
    if (typeof a === 'function') return a(init)
    return new Response(a.raw ?? JSON.stringify(a.body ?? {}), {
      status: a.status ?? 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

export function renderApp(
  path: string,
  table: Record<string, Answer> = exampleFiles(),
  options: Parameters<typeof userEvent.setup>[0] = {},
) {
  window.history.replaceState(null, '', path)
  const fetchFn = stubFetch(table)
  const user = userEvent.setup(options)
  return { ...render(<App />), user, fetchFn }
}
