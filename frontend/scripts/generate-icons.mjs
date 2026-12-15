// Generates the PWA icons in public/ with no dependencies beyond Node.
//
//   pnpm icons
//
// The design is three stacked "slices" (pill-shaped bars, narrow to wide) on a dark
// background. Shapes are rasterised with 4x4 supersampling and written as RGBA PNGs.
// public/favicon.svg uses the same geometry; keep the two in sync if you change it.
import { writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { deflateSync } from 'node:zlib'

const OUT_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'public')

const BACKGROUND = [0x1c, 0x1c, 0x1e]
// Bars in unit coordinates (0..1), centred horizontally. Top to bottom.
const BAR_HEIGHT = 0.09
const BAR_GAP = 0.05
const BARS = [
  { width: 0.3, color: [0xff, 0xb0, 0x72] },
  { width: 0.44, color: [0xff, 0x8a, 0x3d] },
  { width: 0.58, color: [0xf2, 0x6b, 0x1d] },
]

const ICONS = [
  // "any" purpose: rounded square with transparent corners.
  { file: 'pwa-192x192.png', size: 192, cornerRadius: 0.22, glyphScale: 1 },
  { file: 'pwa-512x512.png', size: 512, cornerRadius: 0.22, glyphScale: 1 },
  // Maskable: full bleed, glyph shrunk to stay inside the 80% safe zone.
  { file: 'maskable-icon-512x512.png', size: 512, cornerRadius: 0, glyphScale: 0.8 },
  // iOS rounds the corners itself and ignores transparency, so full bleed.
  { file: 'apple-touch-icon-180x180.png', size: 180, cornerRadius: 0, glyphScale: 1 },
]

function insideRoundedRect(x, y, left, top, right, bottom, radius) {
  if (x < left || x > right || y < top || y > bottom) return false
  const cx = Math.min(Math.max(x, left + radius), right - radius)
  const cy = Math.min(Math.max(y, top + radius), bottom - radius)
  return (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2
}

/** Returns the [r, g, b, a] colour (0..255, a 0..1) of a point in unit coordinates. */
function sample(x, y, { cornerRadius, glyphScale }) {
  // Map into glyph space, scaled around the centre.
  const gx = 0.5 + (x - 0.5) / glyphScale
  const gy = 0.5 + (y - 0.5) / glyphScale
  const totalHeight = BARS.length * BAR_HEIGHT + (BARS.length - 1) * BAR_GAP
  let top = 0.5 - totalHeight / 2
  for (const bar of BARS) {
    const left = 0.5 - bar.width / 2
    const right = 0.5 + bar.width / 2
    if (insideRoundedRect(gx, gy, left, top, right, top + BAR_HEIGHT, BAR_HEIGHT / 2)) {
      return [...bar.color, 1]
    }
    top += BAR_HEIGHT + BAR_GAP
  }
  if (cornerRadius === 0 || insideRoundedRect(x, y, 0, 0, 1, 1, cornerRadius)) {
    return [...BACKGROUND, 1]
  }
  return [0, 0, 0, 0]
}

function render(icon, samples = 4) {
  const { size } = icon
  const pixels = Buffer.alloc(size * size * 4)
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      let r = 0
      let g = 0
      let b = 0
      let a = 0
      for (let sy = 0; sy < samples; sy++) {
        for (let sx = 0; sx < samples; sx++) {
          const [cr, cg, cb, ca] = sample(
            (px + (sx + 0.5) / samples) / size,
            (py + (sy + 0.5) / samples) / size,
            icon,
          )
          r += cr * ca
          g += cg * ca
          b += cb * ca
          a += ca
        }
      }
      const offset = (py * size + px) * 4
      if (a > 0) {
        pixels[offset] = Math.round(r / a)
        pixels[offset + 1] = Math.round(g / a)
        pixels[offset + 2] = Math.round(b / a)
      }
      pixels[offset + 3] = Math.round((a / samples ** 2) * 255)
    }
  }
  return pixels
}

const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})

function crc32(buffer) {
  let crc = 0xffffffff
  for (const byte of buffer) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8)
  return (crc ^ 0xffffffff) >>> 0
}

function chunk(type, data) {
  const length = Buffer.alloc(4)
  length.writeUInt32BE(data.length)
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(body))
  return Buffer.concat([length, body, crc])
}

function encodePng(size, rgba) {
  const header = Buffer.alloc(13)
  header.writeUInt32BE(size, 0)
  header.writeUInt32BE(size, 4)
  header[8] = 8 // bit depth
  header[9] = 6 // colour type RGBA
  const rows = Buffer.alloc(size * (size * 4 + 1))
  for (let y = 0; y < size; y++) {
    rows[y * (size * 4 + 1)] = 0 // filter: none
    rgba.copy(rows, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4)
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(rows, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

for (const icon of ICONS) {
  writeFileSync(join(OUT_DIR, icon.file), encodePng(icon.size, render(icon)))
  console.log(`wrote public/${icon.file}`)
}
