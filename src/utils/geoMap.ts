import type {
  MapOverlayMarker,
  MapOverlayZone,
  ParsedRoute,
  ProfilePoint,
  RiskTone,
  RouteMapOverlay,
  RouteSegment
} from '@/types/route'

export const RISK_TONE_HEX: Record<RiskTone, string> = {
  safe: '#14c47d',
  caution: '#f7b500',
  uncertain: '#ff6b2b',
  critical: '#f03e3e',
  extreme: '#c81e1e',
  unknown: '#8a9bb0'
}

export const RISK_TONE_SHORT_LABEL: Record<RiskTone, string> = {
  safe: '安全可通',
  caution: '基本可通',
  uncertain: '谨慎通行',
  critical: '高风险',
  extreme: '极高风险',
  unknown: '状态待核验'
}

export const resolveZoneRiskLabel = (
  zone: Pick<MapOverlayZone, 'tone' | 'badge' | 'coupledDanger' | 'riskLevel'>,
  overrideLevel?: string
): string => {
  const raw = (overrideLevel || zone.riskLevel || '').trim()
  if (raw) {
    if (raw.startsWith('极高风险')) return '极高风险'
    return raw
  }
  if (zone.coupledDanger || zone.badge === '🔴🔴' || zone.tone === 'extreme') {
    return '极高风险'
  }
  return RISK_TONE_SHORT_LABEL[zone.tone] || RISK_TONE_SHORT_LABEL.unknown
}

export const isHighRiskOrAboveZone = (
  zone: Pick<MapOverlayZone, 'tone' | 'badge' | 'coupledDanger' | 'riskLevel'>,
  overrideLevel?: string
): boolean => {
  if (
    zone.tone === 'critical' ||
    zone.tone === 'extreme' ||
    zone.coupledDanger ||
    zone.badge === '🔴🔴'
  ) {
    return true
  }
  return resolveZoneRiskLabel(zone, overrideLevel).includes('高风险')
}

const formatTransitionKm = (km: number): string => {
  const clamped = Math.max(0.1, km)
  return String(Number(clamped.toFixed(1)))
}

const HIGH_RISK_APPROACH_KM = 5.0

const PI = Math.PI
const SEMI_MAJOR_A = 6378245.0
const EE = 0.00669342162296594323
const EARTH_RADIUS_KM = 6371.0088

export const isOutOfChina = (lat: number, lon: number): boolean =>
  lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271

const transformLat = (x: number, y: number): number => {
  let ret =
    -100.0 +
    2.0 * x +
    3.0 * y +
    0.2 * y * y +
    0.1 * x * y +
    0.2 * Math.sqrt(Math.abs(x))
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0
  ret += ((20.0 * Math.sin(y * PI) + 40.0 * Math.sin((y / 3.0) * PI)) * 2.0) / 3.0
  ret += ((160.0 * Math.sin((y / 12.0) * PI) + 320.0 * Math.sin((y * PI) / 30.0)) * 2.0) / 3.0
  return ret
}

