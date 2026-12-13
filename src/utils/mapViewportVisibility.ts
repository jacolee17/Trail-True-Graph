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

export interface OverlayFitCamera {
  latitude: number
  longitude: number
  scale: number
  mercatorZoom: number
}

const MERCATOR_MAX_LAT = 85.05112878
const WORLD_TILE_PX = 256

const lonToMercatorX0 = (lonDeg: number): number => ((lonDeg + 180) / 360) * WORLD_TILE_PX

const mercatorX0ToLon = (x0: number): number => {
  const raw = (x0 / WORLD_TILE_PX) * 360 - 180
  if (raw > 180) return ((raw + 180) % 360) - 180
  if (raw < -180) return (((raw + 180) % 360) + 360) % 360 - 180
  return raw
}

const latToMercatorY0 = (latDeg: number): number => {
  const clamped = Math.max(-MERCATOR_MAX_LAT, Math.min(MERCATOR_MAX_LAT, latDeg))
  const sinLat = Math.sin((clamped * Math.PI) / 180)
  return (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * WORLD_TILE_PX
}

const mercatorY0ToLat = (y0: number): number => {
  const clampedY = Math.max(0, Math.min(WORLD_TILE_PX, y0))
  const t = Math.PI * (1 - (2 * clampedY) / WORLD_TILE_PX)
  return (180 / Math.PI) * (2 * Math.atan(Math.exp(t)) - Math.PI * 0.5)
}

const extractOverlayGcjBounds = (
  overlay: RouteMapOverlay
): { minLat: number; maxLat: number; minLon: number; maxLon: number } | null => {
  const bbox = overlay.bbox
  if (
    Array.isArray(bbox) &&
    bbox.length === 4 &&
    bbox.every((v) => typeof v === 'number' && Number.isFinite(v))
  ) {
    const [minLonWgs, minLatWgs, maxLonWgs, maxLatWgs] = bbox
    if (
      Math.abs(minLatWgs) <= 85 &&
      Math.abs(maxLatWgs) <= 85 &&
      Math.abs(minLonWgs) <= 180 &&
      Math.abs(maxLonWgs) <= 180
    ) {
      const gcjCorners = [
        wgs84ToGcj02(minLatWgs, minLonWgs),
        wgs84ToGcj02(minLatWgs, maxLonWgs),
        wgs84ToGcj02(maxLatWgs, minLonWgs),
        wgs84ToGcj02(maxLatWgs, maxLonWgs)
      ]
      let minLat = Infinity
      let maxLat = -Infinity
      let minLon = Infinity
      let maxLon = -Infinity
      for (const [lat, lon] of gcjCorners) {
        if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue
        if (lat < minLat) minLat = lat
        if (lat > maxLat) maxLat = lat
        if (lon < minLon) minLon = lon
        if (lon > maxLon) maxLon = lon
      }
      if (Number.isFinite(minLat) && Number.isFinite(minLon)) {
        return { minLat, maxLat, minLon, maxLon }
      }
    }
  }

  const geom = buildOverlayGcjGeometry(overlay)
  if (geom) {
    return {
      minLat: geom.minLat,
      maxLat: geom.maxLat,
      minLon: geom.minLon,
      maxLon: geom.maxLon
    }
  }

  if (
    Array.isArray(overlay.center) &&
    overlay.center.length >= 2 &&
    Number.isFinite(overlay.center[0]) &&
    Number.isFinite(overlay.center[1])
  ) {
    const [cLat, cLon] = wgs84ToGcj02(overlay.center[0], overlay.center[1])
    if (Number.isFinite(cLat) && Number.isFinite(cLon)) {
      return { minLat: cLat, maxLat: cLat, minLon: cLon, maxLon: cLon }
    }
  }

  return null
}

/**
 * Compute exact GCJ-02 camera `(latitude, longitude, scale)` to fit `overlay` cleanly inside
 * `[padTop, padRight, padBottom, padLeft]` of a `viewportWidthPx × viewportHeightPx` WeChat `<map>`
 * using Web Mercator math, accounting for map rotation and optional device scale calibration offset.
 */
export const computeOverlayFitCamera = (
  overlay: RouteMapOverlay | null | undefined,
  viewportWidthPx: number,
  viewportHeightPx: number,
  padding: [number, number, number, number] = [96, 44, 120, 44],
  rotateDeg = 0,
  scaleOffset = 0
): OverlayFitCamera | null => {
  if (
    !overlay ||
    !Number.isFinite(viewportWidthPx) ||
    viewportWidthPx <= 0 ||
    !Number.isFinite(viewportHeightPx) ||
    viewportHeightPx <= 0
  ) {
    return null
  }

  const bounds = extractOverlayGcjBounds(overlay)
  if (!bounds) return null

  const [padTop, padRight, padBottom, padLeft] = padding
  const availW = Math.max(48, viewportWidthPx - padLeft - padRight)
  const availH = Math.max(48, viewportHeightPx - padTop - padBottom)

  const xMin = lonToMercatorX0(bounds.minLon)
  const xMax = lonToMercatorX0(bounds.maxLon)
  const yMin = latToMercatorY0(bounds.maxLat)
  const yMax = latToMercatorY0(bounds.minLat)

  const spanX0 = Math.max(0, xMax - xMin)
  const spanY0 = Math.max(0, yMax - yMin)
  const cx0 = (xMin + xMax) * 0.5
  const cy0 = (yMin + yMax) * 0.5

  const rad = ((Number.isFinite(rotateDeg) ? rotateDeg : 0) * Math.PI) / 180
  const cosR = Math.cos(rad)
  const sinR = Math.sin(rad)
  const absCos = Math.abs(cosR)
  const absSin = Math.abs(sinR)

  const rotSpanX0 = spanX0 * absCos + spanY0 * absSin
  const rotSpanY0 = spanX0 * absSin + spanY0 * absCos

  let rawMercatorZoom: number
  if (rotSpanX0 <= 1e-7 && rotSpanY0 <= 1e-7) {
    rawMercatorZoom = 15
  } else {
    const zoomX = rotSpanX0 > 1e-7 ? Math.log2(availW / rotSpanX0) : 17.5
    const zoomY = rotSpanY0 > 1e-7 ? Math.log2(availH / rotSpanY0) : 17.5
    rawMercatorZoom = Math.min(zoomX, zoomY)
  }

  const safeOffset = Number.isFinite(scaleOffset)
    ? Math.max(-1.5, Math.min(1.5, scaleOffset))
    : 0
  const targetPropScale = Math.max(3, Math.min(17.5, rawMercatorZoom + safeOffset))
  const effectiveMercatorZoom = Math.max(3, Math.min(20, targetPropScale - safeOffset))

  const offsetScreenX = (padRight - padLeft) * 0.5
  const offsetScreenY = (padBottom - padTop) * 0.5
  const offsetWorldX = offsetScreenX * cosR - offsetScreenY * sinR
  const offsetWorldY = offsetScreenX * sinR + offsetScreenY * cosR

  const scaleFactor = Math.pow(2, effectiveMercatorZoom)
  const camX0 = cx0 + offsetWorldX / scaleFactor
  const camY0 = Math.max(0, Math.min(WORLD_TILE_PX, cy0 + offsetWorldY / scaleFactor))

  const latitude = mercatorY0ToLat(camY0)
  const longitude = mercatorX0ToLon(camX0)
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || !Number.isFinite(targetPropScale)) {
    return null
  }

  return {
    latitude,
    longitude,
    scale: targetPropScale,
    mercatorZoom: effectiveMercatorZoom
  }
}
