import { describe, expect, it } from 'vitest'
import { DEFAULT_PREFS, normalizePrefs, parsePushPayload, shouldShow } from './pushPayload'

describe('parsePushPayload', () => {
  it('parses a full payload', () => {
    const p = parsePushPayload(
      JSON.stringify({
        title: 'Print complete',
        body: 'x',
        url: '/#/printer',
        tag: 't',
        icon: '/i.png',
        kind: 'complete',
      }),
    )
    expect(p).toEqual({
      title: 'Print complete',
      body: 'x',
      url: '/#/printer',
      tag: 't',
      icon: '/i.png',
      kind: 'complete',
    })
  })
  it('falls back to data.state when kind is absent', () => {
    expect(parsePushPayload(JSON.stringify({ title: 'a', data: { state: 'paused' } })).kind).toBe(
      'paused',
    )
    expect(parsePushPayload(JSON.stringify({ data: { state: 'printing' } })).kind).toBeNull()
  })
  it('survives null, plain text, junk and non-objects', () => {
    expect(parsePushPayload(null)).toMatchObject({
      title: 'HeadlessSlicer',
      body: '',
      url: '/#/printer',
    })
    expect(parsePushPayload('hello')).toMatchObject({ title: 'HeadlessSlicer', body: 'hello' })
    expect(parsePushPayload('42').body).toBe('42')
    expect(parsePushPayload('[1]').body).toBe('1')
    expect(parsePushPayload(JSON.stringify({ title: 3, body: {}, kind: 'nope' }))).toMatchObject({
      title: 'HeadlessSlicer',
      body: '',
      kind: null,
    })
  })
})

describe('prefs', () => {
  it('normalizes', () => {
    expect(normalizePrefs({ error: false, complete: 'x' })).toEqual({
      ...DEFAULT_PREFS,
      error: false,
    })
    expect(normalizePrefs(null)).toEqual(DEFAULT_PREFS)
  })
  it('filters by kind but always shows unknown', () => {
    const prefs = { ...DEFAULT_PREFS, paused: false }
    expect(shouldShow('paused', prefs)).toBe(false)
    expect(shouldShow('complete', prefs)).toBe(true)
    expect(shouldShow(null, prefs)).toBe(true)
  })
})