const transformLon = (x: number, y: number): number => {
  let ret =
    300.0 +
    x +
    2.0 * y +
    0.1 * x * x +
    0.1 * x * y +
    0.1 * Math.sqrt(Math.abs(x))
  ret += ((20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0) / 3.0
  ret += ((20.0 * Math.sin(x * PI) + 40.0 * Math.sin((x / 3.0) * PI)) * 2.0) / 3.0
  ret += ((150.0 * Math.sin((x / 12.0) * PI) + 300.0 * Math.sin((x / 30.0) * PI)) * 2.0) / 3.0
  return ret
}

/**
 * Convert WGS-84 (GPX / OSM / Copernicus DEM) -> GCJ-02 (WeChat native Map / Tencent Map).
 * Coordinates outside mainland China are returned unchanged.
 */
export const wgs84ToGcj02 = (lat: number, lon: number): [number, number] => {
  if (isOutOfChina(lat, lon)) return [lat, lon]
  let dLat = transformLat(lon - 105.0, lat - 35.0)
  let dLon = transformLon(lon - 105.0, lat - 35.0)
  const radLat = (lat / 180.0) * PI
  let magic = Math.sin(radLat)
  magic = 1 - EE * magic * magic
  const sqrtMagic = Math.sqrt(magic)
  dLat = (dLat * 180.0) / (((SEMI_MAJOR_A * (1 - EE)) / (magic * sqrtMagic)) * PI)
  dLon = (dLon * 180.0) / ((SEMI_MAJOR_A / sqrtMagic) * Math.cos(radLat) * PI)
  return [lat + dLat, lon + dLon]
}

/**
 * Inverse GCJ-02 -> WGS-84 (2-iteration Newton refinement, < 0.5m residual error).
 */
export const gcj02ToWgs84 = (lat: number, lon: number): [number, number] => {
  if (isOutOfChina(lat, lon)) return [lat, lon]
  let wLat = lat
  let wLon = lon
  for (let i = 0; i < 3; i += 1) {
    const [gLat, gLon] = wgs84ToGcj02(wLat, wLon)
    wLat += lat - gLat
    wLon += lon - gLon
  }
  return [wLat, wLon]
}

export const haversineKm = (lat1: number, lon1: number, lat2: number, lon2: number): number => {
  const rLat1 = (lat1 * PI) / 180
  const rLat2 = (lat2 * PI) / 180
  const dLat = rLat2 - rLat1
  const dLon = ((lon2 - lon1) * PI) / 180
  const a =
    Math.sin(dLat * 0.5) ** 2 + Math.cos(rLat1) * Math.cos(rLat2) * Math.sin(dLon * 0.5) ** 2
  return 2 * EARTH_RADIUS_KM * Math.asin(Math.min(1, Math.sqrt(Math.max(0, a))))
}

const perpDistanceM = (
  pLat: number,
  pLon: number,
  aLat: number,
  aLon: number,
  bLat: number,
  bLon: number,
  cosLat: number
): { distM: number; t: number } => {
  const mPerDegLat = 111320
  const mPerDegLon = 111320 * Math.max(0.05, cosLat)
  const px = (pLon - aLon) * mPerDegLon
  const py = (pLat - aLat) * mPerDegLat
  const bx = (bLon - aLon) * mPerDegLon
  const by = (bLat - aLat) * mPerDegLat
  const segLenSq = bx * bx + by * by
  if (segLenSq <= 1e-9) {
    return { distM: Math.hypot(px, py), t: 0 }
  }
  const t = Math.max(0, Math.min(1, (px * bx + py * by) / segLenSq))
  return { distM: Math.hypot(px - t * bx, py - t * by), t }
}

export const bboxIntersects = (
  a: [number, number, number, number],
  b: [number, number, number, number],
  padDeg = 0.02
): boolean =>
  !(
    a[2] + padDeg < b[0] ||
    a[0] - padDeg > b[2] ||
    a[3] + padDeg < b[1] ||
    a[1] - padDeg > b[3]
  )

export const computeOverlayDistancesKm = (
  latWgs84: number,
  lonWgs84: number,
  overlay: RouteMapOverlay
): { distanceToTrackKm: number; distanceToStartKm: number } => {
  const distStart = haversineKm(latWgs84, lonWgs84, overlay.startPoint[0], overlay.startPoint[1])
  const cosLat = Math.cos((latWgs84 * PI) / 180)
  let bestM = distStart * 1000
  for (const zone of overlay.zones) {
    const pts = zone.points
    for (let i = 0; i < pts.length - 1; i += 1) {
      const { distM } = perpDistanceM(
        latWgs84,
        lonWgs84,
        pts[i][0],
        pts[i][1],
        pts[i + 1][0],
        pts[i + 1][1],
        cosLat
      )
      if (distM < bestM) bestM = distM
    }
  }
  return {
    distanceToTrackKm: Number((bestM / 1000).toFixed(3)),
    distanceToStartKm: Number(distStart.toFixed(3))
  }
}

export const formatDistanceShort = (km?: number | null): string => {
  if (km === undefined || km === null || !Number.isFinite(km)) return '—'
  if (km < 1) return `${Math.max(10, Math.round(km * 1000))} m`
  if (km < 20) return `${km.toFixed(1)} km`
  return `${Math.round(km)} km`
}

const simplifyRdp = (
  points: Array<[number, number]>,
  epsilonM: number,
  maxPoints: number
): Array<[number, number]> => {
  const n = points.length
  if (n <= 2) {
    return points.map(([lat, lon]) => [Number(lat.toFixed(6)), Number(lon.toFixed(6))])
  }
  const cosLat = Math.cos((points[Math.floor(n / 2)][0] * PI) / 180)
  const runPass = (eps: number): number[] => {
    const keep = new Uint8Array(n)
    keep[0] = 1
    keep[n - 1] = 1
    const stack: Array<[number, number]> = [[0, n - 1]]
    while (stack.length > 0) {
      const pair = stack.pop()!
      const start = pair[0]
      const end = pair[1]
      if (end - start <= 1) continue
      let maxD = -1
      let maxIdx = -1
      const a = points[start]
      const b = points[end]
      for (let i = start + 1; i < end; i += 1) {
        const { distM } = perpDistanceM(points[i][0], points[i][1], a[0], a[1], b[0], b[1], cosLat)
        if (distM > maxD) {
          maxD = distM
          maxIdx = i
        }
      }
      if (maxD > eps && maxIdx !== -1) {
        keep[maxIdx] = 1
        stack.push([start, maxIdx], [maxIdx, end])
      }
    }
    const idxs: number[] = []
    for (let i = 0; i < n; i += 1) {
      if (keep[i]) idxs.push(i)
    }
    return idxs
  }

  let eps = Math.max(2, epsilonM)
  let idxs = runPass(eps)
  for (let tries = 0; tries < 5 && idxs.length > maxPoints; tries += 1) {
    eps *= 1.8
    idxs = runPass(eps)
  }
  if (idxs.length > maxPoints && maxPoints >= 2) {
    const picked: number[] = [idxs[0]]
    const step = (idxs.length - 1) / (maxPoints - 1)
    for (let k = 1; k < maxPoints - 1; k += 1) {
      picked.push(idxs[Math.round(k * step)])
    }
    picked.push(idxs[idxs.length - 1])
    idxs = Array.from(new Set(picked)).sort((a, b) => a - b)
  }

  const result: Array<[number, number]> = []
  for (const i of idxs) {
    const coord: [number, number] = [Number(points[i][0].toFixed(6)), Number(points[i][1].toFixed(6))]
    const prev = result[result.length - 1]
    if (!prev || prev[0] !== coord[0] || prev[1] !== coord[1]) {
      result.push(coord)
    }
  }
  if (result.length === 1) {
    const last = points[n - 1]
    result.push([Number(last[0].toFixed(6)), Number(last[1].toFixed(6))])
  }
  return result
}

/**
 * Build a WGS-84 risk-colored RouteMapOverlay locally for offline fallback reports
 * so user-analyzed routes always work on the Live Map even without backend connectivity.
 */
export const buildLocalMapOverlay = (
  route: ParsedRoute,
  segments: RouteSegment[],
  maxTotalPoints = 320
): RouteMapOverlay | undefined => {
  const pts = route.points
  if (pts.length < 2) return undefined

  const cumKm = new Float64Array(pts.length)
  let minLat = pts[0].latitude
  let maxLat = pts[0].latitude
  let minLon = pts[0].longitude
  let maxLon = pts[0].longitude

  for (let i = 1; i < pts.length; i += 1) {
    cumKm[i] =
      cumKm[i - 1] +
      haversineKm(pts[i - 1].latitude, pts[i - 1].longitude, pts[i].latitude, pts[i].longitude)
    if (pts[i].latitude < minLat) minLat = pts[i].latitude
    if (pts[i].latitude > maxLat) maxLat = pts[i].latitude
    if (pts[i].longitude < minLon) minLon = pts[i].longitude
    if (pts[i].longitude > maxLon) maxLon = pts[i].longitude
  }

  const totalKm = Math.max(0.01, cumKm[pts.length - 1])
  const effectiveSegs: RouteSegment[] =
    segments.length > 0
      ? segments
      : [
          {
            id: 'zone-1',
            label: `0–${totalKm.toFixed(1)} km`,
            startKm: 0,
            endKm: totalKm,
            road: { status: 'unknown', level: '待核验', tone: 'unknown', reasons: [] },
            terrain: { status: 'unknown', level: '待核验', tone: 'unknown', reasons: [] },
            fitness: { status: 'unknown', level: '待核验', tone: 'unknown', reasons: [] },
            evidence: [],
            priority: 1,
            conclusion: '',
            advice: ''
          }
        ]

  const zones: MapOverlayZone[] = []
  const markers: MapOverlayMarker[] = [
    {
      id: 'start',
      kind: 'start',
      label: '起点',
      tone: 'safe',
      lat: Number(pts[0].latitude.toFixed(6)),
      lon: Number(pts[0].longitude.toFixed(6)),
      km: 0
    },
    {
      id: 'end',
      kind: 'end',
      label: '终点',
      tone: 'safe',
      lat: Number(pts[pts.length - 1].latitude.toFixed(6)),
      lon: Number(pts[pts.length - 1].longitude.toFixed(6)),
      km: Number(totalKm.toFixed(2))
    }
  ]

  let cursor = 0
  let totalSimplified = 0
  let hazardCount = 0

  for (let sIdx = 0; sIdx < effectiveSegs.length; sIdx += 1) {
    const seg = effectiveSegs[sIdx]
    const startIdx = cursor
    let endIdx = startIdx + 1
    if (sIdx === effectiveSegs.length - 1) {
      endIdx = pts.length - 1
    } else {
      while (endIdx < pts.length - 1 && cumKm[endIdx] < seg.endKm) {
        endIdx += 1
      }
    }
    if (endIdx <= startIdx && startIdx + 1 < pts.length) {
      endIdx = startIdx + 1
    }
    cursor = endIdx

    const rawSlice: Array<[number, number]> = []
    for (let i = startIdx; i <= endIdx; i += 1) {
      rawSlice.push([pts[i].latitude, pts[i].longitude])
    }
    if (rawSlice.length < 2) continue

    const segKm = Math.max(0.05, seg.endKm - seg.startKm)
    const budget = Math.max(6, Math.round(maxTotalPoints * (segKm / totalKm)))
    const simplified = simplifyRdp(rawSlice, 15, budget)
    if (simplified.length < 2) continue

    // Prefer road/hazard tone; if road is unknown on offline fallback, fall back to terrain tone
    const tone: RiskTone =
      seg.road.tone !== 'unknown'
        ? seg.road.tone
        : seg.terrain.tone !== 'unknown'
          ? seg.terrain.tone
          : 'unknown'

    zones.push({
      zoneId: seg.id,
      label: seg.label,
      anchorTitle: seg.anchorTitle,
      startKm: Number(seg.startKm.toFixed(2)),
      endKm: Number(seg.endKm.toFixed(2)),
      tone,
      badge: seg.hazardBadge,
      riskLevel: seg.road.level || undefined,
      hazardScore: seg.hazardScore ?? seg.terrain.score ?? null,
      coupledDanger: Boolean(seg.coupledDanger),
      points: simplified
    })
    totalSimplified += simplified.length

    if ((tone === 'extreme' || tone === 'critical' || seg.coupledDanger) && hazardCount < 4) {
      const mid = simplified[Math.floor(simplified.length / 2)]
      markers.push({
        id: `haz-${sIdx + 1}`,
        kind: 'hazard',
        label: seg.anchorTitle ? `高危 · ${seg.anchorTitle.slice(0, 8)}` : `高危段 · ${seg.label}`,
        tone,
        lat: mid[0],
        lon: mid[1],
        km: Number(((seg.startKm + seg.endKm) * 0.5).toFixed(2)),
        badge: seg.hazardBadge
      })
      hazardCount += 1
    }
  }

  return {
    schema: 'map-overlay/1.0',
    coordSystem: 'wgs84',
    bbox: [
      Number(minLon.toFixed(6)),
      Number(minLat.toFixed(6)),
      Number(maxLon.toFixed(6)),
      Number(maxLat.toFixed(6))
    ],
    startPoint: [Number(pts[0].latitude.toFixed(6)), Number(pts[0].longitude.toFixed(6))],
    endPoint: [
      Number(pts[pts.length - 1].latitude.toFixed(6)),
      Number(pts[pts.length - 1].longitude.toFixed(6))
    ],
    center: [
      Number(((minLat + maxLat) * 0.5).toFixed(6)),
      Number(((minLon + maxLon) * 0.5).toFixed(6))
    ],
    pointCount: totalSimplified,
    zones,
    markers
  }
}

export interface WeappMapPolyline {
  points: Array<{ latitude: number; longitude: number }>
  color: string
  width: number
  dottedLine?: boolean
  borderColor?: string
  borderWidth?: number
  level?: 'abovelabels' | 'aboveroads' | 'abovebuildings'
}

/**
 * Convert a WGS-84 RouteMapOverlay into WeChat <Map> GCJ-02 risk-colored polylines.
 * Splits by risk zone (avoiding Android colorList truncation bugs) and renders soft dark
 * drop-shadow underlays beneath the risk strokes so the track lifts cleanly off terrain/satellite maps.
 */
export const buildWeappRiskPolylines = (overlay?: RouteMapOverlay | null): WeappMapPolyline[] => {
  if (!overlay?.zones?.length) return []
  const outerShadows: WeappMapPolyline[] = []
  const innerShadows: WeappMapPolyline[] = []
  const strokes: WeappMapPolyline[] = []
  for (const zone of overlay.zones) {
    if (!zone.points || zone.points.length < 2) continue
    const gcjPoints = zone.points.map(([lat, lon]) => {
      const [gLat, gLon] = wgs84ToGcj02(lat, lon)
      return {
        latitude: Number(gLat.toFixed(6)),
        longitude: Number(gLon.toFixed(6))
      }
    })
    const isDotted = zone.tone === 'unknown'
    outerShadows.push({
      points: gcjPoints,
      color: '#14221c0D',
      width: 9,
      dottedLine: isDotted,
      level: 'abovelabels'
    })
    innerShadows.push({
      points: gcjPoints,
      color: '#14221c1A',
      width: 7,
      dottedLine: isDotted,
      level: 'abovelabels'
    })
    strokes.push({
      points: gcjPoints,
      color: RISK_TONE_HEX[zone.tone] || RISK_TONE_HEX.unknown,
      width: 5,
      dottedLine: isDotted,
      level: 'abovelabels'
    })
  }
  return [...outerShadows, ...innerShadows, ...strokes]
}

/**
 * Extract GCJ-02 bounds sample points for mapCtx.includePoints() framing.
 */
export const getOverlayGcj02FramePoints = (
  overlay?: RouteMapOverlay | null
): Array<{ latitude: number; longitude: number }> => {
  if (!overlay) return []
  if (Array.isArray(overlay.bbox) && overlay.bbox.length === 4) {
    const [minLon, minLat, maxLon, maxLat] = overlay.bbox
    if (
      Number.isFinite(minLon) &&
      Number.isFinite(minLat) &&
      Number.isFinite(maxLon) &&
      Number.isFinite(maxLat) &&
      (maxLon > minLon || maxLat > minLat)
    ) {
      const [swLat, swLon] = wgs84ToGcj02(minLat, minLon)
      const [neLat, neLon] = wgs84ToGcj02(maxLat, maxLon)
      return [
        { latitude: swLat, longitude: swLon },
        { latitude: neLat, longitude: neLon }
      ]
    }
  }
  if (!overlay.zones?.length) return []
  const pts: Array<{ latitude: number; longitude: number }> = []
  for (const z of overlay.zones) {
    const step = Math.max(1, Math.floor(z.points.length / 8))
    for (let i = 0; i < z.points.length; i += step) {
      const [gLat, gLon] = wgs84ToGcj02(z.points[i][0], z.points[i][1])
      pts.push({ latitude: gLat, longitude: gLon })
    }
    const last = z.points[z.points.length - 1]
    if (last) {
      const [gLat, gLon] = wgs84ToGcj02(last[0], last[1])
      pts.push({ latitude: gLat, longitude: gLon })
    }
  }
  return pts
}

export const ON_TRACK_THRESHOLD_M = 80
export const OFF_TRACK_THRESHOLD_M = 800
export const NEARBY_THRESHOLD_M = 15000

const HEADING_MAX_PENALTY_M = 90
const CONTINUITY_MAX_PENALTY_M = 40
const TRACK_TANGENT_HALF_WINDOW_M = 15

export interface GpsTrackFix {
  lat: number
  lon: number
  timestamp: number
}

export interface LiveProximityMatchOptions {
  /** User's travel heading in degrees [0, 360), clockwise from True North. */
  headingDeg?: number
  /** Previously matched route mileage (km) on the same route for continuity/hysteresis. */
  previousProjectedKm?: number
}

/**
 * Initial forward azimuth / bearing from A -> B in degrees [0, 360),
 * clockwise from True North (0°=N, 90°=E, 180°=S, 270°=W).
 */
export const bearingDeg = (lat1: number, lon1: number, lat2: number, lon2: number): number => {
  const rLat1 = (lat1 * PI) / 180
  const rLat2 = (lat2 * PI) / 180
  const dLon = ((lon2 - lon1) * PI) / 180
  const y = Math.sin(dLon) * Math.cos(rLat2)
  const x =
    Math.cos(rLat1) * Math.sin(rLat2) - Math.sin(rLat1) * Math.cos(rLat2) * Math.cos(dLon)
  if (Math.abs(x) < 1e-12 && Math.abs(y) < 1e-12) return 0
  return ((Math.atan2(y, x) * 180) / PI + 360) % 360
}

/** Smallest angular difference between two headings in degrees [0, 180]. */
export const angleDiffDeg = (aDeg: number, bDeg: number): number => {
  const raw = Math.abs((((aDeg - bDeg) % 360) + 540) % 360 - 180)
  return Math.min(180, Math.max(0, raw))
}

/**
 * Infer hiker travel direction (0..360° clockwise from North) from recent WGS-84 GPS fixes,
 * falling back to native GPS heading/course when moving steadily.
 * Walks backward from newest to oldest to find the first anchor >= 15m away so turnaround
 * U-turns flip direction cleanly within ~15-20m.
 */
export const computeTravelHeadingDeg = (
  history: GpsTrackFix[],
  nativeHeadingDeg?: number,
  nativeSpeedMps?: number
): number | undefined => {
  if (history.length >= 2) {
    const cur = history[history.length - 1]
    for (let i = history.length - 2; i >= 0; i -= 1) {
      const pt = history[i]
      if (cur.timestamp - pt.timestamp > 120_000) break
      const distM = haversineKm(pt.lat, pt.lon, cur.lat, cur.lon) * 1000
      if (distM > 500) break
      if (distM >= 15) {
        return Number(bearingDeg(pt.lat, pt.lon, cur.lat, cur.lon).toFixed(1))
      }
    }
  }
  if (
    typeof nativeHeadingDeg === 'number' &&
    Number.isFinite(nativeHeadingDeg) &&
    nativeHeadingDeg >= 0 &&
    nativeHeadingDeg <= 360 &&
    typeof nativeSpeedMps === 'number' &&
    Number.isFinite(nativeSpeedMps) &&
    nativeSpeedMps >= 0.8
  ) {
    return Number((((nativeHeadingDeg % 360) + 360) % 360).toFixed(1))
  }
  return undefined
}

interface FlatTrackSegment {
  zoneIdx: number
  aLat: number
  aLon: number
  bLat: number
  bLon: number
  lenM: number
  startKm: number
  endKm: number
}

const walkAlongFlatTrack = (
  segs: FlatTrackSegment[],
  startSegIdx: number,
  startT: number,
  targetM: number,
  direction: 1 | -1
): { lat: number; lon: number; walkedM: number } => {
  const s0 = segs[startSegIdx]
  let curLat = s0.aLat + (s0.bLat - s0.aLat) * startT
  let curLon = s0.aLon + (s0.bLon - s0.aLon) * startT
  let rem = targetM
  let walked = 0

  if (direction === 1) {
    const segRem = s0.lenM * (1 - startT)
    if (segRem >= rem && segRem > 1e-6) {
      const frac = rem / segRem
      return {
        lat: curLat + (s0.bLat - curLat) * frac,
        lon: curLon + (s0.bLon - curLon) * frac,
        walkedM: targetM
      }
    }
    walked += segRem
    rem -= segRem
    curLat = s0.bLat
    curLon = s0.bLon

    for (let idx = startSegIdx + 1; idx < segs.length && rem > 0; idx += 1) {
      const s = segs[idx]
      if (s.lenM <= 1e-6) continue
      if (s.lenM >= rem) {
        const frac = rem / s.lenM
        return {
          lat: s.aLat + (s.bLat - s.aLat) * frac,
          lon: s.aLon + (s.bLon - s.aLon) * frac,
          walkedM: targetM
        }
      }
      walked += s.lenM
      rem -= s.lenM
      curLat = s.bLat
      curLon = s.bLon
    }
    return { lat: curLat, lon: curLon, walkedM: walked }
  }

  const segBack = s0.lenM * startT
  if (segBack >= rem && segBack > 1e-6) {
    const frac = rem / segBack
    return {
      lat: curLat + (s0.aLat - curLat) * frac,
      lon: curLon + (s0.aLon - curLon) * frac,
      walkedM: targetM
    }
  }
  walked += segBack
  rem -= segBack
  curLat = s0.aLat
  curLon = s0.aLon

  for (let idx = startSegIdx - 1; idx >= 0 && rem > 0; idx -= 1) {
    const s = segs[idx]
    if (s.lenM <= 1e-6) continue
    if (s.lenM >= rem) {
      const frac = rem / s.lenM
      return {
        lat: s.bLat + (s.aLat - s.bLat) * frac,
        lon: s.bLon + (s.aLon - s.bLon) * frac,
        walkedM: targetM
      }
    }
    walked += s.lenM
    rem -= s.lenM
    curLat = s.aLat
    curLon = s.aLon
  }
  return { lat: curLat, lon: curLon, walkedM: walked }
}

const computeTrackTangentBearingDeg = (
  segs: FlatTrackSegment[],
  segIdx: number,
  t: number
): number => {
  const seg = segs[segIdx]
  const back = walkAlongFlatTrack(segs, segIdx, t, TRACK_TANGENT_HALF_WINDOW_M, -1)
  const fwd = walkAlongFlatTrack(segs, segIdx, t, TRACK_TANGENT_HALF_WINDOW_M, 1)
  const chordM = haversineKm(back.lat, back.lon, fwd.lat, fwd.lon) * 1000
  const spanM = back.walkedM + fwd.walkedM
  // On sharp 180° turnaround apexes back & fwd fold onto each other; fall back to local segment direction.
  if (chordM >= 2 && (spanM <= 1e-3 || chordM >= spanM * 0.45)) {
    return bearingDeg(back.lat, back.lon, fwd.lat, fwd.lon)
  }
  return bearingDeg(seg.aLat, seg.aLon, seg.bLat, seg.bLon)
}

const computeContinuityPenaltyM = (candidateKm: number, previousKm: number): number => {
  const kmDiff = candidateKm - previousKm
  if (kmDiff >= 0 && kmDiff <= 0.35) return 0
  if (kmDiff < 0 && kmDiff >= -0.15) {
    return Math.abs(kmDiff) * 20
  }
  const excessKm = Math.abs(kmDiff) - 0.15
  return Math.min(CONTINUITY_MAX_PENALTY_M, 6 + excessKm * 25)
}

export interface HighRiskTransition {
  action: 'enter' | 'leave'
  distanceKm: number
  targetTone: RiskTone
  label: string
}

export interface LiveProximityStatus {
  status: 'on_track' | 'off_track' | 'nearby' | 'far'
  tone: RiskTone
  riskLabel: string
  projectedKm: number
  distanceToTrackM: number
  distanceToStartKm: number
  trackBearingDeg?: number
  headingDiffDeg?: number
  disambiguatedByHeading?: boolean
  currentZone?: {
    zoneId: string
    label: string
    tone: RiskTone
    anchorTitle?: string
  }
  upcomingDanger?: {
    distanceAheadKm: number
    label: string
    tone: RiskTone
    anchorTitle?: string
  }
  highRiskTransition?: HighRiskTransition
  headline: string
  subline?: string
}

/**
 * Phase 2: Real-time GPS x Risk-Zone awareness (pure local math, 0 network calls).
 * Projects live user position onto the selected track overlay to detect:
 *  - Exact projected cumulative route km along track (disambiguating overlapping
 *    outbound/return branches via user travel heading + mileage continuity)
 *  - On-track risk zone status (<= 80m)
 *  - Off-track drift alert (80m..800m)
 *  - Upcoming critical/uncertain zone ahead along route (within 5 km)
 *  - High-risk-or-above entry (<= 5 km ahead) and contiguous exit distance
 */
export const evaluateLiveProximity = (
  userLatWgs84: number,
  userLonWgs84: number,
  overlay: RouteMapOverlay,
  zoneLevelById?: Record<string, string>,
  options?: LiveProximityMatchOptions
): LiveProximityStatus => {
  const distStartKm = haversineKm(userLatWgs84, userLonWgs84, overlay.startPoint[0], overlay.startPoint[1])
  const cosLat = Math.cos((userLatWgs84 * PI) / 180)

  const flatSegs: FlatTrackSegment[] = []
  interface SegmentProjection {
    segIdx: number
    zoneIdx: number
    distM: number
    t: number
    projectedKm: number
  }
  const projections: SegmentProjection[] = []

  let nearestProj: SegmentProjection | null = null

  for (let zIdx = 0; zIdx < overlay.zones.length; zIdx += 1) {
    const zone = overlay.zones[zIdx]
    const pts = zone.points
    if (pts.length < 2) continue

    let segTotalKm = 0
    const segLens: number[] = []
    for (let i = 0; i < pts.length - 1; i += 1) {
      const d = haversineKm(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
      segLens.push(d)
      segTotalKm += d
    }

    const zoneSpanKm = Math.max(0, zone.endKm - zone.startKm)
    let accumKm = 0
    for (let i = 0; i < pts.length - 1; i += 1) {
      const segIdx = flatSegs.length
      const segStartKm =
        segTotalKm > 1e-6 ? zone.startKm + (accumKm / segTotalKm) * zoneSpanKm : zone.startKm
      const segEndKm =
        segTotalKm > 1e-6
          ? zone.startKm + ((accumKm + segLens[i]) / segTotalKm) * zoneSpanKm
          : zone.endKm
      flatSegs.push({
        zoneIdx: zIdx,
        aLat: pts[i][0],
        aLon: pts[i][1],
        bLat: pts[i + 1][0],
        bLon: pts[i + 1][1],
        lenM: segLens[i] * 1000,
        startKm: segStartKm,
        endKm: segEndKm
      })

      const { distM, t } = perpDistanceM(
        userLatWgs84,
        userLonWgs84,
        pts[i][0],
        pts[i][1],
        pts[i + 1][0],
        pts[i + 1][1],
        cosLat
      )
      const projectedKm = segStartKm + t * (segEndKm - segStartKm)
      const proj: SegmentProjection = { segIdx, zoneIdx: zIdx, distM, t, projectedKm }
      projections.push(proj)
      if (!nearestProj || distM < nearestProj.distM) {
        nearestProj = proj
      }
      accumKm += segLens[i]
    }
  }

  if (!nearestProj || !Number.isFinite(nearestProj.distM)) {
    return {
      status: 'far',
      tone: 'unknown',
      riskLabel: RISK_TONE_SHORT_LABEL.unknown,
      projectedKm: 0,
      distanceToTrackM: Math.round(distStartKm * 1000),
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      headline: `距路线起点 ${formatDistanceShort(distStartKm)}`
    }
  }

  const rawHeading = options?.headingDeg
  const hasHeading =
    typeof rawHeading === 'number' && Number.isFinite(rawHeading) && rawHeading >= 0 && rawHeading <= 360
  const normalizedHeading = hasHeading ? ((rawHeading % 360) + 360) % 360 : undefined
  const rawPrevKm = options?.previousProjectedKm
  const hasPrevKm = typeof rawPrevKm === 'number' && Number.isFinite(rawPrevKm) && rawPrevKm >= 0

  let chosen = nearestProj
  let chosenTrackBearing: number | undefined
  let chosenHeadingDiff: number | undefined
  let disambiguatedByHeading = false

  if (nearestProj.distM <= OFF_TRACK_THRESHOLD_M && (hasHeading || hasPrevKm)) {
    const candMaxDistM =
      nearestProj.distM <= ON_TRACK_THRESHOLD_M
        ? Math.min(ON_TRACK_THRESHOLD_M, nearestProj.distM + 55)
        : Math.min(OFF_TRACK_THRESHOLD_M, nearestProj.distM + 60)

    let bestCost = Infinity
    for (let i = 0; i < projections.length; i += 1) {
      const cand = projections[i]
      if (cand.distM > candMaxDistM) continue
      const trackBearing = computeTrackTangentBearingDeg(flatSegs, cand.segIdx, cand.t)
      const headingDiff =
        normalizedHeading !== undefined ? angleDiffDeg(normalizedHeading, trackBearing) : undefined
      const headingPenaltyM =
        headingDiff !== undefined
          ? HEADING_MAX_PENALTY_M * ((1 - Math.cos((headingDiff * PI) / 180)) * 0.5)
          : 0
      const continuityPenaltyM = hasPrevKm
        ? computeContinuityPenaltyM(cand.projectedKm, rawPrevKm as number)
        : 0
      const totalCost = cand.distM + headingPenaltyM + continuityPenaltyM
      if (totalCost < bestCost) {
        bestCost = totalCost
        chosen = cand
        chosenTrackBearing = trackBearing
        chosenHeadingDiff = headingDiff
      }
    }
    disambiguatedByHeading = Math.abs(chosen.projectedKm - nearestProj.projectedKm) >= 0.25
  } else if (nearestProj.distM <= OFF_TRACK_THRESHOLD_M) {
    chosenTrackBearing = computeTrackTangentBearingDeg(flatSegs, chosen.segIdx, chosen.t)
  }

  const bestDistM = chosen.distM
  const bestZoneIdx = chosen.zoneIdx
  const bestProjectedKm = chosen.projectedKm
  const curZone = overlay.zones[bestZoneIdx]
  const curZoneInfo = {
    zoneId: curZone.zoneId,
    label: curZone.label,
    tone: curZone.tone,
    anchorTitle: curZone.anchorTitle
  }

  // Look ahead up to 5 km for a critical / uncertain risk zone
  let upcomingDanger:
    | (LiveProximityStatus['upcomingDanger'] & {
        zoneId?: string
        badge?: string
        riskLevel?: string
        coupledDanger?: boolean
      })
    | undefined
  let highRiskTransition: HighRiskTransition | undefined

  if (bestDistM <= OFF_TRACK_THRESHOLD_M) {
    for (let j = bestZoneIdx + 1; j < overlay.zones.length; j += 1) {
      const nextZ = overlay.zones[j]
      const aheadKm = Math.max(0, nextZ.startKm - bestProjectedKm)
      if (aheadKm > 5.0) break
      if (
        nextZ.tone === 'extreme' ||
        nextZ.tone === 'critical' ||
        nextZ.tone === 'uncertain' ||
        nextZ.coupledDanger
      ) {
        upcomingDanger = {
          zoneId: nextZ.zoneId,
          distanceAheadKm: Number(aheadKm.toFixed(2)),
          label: nextZ.label,
          tone: nextZ.tone,
          badge: nextZ.badge,
          riskLevel: nextZ.riskLevel,
          anchorTitle: nextZ.anchorTitle,
          coupledDanger: Boolean(nextZ.coupledDanger)
        }
        break
      }
    }

    const curIsHighRisk = isHighRiskOrAboveZone(curZone, zoneLevelById?.[curZone.zoneId])
    if (curIsHighRisk) {
      let exitEndKm = curZone.endKm
      for (let j = bestZoneIdx + 1; j < overlay.zones.length; j += 1) {
        const nextZ = overlay.zones[j]
        if (isHighRiskOrAboveZone(nextZ, zoneLevelById?.[nextZ.zoneId])) {
          exitEndKm = Math.max(exitEndKm, nextZ.endKm)
        } else {
          break
        }
      }
      const remainingKm = Math.max(0, exitEndKm - bestProjectedKm)
      if (remainingKm > 0.02) {
        highRiskTransition = {
          action: 'leave',
          distanceKm: Number(remainingKm.toFixed(2)),
          targetTone:
            curZone.coupledDanger || curZone.badge === '🔴🔴' || curZone.tone === 'extreme'
              ? 'extreme'
              : curZone.tone,
          label: `${formatTransitionKm(remainingKm)}km后离开高风险段`
        }
      }
    } else {
      for (let j = bestZoneIdx + 1; j < overlay.zones.length; j += 1) {
        const nextZ = overlay.zones[j]
        const aheadKm = Math.max(0, nextZ.startKm - bestProjectedKm)
        if (aheadKm > HIGH_RISK_APPROACH_KM) break
        if (isHighRiskOrAboveZone(nextZ, zoneLevelById?.[nextZ.zoneId])) {
          highRiskTransition = {
            action: 'enter',
            distanceKm: Number(aheadKm.toFixed(2)),
            targetTone:
              nextZ.coupledDanger || nextZ.badge === '🔴🔴' || nextZ.tone === 'extreme'
                ? 'extreme'
                : nextZ.tone,
            label: `${formatTransitionKm(aheadKm)}km后进入高风险段`
          }
          break
        }
      }
    }
  }

  const roundedM = Math.round(bestDistM)
  const projectedKm = Number(bestProjectedKm.toFixed(2))
  const toneLabel = resolveZoneRiskLabel(curZone, zoneLevelById?.[curZone.zoneId])
  const upcomingLabel = upcomingDanger
    ? resolveZoneRiskLabel(
        upcomingDanger,
        upcomingDanger.zoneId ? zoneLevelById?.[upcomingDanger.zoneId] : undefined
      )
    : ''
  const bearingMeta = {
    trackBearingDeg:
      chosenTrackBearing !== undefined ? Number(chosenTrackBearing.toFixed(1)) : undefined,
    headingDiffDeg:
      chosenHeadingDiff !== undefined ? Number(chosenHeadingDiff.toFixed(1)) : undefined,
    disambiguatedByHeading
  }

  if (bestDistM <= ON_TRACK_THRESHOLD_M) {
    const headline = `当前在 ${curZone.label}`
    const subline = upcomingDanger
      ? `前方 ${formatDistanceShort(upcomingDanger.distanceAheadKm)} 进入${upcomingLabel}段`
      : undefined
    return {
      status: 'on_track',
      tone: curZone.tone,
      riskLabel: toneLabel,
      projectedKm,
      distanceToTrackM: roundedM,
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      ...bearingMeta,
      currentZone: curZoneInfo,
      upcomingDanger,
      highRiskTransition,
      headline,
      subline
    }
  }

  if (bestDistM <= OFF_TRACK_THRESHOLD_M) {
    return {
      status: 'off_track',
      tone: curZone.tone,
      riskLabel: toneLabel,
      projectedKm,
      distanceToTrackM: roundedM,
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      ...bearingMeta,
      currentZone: curZoneInfo,
      upcomingDanger,
      highRiskTransition,
      headline: `偏离轨迹${roundedM}米`
    }
  }

  if (bestDistM <= NEARBY_THRESHOLD_M) {
    return {
      status: 'nearby',
      tone: curZone.tone,
      riskLabel: toneLabel,
      projectedKm,
      distanceToTrackM: roundedM,
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      currentZone: curZoneInfo,
      headline: `距最近轨迹 ${formatDistanceShort(bestDistM / 1000)} · ${curZone.label}`,
      subline: `距起点 ${formatDistanceShort(distStartKm)}`
    }
  }

  return {
    status: 'far',
    tone: curZone.tone,
    riskLabel: toneLabel,
    projectedKm,
    distanceToTrackM: roundedM,
    distanceToStartKm: Number(distStartKm.toFixed(2)),
    currentZone: curZoneInfo,
    headline: `距路线起点 ${formatDistanceShort(distStartKm)}`
  }
}

const ELE_COLOR_STOPS: Array<[number, [number, number, number]]> = [
  [0.0, [20, 184, 117]],
  [0.3, [118, 206, 48]],
  [0.55, [245, 178, 12]],
  [0.78, [249, 106, 26]],
  [1.0, [224, 32, 38]]
]

const toHexByte = (v: number): string =>
  Math.max(0, Math.min(255, Math.round(v)))
    .toString(16)
    .padStart(2, '0')

/**
 * Smooth 5-stop elevation color ramp: lowest elevation -> vivid green (#14b875),
 * highest elevation -> vivid red (#e02026).
 */
export const interpolateElevationHex = (norm: number): string => {
  const t = Math.max(0, Math.min(1, Number.isFinite(norm) ? norm : 0.5))
  for (let i = 0; i < ELE_COLOR_STOPS.length - 1; i += 1) {
    const [t0, c0] = ELE_COLOR_STOPS[i]
    const [t1, c1] = ELE_COLOR_STOPS[i + 1]
    if (t >= t0 && t <= t1) {
      const u = (t - t0) / Math.max(1e-6, t1 - t0)
      const r = c0[0] + (c1[0] - c0[0]) * u
      const g = c0[1] + (c1[1] - c0[1]) * u
      const b = c0[2] + (c1[2] - c0[2]) * u
      return `#${toHexByte(r)}${toHexByte(g)}${toHexByte(b)}`
    }
  }
  return '#e02026'
}

export interface RouteElevationVertex {
  lat: number
  lon: number
  km: number
  elevationM: number
  norm: number
}

export interface RouteElevationChain {
  vertices: RouteElevationVertex[]
  eleMin: number
  eleMax: number
  totalKm: number
}

const sampleElevationFromProfile = (
  points: Array<{ distanceKm: number; elevationM: number }>,
  km: number
): number => {
  if (!points.length) return 0
  if (km <= points[0].distanceKm) return points[0].elevationM
  const last = points[points.length - 1]
  if (km >= last.distanceKm) return last.elevationM
  for (let i = 0; i < points.length - 1; i += 1) {
    const a = points[i]
    const b = points[i + 1]
    if (km >= a.distanceKm && km <= b.distanceKm) {
      const u = (km - a.distanceKm) / Math.max(1e-6, b.distanceKm - a.distanceKm)
      return a.elevationM + (b.elevationM - a.elevationM) * u
    }
  }
  return last.elevationM
}

/**
 * Map a route's DEM elevation profile onto its WGS-84 track vertices, subdividing long edges
 * so elevation gradient transitions stay smooth even across sparse overview zones.
 */
export const buildRouteElevationChain = (
  overlay?: RouteMapOverlay | null,
  profilePoints?: ProfilePoint[] | null,
  fallbackDistanceKm?: number,
  fallbackAscentM?: number
): RouteElevationChain | null => {
  if (!overlay?.zones?.length) return null

  const validProfile: Array<{ distanceKm: number; elevationM: number }> = (profilePoints || [])
    .filter(
      (pt): pt is { distanceKm: number; elevationM: number } =>
        typeof pt.distanceKm === 'number' &&
        Number.isFinite(pt.distanceKm) &&
        typeof pt.elevationM === 'number' &&
        Number.isFinite(pt.elevationM)
    )
    .sort((a, b) => a.distanceKm - b.distanceKm)

  let zoneMaxKm = 0
  for (const z of overlay.zones) {
    if (z.endKm > zoneMaxKm) zoneMaxKm = z.endKm
  }
  const totalKm = Math.max(0.5, zoneMaxKm, fallbackDistanceKm || 0)

  const profile =
    validProfile.length >= 2
      ? validProfile
      : [
          { distanceKm: 0, elevationM: 200 },
          { distanceKm: totalKm * 0.5, elevationM: 200 + Math.max(120, fallbackAscentM || 500) },
          { distanceKm: totalKm, elevationM: 200 }
        ]

  let eleMin = Infinity
  let eleMax = -Infinity
  for (const p of profile) {
    if (p.elevationM < eleMin) eleMin = p.elevationM
    if (p.elevationM > eleMax) eleMax = p.elevationM
  }
  const eleSpan = Math.max(1, eleMax - eleMin)

  const vertices: RouteElevationVertex[] = []
  for (const zone of overlay.zones) {
    const pts = zone.points || []
    if (pts.length < 2) continue
    let geoTotal = 0
    const segLens: number[] = []
    for (let i = 0; i < pts.length - 1; i += 1) {
      const d = haversineKm(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
      segLens.push(d)
      geoTotal += d
    }
    const zSpan = Math.max(0, zone.endKm - zone.startKm)
    let acc = 0
    for (let i = 0; i < pts.length - 1; i += 1) {
      const km0 = zone.startKm + (geoTotal > 1e-6 ? (acc / geoTotal) * zSpan : 0)
      const km1 = zone.startKm + (geoTotal > 1e-6 ? ((acc + segLens[i]) / geoTotal) * zSpan : zSpan)
      acc += segLens[i]
      const [lat0, lon0] = pts[i]
      const [lat1, lon1] = pts[i + 1]
      const subSteps = Math.max(1, Math.min(8, Math.ceil((km1 - km0) / 0.35)))
      for (let s = 0; s < subSteps; s += 1) {
        const u = s / subSteps
        const km = km0 + (km1 - km0) * u
        if (vertices.length && Math.abs(vertices[vertices.length - 1].km - km) < 1e-4) continue
        const elevationM = sampleElevationFromProfile(profile, km)
        vertices.push({
          lat: lat0 + (lat1 - lat0) * u,
          lon: lon0 + (lon1 - lon0) * u,
          km,
          elevationM,
          norm: (elevationM - eleMin) / eleSpan
        })
      }
      if (i === pts.length - 2) {
        const elevationM = sampleElevationFromProfile(profile, km1)
        vertices.push({
          lat: lat1,
          lon: lon1,
          km: km1,
          elevationM,
          norm: (elevationM - eleMin) / eleSpan
        })
      }
    }
  }

  if (vertices.length < 2) return null
  return { vertices, eleMin, eleMax, totalKm }
}

/**
 * Convert a route's real DEM elevation profile into WeChat <Map> GCJ-02 green-to-red polylines
 * with soft dark shadow underlays. Adjacent segments in the same 24-step elevation color bucket
 * are coalesced into contiguous polylines to stay smooth and lightweight on iOS/Android Map views.
 */
export const buildWeappElevationPolylines = (
  overlay?: RouteMapOverlay | null,
  profilePoints?: ProfilePoint[] | null,
  fallbackDistanceKm?: number,
  fallbackAscentM?: number
): WeappMapPolyline[] => {
  const chain = buildRouteElevationChain(overlay, profilePoints, fallbackDistanceKm, fallbackAscentM)
  if (!chain) return []

  const gcjVertices = chain.vertices.map((v) => {
    const [gLat, gLon] = wgs84ToGcj02(v.lat, v.lon)
    return {
      latitude: Number(gLat.toFixed(6)),
      longitude: Number(gLon.toFixed(6)),
      norm: v.norm
    }
  })

  const fullPath = gcjVertices.map(({ latitude, longitude }) => ({ latitude, longitude }))
  const outerShadow: WeappMapPolyline = {
    points: fullPath,
    color: '#14221c0D',
    width: 9,
    level: 'abovelabels'
  }
  const innerShadow: WeappMapPolyline = {
    points: fullPath,
    color: '#14221c1A',
    width: 7,
    level: 'abovelabels'
  }

  const BUCKETS = 24
  const strokes: WeappMapPolyline[] = []
  let activeColor = ''
  let activePoints: Array<{ latitude: number; longitude: number }> = []

  for (let i = 0; i < gcjVertices.length - 1; i += 1) {
    const a = gcjVertices[i]
    const b = gcjVertices[i + 1]
    const midNorm = (a.norm + b.norm) * 0.5
    const bucketNorm = Math.round(midNorm * BUCKETS) / BUCKETS
    const segColor = interpolateElevationHex(bucketNorm)
    if (segColor === activeColor && activePoints.length > 0) {
      activePoints.push({ latitude: b.latitude, longitude: b.longitude })
    } else {
      if (activePoints.length >= 2) {
        strokes.push({
          points: activePoints,
          color: activeColor,
          width: 5,
          level: 'abovelabels'
        })
      }
      activeColor = segColor
      activePoints = [
        { latitude: a.latitude, longitude: a.longitude },
        { latitude: b.latitude, longitude: b.longitude }
      ]
    }
  }
  if (activePoints.length >= 2) {
    strokes.push({
      points: activePoints,
      color: activeColor,
      width: 5,
      level: 'abovelabels'
    })
  }

  return [outerShadow, innerShadow, ...strokes]
}

export interface KmMilestonePoint {
  km: number
  label: string
  lat: number
  lon: number
  gcjLat: number
  gcjLon: number
  elevationM: number
  colorHex: string
}

const interpolateVertexAtKm = (
  vertices: RouteElevationVertex[],
  targetKm: number
): RouteElevationVertex | null => {
  for (let i = 0; i < vertices.length - 1; i += 1) {
    const a = vertices[i]
    const b = vertices[i + 1]
    if (targetKm >= a.km && targetKm <= b.km) {
      const u = (targetKm - a.km) / Math.max(1e-6, b.km - a.km)
      return {
        lat: a.lat + (b.lat - a.lat) * u,
        lon: a.lon + (b.lon - a.lon) * u,
        km: targetKm,
        elevationM: a.elevationM + (b.elevationM - a.elevationM) * u,
        norm: a.norm + (b.norm - a.norm) * u
      }
    }
  }
  return null
}

/**
 * Compute zoom-aware, collision-free kilometer milestone points along the active route
 * for map rendering when the Km / Elevation tab is active.
 */
export const buildKmMilestones = (
  overlay?: RouteMapOverlay | null,
  profilePoints?: ProfilePoint[] | null,
  fallbackDistanceKm?: number,
  zoom = 12,
  fallbackAscentM?: number,
  userLatWgs84?: number | null,
  userLonWgs84?: number | null
): KmMilestonePoint[] => {
  const chain = buildRouteElevationChain(overlay, profilePoints, fallbackDistanceKm, fallbackAscentM)
  if (!chain || !overlay) return []

  const totalKm = chain.totalKm
  const centerLat = overlay.center?.[0] ?? chain.vertices[0].lat
  const metersPerPx =
    (156543.03392 * Math.max(0.2, Math.cos((centerLat * PI) / 180))) /
    Math.pow(2, Math.max(8, Math.min(18, zoom)))
  const pxPerKm = 1000 / Math.max(0.05, metersPerPx)

  const candidateSteps = totalKm <= 12 ? [1, 2, 3, 5] : totalKm <= 22 ? [1, 2, 4, 5] : [1, 2, 5, 10]
  let kmStep = candidateSteps[candidateSteps.length - 1]
  for (const s of candidateSteps) {
    if (s * pxPerKm >= 34) {
      kmStep = s
      break
    }
  }

  // Convert screen clearance pixels to geodesic km threshold at current map zoom
  const minClearanceKm = (34 * metersPerPx) / 1000
  const markerClearanceKm = (30 * metersPerPx) / 1000
  const obstacles: Array<[number, number]> = [overlay.startPoint, overlay.endPoint]
  if (typeof userLatWgs84 === 'number' && typeof userLonWgs84 === 'number') {
    obstacles.push([userLatWgs84, userLonWgs84])
  }

  const placed: KmMilestonePoint[] = []
  for (let km = kmStep; km <= totalKm - kmStep * 0.3; km += kmStep) {
    const pt = interpolateVertexAtKm(chain.vertices, km)
    if (!pt) continue

    let collides = false
    for (const [oLat, oLon] of obstacles) {
      if (haversineKm(pt.lat, pt.lon, oLat, oLon) < markerClearanceKm) {
        collides = true
        break
      }
    }
    if (!collides) {
      for (const prev of placed) {
        if (haversineKm(pt.lat, pt.lon, prev.lat, prev.lon) < minClearanceKm) {
          collides = true
          break
        }
      }
    }
    if (collides) continue

    const [gLat, gLon] = wgs84ToGcj02(pt.lat, pt.lon)
    placed.push({
      km,
      label: `${km}km`,
      lat: pt.lat,
      lon: pt.lon,
      gcjLat: Number(gLat.toFixed(6)),
      gcjLon: Number(gLon.toFixed(6)),
      elevationM: Math.round(pt.elevationM),
      colorHex: interpolateElevationHex(pt.norm)
    })
  }

  return placed
}
