import Taro from '@tarojs/taro'
import type { NearbyReportCardItem, RiskReport } from '@/types/route'
import { bboxIntersects, computeOverlayDistancesKm, haversineKm } from '@/utils/geoMap'

const HISTORY_STORAGE_KEY = 'trail_report_history_v1'
const MAX_HISTORY_ITEMS = 10
const MAX_STORAGE_BYTES = 450 * 1024 // Stay well under WeChat's 1 MB per-key storage limit

let memoryHistoryCache: RiskReport[] | null = null

const safeReadStorage = (): RiskReport[] => {
  if (memoryHistoryCache !== null) return memoryHistoryCache
  try {
    const raw = Taro.getStorageSync(HISTORY_STORAGE_KEY)
    if (Array.isArray(raw)) {
      memoryHistoryCache = raw as RiskReport[]
      return memoryHistoryCache
    }
    if (typeof raw === 'string' && raw.trim()) {
      const parsed = JSON.parse(raw)
      if (Array.isArray(parsed)) {
        memoryHistoryCache = parsed as RiskReport[]
        return memoryHistoryCache
      }
    }
  } catch {
    // Ignore storage read failures in restricted environments
  }
  memoryHistoryCache = []
  return memoryHistoryCache
}

const safeWriteStorage = (items: RiskReport[]): void => {
  let trimmed = items.slice(0, MAX_HISTORY_ITEMS)
  memoryHistoryCache = trimmed
  try {
    let serialized = JSON.stringify(trimmed)
    while (trimmed.length > 1 && serialized.length > MAX_STORAGE_BYTES) {
      trimmed = trimmed.slice(0, trimmed.length - 1)
      serialized = JSON.stringify(trimmed)
    }
    memoryHistoryCache = trimmed
    Taro.setStorageSync(HISTORY_STORAGE_KEY, serialized)
  } catch (err) {
    console.warn('[ReportHistory] failed to persist local history', err)
  }
}

const extractTopHazardSummary = (report: RiskReport): string => {
  if (report.hardAlerts?.length) return report.hardAlerts[0].slice(0, 64)
  const topSeg = report.riskSegments?.[0] || report.viewAZones?.[0] || report.fixedDistanceSegments?.[0]
  if (topSeg) {
    const title = topSeg.anchorTitle || topSeg.label
    if (title && topSeg.conclusion) return `${title}：${topSeg.conclusion}`.slice(0, 68)
    return (topSeg.conclusion || title || report.conclusion || '').slice(0, 68)
  }
  return (report.conclusion || '').slice(0, 68)
}

export const saveAnalyzedReportToHistory = (report: RiskReport): void => {
  if (!report?.id || report.dataStatus === 'sample') return
  const existing = safeReadStorage()
  const next = [report, ...existing.filter((item) => item.id !== report.id)].slice(
    0,
    MAX_HISTORY_ITEMS
  )
  safeWriteStorage(next)
}

export const getLocalHistoryReports = (): RiskReport[] => [...safeReadStorage()]

export const reportToNearbyCard = (
  report: RiskReport,
  source: 'public' | 'local' = 'local'
): NearbyReportCardItem | null => {
  const overlay = report.mapOverlay
  if (!overlay?.zones?.length) return null
  return {
    reportId: report.id,
    source,
    routeName: report.routeName,
    identifiedName: report.identifiedName ?? null,
    distanceKm: report.distanceKm,
    ascentM: report.ascentM,
    descentM: report.descentM,
    overallScore: report.overallScore,
    overallBadge: report.overallBadge,
    overallLevel: report.overallLevel,
    overallTone: report.overallTone,
    topHazardSummary: extractTopHazardSummary(report),
    zoneColorBar: overlay.zones.map((z) => ({
      startKm: z.startKm,
      endKm: z.endKm,
      tone: z.tone
    })),
    bbox: overlay.bbox,
    startPoint: overlay.startPoint,
    endPoint: overlay.endPoint,
    center: overlay.center,
    generatedAt: report.generatedAt,
    mapOverlay: overlay,
    fullReport: report
  }
}

export const getLocalHistoryMapCards = (): NearbyReportCardItem[] => {
  const reports = safeReadStorage()
  const cards: NearbyReportCardItem[] = []
  for (const rpt of reports) {
    const card = reportToNearbyCard(rpt, 'local')
    if (card) cards.push(card)
  }
  return cards
}

