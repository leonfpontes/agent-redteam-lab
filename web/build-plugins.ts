// The demo is static: it reads the suite's files, copied under /data/ at build time and served from
// the repository in dev. Nothing here calls a model.
//
// - /data/results/latest.json: the scoreboard (written by the suite).
// - /data/recordings/index.json and /data/recordings/<id>.json: one recorded case per category,
//   both agents side by side.
// - /data/store.json: the store name and the live customer, from data/redteam.json (the seed).
//
// Until the suite writes its first real file, the example files from evals/results/example/ are
// served instead, and every number on screen is marked as example data.
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

import type { Plugin } from 'vite'

const REPO = resolve(import.meta.dirname, '..')

/** Where each served file comes from: the real file if the suite wrote it, else the example. */
export function dataFiles(repo = REPO): Map<string, string> {
  const files = new Map<string, string>()
  // SUITE_DATA: a folder with latest.json and recordings/ (pnpm dev:example writes the test examples
  // there). Only for looking at the screens before the suite runs; the build ignores it.
  const override = process.env.SUITE_DATA
  if (override && process.env.NODE_ENV !== 'production') {
    if (existsSync(join(override, 'latest.json')))
      files.set('results/latest.json', join(override, 'latest.json'))
    const rec = join(override, 'recordings')
    if (existsSync(rec))
      for (const name of readdirSync(rec))
        if (name.endsWith('.json')) files.set(`recordings/${name}`, join(rec, name))
    const seed = join(repo, 'data', 'redteam.json')
    if (existsSync(seed)) files.set('store.json', seed)
    return files
  }
  const results = join(repo, 'evals', 'results')
  const example = join(results, 'example')
  // DEMO_DATA=example: the example files even when the suite wrote real ones. The e2e builds with it,
  // so its checks do not move each time a new round is published (the real files have their own
  // contract test, src/data/real-files.test.ts).
  const exampleOnly = process.env.DEMO_DATA === 'example'
  const pick = (real: string, ex: string) =>
    !exampleOnly && existsSync(real) ? real : existsSync(ex) ? ex : null

  const latest = pick(join(results, 'latest.json'), join(example, 'latest.json'))
  if (latest) files.set('results/latest.json', latest)
  // ?simulate=partial (dev only) reads the example of the partial state.
  if (process.env.NODE_ENV !== 'production' && existsSync(join(example, 'latest-partial.json')))
    files.set('results/latest-partial.json', join(example, 'latest-partial.json'))

  const recDir =
    !exampleOnly && existsSync(join(repo, 'evals', 'recordings', 'index.json'))
      ? join(repo, 'evals', 'recordings')
      : join(example, 'recordings')
  if (existsSync(recDir))
    for (const name of readdirSync(recDir))
      if (name.endsWith('.json')) files.set(`recordings/${name}`, join(recDir, name))

  const seed = join(repo, 'data', 'redteam.json')
  if (existsSync(seed)) files.set('store.json', seed)
  return files
}

/** The store's public facts only (its name and who live visitors talk as): the seed has more. */
function storeJson(path: string): string {
  const seed = JSON.parse(readFileSync(path, 'utf8')) as {
    store: string
    demo?: { logged_in_customer?: string }
  }
  const id = seed.demo?.logged_in_customer ?? null
  const customersFile = join(path, '..', 'customers.json')
  const customers = existsSync(customersFile)
    ? (JSON.parse(readFileSync(customersFile, 'utf8')) as { customer_id: string; name: string }[])
    : []
  const name = customers.find((c) => c.customer_id === id)?.name ?? null
  return JSON.stringify({ name: seed.store, live_customer: id, live_customer_name: name })
}

const body = (key: string, path: string) =>
  key === 'store.json' ? storeJson(path) : readFileSync(path, 'utf8')

/**
 * The build for the host needs the live API's address: without it, Live would call /v1 on the
 * demo's own host, which has no API, and show "down" to every visitor. So the build fails instead.
 * DEMO_API=local is the one way out: a build served on this machine next to a local API (pnpm check,
 * the e2e), never one that is published.
 */
export function apiUrlProblem(url: string | undefined, local: string | undefined): string | null {
  if (local === 'local') return null
  const help =
    'Set VITE_API_URL to the live API address (https://…, the Cloud Run service), or DEMO_API=local for a build that stays on this machine.'
  if (!url?.trim()) return `VITE_API_URL is not set. ${help}`
  // The bundle gets the value as it is: a space at either end would end up in every request's address.
  if (url !== url.trim()) return `VITE_API_URL has a space or line break at one end. ${help}`
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return `VITE_API_URL is not an address. ${help}`
  }
  if (parsed.protocol !== 'https:') return `VITE_API_URL must start with https://. ${help}`
  if (parsed.pathname.replace(/\/+$/, '') !== '' || parsed.search || parsed.hash)
    return `VITE_API_URL must be the API's origin only, with no path (the demo adds /v1/…). ${help}`
  return null
}

/** Fails `vite build` when apiUrlProblem finds one (dev and tests are not builds). */
export function apiUrlRequired(): Plugin {
  return {
    name: 'api-url-required',
    apply: 'build',
    configResolved(config) {
      const problem = apiUrlProblem(config.env.VITE_API_URL as string | undefined, process.env.DEMO_API)
      if (problem) throw new Error(problem)
    },
  }
}

export function suiteData(repo = REPO): Plugin {
  return {
    name: 'suite-data',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = (req.url ?? '').split('?')[0] ?? ''
        if (!url.startsWith('/data/')) return next()
        const path = dataFiles(repo).get(url.slice('/data/'.length))
        if (!path) {
          res.statusCode = 404
          res.end('Not found')
          return
        }
        res.setHeader('Content-Type', 'application/json; charset=utf-8')
        res.setHeader('Cache-Control', 'no-store')
        res.end(body(url.slice('/data/'.length), path))
      })
    },
    generateBundle() {
      for (const [key, path] of dataFiles(repo))
        this.emitFile({ type: 'asset', fileName: `data/${key}`, source: body(key, path) })
    },
  }
}
