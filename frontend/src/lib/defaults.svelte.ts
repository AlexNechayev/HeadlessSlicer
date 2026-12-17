/**
 * Default quality preset and default job overrides, kept in localStorage (no backend endpoint yet).
 * Stored as `{quality, overrides:{supports, brim, infill}}`, the shape HS-27's `loadDefaults` reads.
 * `defaultsStore.quality` is the preselected process preset name and `defaultsStore.overrides` ({ supports, brim, infill } — null means "keep the profile's value").
 */
export type SupportMode = 'off' | 'normal' | 'tree'
export type BrimMode = 'off' | 'auto' | 'outer'

export interface DefaultOverrides {
  supports: SupportMode | null
  brim: BrimMode | null
  infill: number | null
}

export interface Defaults {
  quality: string | null
  overrides: DefaultOverrides
}

export const DEFAULTS_KEY = 'headlessslicer.defaults'

const EMPTY = (): Defaults => ({
  quality: null,
  overrides: { supports: null, brim: null, infill: null },
})

function load(): Defaults {
  try {
    const raw = JSON.parse(localStorage.getItem(DEFAULTS_KEY) ?? 'null')
    const d = EMPTY()
    if (raw && typeof raw === 'object') {
      if (typeof raw.quality === 'string') d.quality = raw.quality
      const o = raw.overrides ?? {}
      if (['off', 'auto', 'outer'].includes(o.brim)) d.overrides.brim = o.brim
      if (typeof o.infill === 'number') d.overrides.infill = o.infill
      if (['off', 'normal', 'tree'].includes(o.supports)) d.overrides.supports = o.supports
    }
    return d
  } catch {
    return EMPTY()
  }
}

class DefaultsStore {
  quality = $state<string | null>(null)
  overrides = $state<DefaultOverrides>({ supports: null, brim: null, infill: null })

  constructor() {
    this.reload()
  }

  reload() {
    const d = load()
    this.quality = d.quality
    this.overrides = d.overrides
  }

  set(next: Defaults) {
    this.quality = next.quality
    this.overrides = { ...next.overrides }
    try {
      localStorage.setItem(DEFAULTS_KEY, JSON.stringify(next))
    } catch {
      // storage unavailable (private mode): keep the in-memory value
    }
  }
}

export const defaultsStore = new DefaultsStore()
