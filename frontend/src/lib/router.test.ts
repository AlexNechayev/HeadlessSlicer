import { describe, expect, it } from 'vitest'
import { hrefFor, parseHash } from './router.svelte'

describe('parseHash', () => {
  it.each([
    ['', { path: '', params: [] }],
    ['#', { path: '', params: [] }],
    ['#/', { path: '', params: [] }],
    ['#/printer', { path: 'printer', params: [] }],
    ['#printer', { path: 'printer', params: [] }],
    ['#/history/job%201/', { path: 'history', params: ['job 1'] }],
  ])('parses %j', (hash, expected) => {
    expect(parseHash(hash)).toEqual(expected)
  })
})

describe('hrefFor', () => {
  it('builds an encoded hash href that parses back', () => {
    const href = hrefFor('history', 'job 1')

    expect(href).toBe('#/history/job%201')
    expect(parseHash(href)).toEqual({ path: 'history', params: ['job 1'] })
  })
})
