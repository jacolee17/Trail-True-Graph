import { OFFLINE_PUBLIC_MAP_CARDS } from '@/data/mapSeedReports'
import { sampleReport } from '@/data/sampleReport'
import type { RiskReport } from '@/types/route'

export const DESKTOP_PRESET_REPORT_ID = 'preset-debug-yili'

const BASE_PRESET_REPORT: RiskReport =
  OFFLINE_PUBLIC_MAP_CARDS.find((card) => card.reportId === 'pub_yili_5day')?.fullReport ??
  OFFLINE_PUBLIC_MAP_CARDS.find((card) => Boolean(card.fullReport))?.fullReport ??
  sampleReport

/**
 * Returns a realistic multi-segment report (9 risk zones, wide scrolling profile, real DEM curve)
 * for desktop WeChat DevTools debugging and direct report-page preview.
 */
export const getDesktopPresetReport = (generatedAt: number = Date.now()): RiskReport => {
  const zones =
    BASE_PRESET_REPORT.viewAZones && BASE_PRESET_REPORT.viewAZones.length > 0
      ? BASE_PRESET_REPORT.viewAZones
      : BASE_PRESET_REPORT.fixedDistanceSegments
  return {
    ...BASE_PRESET_REPORT,
    id: DESKTOP_PRESET_REPORT_ID,
    generatedAt,
    fixedDistanceSegments:
      BASE_PRESET_REPORT.fixedDistanceSegments.length > 0
        ? BASE_PRESET_REPORT.fixedDistanceSegments
        : zones,
    riskSegments:
      BASE_PRESET_REPORT.riskSegments.length > 0
        ? BASE_PRESET_REPORT.riskSegments
        : [...zones].sort((a, b) => b.priority - a.priority)
  }
}
