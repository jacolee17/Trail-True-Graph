import { create } from 'zustand'
import type { RiskReport, RouteSegment } from '@/types/route'
import { sampleReport } from '@/data/sampleReport'
import { saveAnalyzedReportToHistory } from '@/services/reportHistory'

interface ReportState {
  report: RiskReport
  selectedSegmentId: string
  setReport: (report: RiskReport) => void
  selectSegment: (segmentId: string) => void
  getSelectedSegment: () => RouteSegment
}

export const useReportStore = create<ReportState>((set, get) => ({
  report: sampleReport,
  selectedSegmentId:
    sampleReport.viewAZones?.[0]?.id ?? sampleReport.fixedDistanceSegments[0]?.id ?? '',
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
