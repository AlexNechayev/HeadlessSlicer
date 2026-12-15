import { describe, expect, it } from 'vitest'
import { isNetworkOnly } from './network-only'

describe('isNetworkOnly', () => {
  it.each(['/api', '/api/', '/api/health', '/api/jobs/1', '/browse', '/browse/printables/x'])(
    'keeps %s on the network',
    (path) => {
      expect(isNetworkOnly(path)).toBe(true)
    },
  )

  it.each(['/', '/index.html', '/assets/index.js', '/apiary', '/browser', '/manifest.webmanifest'])(
    'lets the service worker handle %s',
    (path) => {
      expect(isNetworkOnly(path)).toBe(false)
    },
  )
})
