import { XMLParser } from 'fast-xml-parser'
import type { ParsedRoute, RoutePoint } from '@/types/route'

const asArray = <T>(value: T | T[] | undefined): T[] => {
  if (value === undefined) return []
  return Array.isArray(value) ? value : [value]
}

const toNumber = (value: unknown): number | undefined => {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : undefined
}

const toTimestamp = (value: unknown): number | undefined => {
  if (typeof value !== 'string') return undefined
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : undefined
}

const normalizePoint = (
  latitude: unknown,
  longitude: unknown,
  elevation: unknown,
  time: unknown
): RoutePoint | null => {
  const lat = toNumber(latitude)
  const lon = toNumber(longitude)
  if (lat === undefined || lon === undefined || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
    return null
  }
  return {
    latitude: lat,
    longitude: lon,
    elevation: toNumber(elevation),
    timestamp: toTimestamp(time),
    cumulativeDistanceM: 0
  }
}

interface XmlNode {
  [key: string]: unknown
}

const extractGpx = (root: XmlNode): ParsedRoute => {
  const gpx = root.gpx as XmlNode | undefined
  if (!gpx) throw new Error('文件不是有效的 GPX')

  const tracks = asArray(gpx.trk as XmlNode | XmlNode[] | undefined)
  const points: RoutePoint[] = []
  tracks.forEach((track) => {
    asArray(track.trkseg as XmlNode | XmlNode[] | undefined).forEach((segment) => {
      asArray(segment.trkpt as XmlNode | XmlNode[] | undefined).forEach((point) => {
        const normalized = normalizePoint(point['@_lat'], point['@_lon'], point.ele, point.time)
        if (normalized) points.push(normalized)
      })
    })
  })

  const firstTrack = tracks[0]
  const name = typeof firstTrack?.name === 'string' ? firstTrack.name : '导入的 GPX 路线'
  return { name, points }
}

const extractCoordinateText = (node: unknown): string[] => {
  if (typeof node === 'string') return [node]
  if (!node || typeof node !== 'object') return []
  const record = node as XmlNode
  return Object.entries(record).flatMap(([key, value]) => {
    if (key.endsWith('coordinates') && typeof value === 'string') return [value]
    if (key.startsWith('@_')) return []
    return asArray(value as XmlNode | XmlNode[]).flatMap(extractCoordinateText)
  })
}

const findFirstName = (node: unknown): string | undefined => {
  if (!node || typeof node !== 'object') return undefined
  const record = node as XmlNode
  if (typeof record.name === 'string') return record.name
  for (const [key, value] of Object.entries(record)) {
    if (key.startsWith('@_')) continue
    const found = findFirstName(value)
    if (found) return found
  }
  return undefined
}

const extractKml = (root: XmlNode): ParsedRoute => {
  const kml = root.kml as XmlNode | undefined
  if (!kml) throw new Error('文件不是有效的 KML')
  const coordinateBlocks = extractCoordinateText(kml)
  const points = coordinateBlocks.flatMap((block) =>
    block
      .trim()
      .split(/\s+/)
      .map((tuple) => {
        const [longitude, latitude, elevation] = tuple.split(',')
        return normalizePoint(latitude, longitude, elevation, undefined)
      })
      .filter((point): point is RoutePoint => point !== null)
  )
  return { name: findFirstName(kml) ?? '导入的 KML 路线', points }
}

export const parseRouteXml = (content: string, fileName: string): ParsedRoute => {
  if (!content.trim()) throw new Error('路线文件为空')
  if (content.length > 8 * 1024 * 1024) throw new Error('文件超过 8 MB，请先简化路线')

  try {
    const parser = new XMLParser({
      ignoreAttributes: false,
      attributeNamePrefix: '@_',
      trimValues: true,
      parseTagValue: false
    })
    const root = parser.parse(content) as XmlNode
    const lowerName = fileName.toLowerCase()
    const route = lowerName.endsWith('.kml') || root.kml ? extractKml(root) : extractGpx(root)
    if (route.points.length < 2) throw new Error('有效轨迹点少于 2 个，无法形成路线')
    if (route.points.length > 50000) throw new Error('轨迹点超过 50,000 个，请先简化路线')
    console.info('[RouteParser] parsed route', {
      fileName,
      pointCount: route.points.length,
      hasElevation: route.points.some((point) => point.elevation !== undefined)
    })
    return route
  } catch (error) {
    console.error('[RouteParser] parse failed', { fileName, error })
    if (error instanceof Error) throw error
    throw new Error('无法解析路线文件')
  }
}
