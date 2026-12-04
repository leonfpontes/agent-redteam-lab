// The host serves the app's pages and nothing else: each rewrite in vercel.json is a page of the
// router, every page of the router has one, and any other address gets the app's 404 page with a
// 404 status (a catch-all rewrite would answer 200 for every typo).
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { pageOf, type Page } from './lib/router'

interface HostConfig {
  buildCommand: string
  outputDirectory: string
  rewrites: { source: string; destination: string }[]
}

const config = JSON.parse(readFileSync(join(import.meta.dirname, '..', 'vercel.json'), 'utf8')) as HostConfig
const PAGES: Page[] = ['attacks', 'scoreboard', 'live']

describe('vercel.json', () => {
  it('rewrites only the router pages, each to the app', () => {
    for (const { source, destination } of config.rewrites) {
      expect(source).not.toMatch(/[(*:]/)
      expect(PAGES).toContain(pageOf(source))
      expect(destination).toBe('/index.html')
    }
  })

  it('every router page has its rewrite', () => {
    expect(PAGES.map((p) => config.rewrites.some((r) => pageOf(r.source) === p))).toEqual([true, true, true])
  })

  it('any other address gets the app with a 404 status', () => {
    expect(config.buildCommand).toContain(
      `cp ${config.outputDirectory}/index.html ${config.outputDirectory}/404.html`,
    )
    expect(pageOf('/attack')).toBe('not-found')
  })
})
