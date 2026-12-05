import type { ParsedRoute, ProfilePoint, RoutePoint, SegmentMetrics } from '@/types/route'

const EARTH_RADIUS_M = 6371000
const ELEVATION_NOISE_M = 3
const MIN_SLOPE_DISTANCE_M = 8
const MAX_PROFILE_POINTS = 180

const toRadians = (degrees: number): number => (degrees * Math.PI) / 180

export const haversineDistanceM = (a: RoutePoint, b: RoutePoint): number => {
  const latDelta = toRadians(b.latitude - a.latitude)
  const lonDelta = toRadians(b.longitude - a.longitude)
  const lat1 = toRadians(a.latitude)
  const lat2 = toRadians(b.latitude)
  const value =
    Math.sin(latDelta / 2) ** 2 +
    Math.cos(lat1) * Math.cos(lat2) * Math.sin(lonDelta / 2) ** 2
  return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(value)))
}

const filteredElevationDelta = (a: RoutePoint, b: RoutePoint): number | undefined => {
  if (a.elevation === undefined || b.elevation === undefined) return undefined
  const delta = b.elevation - a.elevation
  return Math.abs(delta) >= ELEVATION_NOISE_M ? delta : 0
}

const downsampleProfile = (points: RoutePoint[], maxCount = MAX_PROFILE_POINTS): ProfilePoint[] => {
  if (!points.length) return []
  if (points.length <= maxCount) {
    return points.map((pt) => ({
      distanceKm: Number((pt.cumulativeDistanceM / 1000).toFixed(3)),
      elevationM: pt.elevation === undefined ? undefined : Math.round(pt.elevation)
    }))
  }
  const step = (points.length - 1) / (maxCount - 1)
  const sampled: ProfilePoint[] = []
  for (let i = 0; i < maxCount; i += 1) {
    const idx = i === maxCount - 1 ? points.length - 1 : Math.round(i * step)
    const pt = points[idx]
    sampled.push({
      distanceKm: Number((pt.cumulativeDistanceM / 1000).toFixed(3)),
      elevationM: pt.elevation === undefined ? undefined : Math.round(pt.elevation)
    })
  }
  return sampled
}

export interface RouteAnalysis {
  points: RoutePoint[]
  profilePoints: ProfilePoint[]
  distanceKm: number
  ascentM?: number
  descentM?: number
  maxSlopePercent?: number
  fixedDistanceSegments: SegmentMetrics[]
}

export const analyzeRoute = (route: ParsedRoute): RouteAnalysis => {
  let cumulativeDistanceM = 0
  let ascentM = 0
  let descentM = 0
  let maxSlopePercent = 0
  let hasElevation = false

  const points = route.points.map((point, index) => {
    if (index === 0) return { ...point, cumulativeDistanceM: 0 }
    const previous = route.points[index - 1]
    const distanceM = haversineDistanceM(previous, point)
    cumulativeDistanceM += distanceM

    const elevationDelta = filteredElevationDelta(previous, point)
    if (elevationDelta !== undefined) {
      hasElevation = true
      if (elevationDelta > 0) ascentM += elevationDelta
      if (elevationDelta < 0) descentM += Math.abs(elevationDelta)
      if (distanceM >= MIN_SLOPE_DISTANCE_M) {
        maxSlopePercent = Math.max(maxSlopePercent, Math.abs((elevationDelta / distanceM) * 100))
      }
    }
    return { ...point, cumulativeDistanceM }
  })

  const totalKm = cumulativeDistanceM / 1000
  const segmentCount = Math.max(1, Math.ceil(totalKm / 5))
  const fixedDistanceSegments: SegmentMetrics[] = []
  let cursor = 0
  for (let index = 0; index < segmentCount; index += 1) {
    const startKm = index * 5
    const endKm = Math.min((index + 1) * 5, totalKm)
    const startM = startKm * 1000
    const endM = endKm * 1000
    while (cursor < points.length && points[cursor].cumulativeDistanceM < startM) {
      cursor += 1
    }
    let endCursor = cursor
    while (endCursor < points.length && points[endCursor].cumulativeDistanceM <= endM) {
      endCursor += 1
    }
    fixedDistanceSegments.push(analyzeSegmentSlice(points, cursor, endCursor, startKm, endKm))
  }

  const result: RouteAnalysis = {
    points,
    profilePoints: downsampleProfile(points),
    distanceKm: totalKm,
    ascentM: hasElevation ? Math.round(ascentM) : undefined,
    descentM: hasElevation ? Math.round(descentM) : undefined,
    maxSlopePercent: hasElevation ? Math.round(maxSlopePercent) : undefined,
    fixedDistanceSegments
  }
  console.info('[RouteAnalyzer] analysis complete', {
    distanceKm: result.distanceKm,
    segmentCount,
    hasElevation
  })
  return result
}

const analyzeSegmentSlice = (
  points: RoutePoint[],
  startIdx: number,
  endIdx: number,
  startKm: number,
  endKm: number
): SegmentMetrics => {
  let ascentM = 0
  let descentM = 0
  let maxSlopePercent = 0
  let currentClimbM = 0
  let currentDescentM = 0
  let continuousClimbM = 0
  let continuousDescentM = 0
  let hasElevation = false

  for (let i = startIdx + 1; i < endIdx; i += 1) {
    const previous = points[i - 1]
    const point = points[i]
    const distanceM = point.cumulativeDistanceM - previous.cumulativeDistanceM
    const delta = filteredElevationDelta(previous, point)
    if (delta === undefined) continue
    hasElevation = true
    if (delta > 0) {
      ascentM += delta
      currentClimbM += delta
      currentDescentM = 0
    } else if (delta < 0) {
      descentM += Math.abs(delta)
      currentDescentM += Math.abs(delta)
      currentClimbM = 0
    }
    continuousClimbM = Math.max(continuousClimbM, currentClimbM)
    continuousDescentM = Math.max(continuousDescentM, currentDescentM)
    if (distanceM >= MIN_SLOPE_DISTANCE_M) {
      maxSlopePercent = Math.max(maxSlopePercent, Math.abs((delta / distanceM) * 100))
    }
  }

  return {
    startKm,
    endKm,
    ascentM: hasElevation ? Math.round(ascentM) : undefined,
    descentM: hasElevation ? Math.round(descentM) : undefined,
    maxSlopePercent: hasElevation ? Math.round(maxSlopePercent) : undefined,
    continuousClimbM: hasElevation ? Math.round(continuousClimbM) : undefined,
    continuousDescentM: hasElevation ? Math.round(continuousDescentM) : undefined
  }
}
