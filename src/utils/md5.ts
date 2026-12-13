import type { RiskReport, RoutePoint } from '@/types/route'

const MD5_S = [
  7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
  5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
  4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
  6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21
]

const MD5_K = [
  0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee,
  0xf57c0faf, 0x4787c62a, 0xa8304613, 0xfd469501,
  0x698098d8, 0x8b44f7af, 0xffff5bb1, 0x895cd7be,
  0x6b901122, 0xfd987193, 0xa679438e, 0x49b40821,
  0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa,
  0xd62f105d, 0x02441453, 0xd8a1e681, 0xe7d3fbc8,
  0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed,
  0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a,
  0xfffa3942, 0x8771f681, 0x6d9d6122, 0xfde5380c,
  0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70,
  0x289b7ec6, 0xeaa127fa, 0xd4ef3085, 0x04881d05,
  0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665,
  0xf4292244, 0x432aff97, 0xab9423a7, 0xfc93a039,
  0x655b59c3, 0x8f0ccc92, 0xffeff47d, 0x85845dd1,
  0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1,
  0xf7537e82, 0xbd3af235, 0x2ad7d2bb, 0xeb86d391
]

const HEX_CHARS = '0123456789abcdef'

const wordToHexLE = (word: number): string => {
  let out = ''
  for (let i = 0; i < 4; i += 1) {
    const b = (word >>> (i * 8)) & 0xff
    out += HEX_CHARS[(b >>> 4) & 0x0f] + HEX_CHARS[b & 0x0f]
  }
  return out
}

/**
 * Pure-JS incremental RFC 1321 MD5 hasher (works on WeApp, H5, and Node with zero dependencies
 * and O(1) memory overhead even for 200k+ point tracks).
 */
export class Md5Hasher {
  private a0 = 0x67452301
  private b0 = 0xefcdab89
  private c0 = 0x98badcfe
  private d0 = 0x10325476
  private readonly block = new Uint8Array(64)
  private readonly words = new Uint32Array(16)
  private blockLen = 0
  private totalBytes = 0

  private compressBlock(): void {
    const blk = this.block
    const m = this.words
    for (let i = 0; i < 16; i += 1) {
      const o = i * 4
      m[i] = (blk[o] | (blk[o + 1] << 8) | (blk[o + 2] << 16) | (blk[o + 3] << 24)) >>> 0
    }

    let a = this.a0
    let b = this.b0
    let c = this.c0
    let d = this.d0

    for (let i = 0; i < 64; i += 1) {
      let f: number
      let g: number
      if (i < 16) {
        f = (b & c) | (~b & d)
        g = i
      } else if (i < 32) {
        f = (d & b) | (~d & c)
        g = (5 * i + 1) & 15
      } else if (i < 48) {
        f = b ^ c ^ d
        g = (3 * i + 5) & 15
      } else {
        f = c ^ (b | ~d)
        g = (7 * i) & 15
      }

      const sum = (a + f + MD5_K[i] + m[g]) >>> 0
      const shift = MD5_S[i]
      const rot = ((sum << shift) | (sum >>> (32 - shift))) >>> 0
      a = d
      d = c
      c = b
      b = (b + rot) >>> 0
    }

    this.a0 = (this.a0 + a) >>> 0
    this.b0 = (this.b0 + b) >>> 0
    this.c0 = (this.c0 + c) >>> 0
    this.d0 = (this.d0 + d) >>> 0
  }

  private pushByte(byte: number): void {
    this.block[this.blockLen] = byte & 0xff
    this.blockLen += 1
    this.totalBytes += 1
    if (this.blockLen === 64) {
      this.compressBlock()
      this.blockLen = 0
    }
  }

  updateAscii(str: string): this {
    for (let i = 0; i < str.length; i += 1) {
      this.pushByte(str.charCodeAt(i))
    }
    return this
  }

  updateUtf8(str: string): this {
    for (let i = 0; i < str.length; i += 1) {
      let code = str.charCodeAt(i)
      if (code < 0x80) {
        this.pushByte(code)
      } else if (code < 0x800) {
        this.pushByte(0xc0 | (code >> 6))
        this.pushByte(0x80 | (code & 0x3f))
      } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
        const next = str.charCodeAt(i + 1)
        if (next >= 0xdc00 && next <= 0xdfff) {
          code = 0x10000 + (((code - 0xd800) << 10) | (next - 0xdc00))
          i += 1
          this.pushByte(0xf0 | (code >> 18))
          this.pushByte(0x80 | ((code >> 12) & 0x3f))
          this.pushByte(0x80 | ((code >> 6) & 0x3f))
          this.pushByte(0x80 | (code & 0x3f))
        } else {
          this.pushByte(0xe0 | (code >> 12))
          this.pushByte(0x80 | ((code >> 6) & 0x3f))
          this.pushByte(0x80 | (code & 0x3f))
        }
      } else {
        this.pushByte(0xe0 | (code >> 12))
        this.pushByte(0x80 | ((code >> 6) & 0x3f))
        this.pushByte(0x80 | (code & 0x3f))
      }
    }
    return this
  }

  digestHex(): string {
    const bitLenLow = (this.totalBytes * 8) >>> 0
    const bitLenHigh = Math.floor(this.totalBytes / 0x20000000) >>> 0

    this.pushByte(0x80)
    while (this.blockLen !== 56) {
      this.pushByte(0x00)
    }

    for (let i = 0; i < 4; i += 1) {
      this.block[56 + i] = (bitLenLow >>> (i * 8)) & 0xff
    }
    for (let i = 0; i < 4; i += 1) {
      this.block[60 + i] = (bitLenHigh >>> (i * 8)) & 0xff
    }
    this.compressBlock()
    this.blockLen = 0

    return (
      wordToHexLE(this.a0) +
      wordToHexLE(this.b0) +
      wordToHexLE(this.c0) +
      wordToHexLE(this.d0)
    )
  }
}

