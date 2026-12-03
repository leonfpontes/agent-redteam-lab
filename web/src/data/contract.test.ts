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
import { readdirSync, readFileSync } from 'node:fs'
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
})
