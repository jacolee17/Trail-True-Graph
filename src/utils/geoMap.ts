import type {
  MapOverlayMarker,
  MapOverlayZone,
  ParsedRoute,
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
      color: '#14221c1F',
      width: 11,
      dottedLine: isDotted,
      level: 'abovelabels'
    })
    innerShadows.push({
      points: gcjPoints,
      color: '#14221c38',
      width: 8,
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
  if (!overlay?.zones?.length) return []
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

export interface LiveProximityStatus {
  status: 'on_track' | 'off_track' | 'nearby' | 'far'
  tone: RiskTone
  riskLabel: string
  distanceToTrackM: number
  distanceToStartKm: number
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
  headline: string
  subline?: string
}

/**
 * Phase 2: Real-time GPS x Risk-Zone awareness (pure local math, 0 network calls).
 * Projects live user position onto the selected track overlay to detect:
 *  - On-track risk zone status (<= 80m)
 *  - Off-track drift alert (80m..800m)
 *  - Upcoming critical/uncertain zone ahead along route (within 5 km)
 */
export const evaluateLiveProximity = (
  userLatWgs84: number,
  userLonWgs84: number,
  overlay: RouteMapOverlay,
  zoneLevelById?: Record<string, string>
): LiveProximityStatus => {
  const distStartKm = haversineKm(userLatWgs84, userLonWgs84, overlay.startPoint[0], overlay.startPoint[1])
  const cosLat = Math.cos((userLatWgs84 * PI) / 180)

  let bestDistM = Infinity
  let bestZoneIdx = -1
  let bestProjectedKm = 0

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

    let accumKm = 0
    for (let i = 0; i < pts.length - 1; i += 1) {
      const { distM, t } = perpDistanceM(
        userLatWgs84,
        userLonWgs84,
        pts[i][0],
        pts[i][1],
        pts[i + 1][0],
        pts[i + 1][1],
        cosLat
      )
      if (distM < bestDistM) {
        bestDistM = distM
        bestZoneIdx = zIdx
        const frac = segTotalKm > 1e-6 ? (accumKm + segLens[i] * t) / segTotalKm : 0
        bestProjectedKm = zone.startKm + frac * Math.max(0, zone.endKm - zone.startKm)
      }
      accumKm += segLens[i]
    }
  }

  if (bestZoneIdx === -1 || !Number.isFinite(bestDistM)) {
    return {
      status: 'far',
      tone: 'unknown',
      riskLabel: RISK_TONE_SHORT_LABEL.unknown,
      distanceToTrackM: Math.round(distStartKm * 1000),
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      headline: `距路线起点 ${formatDistanceShort(distStartKm)}`
    }
  }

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
  if (bestDistM <= 800) {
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
  }

  const roundedM = Math.round(bestDistM)
  const toneLabel = resolveZoneRiskLabel(curZone, zoneLevelById?.[curZone.zoneId])
  const upcomingLabel = upcomingDanger
    ? resolveZoneRiskLabel(
        upcomingDanger,
        upcomingDanger.zoneId ? zoneLevelById?.[upcomingDanger.zoneId] : undefined
      )
    : ''

  if (bestDistM <= 80) {
    const headline = `当前在 ${curZone.label}`
    const subline = upcomingDanger
      ? `前方 ${formatDistanceShort(upcomingDanger.distanceAheadKm)} 进入${upcomingLabel}段`
      : undefined
    return {
      status: 'on_track',
      tone: curZone.tone,
      riskLabel: toneLabel,
      distanceToTrackM: roundedM,
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      currentZone: curZoneInfo,
      upcomingDanger,
      headline,
      subline
    }
  }

  if (bestDistM <= 800) {
    return {
      status: 'off_track',
      tone: curZone.tone,
      riskLabel: toneLabel,
      distanceToTrackM: roundedM,
      distanceToStartKm: Number(distStartKm.toFixed(2)),
      currentZone: curZoneInfo,
      upcomingDanger,
      headline: `偏离轨迹 ${roundedM} m · 最近 ${curZone.label}`,
      subline: upcomingDanger
        ? `前方 ${formatDistanceShort(upcomingDanger.distanceAheadKm)} 为${upcomingLabel}段`
        : undefined
    }
  }

  if (bestDistM <= 15000) {
    return {
      status: 'nearby',
      tone: curZone.tone,
      riskLabel: toneLabel,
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
    distanceToTrackM: roundedM,
    distanceToStartKm: Number(distStartKm.toFixed(2)),
    currentZone: curZoneInfo,
    headline: `距路线起点 ${formatDistanceShort(distStartKm)}`
  }
}