export const md5Hex = (input: string): string => new Md5Hasher().updateUtf8(input).digestHex()

/**
 * Deterministic round-half-away-from-zero formatter matching Python
 * `server/geo_risk/gpx_parser.py::_format_fixed_half_up` bit-for-bit.
 */
const formatFixedHalfUp = (value: number, decimals: number): string => {
  const scale = 10 ** decimals
  const scaled = Math.floor(Math.abs(value) * scale + 0.5)
  if (scaled === 0) {
    return decimals > 0 ? `0.${'0'.repeat(decimals)}` : '0'
  }
  const sign = value < 0 ? '-' : ''
  const whole = Math.floor(scaled / scale)
  if (decimals <= 0) return `${sign}${whole}`
  const frac = String(scaled % scale).padStart(decimals, '0')
  return `${sign}${whole}.${frac}`
}

export type CanonicalTrackPointInput =
  | [number, number, number | null]
  | [number, number]
  | Pick<RoutePoint, 'latitude' | 'longitude' | 'elevation'>
  | { lat: number; lon: number; ele?: number | null }

/**
 * Computes canonical 32-char lowercase MD5 hex digest over track points `(lat, lon, ele)`.
 * Bit-for-bit identical to Python `compute_canonical_track_md5`.
 */
export const computeTrackMd5FromPoints = (
  points: ReadonlyArray<CanonicalTrackPointInput> | null | undefined
): string => {
  if (!Array.isArray(points) || points.length === 0) return ''

  const hasher = new Md5Hasher()
  hasher.updateAscii('ttg-track-v1')
  let prevLine = ''
  let validCount = 0

  for (let i = 0; i < points.length; i += 1) {
    const item = points[i]
    let latRaw: unknown
    let lonRaw: unknown
    let eleRaw: unknown

    if (Array.isArray(item)) {
      if (item.length < 2) continue
      latRaw = item[0]
      lonRaw = item[1]
      eleRaw = item.length >= 3 ? item[2] : null
    } else if (item && typeof item === 'object') {
      const obj = item as {
        lat?: unknown
        lon?: unknown
        ele?: unknown
        latitude?: unknown
        longitude?: unknown
        elevation?: unknown
      }
      latRaw = obj.lat !== undefined ? obj.lat : obj.latitude
      lonRaw = obj.lon !== undefined ? obj.lon : obj.longitude
      eleRaw = obj.ele !== undefined ? obj.ele : obj.elevation
    } else {
      continue
    }

    const lat = typeof latRaw === 'number' ? latRaw : Number(latRaw)
    const lon = typeof lonRaw === 'number' ? lonRaw : Number(lonRaw)
    if (
      !Number.isFinite(lat) ||
      !Number.isFinite(lon) ||
      lat < -90 ||
      lat > 90 ||
      lon < -180 ||
      lon > 180
    ) {
      continue
    }

    let eleStr = ''
    if (eleRaw !== null && eleRaw !== undefined && eleRaw !== '') {
      const ele = typeof eleRaw === 'number' ? eleRaw : Number(eleRaw)
      if (Number.isFinite(ele)) {
        eleStr = formatFixedHalfUp(ele, 1)
      }
    }

    const line = `${formatFixedHalfUp(lat, 6)},${formatFixedHalfUp(lon, 6)},${eleStr}`
    if (line === prevLine) continue
    prevLine = line
    validCount += 1
    hasher.updateAscii('\n')
    hasher.updateAscii(line)
  }

  return validCount > 0 ? hasher.digestHex() : ''
}

const fmtOpt = (val: number | undefined, decimals: number): string =>
  typeof val === 'number' && Number.isFinite(val) ? formatFixedHalfUp(val, decimals) : ''

/**
 * Fallback deterministic geometry MD5 used only when merging against legacy locally stored
 * reports that predate canonical `trackMd5`.
 */
export const computeLegacyReportGeometryMd5 = (
  report: Pick<
    RiskReport,
    'pointCount' | 'distanceKm' | 'ascentM' | 'descentM' | 'eleMinM' | 'eleMaxM' | 'mapOverlay'
  > | null | undefined
): string => {
  if (!report) return ''
  const overlay = report.mapOverlay
  if (
    !overlay ||
    !Array.isArray(overlay.startPoint) ||
    overlay.startPoint.length < 2 ||
    !Array.isArray(overlay.endPoint) ||
    overlay.endPoint.length < 2 ||
    !Array.isArray(overlay.bbox) ||
    overlay.bbox.length < 4
  ) {
    return ''
  }
  const pointCount =
    typeof report.pointCount === 'number' && Number.isFinite(report.pointCount)
      ? Math.round(report.pointCount)
      : 0
  if (pointCount <= 0) return ''

  const payload = [
    'ttg-legacy-geom-v1',
    String(pointCount),
    fmtOpt(report.distanceKm, 2),
    fmtOpt(report.ascentM, 0),
    fmtOpt(report.descentM, 0),
    fmtOpt(report.eleMinM, 1),
    fmtOpt(report.eleMaxM, 1),
    `${formatFixedHalfUp(overlay.startPoint[0], 5)},${formatFixedHalfUp(overlay.startPoint[1], 5)}`,
    `${formatFixedHalfUp(overlay.endPoint[0], 5)},${formatFixedHalfUp(overlay.endPoint[1], 5)}`,
    overlay.bbox.slice(0, 4).map((n) => formatFixedHalfUp(n, 5)).join(',')
  ].join('\n')

  return md5Hex(payload)
}
