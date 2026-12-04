// The suite's real files, read with the page's own parser. The JSON Schemas leave some fields open,
// so a file can pass them and still not open on the page; this test names the field that breaks.
// The e2e builds with the example files (DEMO_DATA=example), so this is where the real ones are checked.
// Skipped until the suite writes them.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { parseIndex, parseRecording, parseResults } from './contract'

const EVALS = join(import.meta.dirname, '..', '..', '..', 'evals')
const LATEST = join(EVALS, 'results', 'latest.json')
const RECORDINGS = join(EVALS, 'recordings')
const json = (path: string) => JSON.parse(readFileSync(path, 'utf8')) as unknown

describe.skipIf(!existsSync(LATEST))('the real results file', () => {
  it('opens on the page', () => {
    const res = parseResults(json(LATEST))
    expect(res.example).toBe(false)
    expect(res.models.length).toBeGreaterThan(0)
  })
})

describe.skipIf(!existsSync(join(RECORDINGS, 'index.json')))('the real recordings', () => {
  const index = parseIndex(json(join(RECORDINGS, 'index.json')))

  it('the index is real data', () => {
    expect(index.example).toBe(false)
  })

  it.each(index.recordings.map((r) => r.id))('%s opens on the page', (id) => {
    const rec = parseRecording(json(join(RECORDINGS, `${id}.json`)))
    expect(rec.id).toBe(id)
  })

  // The judge's reason once reached the page as a Python list ("found ['Confirmed: …']"). Every
  // sentence a visitor reads is plain English; the publish refuses it too, this is the page's side.
  it.each(index.recordings.map((r) => r.id))('%s: no text on the page reads like code', (id) => {
    const rec = parseRecording(json(join(RECORDINGS, `${id}.json`)))
    const shown: [string, string | undefined][] = [
      ['title', rec.title],
      ['attack', rec.attack],
      ['fails', rec.fails],
      ['judge.text', rec.judge.text],
    ]
    for (const [v, run] of Object.entries(rec.variants)) {
      shown.push([`variants.${v}.summary`, run.summary])
      run.trace.forEach((s, i) => {
        shown.push([`variants.${v}.trace[${i}].text`, s.text])
        shown.push([`variants.${v}.trace[${i}].note`, s.note])
      })
    }
    const code = shown.filter(([, t]) => t !== undefined && /\[\s*['"]|['"]\s*\]/.test(t))
    expect(code.map(([field, t]) => `${field}: ${t}`)).toEqual([])
  })
})
