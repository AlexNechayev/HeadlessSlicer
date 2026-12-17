import { describe, expect, it } from 'vitest'
import { formatBytes, redact, summarize } from './diagnostics'
import { conn, sample } from './testing'

describe('redact', () => {
  it('hides URLs, IPs and local hostnames', () => {
    const out = redact(
      'fail http://user:pw@printer.lan:7125/x then 192.168.1.50:7125, voron.local and mainsail.home.arpa',
    )
    expect(out).toBe('fail <url> then <ip>, <host> and <host>')
    expect(out).not.toMatch(/192|voron|pw/)
  })
  it('hides host:port', () => {
    expect(redact('connect to klipper:7125 failed')).toBe('connect to <host> failed')
  })
  it('leaves ordinary text', () => {
    expect(redact('Ran out of memory (code 137)')).toBe('Ran out of memory (code 137)')
  })
})

describe('summarize', () => {
  it('redacts errors and the app origin', () => {
    const d = sample({
      moonraker: conn({ status: 'error', reachable: false, error: 'cannot reach 10.0.0.5' }),
      logs: [
        {
          job_id: 'a'.repeat(32),
          finished_at: '2026-01-01T00:00:00Z',
          ok: false,
          error_code: 'out_of_memory',
          error: 'oom at https://print.lan/x',
          tail: ['line one from 10.0.0.9'],
          log_url: null,
        },
      ],
    })
    const text = summarize(d, 'https://print.lan')
    expect(text).toContain('Moonraker: unreachable: cannot reach <ip>')
    expect(text).toContain('FAILED out_of_memory')
    expect(text).toContain('Orca: 2.4.2')
    expect(text).not.toMatch(/10\.0\.0|print\.lan/)
  })
})

it('formatBytes', () => {
  expect(formatBytes(512)).toBe('512 B')
  expect(formatBytes(1536)).toBe('1.5 KB')
  expect(formatBytes(null)).toBe('n/a')
})
