import { describe, expect, it } from 'vitest'

import { minutesShort, tokensShort } from './format'

// The short forms a cost card under 380 px shows (card or1s5tCm): 3 significant digits, each edge on both sides.
describe('tokensShort', () => {
  it.each([
    [0, '0'],
    [999, '999'],
    [1000, '1k'],
    [43_918, '43.9k'],
    [400_076, '400k'],
    [999_499, '999k'],
    [999_500, '1M'],
    [4_000_760, '4M'],
    [13_300_076, '13.3M'],
    [999_499_999, '999M'],
    [999_500_000, '1B'],
    [1_234_567_890, '1.23B'],
    [1_500_000_000_000, '1,500B'],
  ])('%d tokens → %s', (n, short) => {
    expect(tokensShort(n)).toBe(short)
  })
})

describe('minutesShort', () => {
  it.each([
    [0, '0'],
    [6.82, '6.82'],
    [68.2, '68.2'],
    [126.82, '127'],
    [999.4, '999'],
    [999.5, '1,000'],
    [1268.2, '1,270'],
  ])('%d min → %s', (m, short) => {
    expect(minutesShort(m)).toBe(short)
  })
})
