import { create } from 'zustand'
import type { RiskReport, RouteSegment } from '@/types/route'
import { sampleReport } from '@/data/sampleReport'
import { saveAnalyzedReportToHistory } from '@/services/reportHistory'

interface ReportState {
  report: RiskReport
  selectedSegmentId: string
  pendingOpenReport: boolean
  setReport: (report: RiskReport) => void
  queueOpenReport: (report: RiskReport) => void
  consumePendingOpenReport: () => boolean
  selectSegment: (segmentId: string) => void
  getSelectedSegment: () => RouteSegment
}

export const useReportStore = create<ReportState>((set, get) => ({
  report: sampleReport,
  selectedSegmentId:
    sampleReport.viewAZones?.[0]?.id ?? sampleReport.fixedDistanceSegments[0]?.id ?? '',
  pendingOpenReport: false,
  setReport: (report) => {
    console.info('[ReportStore] report updated', {
      reportId: report.id,
      dataStatus: report.dataStatus
    })
    if (report.dataStatus !== 'sample' && report.mapOverlay?.zones?.length) {
      saveAnalyzedReportToHistory(report)
    }
    set({
      report,
      selectedSegmentId:
        report.viewAZones?.[0]?.id ??
        report.fixedDistanceSegments[0]?.id ??
        report.riskSegments[0]?.id ??
        ''
    })
  },
  queueOpenReport: (report) => {
    get().setReport(report)
    set({ pendingOpenReport: true })
  },
  consumePendingOpenReport: () => {
    if (!get().pendingOpenReport) return false
    set({ pendingOpenReport: false })
    return true
  },
  selectSegment: (selectedSegmentId) => {
    console.info('[ReportStore] segment selected', { selectedSegmentId })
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
      sampleReport.fixedDistanceSegments[0]
    )
  }
}))
