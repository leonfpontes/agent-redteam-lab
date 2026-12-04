import { describe, expect, it } from 'vitest'

import { until } from './api'

const NOW = Date.parse('2030-01-01T02:00:00Z')

describe('until: the time left to a reset', () => {
  it('hours and minutes, or minutes alone', () => {
    expect(until('2030-01-01T08:12:00Z', NOW)).toBe('6 h 12 min')
    expect(until('2030-01-01T02:45:00Z', NOW)).toBe('45 min')
    expect(until('2030-01-01T03:00:00Z', NOW)).toBe('1 h 0 min')
  })

  it('under a minute left reads 1 min, never 0 min', () => {
    expect(until('2030-01-01T02:00:20Z', NOW)).toBe('1 min')
  })

  it('nothing to say when the time is missing, not a date, or already past', () => {
    for (const iso of [
      undefined,
      null,
      '',
      'tomorrow',
      '2030-13-45T99:00:00Z',
      '2030-01-01T02:00:00Z',
      '2029-12-31T23:00:00Z',
    ])
      expect(until(iso, NOW)).toBeNull()
  })
})