export interface MergeNearbyOptions {
  refLat?: number | null
  refLon?: number | null
  radiusKm?: number
  bbox?: [number, number, number, number] | null
  sourceFilter?: 'all' | 'public' | 'local'
}

export interface MergedNearbyResult {
  items: NearbyReportCardItem[]
  matchedNearbyCount: number
  isFallbackCatalog: boolean
}

/**
 * Merges server public/verified report cards with user's locally analyzed reports,
 * deduplicates by reportId (preserving user's local fullReport & marking source='local'),
 * recomputes WGS-84 distance to track, and strictly filters out reports farther than
 * radiusKm (default 50 km) whenever a real-time GPS location or viewport bbox is provided.
 */
export const mergeNearbyAndLocalCards = (
  publicCards: NearbyReportCardItem[],
  localCards: NearbyReportCardItem[],
  options: MergeNearbyOptions = {}
): MergedNearbyResult => {
  const {
    refLat = null,
    refLon = null,
    radiusKm = 50,
    bbox = null,
    sourceFilter = 'all'
  } = options

  const byId = new Map<string, NearbyReportCardItem>()

  if (sourceFilter === 'all' || sourceFilter === 'public') {
    for (const card of publicCards) {
      byId.set(card.reportId, { ...card, source: 'public' })
    }
  }

  if (sourceFilter === 'all' || sourceFilter === 'local') {
    for (const local of localCards) {
      const existing = byId.get(local.reportId)
      if (existing) {
        byId.set(local.reportId, {
          ...existing,
          ...local,
          source: 'local',
          mapOverlay: local.mapOverlay || existing.mapOverlay,
          fullReport: local.fullReport || existing.fullReport
        })
      } else {
        byId.set(local.reportId, { ...local, source: 'local' })
      }
    }
  }

  const effectiveRefLat =
    refLat !== null && refLat !== undefined
      ? refLat
      : bbox
        ? (bbox[1] + bbox[3]) * 0.5
        : null
  const effectiveRefLon =
    refLon !== null && refLon !== undefined
      ? refLon
      : bbox
        ? (bbox[0] + bbox[2]) * 0.5
        : null
  const hasGeoFilter = (effectiveRefLat !== null && effectiveRefLon !== null) || Boolean(bbox)

  const enriched: NearbyReportCardItem[] = []
  const matched: NearbyReportCardItem[] = []

  for (const raw of byId.values()) {
    let distTrack = raw.distanceToTrackKm ?? null
    let distStart = raw.distanceToStartKm ?? null

    if (effectiveRefLat !== null && effectiveRefLon !== null) {
      if (raw.mapOverlay) {
        const d = computeOverlayDistancesKm(effectiveRefLat, effectiveRefLon, raw.mapOverlay)
        distTrack = d.distanceToTrackKm
        distStart = d.distanceToStartKm
      } else if (distTrack === null && raw.startPoint?.length === 2) {
        const dStart = Number(
          haversineKm(effectiveRefLat, effectiveRefLon, raw.startPoint[0], raw.startPoint[1]).toFixed(3)
        )
        distTrack = dStart
        distStart = distStart ?? dStart
      }
    }

    const item: NearbyReportCardItem = {
      ...raw,
      distanceToTrackKm: distTrack,
      distanceToStartKm: distStart
    }
    enriched.push(item)

    if (bbox) {
      if (bboxIntersects(item.bbox, bbox, 0.02)) {
        matched.push(item)
      }
    } else if (effectiveRefLat !== null && effectiveRefLon !== null) {
      if (distTrack !== null && distTrack <= radiusKm) {
        matched.push(item)
      }
    } else {
      matched.push(item)
    }
  }

  const sortFn = (a: NearbyReportCardItem, b: NearbyReportCardItem): number => {
    const da = a.distanceToTrackKm
    const db = b.distanceToTrackKm
    if (da !== null && da !== undefined && db !== null && db !== undefined) {
      if (Math.abs(da - db) > 0.05) return da - db
    } else if (da !== null && da !== undefined) {
      return -1
    } else if (db !== null && db !== undefined) {
      return 1
    }
    return (b.generatedAt || 0) - (a.generatedAt || 0)
  }

  matched.sort(sortFn)
  enriched.sort(sortFn)

  if (hasGeoFilter) {
    return {
      items: matched,
      matchedNearbyCount: matched.length,
      isFallbackCatalog: false
    }
  }

  return {
    items: enriched,
    matchedNearbyCount: 0,
    isFallbackCatalog: enriched.length > 0
  }
}
