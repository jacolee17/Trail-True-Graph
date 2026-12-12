import Taro from '@tarojs/taro'
import type { NearbyReportCardItem } from '@/types/route'

export const PREFERRED_MAP_REPORT_STORAGE_KEY = 'trail_live_map_preferred_report_v1'
export const DEFAULT_MAP_ROUTE_RADIUS_KM = 50

export const loadPreferredMapReportId = (): string => {
  try {
    const raw = Taro.getStorageSync(PREFERRED_MAP_REPORT_STORAGE_KEY)
    return typeof raw === 'string' ? raw.trim() : ''
  } catch {
    return ''
  }
}

export const savePreferredMapReportId = (reportId: string): void => {
  try {
    const trimmed = reportId.trim()
    if (!trimmed) {
      Taro.removeStorageSync(PREFERRED_MAP_REPORT_STORAGE_KEY)
      return
    }
    Taro.setStorageSync(PREFERRED_MAP_REPORT_STORAGE_KEY, trimmed)
  } catch {
    // ignore storage quota/sandbox failures
  }
}

export interface ResolveMapRouteSelectionParams {
  cards: NearbyReportCardItem[]
  preferredReportId: string
  currentSelectedId: string
  hasLocation: boolean
  reportsSettled: boolean
  radiusKm?: number
}

export interface ResolvedMapRouteSelection {
  selectedReportId: string
  preferredReportId: string
  shouldPersistPreferred: boolean
}

const isCardWithinRadius = (
  card: NearbyReportCardItem,
  hasLocation: boolean,
  radiusKm: number
): boolean => {
  if (!hasLocation) return true
  if (card.distanceToTrackKm === null || card.distanceToTrackKm === undefined) {
    return true
  }
  return card.distanceToTrackKm <= radiusKm
}

/**
 * Deterministic route-selection state machine for the Live Risk Map:
 * 1. While nearby reports for the current location are still loading (`!reportsSettled`),
 *    never evict or overwrite the user's memorized default route.
 * 2. Once settled:
 *    - If the memorized route still has at least one point within `radiusKm` (50 km) of the
 *      user's location (or GPS is unavailable in catalog mode), keep displaying it.
 *    - If there is no memorized route, or all points of the memorized route are beyond `radiusKm`,
 *      automatically pick the nearest route within `radiusKm` (cards[0]) and memorize it as the
 *      new default route.
 *    - If no route exists within `radiusKm`, clear both current selection and memorized default.
 */
export const resolveActiveMapRouteSelection = (
  params: ResolveMapRouteSelectionParams
): ResolvedMapRouteSelection => {
  const {
    cards,
    preferredReportId,
    currentSelectedId,
    hasLocation,
    reportsSettled,
    radiusKm = DEFAULT_MAP_ROUTE_RADIUS_KM
  } = params

  const eligible = cards.filter((card) => isCardWithinRadius(card, hasLocation, radiusKm))

  if (!reportsSettled) {
    if (preferredReportId && eligible.some((c) => c.reportId === preferredReportId)) {
      return {
        selectedReportId: preferredReportId,
        preferredReportId,
        shouldPersistPreferred: false
      }
    }
    if (currentSelectedId && eligible.some((c) => c.reportId === currentSelectedId)) {
      return {
        selectedReportId: currentSelectedId,
        preferredReportId,
        shouldPersistPreferred: false
      }
    }
    return {
      selectedReportId: eligible[0]?.reportId || '',
      preferredReportId,
      shouldPersistPreferred: false
    }
  }

  if (!eligible.length) {
    return {
      selectedReportId: '',
      preferredReportId: '',
      shouldPersistPreferred: preferredReportId !== ''
    }
  }

  if (preferredReportId && eligible.some((c) => c.reportId === preferredReportId)) {
    return {
      selectedReportId: preferredReportId,
      preferredReportId,
      shouldPersistPreferred: false
    }
  }

  const nearestId = eligible[0].reportId
  return {
    selectedReportId: nearestId,
    preferredReportId: nearestId,
    shouldPersistPreferred: preferredReportId !== nearestId
  }
}
