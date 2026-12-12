import type { RouteMapOverlay } from '@/types/route'
import { wgs84ToGcj02 } from '@/utils/geoMap'

export interface MapRegionBounds {
  swLat: number
  swLon: number
  neLat: number
  neLon: number
}

export interface OverlayGcjGeometry {
  polylines: Array<Array<[number, number]>>
  minLat: number
  maxLat: number
  minLon: number
  maxLon: number
}

export interface RawMapRegionLike {
  northeast?: { latitude?: number; longitude?: number }
  southwest?: { latitude?: number; longitude?: number }
}

/**
 * Validate and normalize a WeChat Map `getRegion` / `regionchange` viewport rectangle (GCJ-02).
 */
export const parseRegionBounds = (region?: RawMapRegionLike | null): MapRegionBounds | null => {
  const ne = region?.northeast
  const sw = region?.southwest
  if (
    !ne ||
    !sw ||
    typeof ne.latitude !== 'number' ||
    typeof sw.latitude !== 'number' ||
    typeof ne.longitude !== 'number' ||
    typeof sw.longitude !== 'number' ||
    !Number.isFinite(ne.latitude) ||
    !Number.isFinite(sw.latitude) ||
    !Number.isFinite(ne.longitude) ||
    !Number.isFinite(sw.longitude)
  ) {
    return null
  }
  const latSpan = Math.abs(ne.latitude - sw.latitude)
  const lonSpan =
    ne.longitude >= sw.longitude
      ? ne.longitude - sw.longitude
      : ne.longitude + 360 - sw.longitude
  if (latSpan <= 1e-6 || lonSpan <= 1e-6 || lonSpan >= 360) {
    return null
  }
  return {
    swLat: Math.min(sw.latitude, ne.latitude),
    swLon: sw.longitude,
    neLat: Math.max(sw.latitude, ne.latitude),
    neLon: ne.longitude
  }
}

/**
 * Precompute GCJ-02 polylines and bounding box for a route overlay once per selected route
 * so viewport visibility checks on Tab tap run synchronously in < 0.02 ms.
 */
export const buildOverlayGcjGeometry = (
  overlay?: RouteMapOverlay | null
): OverlayGcjGeometry | null => {
  if (!overlay) return null

  const polylines: Array<Array<[number, number]>> = []
  let minLat = Infinity
  let maxLat = -Infinity
  let minLon = Infinity
  let maxLon = -Infinity

  const pushPoint = (target: Array<[number, number]>, wgsLat: number, wgsLon: number) => {
    if (!Number.isFinite(wgsLat) || !Number.isFinite(wgsLon)) return
    const [gLat, gLon] = wgs84ToGcj02(wgsLat, wgsLon)
    target.push([gLat, gLon])
    if (gLat < minLat) minLat = gLat
    if (gLat > maxLat) maxLat = gLat
    if (gLon < minLon) minLon = gLon
    if (gLon > maxLon) maxLon = gLon
  }

  if (overlay.zones?.length) {
    for (const zone of overlay.zones) {
      if (!zone.points?.length) continue
      const gcjPts: Array<[number, number]> = []
      for (const pt of zone.points) {
        pushPoint(gcjPts, pt[0], pt[1])
      }
      if (gcjPts.length > 0) {
        polylines.push(gcjPts)
      }
    }
  }

  if (polylines.length === 0) {
    const fallbackPts: Array<[number, number]> = []
    if (overlay.startPoint) {
      pushPoint(fallbackPts, overlay.startPoint[0], overlay.startPoint[1])
    }
    if (overlay.endPoint) {
      pushPoint(fallbackPts, overlay.endPoint[0], overlay.endPoint[1])
    }
    if (fallbackPts.length > 0) {
      polylines.push(fallbackPts)
    }
  }

  if (polylines.length === 0 || !Number.isFinite(minLat) || !Number.isFinite(minLon)) {
    return null
  }

  return {
    polylines,
    minLat,
    maxLat,
    minLon,
    maxLon
  }
}

/**
 * Liang-Barsky segment vs axis-aligned rectangle intersection test.
 * Returns true if any point along segment (lat0, lon0)-(lat1, lon1) lies inside or on the rect.
 */
const segmentIntersectsRect = (
  lat0: number,
  lon0: number,
  lat1: number,
  lon1: number,
  minLat: number,
  maxLat: number,
  minLon: number,
  maxLon: number
): boolean => {
  const dx = lon1 - lon0
  const dy = lat1 - lat0
  let t0 = 0
  let t1 = 1

  const clip = (p: number, q: number): boolean => {
    if (p === 0) {
      return q >= 0
    }
    const r = q / p
    if (p < 0) {
      if (r > t1) return false
      if (r > t0) t0 = r
    } else {
      if (r < t0) return false
      if (r < t1) t1 = r
    }
    return true
  }

  return (
    clip(-dx, lon0 - minLon) &&
    clip(dx, maxLon - lon0) &&
    clip(-dy, lat0 - minLat) &&
    clip(dy, maxLat - lat0) &&
    t0 <= t1
  )
}

const hasPolylineVisibleInSimpleRect = (
  geom: OverlayGcjGeometry,
  minLat: number,
  maxLat: number,
  minLon: number,
  maxLon: number
): boolean => {
  if (geom.maxLon < minLon || geom.minLon > maxLon) {
    return false
  }
  for (const pts of geom.polylines) {
    for (let i = 0; i < pts.length; i += 1) {
      const [lat, lon] = pts[i]
      if (lat >= minLat && lat <= maxLat && lon >= minLon && lon <= maxLon) {
        return true
      }
      if (i > 0) {
        const [prevLat, prevLon] = pts[i - 1]
        if (segmentIntersectsRect(prevLat, prevLon, lat, lon, minLat, maxLat, minLon, maxLon)) {
          return true
        }
      }
    }
  }
  return false
}

/**
 * Returns true if at least one vertex or polyline segment of the GCJ-02 track overlay
 * falls inside the current WeChat Map viewport bounds.
 */
export const hasOverlayVisibleInRegion = (
  geom: OverlayGcjGeometry | null,
  bounds: MapRegionBounds | null
): boolean => {
  if (!geom || !bounds) return false
  const minLat = Math.min(bounds.swLat, bounds.neLat)
  const maxLat = Math.max(bounds.swLat, bounds.neLat)
  if (geom.maxLat < minLat || geom.minLat > maxLat) {
    return false
  }
  if (bounds.neLon >= bounds.swLon) {
    return hasPolylineVisibleInSimpleRect(geom, minLat, maxLat, bounds.swLon, bounds.neLon)
  }
  // Antimeridian wrap fallback
  return (
    hasPolylineVisibleInSimpleRect(geom, minLat, maxLat, bounds.swLon, 180) ||
    hasPolylineVisibleInSimpleRect(geom, minLat, maxLat, -180, bounds.neLon)
  )
}
