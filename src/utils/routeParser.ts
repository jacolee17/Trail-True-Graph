import type {
  CompactRoutePayload,
  CompactRouteProvenance,
  ParsedRoute,
  RoutePoint
} from '@/types/route'

export const MAX_RAW_ROUTE_FILE_BYTES = 50 * 1024 * 1024 // 50 MB raw GPX/KML limit
export const MAX_CLEANED_ROUTE_POINTS = 500000 // Lossless cap for multi-day 1Hz tracks (no silent downsampling)
export const MAX_COMPACT_UPLOAD_BYTES = 24 * 1024 * 1024 // 24 MB safety ceiling for compact JSON upload
export const STREAM_CHUNK_BYTES = 256 * 1024 // 256 KB streaming chunk size

const EARTH_RADIUS_M = 6371000
const TO_RAD = Math.PI / 180

const haversineMeters = (lat1: number, lon1: number, lat2: number, lon2: number): number => {
  const dLat = (lat2 - lat1) * TO_RAD
  const dLon = (lon2 - lon1) * TO_RAD
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(lat1 * TO_RAD) * Math.cos(lat2 * TO_RAD) * Math.sin(dLon / 2) ** 2
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)))
}

const decodeXmlEntities = (value: string): string =>
  value
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, '&')
    .trim()

const toFiniteNumber = (value: string | undefined): number | undefined => {
  if (!value) return undefined
  const parsed = Number(value.trim())
  return Number.isFinite(parsed) ? parsed : undefined
}

const quantileSorted = (sorted: number[], q: number): number => {
  if (!sorted.length) return 0
  const idx = q * (sorted.length - 1)
  const lo = Math.floor(idx)
  const hi = Math.min(sorted.length - 1, lo + 1)
  return sorted[lo] + (idx - lo) * (sorted[hi] - sorted[lo])
}

/**
 * Pure-JS incremental UTF-8 decoder safe across arbitrary chunk byte boundaries
 * (works on all WeChat Mini Program iOS/Android runtimes even without TextDecoder).
 */
export class Utf8ChunkDecoder {
  private carry: Uint8Array = new Uint8Array(0)
  private readonly nativeDecoder: { decode: (input: Uint8Array, opts?: { stream?: boolean }) => string } | null

  constructor() {
    let decoder: { decode: (input: Uint8Array, opts?: { stream?: boolean }) => string } | null = null
    try {
      const TD = (globalThis as unknown as { TextDecoder?: new (enc: string) => { decode: (input: Uint8Array, opts?: { stream?: boolean }) => string } }).TextDecoder
      if (typeof TD === 'function') {
        decoder = new TD('utf-8')
      }
    } catch {
      decoder = null
    }
    this.nativeDecoder = decoder
  }

  decode(chunk: Uint8Array, flush = false): string {
    if (this.nativeDecoder) {
      return this.nativeDecoder.decode(chunk, { stream: !flush })
    }

    let bytes: Uint8Array
    if (this.carry.length > 0) {
      bytes = new Uint8Array(this.carry.length + chunk.length)
      bytes.set(this.carry, 0)
      bytes.set(chunk, this.carry.length)
      this.carry = new Uint8Array(0)
    } else {
      bytes = chunk
    }

    let end = bytes.length
    if (!flush && end > 0) {
      // Check trailing 1..3 bytes for an incomplete multi-byte UTF-8 sequence
      let back = 1
      while (back <= 3 && back <= end && (bytes[end - back] & 0xc0) === 0x80) {
        back += 1
      }
      if (back <= end) {
        const lead = bytes[end - back]
        let expected = 1
        if ((lead & 0xe0) === 0xc0) expected = 2
        else if ((lead & 0xf0) === 0xe0) expected = 3
        else if ((lead & 0xf8) === 0xf0) expected = 4
        if (expected > back) {
          this.carry = bytes.slice(end - back)
          end -= back
        }
      }
    }

    const parts: string[] = []
    const codeUnits: number[] = []
    const flushUnits = (): void => {
      if (!codeUnits.length) return
      parts.push(String.fromCharCode.apply(null, codeUnits))
      codeUnits.length = 0
    }
    let i = 0
    while (i < end) {
      const b0 = bytes[i++]
      if (b0 < 0x80) {
        codeUnits.push(b0)
      } else if ((b0 & 0xe0) === 0xc0 && i < end && (bytes[i] & 0xc0) === 0x80) {
        const b1 = bytes[i++]
        codeUnits.push(((b0 & 0x1f) << 6) | (b1 & 0x3f))
      } else if (
        (b0 & 0xf0) === 0xe0 &&
        i + 1 < end &&
        (bytes[i] & 0xc0) === 0x80 &&
        (bytes[i + 1] & 0xc0) === 0x80
      ) {
        const b1 = bytes[i++]
        const b2 = bytes[i++]
        codeUnits.push(((b0 & 0x0f) << 12) | ((b1 & 0x3f) << 6) | (b2 & 0x3f))
      } else if (
        (b0 & 0xf8) === 0xf0 &&
        i + 2 < end &&
        (bytes[i] & 0xc0) === 0x80 &&
        (bytes[i + 1] & 0xc0) === 0x80 &&
        (bytes[i + 2] & 0xc0) === 0x80
      ) {
        const b1 = bytes[i++]
        const b2 = bytes[i++]
        const b3 = bytes[i++]
        const cp =
          (((b0 & 0x07) << 18) | ((b1 & 0x3f) << 12) | ((b2 & 0x3f) << 6) | (b3 & 0x3f)) -
          0x10000
        codeUnits.push(0xd800 + (cp >> 10), 0xdc00 + (cp & 0x3ff))
      } else {
        // Invalid UTF-8 lead/sequence (e.g. GBK/GB18030 Chinese bytes): emit U+FFFD without swallowing ASCII '<'
        codeUnits.push(0xfffd)
      }
      if (codeUnits.length >= 4096) {
        flushUnits()
      }
    }
    flushUnits()
    return parts.join('')
  }
}

