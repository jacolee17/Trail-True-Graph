import type { NearbyReportCardItem, RiskReport, RouteMapOverlay } from '@/types/route'
import {
  loadHistoryEntries,
  loadHistoryReportById,
  saveReportToHistory
} from '@/services/historyStorage'
import { bboxIntersects, computeOverlayDistancesKm, haversineKm } from '@/utils/geoMap'

const extractTopHazardSummary = (report: RiskReport): string => {
  if (report.hardAlerts?.length) return report.hardAlerts[0].slice(0, 64)
  const topSeg =
    report.riskSegments?.[0] ||
    report.viewAZones?.[0] ||
    report.fixedDistanceSegments?.[0]
  if (topSeg) {
    const title = topSeg.anchorTitle || topSeg.label
    if (title && topSeg.conclusion) return `${title}：${topSeg.conclusion}`.slice(0, 68)
    return (topSeg.conclusion || title || report.conclusion || '').slice(0, 68)
  }
  return (report.conclusion || '').slice(0, 68)
}

export const saveAnalyzedReportToHistory = (report: RiskReport): void => {
  if (!report?.id || report.dataStatus === 'sample') return
  saveReportToHistory(report)
}

export const getLocalHistoryReports = (): RiskReport[] => {
  const entries = loadHistoryEntries()
  const reports: RiskReport[] = []
  for (const entry of entries) {
    const full = loadHistoryReportById(entry.id)
    if (full) reports.push(full)
  }
  return reports
}

export const reportToNearbyCard = (
  report: RiskReport,
  source: 'public' | 'local' = 'local'
): NearbyReportCardItem | null => {
  const overlay = report.mapOverlay
  if (!overlay?.zones?.length) return null
  const normalizedMd5 =
    typeof report.trackMd5 === 'string' && report.trackMd5.trim()
      ? report.trackMd5.trim().toLowerCase()
      : null
  return {
    reportId: report.id,
    trackMd5: normalizedMd5,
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
  const reports = getLocalHistoryReports()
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
  overlayById?: Record<string, RouteMapOverlay>
}

export interface MergedNearbyResult {
  items: NearbyReportCardItem[]
  matchedNearbyCount: number
  isFallbackCatalog: boolean
}

const normalizeCardMd5 = (card: NearbyReportCardItem): string => {
  const raw = card.trackMd5 || card.fullReport?.trackMd5 || ''
  return typeof raw === 'string' ? raw.trim().toLowerCase() : ''
}

/**
 * Merges server public/verified report cards with user's locally analyzed 3-month reports
 * (backed by historyStorage), deduplicates by reportId and canonical trackMd5 (keeping latest),
 * recomputes WGS-84 distance to track, and strictly filters out reports farther than radiusKm
 * (default 50 km) whenever GPS/bbox is present.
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
    sourceFilter = 'all',
    overlayById
  } = options

  const byId = new Map<string, NearbyReportCardItem>()
  const idByMd5 = new Map<string, string>()

  const upsertCard = (incoming: NearbyReportCardItem, source: 'public' | 'local'): void => {
    const md5 = normalizeCardMd5(incoming)
    const normalized: NearbyReportCardItem = {
      ...incoming,
      trackMd5: md5 || incoming.trackMd5 || null,
      source
    }

    const sameIdExisting = byId.get(normalized.reportId)
    if (sameIdExisting) {
      const merged: NearbyReportCardItem =
        source === 'local'
          ? {
              ...sameIdExisting,
              ...normalized,
              source: 'local',
              mapOverlay: normalized.mapOverlay || sameIdExisting.mapOverlay,
              fullReport: normalized.fullReport || sameIdExisting.fullReport
            }
          : (normalized.generatedAt || 0) > (sameIdExisting.generatedAt || 0)
            ? {
                ...sameIdExisting,
                ...normalized,
                mapOverlay: normalized.mapOverlay || sameIdExisting.mapOverlay,
                fullReport: normalized.fullReport || sameIdExisting.fullReport
              }
            : sameIdExisting
      byId.set(normalized.reportId, merged)
      if (md5) idByMd5.set(md5, normalized.reportId)
      return
    }

    if (md5) {
      const prevId = idByMd5.get(md5)
      if (prevId) {
        const prevCard = byId.get(prevId)
        if (prevCard) {
          const incomingTs = normalized.generatedAt || 0
          const prevTs = prevCard.generatedAt || 0
          const shouldReplace =
            incomingTs > prevTs || (incomingTs === prevTs && source === 'local')
          if (!shouldReplace) {
            return
          }
          byId.delete(prevId)
        }
      }
      idByMd5.set(md5, normalized.reportId)
    }

    byId.set(normalized.reportId, normalized)
  }

  if (sourceFilter === 'all' || sourceFilter === 'public') {
    for (const card of publicCards) {
      upsertCard(card, 'public')
    }
  }

  if (sourceFilter === 'all' || sourceFilter === 'local') {
    for (const local of localCards) {
      upsertCard(local, 'local')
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
    const effectiveOverlay = raw.mapOverlay || overlayById?.[raw.reportId]

    if (effectiveRefLat !== null && effectiveRefLon !== null) {
      if (effectiveOverlay) {
        const d = computeOverlayDistancesKm(effectiveRefLat, effectiveRefLon, effectiveOverlay)
        distTrack = d.distanceToTrackKm
        distStart = d.distanceToStartKm
      } else if (distTrack === null && raw.startPoint?.length === 2) {
        const dStart = Number(
          haversineKm(effectiveRefLat, effectiveRefLon, raw.startPoint[0], raw.startPoint[1]).toFixed(
            3
          )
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
