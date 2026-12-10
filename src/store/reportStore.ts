import { create } from 'zustand'
import type { RiskReport, RouteSegment } from '@/types/route'
import { sampleReport } from '@/data/sampleReport'

interface ReportState {
  report: RiskReport
  selectedSegmentId: string
  setReport: (report: RiskReport) => void
  selectSegment: (segmentId: string) => void
  getSelectedSegment: () => RouteSegment
}

export const useReportStore = create<ReportState>((set, get) => ({
  report: sampleReport,
  selectedSegmentId: sampleReport.fixedDistanceSegments[0]?.id ?? '',
  setReport: (report) => {
    console.info('[ReportStore] report updated', {
      reportId: report.id,
      dataStatus: report.dataStatus
    })
    set({
      report,
      selectedSegmentId: report.fixedDistanceSegments[0]?.id ?? report.riskSegments[0]?.id ?? ''
    })
  },
  selectSegment: (selectedSegmentId) => {
    if (get().selectedSegmentId === selectedSegmentId) return
    set({ selectedSegmentId })
  },
  getSelectedSegment: () => {
    const { report, selectedSegmentId } = get()
    return (
      report.fixedDistanceSegments.find((segment) => segment.id === selectedSegmentId) ??
      report.fixedDistanceSegments[0] ??
      sampleReport.fixedDistanceSegments[0]
    )
  }
}))
