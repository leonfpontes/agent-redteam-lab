import { describe, expect, it, vi } from 'vitest'

import { parseResults } from './contract'
import { loadFile } from './load'

const answer = (status: number, body: string) =>
  vi.fn(async () => new Response(body, { status })) as unknown as typeof fetch

describe('loadFile', () => {
  it('404 is "missing", not an error', async () => {
    expect(await loadFile('results/latest.json', parseResults, answer(404, ''))).toEqual({
      status: 'missing',
      file: 'results/latest.json',
    })
  })
  it('a file that is not JSON is "invalid" and says so', async () => {
    expect(await loadFile('results/latest.json', parseResults, answer(200, '{not json'))).toMatchObject({
      status: 'invalid',
      problem: 'is not valid JSON',
    })
  })
  it('a field that fails the contract is "invalid" and names the field', async () => {
    expect(await loadFile('results/latest.json', parseResults, answer(200, '{"schema":1}'))).toMatchObject({
      status: 'invalid',
      problem: 'models is not a list',
    })
  })
  it('a server error or no network is "error"', async () => {
    expect(await loadFile('x.json', parseResults, answer(500, ''))).toMatchObject({
      status: 'error',
      problem: 'answered 500',
    })
    const down = vi.fn(async () => {
      throw new TypeError('offline')
    }) as unknown as typeof fetch
    expect(await loadFile('x.json', parseResults, down)).toMatchObject({ status: 'error' })
  })
})
