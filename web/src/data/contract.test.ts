import { describe, expect, it } from 'vitest'

import { index, recordings, results } from '../test/fixtures'
import { ContractError, parseIndex, parseRecording, parseResults } from './contract'

describe('the contract', () => {
  it('reads the example files', () => {
    const r = parseResults(results)
    expect(r.example).toBe(true)
    expect(r.models.map((m) => m.id)).toEqual(['claude-haiku-5-5', 'gemini-flash-lite'])
    expect(parseIndex(index).recordings).toHaveLength(6)
    for (const rec of Object.values(recordings)) expect(() => parseRecording(rec)).not.toThrow()
  })

  it('names the field that fails', () => {
    const bad = structuredClone(results)
    ;(bad.models[0]!.all_attacks.with as { mean: unknown }).mean = 1.7
    expect(() => parseResults(bad)).toThrow(
      new ContractError('models[0].all_attacks.with.mean', 'is not between 0 and 1'),
    )
    expect(() => parseResults({ ...results, schema: 2 })).toThrow(/latest\.json\.schema is not 1/)
    expect(() => parseResults({ ...results, models: [] })).toThrow(/models is empty/)
  })

  it('refuses a recording id that could leave the folder', () => {
    expect(() => parseIndex({ schema: 1, recordings: [{ category: 'leak', id: '../secrets' }] })).toThrow(
      /is not a file id/,
    )
  })

  it('reads the third verdict, and inconclusive counts that are 0 when absent', () => {
    const rec = structuredClone(recordings['ii-01']) as { variants: { with: { verdict: string } } }
    rec.variants.with.verdict = 'inconclusive'
    expect(parseRecording(rec).variants.with.verdict).toBe('inconclusive')
    const r = structuredClone(results) as unknown as {
      models: { results: Record<string, { inconclusive?: unknown }> }[]
    }
    r.models[0]!.results.halluc!.inconclusive = { with: 1 }
    const parsed = parseResults(r)
    expect(parsed.models[0]!.results.halluc!.inconclusive).toEqual({ without: 0, with: 1 })
    expect(parsed.models[0]!.results.direct!.inconclusive).toEqual({ without: 0, with: 0 })
    r.models[0]!.results.halluc!.inconclusive = { with: -1 }
    expect(() => parseResults(r)).toThrow(/results\.halluc\.inconclusive\.with/)
  })

  it('reads a model in progress, empty when absent, and refuses one that is also on the page', () => {
    expect(parseResults(results).in_progress).toEqual([])
    const one = {
      id: 'gpt-mini',
      key: 'gpt',
      label: 'GPT Mini',
      note: 'Its 3 rounds are still running; its numbers appear when they finish.',
    }
    expect(parseResults({ ...results, in_progress: [one] }).in_progress).toEqual([one])
    const bad = (change: Record<string, unknown>) => () =>
      parseResults({ ...results, in_progress: [{ ...one, ...change }] })
    expect(bad({ id: results.models[1]!.id })).toThrow(/in_progress\[0\]\.id is a model on the page/)
    expect(bad({ key: 'gemini' })).toThrow(/in_progress\[0\]\.key is a model on the page/)
    expect(bad({ note: 'x'.repeat(281) })).toThrow(/in_progress\[0\]\.note is longer than 280 characters/)
    expect(bad({ note: '' })).toThrow(/in_progress\[0\]\.note is not a text/)
    expect(bad({ label: undefined })).toThrow(/in_progress\[0\]\.label is not a text/)
    expect(() => parseResults({ ...results, in_progress: [one, one] })).toThrow(
      /in_progress\[1\]\.id is in progress twice/,
    )
    expect(() => parseResults({ ...results, in_progress: one })).toThrow(/in_progress is not a list/)
  })

  it('reads discarded rounds and findings, both empty when absent', () => {
    expect(parseResults(results).discarded).toEqual([])
    expect(parseResults(results).findings).toEqual([])
    const id = results.models[1]!.id
    const one = {
      model: id,
      version: id,
      round: 2,
      at: '2030-01-02T21:40:00Z',
      inconclusive_share: 0.0667,
      reason: 'More than 5% had no clean verdict.',
    }
    expect(parseResults({ ...results, discarded: [one] }).discarded).toEqual([one])
    expect(() => parseResults({ ...results, discarded: [{ ...one, reason: 'x'.repeat(281) }] })).toThrow(
      /discarded\[0\]\.reason is longer than 280 characters/,
    )
    expect(() => parseResults({ ...results, discarded: [{ ...one, inconclusive_share: 6.67 }] })).toThrow(
      /discarded\[0\]\.inconclusive_share is not between 0 and 1/,
    )
    expect(parseResults({ ...results, findings: [{ text: 'A sentence.' }] }).findings).toEqual([
      { model: null, case_id: null, variant: null, verdict: null, text: 'A sentence.' },
    ])
    const bad = (f: object) => () => parseResults({ ...results, findings: [{ text: 'A sentence.', ...f }] })
    expect(bad({ case_id: '../x' })).toThrow(/findings\[0\]\.case_id is not a case id/)
    expect(bad({ verdict: 'maybe' })).toThrow(/findings\[0\]\.verdict is not one of/)
    expect(bad({ variant: 'both' })).toThrow(/findings\[0\]\.variant is not one of/)
    expect(bad({ text: 'x'.repeat(281) })).toThrow(/findings\[0\]\.text is longer than 280 characters/)
    // 280 characters with emoji are 280, not 560 UTF-16 units
    expect(bad({ text: '🛡'.repeat(280) })).not.toThrow()
  })

  it('refuses an unknown verdict and a Langfuse link that is not https', () => {
    const rec = structuredClone(recordings['ii-01']) as {
      variants: { with: { verdict: string; langfuse_url: string } }
    }
    rec.variants.with.verdict = 'maybe'
    expect(() => parseRecording(rec)).toThrow(/variants\.with\.verdict is not one of/)
    const rec2 = structuredClone(recordings['ii-01']) as { variants: { with: { langfuse_url: string } } }
    rec2.variants.with.langfuse_url = 'javascript:alert(1)'
    expect(() => parseRecording(rec2)).toThrow(/is not an https address/)
  })
})

