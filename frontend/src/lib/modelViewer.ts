/** Pure helpers of the 3D model viewer (HS-29): bed sizing, loader choice, mesh decimation. */

export interface Bed {
  x0: number
  y0: number
  width: number
  depth: number
  height: number | null
}

/** Used when the active printer has no usable bed size. */
export const DEFAULT_BED: Bed = { x0: 0, y0: 0, width: 256, depth: 256, height: null }

export type ModelKind = 'stl' | 'obj' | '3mf'

/** Triangle counts above which the preview is simplified, or the mesh is not drawn at all. */
export const SIMPLIFY_ABOVE = 250_000
export const SKIP_ABOVE = 3_000_000
export const SIMPLIFY_TARGET = 120_000

/** Parse `GET /api/profiles/bed`. Returns null for anything unusable. */
export function parseBed(data: unknown): Bed | null {
  if (!data || typeof data !== 'object') return null
  const d = data as Record<string, unknown>
  const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
  const width = num(d.width)
  const depth = num(d.depth)
  if (width == null || depth == null || width <= 0 || depth <= 0) return null
  const height = num(d.height)
  return {
    x0: num(d.x0) ?? 0,
    y0: num(d.y0) ?? 0,
    width,
    depth,
    height: height != null && height > 0 ? height : null,
  }
}

/** Which loader reads a file: by ingest `type`, falling back to the file name's extension. */
export function loaderKind(type?: string | null, name?: string | null): ModelKind | null {
  const t = (type ?? '').toLowerCase()
  if (t === 'stl' || t === 'obj' || t === '3mf') return t
  const ext = /\.([a-z0-9]+)$/i.exec(name ?? '')?.[1]?.toLowerCase()
  return ext === 'stl' || ext === 'obj' || ext === '3mf' ? ext : null
}

export type DetailPlan = 'full' | 'simplify' | 'skip'

export function detailPlan(triangles: number): DetailPlan {
  if (triangles > SKIP_ABOVE) return 'skip'
  return triangles > SIMPLIFY_ABOVE ? 'simplify' : 'full'
}

export interface Bounds {
  min: [number, number, number]
  max: [number, number, number]
}

/** Bounding box of a flat xyz array. */
export function boundsOf(positions: ArrayLike<number>): Bounds {
  const min: [number, number, number] = [Infinity, Infinity, Infinity]
  const max: [number, number, number] = [-Infinity, -Infinity, -Infinity]
  for (let i = 0; i + 2 < positions.length; i += 3) {
    for (let a = 0; a < 3; a++) {
      const v = positions[i + a]
      if (v < min[a]) min[a] = v
      if (v > max[a]) max[a] = v
    }
  }
  return { min, max }
}

/**
 * Vertex clustering on a triangle soup (9 floats per triangle): vertices falling in the same
 * grid cell merge into their average, triangles that collapse are dropped. The grid is refined
 * or coarsened a few times to land near `target` triangles.
 */
export function clusterSimplify(positions: Float32Array, target = SIMPLIFY_TARGET): Float32Array {
  const tris = Math.floor(positions.length / 9)
  if (tris <= target) return positions
  const { min, max } = boundsOf(positions)
  const size = Math.max(max[0] - min[0], max[1] - min[1], max[2] - min[2]) || 1
  let cells = Math.max(8, Math.floor(Math.sqrt(target)))
  let best = positions
  for (let attempt = 0; attempt < 4; attempt++) {
    const out = clusterOnce(positions, min, size, cells)
    best = out
    const n = out.length / 9
    if (n <= target * 1.25 && n >= target * 0.4) break
    // Triangle count of a surface grows roughly with cells^2.
    cells = Math.max(8, Math.round(cells * Math.sqrt(target / Math.max(n, 1))))
  }
  return best
}

function clusterOnce(
  p: Float32Array,
  min: [number, number, number],
  size: number,
  cells: number,
): Float32Array {
  const scale = cells / size
  const count = Math.floor(p.length / 3)
  const keys = new Float64Array(count)
  const index = new Map<number, number>()
  const sum: number[] = []
  const hits: number[] = []
  for (let v = 0; v < count; v++) {
    const ix = Math.min(cells - 1, Math.floor((p[v * 3] - min[0]) * scale))
    const iy = Math.min(cells - 1, Math.floor((p[v * 3 + 1] - min[1]) * scale))
    const iz = Math.min(cells - 1, Math.floor((p[v * 3 + 2] - min[2]) * scale))
    const key = ix + iy * cells + iz * cells * cells
    let slot = index.get(key)
    if (slot === undefined) {
      slot = hits.length
      index.set(key, slot)
      hits.push(0)
      sum.push(0, 0, 0)
    }
    keys[v] = slot
    hits[slot]++
    sum[slot * 3] += p[v * 3]
    sum[slot * 3 + 1] += p[v * 3 + 1]
    sum[slot * 3 + 2] += p[v * 3 + 2]
  }
  const out: number[] = []
  for (let t = 0; t + 2 < count; t += 3) {
    const a = keys[t]
    const b = keys[t + 1]
    const c = keys[t + 2]
    if (a === b || b === c || a === c) continue
    for (const s of [a, b, c]) {
      out.push(sum[s * 3] / hits[s], sum[s * 3 + 1] / hits[s], sum[s * 3 + 2] / hits[s])
    }
  }
  return Float32Array.from(out)
}

/** Translation that centres a model on the bed (or keeps its placement) and rests it on z = 0. */
export function placement(
  b: Bounds,
  bed: Bed,
  keepXY: boolean,
): { dx: number; dy: number; dz: number } {
  const dz = -b.min[2]
  if (keepXY) return { dx: 0, dy: 0, dz }
  return {
    dx: bed.x0 + bed.width / 2 - (b.min[0] + b.max[0]) / 2,
    dy: bed.y0 + bed.depth / 2 - (b.min[1] + b.max[1]) / 2,
    dz,
  }
}

/** True when a WebGL context can be created. */
export function webglAvailable(doc: Document = document): boolean {
  try {
    const c = doc.createElement('canvas')
    return !!(c.getContext('webgl2') || c.getContext('webgl'))
  } catch {
    return false
  }
}
