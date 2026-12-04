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
