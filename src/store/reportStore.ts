import { create } from 'zustand'
import type { RiskReport, RouteSegment } from '@/types/route'
import { getDesktopPresetReport } from '@/data/desktopPresetReport'

export interface ReportFocusTarget {
  segmentId?: string
  km?: number
  nonce: number
}

export interface SetReportOptions {
  segmentId?: string
  focusKm?: number
  autoScroll?: boolean
}

let focusNonceSeq = 0

const resolveInitialSegmentId = (
  report: RiskReport,
  preferredSegmentId?: string,
  focusKm?: number
): string => {
  const primaryList =
    report.viewAZones && report.viewAZones.length > 0
      ? report.viewAZones
      : report.fixedDistanceSegments.length > 0
        ? report.fixedDistanceSegments
        : report.riskSegments

  if (preferredSegmentId) {
    const direct = primaryList.find((seg) => seg.id === preferredSegmentId)
    if (direct) return direct.id

    const rawHit =
      report.fixedDistanceSegments.find((seg) => seg.id === preferredSegmentId) ??
      report.riskSegments.find((seg) => seg.id === preferredSegmentId)
    if (rawHit) {
      const overlap = primaryList.find(
        (seg) => seg.endKm > rawHit.startKm && seg.startKm < rawHit.endKm
      )
      return overlap?.id ?? rawHit.id
    }
  }

  if (typeof focusKm === 'number' && Number.isFinite(focusKm) && primaryList.length > 0) {
    const containing = primaryList.find(
      (seg) => focusKm >= seg.startKm - 0.01 && focusKm <= seg.endKm + 0.01
    )
    if (containing) return containing.id

    let nearest = primaryList[0]
    let bestDist = Infinity
    for (const seg of primaryList) {
      const dist =
        focusKm < seg.startKm
          ? seg.startKm - focusKm
          : focusKm > seg.endKm
            ? focusKm - seg.endKm
            : 0
      if (dist < bestDist) {
        bestDist = dist
        nearest = seg
      }
    }
    return nearest.id
  }

  return (
    primaryList[0]?.id ??
    report.fixedDistanceSegments[0]?.id ??
    report.riskSegments[0]?.id ??
    ''
  )
}

interface ReportState {
  report: RiskReport
  selectedSegmentId: string
  focusTarget: ReportFocusTarget | null
  pendingOpenReport: boolean
  setReport: (report: RiskReport, options?: SetReportOptions) => void
  queueOpenReport: (report: RiskReport, options?: SetReportOptions) => void
  consumePendingOpenReport: () => boolean
  selectSegment: (segmentId: string) => void
  getSelectedSegment: () => RouteSegment
}

const initialReport = getDesktopPresetReport()

export const useReportStore = create<ReportState>((set, get) => ({
  report: initialReport,
  selectedSegmentId:
    initialReport.viewAZones?.[0]?.id ?? initialReport.fixedDistanceSegments[0]?.id ?? '',
  focusTarget: null,
  pendingOpenReport: false,
  setReport: (report, options) => {
    const nextSegmentId = resolveInitialSegmentId(report, options?.segmentId, options?.focusKm)
    const nextFocusTarget = options?.autoScroll
      ? {
          segmentId: nextSegmentId || options.segmentId,
          km: options.focusKm,
          nonce: ++focusNonceSeq
        }
      : null
    console.info('[ReportStore] report updated', {
      reportId: report.id,
      dataStatus: report.dataStatus,
      selectedSegmentId: nextSegmentId,
      autoScroll: Boolean(options?.autoScroll)
    })
    set({
      report,
      selectedSegmentId: nextSegmentId,
      focusTarget: nextFocusTarget
    })
  },
  queueOpenReport: (report, options) => {
    get().setReport(report, options)
    set({ pendingOpenReport: true })
  },
  consumePendingOpenReport: () => {
    if (!get().pendingOpenReport) return false
    set({ pendingOpenReport: false })
    return true
  },
  selectSegment: (selectedSegmentId) => {
    if (get().selectedSegmentId === selectedSegmentId) return
    set({ selectedSegmentId })
  },
  getSelectedSegment: () => {
    const { report, selectedSegmentId } = get()
    return (
      report.viewAZones?.find((segment) => segment.id === selectedSegmentId) ??
      report.fixedDistanceSegments.find((segment) => segment.id === selectedSegmentId) ??
      report.riskSegments.find((segment) => segment.id === selectedSegmentId) ??
      report.viewAZones?.[0] ??
      report.fixedDistanceSegments[0] ??
      initialReport.fixedDistanceSegments[0]
    )
  }
}))
