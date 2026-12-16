import { describe, expect, it } from 'vitest'
import { formatDuration, formatTemp, normalizeMainsailUrl, percent } from './printer'

describe('formatDuration', () => {
  it('formats hours and minutes', () => {
    expect(formatDuration(3725)).toBe('1h 02m')
    expect(formatDuration(7200)).toBe('2h 00m')
    expect(formatDuration(125)).toBe('2m')
    expect(formatDuration(20)).toBe('<1m')
  })
  it('handles missing values', () => {
    expect(formatDuration(null)).toBe('--')
    expect(formatDuration(-1)).toBe('--')
    expect(formatDuration(Number.NaN)).toBe('--')
  })
})

describe('percent', () => {
  it('rounds and clamps', () => {
    expect(percent(0.456)).toBe(46)
    expect(percent(1.5)).toBe(100)
    expect(percent(null)).toBeNull()
  })
})

it('formatTemp rounds actual and target', () => {
  expect(formatTemp({ actual: 209.6, target: 210 })).toBe('210° / 210°')
})

describe('normalizeMainsailUrl', () => {
  it('accepts http(s) and trims trailing slashes', () => {
    expect(normalizeMainsailUrl('http://printer.local/')).toBe('http://printer.local')
  })
  it('rejects empty and non-http values', () => {
    expect(normalizeMainsailUrl('')).toBeNull()
    expect(normalizeMainsailUrl(undefined)).toBeNull()
    expect(normalizeMainsailUrl('javascript:alert(1)')).toBeNull()
    expect(normalizeMainsailUrl('nope')).toBeNull()
  })
})