export interface CleanedRouteResult {
  route: ParsedRoute
  compactRoute: CompactRoutePayload
  cleanedSizeBytes: number
}

const ATTR_LAT_RE = /\blat\s*=\s*["']([^"']+)["']/i
const ATTR_LON_RE = /\blon\s*=\s*["']([^"']+)["']/i
const ATTR_CREATOR_RE = /\bcreator\s*=\s*["']([^"']+)["']/i
const TAG_ELE_RE = /<(?:[\w-]+:)?ele\b[^>]*>([^<]+)<\/(?:[\w-]+:)?ele>/i
const TAG_TIME_RE = /<(?:[\w-]+:)?time\b[^>]*>([^<]+)<\/(?:[\w-]+:)?time>/i
const TAG_NAME_RE = /<(?:[\w-]+:)?name\b[^>]*>([\s\S]*?)<\/(?:[\w-]+:)?name>/i
const TAG_HR_RE = /<(?:[\w-]+:)?hr\b[^>]*>\s*([+-]?\d+(?:\.\d+)?)\s*<\/(?:[\w-]+:)?hr>/i

// Hoisted stateful KML regexes (used with explicit lastIndex to avoid O(N^2) buf.slice copies on 200k+ point KMLs)
const KML_TAG_RE =
  /<!\[CDATA\[|<(?:\/)?(?:[\w-]+:)?(Style|StyleMap|description|Placemark|Point|LineString|LinearRing|MultiGeometry|Track|MultiTrack|coordinates|name|coord|when)(?=[\s/>])/gi
const KML_CLOSE_STYLE_RE = /<\/(?:[\w-]+:)?(?:Style|StyleMap)\s*>/gi
const KML_CLOSE_DESC_RE = /<\/(?:[\w-]+:)?description\s*>/gi
const KML_CLOSE_COORDS_RE = /<\/(?:[\w-]+:)?coordinates\s*>/gi
const KML_CLOSE_NAME_RE = /<\/(?:[\w-]+:)?name\s*>/gi
const KML_CLOSE_WHEN_RE = /<\/(?:[\w-]+:)?when\s*>/gi
const KML_CLOSE_COORD_RE = /<\/(?:[\w-]+:)?coord\s*>/gi

/**
 * Lossless streaming GPX/KML cleaner & parser:
 * - Zero DOM tree allocation (constant low memory on 50 MB+ files)
 * - Strips <extensions>, XML indentation/comments, KML <Style>, per-point <time> strings
 * - Preserves exact original lat/lon/ele precision and 100% of non-identical points (0 rounding, 0 thinning)
 * - Computes provenance/activity summary (timestamps, moving hours, speed p95, HR stats) on the fly
 */
export class RouteStreamCleaner {
  private readonly fileName: string
  private readonly originalSizeBytes?: number
  private format: 'gpx' | 'kml' | null = null
  private tail = ''
  private hasSeenData = false
  private hasSeenRootTag = false

  // Header metadata
  private creator = ''
  private metadataTime: string | null = null
  private trackName = ''
  private inMetadata = false
  private inTrkOrRte = false

  // KML streaming state
  private inKmlStyle = false
  private inKmlDescription = false
  private inKmlCdata = false
  private inKmlCoords = false
  private kmlCoordIsPoint = false
  private kmlCurrentPlacemarkName = ''
  private kmlInPlacemark = false
  private kmlInPoint = false
  private kmlTrackWhens: string[] = []
  private kmlTrackCoordIdx = 0
  private kmlTrackDeferredPtIdx: number[] = []
  private kmlTrackDeferredCumM: number[] = []
  private kmlTrackTrailingWhenIdx = 0

  // Geometry outputs (lossless)
  private readonly trkPoints: RoutePoint[] = []
  private readonly trkCompactPts: Array<[number, number, number | null]> = []
  private readonly rtePoints: RoutePoint[] = []
  private readonly rteCompactPts: Array<[number, number, number | null]> = []
  private readonly wpts: Array<[number, number, number | null, string]> = []

  // Provenance / real-activity audit accumulators (for primary point stream)
  private rawPointCount = 0
  private duplicateCount = 0
  private validTimeCount = 0
  private minEpochSec: number | null = null
  private maxEpochSec: number | null = null
  private cumDistM = 0
  private lastLat: number | null = null
  private lastLon: number | null = null
  private lastEle: number | null = null
  private anchorEpochSec: number | null = null
  private anchorCumM = 0
  private movingSec = 0
  private highSpeedGt25Count = 0
  private readonly speedsKmh: number[] = []
  private hrCount = 0
  private hrSum = 0
  private hrMax = 0

  constructor(fileName: string, originalSizeBytes?: number) {
    this.fileName = fileName
    this.originalSizeBytes = originalSizeBytes
    const lower = fileName.toLowerCase()
    if (lower.endsWith('.kml')) this.format = 'kml'
    else if (lower.endsWith('.gpx')) this.format = 'gpx'
  }

  feed(chunk: string): void {
    if (!chunk) return
    if (!this.hasSeenData && chunk.trim()) {
      this.hasSeenData = true
    }
    let buf = this.tail + chunk
    this.tail = ''

    // Detect root format if ambiguous
    if (!this.hasSeenRootTag) {
      const kmlIdx = buf.search(/<(?:[\w-]+:)?kml\b/i)
      const gpxIdx = buf.search(/<(?:[\w-]+:)?gpx\b/i)
      if (kmlIdx !== -1 && (gpxIdx === -1 || kmlIdx < gpxIdx)) {
        this.format = 'kml'
        this.hasSeenRootTag = true
      } else if (gpxIdx !== -1) {
        this.format = 'gpx'
        this.hasSeenRootTag = true
        const tagEnd = buf.indexOf('>', gpxIdx)
        if (tagEnd !== -1) {
          const gpxTag = buf.slice(gpxIdx, tagEnd + 1)
          const cm = ATTR_CREATOR_RE.exec(gpxTag)
          if (cm) this.creator = decodeXmlEntities(cm[1])
        }
      }
    }

    // Strip complete XML comments; hold incomplete trailing comment for next chunk
    buf = this.stripComments(buf)

    if (this.format === 'kml') {
      this.consumeKml(buf)
    } else {
      this.consumeGpx(buf)
    }
  }

  private stripComments(buf: string): string {
    let idx = buf.indexOf('<!--')
    if (idx === -1) return buf
    let out = ''
    let pos = 0
    while (idx !== -1) {
      out += buf.slice(pos, idx)
      const end = buf.indexOf('-->', idx + 4)
      if (end === -1) {
        // Keep trailing incomplete comment only if reasonably bounded
        this.tail = buf.slice(idx)
        return out
      }
      pos = end + 3
      idx = buf.indexOf('<!--', pos)
    }
    out += buf.slice(pos)
    return out
  }

  private resetKmlTrackState(): void {
    this.kmlTrackWhens = []
    this.kmlTrackCoordIdx = 0
    this.kmlTrackDeferredPtIdx = []
    this.kmlTrackDeferredCumM = []
    this.kmlTrackTrailingWhenIdx = 0
  }

  private recordPointTimestamp(epochSec: number, cumDistM: number): void {
    this.validTimeCount += 1
    if (this.minEpochSec === null || epochSec < this.minEpochSec) this.minEpochSec = epochSec
    if (this.maxEpochSec === null || epochSec > this.maxEpochSec) this.maxEpochSec = epochSec

    if (this.anchorEpochSec === null) {
      this.anchorEpochSec = epochSec
      this.anchorCumM = cumDistM
    } else {
      const dt = epochSec - this.anchorEpochSec
      const dd = cumDistM - this.anchorCumM
      if (dt >= 10.0 || dd >= 50.0) {
        if (dt > 0 && dt < 600.0) {
          const spdMs = dd / dt
          const spdKmh = spdMs * 3.6
          if (spdMs >= 0.25) {
            this.movingSec += dt
            if (this.speedsKmh.length < 200000) this.speedsKmh.push(spdKmh)
          }
          if (spdKmh > 25.0 && dd >= 100.0) {
            this.highSpeedGt25Count += 1
          }
        }
        this.anchorEpochSec = epochSec
        this.anchorCumM = cumDistM
      }
    }
  }

  private pushPoint(
    target: 'trk' | 'rte',
    lat: number,
    lon: number,
    ele: number | undefined,
    timeStr?: string,
    hrVal?: number
  ): number {
    if (
      !Number.isFinite(lat) ||
      !Number.isFinite(lon) ||
      Math.abs(lat) > 90 ||
      Math.abs(lon) > 180
    ) {
      return -1
    }
    const eleNorm = ele !== undefined && Number.isFinite(ele) ? ele : null

    if (target === 'trk') {
      this.rawPointCount += 1
      const epochMs = timeStr ? Date.parse(timeStr.trim()) : NaN
      const epochSec = Number.isFinite(epochMs) ? epochMs / 1000 : null

      if (hrVal !== undefined && Number.isFinite(hrVal) && hrVal > 0) {
        this.hrCount += 1
        this.hrSum += hrVal
        if (hrVal > this.hrMax) this.hrMax = hrVal
      }

      // Skip strictly identical consecutive points (mathematically 100% lossless)
      if (
        this.lastLat !== null &&
        this.lastLon !== null &&
        lat === this.lastLat &&
        lon === this.lastLon &&
        eleNorm === this.lastEle
      ) {
        this.duplicateCount += 1
        return -1
      }

      if (this.trkCompactPts.length >= MAX_CLEANED_ROUTE_POINTS) {
        throw new Error(
          `路线有效轨迹点超过 ${MAX_CLEANED_ROUTE_POINTS.toLocaleString()} 个，疑似多条路线合集，请拆分单条路线后上传`
        )
      }

      if (this.lastLat !== null && this.lastLon !== null) {
        this.cumDistM += haversineMeters(this.lastLat, this.lastLon, lat, lon)
      }
      this.lastLat = lat
      this.lastLon = lon
      this.lastEle = eleNorm

      if (epochSec !== null) {
        this.recordPointTimestamp(epochSec, this.cumDistM)
      }

      const ptIdx = this.trkPoints.length
      this.trkCompactPts.push([lat, lon, eleNorm])
      this.trkPoints.push({
        latitude: lat,
        longitude: lon,
        elevation: eleNorm === null ? undefined : eleNorm,
        timestamp: epochSec === null ? undefined : Math.round(epochSec * 1000),
        cumulativeDistanceM: 0
      })
      return ptIdx
    } else {
      if (this.rteCompactPts.length >= MAX_CLEANED_ROUTE_POINTS) return -1
      const prev = this.rteCompactPts[this.rteCompactPts.length - 1]
      if (prev && prev[0] === lat && prev[1] === lon && prev[2] === eleNorm) return -1
      this.rteCompactPts.push([lat, lon, eleNorm])
      this.rtePoints.push({
        latitude: lat,
        longitude: lon,
        elevation: eleNorm === null ? undefined : eleNorm,
        cumulativeDistanceM: 0
      })
      return -1
    }
  }

  private consumeGpxHeaderSegment(seg: string): void {
    if (!seg) return
    if (!this.creator) {
      const gm = /<(?:[\w-]+:)?gpx\b[^>]*>/i.exec(seg)
      if (gm) {
        const cm = ATTR_CREATOR_RE.exec(gm[0])
        if (cm) this.creator = decodeXmlEntities(cm[1])
      }
    }
    if (/<(?:[\w-]+:)?metadata\b/i.test(seg)) this.inMetadata = true
    if (this.inMetadata && !this.metadataTime) {
      const tm = TAG_TIME_RE.exec(seg)
      if (tm) this.metadataTime = tm[1].trim()
    }
    if (/<\/(?:[\w-]+:)?metadata>/i.test(seg)) this.inMetadata = false

    if (/<(?:[\w-]+:)?(?:trk|rte)\b/i.test(seg)) this.inTrkOrRte = true
    if (this.inTrkOrRte && !this.trackName) {
      const nm = TAG_NAME_RE.exec(seg)
      if (nm) this.trackName = decodeXmlEntities(nm[1])
    }
  }

  private consumeGpx(buf: string): void {
    const openRe = /<(?:[\w-]+:)?(trkpt|rtept|wpt)(?=[\s/>])/gi
    const closeTrkptRe = /<\/(?:[\w-]+:)?trkpt\s*>/gi
    const closeRteptRe = /<\/(?:[\w-]+:)?rtept\s*>/gi
    const closeWptRe = /<\/(?:[\w-]+:)?wpt\s*>/gi
    let pos = 0

    while (pos < buf.length) {
      openRe.lastIndex = pos
      const m = openRe.exec(buf)
      if (!m) {
        const rest = buf.slice(pos)
        // Preserve trailing incomplete tag fragment (e.g. "<trkp" or unclosed "<name>...")
        const lastLt = rest.lastIndexOf('<')
        if (lastLt !== -1 && rest.length - lastLt <= 256) {
          this.consumeGpxHeaderSegment(rest.slice(0, lastLt))
          this.tail = rest.slice(lastLt) + this.tail
        } else {
          this.consumeGpxHeaderSegment(rest)
        }
        return
      }

      const openIdx = m.index
      const tagName = m[1].toLowerCase()
      if (openIdx > pos && (!this.creator || !this.trackName || !this.metadataTime)) {
        this.consumeGpxHeaderSegment(buf.slice(pos, openIdx))
      }

      const openTagEnd = buf.indexOf('>', openIdx)
      if (openTagEnd === -1) {
        this.tail = buf.slice(openIdx) + this.tail
        return
      }

      const openTag = buf.slice(openIdx, openTagEnd + 1)
      const isSelfClosing = openTag.endsWith('/>')
      let inner = ''
      let nextPos = openTagEnd + 1

      if (!isSelfClosing) {
        const closeRe =
          tagName === 'trkpt' ? closeTrkptRe : tagName === 'wpt' ? closeWptRe : closeRteptRe
        closeRe.lastIndex = openTagEnd + 1
        const cm = closeRe.exec(buf)
        if (!cm) {
          // Wait for remaining bytes of this point tag in next chunk
          this.tail = buf.slice(openIdx) + this.tail
          return
        }
        inner = buf.slice(openTagEnd + 1, cm.index)
        nextPos = cm.index + cm[0].length
      }

      const latM = ATTR_LAT_RE.exec(openTag)
      const lonM = ATTR_LON_RE.exec(openTag)
      const lat = toFiniteNumber(latM?.[1])
      const lon = toFiniteNumber(lonM?.[1])

      if (lat !== undefined && lon !== undefined) {
        const eleM = inner ? TAG_ELE_RE.exec(inner) : null
        const ele = toFiniteNumber(eleM?.[1])

        if (tagName === 'wpt') {
          const nameM = inner ? TAG_NAME_RE.exec(inner) : null
          const wName = nameM ? decodeXmlEntities(nameM[1]) : ''
          this.wpts.push([lat, lon, ele ?? null, wName])
        } else if (tagName === 'trkpt') {
          const timeM = inner ? TAG_TIME_RE.exec(inner) : null
          const hrM = inner ? TAG_HR_RE.exec(inner) : null
          const hr = toFiniteNumber(hrM?.[1])
          this.pushPoint('trk', lat, lon, ele, timeM?.[1], hr)
        } else if (tagName === 'rtept') {
          this.pushPoint('rte', lat, lon, ele)
        }
      }

      pos = nextPos
    }
  }

  private parseKmlTuple(tuple: string): void {
    const trimmed = tuple.trim()
    if (!trimmed) return
    const parts = trimmed.split(',')
    if (parts.length < 2) return
    const lon = toFiniteNumber(parts[0])
    const lat = toFiniteNumber(parts[1])
    const ele = toFiniteNumber(parts[2])
    if (lat === undefined || lon === undefined) return
    if (this.kmlCoordIsPoint) {
      this.wpts.push([lat, lon, ele ?? null, this.kmlCurrentPlacemarkName || '路标'])
    } else {
      this.pushPoint('trk', lat, lon, ele)
    }
  }

  private feedKmlCoordinateText(text: string): void {
    const cleaned = text.replace(/<!\[CDATA\[|\]\]>/g, '').replace(/\s*,\s*/g, ',')
    const tokens = cleaned.split(/\s+/)
    for (let i = 0; i < tokens.length; i += 1) {
      this.parseKmlTuple(tokens[i])
    }
  }

  private consumeKml(buf: string): void {
    let pos = 0
    while (pos < buf.length) {
      if (this.inKmlCdata) {
        const endCdata = buf.indexOf(']]>', pos)
        if (endCdata === -1) {
          this.tail = buf.slice(Math.max(pos, buf.length - 4)) + this.tail
          return
        }
        pos = endCdata + 3
        this.inKmlCdata = false
        continue
      }

      if (this.inKmlStyle) {
        KML_CLOSE_STYLE_RE.lastIndex = pos
        const sm = KML_CLOSE_STYLE_RE.exec(buf)
        if (!sm) {
          this.tail = buf.slice(Math.max(pos, buf.length - 24)) + this.tail
          return
        }
        pos = sm.index + sm[0].length
        this.inKmlStyle = false
        continue
      }

      if (this.inKmlDescription) {
        KML_CLOSE_DESC_RE.lastIndex = pos
        const dm = KML_CLOSE_DESC_RE.exec(buf)
        if (!dm) {
          this.tail = buf.slice(Math.max(pos, buf.length - 24)) + this.tail
          return
        }
        pos = dm.index + dm[0].length
        this.inKmlDescription = false
        continue
      }

      if (this.inKmlCoords) {
        KML_CLOSE_COORDS_RE.lastIndex = pos
        const cm = KML_CLOSE_COORDS_RE.exec(buf)
        if (cm) {
          const body = buf.slice(pos, cm.index)
          this.feedKmlCoordinateText(body)
          pos = cm.index + cm[0].length
          this.inKmlCoords = false
          this.kmlCoordIsPoint = false
          continue
        }
        // Stream complete whitespace-delimited tuples; hold trailing fragment (and any comma-spaced tuple)
        const slice = buf.slice(pos)
        const normalized = slice.replace(/<!\[CDATA\[|\]\]>/g, '').replace(/\s*,\s*/g, ',')
        const lastWs = Math.max(
          normalized.lastIndexOf(' '),
          normalized.lastIndexOf('\n'),
          normalized.lastIndexOf('\r'),
          normalized.lastIndexOf('\t')
        )
        if (lastWs !== -1) {
          const safeChunk = normalized.slice(0, lastWs)
          const tailPart = normalized.slice(lastWs + 1)
          // If safeChunk ends with comma (incomplete comma-separated tuple), keep whole slice in tail
          if (safeChunk.endsWith(',')) {
            this.tail = normalized + this.tail
          } else {
            this.feedKmlCoordinateText(safeChunk)
            this.tail = tailPart + this.tail
          }
        } else {
          this.tail = normalized + this.tail
        }
        return
      }

      KML_TAG_RE.lastIndex = pos
      const m = KML_TAG_RE.exec(buf)
      if (!m) {
        const rest = buf.slice(pos)
        const lastLt = rest.lastIndexOf('<')
        if (lastLt !== -1 && rest.length - lastLt <= 256) {
          this.tail = rest.slice(lastLt) + this.tail
        }
        return
      }

      const openIdx = m.index
      const fullStart = m[0]

      if (fullStart === '<![CDATA[') {
        const endCdata = buf.indexOf(']]>', openIdx + 9)
        if (endCdata === -1) {
          this.inKmlCdata = true
          this.tail = buf.slice(Math.max(openIdx + 9, buf.length - 4)) + this.tail
          return
        }
        pos = endCdata + 3
        continue
      }

      const isClosing = fullStart.startsWith('</')
      const localName = m[1].toLowerCase()
      const tagEnd = buf.indexOf('>', openIdx)
      if (tagEnd === -1) {
        this.tail = buf.slice(openIdx) + this.tail
        return
      }

      const isSelfClosing = !isClosing && buf[tagEnd - 1] === '/'
      if (isSelfClosing) {
        pos = tagEnd + 1
        continue
      }

      if (!isClosing && (localName === 'style' || localName === 'stylemap')) {
        this.inKmlStyle = true
        pos = tagEnd + 1
        continue
      }

      if (!isClosing && localName === 'description') {
        this.inKmlDescription = true
        pos = tagEnd + 1
        continue
      }

      if (localName === 'placemark') {
        this.kmlInPlacemark = !isClosing
        this.kmlCurrentPlacemarkName = ''
        this.kmlInPoint = false
        this.resetKmlTrackState()
        pos = tagEnd + 1
        continue
      }

      if (localName === 'point') {
        this.kmlInPoint = !isClosing
        pos = tagEnd + 1
        continue
      }

      if (
        localName === 'linestring' ||
        localName === 'linearring' ||
        localName === 'multigeometry' ||
        localName === 'track' ||
        localName === 'multitrack'
      ) {
        if (!isClosing) {
          this.kmlInPoint = false
        }
        if (localName === 'track') {
          this.resetKmlTrackState()
        }
        pos = tagEnd + 1
        continue
      }

      if (!isClosing && localName === 'name') {
        KML_CLOSE_NAME_RE.lastIndex = tagEnd + 1
        const cm = KML_CLOSE_NAME_RE.exec(buf)
        if (!cm) {
          // Guard against corrupted/unclosed <name> swallowing the entire file
          if (buf.length - openIdx > 4096) {
            pos = tagEnd + 1
            continue
          }
          this.tail = buf.slice(openIdx) + this.tail
          return
        }
        const text = decodeXmlEntities(buf.slice(tagEnd + 1, cm.index))
        if (this.kmlInPlacemark) {
          if (!this.kmlCurrentPlacemarkName) this.kmlCurrentPlacemarkName = text
        } else if (!this.trackName) {
          this.trackName = text
        }
        pos = cm.index + cm[0].length
        continue
      }

      if (!isClosing && localName === 'when') {
        let innerEnd = -1
        let nextPos = -1
        const closeLt = buf.indexOf('<', tagEnd + 1)
        if (closeLt !== -1 && buf[closeLt + 1] === '/') {
          const closeGt = buf.indexOf('>', closeLt + 2)
          if (closeGt !== -1) {
            innerEnd = closeLt
            nextPos = closeGt + 1
          }
        } else if (closeLt !== -1) {
          KML_CLOSE_WHEN_RE.lastIndex = tagEnd + 1
          const cm = KML_CLOSE_WHEN_RE.exec(buf)
          if (cm) {
            innerEnd = cm.index
            nextPos = cm.index + cm[0].length
          }
        }
        if (innerEnd === -1) {
          if (buf.length - openIdx > 256) {
            pos = tagEnd + 1
            continue
          }
          this.tail = buf.slice(openIdx) + this.tail
          return
        }
        const whenText = buf.slice(tagEnd + 1, innerEnd).trim()
        if (this.kmlTrackWhens.length === 0 && this.kmlTrackCoordIdx > 0) {
          // 2bulu TbuluKmlVersion2 order: <gx:coord> tags precede <when> tags
          const wIdx = this.kmlTrackTrailingWhenIdx
          this.kmlTrackTrailingWhenIdx += 1
          if (whenText && wIdx < this.kmlTrackDeferredPtIdx.length) {
            const ptIdx = this.kmlTrackDeferredPtIdx[wIdx]
            if (ptIdx >= 0) {
              const epochMs = Date.parse(whenText)
              if (Number.isFinite(epochMs)) {
                const epochSec = epochMs / 1000
                this.recordPointTimestamp(epochSec, this.kmlTrackDeferredCumM[wIdx])
                this.trkPoints[ptIdx].timestamp = Math.round(epochSec * 1000)
              }
            }
          }
        } else if (whenText) {
          this.kmlTrackWhens.push(whenText)
        }
        pos = nextPos
        continue
      }

      if (!isClosing && localName === 'coordinates') {
        this.inKmlCoords = true
        this.kmlCoordIsPoint = this.kmlInPoint
        pos = tagEnd + 1
        continue
      }

      if (!isClosing && localName === 'coord') {
        let innerEnd = -1
        let nextPos = -1
        const closeLt = buf.indexOf('<', tagEnd + 1)
        if (closeLt !== -1 && buf[closeLt + 1] === '/') {
          const closeGt = buf.indexOf('>', closeLt + 2)
          if (closeGt !== -1) {
            innerEnd = closeLt
            nextPos = closeGt + 1
          }
        } else if (closeLt !== -1) {
          KML_CLOSE_COORD_RE.lastIndex = tagEnd + 1
          const cm = KML_CLOSE_COORD_RE.exec(buf)
          if (cm) {
            innerEnd = cm.index
            nextPos = cm.index + cm[0].length
          }
        }
        if (innerEnd === -1) {
          if (buf.length - openIdx > 256) {
            pos = tagEnd + 1
            continue
          }
          this.tail = buf.slice(openIdx) + this.tail
          return
        }
        const rawCoord = buf.slice(tagEnd + 1, innerEnd).trim()
        const parts = rawCoord.includes(',') ? rawCoord.split(/\s*,\s*/) : rawCoord.split(/\s+/)
        if (parts.length >= 2) {
          const lon = toFiniteNumber(parts[0])
          const lat = toFiniteNumber(parts[1])
          const ele = toFiniteNumber(parts[2])
          if (lat !== undefined && lon !== undefined) {
            const whenStr =
              this.kmlTrackCoordIdx < this.kmlTrackWhens.length
                ? this.kmlTrackWhens[this.kmlTrackCoordIdx]
                : undefined
            this.kmlTrackCoordIdx += 1
            const ptIdx = this.pushPoint('trk', lat, lon, ele, whenStr)
            if (this.kmlTrackWhens.length === 0) {
              this.kmlTrackDeferredPtIdx.push(ptIdx)
              this.kmlTrackDeferredCumM.push(this.cumDistM)
            }
          }
        }
        pos = nextPos
        continue
      }

      pos = tagEnd + 1
    }
  }

  finish(): CleanedRouteResult {
    if (!this.hasSeenData) {
      throw new Error('路线文件为空')
    }
    // Flush any remaining tail in KML coordinates mode
    if (this.inKmlCoords && this.tail.trim()) {
      this.feedKmlCoordinateText(this.tail)
      this.tail = ''
    }

    const useTrk = this.trkPoints.length >= 2
    const points = useTrk ? this.trkPoints : this.rtePoints
    const compactPts = useTrk ? this.trkCompactPts : this.rteCompactPts
    const fmt: 'gpx' | 'kml' = this.format === 'kml' ? 'kml' : 'gpx'

    if (points.length < 2) {
      throw new Error('有效轨迹点少于 2 个，无法形成路线')
    }

    const effectiveRawCount = useTrk ? Math.max(this.rawPointCount, points.length) : points.length
    const hasTimestamps =
      useTrk && this.validTimeCount >= Math.max(2, Math.floor(0.8 * points.length))

    let startTimeUtc: string | null = null
    let endTimeUtc: string | null = null
    let elapsedHours: number | null = null
    let movingHours: number | null = null
    let daysSpanned: number | null = null
    let speedP95Kmh: number | null = null

    if (hasTimestamps && this.minEpochSec !== null && this.maxEpochSec !== null) {
      startTimeUtc = new Date(this.minEpochSec * 1000).toISOString()
      endTimeUtc = new Date(this.maxEpochSec * 1000).toISOString()
      elapsedHours = Number(((this.maxEpochSec - this.minEpochSec) / 3600).toFixed(2))
      movingHours = Number((this.movingSec / 3600).toFixed(2))
      const dayStart = Math.floor((this.minEpochSec + 8 * 3600) / 86400)
      const dayEnd = Math.floor((this.maxEpochSec + 8 * 3600) / 86400)
      daysSpanned = dayEnd - dayStart + 1
      if (this.speedsKmh.length > 0) {
        this.speedsKmh.sort((a, b) => a - b)
        speedP95Kmh = Number(quantileSorted(this.speedsKmh, 0.95).toFixed(2))
      }
    }

    const provenance: CompactRouteProvenance = {
      raw_point_count: effectiveRawCount,
      cleaned_point_count: compactPts.length,
      duplicate_points_removed: useTrk ? this.duplicateCount : 0,
      has_trackpoint_timestamps: hasTimestamps,
      timestamp_ratio: Number(
        Math.min(1, this.validTimeCount / Math.max(1, points.length)).toFixed(4)
      ),
      metadata_time: this.metadataTime,
      start_time_utc: startTimeUtc,
      end_time_utc: endTimeUtc,
      elapsed_hours: elapsedHours,
      moving_hours: movingHours,
      days_spanned: daysSpanned,
      speed_p95_kmh: speedP95Kmh,
      high_speed_segments_gt25kmh: hasTimestamps ? this.highSpeedGt25Count : 0,
      has_hr: this.hrCount > 0,
      hr_avg: this.hrCount > 0 ? Number((this.hrSum / this.hrCount).toFixed(1)) : null,
      hr_max: this.hrCount > 0 ? Number(this.hrMax.toFixed(1)) : null,
      source_classification: hasTimestamps
        ? 'real_recorded_activity'
        : 'planned_or_stripped_route'
    }

    const defaultName = fmt === 'kml' ? '导入的 KML 路线' : '导入的 GPX 路线'
    const resolvedName = this.trackName || defaultName

    const compactRoute: CompactRoutePayload = {
      schema: 'compact-route/1.0',
      file_name: this.fileName,
      track_name: resolvedName,
      track_type: fmt,
      creator: this.creator,
      metadata_time: this.metadataTime,
      original_size_bytes: this.originalSizeBytes,
      provenance,
      wpts: this.wpts,
      pts: compactPts
    }

    // Approximate serialized compact JSON size without allocating an extra multi-MB string
    const cleanedSizeBytes =
      compactPts.length * 36 + this.wpts.length * 72 + 512

    return {
      route: {
        name: resolvedName,
        points
      },
      compactRoute,
      cleanedSizeBytes
    }
  }
}

export const cleanAndParseRouteXml = (
  content: string,
  fileName: string,
  originalSizeBytes?: number
): CleanedRouteResult => {
  if (!content || !content.trim()) throw new Error('路线文件为空')
  if (content.length > MAX_RAW_ROUTE_FILE_BYTES) {
    throw new Error('文件超过 50 MB，请拆分单条路线后上传')
  }

  const cleaner = new RouteStreamCleaner(fileName, originalSizeBytes ?? content.length)
  for (let offset = 0; offset < content.length; offset += STREAM_CHUNK_BYTES) {
    cleaner.feed(content.slice(offset, offset + STREAM_CHUNK_BYTES))
  }
  const result = cleaner.finish()
  console.info('[RouteParser] lossless clean complete', {
    fileName,
    rawPoints: result.compactRoute.provenance.raw_point_count,
    cleanedPoints: result.compactRoute.provenance.cleaned_point_count,
    duplicatesRemoved: result.compactRoute.provenance.duplicate_points_removed,
    waypoints: result.compactRoute.wpts.length,
    hasElevation: result.route.points.some((point) => point.elevation !== undefined)
  })
  return result
}

export const parseRouteXml = (content: string, fileName: string): ParsedRoute =>
  cleanAndParseRouteXml(content, fileName).route
