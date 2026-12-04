// The host serves the app's pages and nothing else: each rewrite in vercel.json is a page of the
// router, every page of the router has one, and any other address gets the app's 404 page with a
// 404 status (a catch-all rewrite would answer 200 for every typo).
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { pageOf, type Page } from './lib/router'

interface HostConfig {
  installCommand: string
  buildCommand: string
  outputDirectory: string
  rewrites: { source: string; destination: string }[]
}

const read = (name: string) => readFileSync(join(import.meta.dirname, '..', name), 'utf8')
const config = JSON.parse(read('vercel.json')) as HostConfig
const PAGES: Page[] = ['attacks', 'scoreboard', 'live']

describe('vercel.json', () => {
  // The host's own pnpm refuses this lockfile, and corepack only reads the repository's root.
  it('installs and builds with the pnpm of package.json', () => {
    const { packageManager } = JSON.parse(read('package.json')) as { packageManager: string }
    expect(config.installCommand).toBe(`npx --yes ${packageManager} install --frozen-lockfile`)
    expect(config.buildCommand.startsWith(`npx --yes ${packageManager} build && `)).toBe(true)
  })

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