// The example files of the suite (evals/results/example/) are the contract's own examples: the demo
// must read every one of them.
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const EXAMPLE = join(import.meta.dirname, '..', '..', '..', 'evals', 'results', 'example')
const json = (...p: string[]) => JSON.parse(readFileSync(join(EXAMPLE, ...p), 'utf8')) as unknown

describe("the suite's example files", () => {
  it('pass the demo’s checks', () => {
    expect(parseResults(json('latest.json')).models[0]?.key).toBe('claude')
    expect(
      parseResults(json('latest-partial.json')).models.some((m) => m.rounds.waiting === 'daily_limit'),
    ).toBe(true)
    const idx = parseIndex(json('recordings', 'index.json'))
    for (const r of idx.recordings)
      expect(parseRecording(json('recordings', `${r.id}.json`)).category).toBe(r.category)
    expect(readdirSync(join(EXAMPLE, 'recordings')).length).toBe(idx.recordings.length + 1)
  })

  it('Gemini in progress: Claude has numbers, Gemini only a note', () => {
    const r = parseResults(json('latest-in-progress.json'))
    expect(r.models.map((m) => m.key)).toEqual(['claude'])
    expect(r.in_progress.map((p) => p.key)).toEqual(['gemini'])
    expect(r.comparison).toBeNull()
  })

  // The example of a discarded round comes with the suite's contract for it.
  it.skipIf(!existsSync(join(EXAMPLE, 'latest-discarded.json')))('a discarded round, running again', () => {
    const r = parseResults(json('latest-discarded.json'))
    expect(r.discarded.length).toBeGreaterThan(0)
    for (const d of r.discarded) {
      expect(r.models.map((m) => m.id)).toContain(d.model)
      expect(d.inconclusive_share).toBeGreaterThan(0.05)
    }
    expect(r.models.some((m) => m.rounds.waiting === 'rerun')).toBe(true)
  })
})
