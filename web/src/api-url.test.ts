// The build for the host fails without the live API's address: a published demo whose Live calls
// its own host (no API there) would show "down" to every visitor.
import { spawnSync } from 'node:child_process'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { apiUrlProblem } from '../build-plugins'

describe('the live API address at build time', () => {
  it('is required, with a message that says what to set', () => {
    for (const url of [undefined, '', '  '])
      expect(apiUrlProblem(url, undefined)).toMatch(/^VITE_API_URL is not set\. Set VITE_API_URL to/)
  })

  it('must be an https origin, with no path', () => {
    expect(apiUrlProblem('not a url', undefined)).toMatch(/is not an address/)
    expect(apiUrlProblem('http://api.example.com', undefined)).toMatch(/must start with https:\/\//)
    expect(apiUrlProblem('https://api.example.com/v1', undefined)).toMatch(/origin only, with no path/)
    expect(apiUrlProblem('https://api.example.com?x=1', undefined)).toMatch(/origin only/)
  })

  it('a space or line break at either end is refused, not trimmed (the bundle would keep it)', () => {
    for (const url of ['https://api.example.com ', ' https://api.example.com', 'https://api.example.com\n'])
      expect(apiUrlProblem(url, undefined)).toMatch(/^VITE_API_URL has a space or line break at one end\./)
  })

  it('an https origin passes, with or without the final slash', () => {
    expect(apiUrlProblem('https://redteam-api-abc123-uc.a.run.app', undefined)).toBeNull()
    expect(apiUrlProblem('https://redteam-api-abc123-uc.a.run.app/', undefined)).toBeNull()
  })

  it('DEMO_API=local is the only way to build without it (pnpm check and the e2e)', () => {
    expect(apiUrlProblem(undefined, 'local')).toBeNull()
    expect(apiUrlProblem(undefined, '1')).not.toBeNull()
  })

  it('vite build stops before writing anything when it is missing', () => {
    const web = join(import.meta.dirname, '..')
    const env = { ...process.env, VITE_API_URL: '', DEMO_API: '' }
    const run = spawnSync(join(web, 'node_modules', '.bin', 'vite'), ['build', '--outDir', '.no-api-build'], {
      cwd: web,
      env,
      encoding: 'utf8',
    })
    expect(run.status).not.toBe(0)
    expect(run.stdout + run.stderr).toContain('VITE_API_URL is not set')
  })
})
