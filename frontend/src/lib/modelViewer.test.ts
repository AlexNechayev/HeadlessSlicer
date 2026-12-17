import { describe, expect, it } from 'vitest'
import {
  DEFAULT_BED,
  SIMPLIFY_ABOVE,
  SKIP_ABOVE,
  boundsOf,
  clusterSimplify,
  detailPlan,
  loaderKind,
  parseBed,
  placement,
} from './modelViewer'

describe('parseBed', () => {
  it('reads the API body', () => {
    expect(parseBed({ x0: 0, y0: 0, width: 250, depth: 220, height: 300 })).toEqual({
      x0: 0,
      y0: 0,
      width: 250,
      depth: 220,
      height: 300,
    })
  })
  it('rejects unusable bodies and drops a bad height', () => {
    expect(parseBed(null)).toBeNull()
    expect(parseBed({ width: 0, depth: 10 })).toBeNull()
    expect(parseBed({ width: '9', depth: 10 })).toBeNull()
    expect(parseBed({ width: 10, depth: 10, height: -1 })?.height).toBeNull()
  })
  it('has a 256 default', () => {
    expect(DEFAULT_BED.width).toBe(256)
    expect(DEFAULT_BED.depth).toBe(256)
  })
})

describe('loaderKind', () => {
  it('prefers the detected type, then the extension', () => {
    expect(loaderKind('stl', 'x.obj')).toBe('stl')
    expect(loaderKind('3mf')).toBe('3mf')
    expect(loaderKind(undefined, 'Part.OBJ')).toBe('obj')
    expect(loaderKind('zip', 'a.step')).toBeNull()
    expect(loaderKind(null, null)).toBeNull()
  })
})

describe('detailPlan', () => {
  it('thresholds', () => {
    expect(detailPlan(SIMPLIFY_ABOVE)).toBe('full')
    expect(detailPlan(SIMPLIFY_ABOVE + 1)).toBe('simplify')
    expect(detailPlan(SKIP_ABOVE)).toBe('simplify')
    expect(detailPlan(SKIP_ABOVE + 1)).toBe('skip')
  })
})

/** A flat grid of n x n quads in the z = 0 plane as a triangle soup. */
function grid(n: number): Float32Array {
  const out: number[] = []
  const v = (x: number, y: number) => out.push(x, y, 0)
  for (let i = 0; i < n; i++)
    for (let j = 0; j < n; j++) {
      for (const [x, y] of [
        [i, j],
        [i + 1, j],
        [i, j + 1],
        [i + 1, j],
        [i + 1, j + 1],
        [i, j + 1],
      ])
        v(x, y)
    }
  return Float32Array.from(out)
}

describe('clusterSimplify', () => {
  it('leaves small meshes alone', () => {
    const g = grid(4)
    expect(clusterSimplify(g, 1000)).toBe(g)
  })
  it('reduces a heavy mesh toward the target and keeps its extent', () => {
    const g = grid(200) // 80 000 triangles
    const out = clusterSimplify(g, 2000)
    const tris = out.length / 9
    expect(tris).toBeLessThan(g.length / 9 / 4)
    expect(tris).toBeGreaterThan(200)
    const b = boundsOf(out)
    expect(b.max[0] - b.min[0]).toBeGreaterThan(180)
  })
})

describe('placement', () => {
  const bed = { x0: 0, y0: 0, width: 200, depth: 100, height: null }
  const b = { min: [10, 10, 5], max: [30, 20, 15] } as const
  it('centres STL/OBJ on the bed and rests on z = 0', () => {
    expect(placement({ min: [...b.min], max: [...b.max] }, bed, false)).toEqual({
      dx: 80,
      dy: 35,
      dz: -5,
    })
  })
  it('keeps the placement of a 3MF', () => {
    expect(placement({ min: [...b.min], max: [...b.max] }, bed, true)).toEqual({
      dx: 0,
      dy: 0,
      dz: -5,
    })
  })
})
